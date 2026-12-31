"""登录态搜索通道：三平台登录态搜索通道的离线契约与行为诚实。

全部离线：桥子进程被假 driver 换掉（与 test_weibo_detail / test_site_search 同一
套做法），不触网、不读 cookie。fixture 目录里的抓取件与契约样本见
``tests/air/fixtures/login_skeleton/README.md``。
"""

import json
import pathlib
import shlex
import sys

import pytest

from air.errors import ErrorClass
from air.registry import load_registry

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "login_skeleton"
PLATFORMS = ("zhihu", "xueqiu", "reddit")


@pytest.fixture(autouse=True)
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


def _spec(platform):
    from air.discover.account_search import spec_for
    return spec_for(platform)


def _payload(platform):
    return json.loads((FIXTURES / f"{platform}_session.json").read_text(encoding="utf-8"))["payload"]


def _driver(tmp_path, output, exit_code=0):
    driver = tmp_path / "account_search_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(output, ensure_ascii=False)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return driver


def _search_with(monkeypatch, tmp_path, platform, payload, exit_code=0):
    from air.discover.account_search import search_account
    driver = _driver(tmp_path, payload, exit_code)
    monkeypatch.setenv(_spec(platform).command_env, shlex.join([sys.executable, str(driver)]))
    return search_account(_spec(platform), "分布式系统", {})


# --- 注册表形状 ------------------------------------------------------------


@pytest.mark.parametrize("platform", PLATFORMS)
def test_registry_registers_one_gated_search_channel_per_platform(platform):
    from air.discover.account_search import spec_for
    spec = spec_for(platform)
    action = load_registry()["actions"][spec.action]
    assert action["kind"] == "discover"
    assert action["platform"] == platform
    channel_ids = [channel["id"] for channel in action["channels"]]
    assert spec.channel in channel_ids
    channel = next(ch for ch in action["channels"] if ch["id"] == spec.channel)
    # 通道形状与既有浏览器通道一致：桥配置探针 + command_env + 限速参数。
    # 三家都挂桥配置探针（卡 A 挂知乎 / 雪球，卡 B 补 reddit）：探针只验桥能解析，
    # 不启动浏览器；Reddit 的登录检测适配器尚未按真实页面校准。
    assert channel["probe"] == "bridge_command"
    assert channel["params"]["command_env"] == spec.command_env
    assert channel["params"]["min_interval_ms"] >= 3000
    assert "needs" not in channel


def test_unverified_platforms_are_not_registered_as_channels():
    """没拿到公开样本的平台不许偷偷注册通道（卡面：不硬写）。

    2026-12-04 阶段 C 之后：LinkedIn 的职位搜索（公开 HTTP）、Facebook 的公开目录
    搜索、BOSS 直聘的详情 / 搜索（登录态浏览器，游客态实测是登录墙）都已注册；
    小宇宙（无搜索路由）与 Instagram（没有公开搜索入口）仍不注册。
    """
    actions = load_registry()["actions"]
    for action in ("search_xiaoyuzhou", "search_instagram"):
        assert action not in actions


# --- 未登录行为：NEED_CREDENTIAL，不是空结果、不是上游损坏 ----------------


@pytest.mark.parametrize("platform", PLATFORMS)
def test_no_bridge_is_need_config_naming_the_env_var(monkeypatch, platform):
    """没配桥 = 缺配置，不是缺登录态：不许让已登录的人去重新登录。"""
    from air.discover.account_search import AccountSearchError, search_account
    spec = _spec(platform)
    monkeypatch.delenv(spec.command_env, raising=False)
    with pytest.raises(AccountSearchError) as caught:
        search_account(spec, "分布式系统", {})
    assert caught.value.error_class == ErrorClass.NEED_CONFIG.value
    detail = str(caught.value)
    assert spec.command_env in detail
    assert "AIR_BRIDGE_CMD" in detail
    assert "examples/browser_bridge/README.md" in detail
    # 关键：不能把「没配桥」写成「请先登录」——登录地址不该出现在这条错误里。
    assert spec.login_url not in detail
    assert "请先在" not in detail


@pytest.mark.parametrize("platform", PLATFORMS)
def test_discover_without_bridge_surfaces_need_config_not_empty(monkeypatch, platform):
    from air.discover.account_search import AccountSearchError, discover_account_search
    spec = _spec(platform)
    monkeypatch.delenv(spec.command_env, raising=False)
    with pytest.raises(AccountSearchError) as caught:
        discover_account_search(platform, "分布式系统", 5)
    assert caught.value.error_class == ErrorClass.NEED_CONFIG.value
    # detail 要穿过 run_chain 的 AllChannelsFailed 不被吞掉，否则 CLI 没有修复指引。
    assert spec.command_env in str(caught.value)


