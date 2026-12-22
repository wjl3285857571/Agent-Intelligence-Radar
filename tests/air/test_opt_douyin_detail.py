"""O3 · 抖音详情抓取通道（channel ``douyin_detail``）。

全部离线：桥脚本用假 driver 顶替，不发任何真实请求。
"""

import json
import shlex
import sys
from pathlib import Path

import pytest
import yaml

from air.errors import ErrorClass
from air.registry import load_registry


def _driver(tmp_path, payload, exit_code=0):
    driver = tmp_path / "douyin_detail_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(payload)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return driver


def _payload(**overrides):
    payload = {
        "text": "AI智能体面试：如何设计长期记忆系统",
        "title": "AI智能体面试",
        "author": "小哲大模型AI",
        "aweme_id": "7686522193719122929",
        "duration_ms": 279637,
        "statistics": {"digg_count": 27, "comment_count": 0, "share_count": 3},
        "media": {"video_urls": ["https://v26-web.douyinvod.com/x/video.mp4"],
                  "music_urls": ["https://lf26-music-east.douyinstatic.com/obj/m.mp3"]},
        "final_url": "https://www.douyin.com/video/7686522193719122929",
        "login_required": False,
        "blocked": False,
        "truncated": False,
        "complete": True,
        "captured": 1,
    }
    payload.update(overrides)
    return payload


VIDEO_URL = "https://www.douyin.com/video/7686522193719122929"


# ---------------------------------------------------------------- 注册表


def test_registry_declares_the_douyin_detail_fetch_action():
    registry = load_registry()
    action = registry["actions"]["fetch_douyin_detail"]
    assert action["kind"] == "fetch"
    assert action["platform"] == "douyin"
    # 链序：免登录分享页先，浏览器详情桥兜底（2026-12-06 卡D 改动）。
    assert [channel["id"] for channel in action["channels"]] == ["douyin_share", "douyin_detail"]
    detail_params = action["channels"][1]["params"]
    assert detail_params["command_env"] == "AIR_BROWSER_CMD_DOUYIN_DETAIL"
    assert detail_params["transcribe"] is False
    assert action["channels"][0]["probe"] == "douyin_share"


def test_douyin_detail_is_now_a_fetchable_platform_in_the_registry():
    """O3 接入详情通道后，抖音在 platform_fetch 段不再是不可抓取平台。"""
    from air.fetchability import platform_fetchability

    assert platform_fetchability("douyin") == "ok"


# ---------------------------------------------------------------- URL 判定


def test_kind_for_input_recognises_douyin_video_urls_only():
    from air.fetch.douyin import kind_for_input

    assert kind_for_input(VIDEO_URL) == "detail"
    assert kind_for_input("https://www.douyin.com/search/%E5%92%96%E5%95%A1") is None
    assert kind_for_input("https://example.com/video/1") is None
    assert kind_for_input("") is None


# ---------------------------------------------------------------- 抓取行为


def test_fetch_returns_description_text_media_and_statistics(monkeypatch, tmp_path):
    from air.fetch.douyin import fetch_douyin_detail

    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_DETAIL",
                       shlex.join([sys.executable, str(_driver(tmp_path, _payload()))]))

    result = fetch_douyin_detail(VIDEO_URL, {"timeout_s": 30})

    assert result["text"].startswith("AI智能体面试")
    assert result["title"] == "AI智能体面试"
    assert result["author"] == "小哲大模型AI"
    assert result["complete"] is True
    assert result["text_source"] == "detail_description"
    assert result["media"]["video_urls"] == ["https://v26-web.douyinvod.com/x/video.mp4"]
    assert result["statistics"]["digg_count"] == 27
    assert result["duration_ms"] == 279637


def test_fetch_maps_a_login_wall_to_need_credential(monkeypatch, tmp_path):
    from air.fetch.douyin import DouyinDetailError, fetch_douyin_detail

    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_DETAIL",
                       shlex.join([sys.executable, str(_driver(tmp_path, _payload(login_required=True)))]))

    with pytest.raises(DouyinDetailError) as caught:
        fetch_douyin_detail(VIDEO_URL, {"timeout_s": 30})
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_fetch_maps_a_challenge_page_to_platform_blocked(monkeypatch, tmp_path):
    from air.fetch.douyin import DouyinDetailError, fetch_douyin_detail

    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_DETAIL",
                       shlex.join([sys.executable, str(_driver(tmp_path, _payload(blocked=True)))]))

    with pytest.raises(DouyinDetailError) as caught:
        fetch_douyin_detail(VIDEO_URL, {"timeout_s": 30})
    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_fetch_maps_an_empty_detail_body_to_empty_result(monkeypatch, tmp_path):
    from air.fetch.douyin import DouyinDetailError, fetch_douyin_detail

    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_DETAIL",
                       shlex.join([sys.executable, str(_driver(tmp_path, _payload(text="   ")))]))

    with pytest.raises(DouyinDetailError) as caught:
        fetch_douyin_detail(VIDEO_URL, {"timeout_s": 30})
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_fetch_rejects_a_truncated_bridge_answer(monkeypatch, tmp_path):
    from air.fetch.douyin import DouyinDetailError, fetch_douyin_detail

    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_DETAIL",
                       shlex.join([sys.executable, str(_driver(tmp_path, _payload(truncated=True)))]))

    with pytest.raises(DouyinDetailError) as caught:
        fetch_douyin_detail(VIDEO_URL, {"timeout_s": 30})
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_fetch_passes_through_the_bridges_declared_error_class(monkeypatch, tmp_path):
    from air.fetch.douyin import DouyinDetailError, fetch_douyin_detail

    payload = {"error_class": "UPSTREAM_BROKEN", "reason": "no_detail_response_captured"}
    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_DETAIL",
                       shlex.join([sys.executable, str(_driver(tmp_path, payload))]))

    with pytest.raises(DouyinDetailError) as caught:
        fetch_douyin_detail(VIDEO_URL, {"timeout_s": 30})
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.reason == "no_detail_response_captured"


