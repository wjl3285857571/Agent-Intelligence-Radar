"""Rolling UTC windows use source time, never the local discovery clock."""
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from air import __main__, pipeline, time_window
from air.discover import hackernews, news
from air.models import Candidate

END = "2026-12-28T00:00:00Z"
START = "2026-11-28T00:00:00Z"


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    from datetime import datetime
    monkeypatch.setattr(time_window, "utc_now", lambda: datetime.fromisoformat(END))


def hit(name, date, *, platform="web", channel="web", metrics=None):
    url = "https://example.org/" + name
    return Candidate(platform, name, url, url, "", date, metrics or {}, "ok", channel, END, "")


def register(monkeypatch, **groups):
    def build(items):
        def discover(**options):
            return items, {}, "fixture"
        return discover
    monkeypatch.setattr(pipeline, "_DISCOVERY_REGISTRY", {k: build(v) for k, v in groups.items()})


def test_before_dedupe_closed_interval_and_dated_index_only(tmp_path, monkeypatch):
    register(monkeypatch,
             first=[hit("shared", "2026-11-27T23:59:59Z"), hit("old", "2024-12-27"),
                    hit("future", "2026-12-28T00:00:01Z"), hit("broken", "invalid"),
                    hit("unknown", None, metrics={"seen_at": END})],
             second=[hit("shared", START), hit("end", "2026-12-28T08:00:00+08:00"),
                     hit("index", None, platform="gdelt", channel="gdelt_doc", metrics={"seen_at": END})])
    result = pipeline.run_pipeline(source="all", query="robotics", days=30, top=8, output_dir=tmp_path)
    window = result["time_window"]
    assert (window["start_utc"], window["end_utc"]) == (START, END)
    assert window["counts"] == {"older": 2, "future": 1, "undated": 2, "published": 2, "indexed": 1}
    assert not result["duplicates"] and not result["archived"] and not result["fetches"]
    assert {r["title"] for r in result["selected_candidates"]} == {"shared", "end", "index"}
    assert {r["title"] for r in window["undated"]} == {"unknown", "broken"}
    assert result["selected_candidates"][-1]["published_at"] is None
    assert result["selected_candidates"][-1]["seen_at"] == END
    md = Path(result["report_path"]).read_text()
    assert "GDELT 收录" in md and "日期待核" in md and "30 天" in md
    assert "https://example.org/shared" in md and "https://example.org/old" not in md
    assert "https://example.org/future" not in md
    assert json.loads(Path(result["manifest"]).read_text())["time_window"] == window


def test_auto_pick_never_fetches_undated_or_out_of_window_items(tmp_path, monkeypatch):
    register(monkeypatch, first=[hit("old", "2020-01-01"), hit("undated", None), hit("fresh", END)])
    seen = []

    def fetch(c):
        seen.append(c.title)
        return {"title": c.title, "text": "body", "channel": "fixture", "complete": True, "fetched_at": END}

    report = pipeline.discover_and_autopick(query="old", top=1, days=7, fetcher=fetch,
                                            output_dir=tmp_path, profile="news")
    assert seen == ["fresh"] and report["selected"] == 1
    assert report["selected_candidates"][0]["published_at"] == END
    assert report["time_window"]["counts"]["undated"] == 1
    assert "已取全文" in Path(report["report_path"]).read_text()


@pytest.mark.parametrize("days", [0, -1, True, 1.5, "10", 10**10])
def test_invalid_windows_rejected_before_discovery(days, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "_DISCOVERY_REGISTRY", {"first": lambda **kw: pytest.fail("discovery")})
    with pytest.raises(ValueError, match="days"):
        pipeline.run_pipeline(source="all", query="robots", days=days, output_dir=tmp_path)


def test_direct_urls_and_blank_queries_do_not_start_window_search(tmp_path):
    for extra in [{"url": "https://example.org"}, {"query": " "}, {"query": "x", "url": "https://example.org"}]:
        with pytest.raises(ValueError, match="query|URL"):
            pipeline.run_pipeline(source="all", days=5, output_dir=tmp_path, **extra)


