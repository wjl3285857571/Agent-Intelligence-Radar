"""BOSS 直聘通道（阶段 C 收尾）：离线契约。

桥命令换成临时 Python 驱动，不触网、不启动浏览器。BOSS 的两条通道都要求登录态
（2026-12-04 实测：游客态详情页 / 搜索页一律 302 到 /web/user/），所以这里的
契约重点是「未登录 → NEED_CREDENTIAL」「验证页 → PLATFORM_BLOCKED」「薪资拿不到
就不给数字」。
"""

import json
import os
import shlex
import sys
from pathlib import Path

import pytest

from air.errors import ErrorClass
from air.fetch import boss

REPO = Path(__file__).resolve().parents[2]


def _command(tmp_path, payload, exit_code=0):
    driver = tmp_path / "boss_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(json.dumps(payload, ensure_ascii=False))})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return {"command": [sys.executable, str(driver)]}


@pytest.fixture(autouse=True)
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


# --- URL 判定 ---------------------------------------------------------------


@pytest.mark.parametrize("value", [
    "https://www.zhipin.com/job_detail/03cb5e017e0fa09c031z2tW4EVNX.html",
    "https://zhipin.com/job_detail/abc-123.html",
    "https://www.zhipin.com/job_detail/abc.html?ka=search_list_1",
])
def test_boss_job_urls_are_recognised(value):
    assert boss.kind_for_boss(value) == "job"


@pytest.mark.parametrize("value", [
    "https://www.zhipin.com/web/geek/job?query=python",
    "https://www.zhipin.com/",
    "https://example.com/job_detail/abc.html",
    "",
])
def test_non_job_urls_are_rejected(value):
    assert boss.kind_for_boss(value) is None


def test_search_url_carries_query_and_city():
    url = boss.search_url("python 开发", "101010100")
    assert url.startswith("https://www.zhipin.com/web/geek/job?query=")
    assert "python%20%E5%BC%80%E5%8F%91" in url
    assert "city=101010100" in url


# --- 读单条 JD --------------------------------------------------------------


def test_job_page_returns_title_company_salary_location_and_text(tmp_path):
    payload = {
        "title": "Python 开发工程师", "company": "某某科技",
        "salary": "15-25K·13薪", "location": "北京·朝阳区",
        "tags": ["3-5年", "本科"], "text": "岗位职责：\n1. 负责后端服务开发",
        "final_url": "https://www.zhipin.com/job_detail/abc.html",
        "login_required": False, "challenge": False, "blocked": False,
        "truncated": False, "complete": True,
    }
    result = boss.fetch_boss_job(
        "https://www.zhipin.com/job_detail/abc.html", _command(tmp_path, payload))
    assert result["kind"] == "job"
    assert result["title"] == "Python 开发工程师"
    assert result["company"] == "某某科技"
    assert result["salary"] == "15-25K·13薪"
    assert result["salary_available"] is True
    assert result["location"] == "北京·朝阳区"
    assert result["tags"] == ["3-5年", "本科"]
    assert "后端服务开发" in result["text"]


def test_missing_salary_is_flagged_not_invented(tmp_path):
    payload = {
        "title": "Python 开发工程师", "company": "某某科技",
        "salary": "", "text": "岗位职责：写代码",
        "login_required": False, "challenge": False, "blocked": False,
        "truncated": False, "complete": True,
    }
    result = boss.fetch_boss_job(
        "https://www.zhipin.com/job_detail/abc.html", _command(tmp_path, payload))
    # 拿不到就是 None + False，绝不推算区间或补数字。
    assert result["salary"] is None
    assert result["salary_available"] is False
    assert result["salary_source"] == "unavailable"


