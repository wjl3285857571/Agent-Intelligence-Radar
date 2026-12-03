"""Offline tests for the xiaoyuzhou fetch_podcast channel.

All HTTP is stubbed with fake HTML/JSON; no real request is made.
"""

import json
import urllib.error
from email.message import Message

import pytest

from air.models import Candidate


def _page(payload):
    return f"<html><head><script id=\"__NEXT_DATA__\" type=\"application/json\">{json.dumps(payload, ensure_ascii=False)}</script></head><body>壳文本，绝不允许进结构化字段</body></html>"


def _podcast_payload(episodes=None, **overrides):
    pod = {
        "pid": "6021f949a789fca4eff4492c",
        "title": "测试播客",
        "author": "主播甲",
        "brief": "一句话简介",
        "description": "<p>长简介</p>",
        "subscriptionCount": 4321,
        "episodeCount": 14,
        "latestEpisodePubDate": "2021-04-06T13:00:00.525Z",
        "episodes": episodes if episodes is not None else [
            {"eid": f"e{i}", "title": f"第{i}集", "duration": 600 + i,
             "pubDate": "2021-04-06T13:00:00.525Z", "playCount": 100 + i,
             "shownotes": None, "description": f"<p>第{i}集简介</p>",
             "enclosure": {"url": f"https://media.xyzcdn.net/{i}.mp3"}}
            for i in range(14)
        ],
    }
    pod.update(overrides)
    return {"props": {"pageProps": {"podcast": pod}}}


def _episode_payload(**overrides):
    episode = {
        "eid": "606c5b5b3f9959311fbfa128",
        "title": "【测试】第一集：播客新生代",
        "duration": 6524,
        "pubDate": "2021-04-06T13:00:00.525Z",
        "playCount": 6604,
        "shownotes": "<p>这里是 shownotes 正文。</p><p>第二段。</p>",
        "description": "<p>单集简介</p>",
        "enclosure": {"url": "https://media.xyzcdn.net/a.mp3"},
        "podcast": {"pid": "6021f949a789fca4eff4492c", "title": "测试播客",
                    "author": "主播甲", "brief": "一句话简介"},
    }
    episode.update(overrides)
    return {"props": {"pageProps": {"episode": episode}}}


PODCAST_URL = "https://www.xiaoyuzhoufm.com/podcast/6021f949a789fca4eff4492c"
EPISODE_URL = "https://www.xiaoyuzhoufm.com/episode/606c5b5b3f9959311fbfa128"


class _Response:
    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._body.encode("utf-8")


def _stub(monkeypatch, body):
    from air.fetch import xiaoyuzhou as xu

    calls = []
    monkeypatch.setattr(xu.urllib.request, "urlopen",
                        lambda request, timeout: (calls.append(request),
                                                  _Response(body))[1])
    return calls


@pytest.fixture(autouse=True)
def _no_health_sideeffect():
    # run_chain 默认 HealthStore 会写 AIR_HEALTH_PATH（conftest 已隔离到 tmp）。
    yield


def test_fetch_podcast_page_parses_structured_fields(monkeypatch):
    _stub(monkeypatch, _page(_podcast_payload()))
    from air.fetch.xiaoyuzhou import fetch_podcast

    parsed = fetch_podcast(PODCAST_URL)
    assert parsed["kind"] == "podcast"
    assert parsed["title"] == "测试播客"
    assert parsed["author"] == "主播甲"
    assert parsed["subscribers"] == 4321
    assert parsed["episode_count"] == 14
    assert len(parsed["episodes"]) == 14
    first = parsed["episodes"][0]
    assert first["title"] == "第0集"
    assert first["duration_seconds"] == 600
    assert first["published_at"] == "2021-04-06T13:00:00.525Z"
    assert first["url"] == "https://www.xiaoyuzhoufm.com/episode/e0"
    assert first["brief"] == "第0集简介"


