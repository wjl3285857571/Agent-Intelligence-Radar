import json
from air.models import Candidate
from air.quality import canonicalize_url, filter_candidates


def candidate(url="https://example.com/a", title="A", canonical=None):
    return Candidate(
        platform="rss", title=title, url=url,
        canonical_url=canonical or canonicalize_url(url), author="author",
        published_at=None, metrics=None, fetchability="ok",
        source_channel="rss_http", discovered_at="2026-11-29T00:00:00Z", query="",
    )


def test_quality_gate_counts_missing_bad_and_duplicate():
    kept, dropped = filter_candidates([
        candidate(title=""),
        candidate(url="ftp://example.com/a"),
        candidate(url="https://example.com/b", canonical="https://example.com/same"),
        candidate(url="https://example.com/c", canonical="https://example.com/same"),
    ])
    assert len(kept) == 1
    assert dropped == {"missing_field": 1, "bad_url": 1, "duplicate": 1}


def test_canonicalize_removes_tracking_and_normalizes_host():
    assert canonicalize_url("HTTP://Example.COM/path/?utm_source=x&b=2&fbclid=y") == "http://example.com/path?b=2"
    assert canonicalize_url("https://youtu.be/abc123?utm_source=x") == "https://www.youtube.com/watch?v=abc123"
    assert canonicalize_url("https://www.youtube.com/watch?v=abc123&feature=youtu.be") == "https://www.youtube.com/watch?v=abc123"


def test_parse_rss_and_atom_items():
    from air.discover.rss import parse_feed

    payload = b'''<?xml version="1.0"?><rss xmlns:dc="urn:test"><channel><item><title>One</title><link>https://example.com/1</link><dc:creator>A</dc:creator><pubDate>Sun, 29 Nov 2026 00:00:00 GMT</pubDate></item></channel></rss>'''
    candidates, dropped = parse_feed(payload, "https://example.com/feed", "rss_http", "")
    assert candidates[0].title == "One"
    assert candidates[0].published_at == "2026-11-29T00:00:00Z"
    assert dropped == {}

    atom = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Two</title><link href="https://example.com/2"/><author><name>B</name></author><updated>2026-11-29T01:00:00+00:00</updated></entry></feed>'''
    candidates, _ = parse_feed(atom, "https://example.com/feed", "rss_http", "")
    assert candidates[0].author == "B"
    assert candidates[0].url == "https://example.com/2"


def test_parse_feed_drops_malformed_http_url_without_losing_valid_items():
    from air.discover.rss import parse_feed

    payload = b'''<rss version="2.0"><channel><item><title>Broken</title><link>http://[bad</link></item><item><title>Good</title><link>https://example.com/good</link></item></channel></rss>'''
    candidates, dropped = parse_feed(payload, "https://example.com/feed", "rss_http", "")

    assert [candidate.title for candidate in candidates] == ["Good"]
    assert dropped == {"bad_url": 1}


def test_youtube_records_yt_dlp_fields(monkeypatch):
    from air.discover import youtube

    monkeypatch.setattr(youtube, "_run_ytdlp", lambda query, limit: [
        {"id": "abc123", "title": "Video", "uploader": "Creator", "upload_date": "20261129"}
    ])
    rows, dropped, channel = youtube.discover_youtube("q", limit=1)
    assert rows[0].canonical_url == "https://www.youtube.com/watch?v=abc123"
    assert rows[0].author == "Creator"
    assert rows[0].fetchability == "ok"
    assert channel == "ytdlp_search"
    assert dropped == {}


def test_youtube_falls_back_to_invidious(monkeypatch):
    from air.discover import youtube

    monkeypatch.setattr(youtube, "_run_ytdlp", lambda query, limit: (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(youtube, "_invidious_search", lambda query, limit: [
        {"videoId": "xyz", "title": "Fallback", "author": "A", "published": 1795939200}
    ])
    rows, dropped, channel = youtube.discover_youtube("q", limit=1)
    assert rows[0].canonical_url == "https://www.youtube.com/watch?v=xyz"
    assert rows[0].source_channel == "invidious_search"
    assert rows[0].published_at == "2026-11-29T08:00:00Z"
    assert channel == "invidious_search"
    assert dropped == {}


def test_watermark_filters_old_candidates(tmp_path, monkeypatch):
    from air.discover.watermarks import WatermarkStore

    store = WatermarkStore(tmp_path / "watermarks.json")
    rows = [candidate(url="https://example.com/new"), candidate(url="https://example.com/old")]
    store.update("hn", rows[1])
    assert [x.url for x in store.filter_new("hn", rows)] == ["https://example.com/new"]
    assert json.loads((tmp_path / "watermarks.json").read_text())["hn"]["last_seen_id"] == "https://example.com/old"


def test_registry_registers_phase_two_channels():
    from air.registry import load_registry

    actions = load_registry()["actions"]
    assert [row["id"] for row in actions["search_youtube"]["channels"]] == [
        "ytdlp_search", "invidious_search",
    ]
    assert actions["fetch_feed"]["channels"][0]["id"] == "rss_http"
