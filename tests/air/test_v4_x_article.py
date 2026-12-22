"""Offline unit tests for fxtwitter X Article reconstruction and syndication 403 diagnostics."""

from __future__ import annotations

import json
import urllib.request

import pytest

from air.adapters import PROBES, ProbeError
from air.errors import ErrorClass
from air.fetch import x_post, x_thread


class _FakeResp:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


SAMPLE_FXTWITTER_ARTICLE_PAYLOAD = {
    "code": 200,
    "tweet": {
        "id": "999000111",
        "text": "分享一篇关于 Agent 工程化的实战长文总结。",
        "article": {
            "id": "888000222",
            "title": "Agent 工程化实战指南",
            "preview_text": "这是长文预览摘要。",
            "media_entities": [{"id": "m1"}, {"id": "m2"}],
            "content": {
                "blocks": [
                    {"type": "header-one", "text": "一、核心架构"},
                    {"type": "unstyled", "text": "第一段介绍多通道降级设计。"},
                    {"type": "header-two", "text": "1.1 关键清单"},
                    {"type": "unordered-list-item", "text": "错误分级不静默"},
                    {"type": "ordered-list-item", "text": "先走镜像主腿"},
                    {"type": "ordered-list-item", "text": "失败回退浏览器"},
                    {"type": "blockquote", "text": "可靠系统必须诚实暴露失败原因。"},
                    {"type": "code-block", "text": "air doctor --action fetch_x_post"},
                    {"type": "code-block", "text": "air fetch https://x.com/u/status/1"},
                    {"type": "atomic", "text": ""},
                    {"type": "header-three", "text": "结语"},
                    {"type": "unstyled", "text": "全文到此结束。"},
                ]
            },
        },
    },
}

SAMPLE_VXTWITTER_PREVIEW_ONLY = {
    "text": "转发一篇长文",
    "article": {
        "title": "Agent 工程化实战指南",
        "preview_text": "这是仅预览摘要，不含 blocks。",
    },
}


def test_reconstruct_article_blocks_renders_headings_lists_quotes_and_code():
    blocks = SAMPLE_FXTWITTER_ARTICLE_PAYLOAD["tweet"]["article"]["content"]["blocks"]
    text = x_post.reconstruct_article_blocks(blocks, title="Agent 工程化实战指南")
    assert text.startswith("# Agent 工程化实战指南")
    assert "# 一、核心架构" in text
    assert "## 1.1 关键清单" in text
    assert "### 结语" in text
    assert "- 错误分级不静默" in text
    assert "1. 先走镜像主腿" in text
    assert "2. 失败回退浏览器" in text
    assert "> 可靠系统必须诚实暴露失败原因。" in text
    assert "```\nair doctor --action fetch_x_post\nair fetch https://x.com/u/status/1\n```" in text


def test_fetch_x_mirror_fxtwitter_extracts_full_article_with_provenance(monkeypatch):
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeResp(SAMPLE_FXTWITTER_ARTICLE_PAYLOAD),
    )

    result = x_post.fetch_x_mirror(
        "https://x.com/demo/status/999000111",
        {"base_url": "https://api.fxtwitter.com", "timeout_s": 10},
    )
    assert isinstance(result, dict)
    assert result["complete"] is True
    assert result["channel"] == "x_fxtwitter"
    assert result["text_source"] == "fxtwitter_article_blocks"
    assert result["title"] == "Agent 工程化实战指南"
    assert "分享一篇关于 Agent 工程化的实战长文总结。" in result["text"]
    assert "全文到此结束。" in result["text"]
    diag = result["diagnostics"]
    assert diag["article_extracted"] is True
    assert diag["article_complete"] is True
    assert diag["article_source"] == "fxtwitter_article_blocks"
    assert diag["article_blocks"] == 12
    assert diag["article_media_count"] == 2


def test_fetch_x_mirror_vxtwitter_preview_only_marks_incomplete_honestly(monkeypatch):
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeResp(SAMPLE_VXTWITTER_PREVIEW_ONLY),
    )

    result = x_post.fetch_x_mirror(
        "https://x.com/demo/status/999000111",
        {"base_url": "https://api.vxtwitter.com", "timeout_s": 10},
    )
    assert isinstance(result, dict)
    assert result["text_source"] == "vxtwitter_article_preview"
    assert result["diagnostics"]["article_extracted"] is False
    assert result["diagnostics"]["article_complete"] is False
    assert "仅返回预览" in result["text"]


def test_article_short_url_gives_actionable_carrying_post_hint():
    with pytest.raises(x_post.XPostFetchError) as exc1:
        x_post.fetch_x_mirror("https://x.com/i/article/2081829243739418944", {"base_url": "https://api.fxtwitter.com"})
    assert exc1.value.error_class == ErrorClass.INPUT_ERROR.value
    assert "承载" in str(exc1.value)
    assert "/status/" in str(exc1.value)

    with pytest.raises(x_thread.XThreadError) as exc2:
        x_thread.fetch_x_thread("https://x.com/i/article/2081829243739418944", {})
    assert "承载" in str(exc2.value)
    assert "/status/" in str(exc2.value)


def test_x_thread_syndication_403_records_http_status_and_platform_blocked():
    class _Stub403Transport:
        requests = []

        def get_json(self, post_id):
            return {"__status": 403}

        def get_html(self, post_id, author=None):
            return ""

    with pytest.raises(x_thread.XThreadError) as excinfo:
        x_thread.fetch_x_thread(
            "https://x.com/demo/status/2134667281716453413",
            {"transport": _Stub403Transport()},
        )
    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value
    assert "403" in str(excinfo.value)
    assert excinfo.value.diagnostics["syndication_http_status"] == 403


def test_doctor_x_thread_syndication_reports_403_as_platform_blocked(monkeypatch):
    class _Fake403Transport:
        def __init__(self, timeout_s=10.0):
            pass

        def get_json(self, post_id):
            return {"__status": 403}

    monkeypatch.setattr(x_thread, "XThreadTransport", _Fake403Transport)
    with pytest.raises(ProbeError) as excinfo:
        PROBES["x_thread_syndication"](5.0, {})
    assert excinfo.value.error_class == "PLATFORM_BLOCKED"
    assert "403" in str(excinfo.value)
    assert "fxtwitter" in str(excinfo.value)
