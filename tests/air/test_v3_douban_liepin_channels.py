"""阶段 G（v0.3.0 卡 3-B）离线契约：豆瓣 + 猎聘（游客态浏览器桥）。

全部打桩在桥层：用临时 Python 驱动冒充桥命令，不触网、不启动浏览器。
契约重点是「评分 / 薪资只透传原样文本」「限流墙与风控判对错误类」
「已暂停招聘不算正文」「搜索结果的条目地址不猜」。
"""

import json
from pathlib import Path
import shlex
import sys

import pytest

FAST = {"min_interval_ms": 0, "timeout_s": 15}


def _command(tmp_path, payload, exit_code=0, name="driver"):
    driver = tmp_path / f"{name}.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(json.dumps(payload, ensure_ascii=False))})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return {"command": [sys.executable, str(driver)], **FAST}


@pytest.fixture(autouse=True)
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


# ---------------------------------------------------------------- 豆瓣：URL 判定


@pytest.mark.parametrize("value,kind", [
    ("https://movie.douban.com/subject/1292052/", "movie"),
    ("https://movie.douban.com/subject/1292052", "movie"),
    ("https://book.douban.com/subject/1829226/", "book"),
    ("https://music.douban.com/subject/1395661/", "music"),
    ("https://movie.douban.com/subject/1292052/reviews", "movie"),
])
def test_douban_subject_urls_are_recognised(value, kind):
    from air.fetch import douban

    assert douban.kind_for_douban(value) == kind


@pytest.mark.parametrize("value", [
    "https://www.douban.com/search?q=x",
    "https://www.douban.com/people/someone/",
    "https://movie.douban.com/subject/abc/",
    "https://movie.douban.com/subject/１２３/",
    "https://x@movie.douban.com/subject/1/",
    "https://m.douban.com/people/subject/1/",
    "https://movie.douban.com/subject/1\n2/",
    "https://example.com/subject/1292052/",
    "",
])
def test_douban_non_subject_urls_are_rejected(value):
    from air.fetch import douban

    assert douban.kind_for_douban(value) is None


def test_douban_subject_url_is_built_from_kind_and_id():
    from air.fetch import douban

    assert douban.subject_url("book", "1829226") == "https://book.douban.com/subject/1829226/"


# ---------------------------------------------------------------- 豆瓣：条目读取


_DOUBAN_SUBJECT_PAYLOAD = {
    "title": "肖申克的救赎 The Shawshank Redemption",
    "year": "(1994)",
    "rating": "9.7",
    "rating_count": "3370418人评价",
    "info": "导演: 弗兰克·德拉邦特\n类型: 剧情 / 犯罪",
    "intro": "一场谋杀案使银行家安迪蒙冤入狱……",
    "tags": ["犯罪", "越狱", "励志"],
    "hot_comments": [
        {"author": "文泽尔", "text": "希望让人自由", "votes": "5257"},
        {"author": "", "text": "关于希望最强有力的注释。", "votes": ""},
    ],
    "final_url": "https://movie.douban.com/subject/1292052/",
    "blocked": False,
    "rate_limited": False,
    "login_required": False,
    "truncated": False,
    "complete": True,
}


def test_douban_subject_reads_raw_rating_and_assembles_text(tmp_path):
    from air.fetch import douban

    result = douban.fetch_douban_subject(
        "https://movie.douban.com/subject/1292052/",
        _command(tmp_path, _DOUBAN_SUBJECT_PAYLOAD))

    assert result["kind"] == "movie"
    assert result["subject_id"] == "1292052"
    # 评分必须是页面原样文本，不四舍五入、不换算成星级
    assert result["rating"] == "9.7"
    assert result["rating_available"] is True
    assert result["rating_count"] == "3370418人评价"
    assert result["tags"] == ["犯罪", "越狱", "励志"]
    assert result["text_source"] == "dom"
    assert result["complete"] is True
    for needle in ("肖申克的救赎", "豆瓣评分：9.7", "基本信息", "简介", "标签：犯罪",
                   "热门短评", "[文泽尔]", "[匿名]"):
        assert needle in result["text"]
    assert result["text"].startswith("肖申克的救赎")


