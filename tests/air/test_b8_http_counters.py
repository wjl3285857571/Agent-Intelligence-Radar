"""B8：原始 HTTP 请求计数进台账（0 出站，纯离线）。

口径：只统计本进程 urllib 真发出去的请求（`http_json` + 各通道直连 urllib），
按 host 分组；浏览器桥页面自发请求、yt-dlp/ffmpeg/ed 子进程内部请求不计，
manifest 里用 `http_requests_scope` 如实写明覆盖范围。
"""

import pytest

from air import pipeline
from air.common import http_request_delta, http_request_stats, note_http_request
from air.models import Candidate


def test_note_http_request_counts_total_and_per_host():
    before = http_request_stats()
    note_http_request("https://api.github.com/search/repositories?q=x")
    note_http_request("https://api.github.com/repos/a/b")
    note_http_request("https://www.v2ex.com/api/topics/hot.json")

    delta = http_request_delta(before)
    assert delta["total"] == 3
    assert delta["by_host"]["api.github.com"] == 2
    assert delta["by_host"]["www.v2ex.com"] == 1


def test_an_unparseable_url_still_counts_as_a_request():
    before = http_request_stats()
    note_http_request("")
    assert http_request_delta(before)["total"] == 1


def test_http_json_counts_each_call(monkeypatch):
    from air import common

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"[]"

    monkeypatch.setattr(common.urllib.request, "urlopen", lambda request, timeout: _Response())
    before = http_request_stats()
    import urllib.request

    common.http_json(urllib.request.Request("https://example.com/api"), timeout=5,
                     error_factory=lambda detail, error_class="UPSTREAM_BROKEN": RuntimeError(detail))
    delta = http_request_delta(before)
    assert delta["total"] == 1
    assert delta["by_host"]["example.com"] == 1


def test_the_pipeline_manifest_records_the_request_counter(monkeypatch, tmp_path):
    """管线跑完把「这次真实发了多少请求」写进 manifest.counters。"""

    def fake_discover(**kwargs):
        note_http_request("https://example.com/discover")
        return [], {}, "chan"

    monkeypatch.setattr(pipeline, "_discover", fake_discover)
    report = pipeline.run_pipeline(source="rss", query="https://example.com/feed",
                                   output_dir=str(tmp_path), run_id="air-b8")

    counters = report["counters"]
    assert counters["http_requests"]["total"] >= 1
    assert counters["http_requests"]["by_host"]["example.com"] >= 1
    assert "浏览器桥" in counters["http_requests_scope"]
    import json

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["counters"]["http_requests"] == counters["http_requests"]
    assert manifest["counters"]["http_requests_scope"] == counters["http_requests_scope"]


def test_a_fetched_candidate_counts_its_http_request(monkeypatch, tmp_path):
    """抓取一次 generic_http 也算一条原始请求（不只是发现阶段）。"""
    candidate = Candidate("rss", "标题", "https://example.com/post", "https://example.com/post",
                          "作者", "2026-12-02T00:00:00Z", None, "ok", "rss_http",
                          "2026-12-02T00:00:00Z", "q", False)

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return "<html><body>正文内容</body></html>".encode("utf-8")

    monkeypatch.setattr(pipeline.urllib.request, "urlopen", lambda request, timeout: _Response())
    monkeypatch.setattr(pipeline, "_discover", lambda **kwargs: ([candidate], {}, "rss_http"))
    monkeypatch.setattr(pipeline, "select_candidates", lambda cands, query, top=1: ([candidate], {}))
    monkeypatch.setattr(pipeline, "_distill_document",
                        lambda text, **kwargs: ("# 标题\n\n正文", {"distill_input_chars": len(text),
                                                                  "truncated_for_distill": False}))

    report = pipeline.run_pipeline(source="rss", query="https://example.com/feed",
                                   output_dir=str(tmp_path), run_id="air-b8-fetch")

    assert report["archived"]
    assert report["counters"]["http_requests"]["by_host"]["example.com"] >= 1
