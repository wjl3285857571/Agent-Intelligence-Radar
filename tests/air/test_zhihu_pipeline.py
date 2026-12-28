"""Zhihu discovery: explicit API budget, public fallback and actual fetch wiring."""

from unittest.mock import patch

from air import pipeline
from air.discover import account_search, keenable, zhihu_open
from air.doctor import doctor
from air.registry import load_registry

URL = "https://zhuanlan.zhihu.com/p/1111111"
ITEM = {"Title": "机器人协作", "ContentType": "Article", "ContentID": "1111111", "Url": URL,
        "ContentText": "官方展示的摘要", "EditTime": 1798400000}


def test_zhihu_official_rows_reach_autopick_and_real_registered_fetch(monkeypatch, tmp_path):
    calls = []

    def official(query, params):
        calls.append((query, params["limit"]))
        return zhihu_open.parse_open_results({"Code": 0, "Data": {"Items": [ITEM]}})

    monkeypatch.setattr(zhihu_open, "search_zhihu_open", official)
    with patch.object(pipeline, "fetch_zhihu", return_value={
            "kind": "article", "title": "机器人协作", "description": "专栏正文。",
            "answers": []}) as fetch:
        report = pipeline.run_pipeline(query="机器人协作", sources=["zhihu", "zhihu"],
                                       source="all", auto_pick=True, top=1, output_dir=tmp_path)
    assert calls == [("机器人协作", 5)]
    assert fetch.call_args.args[0] == URL
    chosen = report["auto_pick"]["picked"][0]
    assert chosen["snippet"] == "官方展示的摘要" and chosen["published_at"].endswith("Z")
    assert chosen["source_channel"] == "zhihu_open_api"
    assert chosen["fetch_channel"] == "zhihu_guest"
    assert chosen["text_chars"] == len("专栏正文。") and not chosen["excerpt_only"]
    assert "zhihu" in report["platforms"]


def test_implicit_all_never_spends_official_quota(monkeypatch):
    monkeypatch.setattr(pipeline, "_DISCOVERY_REGISTRY",
                        {"zhihu": pipeline._DISCOVERY_REGISTRY["zhihu"]})
    with patch.object(zhihu_open, "search_zhihu_open", side_effect=AssertionError) as api, \
            patch.object(account_search, "search_account",
                         return_value=[{"title": "话题", "url": URL}]):
        result = pipeline.discover_all_candidates(query="话题")
    api.assert_not_called()
    assert result["platforms"]["zhihu"]["discovered_channel"] == "zhihu_search"
    assert result["platforms"]["zhihu"]["diagnostics"]["official_search"] == "skipped_implicit_all"


def test_zhihu_uses_registered_public_fallback_and_keeps_excerpt(monkeypatch, tmp_path):
    monkeypatch.setenv("AIR_KEENABLE_SEARCH", "1")
    monkeypatch.delenv("ZHIHU_OPEN_SECRET", raising=False)
    monkeypatch.delenv("AIR_BROWSER_CMD_ZHIHU_SEARCH", raising=False)
    monkeypatch.delenv("AIR_BROWSER_CMD_ZHIHU_GUEST", raising=False)
    with patch.object(keenable, "_http_post_json", return_value=(
            200, {"results": [{"url": URL, "title": "机器人协作", "snippet": "仅索引"}]})) as get:
        report = pipeline.run_pipeline(source="all", query="机器人", sources=["zhihu"],
                                       auto_pick=True, top=1, output_dir=tmp_path)
    assert get.call_args.args[0] == keenable.PUBLIC_ENDPOINT
    assert get.call_args.args[1]["query"] == "site:zhihu.com 机器人"
    assert report["platforms"]["zhihu"]["discovered_channel"] == "keenable_search"
    assert not report["archived"] and not report["fetches"]
    fallback = report["auto_pick"]["excerpt_fallbacks"][0]
    assert fallback["snippet"] == "仅索引" and fallback["excerpt_only"]


def test_no_request_for_zhihu_configuration_probes(monkeypatch):
    assert "search_zhihu" in load_registry()["actions"]
    monkeypatch.setattr("air.doctor.resolve_credential", lambda name: True)
    monkeypatch.setattr("air.config.resolve_credential", lambda name: True)
    with patch("urllib.request.urlopen", side_effect=AssertionError) as network:
        for action, channel in [("search_zhihu", "zhihu_open_api"),
                                ("search_zhihu_global", "zhihu_global_search")]:
            probe = doctor(action=action, channel=channel)[0]
            assert probe["status"] == "ok" and "zero-quota" in probe["detail"]
    network.assert_not_called()


def test_zhihu_fetch_rejects_truncated_answers_instead_of_claiming_full_text(tmp_path):
    row = {**ITEM, "ContentType": "Answer", "Url": "https://www.zhihu.com/question/99/answer/11"}
    with patch.object(zhihu_open, "search_zhihu_open", return_value=zhihu_open.parse_open_results(
            {"Code": 0, "Data": {"Items": [row]}})), patch.object(pipeline, "fetch_zhihu", return_value={
                "kind": "question", "answers": [{"content": "只有一半", "truncated": True}]}):
        result = pipeline.run_pipeline(source="all", query="机器人", sources=["zhihu"],
                                       auto_pick=True, top=1, output_dir=tmp_path)
    assert not result["auto_pick"]["picked"]
    assert result["auto_pick"]["excerpt_fallbacks"][0]["excerpt_only"]

def test_keenable_public_search_counts_only_the_actual_request(monkeypatch):
    from air.common import http_request_delta, http_request_stats

    monkeypatch.setenv("AIR_KEENABLE_SEARCH", "1")
    before = http_request_stats()
    with patch("urllib.request.urlopen") as get:
        response = get.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = b'{"results":[{"url":"https://www.zhihu.com/question/42","title":"test"}]}'
        rows, _, via = account_search.discover_account_search("zhihu", "robotics", allow_official=False)
    assert via == "keenable_search" and rows[0].metrics["keenable_mode"] == "public"
    assert http_request_delta(before) == {"total": 1, "by_host": {"api.keenable.ai": 1}}
