"""熔断口径（C1 / C2 / T4）：什么算 failure、什么只算 attempt、全冷却怎么报。

真实 ``run_chain`` + 临时 HealthStore，不 mock 熔断本身 —— 冻结的正是历史事故：
一条 INPUT_ERROR 被记成 failure，两次就把通道冻住，换个输入也再试不到。
"""

from datetime import datetime, timedelta, timezone

import pytest

from air.common import PlatformError
from air.errors import ErrorClass, classify
from air.health import HealthStore
from air.registry import AllChannelsFailed, run_chain

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
ACTION = "fetch_x_post"


class _ChannelError(PlatformError):
    def __init__(self, error_class, detail="channel said no"):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else error_class
        super().__init__(detail)


def _raiser(error_class):
    class _Raiser:
        def __init__(self):
            self.calls = []

        def __call__(self, params):
            self.calls.append(params)
            raise _ChannelError(error_class)

    return _Raiser()


def _runner(value="ok"):
    def callable_(params):
        return value

    return callable_


def _fail(health, callable_, channel="x_thread"):
    with pytest.raises(AllChannelsFailed) as caught:
        run_chain(ACTION, {channel: callable_}, health=health, now=NOW, channel_ids=[channel])
    return caught.value


# ---------------------------------------------------------------- 只记 attempt


@pytest.mark.parametrize("error_class", [ErrorClass.INPUT_ERROR, ErrorClass.EMPTY_RESULT])
def test_input_and_empty_failures_never_advance_the_breaker(tmp_path, error_class):
    health = HealthStore(tmp_path / "health.json")
    failing = _raiser(error_class)

    for _ in range(2):
        error = _fail(health, failing)
        assert error.error_class == error_class.value
        assert [attempt.error_class for attempt in error.attempts if not attempt.skipped] == [
            error_class
        ]

    state = health.get("x_thread")
    assert state.consecutive_failures == 0
    assert state.cooldown_until is None
    assert health.is_available("x_thread", NOW) is True

    # 通道没被冻住：第三次照样能跑，而且这次能成功。
    outcome = run_chain(ACTION, {"x_thread": _runner("正文")}, health=health, now=NOW,
                        channel_ids=["x_thread"])
    assert outcome.value == "正文"
    assert outcome.used_channel == "x_thread"
    assert len(failing.calls) == 2


def test_need_credential_is_not_a_breaker_failure(tmp_path):
    """缺凭据是配置问题：连记两次也不该把通道冻住（否则补好 key 也还得等冷却）。"""
    health = HealthStore(tmp_path / "health.json")
    failing = _raiser(ErrorClass.NEED_CREDENTIAL)

    for _ in range(2):
        error = _fail(health, failing, channel="x_syndication")
        assert error.error_class == ErrorClass.NEED_CREDENTIAL.value

    assert health.get("x_syndication").consecutive_failures == 0
    assert health.is_available("x_syndication", NOW) is True


# ---------------------------------------------------------------- 真的进冷却


@pytest.mark.parametrize("error_class", [
    ErrorClass.UPSTREAM_BROKEN,
    ErrorClass.TIMEOUT,
    ErrorClass.PLATFORM_BLOCKED,
    ErrorClass.RATE_LIMITED,
])
def test_two_breaker_failures_cool_the_channel_down(tmp_path, error_class):
    health = HealthStore(tmp_path / "health.json")
    failing = _raiser(error_class)

    first = _fail(health, failing)
    assert first.error_class == error_class.value
    assert health.is_available("x_thread", NOW) is True

    second = _fail(health, failing)
    assert second.error_class == error_class.value

    state = health.get("x_thread")
    assert state.consecutive_failures == 2
    assert state.cooldown_until == NOW + timedelta(hours=6)
    assert health.is_available("x_thread", NOW) is False


def test_a_cooling_channel_is_skipped_not_called(tmp_path):
    health = HealthStore(tmp_path / "health.json")
    failing = _raiser(ErrorClass.UPSTREAM_BROKEN)
    _fail(health, failing)
    _fail(health, failing)

    would_run = _raiser(ErrorClass.UPSTREAM_BROKEN)
    error = _fail(health, would_run)

    assert would_run.calls == []
    assert all(attempt.skipped for attempt in error.attempts)
    assert len(failing.calls) == 2


# ---------------------------------------------------------------- 全冷却的报法


def test_all_cooling_error_names_the_state_and_the_earliest_thaw(tmp_path):
    health = HealthStore(tmp_path / "health.json")
    for channel, hours in (("x_thread", 6), ("x_syndication", 2)):
        for _ in range(2):
            health.record_failure(channel, NOW, max_consecutive_failures=2, cooldown_hours=hours)

    with pytest.raises(AllChannelsFailed) as caught:
        run_chain(ACTION, {"x_thread": _runner(), "x_syndication": _runner()},
                  health=health, now=NOW, channel_ids=["x_thread", "x_syndication"])

    error = caught.value
    message = str(error)
    assert "0 errors" not in message
    assert "cooling down" in message
    assert "none was attempted" in message
    assert (NOW + timedelta(hours=2)).isoformat() in message
    assert error.error_class == ErrorClass.UPSTREAM_BROKEN.value
    # 报给上层的 detail 就是这句话，不是「0 个错误」。
    assert classify(error).detail == message
    assert {attempt.channel_id for attempt in error.attempts} == {"x_thread", "x_syndication"}
    assert all(attempt.skipped for attempt in error.attempts)


def test_mixed_failure_and_cooling_keeps_the_last_real_error_class(tmp_path):
    health = HealthStore(tmp_path / "health.json")
    for _ in range(2):
        health.record_failure("x_thread", NOW, max_consecutive_failures=2, cooldown_hours=6)

    with pytest.raises(AllChannelsFailed) as caught:
        run_chain(ACTION, {"x_thread": _runner(), "x_syndication": _raiser(ErrorClass.EMPTY_RESULT)},
                  health=health, now=NOW, channel_ids=["x_thread", "x_syndication"])

    error = caught.value
    assert error.error_class == ErrorClass.EMPTY_RESULT.value
    assert "1 errors" in str(error)
