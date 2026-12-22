import json
import shlex
import sys

import pytest

from air.errors import ErrorClass
from air.health import HealthStore
from air.registry import load_registry


QUESTION_URL = "https://www.zhihu.com/question/27605636"
ZHUANLAN_URL = "https://zhuanlan.zhihu.com/p/94663142"


@pytest.fixture(autouse=True)
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()

_SUCCESS_PAYLOAD = {
    "question": {"title": "读研的意义何在？", "description": "如今已经快研究生毕业…"},
    "answers": [
        {"author": "匿名用户", "content": "我也不知道。读研后发现方向是自己不擅长的。",
         "vote": "赞同 4", "answered_at": "编辑于2019-06-05 20:26", "truncated": False},
        {"author": "李少侠", "content": "小弟知乎首答，请您客气点批评！",
         "vote": "赞同 896", "answered_at": "发布于 2020-03-01", "truncated": False},
        {"author": "匿名用户", "content": "（以下观点，请选择性接受，非真理）",
         "vote": "", "answered_at": None, "truncated": False},
    ],
    "answer_count": 3,
    "final_url": QUESTION_URL,
    "login_required": False,
    "blocked": False,
    "truncated": False,
    "complete": True,
    "captured": 7,
}


def _bridge(tmp_path, output, exit_code=0):
    driver = tmp_path / "zhihu_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(output, ensure_ascii=False)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return driver


def _fetch_with(monkeypatch, tmp_path, output, exit_code=0, params=None):
    driver = _bridge(tmp_path, output, exit_code)
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.fetch.zhihu import fetch_zhihu
    return fetch_zhihu(QUESTION_URL, params or {})


def test_registry_adds_zhihu_guest_channel_and_keeps_siblings():
    registry = load_registry()
    spec = registry["actions"]["fetch_zhihu"]
    assert spec == {
        "platform": "zhihu",
        "kind": "fetch",
        "channels": [
            {"id": "zhihu_guest", "probe": "bridge_command",
             "params": {"command_env": "AIR_BROWSER_CMD_ZHIHU_GUEST",
                        "fallback_command_env": "AIR_BROWSER_CMD",
                        "min_interval_ms": 5000, "max_answers": 10}},
        ],
    }
    # Registry only grows: search_weibo puts weibo_visitor_http ahead of weibo_guest, with keenable_search at tail.
    assert [c["id"] for c in registry["actions"]["search_weibo"]["channels"]] == \
        ["weibo_visitor_http", "weibo_guest", "keenable_search"]
    # B7 之后 V2EX 的通道顺序是「直连主路 → 代理兜底」。
    assert [c["id"] for c in registry["actions"]["fetch_v2ex"]["channels"]] == \
        ["v2ex_direct", "v2ex_proxy"]


@pytest.mark.parametrize("value,expected", [
    ("https://www.zhihu.com/question/27605636", "question"),
    ("https://zhihu.com/question/284206141", "question"),
    ("https://www.zhihu.com/question/284206141/answer/2314569833", "question"),
    ("https://www.zhihu.com/question/", None),
    ("https://zhuanlan.zhihu.com/p/94663142", "article"),
    ("https://zhuanlan.zhihu.com/p/", None),
    ("https://www.zhihu.com/p/94663142", None),
    ("https://zhuanlan.zhihu.com/question/27605636", None),
    ("https://www.v2ex.com/t/1", None),
    ("https://www.zhihu.com/signin", None),
    ("not a url", None),
    ("", None),
])
def test_kind_for_input_accepts_question_and_article_pages(value, expected):
    from air.fetch.zhihu import kind_for_input
    assert kind_for_input(value) == expected


def test_fetch_zhihu_returns_structured_question(monkeypatch, tmp_path):
    result = _fetch_with(monkeypatch, tmp_path, _SUCCESS_PAYLOAD)
    assert result["kind"] == "question"
    assert result["title"] == "读研的意义何在？"
    assert result["description"].startswith("如今已经快研究生毕业")
    assert result["answer_count"] == 3
    assert [a["author"] for a in result["answers"]] == ["匿名用户", "李少侠", "匿名用户"]
    assert result["answers"][0]["content"].startswith("我也不知道。")
    # B2：vote 文本转数值、answered_at 转 UTC ISO（北京时间 → UTC），
    # 原始文本留在 *_text 里以便回查。
    assert result["answers"][0]["vote"] == 4
    assert result["answers"][0]["vote_text"] == "赞同 4"
    assert result["answers"][0]["answered_at"] == "2019-06-05T12:26:00Z"
    assert result["answers"][0]["answered_at_text"] == "编辑于2019-06-05 20:26"
    assert result["answers"][1]["vote"] == 896
    assert result["answers"][1]["answered_at"] == "2020-02-29T16:00:00Z"
    assert result["answers"][2]["answered_at"] is None
    assert result["answers"][2]["vote"] is None
    assert all(a["truncated"] is False for a in result["answers"])
    assert result["captured"] == 7
    assert result["fetched_at"].endswith("Z")


