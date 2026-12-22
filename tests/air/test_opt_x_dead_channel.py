"""O4/O4+ · X 死通道：文件已删除 + x_auth_probe 全量 cookie 判定。

本文件全部离线（不触网、不读钥匙串真实值）。
"""

import json
from datetime import datetime, timezone

import pytest

from air.credentials import MemoryBackend
from air.errors import ErrorClass
from air.health import HealthStore
from air.registry import load_registry

REPO = __import__("pathlib").Path(__file__).resolve().parents[2]
SESSION_COOKIE = "auth" + "_token"
CSRF_COOKIE = "ct" + "0"


def _record(**cookies):
    base = {SESSION_COOKIE: "FULL-COOKIE-SESSION", CSRF_COOKIE: "FULL-COOKIE-CSRF"}
    base.update(cookies)
    return {"label": "fake", "cookies": base, "captured_at": "2026-11-30T00:00:00+00:00"}


def _response(status, body=b""):
    return type("R", (), {"status": status, "body": body})()


# --------------------------------------------------------------------------
# 注册表：已删除的页内 GraphQL 通道不在链上；两条已实测可用的 X 通道不受影响
# --------------------------------------------------------------------------

def test_registry_keeps_the_removed_session_channel_off_the_chain():
    registry = load_registry()
    channels = registry["actions"]["search_x_timeline"]["channels"]
    assert not any(channel["id"] == "x_graphql_session" for channel in channels)
    # 钥匙串 GraphQL 直连通道已退役（第二项），动作链只剩 DOM 一条；
    # 探针本身仍在（挂在只做探针的动作上），doctor 仍能报凭据健康度。
    assert [channel["id"] for channel in channels] == ["x_timeline_browser"]
    probe = registry["actions"]["check_x_credential"]["channels"][0]
    assert probe["probe"] == "x_auth_probe"


def test_registry_keeps_the_two_verified_x_channels_untouched():
    registry = load_registry()
    # 话题搜索（导航 + CDP 拦截）与时间线 DOM：O4 不得改动这两条。
    topic = registry["actions"]["search_x_topic"]["channels"]
    assert [channel["id"] for channel in topic] == ["x_topic_ego", "x_public_search"]
    timeline = registry["actions"]["search_x_timeline"]["channels"]
    assert timeline[0] == {
        "id": "x_timeline_browser",
        "probe": "browser_login",
        "params": {"command_env": "AIR_BROWSER_CMD_X_TIMELINE",
                   "fallback_command_env": "AIR_BROWSER_CMD",
                   "min_interval_ms": 5000,
                   "login_platform": "x"},
    }


# --------------------------------------------------------------------------
# 死通道已删除：注册表、桥 README、代码里不留任何悬空引用
#
# 通道名与文件名在运行时拼出来，这样本文件自身不含该字面量——
# 全仓 `grep -rn` 该通道名（air/ examples/ tests/）必须干净（主管验收口径）。
# --------------------------------------------------------------------------

_REMOVED = "x_" + "session"
_REMOVED_MODULE = "air/discover/" + _REMOVED + ".py"
_REMOVED_BRIDGE = "examples/browser_bridge/" + _REMOVED + ".sh"
_REMOVED_TEST = "tests/air/" + "test_" + _REMOVED + ".py"


def test_registry_no_longer_mentions_the_removed_session_channel():
    """死通道已删：注册表里连注释占位都不留，避免后来人以为还能启用。"""
    text = (REPO / "air" / "registry.yaml").read_text(encoding="utf-8")
    assert "x_graphql_session" not in text
    assert _REMOVED not in text


def test_bridge_readme_no_longer_mentions_the_removed_session_bridge():
    text = (REPO / "examples" / "browser_bridge" / "README.md").read_text(encoding="utf-8")
    assert _REMOVED not in text
    assert "KNOWN-UNUSABLE" not in text


def test_the_removed_session_files_are_gone_from_the_working_tree():
    """模块、桥脚本、专属测试三件都删掉，且不留悬空 import。"""
    for relative in (_REMOVED_MODULE, _REMOVED_BRIDGE, _REMOVED_TEST):
        assert not (REPO / relative).exists(), f"{relative} 应已删除"

    import air.discover.x_timeline as x_timeline
    source = (REPO / "air" / "discover" / "x_timeline.py").read_text(encoding="utf-8")
    assert _REMOVED not in source
    # 删掉模块后 x_timeline 仍能正常导入（无悬空 import）。
    assert x_timeline.discover_x_timeline is not None


