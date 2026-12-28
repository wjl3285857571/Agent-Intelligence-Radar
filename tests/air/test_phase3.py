import json
import shlex
import sys
from datetime import datetime

import pytest

from air.errors import ErrorClass
from air.health import HealthStore
from air.models import Candidate
from air.registry import AllChannelsFailed, run_chain


def _driver(tmp_path, payload, *, sleep=False):
    script = tmp_path / "driver.py"
    script.write_text(
        "import json, sys\n"
        + ("import time; time.sleep(0.1)\n" if sleep else "")
        + f"print(json.dumps({payload!r}))\n",
        encoding="utf-8",
    )
    return [sys.executable, str(script)]


def test_browser_fetch_returns_contract_and_metadata(tmp_path):
    from air.fetch import BrowserFetchResult
    from air.fetch.browser import browser_fetch

    url = "https://x.com/user/status/123"
    result = browser_fetch(url, {"command": _driver(tmp_path, {
        "text": "full text", "final_url": url, "complete": True,
        "login_required": False, "truncated": False,
    })})
    assert isinstance(result, BrowserFetchResult)
    assert result.url == url
    assert result.final_url == url
    assert result.text == "full text"
    assert result.complete is True
    assert result.channel == "x_browser"
    datetime.fromisoformat(result.fetched_at)
    assert result.meta["text_len"] == len(result.text)


@pytest.mark.parametrize("payload, error_class, detail", [
    ({"text": "", "complete": True}, ErrorClass.EMPTY_RESULT, None),
    ({"text": "partial", "complete": False}, ErrorClass.UPSTREAM_BROKEN, "truncated_text"),
    ({"text": "Sign in to X", "complete": True}, ErrorClass.NEED_CREDENTIAL, None),
    ({"text": "partial", "complete": True, "truncated": True}, ErrorClass.UPSTREAM_BROKEN, "truncated_text"),
])
def test_browser_fetch_rejects_empty_login_and_truncated_content(tmp_path, payload, error_class, detail):
    from air.fetch.browser import browser_fetch

    with pytest.raises(Exception) as caught:
        browser_fetch("https://x.com/user/status/123", {"command": _driver(tmp_path, payload)})
    assert getattr(caught.value, "error_class", None) == error_class.value
    if detail:
        assert detail in str(caught.value)
    assert not hasattr(caught.value, "text")


def test_browser_fetch_maps_invalid_url_and_missing_bridge_config(monkeypatch):
    from air.fetch.browser import browser_fetch

    monkeypatch.delenv("AIR_BROWSER_CMD", raising=False)
    with pytest.raises(Exception) as caught:
        browser_fetch("file:///etc/passwd", {})
    assert caught.value.error_class == ErrorClass.INPUT_ERROR.value
    with pytest.raises(Exception) as caught:
        browser_fetch("https://x.com/user/status/123", {})
    # 没配桥 = 缺配置，不是「上游坏了」，文案要点名该设哪个变量。
    assert caught.value.error_class == ErrorClass.NEED_CONFIG.value
    assert "AIR_BROWSER_CMD" in str(caught.value)


def test_browser_fetch_names_the_channel_specific_env_var(monkeypatch):
    from air.fetch.browser import browser_fetch

    monkeypatch.delenv("AIR_BROWSER_CMD_DOUYIN_DETAIL", raising=False)
    with pytest.raises(Exception) as caught:
        browser_fetch("https://www.douyin.com/video/1", {"command_env": "AIR_BROWSER_CMD_DOUYIN_DETAIL"})
    assert caught.value.error_class == ErrorClass.NEED_CONFIG.value
    assert "AIR_BROWSER_CMD_DOUYIN_DETAIL" in str(caught.value)


def test_browser_fetch_with_missing_executable_is_upstream_broken(monkeypatch):
    from air.fetch.browser import browser_fetch

    monkeypatch.setenv("AIR_BROWSER_CMD", "/nonexistent/air-browser-bridge-that-is-not-here")
    with pytest.raises(Exception) as caught:
        browser_fetch("https://x.com/user/status/123", {})
    # 配了桥但跑不起来 = 上游坏，语义保留；不能混进 NEED_CONFIG。
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert "browser_driver_unavailable" in str(caught.value)


def test_browser_fetch_times_out(tmp_path):
    from air.fetch.browser import browser_fetch

    with pytest.raises(Exception) as caught:
        browser_fetch("https://x.com/user/status/123", {
            "command": _driver(tmp_path, {"text": "late", "complete": True}, sleep=True)
        }, timeout=0.01)
    assert caught.value.error_class == ErrorClass.TIMEOUT.value


