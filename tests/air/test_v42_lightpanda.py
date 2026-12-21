"""v0.4.2 第二部分：Lightpanda 中间档接入与校验逻辑离线测试。"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone

import pytest

from air import adapters, pipeline
from air.fetch import lightpanda as lp
from air.health import HealthStore
from air.models import Candidate


def _proc(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(["lightpanda"], returncode, stdout, stderr)


def _web_candidate(url):
    return Candidate(
        "web", "page", url, url, "", None, None, "fetchable",
        "direct", datetime.now(timezone.utc).isoformat(), "", needs_browser=False,
    )


def test_http_status_zero_silent_false_success_is_rejected(monkeypatch):
    """验收 2 & 7：退出码 0 但 http_status=0 的静默假成功必须被拦下，绝不产空稿。"""
    monkeypatch.setattr(lp, "resolve_lightpanda_bin", lambda params=None: "/fake/lightpanda")
    monkeypatch.setattr(
        lp.subprocess,
        "run",
        lambda *a, **kw: _proc(json.dumps({"http_status": 0, "markdown": ""}), returncode=0),
    )

    with pytest.raises(lp.LightpandaError) as exc_info:
        lp.fetch_lightpanda("https://nonexistent.invalid/page")
    assert exc_info.value.error_class == "UPSTREAM_BROKEN"
    assert "http_status=0" in str(exc_info.value)


def test_clutter_too_short_falls_back_to_full_dump_and_validates(monkeypatch):
    """验收 7：--strip-mode clutter 过短时自动回退全量版再验，通过则出稿。"""
    calls = []

    def fake_run(cmd, **kw):
        is_clutter = "--strip-mode" in cmd
        calls.append("clutter" if is_clutter else "full")
        if is_clutter:
            return _proc(json.dumps({"http_status": 200, "markdown": "too short"}))
        return _proc(json.dumps({
            "http_status": 200,
            "title": "Rendered JS Page",
            "markdown": "Real JS rendered quote content. " * 20,
        }))

    monkeypatch.setattr(lp, "resolve_lightpanda_bin", lambda params=None: "/fake/lightpanda")
    monkeypatch.setattr(lp.subprocess, "run", fake_run)

    res = lp.fetch_lightpanda("https://quotes.toscrape.com/js/", http_baseline_chars=96)
    assert calls == ["clutter", "full"]
    assert res["strip_mode"] == "full"
    assert res["text_source"] == "lightpanda_full"
    assert res["cleaned_chars"] > 400


def test_both_clutter_and_full_too_short_raises_empty_result(monkeypatch):
    """验收 7：clutter 与全量版均未过字数/增益阈值时抛 EMPTY_RESULT，不产空稿。"""
    monkeypatch.setattr(lp, "resolve_lightpanda_bin", lambda params=None: "/fake/lightpanda")
    monkeypatch.setattr(
        lp.subprocess,
        "run",
        lambda *a, **kw: _proc(json.dumps({"http_status": 200, "markdown": "short"})),
    )

    with pytest.raises(lp.LightpandaError) as exc_info:
        lp.fetch_lightpanda("https://example.com/spa", http_baseline_chars=80)
    assert exc_info.value.error_class == "EMPTY_RESULT"


def test_skip_list_bypasses_juejin_and_sspai_and_supports_env_extension(monkeypatch, tmp_path):
    """验收 5：掘金/少数派跳过中间档并写明原因，支持环境变量扩展例外表。"""
    assert "juejin.cn" in (lp.skip_reason("https://juejin.cn/post/123") or "")
    assert "sspai.com" in (lp.skip_reason("https://sspai.com/post/456") or "")

    monkeypatch.setenv("AIR_LIGHTPANDA_SKIP_HOSTS", "custom-spa.example")
    assert "custom-spa.example" in (lp.skip_reason("https://sub.custom-spa.example/a") or "")

    # 在 pipeline 端验证命中掘金时直接走 HTTP 并写明跳过原因，不调用 lightpanda
    monkeypatch.setattr(
        pipeline,
        "_read_web",
        lambda url, params: {
            "url": url,
            "text": "掘金短壳",
            "complete": True,
            "_raw_html": '<div id="root"></div>',
        },
    )
    monkeypatch.setattr(
        lp,
        "fetch_lightpanda",
        lambda *a, **kw: pytest.fail("skip-listed host must not invoke lightpanda"),
    )

    result = pipeline.fetch_candidate(
        _web_candidate("https://juejin.cn/post/123"),
        health=HealthStore(tmp_path / "h.json"),
    )
    assert result["channel"] == "generic_http"
    assert "lightpanda_skipped" in (result.get("diagnostics") or {})


def test_skip_list_bypasses_bilibili_risk_page(monkeypatch):
    """B站视频页被挡后 Lightpanda 会渲染出 482 字风控页，须命中默认例外表跳过。"""
    reason = lp.skip_reason("https://www.bilibili.com/video/BV1xx411c7mD/")
    assert reason is not None and "bilibili.com" in reason
    with pytest.raises(lp.LightpandaError) as exc_info:
        lp.fetch_lightpanda("https://www.bilibili.com/video/BV1xx411c7mD/")
    assert exc_info.value.error_class == "INPUT_ERROR"


def test_js_shell_triggers_lightpanda_upgrade_in_pipeline(monkeypatch, tmp_path):
    """验收 1：HTTP 正文过短/JS 壳时自动升中间档，正文显著长于 HTTP 档。"""
    monkeypatch.setattr(
        pipeline,
        "_read_web",
        lambda url, params: {
            "url": url,
            "text": "Quotes to Scrape Login Next",
            "complete": True,
            "_raw_html": '<div id="app"></div><noscript>Please enable JavaScript</noscript>',
        },
    )
    monkeypatch.setattr(lp, "resolve_lightpanda_bin", lambda params=None: "/fake/lightpanda")
    monkeypatch.setattr(
        lp.subprocess,
        "run",
        lambda *a, **kw: _proc(json.dumps({
            "http_status": 200,
            "title": "Quotes to Scrape",
            "markdown": "The world as we have created it is a process of our thinking. " * 30,
        })),
    )

    result = pipeline.fetch_candidate(
        _web_candidate("https://quotes.toscrape.com/js/"),
        health=HealthStore(tmp_path / "h.json"),
    )
    assert result["channel"] == "lightpanda_fetch"
    assert result["text_source"] == "lightpanda_clutter"
    assert len(result["text"]) > 1000


def test_missing_binary_falls_back_to_http_honestly_and_doctor_reports_need_config(monkeypatch, tmp_path):
    """验收 6 & 8：无 lightpanda 二进制时正常跑完 HTTP 档并明说不可用，doctor 报 NEED_CONFIG。"""
    monkeypatch.delenv("AIR_LIGHTPANDA_BIN", raising=False)
    monkeypatch.setattr(lp.shutil, "which", lambda name: None)

    with pytest.raises(adapters.ProbeError) as probe_exc:
        adapters.lightpanda_fetch(5, {"id": "lightpanda_fetch", "params": {}})
    assert probe_exc.value.error_class == "NEED_CONFIG"
    assert "AGPL-3.0" in str(probe_exc.value)

    monkeypatch.setattr(
        pipeline,
        "_read_web",
        lambda url, params: {
            "url": url,
            "text": "Short HTTP text",
            "complete": True,
            "_raw_html": "<html><body>Short HTTP text</body></html>",
        },
    )
    result = pipeline.fetch_candidate(
        _web_candidate("https://example.com/short"),
        health=HealthStore(tmp_path / "h.json"),
    )
    assert result["channel"] == "generic_http"
    assert "lightpanda_unavailable" in (result.get("diagnostics") or {})


def test_double_failure_includes_lightpanda_middle_tier_reason(monkeypatch, tmp_path):
    """v0.4.3：generic_http 与 lightpanda_fetch 双失败时，错误信息必须带上中间档失败原因。"""
    def fail_http(url, params):
        raise pipeline.PipelineError("http_empty_body", "EMPTY_RESULT")

    monkeypatch.setattr(pipeline, "_read_web", fail_http)
    monkeypatch.setattr(lp, "resolve_lightpanda_bin", lambda params=None: "/fake/lightpanda")
    monkeypatch.setattr(
        lp.subprocess,
        "run",
        lambda *a, **kw: _proc(json.dumps({"http_status": 0, "markdown": ""}), returncode=0),
    )

    with pytest.raises(pipeline.PipelineError) as exc_info:
        pipeline.fetch_candidate(
            _web_candidate("https://broken.invalid/page"),
            health=HealthStore(tmp_path / "h.json"),
        )
    msg = str(exc_info.value)
    assert "http_empty_body" in msg
    assert "lightpanda_middle_tier" in msg
    assert "http_status=0" in msg