def test_fetch_zhihu_caps_answers_at_max_answers(monkeypatch, tmp_path):
    payload = dict(_SUCCESS_PAYLOAD)
    payload["answers"] = payload["answers"] * 4
    payload["answer_count"] = len(payload["answers"])
    result = _fetch_with(monkeypatch, tmp_path, payload, params={"max_answers": 4})
    assert result["answer_count"] == 4
    assert len(result["answers"]) == 4


def test_fetch_zhihu_caps_answers_at_hard_limit(monkeypatch, tmp_path):
    payload = dict(_SUCCESS_PAYLOAD)
    payload["answers"] = payload["answers"] * 4
    payload["answer_count"] = len(payload["answers"])
    result = _fetch_with(monkeypatch, tmp_path, payload, params={"max_answers": "999"})
    assert result["answer_count"] == 10


def test_fetch_zhihu_login_wall_maps_to_need_credential(monkeypatch, tmp_path):
    payload = {"error_class": "NEED_CREDENTIAL", "reason": "login_wall"}
    driver = _bridge(tmp_path, payload, exit_code=2)
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.fetch.zhihu import fetch_zhihu
    with pytest.raises(Exception) as excinfo:
        fetch_zhihu(QUESTION_URL)
    assert getattr(excinfo.value, "error_class", "") == ErrorClass.NEED_CREDENTIAL.value


def test_fetch_zhihu_risk_control_maps_to_platform_blocked(monkeypatch, tmp_path):
    payload = {"error_class": "PLATFORM_BLOCKED", "reason": "risk_control_page"}
    driver = _bridge(tmp_path, payload, exit_code=2)
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.fetch.zhihu import fetch_zhihu
    with pytest.raises(Exception) as excinfo:
        fetch_zhihu(QUESTION_URL)
    assert getattr(excinfo.value, "error_class", "") == ErrorClass.PLATFORM_BLOCKED.value


def test_fetch_zhihu_zero_answers_maps_to_empty_result(monkeypatch, tmp_path):
    payload = dict(_SUCCESS_PAYLOAD)
    payload["answers"] = []
    payload["answer_count"] = 0
    with pytest.raises(Exception) as excinfo:
        _fetch_with(monkeypatch, tmp_path, payload)
    assert getattr(excinfo.value, "error_class", "") == ErrorClass.EMPTY_RESULT.value


def test_fetch_zhihu_unrendered_shell_maps_to_upstream_broken(monkeypatch, tmp_path):
    payload = {"error_class": "UPSTREAM_BROKEN", "reason": "page_shell_not_rendered"}
    driver = _bridge(tmp_path, payload, exit_code=2)
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.fetch.zhihu import fetch_zhihu
    with pytest.raises(Exception) as excinfo:
        fetch_zhihu(QUESTION_URL)
    assert getattr(excinfo.value, "error_class", "") == ErrorClass.UPSTREAM_BROKEN.value


def test_fetch_zhihu_invalid_bridge_output_is_upstream_broken(monkeypatch, tmp_path):
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, "-c", "print('not json')"]))
    from air.fetch.zhihu import fetch_zhihu
    with pytest.raises(Exception) as excinfo:
        fetch_zhihu(QUESTION_URL)
    assert getattr(excinfo.value, "error_class", "") == ErrorClass.UPSTREAM_BROKEN.value


def test_fetch_zhihu_missing_bridge_command_is_need_config(monkeypatch):
    monkeypatch.delenv("AIR_BROWSER_CMD", raising=False)
    from air.fetch.zhihu import fetch_zhihu
    with pytest.raises(Exception) as excinfo:
        fetch_zhihu(QUESTION_URL)
    assert getattr(excinfo.value, "error_class", "") == ErrorClass.NEED_CONFIG.value
    assert "AIR_BROWSER_CMD" in str(excinfo.value)


