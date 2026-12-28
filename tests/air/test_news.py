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