def test_login_wall_is_need_credential(tmp_path):
    payload = {"text": "", "final_url": "https://www.zhipin.com/web/user/",
               "login_required": True, "challenge": False, "blocked": False,
               "truncated": False, "complete": True}
    with pytest.raises(boss.BossError) as caught:
        boss.fetch_boss_job(
            "https://www.zhipin.com/job_detail/abc.html", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert "air login boss" in str(caught.value)


def test_captcha_or_risk_page_is_platform_blocked(tmp_path):
    """人机验证 / 风控页判 PLATFORM_BLOCKED，不判「请去登录」——否则会让人白登一次。"""
    payload = {"text": "", "login_required": True, "challenge": True, "blocked": False,
               "truncated": False, "complete": True}
    with pytest.raises(boss.BossError) as caught:
        boss.fetch_boss_job(
            "https://www.zhipin.com/job_detail/abc.html", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value
    assert "air login boss" not in str(caught.value)


def test_empty_jd_is_empty_result(tmp_path):
    payload = {"text": "", "login_required": False, "challenge": False,
               "blocked": False, "truncated": False, "complete": True}
    with pytest.raises(boss.BossError) as caught:
        boss.fetch_boss_job(
            "https://www.zhipin.com/job_detail/abc.html", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_bridge_error_payload_keeps_its_class(tmp_path):
    payload = {"error_class": "NEED_CONFIG", "reason": "bridge_unavailable"}
    with pytest.raises(boss.BossError) as caught:
        boss.fetch_boss_job(
            "https://www.zhipin.com/job_detail/abc.html",
            _command(tmp_path, payload, exit_code=2))
    assert caught.value.error_class == ErrorClass.NEED_CONFIG.value


# --- 搜索 -------------------------------------------------------------------


def _set_search_command(monkeypatch, tmp_path, payload, exit_code=0):
    command = _command(tmp_path, payload, exit_code=exit_code)["command"]
    monkeypatch.setenv("AIR_BROWSER_CMD_BOSS_SEARCH", shlex.join(command))


def test_search_maps_job_rows_to_candidates(tmp_path, monkeypatch):
    payload = {
        "results": [
            {"title": "Python 开发工程师", "url": "https://www.zhipin.com/job_detail/a1.html",
             "company": "某某科技", "salary": "15-25K·13薪", "location": "北京·朝阳区",
             "tags": ["3-5年", "本科"]},
            {"title": "Python 后端", "url": "https://www.zhipin.com/job_detail/b2.html",
             "company": "另一家", "salary": "", "location": "上海", "tags": []},
        ],
        "final_url": "https://www.zhipin.com/web/geek/job?query=python",
        "source": "joblist.json", "login_required": False, "challenge": False,
        "blocked": False, "truncated": False, "complete": True,
    }
    _set_search_command(monkeypatch, tmp_path, payload)
    candidates, dropped, channel = boss.search_boss("python", 5)
    assert channel == "boss_search_browser"
    assert dropped == {}
    assert [c.title for c in candidates] == ["Python 开发工程师", "Python 后端"]
    assert candidates[0].platform == "boss"
    assert candidates[0].author == "某某科技"
    assert candidates[0].metrics == {"salary": "15-25K·13薪", "salary_available": True}
    # 第二条没有薪资：标不可用，不补数字。
    assert candidates[1].metrics == {"salary": None, "salary_available": False}


def test_search_login_wall_is_need_credential(tmp_path, monkeypatch):
    from air.registry import AllChannelsFailed

    payload = {"results": [], "login_required": True, "challenge": False,
               "blocked": False, "truncated": False, "complete": True}
    _set_search_command(monkeypatch, tmp_path, payload)
    with pytest.raises(AllChannelsFailed) as caught:
        boss.search_boss("python", 5)
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_search_with_no_rows_is_empty_result(tmp_path, monkeypatch):
    from air.registry import AllChannelsFailed

    payload = {"results": [], "login_required": False, "challenge": False,
               "blocked": False, "truncated": False, "complete": True}
    _set_search_command(monkeypatch, tmp_path, payload)
    with pytest.raises(AllChannelsFailed) as caught:
        boss.search_boss("python", 5)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


# --- 注册表 / 接线 / 平台表 --------------------------------------------------


def test_both_actions_are_registered_with_login_probes():
    from air.registry import load_registry

    actions = load_registry()["actions"]
    expected = {
        "search_boss": ("boss", "discover", "boss_search_browser",
                        "AIR_BROWSER_CMD_BOSS_SEARCH"),
        "fetch_boss_job": ("boss", "fetch", "boss_job_browser",
                           "AIR_BROWSER_CMD_BOSS_JOB"),
    }
    for name, (platform, kind, channel_id, env) in expected.items():
        action = actions[name]
        assert action["platform"] == platform
        assert action["kind"] == kind
        channel = action["channels"][0]
        assert channel["id"] == channel_id
        # 探针必须是真探针，且验登录态（未登录报 NEED_CREDENTIAL 而不是假装通）。
        assert channel["probe"] == "browser_login"
        assert channel["params"]["login_platform"] == "boss"
        assert channel["params"]["command_env"] == env
        assert channel["params"]["fallback_command_env"] == "AIR_BROWSER_CMD"


def test_bridge_scripts_exist_and_are_executable():
    for name in ("boss_job.sh", "boss_search.sh"):
        script = REPO / "examples" / "browser_bridge" / name
        assert script.is_file(), name
        assert os.access(script, os.X_OK), name


def test_search_builds_detail_url_from_encrypt_job_id():
    """职位详情 URL 用 encryptJobId（短 id），不是 securityId。

    2026-12-04 实测：把 joblist.json 的 securityId 拼进 /job_detail/<id>.html
    会被 302 回首页，取不到 JD。回归护栏放在脚本源码上，因为它属于桥内逻辑。
    """
    text = (REPO / "examples" / "browser_bridge" / "boss_search.sh").read_text(encoding="utf-8")
    assert "job.encryptJobId || job.securityId" in text


def test_job_bridge_refuses_to_report_fields_off_the_job_page():
    """被 302 回首页时不许把首页职位卡的 .salary 当成本条 JD 的字段。

    2026-12-04 实测踩到：详情页重定向到首页后，宽选择器 .salary 命中了首页
    卡片，吐出一个不属于这条 JD 的薪资。脚本里必须有「是否停在 /job_detail/」
    这道闸，并在不满足时报 job_page_not_found。
    """
    text = (REPO / "examples" / "browser_bridge" / "boss_job.sh").read_text(encoding="utf-8")
    assert "onJobPage" in text
    assert "job_page_not_found" in text


def test_pipeline_wires_boss_into_discovery_and_fetch():
    from air.pipeline import FETCH_ROUTES, _DISCOVER_ACTIONS, _DISCOVERY_REGISTRY

    assert "boss" in _DISCOVERY_REGISTRY
    assert _DISCOVER_ACTIONS["boss"] == "search_boss"
    kinds = {route["kind"]: route["action"] for route in FETCH_ROUTES}
    assert kinds["boss"] == "fetch_boss_job"
    route = next(route for route in FETCH_ROUTES if route["kind"] == "boss")
    assert route["matches"]("https://www.zhipin.com/job_detail/abc.html") == "job"


def test_cli_exposes_discover_boss():
    from air.__main__ import build_parser

    parser = build_parser()
    args = parser.parse_args(["discover", "boss", "--query", "python", "--limit", "3"])
    assert args.platform == "boss"


def test_browser_platform_table_has_boss_login_criteria():
    from air.browser import platforms

    spec = platforms.PLATFORMS["boss"]
    assert spec.login_url.startswith("https://www.zhipin.com/")
    assert spec.check_url.startswith("https://www.zhipin.com/")
    assert spec.login_signals
    assert "return" in spec.detect_js
    # 判据只读 DOM 标记，不读 cookie、不碰凭据。
    assert "document.cookie" not in spec.detect_js
    assert platforms.normalize_platform("boss") == "boss"
    assert platforms.normalize_platform("zhipin") == "boss"
    # 有了检测判据，就不该再落到「打开登录页 + 等用户确认」模式。
    assert "boss" not in platforms.confirm_only_platforms()


def test_login_target_exists_for_boss():
    from air.bridge.login import PLATFORM_URLS

    assert PLATFORM_URLS["boss"].startswith("https://www.zhipin.com/")