@pytest.mark.parametrize("platform", PLATFORMS)
def test_bridge_configured_but_missing_executable_is_upstream_broken(monkeypatch, platform):
    """配了桥、可执行文件不存在 = 上游坏，不能混进 NEED_CONFIG。"""
    from air.discover.account_search import AccountSearchError, search_account
    spec = _spec(platform)
    monkeypatch.setenv(spec.command_env, "/nonexistent/air-bridge-that-is-not-here")
    with pytest.raises(AccountSearchError) as caught:
        search_account(spec, "分布式系统", {})
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_a_login_wall_from_the_bridge_is_need_credential(monkeypatch, tmp_path):
    from air.discover.account_search import AccountSearchError
    payload = {"login_required": True, "authenticated": False, "results": [],
               "complete": True, "truncated": False}
    with pytest.raises(AccountSearchError) as caught:
        _search_with(monkeypatch, tmp_path, "zhihu", payload)
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert "https://www.zhihu.com/signin" in str(caught.value)


@pytest.mark.parametrize("payload", [
    # 桥明确说没登录
    {"authenticated": False, "results": [], "complete": True, "truncated": False},
    # 空结果但没有「已登录」正证据：不许当成 EMPTY_RESULT
    {"results": [], "complete": True, "truncated": False},
])
def test_empty_without_positive_login_evidence_is_need_credential(monkeypatch, tmp_path, payload):
    from air.discover.account_search import AccountSearchError
    with pytest.raises(AccountSearchError) as caught:
        _search_with(monkeypatch, tmp_path, "zhihu", payload)
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_empty_with_positive_login_evidence_is_empty_result(monkeypatch, tmp_path):
    from air.discover.account_search import AccountSearchError
    payload = {"authenticated": True, "results": [], "complete": True, "truncated": False}
    with pytest.raises(AccountSearchError) as caught:
        _search_with(monkeypatch, tmp_path, "zhihu", payload)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_a_challenge_page_is_platform_blocked(monkeypatch, tmp_path):
    from air.discover.account_search import AccountSearchError
    payload = {"blocked": True, "results": [], "complete": True, "truncated": False}
    with pytest.raises(AccountSearchError) as caught:
        _search_with(monkeypatch, tmp_path, "zhihu", payload)
    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_an_incomplete_page_is_upstream_broken(monkeypatch, tmp_path):
    from air.discover.account_search import AccountSearchError
    payload = {"authenticated": True, "results": [], "complete": False, "truncated": True}
    with pytest.raises(AccountSearchError) as caught:
        _search_with(monkeypatch, tmp_path, "zhihu", payload)
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


# --- 会话态契约样本 --------------------------------------------------------


@pytest.mark.parametrize("platform", PLATFORMS)
def test_the_contract_sample_maps_to_candidates(monkeypatch, tmp_path, platform):
    from air.discover.account_search import discover_account_search
    payload = _payload(platform)
    driver = _driver(tmp_path, payload)
    monkeypatch.setenv(_spec(platform).command_env, shlex.join([sys.executable, str(driver)]))
    candidates, dropped, channel = discover_account_search(platform, "分布式系统", 5)
    assert channel == _spec(platform).channel
    assert dropped == {}
    assert [candidate.title for candidate in candidates] == [row["title"] for row in payload["results"]]
    assert candidates[0].platform == platform
    assert candidates[0].canonical_url.startswith("https://")
    # published_at 走 B6 口径：UTC ISO 且以 Z 收尾；缺失就是 None，不补值。
    assert candidates[0].published_at.endswith("Z")
    assert candidates[1].published_at is None


def test_rows_without_title_or_url_are_dropped_not_fabricated(monkeypatch, tmp_path):
    from air.discover.account_search import discover_account_search
    payload = {"authenticated": True, "complete": True, "truncated": False,
               "results": [{"title": "", "url": "https://www.zhihu.com/question/1"},
                           {"title": "只有标题"}],
               }
    driver = _driver(tmp_path, payload)
    monkeypatch.setenv(_spec("zhihu").command_env, shlex.join([sys.executable, str(driver)]))
    candidates, dropped, _channel = discover_account_search("zhihu", "x", 5)
    assert candidates == []
    assert dropped == {"missing_field": 2}


# --- 输入校验 --------------------------------------------------------------


def test_unknown_platform_is_rejected():
    from air.discover.account_search import spec_for
    with pytest.raises(ValueError):
        spec_for("linkedin")