def test_douban_subject_without_rating_reports_unavailable(tmp_path):
    from air.fetch import douban

    payload = dict(_DOUBAN_SUBJECT_PAYLOAD, rating="", rating_count="", title="某本书",
                   intro="简介正文")
    result = douban.fetch_douban_subject(
        "https://book.douban.com/subject/1/", _command(tmp_path, payload))

    assert result["rating"] is None
    assert result["rating_available"] is False
    assert "豆瓣评分" not in result["text"]
    assert "简介正文" in result["text"]


def test_douban_subject_without_text_is_empty_result(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import douban

    payload = dict(_DOUBAN_SUBJECT_PAYLOAD, title="", info="", intro="", tags=[],
                   hot_comments=[], rating="")
    with pytest.raises(douban.DoubanError) as excinfo:
        douban.fetch_douban_subject(
            "https://movie.douban.com/subject/1/", _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_douban_rate_limit_wall_is_rate_limited(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import douban

    payload = dict(_DOUBAN_SUBJECT_PAYLOAD, rate_limited=True)
    with pytest.raises(douban.DoubanError) as excinfo:
        douban.fetch_douban_subject(
            "https://movie.douban.com/subject/1/", _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.RATE_LIMITED.value


def test_douban_challenge_page_is_platform_blocked(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import douban

    payload = dict(_DOUBAN_SUBJECT_PAYLOAD, blocked=True)
    with pytest.raises(douban.DoubanError) as excinfo:
        douban.fetch_douban_subject(
            "https://movie.douban.com/subject/1/", _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_douban_bridge_error_class_passes_through(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import douban

    payload = {"error_class": "NEED_CONFIG", "reason": "bridge_unavailable"}
    with pytest.raises(douban.DoubanError) as excinfo:
        douban.fetch_douban_subject(
            "https://movie.douban.com/subject/1/", _command(tmp_path, payload, exit_code=2))
    assert excinfo.value.error_class == ErrorClass.NEED_CONFIG.value


def test_douban_bad_url_is_input_error():
    from air.errors import ErrorClass
    from air.fetch import douban

    with pytest.raises(douban.DoubanError) as excinfo:
        douban.fetch_douban_subject("https://www.douban.com/search?q=x", {})
    assert excinfo.value.error_class == ErrorClass.INPUT_ERROR.value


# ---------------------------------------------------------------- 豆瓣：搜索


_DOUBAN_SEARCH_PAYLOAD = {
    "results": [
        {"type": "[电影]", "title": "肖申克的救赎",
         "href": "https://www.douban.com/doubanapp/dispatch?uri=/movie/1292052",
         "rating": "9.7", "rating_count": "(3370418人评价)", "subtitle": "美国 / 剧情"},
        {"type": "[图书]", "title": "肖申克的救赎",
         "href": "https://www.douban.com/doubanapp/dispatch?uri=/book/1829226",
         "rating": "9.1", "rating_count": "(132104人评价)", "subtitle": "斯蒂芬·金"},
        {"type": "[音乐]", "title": "肖申克的救赎 原声",
         "href": "https://www.douban.com/doubanapp/dispatch?uri=/music/1401234",
         "rating": "", "rating_count": "", "subtitle": ""},
        # 类型认不出来的卡片：绝不拼一个猜的条目地址
        {"type": "[小组]", "title": "肖申克相关小组",
         "href": "https://www.douban.com/group/12345/", "rating": "", "rating_count": ""},
        # href 里没有 uri=/<kind>/<id> 的卡片同样丢弃
        {"type": "[电影]", "title": "没有 ID 的作品", "href": "", "rating": ""},
    ],
    "final_url": "https://www.douban.com/search?q=x",
    "rate_limited": False,
    "blocked": False,
    "login_required": False,
    "truncated": False,
    "complete": True,
}


def test_douban_search_maps_cards_and_keeps_raw_rating(tmp_path):
    from air.fetch import douban

    params = _command(tmp_path, _DOUBAN_SEARCH_PAYLOAD)
    payload = douban._run(douban.search_url("肖申克的救赎"), params, douban.CHANNEL_SEARCH)
    candidates = [c for c in
                  (douban._candidate_from_card(card, "肖申克的救赎")
                   for card in payload["results"]) if c is not None]

    assert len(candidates) == 3
    assert [candidate.metrics["kind"] for candidate in candidates] == ["movie", "book", "music"]
    assert candidates[0].url == "https://movie.douban.com/subject/1292052/"
    assert candidates[0].metrics["rating"] == "9.7"
    assert candidates[0].metrics["rating_available"] is True
    assert candidates[2].metrics["rating"] is None
    assert candidates[2].metrics["rating_available"] is False


def test_douban_search_returns_candidates_through_registry(monkeypatch, tmp_path):
    from air.fetch import douban

    monkeypatch.setattr(douban, "run_bridge", _fake_bridge(_DOUBAN_SEARCH_PAYLOAD))
    monkeypatch.setattr(douban, "_command", lambda params: ["fake-bridge"])
    from air.discover import x_timeline
    x_timeline._limiters.clear()

    kept, dropped, channel = douban.search_douban("肖申克的救赎", 3)
    assert channel == douban.CHANNEL_SEARCH
    assert len(kept) == 3
    assert kept[0].platform == "douban"
    assert kept[0].fetchability == "ok"
    assert dropped == {}


def test_douban_search_empty_results_is_empty_result(monkeypatch):
    from air.errors import ErrorClass
    from air.fetch import douban
    from air.registry import AllChannelsFailed

    payload = dict(_DOUBAN_SEARCH_PAYLOAD, results=[])
    monkeypatch.setattr(douban, "run_bridge", _fake_bridge(payload))
    monkeypatch.setattr(douban, "_command", lambda params: ["fake-bridge"])
    from air.discover import x_timeline
    x_timeline._limiters.clear()

    with pytest.raises(AllChannelsFailed) as excinfo:
        douban.search_douban("zqzqzq", 3)
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


# ---------------------------------------------------------------- 猎聘：URL 判定


@pytest.mark.parametrize("value", [
    "https://www.liepin.com/job/1986683341.shtml",
    "https://www.liepin.com/job/1986683341.shtml?pgRef=abc",
    "https://liepin.com/job/1.shtml",
])
def test_liepin_job_urls_are_recognised(value):
    from air.fetch import liepin

    assert liepin.kind_for_liepin(value) == "job"


@pytest.mark.parametrize("value", [
    "https://www.liepin.com/zhaopin/?key=python",
    "https://www.liepin.com/",
    "https://example.com/job/1.shtml",
    "https://m.liepin.com/job/１２３.shtml",
    "https://x@liepin.com/job/1.shtml",
    "https://www.liepin.com/job/1\n2.shtml",
    "",
])
def test_liepin_non_job_urls_are_rejected(value):
    from air.fetch import liepin

    assert liepin.kind_for_liepin(value) is None


def test_liepin_job_url_strips_search_tracking():
    from air.fetch import liepin

    assert liepin.job_url("1986683341") == "https://www.liepin.com/job/1986683341.shtml"


# ---------------------------------------------------------------- 猎聘：职位详情


_LIEPIN_JOB_PAYLOAD = {
    "title": "Python AI 开发工程师",
    "salary": "13-24k·15薪",
    "properties": "深圳-龙岗区 1年以下 统招本科 招1人 11月11日更新",
    "company": "南京广育鑫澄科技有限公司",
    "company_url": "https://www.liepin.com/company/21550989/",
    "recruiter": "余女士",
    "welfare": ["五险一金", "年终奖金"],
    "description": "岗位职责\n1. 基于Python负责AI应用开发",
    "job_status": "open",
    "final_url": "https://www.liepin.com/job/1986683341.shtml",
    "challenge": False,
    "blocked": False,
    "login_required": False,
    "truncated": False,
    "complete": True,
}


def test_liepin_job_reads_raw_salary_and_text(tmp_path):
    from air.fetch import liepin

    result = liepin.fetch_liepin_job(
        "https://www.liepin.com/job/1986683341.shtml",
        _command(tmp_path, _LIEPIN_JOB_PAYLOAD))

    assert result["kind"] == "job"
    assert result["job_id"] == "1986683341"
    # 薪资是页面原样文本，不换算成月薪区间、不去掉「·15薪」
    assert result["salary"] == "13-24k·15薪"
    assert result["salary_available"] is True
    assert result["location"] == "深圳-龙岗区"
    assert result["experience"] == "1年以下"
    assert result["education"] == "统招本科"
    assert result["company"] == "南京广育鑫澄科技有限公司"
    assert result["recruiter"] == "余女士"
    assert result["welfare"] == ["五险一金", "年终奖金"]
    assert result["text_source"] == "dom"
    for needle in ("Python AI 开发工程师", "薪资：13-24k·15薪", "职位信息", "公司：南京广育鑫澄",
                   "职位福利：五险一金", "职位介绍", "基于Python"):
        assert needle in result["text"]


def test_liepin_job_without_salary_reports_unavailable(tmp_path):
    from air.fetch import liepin

    payload = dict(_LIEPIN_JOB_PAYLOAD, salary="")
    result = liepin.fetch_liepin_job(
        "https://www.liepin.com/job/1.shtml", _command(tmp_path, payload))

    assert result["salary"] is None
    assert result["salary_available"] is False
    assert result["salary_source"] == "unavailable"
    assert "薪资：" not in result["text"]


def test_liepin_paused_job_is_empty_result(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import liepin

    payload = dict(_LIEPIN_JOB_PAYLOAD, job_status="paused", description="", title="",
                   salary="", properties="")
    with pytest.raises(liepin.LiepinError) as excinfo:
        liepin.fetch_liepin_job(
            "https://www.liepin.com/job/1.shtml", _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value
    assert "暂停招聘" in str(excinfo.value)


def test_liepin_challenge_page_is_platform_blocked(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import liepin

    payload = dict(_LIEPIN_JOB_PAYLOAD, challenge=True)
    with pytest.raises(liepin.LiepinError) as excinfo:
        liepin.fetch_liepin_job(
            "https://www.liepin.com/job/1.shtml", _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_liepin_login_redirect_is_need_credential(tmp_path):
    """游客配额用完后详情页 302 到 wow.liepin.com 落地页 → 登录墙，不是空正文。"""
    from air.errors import ErrorClass
    from air.fetch import liepin

    payload = dict(_LIEPIN_JOB_PAYLOAD, title="", salary="", properties="",
                   description="", login_redirect=True, login_required=True)
    with pytest.raises(liepin.LiepinError) as excinfo:
        liepin.fetch_liepin_job(
            "https://www.liepin.com/job/1.shtml", _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert "air login liepin" in str(excinfo.value)


# ---------------------------------------------------------------- 猎聘：搜索


_LIEPIN_SEARCH_PAYLOAD = {
    "results": [
        {"title": "Python 架构师",
         "url": "https://www.liepin.com/job/1918801083.shtml?pgRef=abc&index=0",
         "salary": "25-35k", "location": "东莞", "experience": "5-10年",
         "education": "本科", "company": "东莞市百塔网络科技有限公司",
         "tags": ["互联网", "战略融资"]},
        {"title": "Python开发工程师",
         "url": "https://www.liepin.com/job/1978492149.shtml",
         "salary": "", "location": "深圳-南山区", "experience": "3年以上",
         "education": "本科", "company": "前海橙色魔方", "tags": []},
    ],
    "final_url": "https://www.liepin.com/zhaopin/?key=python",
    "challenge": False,
    "blocked": False,
    "login_required": False,
    "truncated": False,
    "complete": True,
}


def test_liepin_search_returns_candidates_through_registry(monkeypatch):
    from air.fetch import liepin

    monkeypatch.setattr(liepin, "run_bridge", _fake_bridge(_LIEPIN_SEARCH_PAYLOAD))
    monkeypatch.setattr(liepin, "_command", lambda params: ["fake-bridge"])
    from air.discover import x_timeline
    x_timeline._limiters.clear()

    kept, dropped, channel = liepin.search_liepin("python", 5)
    assert channel == liepin.CHANNEL_SEARCH
    assert len(kept) == 2
    # 结果卡里的溯源参数不进候选地址
    assert kept[0].url == "https://www.liepin.com/job/1918801083.shtml"
    assert kept[0].metrics["salary"] == "25-35k"
    assert kept[0].metrics["salary_available"] is True
    assert kept[0].author == "东莞市百塔网络科技有限公司"
    # 拿不到薪资的职位：None + False，不补数字
    assert kept[1].metrics["salary"] is None
    assert kept[1].metrics["salary_available"] is False
    assert dropped == {}


def test_liepin_search_empty_results_is_empty_result(monkeypatch):
    from air.errors import ErrorClass
    from air.fetch import liepin
    from air.registry import AllChannelsFailed

    payload = dict(_LIEPIN_SEARCH_PAYLOAD, results=[])
    monkeypatch.setattr(liepin, "run_bridge", _fake_bridge(payload))
    monkeypatch.setattr(liepin, "_command", lambda params: ["fake-bridge"])
    from air.discover import x_timeline
    x_timeline._limiters.clear()

    with pytest.raises(AllChannelsFailed) as excinfo:
        liepin.search_liepin("python", 3)
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


# ---------------------------------------------------------------- 注册表 / 接线

G_PLATFORMS = {
    "search_douban": ("douban_search_browser", "douban_search"),
    "fetch_douban_subject": ("douban_subject_browser", "douban_subject"),
    "search_liepin": ("liepin_search_browser", "liepin_search"),
    "fetch_liepin_job": ("liepin_job_browser", "liepin_job"),
}


def test_g_registry_channels_have_real_probes():
    from air.adapters import PROBES
    from air.registry import load_registry

    registry = load_registry()
    for action, (channel_id, probe) in G_PLATFORMS.items():
        entry = registry["actions"][action]
        assert entry["kind"] in {"discover", "fetch"}
        channel = entry["channels"][0]
        assert channel["id"] == channel_id
        assert channel["probe"] == probe
        assert channel["probe"] != "none"
        assert probe in PROBES
        # 桥通道必须声明自己的命令环境变量与兜底，doctor 才知道怎么判定
        params = channel["params"]
        assert params["command_env"].startswith("AIR_BROWSER_CMD_")
        assert params["command_env"].isupper()
        assert params["fallback_command_env"] == "AIR_BROWSER_CMD"


def test_g_platform_fetch_marks_both_fetchable():
    from air.fetchability import platform_fetchability
    from air.registry import load_registry

    registry = load_registry()["platform_fetch"]
    for platform in ("douban", "liepin"):
        assert registry[platform]["fetchable"] is True
        assert platform_fetchability(platform) == "ok"


def test_g_pipeline_routes_and_discovery_registry():
    from air.pipeline import FETCH_ROUTES, _DISCOVERY_REGISTRY, _DISCOVER_ACTIONS

    routes = {route["kind"]: route for route in FETCH_ROUTES}
    for kind in ("douban", "liepin"):
        assert kind in routes
        assert routes[kind]["raw_value"] is True
        assert kind in _DISCOVERY_REGISTRY
        assert _DISCOVER_ACTIONS[kind].startswith("search_")


def test_g_fetch_routes_match_real_urls():
    from air.pipeline import FETCH_ROUTES

    cases = {
        "https://movie.douban.com/subject/1292052/": "douban",
        "https://book.douban.com/subject/1829226/": "douban",
        "https://music.douban.com/subject/1395661/": "douban",
        "https://www.liepin.com/job/1986683341.shtml": "liepin",
    }
    for url, expected in cases.items():
        matched = next(route["kind"] for route in FETCH_ROUTES if route["matches"](url))
        assert matched == expected
    # 其它豆瓣页面（搜索页 / 用户页）不落进豆瓣条目路由
    assert "douban" != next(
        route["kind"] for route in FETCH_ROUTES
        if route["matches"]("https://www.douban.com/search?q=x"))


def test_g_cli_exposes_discover_and_pipeline_platforms():
    from air.__main__ import build_parser

    parser = build_parser()
    for platform in ("douban", "liepin"):
        args = parser.parse_args(["discover", platform, "--query", "x", "--limit", "2"])
        assert args.platform == platform
        args = parser.parse_args(["pipeline", "--source", platform, "--query", "x"])
        assert args.source == platform


def test_g_fetch_candidate_dispatches_douban_and_liepin(monkeypatch):
    """pipeline.fetch_candidate 走各自注册的 action，不落到 read_web。"""
    from air import pipeline
    from air.models import Candidate

    seen = []

    def fake_run_chain(action, callables, *, health=None, now=None, channel_ids=None):
        seen.append(action)
        channel_id = next(iter(callables))
        value = {"text": "正文", "complete": True, "title": "标题",
                 "text_source": "dom"}
        from air.models import FetchOutcome
        return FetchOutcome(action, value, [], channel_id)

    monkeypatch.setattr(pipeline, "run_chain", fake_run_chain)

    def candidate(platform, url):
        return Candidate(platform=platform, title="t", url=url,
                         canonical_url=url, author="", published_at=None,
                         metrics=None, fetchability="ok", source_channel="c",
                         discovered_at="2026-12-04", query="q")

    douban_result = pipeline.fetch_candidate(
        candidate("douban", "https://movie.douban.com/subject/1292052/"))
    liepin_result = pipeline.fetch_candidate(
        candidate("liepin", "https://www.liepin.com/job/1.shtml"))

    assert seen == ["fetch_douban_subject", "fetch_liepin_job"]
    assert douban_result["channel"] == "douban_subject_browser"
    assert liepin_result["channel"] == "liepin_job_browser"
    assert douban_result["text_source"] == "dom"
    assert liepin_result["title"] == "标题"


# ---------------------------------------------------------------- 打桩工具


class _FakeResult:
    def __init__(self, payload):
        self.returncode = 0
        self.payload = payload
        self.login_required = bool(payload.get("login_required"))
        self.truncated = bool(payload.get("truncated"))
        self.complete = bool(payload.get("complete", True))
        self.elapsed_ms = 0


def _fake_bridge(payload):
    def run_bridge(command, url, *, timeout, timeout_reason, error):
        return _FakeResult(payload)

    return run_bridge

@pytest.mark.parametrize("source,script,expected", [
    ("http://movie.douban.com/subject/1292052/?from=share", "douban_subject",
     "https://movie.douban.com/subject/1292052/"),
    ("https://m.douban.com/book/subject/1829226?from=share", "douban_subject",
     "https://book.douban.com/subject/1829226/"),
    ("https://music.douban.com/subject/1395661/reviews#more", "douban_subject",
     "https://music.douban.com/subject/1395661/"),
    ("https://www.liepin.com/job/1986683341.shtml?pgRef=share", "liepin_job",
     "https://www.liepin.com/job/1986683341.shtml"),
    ("http://m.liepin.com/job/1986683341.shtml#job", "liepin_job",
     "https://www.liepin.com/job/1986683341.shtml"),
])
def test_shared_detail_urls_reach_real_script_as_canonical_targets(
        monkeypatch, tmp_path, source, script, expected):
    from air.fetch.douban import fetch_douban_subject
    from air.fetch.liepin import fetch_liepin_job

    # 走真实 shell 参数校验与暂存。仅用离线驱动回显桥收到的目标，不启动浏览器。
    driver = tmp_path / "driver.py"
    driver.write_text(
        'import json, re, sys, pathlib\n'
        "path = re.search(r'readFileSync\\(\"([^\"]+/url)\"', sys.stdin.read())[1]\n"
        'url = pathlib.Path(path).read_text()\n'
        'print("__AIR_JSON__" + json.dumps(dict(title=url, description="JD")))\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_BRIDGE_CMD", shlex.join([sys.executable, str(driver)]))
    bridge = Path(__file__).resolve().parents[2] / "examples/browser_bridge" / f"{script}.sh"
    fetch = fetch_douban_subject if script == "douban_subject" else fetch_liepin_job
    result = fetch(source, dict(FAST, command=["bash", str(bridge)]))
    assert result["title"] == result["final_url"] == expected
    assert result["url"] == source


def test_douban_probe_skips_non_subject_search_results(monkeypatch):
    from types import SimpleNamespace
    from air import adapters
    from air.fetch import douban

    rows = [SimpleNamespace(url="https://www.douban.com/group/topic/1/")]
    monkeypatch.setattr(adapters, "_douban_probe_rows", lambda *_: rows)
    with pytest.raises(adapters.ProbeError) as exc:
        adapters.douban_subject(10, {})
    assert exc.value.error_class == "EMPTY_RESULT"
    rows.append(SimpleNamespace(url="https://movie.douban.com/subject/1292052/"))
    monkeypatch.setattr(douban, "_run", lambda *_: _DOUBAN_SUBJECT_PAYLOAD)
    ok, detail = adapters.douban_subject(10, {})
    assert ok and "1292052" in detail