def test_fetch_episode_page_parses_text_and_podcast(monkeypatch):
    _stub(monkeypatch, _page(_episode_payload()))
    from air.fetch.xiaoyuzhou import fetch_podcast

    parsed = fetch_podcast(EPISODE_URL)
    assert parsed["kind"] == "episode"
    assert parsed["title"] == "【测试】第一集：播客新生代"
    assert "这里是 shownotes 正文。" in parsed["text"]
    assert "script" not in parsed["text"]
    assert parsed["podcast"]["title"] == "测试播客"
    assert parsed["podcast"]["pid"] == "6021f949a789fca4eff4492c"
    assert parsed["podcast"]["url"] == PODCAST_URL


def test_missing_next_data_maps_to_upstream_broken(monkeypatch):
    from air.errors import ErrorClass
    from air.fetch.xiaoyuzhou import XiaoyuzhouError, fetch_podcast

    _stub(monkeypatch, "<html><body>没有 __NEXT_DATA__ 的页面</body></html>")
    with pytest.raises(XiaoyuzhouError) as caught:
        fetch_podcast(PODCAST_URL)
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_invalid_json_next_data_maps_to_upstream_broken(monkeypatch):
    from air.fetch.xiaoyuzhou import XiaoyuzhouError, fetch_podcast

    _stub(monkeypatch, '<script id="__NEXT_DATA__">not-json{</script>')
    with pytest.raises(XiaoyuzhouError) as caught:
        fetch_podcast(PODCAST_URL)
    assert caught.value.error_class == "UPSTREAM_BROKEN"


def test_podcast_missing_episodes_maps_to_empty_result(monkeypatch):
    from air.errors import ErrorClass
    from air.fetch.xiaoyuzhou import XiaoyuzhouError, fetch_podcast

    empty = _podcast_payload(episodes=[])
    no_key = _podcast_payload()
    no_key["props"]["pageProps"]["podcast"].pop("episodes")
    for payload in (empty, no_key):
        _stub(monkeypatch, _page(payload))
        with pytest.raises(XiaoyuzhouError) as caught:
            fetch_podcast(PODCAST_URL)
        assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_episode_without_shownotes_maps_to_empty_result(monkeypatch):
    from air.errors import ErrorClass
    from air.fetch.xiaoyuzhou import XiaoyuzhouError, fetch_podcast

    _stub(monkeypatch, _page(_episode_payload(shownotes=None, description=None)))
    with pytest.raises(XiaoyuzhouError) as caught:
        fetch_podcast(EPISODE_URL)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_episode_object_missing_maps_to_upstream_broken(monkeypatch):
    from air.errors import ErrorClass
    from air.fetch.xiaoyuzhou import XiaoyuzhouError, fetch_podcast

    _stub(monkeypatch, _page({"props": {"pageProps": {}}}))
    with pytest.raises(XiaoyuzhouError) as caught:
        fetch_podcast(EPISODE_URL)
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_non_xiaoyuzhou_url_is_input_error():
    from air.fetch.xiaoyuzhou import fetch_podcast

    with pytest.raises(ValueError):
        fetch_podcast("https://example.com/podcast/abc")
    with pytest.raises(ValueError):
        fetch_podcast("https://www.xiaoyuzhoufm.com/search?q=x")


def test_http_404_and_5xx_map_honestly(monkeypatch):
    from air.errors import ErrorClass
    from air.fetch import xiaoyuzhou as xu

    def error(code):
        return urllib.error.HTTPError(EPISODE_URL, code, "no", Message(), None)

    monkeypatch.setattr(xu.urllib.request, "urlopen",
                        lambda request, timeout: (_ for _ in ()).throw(error(404)))
    with pytest.raises(xu.XiaoyuzhouError) as caught:
        xu.fetch_podcast(EPISODE_URL)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value

    monkeypatch.setattr(xu.urllib.request, "urlopen",
                        lambda request, timeout: (_ for _ in ()).throw(error(502)))
    with pytest.raises(xu.XiaoyuzhouError) as caught:
        xu.fetch_podcast(EPISODE_URL)
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_registry_declares_fetch_podcast():
    from air.registry import load_registry

    action = load_registry()["actions"]["fetch_podcast"]
    assert action["platform"] == "xiaoyuzhou"
    assert action["kind"] == "fetch"
    channel = action["channels"][0]
    assert channel["id"] == "xiaoyuzhou_http"
    assert channel["probe"] == "xiaoyuzhou_episode"