# ---------------------------------------------------------------- 媒体转写交接


def test_transcribe_enabled_hands_the_media_to_the_existing_asr_chain(monkeypatch, tmp_path):
    """transcribe=true 时，媒体直链交给 everything_distill.ingest.video.transcribe（既有音频转写链）。"""
    import air.fetch.douyin as douyin_module

    seen = {}

    def fake_transcribe_media(video_url, params=None):
        seen["video_url"] = video_url
        return "这是转写出来的逐字稿"

    monkeypatch.setattr(douyin_module, "transcribe_media", fake_transcribe_media)
    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_DETAIL",
                       shlex.join([sys.executable, str(_driver(tmp_path, _payload()))]))

    result = douyin_module.fetch_douyin_detail(VIDEO_URL, {"timeout_s": 30, "transcribe": True})

    assert seen["video_url"] == "https://v26-web.douyinvod.com/x/video.mp4"
    assert result["text"] == "这是转写出来的逐字稿"
    assert result["text_source"] == "audio_transcript"


def test_transcribe_media_accepts_the_cloud_asr_return_shape(monkeypatch, tmp_path):
    """Groq returns raw_text/segments, not the local leg's text key."""
    import everything_distill.ingest.video as video
    import air.fetch.douyin as douyin_module

    media = tmp_path / "douyin_media.mp4"
    media.write_bytes(b"media")
    monkeypatch.setattr(douyin_module, "_extract_audio_stream", lambda url, workdir: None)
    monkeypatch.setattr(douyin_module, "_download_media", lambda url, workdir: str(media))
    monkeypatch.setattr(
        video,
        "transcribe",
        lambda path, model, language: {
            "ok": True,
            "segments": [(0.0, "第一句"), (2.0, "第二句")],
            "raw_text": "[00:00:00] 第一句\n[00:00:02] 第二句",
            "asr": "groq-whisper",
            "model": model,
        },
    )

    assert douyin_module.transcribe_media("https://cdn.example/video.mp4", {}) == (
        "[00:00:00] 第一句\n[00:00:02] 第二句"
    )


def test_transcribe_disabled_keeps_the_description_text(monkeypatch, tmp_path):
    import air.fetch.douyin as douyin_module

    def fail_if_called(video_url, params=None):
        raise AssertionError("transcribe must stay off by default")

    monkeypatch.setattr(douyin_module, "transcribe_media", fail_if_called)
    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_DETAIL",
                       shlex.join([sys.executable, str(_driver(tmp_path, _payload()))]))

    result = douyin_module.fetch_douyin_detail(VIDEO_URL, {"timeout_s": 30})

    assert result["text_source"] == "detail_description"


# ---------------------------------------------------------------- 管线接线


def test_pipeline_fetches_douyin_candidates_through_the_detail_action(monkeypatch, tmp_path):
    import air.pipeline as pipeline
    from air.models import Candidate

    seen = {}

    def fake_run_chain(action, callables, **kwargs):
        seen["action"] = action
        seen["channels"] = list(callables)
        return type("Outcome", (), {
            "value": {"text": "描述正文", "complete": True, "title": "标题",
                      "media": {"video_urls": []}, "statistics": {}},
            "used_channel": "douyin_detail", "attempts": []})()

    monkeypatch.setattr(pipeline, "run_chain", fake_run_chain)
    candidate = Candidate("douyin", "标题", VIDEO_URL, VIDEO_URL, "作者", None, None,
                          "ok", "douyin_ego", "now", "q")

    result = pipeline.fetch_candidate(candidate)

    assert seen["action"] == "fetch_douyin_detail"
    # 两条通道都交给注册表链：免登录分享页先，浏览器详情桥兜底。
    assert seen["channels"] == ["douyin_share", "douyin_detail"]
    assert result["text"] == "描述正文"
    assert result["channel"] == "douyin_detail"


def test_cli_fetch_route_dispatches_douyin_video_urls_to_the_detail_action():
    from air.pipeline import FETCH_ROUTES

    route = next(route for route in FETCH_ROUTES if route["kind"] == "douyin")
    assert route["action"] == "fetch_douyin_detail"
    assert route["matches"](VIDEO_URL)
    assert not route["matches"]("https://example.com/video/1")


