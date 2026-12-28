"""Network-free contract tests for free news discovery."""
import json
import sys
import urllib.error
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest

from air import __main__, pipeline
from air.discover import news
from air.doctor import doctor
from air.registry import AllChannelsFailed, load_registry


class Response:
    def __init__(self, data):
        self.body = (data if isinstance(data, str) else json.dumps(data)).encode()

    def read(self, *args):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


ARTICLE = {"url": "https://press.example.org/robot?utm_source=news",
           "title": "Robotics & change", "domain": "press.example.org",
           "language": "English", "sourcecountry": "Canada", "seendate": "20261226T140000Z"}


def test_gdelt_search_encodes_keywords_and_keeps_seen_time_separate_from_publication():
    query = 'robot & climate+变化'
    data = {"articles": [ARTICLE, ARTICLE, {}, {**ARTICLE, "url": "file:///no"},
                         {**ARTICLE, "url": "http://localhost/ignore"}]}
    with patch("urllib.request.urlopen", return_value=Response(data)) as get:
        rows, dropped, used = news.search_news(query, 300, source="gdelt")
    assert len(rows) == 1 and used == "gdelt_doc"
    assert dropped["duplicate"] == 1
    assert rows[0].canonical_url == "https://press.example.org/robot"
    assert rows[0].published_at is None
    assert rows[0].metrics["seen_at"] == "2026-12-26T14:00:00Z"
    assert rows[0].author == "press.example.org"
    assert rows[0].platform == "gdelt"
    req = get.call_args.args[0]
    actual = urlsplit(req.full_url)
    assert actual.hostname == "api.gdeltproject.org"
    params = parse_qs(actual.query)
    assert params["query"] == [query] and params["maxrecords"] == ["250"]
    assert params["mode"] == ["artlist"] and params["format"] == ["json"]
    assert "Authorization" not in req.headers


@pytest.mark.parametrize("query,limit", [("  ", 1), ("q", 0), ("q", -1)])
def test_bad_input_before_http(query, limit):
    with patch("urllib.request.urlopen") as get, pytest.raises(ValueError):
        news.search_news(query, limit, source="gdelt")
    get.assert_not_called()


@pytest.mark.parametrize("payload,expected", [
    ({"articles": []}, "EMPTY_RESULT"), ({"articles": [None, 17]}, "UPSTREAM_BROKEN"),
    ("<html>bad</html>", "UPSTREAM_BROKEN"), ({"other": []}, "UPSTREAM_BROKEN"),
    ("Please limit requests to one every 5 seconds.", "RATE_LIMITED"),
])
def test_gdelt_distinguishes_no_matches_from_failure(payload, expected):
    with patch("urllib.request.urlopen", return_value=Response(payload)), pytest.raises(AllChannelsFailed) as err:
        news.search_news("robotics", source="gdelt")
    assert err.value.error_class == expected


def test_gdelt_doctor_and_discovery_cli(monkeypatch, capsys):
    assert not load_registry()["actions"]["search_news"]["channels"][0].get("needs")
    with patch("urllib.request.urlopen", return_value=Response({"articles": [ARTICLE]})):
        assert doctor(action="search_news", channel="gdelt_doc")[0]["status"] == "ok"
        monkeypatch.setattr(sys, "argv", ["air", "discover", "gdelt", "--query", "robotics", "--json"])
        __main__.main()
    data = json.loads(capsys.readouterr().out)
    assert data["source_channel"] == ["gdelt_doc"]
    assert data["candidates"][0]["platform"] == "gdelt"


def test_gdelt_pipeline_routing_and_pick(tmp_path):
    def fake_fetch(candidate):
        assert candidate.platform == "gdelt"
        return {"text": "public article body", "channel": "generic_http", "complete": True}

    with patch("urllib.request.urlopen", return_value=Response({"articles": [ARTICLE]})):
        report = pipeline.discover_and_autopick(query="robotics", sources=["gdelt"], top=1,
                                                fetcher=fake_fetch, output_dir=tmp_path)
    assert report["platforms"]["gdelt"]["discovered_channel"] == "gdelt_doc"
    assert report["fetches"][0]["platform"] == "gdelt"
    assert report["counters"]["discover_actions"] == {"search_news": 1}
    assert not report["errors"]

def test_pure_pipeline_restricts_discovery_to_selected_news_source(tmp_path):
    with patch("urllib.request.urlopen", return_value=Response({"articles": [ARTICLE]})) as get:
        report = pipeline.run_pipeline(source="all", query="robotics", sources=["gdelt"],
                                       output_dir=tmp_path)
    assert get.call_count == 1 and report["selected"] == 1
    assert set(report["platforms"]) == {"gdelt"}
    assert not report["fetches"] and not report["archived"]

def test_gdelt_explicit_interval_and_rate_limit():
    with patch("urllib.request.urlopen", return_value=Response({"articles": [ARTICLE]})) as get:
        news.gdelt("coffee", 2, {"days": 7})
    assert parse_qs(urlsplit(get.call_args.args[0].full_url).query)["timespan"] == ["7d"]
    error = urllib.error.HTTPError("https://api.gdeltproject.org/", 429, "limit", {}, None)
    with patch("urllib.request.urlopen", side_effect=error), pytest.raises(AllChannelsFailed) as failure:
        news.search_news("coffee", source="gdelt")
    assert failure.value.error_class == "RATE_LIMITED"

