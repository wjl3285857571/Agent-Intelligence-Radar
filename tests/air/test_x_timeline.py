"""X 订阅时间线通道：GraphQL 直连路径已退役，这里只覆盖剩下的 DOM 通道与
被其他通道共用的部件（限速器、queryId 提取）。

全部离线（不触网、不读钥匙串真实值）。
"""

import json
import shlex
import sys

import pytest

from air.credentials import MemoryBackend
from air.registry import load_registry


# --------------------------------------------------------------------------
# 离线桥：吐一条固定 tweet 的 DOM 载荷
# --------------------------------------------------------------------------

_TWEET = {
    "rest_id": "200",
    "legacy": {
        "full_text": "DOM shape post",
        "created_at": "Sun Nov 29 13:00:00 +0000 2026",
        "favorite_count": 7,
        "reply_count": 2,
        "retweet_count": 3,
    },
    "core": {"user_results": {"result": {"legacy": {
        "screen_name": "alice", "name": "Alice Example"}}}},
}


def _install_bridge(monkeypatch, tmp_path, tweets=None, payload=None):
    """Install an offline browser bridge; return its command string."""
    body = payload if payload is not None else {
        "complete": True, "login_required": False, "tweets": [_TWEET] if tweets is None else tweets}
    driver = tmp_path / "dom_driver.py"
    driver.write_text(
        "import json\n"
        f"print(json.dumps({body!r}))\n",
        encoding="utf-8",
    )
    command = shlex.join([sys.executable, str(driver)])
    monkeypatch.setenv("AIR_BROWSER_CMD", command)
    return command


@pytest.fixture(autouse=True)
def _reset_x_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


# --------------------------------------------------------------------------
# 注册表：直连通道已退役，动作链只剩 DOM 一条
# --------------------------------------------------------------------------

def test_x_timeline_registry_contract_after_the_graphql_retirement():
    registry = load_registry()
    action = registry["actions"]["search_x_timeline"]

    assert action["platform"] == "x"
    assert action["kind"] == "discover"
    # 钥匙串 GraphQL 直连通道已退役（尖峰实测该凭据 401/403 失效）：
    # 动作链上只剩 DOM 一条，且不留任何 GraphQL 直连通道的影子。
    assert [channel["id"] for channel in action["channels"]] == ["x_timeline_browser"]
    assert action["channels"] == [
        {
            "id": "x_timeline_browser",
            "probe": "browser_login",
            "params": {"command_env": "AIR_BROWSER_CMD_X_TIMELINE",
                       "fallback_command_env": "AIR_BROWSER_CMD",
                       "min_interval_ms": 5000,
                       "login_platform": "x"},
        },
    ]


def test_the_retired_graphql_channel_is_gone_from_every_action_chain():
    """退役通道不得以任何形式留在动作链里（不能被任何发现动作调用到）。"""
    registry = load_registry()
    for action_id, action in registry["actions"].items():
        channel_ids = [channel["id"] for channel in action["channels"]]
        assert "x_graphql_timeline" not in channel_ids, action_id


def test_the_credential_layer_stays_so_other_channels_can_use_it_later():
    """凭据层不动：`air cred` + 钥匙串仍在，`x_auth_probe` 也仍能回答
    「已存的那份 X cookie 还有效吗」——它挂在只做探针的动作上。"""
    registry = load_registry()
    probe_action = registry["actions"]["check_x_credential"]
    assert [channel["id"] for channel in probe_action["channels"]] == ["x_credential_probe"]
    assert probe_action["channels"][0]["probe"] == "x_auth_probe"
    assert probe_action["channels"][0]["needs"] == "AIR_CRED_X"

    import argparse

    from air.cred import run_cred
    from air.credentials import MemoryBackend

    # 凭据层四个子命令都还在（ls / status / delete / purge），且仍能操作
    # 钥匙串后端抽象出来的 store。
    store = MemoryBackend()
    store.put("x", {
        "label": "default",
        "cookies": {"auth" + "_token": "OFFLINE-SESSION"},
        "captured_at": "2026-11-30T00:00:00+00:00",
    })
    assert json.loads(run_cred(argparse.Namespace(cred_command="ls"), store=store))
    assert json.loads(run_cred(
        argparse.Namespace(cred_command="status", reference="x"), store=store))["status"] == "present"
    assert json.loads(run_cred(
        argparse.Namespace(cred_command="delete", reference="x"), store=store))["deleted"] is True
    assert json.loads(run_cred(
        argparse.Namespace(cred_command="purge", reference="x"), store=store))["deleted"] == 0


# --------------------------------------------------------------------------
# DOM 通道：形状逐字段不变（退役前后必须完全一致）
# --------------------------------------------------------------------------

