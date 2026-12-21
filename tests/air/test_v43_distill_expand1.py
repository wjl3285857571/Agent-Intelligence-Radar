"""蒸馏扩围一期（五平台：Reddit / Hacker News / 贴吧 / Bluesky / V2EX）离线契约测试。"""

from __future__ import annotations

import json

import pytest

from air import distill, pipeline
from air.fetch.v2ex import V2exError
from air.registry import AllChannelsFailed


def test_prepare_distill_v2ex_topic_routes_to_v2ex_direct_and_records_manifest(monkeypatch, tmp_path):
    monkeypatch.setattr(
        pipeline,
        "fetch_v2ex",
        lambda url, params: {
            "kind": "topic",
            "url": url,
            "title": "关于 AI Agent 记忆系统的设计讨论",
            "author": "alice",
            "created_at": "2026-12-20T08:00:00+00:00",
            "content": "这是主题正文内容，介绍短期日记与长期总结的分离方案。",
            "reply_count": 2,
            "replies": [
                {"author": "bob", "content": "赞同这个拆分，减少上下文污染。", "created_at": "2026-12-20T09:00:00+00:00"},
            ],
        },
    )
    url = "https://www.v2ex.com/t/1261774"
    out = tmp_path / "v2ex"
    report = distill.prepare_distill(url, output_dir=out, run_id="exp1-v2ex")
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert report["fetch_channel"] == "v2ex_direct"
    assert manifest["provenance"]["fetch_channel"] == "v2ex_direct"
    assert manifest["provenance"]["text_source"] == "topic+replies"
    assert manifest["provenance"]["complete"] is True
    assert manifest["provenance"]["content_chars"] > 20


def test_prepare_distill_v2ex_empty_topic_raises_empty_result(monkeypatch, tmp_path):
    monkeypatch.setattr(
        pipeline,
        "fetch_v2ex",
        lambda url, params: (_ for _ in ()).throw(V2exError("topic payload is empty", "EMPTY_RESULT")),
    )
    monkeypatch.setattr(
        pipeline,
        "fetch_v2ex_via_proxy",
        lambda url, params: (_ for _ in ()).throw(V2exError("topic payload is empty", "EMPTY_RESULT")),
    )
    with pytest.raises(AllChannelsFailed) as exc_info:
        distill.prepare_distill("https://www.v2ex.com/t/99999999", output_dir=tmp_path / "v2ex_e", run_id="e")
    assert exc_info.value.error_class == "EMPTY_RESULT"


def test_prepare_distill_tieba_routes_to_tieba_post_and_records_manifest(monkeypatch, tmp_path):
    monkeypatch.setattr(
        pipeline,
        "fetch_tieba_post",
        lambda url, params: {
            "url": url,
            "tid": "9876543210",
            "title": "贴吧实测主题标题",
            "text": "首楼完整正文内容，足够用于蒸馏与溯源归档。",
            "text_source": "first_floor",
            "complete": True,
        },
    )
    url = "https://tieba.baidu.com/p/9876543210"
    out = tmp_path / "tieba"
    report = distill.prepare_distill(url, output_dir=out, run_id="exp1-tieba")
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert report["fetch_channel"] == "tieba_post"
    assert manifest["provenance"]["fetch_channel"] == "tieba_post"
    assert manifest["provenance"]["text_source"] == "first_floor"
    assert manifest["provenance"]["complete"] is True


def test_prepare_distill_tieba_without_bridge_reports_need_config(monkeypatch, tmp_path):
    monkeypatch.setattr(
        pipeline,
        "fetch_tieba_post",
        lambda url, params: (_ for _ in ()).throw(pipeline.PipelineError("bridge not configured", "NEED_CONFIG")),
    )
    with pytest.raises(AllChannelsFailed) as exc_info:
        distill.prepare_distill("https://tieba.baidu.com/p/9876543210", output_dir=tmp_path / "tb_e", run_id="e")
    assert exc_info.value.error_class == "NEED_CONFIG"


def test_prepare_distill_hackernews_and_bluesky_record_real_channels(monkeypatch, tmp_path):
    monkeypatch.setattr(
        pipeline,
        "fetch_hackernews_item",
        lambda url, params: {
            "kind": "story",
            "title": "Show HN: Local-first agent radar",
            "url": url,
            "text": "Show HN: Local-first agent radar\n\n原文：https://example.org/post\n\n[alice] Great tool.",
            "text_source": "item+comments",
            "complete": True,
        },
    )
    hn_out = tmp_path / "hn"
    distill.prepare_distill("https://news.ycombinator.com/item?id=42000001", output_dir=hn_out, run_id="exp1-hn")
    hn_manifest = json.loads((hn_out / "manifest.json").read_text(encoding="utf-8"))
    assert hn_manifest["provenance"]["fetch_channel"] == "hn_firebase_item"
    assert hn_manifest["provenance"]["text_source"] == "item+comments"
    assert hn_manifest["provenance"]["complete"] is True

    monkeypatch.setattr(
        pipeline,
        "fetch_bluesky_post",
        lambda url, params: {
            "kind": "post",
            "title": "Bluesky thread lead",
            "url": url,
            "text": "Bluesky thread lead post with concrete observations.",
            "text_source": "record_text",
            "complete": True,
        },
    )
    bsky_out = tmp_path / "bsky"
    distill.prepare_distill("https://bsky.app/profile/bsky.app/post/3l6ovc3", output_dir=bsky_out, run_id="exp1-bsky")
    bsky_manifest = json.loads((bsky_out / "manifest.json").read_text(encoding="utf-8"))
    assert bsky_manifest["provenance"]["fetch_channel"] == "bsky_post"
    assert bsky_manifest["provenance"]["text_source"] == "record_text"
    assert bsky_manifest["provenance"]["complete"] is True
