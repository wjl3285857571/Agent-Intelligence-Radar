import json
import socket
from datetime import datetime, timedelta, timezone


import pytest

from air.errors import ErrorClass, classify
from air.health import HealthStore
from air.models import ChannelAttempt, ChannelHealth, FetchOutcome


NOW = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize("reason, expected", [
    ("unsupported", ErrorClass.INPUT_ERROR),
    ("missing_key", ErrorClass.NEED_CREDENTIAL),
    ("rate_limited", ErrorClass.RATE_LIMITED),
    (TimeoutError("slow"), ErrorClass.TIMEOUT),
    ("bad_json", ErrorClass.UPSTREAM_BROKEN),
    ("ip_blocked", ErrorClass.PLATFORM_BLOCKED),
    ("no_content", ErrorClass.EMPTY_RESULT),
    (socket.timeout("slow"), ErrorClass.TIMEOUT),
    ("future_reason", ErrorClass.UPSTREAM_BROKEN),
])
def test_classify_known_and_unknown_values(reason, expected):
    result = classify(reason)
    assert result.error_class is expected
    if reason == "future_reason":
        assert "future_reason" in result.detail


def test_models_hold_phase_one_fields():
    attempt = ChannelAttempt("a", False, ErrorClass.TIMEOUT, "slow", 4.5, NOW)
    health = ChannelHealth(consecutive_failures=2, failures_24h=1)
    outcome = FetchOutcome("read", "value", [attempt], "a")
    assert outcome.attempts[0].detail == "slow"
    assert health.consecutive_failures == 2


def test_health_cools_after_two_recent_failures_and_recovers(tmp_path):
    store = HealthStore(tmp_path / "health.json")
    store.record_failure("x", NOW, failure_window_hours=24,
                         max_consecutive_failures=2, cooldown_hours=6)
    store.record_failure("x", NOW + timedelta(minutes=1), failure_window_hours=24,
                         max_consecutive_failures=2, cooldown_hours=6)
    health = store.get("x")
    assert health.consecutive_failures == 2
    assert health.cooldown_until == NOW + timedelta(minutes=1, hours=6)
    assert not store.is_available("x", NOW + timedelta(hours=1))
    assert store.is_available("x", health.cooldown_until)
    store.record_success("x", NOW + timedelta(hours=7))
    assert store.get("x").consecutive_failures == 0
    assert store.get("x").cooldown_until is None


def test_health_expires_failures_outside_window(tmp_path):
    store = HealthStore(tmp_path / "health.json")
    store.record_failure("x", NOW - timedelta(hours=25))
    store.record_failure("x", NOW)
    assert store.get("x").consecutive_failures == 1
    assert store.get("x").failures_24h == 1
    json.loads((tmp_path / "health.json").read_text())


def test_registry_runs_next_channel_and_preserves_attempts(tmp_path):
    from air.registry import AllChannelsFailed, run_chain

    health = HealthStore(tmp_path / "health.json")
    result = run_chain(
        "fetch_x_post",
        {"x_thread": lambda params: (_ for _ in ()).throw(RuntimeError("down")),
         "x_fxtwitter": lambda params: (_ for _ in ()).throw(TimeoutError("slow")),
         "x_vxtwitter": lambda params: "post"},
        health=health, now=NOW,
    )
    assert result.value == "post"
    assert result.used_channel == "x_vxtwitter"
    by_channel = {attempt.channel_id: attempt for attempt in result.attempts}
    assert by_channel["x_thread"].error_class is ErrorClass.UPSTREAM_BROKEN
    assert by_channel["x_fxtwitter"].error_class is ErrorClass.TIMEOUT
    assert by_channel["x_vxtwitter"].ok

    health.record_failure("x_fxtwitter", NOW + timedelta(minutes=5), max_consecutive_failures=2)
    health.record_failure("x_fxtwitter", NOW + timedelta(minutes=6), max_consecutive_failures=2)
    fallback = run_chain("fetch_x_post", {
        "x_thread": lambda params: (_ for _ in ()).throw(RuntimeError("down")),
        "x_vxtwitter": lambda params: "fallback",
        "x_syndication": lambda params: "unused",
    }, health=health, now=NOW + timedelta(minutes=7))
    assert fallback.value == "fallback"
    assert fallback.attempts[0].channel_id == "x_thread"
    assert fallback.attempts[1].channel_id == "x_vxtwitter"
    assert fallback.attempts[-1].channel_id == "x_fxtwitter"
    assert fallback.attempts[-1].skipped

    with pytest.raises(AllChannelsFailed) as caught:
        run_chain("fetch_x_post", {}, health=health, now=NOW)
    assert len(caught.value.attempts) == 5
    assert caught.value.original_exceptions


def test_registry_schema_error_names_channel_and_field(tmp_path):
    from air.registry import RegistryError, load_registry

    path = tmp_path / "bad.yaml"
    path.write_text("version: 1\ndefaults:\n  failure_window_hours: 24\n  max_consecutive_failures: 2\n  cooldown_hours: 6\nactions:\n  a:\n    platform: x\n    kind: fetch\n    channels:\n      - id: bad_channel\n        probe: none\n        mystery: true\n", encoding="utf-8")
    with pytest.raises(RegistryError, match="bad_channel.*mystery"):
        load_registry(path)


def test_doctor_json_has_all_channels_and_never_marks_no_probe_ok(tmp_path, monkeypatch):
    from air import adapters
    from air.doctor import doctor

    # 两条凭据通道现在挂真探针：清掉 key 让它们停在 missing_credential，
    # 本测试只关心「没有探针的通道不会被标成 ok」。
    monkeypatch.delenv("SUPADATA_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    health_path = tmp_path / "health.json"
    monkeypatch.setenv("AIR_HEALTH_PATH", str(health_path))
    monkeypatch.setattr(adapters, "PROBES", {
        "x_status": lambda timeout, channel: (True, "mock"),
        "invidious_instances": lambda timeout, channel: (True, "mock"),
        "ytdlp_version": lambda timeout, channel: (True, "mock"),
        "ytdlp_search": lambda timeout, channel: (True, "mock"),
        "invidious_search": lambda timeout, channel: (True, "mock"),
        "rss_http": lambda timeout, channel: (True, "mock"),
    })
    # Probe coverage never requires reading the macOS keychain.
    monkeypatch.setattr("air.doctor._credential_for_need", lambda need: None)
    rows = doctor(health=HealthStore(health_path))
    ids = {row["channel_id"] for row in rows}
    assert {"x_fxtwitter", "ytdlp_subtitle", "supadata_transcript", "generic_http"} <= ids
    assert all("status" in row for row in rows)
    assert all(row["status"] == "no_probe" for row in rows
               if row["probe"] == "none" and row["channel_id"] not in
               {"supadata_transcript", "groq_asr"})
    # github_rest 的 PAT 是 optional_needs：缺了不算 missing_credential，
    # 探测状态就是 no_probe（匿名可跑）。
    assert [row["status"] for row in rows if row["channel_id"] == "github_rest"] == ["no_probe"]
    assert all(row["status"] == "missing_credential"
               for row in rows if row["channel_id"] == "supadata_transcript")
    assert health_path.exists()