def test_fetch_zhihu_returns_structured_article(monkeypatch, tmp_path):
    article_payload = {
        "question": {"title": "专栏文章示例", "description": ""},
        "answers": [
            {"author": "专栏作者", "content": "这是知乎专栏正文内容。",
             "vote": "赞同 128", "answered_at": "发布于 2024-05-01 10:00", "truncated": False},
        ],
        "answer_count": 1,
        "final_url": ZHUANLAN_URL,
        "login_required": False,
        "blocked": False,
        "truncated": False,
        "complete": True,
        "captured": 1,
    }
    driver = _bridge(tmp_path, article_payload)
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.fetch.zhihu import fetch_zhihu

    result = fetch_zhihu(ZHUANLAN_URL)
    assert result["kind"] == "article"
    assert result["url"] == ZHUANLAN_URL
    assert result["title"] == "专栏文章示例"
    assert result["answer_count"] == 1
    assert result["answers"][0]["content"] == "这是知乎专栏正文内容。"
    assert result["answers"][0]["vote"] == 128


def test_pipeline_routes_zhuanlan_to_zhihu_without_affecting_www_or_x():
    """Regression: zhuanlan.zhihu.com/p/<id> must hit fetch_zhihu, never fall through to fetch_x_post."""
    from air.pipeline import FETCH_ROUTES

    def resolve(url):
        return next(route for route in FETCH_ROUTES if route["matches"](url))

    zhuanlan_route = resolve(ZHUANLAN_URL)
    assert zhuanlan_route["kind"] == "zhihu"
    assert zhuanlan_route["action"] == "fetch_zhihu"

    www_route = resolve(QUESTION_URL)
    assert www_route["kind"] == "zhihu"
    assert www_route["action"] == "fetch_zhihu"

    x_route = resolve("https://x.com/alice/status/1234567890")
    assert x_route["kind"] == "x"
    assert x_route["action"] == "fetch_x_post"


def test_fetch_zhihu_rejects_non_question_input():
    from air.fetch.zhihu import fetch_zhihu
    with pytest.raises(ValueError):
        fetch_zhihu("https://www.zhihu.com/signin")
    with pytest.raises(ValueError):
        fetch_zhihu("https://www.v2ex.com/t/1")


def test_fetch_zhihu_channel_runs_through_registry_chain(monkeypatch, tmp_path):
    """Product code path: run_chain('fetch_zhihu', zhihu_guest) resolves the
    channel, passes registry params (command_env) through to the bridge."""
    seen_params = {}
    driver = tmp_path / "params_driver.py"
    driver.write_text(
        "import json, os, sys\n"
        f"open('{tmp_path}/params_seen.json', 'w').write(json.dumps(dict(os.environ)))\n"
        "sys.stdout.write(json.dumps(json.loads('''"
        + json.dumps(_SUCCESS_PAYLOAD, ensure_ascii=False) + "''')))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.fetch.zhihu import fetch_zhihu
    from air.registry import run_chain

    outcome = run_chain("fetch_zhihu", {
        "zhihu_guest": lambda params: (seen_params.update(params) or fetch_zhihu(
            QUESTION_URL, params)),
    }, health=HealthStore(tmp_path / "health.json"))
    assert outcome.used_channel == "zhihu_guest"
    assert seen_params.get("command_env") == "AIR_BROWSER_CMD_ZHIHU_GUEST"
    assert seen_params.get("fallback_command_env") == "AIR_BROWSER_CMD"
    assert seen_params.get("min_interval_ms") == 5000
    assert seen_params.get("max_answers") == 10


# ------------------------------------------------------------------ B2 字段口径


@pytest.mark.parametrize("text,expected", [
    ("赞同 896", 896),
    ("896", 896),
    ("赞同 1.2 万", 12000),
    ("3.5w", 35000),
    ("12,345", 12345),
    ("", None),
    (None, None),
    ("赞同", None),
])
def test_parse_vote_turns_display_text_into_a_number(text, expected):
    from air.fetch.zhihu import parse_vote
    assert parse_vote(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("编辑于2019-06-05 20:26", "2019-06-05T12:26:00Z"),
    ("发布于 2020-03-01", "2020-02-29T16:00:00Z"),
    ("2024-01-02T03:04:05Z", "2024-01-02T03:04:05Z"),
    ("2024-01-02T11:04:05+08:00", "2024-01-02T03:04:05Z"),
    ("", None),
    (None, None),
    ("昨天", None),
    ("2024-13-45 10:00", None),
])
def test_parse_answered_at_is_beijing_time_then_utc(text, expected):
    from air.fetch.zhihu import parse_answered_at
    assert parse_answered_at(text) == expected
