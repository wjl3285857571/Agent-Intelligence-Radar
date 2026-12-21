"""v0.4.0 A1：Reddit Arctic Shift 历史归档通道离线测试。"""

import io
import json
import urllib.error

import pytest

from air.discover import account_search, reddit_arctic_shift as ras
from air.fetch.reddit import RedditError


class _FakeResponse:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_parse_arctic_query_variants(monkeypatch):
    monkeypatch.delenv("AIR_REDDIT_SUBREDDIT", raising=False)
    assert ras.parse_arctic_query("r/LLMDevs agent memory") == ("LLMDevs", "agent memory", None, None)
    assert ras.parse_arctic_query("subreddit:LocalLLaMA after:2026-12-10 orca") == (
        "LocalLLaMA", "orca", "2026-12-10", None
    )
    assert ras.parse_arctic_query("r/LLMDevs") == ("LLMDevs", "", None, None)
    assert ras.parse_arctic_query("plain query") == (None, "plain query", None, None)

    monkeypatch.setenv("AIR_REDDIT_SUBREDDIT", "r/python")
    assert ras.parse_arctic_query("async") == ("python", "async", None, None)


def test_search_reddit_arctic_shift_parses_posts_and_adds_default_after(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout=15):
        seen["url"] = req.full_url
        return _FakeResponse({
            "data": [{
                "id": "1ylrgol",
                "subreddit": "LLMDevs",
                "title": "Agent memory benchmark",
                "author": "alice",
                "permalink": "/r/LLMDevs/comments/1ylrgol/agent_memory_benchmark/",
                "score": 42,
                "num_comments": 7,
                "created_utc": 1797369052,
            }]
        })

    monkeypatch.setattr(ras.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(ras, "_sleep", lambda s: None)

    rows = ras.search_reddit_arctic_shift("r/LLMDevs agent", {"min_interval_ms": 0})
    assert "subreddit=LLMDevs" in seen["url"]
    assert "title=agent" in seen["url"]
    assert "after=" in seen["url"]
    assert len(rows) == 1
    assert rows[0]["url"] == "https://www.reddit.com/r/LLMDevs/comments/1ylrgol/agent_memory_benchmark/"
    assert rows[0]["metrics"] == {"score": 42, "comments": 7}
    assert rows[0]["archive_only"] is True
    assert rows[0]["freshness"] == "archive"


def test_search_reddit_arctic_shift_422_gives_clear_timeout_hint(monkeypatch):
    def fake_urlopen(req, timeout=15):
        body = io.BytesIO(b'{"data":null,"error":"Timeout. Maybe slow down a bit"}')
        raise urllib.error.HTTPError(req.full_url, 422, "Unprocessable Entity", {}, body)

    monkeypatch.setattr(ras.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(ras, "_sleep", lambda s: None)

    with pytest.raises(RedditError) as exc_info:
        ras.search_reddit_arctic_shift("r/LocalLLaMA agent", {"min_interval_ms": 0})
    assert exc_info.value.error_class == "TIMEOUT"
    msg = str(exc_info.value)
    assert "422" in msg
    assert "历史归档" in msg
    assert "非实时" in msg


def test_fetch_reddit_comments_arctic_shift_parses_tree(monkeypatch):
    def fake_urlopen(req, timeout=15):
        assert "link_id=1ylmwop" in req.full_url
        return _FakeResponse({
            "data": [{
                "kind": "t1",
                "data": {
                    "id": "c1",
                    "author": "bob",
                    "body": "Root comment text",
                    "score": 9,
                    "created_utc": 1797358092,
                    "replies": {
                        "data": {
                            "children": [{
                                "kind": "t1",
                                "data": {
                                    "id": "c2",
                                    "author": "carol",
                                    "body": "Nested reply text",
                                    "score": 3,
                                    "created_utc": 1797359000,
                                    "replies": "",
                                },
                            }]
                        }
                    },
                },
            }]
        })

    monkeypatch.setattr(ras.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(ras, "_sleep", lambda s: None)

    url = "https://www.reddit.com/r/LLMDevs/comments/1ylmwop/file_based_protocol/"
    result = ras.fetch_reddit_comments_arctic_shift(url, {"min_interval_ms": 0})

    assert result["channel"] == "reddit_comments_arctic_shift"
    assert result["archive_only"] is True
    assert result["freshness"] == "archive"
    assert result["visible_comment_count"] == 2
    assert "Root comment text" in result["text"]
    assert "Nested reply text" in result["text"]


def test_discover_reddit_uses_arctic_shift_without_browser_bridge(monkeypatch, tmp_path):
    from air.health import HealthStore

    monkeypatch.delenv("AIR_BROWSER_CMD_REDDIT_SEARCH", raising=False)

    def fake_search(query, params=None):
        return [{
            "title": "Orca agent guide",
            "url": "https://www.reddit.com/r/LLMDevs/comments/abc123/orca_agent_guide/",
            "author": "dev1",
            "published_at": "2026-12-15T10:00:00Z",
            "metrics": {"score": 10, "comments": 2},
        }]

    monkeypatch.setattr(ras, "search_reddit_arctic_shift", fake_search)
    candidates, _, channel = account_search.discover_account_search(
        "reddit", "r/LLMDevs orca", limit=5, health=HealthStore(tmp_path / "h.json")
    )
    assert channel == "reddit_arctic_shift"
    assert len(candidates) == 1
    assert candidates[0].source_channel == "reddit_arctic_shift"


def test_fetch_reddit_post_arctic_shift_selftext_and_raw_id(monkeypatch):
    seen = {}

    def fake_get(url, timeout=15):
        seen["url"] = url
        return {
            "data": [{
                "id": "1abc2de",
                "title": "Deep dive on agent memory",
                "selftext": "Full body from Arctic Shift archive.",
                "author": "alice",
                "subreddit": "LLMDevs",
                "permalink": "/r/LLMDevs/comments/1abc2de/deep_dive/",
                "score": 88,
                "num_comments": 19,
                "created_utc": 1765800000,
                "is_self": True,
            }]
        }

    monkeypatch.setattr(ras, "_get_json", fake_get)
    post = ras.fetch_reddit_post_arctic_shift(
        "https://www.reddit.com/r/LLMDevs/comments/1abc2de/deep_dive/",
        {"min_interval_ms": 0},
    )
    assert "ids=1abc2de" in seen["url"]
    assert post["channel"] == "reddit_post_arctic_shift"
    assert post["text"] == "Full body from Arctic Shift archive."
    assert post["text_source"] == "arctic_shift_selftext"
    assert post["post_type"] == "self"
    assert post["archive_only"] is True
    assert post["freshness"] == "archive"

    # 也支持裸帖子 ID
    post_by_id = ras.fetch_reddit_post_arctic_shift("t3_1abc2de", {"min_interval_ms": 0})
    assert post_by_id["id"] == "1abc2de"


def test_fetch_reddit_post_arctic_shift_link_post_returns_title_and_external_url(monkeypatch):
    monkeypatch.setattr(
        ras,
        "_get_json",
        lambda url, timeout=15: {
            "data": [{
                "id": "9xyz8ab",
                "title": "New open-source benchmark release",
                "selftext": "",
                "url": "https://example.org/benchmark",
                "author": "bob",
                "subreddit": "LocalLLaMA",
                "permalink": "/r/LocalLLaMA/comments/9xyz8ab/new_benchmark/",
                "score": 42,
                "num_comments": 7,
                "created_utc": 1765800100,
                "is_self": False,
            }]
        },
    )
    post = ras.fetch_reddit_post_arctic_shift(
        "https://www.reddit.com/r/LocalLLaMA/comments/9xyz8ab/new_benchmark/",
        {"min_interval_ms": 0},
    )
    assert post["post_type"] == "link"
    assert post["text_source"] == "arctic_shift_link"
    assert post["external_url"] == "https://example.org/benchmark"
    assert "New open-source benchmark release" in post["text"]
    assert "https://example.org/benchmark" in post["text"]
    assert post["archive_only"] is True


def test_fetch_reddit_post_arctic_shift_missing_post_raises_empty_result(monkeypatch):
    monkeypatch.setattr(ras, "_get_json", lambda url, timeout=15: {"data": []})
    with pytest.raises(RedditError) as exc_info:
        ras.fetch_reddit_post_arctic_shift(
            "https://www.reddit.com/r/LLMDevs/comments/notfound1/x/",
            {"min_interval_ms": 0},
        )
    assert exc_info.value.error_class == "EMPTY_RESULT"


def test_prepare_distill_reddit_uses_arctic_shift_and_records_manifest(monkeypatch, tmp_path):
    import json
    from air import distill

    monkeypatch.setattr(
        ras,
        "_get_json",
        lambda url, timeout=15: {
            "data": [{
                "id": "1abc2de",
                "title": "Agent memory notes",
                "selftext": "Detailed archive post body for distillation.",
                "author": "alice",
                "subreddit": "LLMDevs",
                "permalink": "/r/LLMDevs/comments/1abc2de/agent_memory_notes/",
                "score": 50,
                "num_comments": 5,
                "created_utc": 1765800000,
                "is_self": True,
            }]
        },
    )
    out_dir = tmp_path / "reddit-run"
    url = "https://www.reddit.com/r/LLMDevs/comments/1abc2de/agent_memory_notes/"
    report = distill.prepare_distill(url, output_dir=out_dir, run_id="reddit-1")
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert report["fetch_channel"] == "reddit_post_arctic_shift"
    assert manifest["provenance"]["fetch_channel"] == "reddit_post_arctic_shift"
    assert manifest["provenance"]["text_source"] == "arctic_shift_selftext"


