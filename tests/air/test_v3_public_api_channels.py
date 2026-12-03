"""阶段 F（v0.3.0 卡 3-A）离线契约：HN / arXiv / Semantic Scholar / Bluesky。

全部打桩在 urllib 层：不联网、不读凭据，只验解析 / 映射 / 错误分类 / 接线。
"""

import json
import urllib.error
import urllib.parse
from email.message import Message

import pytest

FAST = {"min_interval_ms": 0, "retry_sleep_s": 0}


class _Response:
    def __init__(self, body):
        if isinstance(body, bytes):
            self._body = body
        elif isinstance(body, str):
            self._body = body.encode()
        else:
            self._body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._body


def _http_error(code):
    return urllib.error.HTTPError("https://example.invalid", code, "nope", Message(), None)


# ---------------------------------------------------------------- Hacker News


def fake_hn(request, timeout):
    url = request.full_url
    if "/item/1.json" in url:
        return _Response({"by": "pg", "descendants": 3, "id": 1, "kids": [15, 2],
                          "score": 57, "time": 1160418111, "title": "Y Combinator",
                          "type": "story", "url": "http://ycombinator.com"})
    if "/item/15.json" in url:
        return _Response({"by": "sama", "id": 15, "parent": 1, "text": "venture &quot;capital&quot;",
                          "time": 1160423461, "type": "comment"})
    if "/item/2.json" in url:
        return _Response(b"null")  # 被删 / 不存在的评论
    raise AssertionError(f"unexpected HN URL {url}")


def test_hn_search_maps_hits_and_stays_anonymous(monkeypatch):
    from air.discover import hackernews

    calls = []

    def fake(request, timeout):
        calls.append(request)
        return _Response({"hits": [
            {"objectID": "46987559", "title": "An AI agent published a hit piece on me",
             "author": "scottshambaugh", "created_at_i": 1770000000,
             "points": 582, "num_comments": 210},
            {"objectID": "42", "title": "dup", "author": "x", "created_at_i": 1770000001},
        ]})

    monkeypatch.setattr(hackernews.urllib.request, "urlopen", fake)
    rows, dropped, channel = hackernews.search_hackernews("agent", limit=2, health=None)

    assert channel == "hn_algolia"
    assert dropped == {}
    assert rows[0].platform == "hackernews"
    assert rows[0].url == "https://news.ycombinator.com/item?id=46987559"
    assert rows[0].author == "scottshambaugh"
    assert rows[0].published_at and rows[0].published_at.endswith("Z")
    assert rows[0].metrics == {"points": 582, "comments": 210}
    sent = calls[0].headers
    assert "Authorization" not in sent and "Cookie" not in sent
    assert "/api/v1/search" in calls[0].full_url
    assert "tags=story" in calls[0].full_url


def test_hn_fetch_item_assembles_title_text_and_comments(monkeypatch):
    from air.fetch import hackernews

    monkeypatch.setattr(hackernews.urllib.request, "urlopen", fake_hn)
    result = hackernews.fetch_hackernews_item(
        "https://news.ycombinator.com/item?id=1", {**FAST, "max_comments": 5})

    assert result["kind"] == "story"
    assert result["title"] == "Y Combinator"
    assert result["url"] == "https://news.ycombinator.com/item?id=1"
    assert result["author"] == "pg"
    assert result["published_at"] == "2006-10-09T18:21:51Z"
    assert result["text_source"] == "item+comments"
    assert "原文：http://ycombinator.com" in result["text"]
    assert "[sama] venture" in result["text"]
    assert "capital" in result["text"]  # HTML 实体被解码
    assert result["comments_used"] == 1  # kid 2 不在响应里 → 跳过
    assert result["complete"] is True


def test_hn_empty_item_is_empty_result(monkeypatch):
    from air.fetch import hackernews
    from air.errors import ErrorClass

    monkeypatch.setattr(hackernews.urllib.request, "urlopen",
                        lambda request, timeout: _Response(b"null"))
    with pytest.raises(hackernews.HackerNewsError) as caught:
        hackernews.fetch_hackernews_item("https://news.ycombinator.com/item?id=999", FAST)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_hn_kind_for_url():
    from air.fetch.hackernews import kind_for_hackernews

    assert kind_for_hackernews("https://news.ycombinator.com/item?id=1") == "story"
    assert kind_for_hackernews("https://news.ycombinator.com/news") is None
    assert kind_for_hackernews("https://example.com/item?id=1") is None


