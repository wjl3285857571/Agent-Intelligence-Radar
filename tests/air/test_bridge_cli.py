"""桥进程入口：stdin/stdout 契约、错误分类、``AIR_BRIDGE_CMD`` 子进程走通（离线）。

真实浏览器不在这里跑：``execute`` 被换成假实现；需要真浏览器的验证在报告里记。
"""

import importlib
import io
import json
import os
import pathlib
import shlex
import subprocess
import sys

import pytest

from air.bridge import cli, config
from air.bridge.errors import BridgeError

REPO = pathlib.Path(__file__).resolve().parents[2]
BRIDGES = REPO / "examples" / "browser_bridge"


@pytest.fixture(autouse=True)
def _clean_bridge_env(monkeypatch):
    for key in (config.BRIDGE_CMD_ENV, config.BRIDGE_BIN_ENV, config.MODE_ENV,
                config.PROFILE_ENV, config.CDP_URL_ENV, config.CHANNEL_ENV,
                "AIR_BRIDGE_DEBUG"):
        monkeypatch.delenv(key, raising=False)


def _payload_from(stdout):
    lines = [line for line in stdout.splitlines() if line.strip()]
    assert len(lines) == 1, lines
    assert lines[0].startswith("__AIR_JSON__")
    return json.loads(lines[0][len("__AIR_JSON__"):])


# --- 进程入口：一行标记 JSON -------------------------------------------------


def test_run_prints_exactly_one_marked_json_line(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("return 42;"))
    monkeypatch.setattr(cli, "execute",
                        lambda source, **kwargs: {"ok": True, "result": 42})

    code = cli.main(["run"])

    captured = capsys.readouterr()
    assert code == 0
    assert _payload_from(captured.out) == {"ok": True, "result": 42}
    assert captured.err == ""


def test_empty_stdin_is_input_error_without_running_anything(monkeypatch, capsys):
    called = []
    monkeypatch.setattr(sys, "stdin", io.StringIO("   \n"))
    monkeypatch.setattr(cli, "execute", lambda *a, **k: called.append(1))

    code = cli.main(["run"])

    captured = capsys.readouterr()
    assert code == 1
    assert not called
    assert _payload_from(captured.out) == {
        "error_class": "INPUT_ERROR", "reason": "empty_script"}


def test_a_bridge_error_becomes_a_marked_error_line_plus_human_stderr(monkeypatch, capsys):
    def boom(source, **kwargs):
        raise BridgeError("UPSTREAM_BROKEN", "cdp_connect_failed",
                          "连不上调试端口 http://127.0.0.1:9222")

    monkeypatch.setattr(sys, "stdin", io.StringIO("return 1;"))
    monkeypatch.setattr(cli, "execute", boom)

    code = cli.main(["run"])

    captured = capsys.readouterr()
    assert code == 1
    assert _payload_from(captured.out) == {
        "error_class": "UPSTREAM_BROKEN", "reason": "cdp_connect_failed"}
    assert captured.err.startswith("UPSTREAM_BROKEN: ")
    assert "9222" in captured.err
    assert "Traceback" not in captured.err


def test_an_unexpected_exception_is_still_a_structured_failure(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("return 1;"))
    monkeypatch.setattr(cli, "execute", lambda *a, **k: 1 / 0)

    code = cli.main(["run"])

    captured = capsys.readouterr()
    assert code == 1
    assert _payload_from(captured.out)["error_class"] == "UPSTREAM_BROKEN"
    assert "Traceback" not in captured.err


def test_debug_env_opt_in_shows_the_traceback(monkeypatch, capsys):
    monkeypatch.setenv("AIR_BRIDGE_DEBUG", "1")
    monkeypatch.setattr(sys, "stdin", io.StringIO("return 1;"))
    monkeypatch.setattr(cli, "execute", lambda *a, **k: 1 / 0)

    cli.main(["run"])

    assert "Traceback" in capsys.readouterr().err


# --- 配置层错误也被收成桥错误 ------------------------------------------------


def test_need_config_errors_keep_their_class_and_text():
    from air.config import NeedConfigError

    error = cli.as_bridge_error(NeedConfigError("浏览器桥未安装"))

    assert error.error_class == "NEED_CONFIG"
    assert "浏览器桥未安装" in str(error)


# --- 没装 Playwright：能照做的安装命令，不是 traceback ----------------------


