"""v0.2.0 卡 A：12 条通道的探针 + 两条取数修复的离线契约。

全部离线：网络走 monkeypatch，子进程走 stub，真实取数证据在
``docs/channel-status.md``（那份文件记录的是实跑命令与输出摘要）。
"""

import json
import subprocess

import pytest

from air import adapters
from air.registry import load_registry


CHANNEL_PROBES = {
    ("read_web", "generic_http"): "generic_http",
    ("search_github", "github_rest"): "github_rate_limit",
    ("fetch_v2ex", "v2ex_direct"): "v2ex_hot",
    ("fetch_v2ex", "v2ex_proxy"): "v2ex_proxy_hot",
    ("fetch_podcast", "xiaoyuzhou_http"): "xiaoyuzhou_episode",
    ("fetch_zhihu", "zhihu_guest"): "bridge_command",
    ("search_zhihu", "zhihu_search"): "bridge_command",
    ("search_weibo", "weibo_guest"): "bridge_command",
    ("fetch_weibo", "weibo_detail"): "bridge_command",
    ("fetch_weibo", "weibo_http"): "weibo_http_status",
    ("search_xueqiu", "xueqiu_search"): "bridge_command",
    ("fetch_subtitle", "ytdlp_subtitle"): "ytdlp_subtitle",
}


def _channel(action, channel_id):
    for channel in load_registry()["actions"][action]["channels"]:
        if channel["id"] == channel_id:
            return channel
    raise AssertionError(f"{action}/{channel_id} is not registered")


def test_every_card_a_channel_declares_a_registered_probe():
    """12 条通道都必须挂上真实探针，且探针名真的在 PROBES 里。"""
    for (action, channel_id), probe_name in CHANNEL_PROBES.items():
        channel = _channel(action, channel_id)
        assert channel["probe"] == probe_name, (action, channel_id)
        assert probe_name in adapters.PROBES, probe_name


def test_probe_failures_carry_the_air_error_taxonomy():
    """探针失败要带 error_class，doctor 才不会把上游问题标成 INPUT_ERROR。"""
    error = adapters.ProbeError("upstream said no", "NEED_CREDENTIAL")
    assert error.error_class == "NEED_CREDENTIAL"
    assert str(error) == "upstream said no"


# --------------------------------------------------------------------- HTTP 探针


def test_generic_http_probe_reports_extracted_characters(monkeypatch):
    from air import pipeline

    monkeypatch.setattr(pipeline, "_read_web",
                        lambda url, params: {"url": url, "text": "hello world", "complete": True})
    ok, detail = adapters.generic_http(5, _channel("read_web", "generic_http"))
    assert ok is True
    assert "11 characters" in detail


def test_generic_http_probe_fails_loudly_on_an_empty_page(monkeypatch):
    from air import pipeline

    monkeypatch.setattr(pipeline, "_read_web",
                        lambda url, params: {"url": url, "text": "", "complete": True})
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.generic_http(5, _channel("read_web", "generic_http"))
    assert excinfo.value.error_class == "EMPTY_RESULT"


def test_github_probe_requires_a_search_quota(monkeypatch):
    payload = {"resources": {"search": {"remaining": 9, "limit": 10}}}
    monkeypatch.setattr(adapters, "_http_get",
                        lambda url, timeout, headers=None: json.dumps(payload).encode())
    ok, detail = adapters.github_rate_limit(
        5, _channel("search_github", "github_rest"))
    assert ok is True
    assert "remaining=9" in detail


def test_github_probe_rejects_a_payload_without_quota(monkeypatch):
    monkeypatch.setattr(adapters, "_http_get",
                        lambda url, timeout, headers=None: b'{"message": "rate limited"}')
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.github_rate_limit(5, _channel("search_github", "github_rest"))
    assert excinfo.value.error_class == "UPSTREAM_BROKEN"


def test_v2ex_direct_probe_needs_a_topic(monkeypatch):
    monkeypatch.setattr(adapters, "_http_get",
                        lambda url, timeout, headers=None: b'[{"id": 1, "title": "t"}]')
    ok, detail = adapters.v2ex_hot(5, _channel("fetch_v2ex", "v2ex_direct"))
    assert ok is True
    assert "1 topics" in detail

    monkeypatch.setattr(adapters, "_http_get", lambda url, timeout, headers=None: b"[]")
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.v2ex_hot(5, _channel("fetch_v2ex", "v2ex_direct"))
    assert excinfo.value.error_class == "EMPTY_RESULT"