# ---------------------------------------------------------------------- arXiv

ATOM_TWO = """<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"
      xmlns:arxiv="http://arxiv.org/schemas/atom"
      xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2312.10793v3</id>
    <title>Demystifying  Instruction Mixing</title>
    <updated>2024-02-18T17:13:36Z</updated>
    <published>2023-12-17T11:30:00Z</published>
    <link href="https://arxiv.org/abs/2312.10793v3" rel="alternate" type="text/html"/>
    <link href="https://arxiv.org/pdf/2312.10793v3" rel="related" type="application/pdf" title="pdf"/>
    <summary>Instruction tuning significantly enhances LLMs.</summary>
    <arxiv:comment>17 pages, 7 figures</arxiv:comment>
    <arxiv:journal_ref>Some Journal 1(2)</arxiv:journal_ref>
    <category term="cs.CL" scheme="http://arxiv.org/schemas/atom"/>
    <author><name>Alice A</name></author>
    <author><name>Bob B</name></author>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2401.00001v1</id>
    <title>Second paper</title>
    <published>2024-01-01T00:00:00Z</published>
    <summary>Another abstract.</summary>
    <author><name>Carol C</name></author>
  </entry>
</feed>
"""


def fake_arxiv(request, timeout):
    assert "export.arxiv.org/api/query" in request.full_url
    return _Response(ATOM_TWO)


def test_arxiv_parse_feed_fields():
    from air.fetch.arxiv import parse_feed

    papers = parse_feed(ATOM_TWO)
    first = papers[0]
    assert first["paper_id"] == "2312.10793v3"
    assert first["title"] == "Demystifying Instruction Mixing"
    assert first["authors"] == ["Alice A", "Bob B"]
    assert first["abs_url"] == "https://arxiv.org/abs/2312.10793v3"
    assert first["pdf_url"] == "https://arxiv.org/pdf/2312.10793v3"
    assert first["categories"] == ["cs.CL"]
    assert first["comment"] == "17 pages, 7 figures"
    assert first["journal_ref"] == "Some Journal 1(2)"
    assert papers[1]["pdf_url"] == ""


def test_arxiv_search_maps_candidates(monkeypatch):
    from air.discover import arxiv

    from air.fetch import arxiv as arxiv_fetch

    monkeypatch.setattr(arxiv_fetch.urllib.request, "urlopen", fake_arxiv)
    rows, dropped, channel = arxiv.search_arxiv("instruction tuning", limit=2, health=None)
    assert channel == "arxiv_search"
    assert dropped == {}
    assert rows[0].platform == "arxiv"
    assert rows[0].url == "https://arxiv.org/abs/2312.10793v3"
    assert rows[0].author == "Alice A, Bob B"
    assert rows[0].published_at == "2023-12-17T11:30:00Z"
    assert rows[1].fetchability == "ok"


def test_arxiv_fetch_paper_text_and_metadata(monkeypatch):
    from air.fetch import arxiv

    monkeypatch.setattr(arxiv.urllib.request, "urlopen", fake_arxiv)
    result = arxiv.fetch_arxiv_paper("https://arxiv.org/abs/2312.10793v3", FAST)
    assert result["kind"] == "paper"
    assert result["title"] == "Demystifying Instruction Mixing"
    assert result["url"] == "https://arxiv.org/abs/2312.10793v3"
    assert result["text_source"] == "atom_abstract"
    assert "摘要：Instruction tuning" in result["text"]
    assert "作者：Alice A, Bob B" in result["text"]
    assert "分类：cs.CL" in result["text"]
    assert result["complete"] is True