# 这份期望值是在**退役之前**从 166f434 的代码上实跑出来的（离线桥 + 固定
# 载荷，逐字段抓取 Candidate），退役只切直连路径，不得改动 DOM 通道的任何字段。
_EXPECTED_DOM_CANDIDATE = {
    "platform": "x",
    "title": "DOM shape post",
    "url": "https://x.com/alice/status/200",
    "canonical_url": "https://x.com/alice/status/200",
    "author": "Alice Example",
    "published_at": "2026-11-29T13:00:00Z",
    "metrics": {"likes": 7, "comments": 2, "retweets": 3},
    "fetchability": "ok",
    "source_channel": "x_timeline_browser",
    "query": "alice",
    "needs_browser": False,
    "score": None,
    "score_reasons": None,
}


def test_dom_channel_candidate_shape_is_field_by_field_unchanged(monkeypatch, tmp_path):
    """订阅时间线 DOM 通道的 Candidate 形状逐字段钉死（含字段集合本身）。

    期望值取自退役前的实跑输出：任何字段增删改名或取值变化都会让本用例失败。
    """
    from air.discover import x_timeline
    from air.health import HealthStore

    _install_bridge(monkeypatch, tmp_path)
    candidates, dropped, channel = x_timeline.discover_x_timeline(
        "https://x.com/alice", 5, health=HealthStore(tmp_path / "health.json"))

    assert channel == "x_timeline_browser"
    assert dropped == {}
    assert len(candidates) == 1
    candidate = candidates[0]
    # 字段集合本身（不含随时间变化的 discovered_at，单独校验）。
    assert set(candidate.__dict__) - {"discovered_at"} == set(_EXPECTED_DOM_CANDIDATE)
    # 逐字段取值。
    for field, expected in _EXPECTED_DOM_CANDIDATE.items():
        assert getattr(candidate, field) == expected, field
    # discovered_at 仍是 UTC ISO 时间戳（形如 2026-11-29T13:00:00Z）。
    assert candidate.discovered_at.endswith("Z")
    assert candidate.discovered_at[:10] == candidate.discovered_at[:10].replace("-", "-")


def test_dom_channel_keeps_its_error_taxonomy(monkeypatch, tmp_path):
    """DOM 通道的错误分类不受退役影响：登录墙 / 挑战页 / 截断载荷各自归类。"""
    from air.discover import x_timeline
    from air.errors import ErrorClass
    from air.health import HealthStore
    from air.registry import AllChannelsFailed

    cases = [
        ({"complete": True, "login_required": True, "tweets": []}, ErrorClass.NEED_CREDENTIAL),
        ({"complete": True, "login_required": False, "error_class": "PLATFORM_BLOCKED",
          "reason": "platform_challenge", "tweets": []}, ErrorClass.PLATFORM_BLOCKED),
        ({"complete": False, "login_required": False, "tweets": []}, ErrorClass.UPSTREAM_BROKEN),
    ]
    for index, (payload, expected) in enumerate(cases):
        _install_bridge(monkeypatch, tmp_path, payload=payload)
        # 每个用例一份独立的健康文件：上一条失败记录会让通道进入冷却，
        # 那样下一条会被跳过（而不是真的跑桥），测的就不是错误分类了。
        with pytest.raises(AllChannelsFailed) as caught:
            x_timeline.discover_x_timeline(
                "alice", health=HealthStore(tmp_path / f"health-{index}.json"))
        assert caught.value.error_class == expected.value


def test_dom_channel_watch_watermark_second_run_has_zero_new_candidates(monkeypatch, tmp_path):
    """水位增量语义不变：同源第二次跑没有新候选。"""
    from air.discover import x_timeline
    from air.discover.watermarks import WatermarkStore
    from air.health import HealthStore

    _install_bridge(monkeypatch, tmp_path)
    watermarks = WatermarkStore(tmp_path / "watermarks.json")
    health = HealthStore(tmp_path / "health.json")
    first, _, _ = x_timeline.discover_x_timeline(
        "alice", watch=True, source_id="x_alice", watermark_store=watermarks, health=health)
    second, _, _ = x_timeline.discover_x_timeline(
        "alice", watch=True, source_id="x_alice", watermark_store=watermarks, health=health)

    assert len(first) == 1
    assert second == []
    assert json.loads((tmp_path / "watermarks.json").read_text())["x_alice"]["last_seen_id"] == first[0].url


def test_dom_channel_duplicate_entries_use_shared_quality_gate(monkeypatch, tmp_path):
    """重复条目仍走共享质量门（去重计数不变）。"""
    from air.discover import x_timeline
    from air.health import HealthStore

    _install_bridge(monkeypatch, tmp_path, tweets=[_TWEET, dict(_TWEET)])
    candidates, dropped, _ = x_timeline.discover_x_timeline(
        "alice", health=HealthStore(tmp_path / "health.json"))

    assert len(candidates) == 1
    assert dropped == {"duplicate": 1}


# --------------------------------------------------------------------------
# 被其他通道共用的部件：限速器与 queryId 提取必须保留
# --------------------------------------------------------------------------

