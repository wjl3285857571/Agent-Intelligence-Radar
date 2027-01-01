import json
import os
import subprocess
import sys

from air.research.environment import (
    classify_probe_result,
    probe_environment,
    render_environment,
)
from air.research.projects import _classify_error, _gap_kind


def test_environment_probe_separates_public_bridge_dependencies_and_scopes():
    report = probe_environment(
        environ={"AIR_CONFIG": "/tmp/x.toml"},
        system="Linux", machine="x86_64", release="6.8", python_version="3.12.0",
        which=lambda name: name == "ffmpeg",
        module_exists=lambda name: False,
    )
    assert report["probe_mode"] == "offline_local"
    assert report["runtime"]["environment_kind"] == "linux"
    assert report["runtime"]["muse_vm_verified"] is False
    assert report["personal_bridge"]["configured"] is False
    assert report["dependencies"]["ffmpeg"] is True and report["dependencies"]["yt-dlp"] is False
    gh = report["platforms"]["github"]
    assert gh["search"]["status"] == "public_ready" and gh["body"]["status"] == "public_ready"
    x = report["platforms"]["x"]
    assert x["search"]["status"] == "public_ready"
    assert x["comments"]["status"] == "public_ready_bridge_optional"
    douyin = report["platforms"]["douyin"]
    assert douyin["search"]["status"] == "needs_bridge" and douyin["comments"]["status"] == "needs_bridge"
    yt = report["platforms"]["youtube"]
    assert yt["search"]["status"] == "missing_dependency"
    assert yt["subtitles"]["mode"] == "optional_dependency"
    with_tool = probe_environment(environ={}, system="Linux", which=lambda name: name == "yt-dlp",
                                  module_exists=lambda name: False)
    assert with_tool["platforms"]["youtube"]["subtitles"]["status"] == "dependency_present_unverified"
    rendered = render_environment(report)
    assert "离线探测" in rendered and "真实 Muse VM 已验证：False" in rendered
    assert json.loads(render_environment(report, as_json=True))["schema"] == "air.research.environment.v1"


def test_environment_probe_bridge_presence_never_prints_command_values():
    secret = "bash /private/path/with-token-value/bridge.sh --cookie=abc"
    report = probe_environment(environ={"AIR_BROWSER_CMD": secret, "AIR_BROWSER_CMD_REDDIT": "redcurl"},
                               system="Darwin", machine="arm64", release="25.0")
    assert report["personal_bridge"]["configured"] is True
    assert report["personal_bridge"]["configured_variables"] == ["AIR_BROWSER_CMD", "AIR_BROWSER_CMD_REDDIT"]
    assert report["runtime"]["environment_kind"] == "macos"
    assert report["platforms"]["douyin"]["search"]["status"] == "bridge_configured_unverified"
    encoded = json.dumps(report, ensure_ascii=False)
    assert "bridge.sh" not in encoded and "cookie=abc" not in encoded and "redcurl" not in encoded


def test_probe_failure_classes_do_not_infer_datacenter_ip_ban():
    cases = [
        (ModuleNotFoundError("No module named 'yt_dlp'"), "missing_dependency", "NEED_DEPENDENCY"),
        (RuntimeError("NEED_CONFIG: 未配置浏览器桥"), "missing_config", "NEED_CONFIG"),
        (RuntimeError("NEED_CREDENTIAL: 请先登录"), "login_required", "NEED_CREDENTIAL"),
        (RuntimeError("HTTP 403 Forbidden"), "blocked_403", "PLATFORM_BLOCKED"),
        (RuntimeError("HTTP 429 Too Many Requests"), "rate_limited_429", "RATE_LIMITED"),
        (RuntimeError("EMPTY_RESULT: no results"), "empty_result", "EMPTY_RESULT"),
    ]
    for exc, status, error_class in cases:
        result = classify_probe_result(exception=exc)
        assert result["status"] == status and result["error_class"] == error_class
        assert result["ip_ban_inferred"] is False
    blocked = classify_probe_result(exception=RuntimeError("HTTP 403"))
    assert "不能断言机房 IP 被封" in blocked["detail"]
    assert classify_probe_result(None)["status"] == "ok"
    # Project coverage ledger distinguishes the same failure classes.
    assert _classify_error(ModuleNotFoundError("No module named 'x'"))[0] == "NEED_DEPENDENCY"
    assert _gap_kind("NEED_DEPENDENCY") == "missing_dependency"
    assert _classify_error(RuntimeError("HTTP 403 for url"))[0] == "PLATFORM_BLOCKED"
    assert _gap_kind("PLATFORM_BLOCKED") == "access_denied"
    assert _classify_error(RuntimeError("HTTP 429 for url"))[0] == "RATE_LIMITED"
    assert _classify_error(RuntimeError("请先登录后查看"))[0] == "NEED_CREDENTIAL"
    assert _gap_kind("NEED_CREDENTIAL") == "login_required"


def test_env_probe_cli_is_offline_and_redacts_environment(tmp_path):
    env = dict(os.environ)
    env["AIR_CONFIG"] = str(tmp_path / "missing.toml")
    env["AIR_BROWSER_CMD"] = "secret-bridge-token-should-not-appear"
    env.pop("AIR_BROWSER_CMD_REDDIT", None)
    proc = subprocess.run([sys.executable, "-B", "-m", "air", "research", "--env-probe", "--json"],
                          capture_output=True, text=True, env=env, timeout=30)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["schema"] == "air.research.environment.v1"
    assert "secret-bridge-token-should-not-appear" not in proc.stdout
    assert payload["personal_bridge"]["configured"] is True