def test_reddit_search_url_honors_subreddit_sort_and_time_window():
    from air.discover.account_search import search_url, spec_for

    spec = spec_for("reddit")
    plain = search_url(spec, "claude code")
    assert plain == "https://www.reddit.com/search/?q=claude%20code"

    scoped = search_url(spec, "workflow", {"subreddit": "r/ClaudeAI", "sort": "top", "time_range": "week"})
    assert scoped.startswith("https://www.reddit.com/r/ClaudeAI/search/?")
    assert "q=workflow" in scoped and "restrict_sr=1" in scoped
    assert "sort=top" in scoped and "t=week" in scoped
    # 其它平台不受影响：额外参数不会改写知乎 / 雪球的搜索地址
    assert search_url(spec_for("zhihu"), "大模型", {"subreddit": "x"}).startswith("https://www.zhihu.com/search?")


def test_reddit_bridge_rows_keep_published_at_and_metrics(monkeypatch, tmp_path):
    from air.discover.account_search import discover_account_search
    payload = {
        "authenticated": True, "complete": True, "truncated": False,
        "results": [{
            "title": "My workflow is stuck",
            "url": "https://www.reddit.com/r/ClaudeAI/comments/1abc2de/my_workflow/",
            "author": "dev1",
            "published_at": "2026-12-29T10:00:00.000Z",
            "metrics": {"score": 42, "comments": 17},
            "subreddit": "ClaudeAI", "post_id": "1abc2de",
        }],
    }
    driver = _driver(tmp_path, payload)
    monkeypatch.setenv(_spec("reddit").command_env, shlex.join([sys.executable, str(driver)]))
    candidates, dropped, _channel = discover_account_search("reddit", "workflow", 5)
    assert dropped == {}
    first = candidates[0]
    assert first.published_at == "2026-12-29T10:00:00Z"
    assert first.metrics["score"] == 42 and first.metrics["comments"] == 17
    assert first.metrics["subreddit"] == "ClaudeAI" and first.metrics["post_id"] == "1abc2de"


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("query", ["", "   "])
def test_blank_query_is_rejected(platform, query):
    from air.discover.account_search import discover_account_search
    with pytest.raises(ValueError):
        discover_account_search(platform, query, 5)


# --- fixture 出处 ----------------------------------------------------------


def test_every_fixture_declares_its_provenance():
    files = sorted(FIXTURES.glob("*.json"))
    assert files
    captured = {path.stem for path in files
                if json.loads(path.read_text(encoding="utf-8"))["_fixture"] == "captured_anonymous"}
    # 四份真实抓取的匿名样本必须一直在场（它们是「未登录时上游返回什么」的唯一依据）。
    assert captured == {"zhihu_anonymous", "xueqiu_anonymous", "reddit_anonymous",
                        "xiaoyuzhou_anonymous"}
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["_fixture"] in {"captured_anonymous", "contract_sample"}, path.name
        if data["_fixture"] == "captured_anonymous":
            source = data["_source"]
            assert source["captured_at"] == "2026-12-02", path.name
            assert "url" in source, path.name
        else:
            assert "不是上游真实响应" in data["_source"]["kind"], path.name
            assert data["_source"]["defined_at"] == "2026-12-02", path.name


def test_captured_samples_show_the_login_wall_they_claim():
    zhihu = json.loads((FIXTURES / "zhihu_anonymous.json").read_text(encoding="utf-8"))
    assert zhihu["_source"]["http_status"] == 403
    assert zhihu["body"]["error"]["need_login"] is True
    xueqiu = json.loads((FIXTURES / "xueqiu_anonymous.json").read_text(encoding="utf-8"))
    assert "登录后即可使用搜索" in xueqiu["body_excerpt"]["search_container"]
    assert '"search":true' in xueqiu["body_excerpt"]["anti_crawl_script"]
    reddit = json.loads((FIXTURES / "reddit_anonymous.json").read_text(encoding="utf-8"))
    assert reddit["_source"]["http_status"] == 403
    xiaoyuzhou = json.loads((FIXTURES / "xiaoyuzhou_anonymous.json").read_text(encoding="utf-8"))
    assert [item["http_status"] for item in xiaoyuzhou["_source"]["urls"]] == [404, 404]


# --- CLI：主管会直接跑的那条命令 -------------------------------------------


def test_cli_discover_zhihu_without_bridge_reports_need_config(monkeypatch, capsys):
    monkeypatch.delenv("AIR_BROWSER_CMD_ZHIHU_SEARCH", raising=False)
    monkeypatch.setattr(sys, "argv", ["air", "discover", "zhihu", "--query", "分布式系统"])
    from air.__main__ import main
    with pytest.raises(SystemExit) as caught:
        main()
    assert caught.value.code == 1
    stderr = capsys.readouterr().err
    assert stderr.startswith("NEED_CONFIG")
    assert "AIR_BROWSER_CMD_ZHIHU_SEARCH" in stderr
    # 没配桥时既不许假装「没登录」，也不许假装「没结果」。
    assert "https://www.zhihu.com/signin" not in stderr
    assert "NEED_CREDENTIAL" not in stderr
    assert "EMPTY_RESULT" not in stderr