def test_v2ex_proxy_probe_unwraps_the_reader_proxy_envelope(monkeypatch):
    body = ("Title: \n\nURL Source: https://www.v2ex.com/api/topics/hot.json\n\n"
            'Markdown Content:\n[{"id": 7, "title": "hot"}]').encode()
    monkeypatch.setattr(adapters, "_http_get", lambda url, timeout, headers=None: body)
    ok, detail = adapters.v2ex_proxy_hot(5, _channel("fetch_v2ex", "v2ex_proxy"))
    assert ok is True
    assert "1 topics" in detail


def test_v2ex_node_probes_read_the_node_from_both_transports(monkeypatch):
    body = json.dumps({"name": "python", "title": "Python"}).encode()
    monkeypatch.setattr(adapters, "_http_get", lambda url, timeout, headers=None: body)
    ok, detail = adapters.v2ex_node(5, _channel("fetch_v2ex_node", "v2ex_direct"))
    assert ok is True and "python" in detail

    wrapped = ("Title: \n\nURL Source: https://www.v2ex.com/api/nodes/show.json\n\n"
               'Markdown Content:\n{"name": "qna"}').encode()
    monkeypatch.setattr(adapters, "_http_get", lambda url, timeout, headers=None: wrapped)
    ok, detail = adapters.v2ex_proxy_node(5, _channel("fetch_v2ex_node", "v2ex_proxy"))
    assert ok is True and "qna" in detail


def test_v2ex_node_probe_rejects_an_empty_payload(monkeypatch):
    monkeypatch.setattr(adapters, "_http_get",
                        lambda url, timeout, headers=None: b'{"title": "no name"}')
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.v2ex_node(5, _channel("fetch_v2ex_node", "v2ex_direct"))
    assert excinfo.value.error_class == "EMPTY_RESULT"


def test_xiaoyuzhou_probe_requires_the_ssr_payload(monkeypatch):
    monkeypatch.setattr(adapters, "_http_get",
                        lambda url, timeout, headers=None: b'<script id="__NEXT_DATA__">episode</script>')
    ok, _detail = adapters.xiaoyuzhou_episode(5, _channel("fetch_podcast", "xiaoyuzhou_http"))
    assert ok is True

    monkeypatch.setattr(adapters, "_http_get", lambda url, timeout, headers=None: b"<html></html>")
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.xiaoyuzhou_episode(5, _channel("fetch_podcast", "xiaoyuzhou_http"))
    assert excinfo.value.error_class == "UPSTREAM_BROKEN"


def test_weibo_http_probe_names_the_visitor_wall_as_a_credential_need(monkeypatch):
    monkeypatch.delenv("AIR_BROWSER_CMD_WEIBO_DETAIL", raising=False)
    monkeypatch.delenv("AIR_BROWSER_CMD", raising=False)
    monkeypatch.setattr(adapters, "_http_get",
                        lambda url, timeout, headers=None: b"<title>Sina Visitor System</title>")
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.weibo_http_status(5, _channel("fetch_weibo", "weibo_http"))
    assert excinfo.value.error_class == "NEED_CREDENTIAL"


def test_weibo_http_probe_reports_ok_when_the_browser_fallback_is_configured(monkeypatch, tmp_path):
    """访客墙 + 桥已配置 = 走浏览器兜底（2026-12-03 确定的例外口径），不是失败。"""
    script = tmp_path / "weibo_detail.sh"
    script.write_text("#!/bin/bash\n", encoding="utf-8")
    monkeypatch.setenv("AIR_BROWSER_CMD_WEIBO_DETAIL", f"bash {script}")
    monkeypatch.setattr(adapters, "_http_get",
                        lambda url, timeout, headers=None: b"<title>Sina Visitor System</title>")
    ok, detail = adapters.weibo_http_status(5, _channel("fetch_weibo", "weibo_http"))
    assert ok is True
    assert "走浏览器兜底" in detail
    assert "visitor wall" in detail


def test_ytdlp_probe_reads_the_subtitle_list(monkeypatch):
    stdout = ("[info] Available subtitles for dQw4w9WgXcQ:\n"
              "Language  Name      Formats\n"
              "en        English   vtt, ttml\n"
              "zh-Hans   中文（简体） vtt\n")
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout, ""))
    ok, detail = adapters.ytdlp_subtitle(5, _channel("fetch_subtitle", "ytdlp_subtitle"))
    assert ok is True
    assert "2 subtitle tracks" in detail