def test_arxiv_malformed_xml_is_upstream_broken(monkeypatch):
    from air.fetch import arxiv
    from air.errors import ErrorClass

    monkeypatch.setattr(arxiv.urllib.request, "urlopen",
                        lambda request, timeout: _Response(b"<<<not xml at all"))
    with pytest.raises(arxiv.ArxivError) as caught:
        arxiv.entries_for(FAST, search_query="x")
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_arxiv_empty_feed_is_empty_result(monkeypatch):
    from air.fetch import arxiv
    from air.errors import ErrorClass

    empty = ATOM_TWO.split("<entry>")[0] + "</feed>"
    monkeypatch.setattr(arxiv.urllib.request, "urlopen",
                        lambda request, timeout: _Response(empty.encode()))
    with pytest.raises(arxiv.ArxivError) as caught:
        arxiv.entries_for(FAST, id_list="2312.10793")
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_arxiv_kind_for_url():
    from air.fetch.arxiv import kind_for_arxiv

    assert kind_for_arxiv("https://arxiv.org/abs/2312.10793v3") == "paper"
    assert kind_for_arxiv("https://arxiv.org/pdf/2312.10793") == "paper"
    assert kind_for_arxiv("https://arxiv.org/list/cs.CL/recent") is None
    assert kind_for_arxiv("https://example.com/abs/2312.10793") is None


# ---------------------------------------------------------- Semantic Scholar

S2_SEARCH = {"total": 2, "data": [
    {"paperId": "83b90f4a0ae4cc214eb3cc140ccfef9cd99fac05",
     "title": "Efficient Memory Management for LLM Serving",
     "abstract": "PagedAttention manages KV cache.",
     "url": "https://www.semanticscholar.org/paper/83b90f4a0ae4cc214eb3cc140ccfef9cd99fac05",
     "year": 2023, "publicationDate": "2023-09-12", "citationCount": 10816,
     "externalIds": {"ArXiv": "2309.06180", "DOI": "10.1145/3600006.3613165"},
     "authors": [{"name": "Woosuk Kwon"}, {"name": "Zhuohan Li"}]},
    {"paperId": "b" * 40, "title": "Second", "publicationDate": None,
     "authors": [], "citationCount": 1},
]}

S2_PAPER = dict(S2_SEARCH["data"][0], tldr={"text": "Paged attention"},
                venue="SOSP", openAccessPdf={"url": "https://example.org/p.pdf"})


def fake_s2(request, timeout):
    url = request.full_url
    if "/paper/search" in url:
        return _Response(S2_SEARCH)
    if "/paper/83b90f4a" in url:
        return _Response(S2_PAPER)
    raise AssertionError(f"unexpected S2 URL {url}")


def test_s2_search_maps_candidates(monkeypatch):
    from air.discover import semanticscholar

    from air.fetch import semanticscholar as s2_fetch

    monkeypatch.setattr(s2_fetch.urllib.request, "urlopen", fake_s2)
    rows, dropped, channel = semanticscholar.search_semantic_scholar(
        "paged attention", limit=2, health=None)
    assert channel == "s2_search"
    assert rows[0].platform == "semanticscholar"
    assert rows[0].url == ("https://www.semanticscholar.org/paper/"
                           "83b90f4a0ae4cc214eb3cc140ccfef9cd99fac05")
    assert rows[0].author == "Woosuk Kwon, Zhuohan Li"
    assert rows[0].published_at == "2023-09-12T00:00:00Z"
    assert rows[0].metrics == {"citations": 10816}
    assert rows[1].published_at is None


def test_s2_fetch_paper_uses_abstract_and_metadata(monkeypatch):
    from air.fetch import semanticscholar

    monkeypatch.setattr(semanticscholar.urllib.request, "urlopen", fake_s2)
    url = "https://www.semanticscholar.org/paper/83b90f4a0ae4cc214eb3cc140ccfef9cd99fac05"
    result = semanticscholar.fetch_semanticscholar_paper(url, FAST)
    assert result["kind"] == "paper"
    assert result["text_source"] == "abstract"
    assert "摘要：PagedAttention manages KV cache." in result["text"]
    assert "发表处：SOSP" in result["text"]
    assert "开放 PDF：https://example.org/p.pdf" in result["text"]
    assert "ArXiv=2309.06180" in result["text"]


def test_s2_tldr_fallback_when_abstract_missing(monkeypatch):
    from air.fetch import semanticscholar

    data = dict(S2_PAPER, abstract=None)
    monkeypatch.setattr(semanticscholar.urllib.request, "urlopen",
                        lambda request, timeout: _Response(data))
    result = semanticscholar.paper_payload("83b90f4a0ae4cc214eb3cc140ccfef9cd99fac05", FAST)
    assert result["tldr"]["text"] == "Paged attention"