def test_registry_browser_is_last_and_records_success_and_failure(tmp_path):
    from air.registry import load_registry

    channels = load_registry()["actions"]["fetch_x_post"]["channels"]
    assert [row["id"] for row in channels][-1] == "x_browser"
    health = HealthStore(tmp_path / "health.json")
    calls = []
    outcome = run_chain("fetch_x_post", {
        "x_thread": lambda params: (_ for _ in ()).throw(RuntimeError("down")),
        "x_fxtwitter": lambda params: (_ for _ in ()).throw(RuntimeError("down")),
        "x_vxtwitter": lambda params: (_ for _ in ()).throw(RuntimeError("down")),
        "x_syndication": lambda params: (_ for _ in ()).throw(RuntimeError("down")),
        "x_browser": lambda params: calls.append("browser") or "full text",
    }, health=health)
    assert outcome.value == "full text"
    assert outcome.used_channel == "x_browser"
    assert calls == ["browser"]
    assert health.get("x_browser").last_success_at is not None

    failed_health = HealthStore(tmp_path / "failed-health.json")
    with pytest.raises(AllChannelsFailed):
        run_chain("fetch_x_post", {
            channel["id"]: (lambda params: (_ for _ in ()).throw(RuntimeError("down")))
            for channel in channels
        }, health=failed_health)
    assert failed_health.get("x_browser").last_failure_at is not None


def test_candidate_needs_browser_defaults_and_serializes():
    from dataclasses import asdict

    candidate = Candidate("x", "title", "https://x.com/a", "https://x.com/a", "author",
                          None, None, "ok", "test", "now", "query")
    assert candidate.needs_browser is False
    candidate.needs_browser = True
    assert asdict(candidate)["needs_browser"] is True


def test_browser_command_string_is_split_and_url_is_last_argument(tmp_path):
    from air.fetch.browser import browser_fetch

    script = tmp_path / "argv.py"
    script.write_text(
        "import json,sys\nprint(json.dumps({'text':sys.argv[-1],'final_url':sys.argv[-1],'complete':True}))\n",
        encoding="utf-8",
    )
    command = shlex.join([sys.executable, str(script)])
    url = "https://x.com/user/status/123"
    assert browser_fetch(url, {"command": command}).text == url


def test_browser_fetch_rejects_multiline_json(tmp_path):
    from air.fetch.browser import browser_fetch

    script = tmp_path / "multiline.py"
    script.write_text(
        "print('{\\\"text\\\":\\\"a\\\",\\\"complete\\\":true}\\n')\n"
        "print('{\\\"text\\\":\\\"b\\\",\\\"complete\\\":true}')\n",
        encoding="utf-8",
    )
    with pytest.raises(Exception) as caught:
        browser_fetch("https://x.com/user/status/123", {"command": [sys.executable, str(script)]})
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_browser_fetch_respects_error_class_from_nonzero_driver(tmp_path):
    from air.fetch.browser import browser_fetch

    script = tmp_path / "error_driver.py"
    script.write_text(
        "import json,sys\n"
        "print(json.dumps({'error_class':'NEED_CREDENTIAL','reason':'driver_login'}))\n"
        "sys.exit(3)\n",
        encoding="utf-8",
    )
    with pytest.raises(Exception) as caught:
        browser_fetch("https://x.com/user/status/123", {"command": [sys.executable, str(script)]})
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert "driver_login" in str(caught.value)


@pytest.fixture
def offline_x_sources(monkeypatch):
    from air import __main__

    def offline(url, params):
        raise RuntimeError("offline channel")

    monkeypatch.setattr("air.pipeline.fetch_x_thread", offline)
    monkeypatch.setattr(__main__, "fetch_x_mirror", offline)


def test_cli_fetch_uses_chain_and_emits_json(tmp_path, monkeypatch, capsys, offline_x_sources):
    from air import __main__

    driver = _driver(tmp_path, {"text": "full", "complete": True})
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join(driver))
    monkeypatch.setenv("AIR_HEALTH_PATH", str(tmp_path / "health.json"))
    monkeypatch.setattr(sys, "argv", ["air", "fetch", "https://x.com/u/status/1", "--json"])
    __main__.main()
    payload = json.loads(capsys.readouterr().out)
    assert payload["text"] == "full"
    assert payload["complete"] is True


def test_cli_fetch_reports_browser_error_and_nonzero_exit(tmp_path, monkeypatch, capsys, offline_x_sources):
    from air import __main__

    driver = _driver(tmp_path, {"text": "partial", "complete": False})
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join(driver))
    monkeypatch.setenv("AIR_HEALTH_PATH", str(tmp_path / "health.json"))
    monkeypatch.setattr(sys, "argv", ["air", "fetch", "https://x.com/u/status/1"])
    with pytest.raises(SystemExit) as caught:
        __main__.main()
    assert caught.value.code != 0
    assert "UPSTREAM_BROKEN" in capsys.readouterr().err