def test_ytdlp_probe_reports_the_real_reason_when_the_listing_fails(monkeypatch):
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "ERROR: 429"))
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.ytdlp_subtitle(5, _channel("fetch_subtitle", "ytdlp_subtitle"))
    assert excinfo.value.error_class == "UPSTREAM_BROKEN"
    assert "429" in str(excinfo.value)


# ------------------------------------------------------------- 浏览器桥配置探针


def test_bridge_probe_is_need_config_without_a_configured_command(monkeypatch):
    monkeypatch.delenv("AIR_BROWSER_CMD_WEIBO_GUEST", raising=False)
    monkeypatch.delenv("AIR_BROWSER_CMD", raising=False)
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.bridge_command(5, _channel("search_weibo", "weibo_guest"))
    assert excinfo.value.error_class == "NEED_CONFIG"
    assert "AIR_BROWSER_CMD_WEIBO_GUEST" in str(excinfo.value)
    assert "weibo_guest.sh" in str(excinfo.value)


def test_bridge_probe_accepts_a_script_that_exists(monkeypatch, tmp_path):
    script = tmp_path / "weibo_detail.sh"
    script.write_text("#!/bin/bash\n", encoding="utf-8")
    monkeypatch.setenv("AIR_BROWSER_CMD_WEIBO_DETAIL", f"bash {script}")
    ok, detail = adapters.bridge_command(5, _channel("fetch_weibo", "weibo_detail"))
    assert ok is True
    assert "weibo_detail.sh" in detail
    assert "docs/channel-status.md" in detail


def test_bridge_probe_falls_back_to_the_shared_variable(monkeypatch, tmp_path):
    script = tmp_path / "zhihu_guest.sh"
    script.write_text("#!/bin/bash\n", encoding="utf-8")
    monkeypatch.delenv("AIR_BROWSER_CMD_ZHIHU_GUEST", raising=False)
    monkeypatch.setenv("AIR_BROWSER_CMD", f"bash {script}")
    ok, _detail = adapters.bridge_command(5, _channel("fetch_zhihu", "zhihu_guest"))
    assert ok is True


def test_bridge_probe_fails_when_the_script_is_gone(monkeypatch, tmp_path):
    monkeypatch.setenv("AIR_BROWSER_CMD_XUEQIU_SEARCH", f"bash {tmp_path / 'nope.sh'}")
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.bridge_command(5, _channel("search_xueqiu", "xueqiu_search"))
    assert excinfo.value.error_class == "NEED_CONFIG"


# ------------------------------------------------ 取数修复：字幕部分成功也算成功


def _fake_ytdlp(monkeypatch, tmp_path, *, write_vtt, returncode=0, stderr=""):
    def run(argv, **kwargs):
        if write_vtt:
            output = argv[argv.index("--output") + 1]
            path = output.replace("%(ext)s", "en.vtt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nhello subtitle\n")
        return subprocess.CompletedProcess(argv, returncode, "", stderr)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/yt-dlp")


def test_subtitle_fetch_keeps_the_track_that_did_arrive(monkeypatch, tmp_path):
    """yt-dlp 因某个语种 429 退出 1，但英文轨已落盘 → 仍然算取到字幕。"""
    from air import pipeline

    _fake_ytdlp(monkeypatch, tmp_path, write_vtt=True, returncode=1,
                stderr="ERROR: Unable to download video subtitles for 'zh-Hans': HTTP Error 429")
    result = pipeline._fetch_subtitle("https://www.youtube.com/watch?v=dQw4w9WgXcQ", {})
    assert result["text"] == "hello subtitle"
    assert result["complete"] is True


def test_subtitle_fetch_still_fails_when_no_track_arrives(monkeypatch, tmp_path):
    from air import pipeline

    _fake_ytdlp(monkeypatch, tmp_path, write_vtt=False, returncode=1,
                stderr="ERROR: Unable to download video subtitles: HTTP Error 429")
    with pytest.raises(pipeline.PipelineError) as excinfo:
        pipeline._fetch_subtitle("https://www.youtube.com/watch?v=dQw4w9WgXcQ", {})
    assert excinfo.value.error_class == "EMPTY_RESULT"
    assert "429" in str(excinfo.value)