def _hide_playwright(monkeypatch):
    for name in [name for name in sys.modules
                 if name == "playwright" or name.startswith("playwright.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(
        sys, "path", [entry for entry in sys.path if "site-packages" not in entry])
    importlib.invalidate_caches()


def test_load_async_api_without_playwright_is_need_config_with_commands(monkeypatch):
    _hide_playwright(monkeypatch)
    from air.bridge import playwright

    with pytest.raises(BridgeError) as caught:
        playwright.load_async_api()

    detail = str(caught.value)
    assert caught.value.error_class == "NEED_CONFIG"
    assert caught.value.reason == "playwright_not_installed"
    assert "pip install playwright" in detail
    assert "playwright install chromium" in detail


def test_cli_without_playwright_tells_you_what_to_run(monkeypatch, capsys):
    _hide_playwright(monkeypatch)
    monkeypatch.setattr(sys, "stdin", io.StringIO("return 1;"))

    code = cli.main(["run"])

    captured = capsys.readouterr()
    assert code == 1
    assert _payload_from(captured.out)["error_class"] == "NEED_CONFIG"
    assert captured.err.startswith("NEED_CONFIG: ")
    assert "pip install playwright" in captured.err
    assert "playwright install chromium" in captured.err
    assert "Traceback" not in captured.err


# --- 实现分派 ----------------------------------------------------------------


def test_execute_dispatches_to_playwright_by_default(monkeypatch, tmp_path):
    calls = []
    from air.bridge import playwright

    monkeypatch.setattr(
        playwright, "run_js",
        lambda source, **kwargs: calls.append(("playwright", source, kwargs)) or {"ok": True})

    cli.execute("return 1;")

    assert calls and calls[0][0] == "playwright"
    assert calls[0][1] == "return 1;"
    assert calls[0][2]["profile"].endswith("/.air/browser-profile")
    assert "ignore_https_errors" not in calls[0][2]


def test_execute_forwards_opt_in_ignore_https_errors(monkeypatch, tmp_path):
    calls = []
    from air.bridge import playwright

    monkeypatch.setenv("AIR_BROWSER_IGNORE_HTTPS_ERRORS", "1")
    monkeypatch.setattr(
        playwright, "run_js",
        lambda source, **kwargs: calls.append(kwargs) or {"ok": True})

    cli.execute("return 1;")

    assert calls and calls[0]["ignore_https_errors"] is True
    assert "--ignore-certificate-errors" not in playwright._launch_args(False)
    assert "--ignore-certificate-errors" in playwright._launch_args(True)


def test_execute_dispatches_to_cdp_when_configured(monkeypatch, tmp_path):
    calls = []
    from air.bridge import cdp

    monkeypatch.setattr(
        cdp, "run_js",
        lambda source, **kwargs: calls.append(("cdp", source, kwargs)) or {"ok": True})
    cli.execute("return 1;", mode="cdp", cdp_url="http://127.0.0.1:9555")

    assert calls and calls[0][0] == "cdp"
    assert calls[0][2]["cdp_url"] == "http://127.0.0.1:9555"


def test_cli_accepts_mode_flag_over_config(monkeypatch, capsys):
    seen = {}

    def fake(source, **kwargs):
        seen.update(kwargs)
        return {"ok": True}

    from air.bridge import cdp
    monkeypatch.setattr(cdp, "run_js", fake)
    monkeypatch.setattr(sys, "stdin", io.StringIO("return 1;"))

    code = cli.main(["run", "--mode", "cdp", "--cdp-url", "http://127.0.0.1:9444"])

    assert code == 0
    assert seen["cdp_url"] == "http://127.0.0.1:9444"


def test_unknown_cdp_method_is_rejected_by_the_session():
    pytest.importorskip("playwright")
    from air.bridge.playwright import _Session

    session = _Session(content_page=object())
    with pytest.raises(BridgeError) as caught:
        import asyncio
        asyncio.run(session.call({"op": "cdp", "method": "Runtime.evaluate",
                                  "params": {"expression": "1"}}))
    assert caught.value.reason == "unsupported_cdp_method"


# --- 假 bridge 可执行文件：AIR_BRIDGE_CMD 子进程协议层走通 -------------------

_FAKE_BRIDGE = r'''#!__PYTHON__
import json, os, pathlib, sys
dump = pathlib.Path(os.environ["FAKE_BRIDGE_DIR"])
dump.joinpath("js.txt").write_text(sys.stdin.read(), encoding="utf-8")
dump.joinpath("ran").write_text("1", encoding="utf-8")
print("__AIR_JSON__" + json.dumps({"results": [], "complete": True,
                                   "login_required": False, "blocked": False,
                                   "truncated": False, "final_url": ""}))
'''


def test_a_fake_bridge_executable_satisfies_the_protocol(tmp_path):
    """子进程层：stdin 收到脚本 JS，stdout 一行标记 JSON —— 不需要 Ego Lite。"""
    dump = tmp_path / "dump"
    dump.mkdir()
    bridge = tmp_path / "fake_bridge"
    bridge.write_text(_FAKE_BRIDGE.replace("__PYTHON__", sys.executable), encoding="utf-8")
    bridge.chmod(0o755)

    env = dict(os.environ)
    env.pop("AIR_BRIDGE_BIN", None)
    env["AIR_BRIDGE_CMD"] = shlex.join([sys.executable, str(bridge)])
    env["FAKE_BRIDGE_DIR"] = str(dump)

    result = subprocess.run(
        ["bash", str(BRIDGES / "keyword_search.sh"),
         "https://www.douyin.com/search/%E5%92%96%E5%95%A1"],
        env=env, capture_output=True, text=True, timeout=30)

    assert (dump / "ran").exists(), result.stderr
    assert "taskSpace" in (dump / "js.txt").read_text(encoding="utf-8")
    payload = json.loads(result.stdout)
    assert payload["complete"] is True
    assert payload["results"] == []


# --- air.bridge command：把三级优先变成一行可执行命令 -----------------------


def test_command_subcommand_prints_the_air_bridge_cmd_when_set(monkeypatch, capsys):
    monkeypatch.setenv("AIR_BRIDGE_CMD", "node /tmp/bridge.mjs --port 9222")

    code = cli.main(["command"])

    assert code == 0
    assert capsys.readouterr().out.strip() == "node /tmp/bridge.mjs --port 9222"


def test_command_subcommand_defaults_to_the_builtin_playwright_cli(monkeypatch, capsys):
    code = cli.main(["command"])

    assert code == 0
    assert capsys.readouterr().out.strip() == shlex.join(config.BUILTIN_COMMAND)


def test_the_builtin_command_is_importable_without_a_browser():
    """默认命令就是这个包：--help 不该启动浏览器，也不该要求 Playwright。"""
    result = subprocess.run(
        [sys.executable, "-m", "air.bridge", "--help"],
        cwd=str(REPO), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0
    assert "run" in result.stdout