def test_fetch_candidate_dispatches_podcast_chain(monkeypatch):
    from air import pipeline

    calls = _stub(monkeypatch, _page(_episode_payload()))
    candidate = Candidate("xiaoyuzhou", "eid", EPISODE_URL, EPISODE_URL, "", None,
                          None, "ok", "direct", "now", "", False)
    result = pipeline.fetch_candidate(candidate)
    assert result["channel"] == "xiaoyuzhou_http"
    assert result["complete"] is True
    assert result["text_len"] > 0
    assert result["title"] == "【测试】第一集：播客新生代"
    assert "xiaoyuzhoufm.com" in calls[0].full_url


def test_run_pipeline_xiaoyuzhou_episode_archives(monkeypatch, tmp_path):
    from air import pipeline

    _stub(monkeypatch, _page(_episode_payload()))
    monkeypatch.setattr(pipeline, "_distill",
                        lambda text, **kwargs: f"# distilled\n{text[:40]}\n")
    report = pipeline.run_pipeline(source="xiaoyuzhou", url=EPISODE_URL,
                                   output_dir=tmp_path, run_id="xyz1")
    assert report["errors"] == []
    assert report["selected"] == 1
    assert report["discovered_channel"] == "direct"
    assert report["fetches"][0]["channel"] == "xiaoyuzhou_http"
    assert len(report["archived"]) == 1
    archived = tmp_path / report["archived"][0]
    assert archived.exists()
    body = archived.read_text(encoding="utf-8")
    assert "source: xiaoyuzhou" in body
    assert "fetch_channel: xiaoyuzhou_http" in body
    assert "discovered_channel: direct" in body
    # 标题回填：归档文件名用单集真实标题，而不是 URL 里的 eid
    assert "606c5b5b" not in report["archived"][0]

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["source"] == "xiaoyuzhou"
    assert manifest["fetches"][0]["channel"] == "xiaoyuzhou_http"
    # manifest 存可读标题：selected_candidates 的 title 不再是 URL 里的集 ID
    assert manifest["selected_candidates"][0]["title"] == "【测试】第一集：播客新生代"
    assert "606c5b5b" not in manifest["selected_candidates"][0]["title"]


def test_run_pipeline_xiaoyuzhou_podcast_page_is_input_error(monkeypatch, tmp_path):
    from air import pipeline

    _stub(monkeypatch, _page(_podcast_payload()))
    report = pipeline.run_pipeline(source="xiaoyuzhou", url=PODCAST_URL,
                                   output_dir=tmp_path, run_id="xyz2")
    assert report["archived"] == []
    assert report["errors"][0]["error_class"] == "INPUT_ERROR"


def test_other_sources_requirement_unchanged():
    from air import pipeline

    with pytest.raises(ValueError):
        pipeline.run_pipeline(source="youtube", query=None)
    with pytest.raises(ValueError):
        pipeline.run_pipeline(source="xiaoyuzhou", query=None, url=None)
    # 未知 source 走管线既有行为：发现阶段异常记入 report.errors（INPUT_ERROR），不中断
    report = pipeline.run_pipeline(source="unknown", query="q")
    assert report["archived"] == []
    assert report["errors"][0]["error_class"] == "INPUT_ERROR"
    assert "unsupported source" in report["errors"][0]["detail"]


# ------------------------------------------------------------ B3 分页触面诊断


def test_a_podcast_with_more_episodes_than_the_first_screen_is_flagged(monkeypatch):
    """SSR 只给首屏：声明总数大于返回条数时如实记差值（不许静默当成全部）。"""
    _stub(monkeypatch, _page(_podcast_payload(episodeCount=40)))
    from air.fetch.xiaoyuzhou import fetch_podcast

    parsed = fetch_podcast(PODCAST_URL)
    assert parsed["episode_count"] == 40
    assert parsed["episodes_returned"] == 14
    assert parsed["episodes_missing"] == 26
    assert parsed["episodes_truncated"] is True


def test_a_fully_returned_podcast_is_not_flagged(monkeypatch):
    _stub(monkeypatch, _page(_podcast_payload()))
    from air.fetch.xiaoyuzhou import fetch_podcast

    parsed = fetch_podcast(PODCAST_URL)
    assert parsed["episodes_returned"] == 14
    assert parsed["episodes_missing"] == 0
    assert parsed["episodes_truncated"] is False