def test_s2_429_retries_then_succeeds(monkeypatch):
    from air.fetch import semanticscholar

    state = {"calls": 0, "sleeps": []}

    def fake(request, timeout):
        state["calls"] += 1
        if state["calls"] == 1:
            raise _http_error(429)
        return _Response(S2_SEARCH)

    monkeypatch.setattr(semanticscholar.urllib.request, "urlopen", fake)
    monkeypatch.setattr(semanticscholar, "_sleep", lambda seconds: state["sleeps"].append(seconds))
    payload = semanticscholar.search_payload("x", FAST)
    assert len(payload) == 2
    assert state["calls"] == 2
    assert len(state["sleeps"]) == 1


def test_s2_429_exhausted_is_rate_limited(monkeypatch):
    from air.fetch import semanticscholar
    from air.errors import ErrorClass

    monkeypatch.setattr(semanticscholar.urllib.request, "urlopen",
                        lambda request, timeout: (_ for _ in ()).throw(_http_error(429)))
    monkeypatch.setattr(semanticscholar, "_sleep", lambda seconds: None)
    with pytest.raises(semanticscholar.SemanticScholarError) as caught:
        semanticscholar.search_payload("x", {**FAST, "retries": 1})
    assert caught.value.error_class == ErrorClass.RATE_LIMITED.value


def test_s2_kind_for_url():
    from air.fetch.semanticscholar import kind_for_semanticscholar

    assert kind_for_semanticscholar(
        "https://www.semanticscholar.org/paper/" + "a" * 40) == "paper"
    assert kind_for_semanticscholar("https://www.semanticscholar.org/search?q=x") is None
    assert kind_for_semanticscholar("https://arxiv.org/abs/2309.06180") is None


# -------------------------------------------------------------------- Bluesky

BSKY_POST = {
    "uri": "at://did:plc:abc/app.bsky.feed.post/3n3rz3sbbey2i",
    "author": {"handle": "sipirtu.com", "displayName": "Sipirtu"},
    "record": {"text": "LangChain added Goals to LangSmith Engine.",
               "createdAt": "2026-12-03T19:28:26.727Z"},
    "likeCount": 4, "repostCount": 1, "replyCount": 2,
}


def fake_bsky(request, timeout):
    url = request.full_url
    if "searchPosts" in url:
        return _Response({"posts": [BSKY_POST, dict(BSKY_POST, uri="at://did:plc:abc/app.bsky.feed.post/r2",
                                                    author={"handle": "other.test"})]})
    if "resolveHandle" in url:
        return _Response({"did": "did:plc:abc"})
    if "getPostThread" in url:
        return _Response({"thread": {"post": BSKY_POST}})
    raise AssertionError(f"unexpected Bluesky URL {url}")


def test_bsky_search_maps_posts(monkeypatch):
    from air.discover import bluesky

    from air.fetch import bluesky as bsky_fetch

    monkeypatch.setattr(bsky_fetch.urllib.request, "urlopen", fake_bsky)
    rows, dropped, channel = bluesky.search_bluesky("langchain", limit=2, health=None)
    assert channel == "bsky_search"
    assert rows[0].platform == "bluesky"
    assert rows[0].url == "https://bsky.app/profile/sipirtu.com/post/3n3rz3sbbey2i"
    assert rows[0].author == "sipirtu.com"
    assert rows[0].published_at == "2026-12-03T19:28:26.727Z"
    assert rows[0].metrics == {"likes": 4, "reposts": 1, "replies": 2}


def test_bsky_fetch_post_resolves_handle_and_reads_text(monkeypatch):
    from air.fetch import bluesky

    calls = []

    def fake(request, timeout):
        calls.append(request.full_url)
        return fake_bsky(request, timeout)

    monkeypatch.setattr(bluesky.urllib.request, "urlopen", fake)
    result = bluesky.fetch_bluesky_post(
        "https://bsky.app/profile/sipirtu.com/post/3n3rz3sbbey2i", FAST)
    assert result["kind"] == "post"
    assert result["text"] == "LangChain added Goals to LangSmith Engine."
    assert result["text_source"] == "record_text"
    assert result["author"] == "sipirtu.com"
    assert any("resolveHandle" in url for url in calls)
    assert any("getPostThread" in url for url in calls)