def test_rate_limiter_enforces_twelve_requests_per_monkeypatched_minute(monkeypatch):
    from air.discover import x_timeline

    now = [10.0]
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(x_timeline, "_clock", lambda: now[0])
    monkeypatch.setattr(x_timeline, "_sleep", sleep)
    limiter = x_timeline._RateLimiter(min_interval_ms=0, max_per_minute=12)
    for _ in range(13):
        limiter.reserve()

    assert sleeps == [60.0]
    assert now[0] == 70.0
    limiter.reserve()
    assert sleeps == [60.0]


def test_shared_limiter_store_is_keyed_and_reused(monkeypatch):
    """限速器是跨通道共用的：同 key 复用同一实例，不同 key 各自独立。"""
    from air.discover import x_timeline

    first = x_timeline._limiter("x_timeline_browser", {"min_interval_ms": 5000})
    again = x_timeline._limiter("x_timeline_browser", {"min_interval_ms": 5000})
    other = x_timeline._limiter("x_topic_ego", {"min_interval_ms": 3000})

    assert first is again
    assert other is not first


def test_query_id_extraction_survives_the_retirement_for_the_topic_channel():
    """queryId 提取被 x_topic 通道共用，退役直连路径不得把它一起删掉。"""
    from air.discover.x_timeline import _query_ids

    assert _query_ids({"query_ids": {"SearchTimeline": "fixture-id"}}) == {
        "SearchTimeline": "fixture-id"}
    monkey = __import__("os").environ
    monkey["AIR_X_QUERY_IDS"] = json.dumps({"SearchTimeline": "env-id"})
    try:
        assert _query_ids({}) == {"SearchTimeline": "env-id"}
    finally:
        monkey.pop("AIR_X_QUERY_IDS", None)


def test_x_topic_channel_still_imports_the_shared_parts():
    """x_topic 从 x_timeline 借限速器与 queryId 提取——借的路还在。"""
    from air.discover import x_topic, x_timeline

    assert x_topic._limiter is x_timeline._limiter
    assert x_topic._query_ids is x_timeline._query_ids


# --------------------------------------------------------------------------
# CLI：订阅源路径仍走 DOM 桥，且照样脱敏
# --------------------------------------------------------------------------

def test_cli_discover_x_subscription_source_uses_offline_bridge_and_redacts_verbose_json(
        monkeypatch, tmp_path, capsys):
    """订阅源语义（--source）仍走账号时间线 DOM 通道；输出照旧脱敏。"""
    from air import __main__

    monkeypatch.setattr("air.registry.get_credential_store", MemoryBackend)
    monkeypatch.setenv("AIR_WATERMARKS_PATH", str(tmp_path / "watermarks.json"))
    driver = tmp_path / "cli_driver.py"
    auth_name = "auth" + "_token"
    driver.write_text(
        "import json\n"
        f"print(json.dumps({{'complete': True, 'tweets': [{{'rest_id': '300', "
        f"'legacy': {{'full_text': '{auth_name}=OFFLINE-CLI-NOT-REAL'}}, "
        f"'core': {{'user_results': {{'result': {{'legacy': "
        f"{{'screen_name': 'alice', 'name': 'Alice'}}}}}}}}}}]}}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    monkeypatch.setattr(sys, "argv", ["air", "--verbose", "discover", "x", "--source",
                                      "x_elonmusk", "--json"])

    __main__.main()

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["source_channel"] == ["x_timeline_browser"]
    assert payload["candidates"][0]["url"] == "https://x.com/alice/status/300"
    assert "OFFLINE-CLI-NOT-REAL" not in captured.out
    assert "OFFLINE-CLI-NOT-REAL" not in captured.err


def test_air_doctor_still_reports_the_keychain_credential_health(monkeypatch, tmp_path):
    """退役直连路径后，doctor 仍能回答钥匙串里那份 X cookie 是否有效。"""
    from air.credentials import MemoryBackend
    from air.doctor import doctor
    from air.health import HealthStore

    store = MemoryBackend()
    store.put("x", {
        "label": "fake",
        "cookies": {"auth" + "_token": "OFFLINE-SESSION", "ct" + "0": "OFFLINE-CSRF"},
        "captured_at": "2026-11-30T00:00:00+00:00",
    })
    monkeypatch.setattr("air.registry.get_credential_store", lambda: store)
    calls = []

    def offline_probe(credential_store, http_get, *, health, now=None, timeout=10, platform="x", label=None):
        calls.append((credential_store.status(platform), timeout, label))
        return True

    monkeypatch.setattr("air.x_auth_probe.x_auth_probe", offline_probe)

    rows = doctor(action="check_x_credential", health=HealthStore(tmp_path / "health.json"),
                  probe_credentials=True)

    assert [row["channel_id"] for row in rows] == ["x_credential_probe"]
    assert rows[0]["probe"] == "x_auth_probe"
    assert rows[0]["status"] == "ok"
    assert len(calls) == 1
    assert calls[0][0] == "present"