def test_pushdown_to_both_news_channels_and_hn_preserves_the_input_query(tmp_path, monkeypatch):
    observed = {}

    def response(endpoint, args, timeout):
        if "gdelt" in endpoint:
            observed["gdelt"] = args["timespan"]
            return json.dumps({"articles": [{"title": "item", "seendate": "20261226T120000Z",
                                             "url": "https://example.org/press"}]})
        observed["google"] = args["q"]
        return """<rss version="2.0"><channel><item><title>Latest news</title>
            <link>https://news.google.com/rss/articles/abc</link>
            <pubDate>Sun, 27 Dec 2026 02:00:47 GMT</pubDate></item></channel></rss>"""

    def hn(url, *args, **kwargs):
        observed["hn"] = parse_qs(urlsplit(url).query)["numericFilters"][0]
        return {"hits": [{"objectID": "301", "title": "fresh", "created_at_i": 1798329600}]}

    monkeypatch.setattr(news, "_get", response)
    monkeypatch.setattr(hackernews, "_json", hn)
    report = pipeline.run_pipeline(source="all", sources=["gdelt", "google_news", "hackernews"],
                                   query="robots", days=30, top=4, output_dir=tmp_path)
    assert observed["gdelt"] == "30d" and observed["google"] == "robots when:30d"
    from datetime import datetime
    assert observed["hn"] == (f"created_at_i>={int(datetime.fromisoformat(START).timestamp())},"
                              f"created_at_i<={int(datetime.fromisoformat(END).timestamp())}")
    assert report["selected"] == 3 and not report["errors"]
    assert report["query"] == "robots" and "仅标题" in Path(report["report_path"]).read_text()


def test_single_source_window_needs_no_model_and_handles_empty_results(tmp_path, monkeypatch):
    register(monkeypatch, hackernews=[hit("archived", "2020-01-01")])
    monkeypatch.setattr(pipeline, "resolve_distill_model", lambda: pytest.fail("unwanted model"))
    report = pipeline.run_pipeline(source="hackernews", query="robot", days=30, output_dir=tmp_path)
    assert report["selected"] == 0 and not report["errors"]
    assert "窗内无可用候选" in Path(report["report_path"]).read_text()


def test_partial_failure_and_unsafe_markdown_stay_visible_without_injection(tmp_path, monkeypatch):
    item = hit("item", END)
    item.title = "[click](file:///x)\n# Fake <img>"
    item.url = "https://example.org/abc)?q=(sample"
    register(monkeypatch, first=[item])

    def broken(**kw):
        raise pipeline.PipelineError("unreachable", "RATE_LIMITED")
    monkeypatch.setitem(pipeline._DISCOVERY_REGISTRY, "broken", broken)
    report = pipeline.run_pipeline(source="all", query="topic\n## bad", days=1, output_dir=tmp_path)
    text = Path(report["report_path"]).read_text()
    assert "RATE_LIMITED" in text and "<img>" not in text and "\n## bad" not in text
    assert "](file:" not in text and "%29" in text and "%28" in text
    assert len(report["errors"]) == 1 and report["selected"] == 1


@pytest.mark.parametrize("extra,expected", [([], 3), (["--top", "1"], 1)])
def test_cli_uses_explicit_top_one(monkeypatch, capsys, extra, expected):
    seen = {}

    def capture(**kw):
        seen.update(kw)
        return {"errors": [], "run_id": "r", "selected": 0, "archived": []}

    monkeypatch.setattr(__main__, "run_pipeline", capture)
    monkeypatch.setattr(sys, "argv", ["air", "pipeline", "--source", "all", "--query", "robotics",
                                     "--days", "7", "--auto-pick", "--json", *extra])
    __main__.main()
    assert seen["top"] == expected and seen["days"] == 7


def test_no_days_preserves_discovery_shape(tmp_path, monkeypatch):
    register(monkeypatch, first=[hit("unknown", None)])
    report = pipeline.run_pipeline(source="all", query="robots", output_dir=tmp_path)
    assert report["selected"] == 1
    assert "time_window" not in report and "report_path" not in report
    assert not (tmp_path / "report.md").exists()

def test_failed_provider_is_not_an_empty_search(tmp_path, monkeypatch):
    def broken(**kwargs):
        raise pipeline.PipelineError("rate limit", "RATE_LIMITED")
    monkeypatch.setattr(pipeline, "_DISCOVERY_REGISTRY", {"gdelt": broken})
    report = pipeline.run_pipeline(source="gdelt", query="robotics", days=1, output_dir=tmp_path)
    body = Path(report["report_path"]).read_text()
    assert report["errors"] and "RATE_LIMITED" in body and "检索失败" in body
    assert "窗内无可用候选。" not in body


def test_window_never_spends_implicit_official_zhihu_quota(tmp_path, monkeypatch):
    def discover(*, allow_official, **kwargs):
        assert allow_official is False
        return [hit("fresh", END)], {}, "fixture"
    monkeypatch.setattr(pipeline, "_DISCOVERY_REGISTRY", {"zhihu": discover})
    report = pipeline.run_pipeline(source="all", query="topic", days=3, output_dir=tmp_path)
    assert report["selected"] == 1 and not report["errors"]
    assert report["platforms"]["zhihu"]["diagnostics"]["official_search"] == "skipped_implicit_all"