@pytest.mark.parametrize("source_fields", [
    {"text_source": "detail_description"},
    {"text_source": "audio_transcript"},
    {},
    {"text_source": ""},
])
def test_pipeline_archives_fetched_text_source(monkeypatch, tmp_path, source_fields):
    import air.pipeline as pipeline

    monkeypatch.setenv("AIR_HEALTH_PATH", str(tmp_path / "health.json"))
    monkeypatch.setattr(pipeline, "_discover", lambda **kw: pipeline._url_direct_candidates(
        "douyin", kw["query"], VIDEO_URL))
    # 分享页通道先跑；这里让它失败（离线、不触网），把断言落回详情通道。
    def share_unavailable(url, params):
        raise pipeline.PipelineError("share_page_shell", "UPSTREAM_BROKEN")

    monkeypatch.setattr(pipeline, "fetch_douyin_share", share_unavailable)
    monkeypatch.setattr(pipeline, "fetch_douyin_detail", lambda url, params: {
        "text": "待蒸馏正文", "complete": True, **source_fields})
    monkeypatch.setattr(pipeline, "_distill", lambda text, **kw: f"# 标题\n\n{text}")

    pipeline.run_pipeline(source="douyin", query="面试", output_dir=tmp_path, distill_depth="full")
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["errors"] == []
    archive, = manifest["archived"]
    _, front, body = (tmp_path / archive).read_text(encoding="utf-8").split("---\n", 2)
    metadata = yaml.safe_load(front)
    fetch, = manifest["fetches"]
    for record in (metadata, fetch):
        if source_fields.get("text_source"):
            assert record["text_source"] == source_fields["text_source"]
        else:
            assert "text_source" not in record
    assert body == "\n# 标题\n\n待蒸馏正文\n"


# ---------------------------------------------------------------- S4 下载限协议


def test_download_media_refuses_non_http_schemes_before_calling_curl(monkeypatch, tmp_path):
    """file:// / data:/ 空 scheme 一律不进 curl；返回 None，调用方保留描述正文。"""
    import air.fetch.douyin as douyin_module

    calls = []
    monkeypatch.setattr(douyin_module.subprocess, "run", lambda *a, **k: calls.append(a))

    for url in ("file:///etc/passwd", "data:video/mp4;base64,AAAA", "", None, "ftp://x/y.mp4"):
        assert douyin_module._download_media(url, tmp_path) is None
    assert calls == []


def test_download_media_pins_protocol_and_ends_option_parsing(monkeypatch, tmp_path):
    """curl 必须带 --proto/--proto-redir 只放 http(s)，URL 前必须有 -- 终止符。"""
    import air.fetch.douyin as douyin_module

    argv = {}
    created = {}

    def fake_run(command, **kwargs):
        argv["command"] = list(command)
        target = Path(command[command.index("-o") + 1])
        target.write_bytes(b"x" * 60000)
        created["target"] = target
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(douyin_module.subprocess, "run", fake_run)

    result = douyin_module._download_media("https://v26-web.douyinvod.com/x/video.mp4", tmp_path)

    command = argv["command"]
    assert result == str(created["target"])
    assert command[0] == "curl"
    assert command[command.index("--proto") + 1] == "=http,https"
    assert command[command.index("--proto-redir") + 1] == "=http,https"
    url = "https://v26-web.douyinvod.com/x/video.mp4"
    assert command[-2:] == ["--", url]
    assert command.count(url) == 1


def test_download_media_refuses_a_url_that_looks_like_a_curl_flag(monkeypatch, tmp_path):
    """-o /etc/passwd 这类取值：scheme 为空，直接拒，不给 curl 解释成选项的机会。"""
    import air.fetch.douyin as douyin_module

    def fail(*args, **kwargs):
        raise AssertionError("curl must not run")

    monkeypatch.setattr(douyin_module.subprocess, "run", fail)

    assert douyin_module._download_media("-o/etc/passwd", tmp_path) is None
    assert douyin_module._download_media("--upload-file=/tmp/x", tmp_path) is None


def test_extract_audio_stream_enforces_http_whitelist_and_rejects_bad_urls(monkeypatch, tmp_path):
    """流式抽音频必须同样卡死 http(s) scheme，并给 ffmpeg 传 -protocol_whitelist。"""
    import air.fetch.douyin as douyin_module

    argv = {}

    def fake_run(command, **kwargs):
        argv["command"] = list(command)
        target = Path(command[-1])
        target.write_bytes(b"a" * 8192)
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(douyin_module.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(douyin_module.subprocess, "run", fake_run)

    for bad in ("file:///etc/passwd", "-i/etc/passwd", "ftp://x/a.mp4", ""):
        assert douyin_module._extract_audio_stream(bad, tmp_path) is None
    assert argv == {}

    out = douyin_module._extract_audio_stream("https://aweme.snssdk.com/aweme/v1/play/?video_id=abc", tmp_path)
    assert out and out.endswith("douyin_audio.mp3")
    cmd = argv["command"]
    assert cmd[cmd.index("-protocol_whitelist") + 1] == "http,https,tcp,tls,crypto"
    assert "-vn" in cmd