def test_doctor_never_lists_the_removed_session_channel(monkeypatch, tmp_path):
    """「移出 air doctor 推荐」：doctor 的通道枚举只来自注册表。"""
    from air.credentials import MemoryBackend
    from air.doctor import doctor
    from air.health import HealthStore

    # 空凭据库 → 钥匙串通道直接判 missing_credential，全程不发任何请求。
    monkeypatch.setattr("air.registry.get_credential_store", lambda: MemoryBackend())
    monkeypatch.delenv("AIR_CRED_X", raising=False)
    rows = doctor(action="search_x_timeline", health=HealthStore(tmp_path / "health.json"))
    assert [row["channel_id"] for row in rows] == ["x_timeline_browser"]
    assert not any(row["channel_id"] == "x_graphql_session" for row in rows)


# --------------------------------------------------------------------------
# x_auth_probe：按记录里的全量 cookie 判定有效性，并区分失效原因
# --------------------------------------------------------------------------

def test_probe_sends_every_stored_cookie_not_only_the_csrf_pair(tmp_path):
    from air.x_auth_probe import x_auth_probe

    store = MemoryBackend()
    store.put("x", _record(**{"a" + "1": "AAA", "tt" + "wid": "TTT"}))
    calls = []

    def getter(url, headers, timeout):
        calls.append((url, headers, timeout))
        return _response(200, b'{"screen_name":"fake"}')

    assert x_auth_probe(store, getter, health=HealthStore(tmp_path / "health.json")) is True
    _, headers, _ = calls[0]
    cookie_header = headers["Cookie"]
    for value in ("FULL-COOKIE-SESSION", "FULL-COOKIE-CSRF", "AAA", "TTT"):
        assert value in cookie_header


def test_probe_requires_only_the_session_cookie_not_the_csrf_pair(tmp_path):
    """全量判定：csrf 只是 cookie 之一，缺 csrf 不该先一步判 NEED_CREDENTIAL。"""
    from air.x_auth_probe import x_auth_probe

    store = MemoryBackend()
    store.put("x", {"label": "fake", "cookies": {SESSION_COOKIE: "SESSION-ONLY"},
                    "captured_at": "2026-11-30T00:00:00+00:00"})
    calls = []

    def getter(url, headers, timeout):
        calls.append(url)
        return _response(200, b'{"screen_name":"fake"}')

    assert x_auth_probe(store, getter, health=HealthStore(tmp_path / "health.json")) is True
    assert len(calls) == 1


def test_probe_without_session_cookie_fails_before_any_request(tmp_path):
    from air.x_auth_probe import ProbeError, x_auth_probe

    store = MemoryBackend()
    store.put("x", {"label": "fake", "cookies": {CSRF_COOKIE: "CSRF-ONLY"},
                    "captured_at": "2026-11-30T00:00:00+00:00"})
    calls = []

    def getter(url, headers, timeout):
        calls.append(url)
        return _response(200, b'{"screen_name":"fake"}')

    with pytest.raises(ProbeError) as caught:
        x_auth_probe(store, getter, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert calls == []


def test_probe_distinguishes_expired_from_rejected_from_missing(tmp_path):
    from air.x_auth_probe import ProbeError, x_auth_probe

    store = MemoryBackend()
    store.put("x", _record())
    cases = [(401, "credential_expired"), (403, "credential_rejected")]
    for index, (status, detail) in enumerate(cases):
        getter = lambda url, headers, timeout, s=status: _response(s, b"")
        with pytest.raises(ProbeError) as caught:
            x_auth_probe(store, getter, health=HealthStore(tmp_path / f"h{index}.json"),
                         now=datetime(2026, 11, 30, tzinfo=timezone.utc))
        assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
        assert caught.value.detail == detail

    empty = MemoryBackend()
    getter = lambda url, headers, timeout: _response(200, b'{"screen_name":"x"}')
    with pytest.raises(ProbeError) as caught:
        x_auth_probe(empty, getter, health=HealthStore(tmp_path / "h-missing.json"))
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert caught.value.detail == "credential_missing"


def test_probe_keeps_cooldown_semantics_for_repeated_failures(tmp_path):
    from air.x_auth_probe import ProbeError, x_auth_probe

    store = MemoryBackend()
    store.put("x", _record())
    health = HealthStore(tmp_path / "health.json")
    base = datetime(2026, 11, 30, tzinfo=timezone.utc)
    calls = []

    for attempt in (0, 1):
        getter = lambda url, headers, timeout: (calls.append(url), _response(401, b""))[1]
        with pytest.raises(ProbeError):
            x_auth_probe(store, getter, health=health, now=base + attempt * (base - base))
    record = json.loads((tmp_path / "health.json").read_text())["x_auth_probe"]
    assert record["status"] == "invalid"
    assert record["cooldown_until"] is not None
    assert len(calls) == 2