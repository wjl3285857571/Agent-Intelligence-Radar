import tomllib
from pathlib import Path

import yaml


def test_air_exposes_version():
    import air

    project = Path(__file__).parents[2] / "pyproject.toml"
    assert air.__version__ == tomllib.loads(project.read_text(encoding="utf-8"))["project"]["version"]


def test_registry_declares_phase_one_actions():
    registry_path = Path(__file__).parents[2] / "air" / "registry.yaml"
    data = yaml.safe_load(registry_path.read_text(encoding="utf-8"))

    assert set(data["actions"]) == {
        "fetch_x_post", "fetch_subtitle", "transcribe_video", "read_web",
        "search_youtube", "search_bilibili", "fetch_feed", "search_x_timeline",
        "search_douyin", "search_xhs", "search_github", "search_github_issues",
        "fetch_podcast", "fetch_v2ex", "fetch_zhihu", "search_weibo",
        "search_x_topic", "fetch_douyin_detail", "check_x_credential",
        # 卡E（2026-12-06）：X 关键词搜索 cookie 直连通道（独立动作）。
        "search_x_keyword_cookie",
        "fetch_weibo", "search_zhihu", "search_xueqiu", "search_reddit",
        # 阶段 C 上半（2026-12-04）：LinkedIn / Facebook / Instagram。
        "search_linkedin", "fetch_linkedin_job", "search_facebook",
        "fetch_facebook_page", "fetch_instagram_page",
        # 阶段 C 收尾（2026-12-04）：BOSS 直聘（登录态通道）。
        "search_boss", "fetch_boss_job",
        # 阶段 F（v0.3.0 卡 3-A，2026-12-04）：四个公开 API 平台，各一条搜索 + 一条读取。
        "search_hackernews", "fetch_hn_item", "search_arxiv", "fetch_arxiv_paper",
        "search_semantic_scholar", "fetch_semantic_scholar_paper",
        "search_bluesky", "fetch_bluesky_post",
        # 阶段 G（v0.3.0 卡 3-B，2026-12-04）：豆瓣 / 猎聘（游客态浏览器桥）。
        "search_douban", "fetch_douban_subject", "search_liepin", "fetch_liepin_job",
        # 阶段 H（v0.3.0 卡 3-C，2026-12-04）：闲鱼（登录态浏览器桥）。
        "search_xianyu", "fetch_xianyu_item",
        # 阶段 I（2026-12-04）：脉脉职言（登录态浏览器桥）。
        "search_maimai", "fetch_maimai_post",
        # 阶段 J（2026-12-06）：快手（游客优先浏览器桥）。
        "search_kuaishou", "search_kuaishou_hot", "fetch_kuaishou_detail",
        "fetch_kuaishou_comments", "fetch_kuaishou_creator",
        # 阶段 K（2026-12-06）：百度贴吧（搜索走游客 JSON，详情/评论走浏览器桥）。
        "search_tieba", "fetch_tieba_post", "fetch_tieba_comments",
        # 阶段 L（2026-12-06）：Reddit 详情 / 评论（JSON 代理位 + 游客态浏览器桥）。
        "fetch_reddit_post", "fetch_reddit_comments",
        # 阶段 M（2026-12-06）：V2EX 节点浏览（官方公开 API 游客全通）。
        "fetch_v2ex_node",
        # 卡C-1（2026-12-06）：微博 / 知乎的「评论 + 创作者主页」两件套。
        "fetch_weibo_comments", "fetch_weibo_creator",
        "fetch_zhihu_comments", "fetch_zhihu_creator",
        # 卡C-2（2026-12-06）：B站的「评论 + 创作者主页」两件套。
        "fetch_bilibili_comments", "fetch_bilibili_creator",
        # 卡C-2（2026-12-06）：抖音的「评论 + 创作者主页」两件套。
        "fetch_douyin_comments", "fetch_douyin_creator",
        # 卡C-3（2026-12-06）：小红书的「评论 + 创作者主页」两件套（登录态桥）。
        "fetch_xhs_comments", "fetch_xhs_creator",
        # v0.4.0（2026-12-16）：视频直达转写路由 + doctor 网关模型存在性校验。
        "fetch_video", "check_distill_model",
        # v0.4.4：X 帖子评论分页抓取（原生纯 Python Nitter 实例池轮换，零外部 CLI）。
        "fetch_x_comments",
        # v0.4.3（2026-12-22）：知乎开放平台全网搜索补充通道。
        "search_zhihu_global",
        # Public Telegram messages and the two providers of a single news chain.
        "fetch_telegram", "search_news",
    }
    assert [c["id"] for c in data["actions"]["fetch_telegram"]["channels"]] == ["telegram_public"]
    assert [c["id"] for c in data["actions"]["search_news"]["channels"]] == [
        "gdelt_doc", "google_news_rss",
    ]
    assert [channel["id"] for channel in data["actions"]["fetch_x_post"]["channels"]] == [
        "x_thread", "x_fxtwitter", "x_vxtwitter", "x_syndication", "x_browser",
    ]


def test_registry_per_channel_cooldown_hours_overrides_default(monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone
    from air.health import HealthStore
    from air.registry import AllChannelsFailed, run_chain

    reg_path = tmp_path / "registry.yaml"
    reg_path.write_text(
        "version: 1\n"
        "defaults:\n"
        "  failure_window_hours: 24\n"
        "  max_consecutive_failures: 2\n"
        "  cooldown_hours: 6\n"
        "actions:\n"
        "  test_act:\n"
        "    platform: x\n"
        "    kind: discover\n"
        "    channels:\n"
        "      - id: short_cd\n"
        "        probe: p\n"
        "        cooldown_hours: 0.5\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_REGISTRY_PATH", str(reg_path))
    health = HealthStore(tmp_path / "health.json")
    t0 = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)

    def boom(params):
        raise RuntimeError("HTTP 429 rate limited")

    for i in range(2):
        try:
            run_chain("test_act", {"short_cd": boom}, health=health,
                      now=t0 + timedelta(minutes=i))
        except AllChannelsFailed:
            pass

    state = health.get("short_cd")
    assert state.cooldown_until == t0 + timedelta(minutes=1, hours=0.5)