RSS = """<rss version="2.0"><channel><title>Google News</title>
<item><title>Robot launch - Daily</title><link>https://news.google.com/rss/articles/example</link>
<pubDate>Sun, 27 Dec 2026 02:00:47 GMT</pubDate><source url="https://daily.example">Daily</source>
<description>&lt;a href="https://other.example/"&gt;untrusted&lt;/a&gt;</description></item>
</channel></rss>"""


def test_google_news_encodes_keywords_preserves_publisher_and_marks_index_only():
    with patch("urllib.request.urlopen", return_value=Response(RSS)) as get:
        rows, _, channel = news.search_news("机器人 & AI", source="google_news")
    req = get.call_args.args[0]
    assert urlsplit(req.full_url).hostname == "news.google.com"
    assert parse_qs(urlsplit(req.full_url).query)["q"] == ["机器人 & AI"]
    assert parse_qs(urlsplit(req.full_url).query)["hl"] == ["zh-CN"]
    assert channel == "google_news_rss"
    hit = rows[0]
    assert hit.platform == "google_news" and hit.metrics["excerpt_only"] is True
    assert hit.author == "Daily"
    assert hit.url.endswith("articles/example")
    assert hit.published_at == "2026-12-27T02:00:47Z"
    with pytest.raises(pipeline.PipelineError, match="google_news_index_only"):
        pipeline.fetch_candidate(hit)


@pytest.mark.parametrize("bad,kind", [
    ({"articles": []}, "EMPTY_RESULT"), ("not json", "UPSTREAM_BROKEN"),
    ("Please limit requests to one every 5 seconds.", "RATE_LIMITED")])
def test_google_news_takes_over_and_retains_failure_reason(tmp_path, bad, kind):
    with patch("urllib.request.urlopen", side_effect=[Response(bad), Response(RSS)]) as get:
        result = pipeline.run_pipeline(source="all", sources=["news"], query="robotics", top=2,
                                       auto_pick=True, output_dir=tmp_path)
    assert get.call_count == 2
    assert not result["errors"] and not result["fetches"]
    assert result["auto_pick"]["excerpt_fallbacks"][0]["excerpt_only"]
    platform = result["platforms"]["news"]
    assert platform["discovered_channel"] == "google_news_rss"
    assert platform["diagnostics"]["fallback"] == [{"channel": "gdelt_doc", "error_class": kind}]
    assert result["selected_candidates"][0]["platform"] == "google_news"


def test_primary_success_does_not_duplicate_requests():
    with patch("urllib.request.urlopen", return_value=Response({"articles": [ARTICLE]})) as get:
        rows, _, via = news.search_news("robotics")
    assert via == "gdelt_doc" and len(rows) == get.call_count == 1


@pytest.mark.parametrize("feed,kind", [
    ("<rss><channel/></rss>", "EMPTY_RESULT"),
    ("<html>captcha</html>", "UPSTREAM_BROKEN"),
    ("<!DOCTYPE rss><rss/>", "UPSTREAM_BROKEN"),
    (RSS.replace("https://news.google.com", "http://localhost"), "UPSTREAM_BROKEN"),
])
def test_invalid_google_news_is_not_a_success(feed, kind):
    with patch("urllib.request.urlopen", return_value=Response(feed)), pytest.raises(AllChannelsFailed) as exc:
        news.search_news("topic", source="google_news")
    assert exc.value.error_class == kind


def test_news_single_source_does_not_require_a_model_or_touch_other_platforms(tmp_path, monkeypatch):
    monkeypatch.delenv("AIR_DISTILL_MODEL")
    with patch("urllib.request.urlopen", return_value=Response(RSS)) as get:
        result = pipeline.run_pipeline(source="google_news", query="robotics", output_dir=tmp_path)
    assert result["source"] == "google_news" and get.call_count == 1
    assert result["selected_candidates"][0]["published_at"] == "2026-12-27T02:00:47Z"
    assert not result["errors"] and result["selected"] == 1

def test_han_query_prefers_localized_rss_and_can_fall_back_to_gdelt():
    diag = {}
    with patch("urllib.request.urlopen", side_effect=[Response("<html/>"), Response({"articles": [ARTICLE]})]) as get:
        rows, _, channel = news.search_news("机器人", diagnostics=diag)
    hosts = [urlsplit(call.args[0].full_url).hostname for call in get.call_args_list]
    assert hosts == ["news.google.com", "api.gdeltproject.org"]
    assert channel == "gdelt_doc" and rows[0].platform == "gdelt"
    assert diag["fallback"] == [{"channel": "google_news_rss", "error_class": "UPSTREAM_BROKEN"}]


def test_all_invokes_news_once_even_when_both_aliases_are_available(monkeypatch):
    def blank(**kwargs):
        return [], {}, "empty"

    for source in list(pipeline._DISCOVERY_REGISTRY):
        if source not in news.NEWS_SOURCES:
            monkeypatch.setitem(pipeline._DISCOVERY_REGISTRY, source, blank)
    with patch("urllib.request.urlopen", return_value=Response(RSS)) as get:
        result = pipeline.discover_all_candidates(query="机器人")
    assert get.call_count == 1
    assert result["platforms"]["news"]["kept"] == 1
    assert not {"google_news", "gdelt"} & result["platforms"].keys()