def test_an_unparseable_episode_count_reports_unknown_not_zero(monkeypatch):
    _stub(monkeypatch, _page(_podcast_payload(episodeCount="很多")))
    from air.fetch.xiaoyuzhou import fetch_podcast

    parsed = fetch_podcast(PODCAST_URL)
    assert parsed["episode_count"] is None
    assert parsed["episodes_missing"] is None
    assert parsed["episodes_truncated"] is False


# ------------------------------------------------- 翻页：明确不支持（需登录）


def test_podcast_payload_says_pagination_is_not_supported(monkeypatch):
    """机器可读结论：匿名只能拿首屏，别让调用方以为能翻。"""
    _stub(monkeypatch, _page(_podcast_payload(episodeCount=40)))
    from air.fetch.xiaoyuzhou import fetch_podcast

    parsed = fetch_podcast(PODCAST_URL)
    assert parsed["pagination_supported"] is False
    assert parsed["episodes_truncated"] is True


def test_max_pages_one_still_returns_the_first_screen(monkeypatch):
    calls = _stub(monkeypatch, _page(_podcast_payload()))
    from air.fetch.xiaoyuzhou import fetch_podcast

    parsed = fetch_podcast(PODCAST_URL, {"max_pages": 1})
    assert parsed["episodes_returned"] == 14
    assert len(calls) == 1


def test_max_pages_beyond_the_first_screen_is_input_error_without_a_request(monkeypatch):
    """要第 2 页 → INPUT_ERROR: pagination_unsupported，且在发请求之前就拒绝。"""
    calls = _stub(monkeypatch, _page(_podcast_payload(episodeCount=40)))
    from air.errors import ErrorClass
    from air.fetch.xiaoyuzhou import XiaoyuzhouError, fetch_podcast

    for pages in (2, 3):
        with pytest.raises(XiaoyuzhouError) as caught:
            fetch_podcast(PODCAST_URL, {"max_pages": pages})
        assert caught.value.error_class == ErrorClass.INPUT_ERROR.value
        assert str(caught.value).startswith("pagination_unsupported")
        assert "需要登录" in str(caught.value)
    # 预算纪律：被拒的翻页请求一次出站都不许发。
    assert calls == []


@pytest.mark.parametrize("bad", [0, -1, "两页", True])
def test_bad_max_pages_is_rejected_before_any_request(monkeypatch, bad):
    calls = _stub(monkeypatch, _page(_podcast_payload()))
    from air.fetch.xiaoyuzhou import XiaoyuzhouError, fetch_podcast

    with pytest.raises(XiaoyuzhouError) as caught:
        fetch_podcast(PODCAST_URL, {"max_pages": bad})
    assert caught.value.error_class == "INPUT_ERROR"
    assert calls == []


def test_max_pages_on_an_episode_url_is_ignored(monkeypatch):
    """单集页没有「页」的概念：给了 max_pages 也照常抓，不误报。"""
    _stub(monkeypatch, _page(_episode_payload()))
    from air.fetch.xiaoyuzhou import fetch_podcast

    parsed = fetch_podcast(EPISODE_URL, {"max_pages": 3})
    assert parsed["kind"] == "episode"


def test_cli_fetch_max_pages_reports_pagination_unsupported(monkeypatch, capsys):
    """真实入口：air fetch <播客页> --max-pages 2 → exit 1 + INPUT_ERROR。"""
    import sys

    calls = _stub(monkeypatch, _page(_podcast_payload(episodeCount=40)))
    from air import __main__

    monkeypatch.setattr(sys, "argv",
                        ["air", "fetch", PODCAST_URL, "--max-pages", "2", "--json"])
    with pytest.raises(SystemExit) as caught:
        __main__.main()
    assert caught.value.code == 1
    err = capsys.readouterr().err
    # 聚合错误也要把子类型露出来：类 = INPUT_ERROR，detail 带 pagination_unsupported。
    assert err.startswith("INPUT_ERROR: ")
    assert "pagination_unsupported" in err
    assert "需要登录" in err
    assert calls == []