def test_bsky_empty_text_is_empty_result(monkeypatch):
    from air.fetch import bluesky
    from air.errors import ErrorClass

    empty = dict(BSKY_POST, record={"text": "   ", "createdAt": "2026-12-03T19:28:26.727Z"})
    monkeypatch.setattr(bluesky.urllib.request, "urlopen",
                        lambda request, timeout: _Response({"thread": {"post": empty}}))
    with pytest.raises(bluesky.BlueskyError) as caught:
        bluesky.fetch_bluesky_post(
            "https://bsky.app/profile/did:plc:abc/post/3n3rz3sbbey2i", FAST)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_bsky_parse_post_url():
    from air.fetch.bluesky import parse_post_url

    assert parse_post_url("https://bsky.app/profile/a.test/post/r1") == ("a.test", "r1")
    assert parse_post_url("https://bsky.app/profile/a.test") is None
    assert parse_post_url("https://example.com/profile/a.test/post/r1") is None


# ------------------------------------------------------------------- 接线

V3_ACTIONS = {
    "search_hackernews": ("hn_algolia", "hn_algolia"),
    "fetch_hn_item": ("hn_firebase_item", "hn_firebase_item"),
    "search_arxiv": ("arxiv_search", "arxiv_search"),
    "fetch_arxiv_paper": ("arxiv_paper", "arxiv_paper"),
    "search_semantic_scholar": ("s2_search", "semantic_scholar_search"),
    "fetch_semantic_scholar_paper": ("s2_paper", "semantic_scholar_paper"),
    "search_bluesky": ("bsky_search", "bluesky_search"),
    "fetch_bluesky_post": ("bsky_post", "bluesky_post"),
}


def test_v3_registry_channels_have_real_probes():
    from air.adapters import PROBES
    from air.registry import load_registry

    registry = load_registry()
    for action, (channel_id, probe) in V3_ACTIONS.items():
        entry = registry["actions"][action]
        assert entry["kind"] in {"discover", "fetch"}
        channel = entry["channels"][0]
        assert channel["id"] == channel_id
        assert channel["probe"] == probe
        assert channel["probe"] != "none"
        assert probe in PROBES


def test_v3_platform_fetch_marks_all_four_fetchable():
    from air.fetchability import platform_fetchability
    from air.registry import load_registry

    registry = load_registry()["platform_fetch"]
    for platform in ("hackernews", "arxiv", "semanticscholar", "bluesky"):
        assert registry[platform]["fetchable"] is True
        assert platform_fetchability(platform) == "ok"


def test_v3_pipeline_routes_and_discovery_registry():
    from air.pipeline import FETCH_ROUTES, _DISCOVERY_REGISTRY

    routes = {route["kind"]: route for route in FETCH_ROUTES}
    for kind in ("hackernews", "arxiv", "semanticscholar", "bluesky"):
        assert kind in routes
        assert routes[kind]["raw_value"] is True
    for platform in ("hackernews", "arxiv", "semanticscholar", "bluesky"):
        assert platform in _DISCOVERY_REGISTRY


def test_v3_fetch_routes_match_real_urls():
    from air.pipeline import FETCH_ROUTES

    cases = {
        "https://news.ycombinator.com/item?id=46987559": "hackernews",
        "https://arxiv.org/abs/2312.10793v3": "arxiv",
        "https://www.semanticscholar.org/paper/" + "a" * 40: "semanticscholar",
        "https://bsky.app/profile/a.test/post/r1": "bluesky",
    }
    for url, expected in cases.items():
        matched = next(route["kind"] for route in FETCH_ROUTES if route["matches"](url))
        assert matched == expected


def test_v3_cli_exposes_discover_and_pipeline_platforms():
    from air.__main__ import build_parser

    parser = build_parser()
    for platform in ("hackernews", "arxiv", "semanticscholar", "bluesky"):
        args = parser.parse_args(["discover", platform, "--query", "x", "--limit", "2"])
        assert args.platform == platform
    args = parser.parse_args(["pipeline", "--source", "bluesky", "--query", "x"])
    assert args.source == "bluesky"
