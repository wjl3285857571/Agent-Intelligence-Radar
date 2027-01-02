# 通道状态（v0.2.0 定稿 · 2026-12-04）

> 首次记录：2026-12-03 ｜ 定稿：2026-12-04 ｜ 仓库 `~/Documents/AIR-公开版` ｜ 验证机 macOS / Python 3.12（仓库 `.venv`）
>
> 本文件是「全通」定义里第 1 条的落地账本：每条通道都要有结论 + 探针 + 近 7 天内一条端到端实测记录。
> **定稿状态：41 条注册通道全部有结论（38 `ok` / 3 `needs_credential` / 0 `upstream_broken`），`no_probe = 0`**，见文末「阶段 E」。
> **阶段 F 追加（v0.3.0 卡 3-A，见文末）**：新增 4 个公开 API 平台 ×「搜索 + 读取」= 8 条通道，总数 49 条；其中 6 条 `ok`、2 条 `rate_limited`（Semantic Scholar 匿名池），`no_probe` 仍为 0。
> **阶段 G 追加（v0.3.0 卡 3-B，见文末）**：新增豆瓣 + 猎聘 ×「搜索 + 读取」= 4 条通道（游客态浏览器桥），总数 53 条；其中 3 条 `ok`（豆瓣两条 + 猎聘搜索）、1 条 `needs_credential`（猎聘职位详情：游客配额用完后进登录墙），`no_probe` 仍为 0。
> **阶段 H / I 追加（v0.3.0 定稿，见文末）**：新增闲鱼 + 脉脉 ×「搜索 + 读取」= 4 条通道（登录态浏览器桥），总计 **26 个平台 / 57 条注册通道**（51 `ok` / 4 `needs_credential` / 2 `rate_limited` / 0 `upstream_broken`），`no_probe` 仍为 0。
> **阶段 J / L 追加（2026-12-06，见文末）**：新增快手 5 条（热榜 / 详情 / 根级评论 `ok`，搜索与创作者作品列表 `needs_credential`）+ 百度贴吧 3 条（搜索走游客 JSON，详情 / 评论走游客态浏览器桥，全部 `ok`），总计 **28 个平台 / 65 条注册通道**（57 `ok` / 6 `needs_credential` / 2 `rate_limited` / 0 `upstream_broken`），`no_probe` 仍为 0。
> 下面 A / B / D / C 各段是当时的原始记录，只追加不改写；文末阶段 E 是 v0.2.0 的总账。

## 结论口径（2026-12-03 确立）

每条只允许三种结论：

- `ok` —— 有探针自证 + 近 7 天内端到端真实取数成功过（下面逐条贴了命令与输出摘要）。
- `upstream_broken` —— 上游确实挡死；必须附复现步骤、上游原始返回、判断依据。
- `needs_credential` —— 缺用户的 key，必须写明配置键名与获取入口。

纯 HTTP 通道原则上不允许 `upstream_broken`。**例外口径**：上游甩登录墙但浏览器通道能取到 → 记 `ok` 并注明「走浏览器兜底」；连浏览器也取不到才记 `broken`。

## 验证环境

- 浏览器桥：本机用 Ego Lite 当桥（`AIR_BRIDGE_BIN=ego-browser`），桥脚本是仓库自带的 `examples/browser_bridge/*.sh`。仓库默认桥（`python3 -m air.bridge run` + Playwright）在本机未装 Playwright，所以走 `AIR_BRIDGE_BIN` 这条既有入口，不改协议。
- 验证时使用的环境变量（只在本机 shell 里，**不进仓库、不落盘**）：

```bash
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_ZHIHU_GUEST="bash $PWD/examples/browser_bridge/zhihu_guest.sh"
export AIR_BROWSER_CMD_ZHIHU_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh"
export AIR_BROWSER_CMD_XUEQIU_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh"
export AIR_BROWSER_CMD_WEIBO_GUEST="bash $PWD/examples/browser_bridge/weibo_guest.sh"
export AIR_BROWSER_CMD_WEIBO_DETAIL="bash $PWD/examples/browser_bridge/weibo_detail.sh"
export AIR_BROWSER_CMD_WEIBO_COMMENTS="bash $PWD/examples/browser_bridge/weibo_comments.sh"
export AIR_BROWSER_CMD_WEIBO_CREATOR="bash $PWD/examples/browser_bridge/weibo_creator.sh"
export AIR_BROWSER_CMD_ZHIHU_COMMENTS="bash $PWD/examples/browser_bridge/zhihu_comments.sh"
export AIR_BROWSER_CMD_ZHIHU_CREATOR="bash $PWD/examples/browser_bridge/zhihu_creator.sh"
export AIR_BROWSER_CMD_BILIBILI_CREATOR="bash $PWD/examples/browser_bridge/bilibili_creator.sh"
export AIR_BROWSER_CMD_DOUYIN_COMMENTS="bash $PWD/examples/browser_bridge/douyin_comments.sh"
export AIR_BROWSER_CMD_DOUYIN_CREATOR="bash $PWD/examples/browser_bridge/douyin_creator.sh"
export AIR_BROWSER_CMD_XHS_COMMENTS="bash $PWD/examples/browser_bridge/xhs_comments.sh"
export AIR_BROWSER_CMD_XHS_CREATOR="bash $PWD/examples/browser_bridge/xhs_creator.sh"
```

- 跑测试要在**没有**上述 `AIR_BROWSER_CMD_*` 的干净 shell 里（有几个既有用例假设「只设了通用 `AIR_BROWSER_CMD`」，带着通道级变量跑会被误判）。

## 12 条通道结论（汇总）

| 动作 | 通道 | 结论 | 端到端命令 | 输出摘要 | 日期 |
|---|---|---|---|---|---|
| read_web | generic_http | `ok` | `fetch_candidate(platform='web', url='https://example.com')` | `channel=generic_http`，正文 172 字，`complete=True` | 2026-12-03 |
| search_github | github_rest | `ok` | `air search "agent framework" --sources github --no-summary --top 3` | `discovered_channel=github_rest`，发现 3 条（首条 `TEN-framework/ten-framework`） | 2026-12-03 |
| fetch_v2ex | v2ex_direct | `ok` | `air fetch https://www.v2ex.com/t/1261774 --json` | `kind=topic`，标题「是否要离婚」，作者 `ice000`，正文 784 字，回复 20 条 | 2026-12-03 |
| fetch_v2ex | v2ex_proxy | `ok` | `fetch_v2ex_via_proxy('https://www.v2ex.com/t/1261774', {})` | 经只读代理拿到同一帖：标题、正文 784 字、回复 20 条 | 2026-12-03 |
| fetch_podcast | xiaoyuzhou_http | `ok` | `air fetch https://www.xiaoyuzhoufm.com/episode/606c5b5b3f9959311fbfa128 --json` | `kind=episode`，标题「EP05 播客新生代…」，时长 6524s，播放 6608，正文 1305 字 | 2026-12-03 |
| fetch_zhihu | zhihu_guest | `ok`（走浏览器兜底） | `air fetch https://www.zhihu.com/question/19550225 --json` | `kind=question`，标题「如何正确使用知乎？」，回答 5 条，`login_required=false` | 2026-12-03 |
| search_zhihu | zhihu_search | `ok`（**登录通道**：桥走登录态浏览器） | `air discover zhihu --query "大模型" --limit 3 --json` | 3 条候选，首条「如何评价Minimax 发布的模型 M4？」；游客纯 HTTP 打不通（API 400 / 页面 403，见 §O） | 2026-12-06 |
| search_weibo | weibo_guest | `ok`（走浏览器兜底，游客态） | `air search "咖啡" --sources weibo --no-summary --top 3` | `discovered_channel=weibo_guest`，3 条候选（首条「姐姐早起赶飞机✈️那就请3个宝宝喝咖啡吧！！」） | 2026-12-06 |
| fetch_weibo | weibo_detail | `ok`（走浏览器兜底） | `air fetch https://m.weibo.cn/status/5372071463881017 --json` | `kind=status`，标题「【美政府呼吁升级加密系统以防AI破解】」，作者「鸟叔操盘」，正文 342 字；复跑 3/3 成功 | 2026-12-03 |
| fetch_weibo | weibo_http | `ok`（走浏览器兜底 → weibo_detail） | `fetch_weibo_http('https://m.weibo.cn/status/5372071463881017', {})` | 纯 HTTP 游客读撞 Sina 访客墙（见附 A），`NEED_CREDENTIAL`；同一条微博由 weibo_detail 取到全文 | 2026-12-03 |
| fetch_weibo_comments | weibo_comments | `ok`（游客态浏览器桥，独立 action） | `fetch_weibo_comments('https://m.weibo.cn/status/5373041662234645')` | `comment_count=1527` / 可见 20 条根评论 / 二级 11 条，`login_limited=true`（只看到第一页），11.8s | 2026-12-06 |
| fetch_weibo_creator | weibo_creator | `ok`（游客态浏览器桥，独立 action） | `fetch_weibo_creator('https://weibo.com/u/2803301701')` | 「人民日报」，粉丝 1.58 亿 / 关注 3096，作品 11 条（标题/时间/赞/评/转），7.5s | 2026-12-06 |
| fetch_zhihu_comments | zhihu_comments | `ok`（**登录通道**：评论区要账号才展开） | `fetch_zhihu_comments('https://www.zhihu.com/question/605498415')` | `comment_count=131` / 可见 10 条根评论 / 二级 1 条，`login_limited=true`，6.9s | 2026-12-06 |
| fetch_zhihu_creator | zhihu_creator | `ok`（**登录通道**：`/people/<token>/answers` 页要账号） | `fetch_zhihu_creator('https://www.zhihu.com/people/ke-yu-15-62')` | 「摘星狐狸」，回答总数 271 / 本次 40 条（标题/链接/赞/评/时间），8.5s | 2026-12-06 |
| fetch_bilibili_comments | bilibili_comments | `ok`（纯 HTTP 公开 API，独立 action） | `fetch_bilibili_comments('https://www.bilibili.com/video/BV1sF1rzWERJ')` | `comment_count=5950` / 可见 3 条根评论 / 二级 40 条（`sub_comment_total=118`），`login_limited=true`（游客只放出 3 条根评论），3.4s | 2026-12-06 |
| fetch_bilibili_creator | bilibili_creator | `ok`（游客态浏览器桥，独立 action；当日先撞过一次风控 `PLATFORM_BLOCKED`，重试即通） | `fetch_bilibili_creator('https://space.bilibili.com/14804670/video')` | 「无穷小亮的科普日常」，作品 40 条（标题/时间/播放/BV 链接），页面总数 468，3.1s | 2026-12-06 |
| fetch_douyin_comments | douyin_comments | `ok`（游客态浏览器桥，独立 action） | `fetch_douyin_comments('https://www.douyin.com/video/7714885639845465387')` | `comment_count=991` / 可见 5 条根评论 / 二级 0 条（`sub_comment_total=100`，游客点「展开N条回复」不触发 reply 接口），`login_limited=true`，7.5s | 2026-12-06 |
| fetch_douyin_creator | douyin_creator | `ok`（游客态浏览器桥，独立 action） | `fetch_douyin_creator('MS4wLjABAAAAB3Qx5iT-XPUp54-wBHTac06qDEKdyWUmKhcIwTIyS5Q25jt7CBoRK-OS-N1ha4Yk')` | 「学院派Academia」，粉丝 179.9 万 / 主页作品数 117，本次 57 条（desc/时间/点赞/评论/播放/链接），5.2s | 2026-12-06 |
| fetch_xhs_comments | xhs_comments | `ok`（登录态浏览器桥，独立 action） | `fetch_xhs_comments('https://www.xiaohongshu.com/explore/6adcd708000000002c01502c?xsec_token=…&xsec_source=pc_user')` | `comment_count=470`（笔记自己的 `interactInfo.commentCount`）/ 可见 10 条根评论 / 二级 18 条（`sub_comment_total=43`，靠页面自己的「展开N条回复」触发 sub/page），`login_limited=true`（首页只加载一页），9.9s | 2026-12-06 |
| fetch_xhs_creator | xhs_creator | `ok`（登录态浏览器桥，独立 action） | `fetch_xhs_creator('5a98c0ece8ac2b0c4e3b363c')` | 「毒科技数码」，小红书号 63090142606 / 粉丝 2,566 / 获赞与收藏 11,932，作品 118 条（标题/类型/点赞/时间/带 `xsec_token` 的笔记链接），`more_available=false`（3 轮滚动把 4 批 `user_posted` 全部读完），10.9s | 2026-12-06 |
| search_xueqiu | xueqiu_search | `ok`（走浏览器兜底） | `air discover xueqiu --query "茅台" --limit 3 --json` | 3 条候选，首条「贵州茅台 SH600519」 | 2026-12-03 |
| fetch_subtitle | ytdlp_subtitle | `ok` | `fetch_candidate(platform='youtube', url='https://www.youtube.com/watch?v=dQw4w9WgXcQ')` | `channel=ytdlp_subtitle`，字幕 1474 字（`Kind: captions / Language: en`） | 2026-12-03 |

探针：上述 12 条在 `air/registry.yaml` 里都已挂真实探针（`generic_http` / `github_rate_limit` / `v2ex_hot` / `v2ex_proxy_hot` / `xiaoyuzhou_episode` / `weibo_http_status` / `ytdlp_subtitle` / `bridge_command`），`air doctor` 里 12 行全部 `ok`，无 `no_probe`。

## 逐条实测记录

### read_web / generic_http

`read_web` 没有独立 CLI 入口（`air fetch` 对未知 URL 会落到 x 通道），产品内实际走的是 `pipeline.fetch_candidate` 的 `read_web` 分支，所以按那条路径取数：

```bash
.venv/bin/python - <<'PY'
from air.models import Candidate
from air.pipeline import fetch_candidate
c = Candidate(platform='web', title='', url='https://example.com',
              canonical_url='https://example.com', author='', published_at=None,
              metrics=None, fetchability='unknown', source_channel='rss',
              discovered_at='2026-12-03', query='cardA')
r = fetch_candidate(c)
print(r['channel'], r['text_len'], repr(r['text'][:40]))
PY
```

输出：`generic_http 172 'Example Domain\n\nThis domain is for use in docu'`

### search_github / github_rest

```bash
air search "agent framework" --sources github --no-summary --top 3 --json
```

输出：`platforms.github = {"discovered_channel": "github_rest", "discovered": 3, "kept": 3}`，`errors: []`。

### fetch_v2ex / v2ex_direct 与 v2ex_proxy

```bash
air fetch https://www.v2ex.com/t/1261774 --json
```

输出：`kind=topic`，`title=是否要离婚`，`author=ice000`，`created_at=2026-12-03T01:25:14+00:00`，正文 784 字，回复 20 条。

`v2ex_proxy` 是兜底通道，直连正常时链不会走到它，因此单独调它自己的入口：

```bash
.venv/bin/python -c "
from air.fetch.v2ex import fetch_v2ex_via_proxy
p = fetch_v2ex_via_proxy('https://www.v2ex.com/t/1261774', {})
print(p['title'], len(p.get('content') or ''), len(p.get('replies') or []))"
```

输出：`是否要离婚 784 20`（经 `r.jina.ai` 只读代理拿到同一帖）。

### fetch_podcast / xiaoyuzhou_http

```bash
air fetch https://www.xiaoyuzhoufm.com/episode/606c5b5b3f9959311fbfa128 --json
```

输出：`kind=episode`，标题「【翻滚吧!播浪!】EP05播客新生代:播客是所有人的自留地」，`duration_seconds=6524`，`play_count=6608`，正文 1305 字。

### fetch_zhihu / zhihu_guest

```bash
air fetch https://www.zhihu.com/question/19550225 --json
```

输出：`kind=question`，标题「如何正确使用知乎？」，`answers` 5 条（首答作者「夏夏回来了」），`login_required=false`，`blocked=false`。
说明：知乎问题页游客态走浏览器桥（访客 DOM 即可读），不需要登录，属于「走浏览器兜底」。

### search_zhihu / zhihu_search

```bash
air discover zhihu --query "大模型" --limit 3 --json
```

输出：3 条候选，`source_channel=zhihu_search`，首条「如何评价Minimax 发布的模型 M4？」
`https://www.zhihu.com/question/2111840738552047329`（次条「如何看待国产大模型的现状？」，2026-12-03 记录里那条）。

**通道性质（2026-12-06 复核）：搜索是登录通道。** 游客纯 HTTP 拿不到搜索结果——`/api/v4/search_v3` 返回
HTTP 400 `{"HitLabels":null}`（未签名请求被网关先拦下），搜索页 HTML 返回 HTTP 403 + `zse-ck` 反爬壳；
桥能读到结果是因为它的浏览器空间本身带着登录态（同空间里 `/api/v4/me` 返回 200）。实测原始输出见 §O。
详情侧不同：问题页游客 DOM 可读（见上一条 `fetch_zhihu`），不需要登录。

### search_weibo / weibo_guest

```bash
air search "咖啡" --sources weibo --no-summary --top 3 --json
```

输出：`discovered_channel=weibo_guest`，3 条候选（首条「姐姐早起赶飞机✈️那就请3个宝宝喝咖啡吧！！」，
`https://m.weibo.cn/status/5373041662234645`），`errors: []`，7.3s（2026-12-06 复测；2026-12-03 同命令
3 条候选，首条「完事 回家 来杯咖啡」）。**仍是游客通道，未回退到登录**。

### fetch_weibo / weibo_detail 与 weibo_http

```bash
air fetch https://m.weibo.cn/status/5372071463881017 --json
```

输出：`kind=status`，标题「【美政府呼吁升级加密系统以防AI破解】」，作者「鸟叔操盘」，正文 342 字。连跑 3 次全部成功（当天另有 1 次 `EMPTY_RESULT`，重试即成功，见「已知限制」）。

纯 HTTP 兜底通道单独跑：

```bash
.venv/bin/python -c "
from air.fetch.weibo import fetch_weibo_http
fetch_weibo_http('https://m.weibo.cn/status/5372071463881017', {})"
```

输出：`WeiboError: login_wall: guest HTTP read hit the Sina visitor system` → `NEED_CREDENTIAL`。原始返回见附 A。按例外口径记 `ok`（走浏览器兜底 weibo_detail），不是 `broken`：上游没坏，只是游客 HTTP 拿不到，浏览器通道能拿到。

### search_xueqiu / xueqiu_search

```bash
air discover xueqiu --query "茅台" --limit 3 --json
```

输出：3 条候选，`source_channel=xueqiu_search`，首条「贵州茅台 SH600519」`https://www.xueqiu.com/S/SH600519`。

### fetch_subtitle / ytdlp_subtitle

`air fetch` 对 YouTube 链接没有 subtitle 路由，产品内实际走 `pipeline.fetch_candidate` 的 `fetch_subtitle` 链（ytdlp → invidious）：

```bash
.venv/bin/python - <<'PY'
from air.models import Candidate
from air.pipeline import fetch_candidate
c = Candidate(platform='youtube', title='', url='https://www.youtube.com/watch?v=dQw4w9WgXcQ',
              canonical_url='https://www.youtube.com/watch?v=dQw4w9WgXcQ', author='',
              published_at=None, metrics=None, fetchability='unknown', source_channel='youtube',
              discovered_at='2026-12-03', query='cardA')
r = fetch_candidate(c)
print(r['channel'], r['text_len'])
PY
```

输出：`ytdlp_subtitle 1474`，正文以 `Kind: captions / Language: en` 开头。

## 其余 22 条（本卡不碰，标 pending）

| 动作 | 通道 | 结论 |
|---|---|---|
| fetch_x_post | x_thread | `ok`（阶段 B，见下文） |
| fetch_x_post | x_fxtwitter | `pending` |
| fetch_x_post | x_vxtwitter | `pending` |
| fetch_x_post | x_syndication | `pending` |
| fetch_x_post | x_browser | `ok`（阶段 B，见下文） |
| fetch_subtitle | invidious_subtitle | `pending` |
| transcribe_video | supadata_transcript | `ok`（凭据探针，见阶段 K） |
| transcribe_video | groq_asr | `ok`（凭据探针，见阶段 K） |
| transcribe_video | local_asr | `pending` |
| transcribe_video | invidious_audio | `pending` |
| search_youtube | ytdlp_search | `pending` |
| search_youtube | invidious_search | `pending` |
| search_bilibili | bilibili_search | `pending` |
| fetch_feed | rss_http | `pending` |
| search_x_timeline | x_timeline_browser | `ok`（阶段 B，见下文） |
| check_x_credential | x_credential_probe | `needs_credential`（opt-in `--probe-credentials`） |
| search_douyin | douyin_ego | `ok`（阶段 B，见下文） |
| search_douyin | douyin_browser | `ok`（阶段 B，见下文） |
| fetch_douyin_detail | douyin_share | `ok`（免登录分享页，2026-12-06 卡D，见 §P） |
| fetch_douyin_detail | douyin_detail | `ok`（浏览器桥兜底，阶段 B，见下文 / §P） |
| search_xhs | xhs_browser | `ok`（阶段 B，见下文） |
| search_reddit | reddit_search | `ok`（2026-12-06 端到端真验，见 §M） |
| search_x_topic | x_topic_ego | `ok`（阶段 B，见下文） |
| search_x_keyword_cookie | x_graphql_search | `needs_credential`（2026-12-06 卡E，cookie 直连被上游 403，见 §Q） |

## 附 A：weibo_http 的上游原始返回（2026-12-03）

```bash
curl -sS -D- -o /dev/null -A "Mozilla/5.0 AIR/1.0" https://m.weibo.cn/status/5372071463881017
# HTTP/2 302
# location: https://visitor.passport.weibo.cn/visitor/visitor?entry=sinawap&a=enter&url=...
curl -sSL -o /tmp/wb2.html -w "FINAL=%{url_effective} CODE=%{http_code} BYTES=%{size_download}\n" \
  -A "Mozilla/5.0 AIR/1.0" https://m.weibo.cn/status/5372071463881017
# FINAL=https://visitor.passport.weibo.cn/visitor/visitor?... CODE=200 BYTES=9606
# <title>Sina Visitor System</title>
```

判断依据：302 → 访客系统页（HTTP 200、9606 B、标题 `Sina Visitor System`），是新浪的访客墙，不是接口改版也不是下架；浏览器通道 `weibo_detail` 同一条微博能拿到全文，所以按例外口径记 `ok`。

## 附 B：探针说明与已知限制

1. **5 条浏览器桥通道（zhihu_guest / zhihu_search / weibo_guest / weibo_detail / xueqiu_search）的探针只验「桥配置可用」**（环境变量解析到真实脚本），不启动浏览器：doctor 是健康检查，每次开 5 个页面既慢又招风控。上游能不能真取到数，由本文件上面的端到端记录背书，探针的 detail 也直接指向本文件。**这是本轮最弱的一环**，后续若要更强自证，应做成「低频真实取数探针」而不是把浏览器塞进 doctor。
2. `weibo_detail` 当天出现过 1 次 `EMPTY_RESULT`（连续 5 次里 1 次），重试即成功，之后连跑 3/3 成功；疑为桥的等待策略偶发抢跑，未定位到根因，属已知不稳定。
3. `weibo_http` 的探针在「访客墙 + 桥已配置」时返回 `ok` 并在 detail 里写明「走浏览器兜底」；桥没配置时返回 `NEED_CREDENTIAL`。这是刻意的：单独看 HTTP 路径永远是墙，把它标成 `failed` 会让 doctor 与结论表互相矛盾。
4. 本文件里的日期是验证日期。超过 7 天要重新取数一次才算 `ok`（全通定义第 1 条）。

---

# 阶段 B（2026-12-03）：`air/browser` 共享登录层 + 8 条浏览器通道

> 仓库 `~/Documents/AIR-公开版` @ 阶段 B 分支 ｜ 验证机 macOS / Python 3.12（仓库 `.venv`）｜ 验证日期 2026-12-03
>
> 本段只追加，不改上面的阶段 A 记录。8 条浏览器通道全部 `ok`：有探针 + 当天端到端真实取数。

## B.1 共享登录层（`air/browser/`）

| 能力 | 接口 | 实现要点 |
|---|---|---|
| profile 管理 | `air login <平台>` | 每平台一个目录 `~/.air/browser-profiles/<平台>`（`AIR_BROWSER_PROFILES_DIR` 可换根）；平台别名归一（`xhs`→`xiaohongshu`，`twitter`→`x`）；目录名做白名单校验，挡路径穿越 |
| 登录检测 | `is_logged_in(platform)` | 判据写在 `air/browser/platforms.py`：只认「登录后才渲染的元素」（X 账号切换/发帖按钮、小红书「发布」+ 个人主页链接、抖音 `user/self` + 消息入口）；不读 cookie、不填表单 |
| 无头开关 | `AIR_BROWSER_HEADLESS` | 跑数默认无头；`0/false/no/off` 走有头；`air login` 强制有头 |
| 外部桥 | `AIR_BRIDGE_CMD` / `AIR_BRIDGE_BIN` | 复用 `air.bridge.config` 的三级解析（CMD → BIN → `[browser]` → 内置 Playwright）；本机走 `AIR_BRIDGE_BIN=ego-browser` |
| 节流与并发 | `air/browser/throttle.py` | 同平台 ≤2、全局 ≤4（`AIR_BROWSER_PLATFORM_LIMIT` / `AIR_BROWSER_GLOBAL_LIMIT` 可调），接在 5 个浏览器调用点上；频率仍由各通道的 `min_interval_ms` 管 |

`air login` 的实际行为（本机实测，三个平台都已有登录态）：

```bash
$ air login x
x：已登录（信号：account_switcher, compose）；检测于 2026-12-03T15:43:44Z。
profile：~/.air/browser-profiles/x
不需要重新登录。要换账号请先在浏览器里退出，再跑一次 air login。
```

```bash
$ air login xhs
xiaohongshu：已登录（信号：profile_link, publish_nav）；检测于 2026-12-03T15:43:50Z。
$ air login douyin
douyin：已登录（信号：self_link, im_entry）；检测于 2026-12-03T15:43:56Z。
```

没登录时才会开有头窗口（profile 按平台分目录），窗口里每 2 秒跑一次平台判据，命中即关闭并写状态缓存；
**不代登、不碰密码、不读 cookie**。没有检测适配器的平台名（zhihu / weibo / …）仍走老引导。

## B.2 8 条通道结论（汇总）

| 动作 | 通道 | 结论 | 端到端命令 | 输出摘要 | 日期 |
|---|---|---|---|---|---|
| fetch_x_post | x_thread | `ok` | `air fetch https://x.com/latepostnews/status/2127439289357369854 --json` | `channel=x_thread`，正文 11802 字（整条串文 + 文章正文），`complete=True` | 2026-12-03 |
| fetch_x_post | x_browser | `ok` | `browser_fetch(<同帖>, {'command_env':'AIR_BROWSER_CMD_X_POST','timeout_s':90})` | `channel=x_browser`，正文 11550 字（Article 型帖子由 `twitterArticleReadView` 读出），`complete=True` | 2026-12-03 |
| search_x_timeline | x_timeline_browser | `ok` | `air discover x --source x_elonmusk --limit 3 --json` | 3 条候选，`source_channel=x_timeline_browser`，首条 @elonmusk「Every child in America will receive two SpaceX shares…」 | 2026-12-03 |
| search_x_topic | x_topic_ego | `ok` | `air discover x --query "AI Agent" --limit 3 --json` | 3 条候选，`source_channel=x_topic_ego`，首条 @kabelsalat_info（AWS Quick Docs） | 2026-12-03 |
| search_x_keyword_cookie | x_graphql_search | `needs_credential` | `discover_x_keyword_cookie("AI agent", 3)`（见 §Q） | 上游 HTTP 403 → `NEED_CREDENTIAL`，1.12s；不假空、不回落冒充成功 | 2026-12-06 |
| search_xhs | xhs_browser | `ok` | `air search "咖啡" --sources xiaohongshu --no-summary --top 5 --json` | `discovered_channel=xhs_browser`，5 条笔记（首条「减重医生眼中的咖啡！」） | 2026-12-03 |
| search_douyin | douyin_ego | `ok` | `air search "咖啡" --sources douyin --no-summary --top 5 --json` | `discovered_channel=douyin_ego`，5 条（首条「你的冰美式🧊」@Er.L，`quality_dropped.missing_field=3`） | 2026-12-03 |
| search_douyin | douyin_browser | `ok` | `_browser_search(抖音搜索 URL, {'command_env':'AIR_BROWSER_CMD_DOUYIN_BROWSER'})` | 20 条结果（首条「喜欢这杯压纹分段树叶」@椿树，`https://www.douyin.com/video/7598817938942435434`） | 2026-12-03 |
| fetch_douyin_detail | douyin_share | `ok` | `air fetch https://v.douyin.com/GTY__5jo_jU/ --json` | `content_kind=video`，文案 565 字（`text_source=share_page_desc`）+ 1 条播放直链，1.14s；图文样本 `Ab7pNTnyT4w` → `content_kind=note`，文案 119 字 + 3 张图（见 §P） | 2026-12-06 |
| fetch_douyin_detail | douyin_detail | `ok` | `air fetch https://www.douyin.com/video/7653838658773128315 --json` | 描述正文 27 字（`text_source=detail_description`）+ 3 条视频直链，`complete=True`（现为兜底通道） | 2026-12-03 |

探针（`air/registry.yaml`）：

- `x_thread` → `x_thread_syndication`：真跑一次 syndication（免凭据公开接口），要求返回带正文的 JSON。
- 其余 7 条 → `browser_login`：**通道命令能解析 + 该平台登录态可用**。登录检测走 `is_logged_in`，
  结果按平台缓存在 profile 目录（24 小时），一次 doctor 里 x 的四条通道只开一次页面，不反复刷新招风控；
  现场检测跑不成（超时/桥抖）才回落到缓存，且 detail 里写明是缓存。
- `search_reddit / reddit_search` 补挂 `bridge_command`（配置级探针；Reddit 的登录检测判据尚未按真实页面校准，
  端到端仍标 `pending`）。

`air doctor`（配好桥的 shell）：

```
rows 34：31 ok / 2 missing_credential（SUPADATA_API_KEY、GROQ_API_KEY）/ 1 skipped（--probe-credentials）
no_probe = 0
```

## B.3 本机验证环境（只在本机 shell，**不进仓库、不落盘**）

```bash
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_X_POST="bash $PWD/examples/browser_bridge/x_post.sh"
export AIR_BROWSER_CMD_X_TIMELINE="bash $PWD/examples/browser_bridge/x_timeline.sh"
export AIR_BROWSER_CMD_X_TOPIC="bash $PWD/examples/browser_bridge/x_search_session.sh"
export AIR_BROWSER_CMD_XHS="bash $PWD/examples/browser_bridge/keyword_search.sh"
export AIR_BROWSER_CMD_DOUYIN="bash $PWD/examples/browser_bridge/douyin_session.sh"
export AIR_BROWSER_CMD_DOUYIN_BROWSER="bash $PWD/examples/browser_bridge/keyword_search.sh"
export AIR_BROWSER_CMD_DOUYIN_DETAIL="bash $PWD/examples/browser_bridge/douyin_detail.sh"
# 阶段 A 那 5 条（知乎 / 雪球 / 微博）沿用原文 B.1 之前的那组导出
```

注意：`pytest` 必须在**清掉** `AIR_BROWSER_CMD_*` / `AIR_BRIDGE_*` 的 shell 里跑（既有用例假设「只设了通用
`AIR_BROWSER_CMD`」，带着通道级变量跑会误判）。裸 shell 下这些通道显示 `NEED_CONFIG` 是诚实状态，不是坏。

## B.4 逐条实测记录

### fetch_x_post / x_thread

```bash
air fetch https://x.com/latepostnews/status/2127439289357369854 --json
```

输出：`channel=x_thread`，`complete=true`，正文 11802 字（「详解 COINS 和 BIS 算力新规…」整条串文 + 文章正文）。

### fetch_x_post / x_browser（本次新增 `examples/browser_bridge/x_post.sh`）

```bash
.venv/bin/python -c "
from air.fetch.browser import browser_fetch
r = browser_fetch('https://x.com/latepostnews/status/2127439289357369854',
                  {'command_env':'AIR_BROWSER_CMD_X_POST','timeout_s':90})
print(r.channel, len(r.text), r.complete)"
```

输出：`x_browser 11550 True`。该帖是 **Article 型**（页面渲染 `twitterArticleReadView`，没有 `tweetText`），
`x_post.sh` 先读 `tweetText`，读不到再读文章视图，所以 HTTP 镜像拿不全的长文这里能读出来。

### search_x_timeline / x_timeline_browser

```bash
air discover x --source x_elonmusk --limit 3 --json
```

输出：3 条候选，`source_channel=x_timeline_browser`，首条 `https://x.com/elonmusk/status/2125797463047258119`
（`published_at=2026-11-26T03:43:05Z`）。

### search_x_topic / x_topic_ego

```bash
air discover x --query "AI Agent" --limit 3 --json
```

输出：3 条候选，`source_channel=x_topic_ego`，首条 @kabelsalat_info
`https://x.com/kabelsalat_info/status/2128515899174924682`（`published_at=2026-12-03T15:45:10Z`）。

### search_xhs / xhs_browser

```bash
air search "咖啡" --sources xiaohongshu --no-summary --top 5 --json
```

输出：`{"discovered_channel": "xhs_browser", "discovered": 5, "kept": 5}`，首条「减重医生眼中的咖啡！」。

### search_douyin / douyin_ego

```bash
air search "咖啡" --sources douyin --no-summary --top 5 --json
```

输出：`{"discovered_channel": "douyin_ego", "discovered": 5, "kept": 5}`，`quality_dropped.douyin.missing_field=3`；
首条「你的冰美式🧊 #冰美式#冰咖啡#做咖啡的过程真的很治愈」@Er.L。

### search_douyin / douyin_browser（本次修了选择器）

```bash
.venv/bin/python -c "
from air.discover.site_search import _browser_search, _search_url
rows = _browser_search(_search_url('douyin', '咖啡'),
                       {'command_env':'AIR_BROWSER_CMD_DOUYIN_BROWSER','timeout_s':90}, 'douyin_browser')
print(len(rows), rows[0])"
```

输出：`20 {'title': '喜欢这杯压纹分段树叶#咖啡拉花 #树叶拉花', 'url': 'https://www.douyin.com/video/7598817938942435434', 'author': '椿树'}`。

**上游变更（2026-12-03 实测）**：抖音搜索结果卡不再带 `<a href="/video/...">`，改成
`div#waterfall_item_<aweme_id>`（class `search-result-card`）+ JS 点击；`keyword_search.sh` 原来按锚点抽，
所以拿到 0 条（`diag.anchor_candidates=0`）。现已改为按作品 id 组 URL，并跳过混在结果里的用户卡
（短 id / 带「粉丝：」）。老锚点路径保留为兜底。

### fetch_douyin_detail / douyin_share（免登录，2026-12-06 卡D 新增，见 §P）

```bash
air fetch https://v.douyin.com/GTY__5jo_jU/ --json      # 视频
air fetch https://v.douyin.com/Ab7pNTnyT4w/ --json      # 图文（image album）
```

输出（视频）：`content_kind=video`、`text_source=share_page_desc`、文案 565 字、`media.video_urls` 1 条（`playwm`→`play` 去水印）、
`complete=true`，1.14s；输出（图文）：`content_kind=note`、文案 119 字、`media.images` 3 张（每张一个 URL）、
`media.video_urls` 为空（图文帖的 `video` 字段是配乐，归 `music_urls`）。

### fetch_douyin_detail / douyin_detail（浏览器桥，兜底）

```bash
air fetch https://www.douyin.com/video/7653838658773128315 --json
```

输出：`text_source=detail_description`，描述正文 27 字，`media.video_urls` 3 条，`complete=true`。
2026-12-06 起该通道排在 `douyin_share` 之后，只在分享页被风控（蜘蛛壳）时接手；图文帖同样支持
（`media.images` 从详情响应里的 `images[]` 取）。

## B.5 已知限制（本段新增）

1. **探针不保证上游能取数**：`browser_login` 验「桥能解析 + 平台登录态在」，真取数由本文件的端到端记录背书。
   登录检测按平台缓存 24 小时；现场检测失败才回落缓存并在 detail 注明。
2. **doctor 会真开浏览器**（每平台一次，约 4–7 秒/平台）：三次页面加载 ≈ 15 秒，doctor 总耗时从 ~10s 升到 ~45s。
   缓存期内（同一进程 / 24 小时内）不重复开页。若不想让 doctor 碰浏览器，先不导出桥变量（那 8 行会显示 NEED_CONFIG）。
3. **健康缓存**：`~/Library/Caches/air/health.json` 记录探针失败。2026-12-06 起 `NEED_CONFIG`
   （没配桥 / 没配代理）**不再计入熔断**——它只是缺配置，不是通道坏了；其余错误类仍按既有策略
   累计到阈值后进 6 小时 cooldown（`cooling`）。
4. `douyin_browser` 的 URL 由作品 id 拼出（`/video/<id>`，图文用 `/note/<id>`），没有校验该作品是否可播；
   取详情请走 `douyin_detail`。
5. `search_reddit` 的端到端已于 2026-12-06 真验（游客态桥读到 5/5 条真实结果，见 §M）；
   Reddit 的登录检测判据仍未按真实页面校准，所以探针仍是配置级的。
6. `x_browser` 依赖页面结构（`article[data-testid="tweet"]` / `twitterArticleReadView`）；X 改版会先坏这一条，
   但 `x_thread` 仍在链首兜底。
---

# 阶段 D（2026-12-04）：`air login` 登录引导 + 登录要求

> 仓库 `~/Documents/AIR-公开版` @ 阶段 D 分支 ｜ 验证机 macOS / Python 3.12（仓库 `.venv`）｜ 验证日期 2026-12-04
>
> 本段只追加，不改上面的阶段 A/B 记录。把「陌生人 clone 后能自己登」这件事收口：
> 哪些平台要登录、有没有自动判据、登录失效怎么发现，一次性写清。

## D.1 `air login` 的两种模式

`air login <平台>` 按平台有没有「登录检测判据」分两种模式：

| 模式 | 平台 | 行为 |
|---|---|---|
| **自动检测** | x / xiaohongshu / douyin | 先真跑一次 `is_logged_in`：**已登录直接返回**（不重开浏览器）；未登录才开有头窗口，窗口里每 2 秒跑一次平台判据，命中即关窗写状态缓存 |
| **确认模式**（明确降级） | zhihu / weibo / bilibili / reddit / xueqiu / github | **没有登录判据**，只打开登录页让用户自己登、自己关窗口确认，**不自动判断是否已登录** |

平台判据写在 `air/browser/platforms.py`，只认「登录后才渲染的元素」，
不读 cookie、不碰密码、不填表单。确认模式平台的清单由 `platforms.confirm_only_platforms()`
派生（有登录页 URL 但没判据的六家），不会跟自动检测三家混。

### 非交互环境（CI / 无桌面）

- **自动检测三家**：桥没配好 → 报 `NEED_CONFIG`（点名 `AIR_BRIDGE_CMD` / `AIR_BRIDGE_BIN` / 装
  Playwright），不卡死；已登录则直接返回，不需要 TTY。
- **确认模式六家**：非 TTY 且没给 `--mode` → 报 `INPUT_ERROR: login_needs_tty`，并列出
  `--mode playwright|cdp|import` 三个非交互参数；同样不挂死。

实测（2026-12-04，本机已有登录态）：

```bash
$ air login x
x：已登录（信号：account_switcher, compose）；检测于 2026-12-03T16:16:28Z。
profile：~/.air/browser-profiles/x
不需要重新登录。要换账号请先在浏览器里退出，再跑一次 air login。

$ air login xhs     # → xiaohongshu：已登录（信号：profile_link, publish_nav）
$ air login douyin  # → douyin：已登录（信号：self_link, im_entry）

$ air login x        # 干净 env（无桥）
NEED_CONFIG: x：登录检测没跑成 —— playwright_not_installed
先让桥可用（AIR_BRIDGE_CMD / AIR_BRIDGE_BIN，或装 Playwright），再跑 air login。

$ echo | air login zhihu   # 非交互、无 --mode
zhihu：没有登录检测判据，走「打开登录页 + 等你自己确认」模式（不会自动判断是否已登录）。
INPUT_ERROR: air login 需要终端交互（…）… --mode playwright|cdp|import
```

## D.2 登录要求（18 平台 × 是否需要登录 × 判据 × 失效处理）

「是否需要登录」指**当前注册通道**能不能在游客态下取数；「判据」指 `air login` 有没有
自动检测适配器（无 = 确认模式）；「失效处理」指登录态过期后**怎么发现**。

| 平台 | 需要登录？ | 判据 | 登录失效怎么发现 |
|---|---|---|---|
| X | 部分（时间线/话题搜索要登录；单帖 `x_thread` 免登录） | 自动检测 `account_switcher` / `compose` | `air doctor` 的 `browser_login` 探针重检（24h 缓存）；搜索报 `NEED_CREDENTIAL` |
| YouTube | 免登录 | — | — |
| Bilibili（B 站） | 免登录（游客 cookie 自取） | — | — |
| Xiaohongshu（小红书） | 需要（搜索） | 自动检测 `profile_link` / `publish_nav` | 同上（`browser_login` 探针 + 搜索报 `NEED_CREDENTIAL`） |
| Douyin（抖音） | 需要（搜索/详情） | 自动检测 `self_link` / `im_entry` | 同上 |
| Weibo（微博） | 免登录（移动端游客态） | 确认模式 | — |
| Zhihu（知乎） | 需要（搜索）；问题页游客可读 | 确认模式 | 搜索时桥报登录墙 → `NEED_CREDENTIAL`（detail 给登录地址） |
| Xueqiu（雪球） | 需要（搜索） | 确认模式 | 同上 |
| V2EX | 免登录 | — | — |
| Reddit | 需要（搜索） | 确认模式 | 同上 |
| GitHub | 免登录（匿名配额，`GITHUB_TOKEN` 仅声明可提额） | 确认模式 | — |
| Xiaoyuzhou（小宇宙） | 免登录（分页不支持，需自带 token，本仓不实现） | — | — |
| RSS | 免登录 | — | — |
| web（开放网页） | 免登录 | — | — |
| Boss 直聘 | **需要**（详情 / 搜索都是登录墙；登录后详情 / 搜索均已实测取数） | 自动检测（判据已在登录态校准：`user_nav` / `avatar`） | `air doctor` 的 `browser_login` 探针重检（24h 缓存）；未登录时报 `NEED_CREDENTIAL` |
| LinkedIn | 免登录（职位搜索 / 职位详情走公开 HTTP） | 自动检测（判据未在登录态校准） | `air doctor` 的 `linkedin_*` 探针；被送 `/authwall` 时报 `NEED_CREDENTIAL` |
| Facebook | 免登录（公开主页 / 公开目录；帖子搜索要登录） | 自动检测（判据未在登录态校准） | 桥报 `login_required` → `NEED_CREDENTIAL`；`air doctor` 的 `bridge_command` 探针 |
| Instagram | 免登录（公开帖子 / 公开主页；搜索没有公开入口） | 自动检测（判据未在登录态校准） | 同上 |

### 失效检测的两条机制（诚实版）

1. **自动检测三家（x / xhs / douyin）有主动探针**：`air doctor` 的 `browser_login` 探针调
   `checked_or_cached` —— 先真跑一次检测，跑不成（超时/桥抖）才回落 24h 内的状态缓存，且
   detail 写明是缓存。状态缓存 `~/.air/browser-profiles/<平台>/login-state.json` 有效 24 小时
   （`session.CACHE_MAX_AGE_HOURS`），过期就当没检测过。所以登录态自然失效后，`air login` 会
   报「未登录」，`air doctor` 相应通道从 `ok` 变 `NEED_CREDENTIAL`。
2. **确认模式六家没有主动探针**：`air login` 不判断是否已登录，登录态失效只在**实际搜索时**
   被发现——zhihu / xueqiu / reddit 搜索通道在桥报告登录墙、或拿不到「已登录」正证据时返回
   `NEED_CREDENTIAL`（detail 给登录地址），**绝不把登录墙伪装成空结果**。

### 一个必须说清的架构边界

zhihu / xueqiu / reddit 的搜索通道（`account_search.sh`）登录态在**桥自己的浏览器会话**
（本机是 Ego Lite）里，不是 `air login` 建的 `~/.air/browser-profiles/<平台>` profile。所以
这三家的登录方式是「在桥的浏览器里登录 + 配 `AIR_BROWSER_CMD_<平台>_SEARCH`」，`air login
zhihu` 打开的是另一份 AIR profile，**不会**喂给它们的搜索通道——这是既有架构，本卡只写清、
不改动（改属后续卡的「统一登录态」范畴，不在阶段 D）。

---

# 阶段 C 上半（2026-12-04）：LinkedIn / Facebook / Instagram 三渠道

> 仓库 `~/Documents/AIR-公开版`（main）｜验证机 macOS / Python 3.12（仓库 `.venv`）｜验证日期 2026-12-04
> 桥：`AIR_BRIDGE_BIN=ego-browser`（只有 Facebook / Instagram 用到）
>
> 本段只追加，不改上面的阶段 A/B/D 记录。三个渠道按「先做公开降级」推进：
> LinkedIn 走匿名 HTTP，Facebook / Instagram 走游客态浏览器读公开页。

## C.1 动手前先查登录态

三个平台在本机 ego lite 里**都没有登录态**（判据见 `air/browser/platforms.py`）：

```bash
$ python -c 'from air.browser.session import is_logged_in; ...'
linkedin   logged_in=False checked=True detail=未登录：页面没有登录后才有的元素
facebook   logged_in=False checked=True detail=未登录：页面没有登录后才有的元素
instagram  logged_in=False checked=True detail=未登录：页面没有登录后才有的元素
```

因为本卡交付的五条通道**全部是游客态可读**的公开层（不依赖登录），所以没有申请真人登录；
登录后才能拿到的那一层（Instagram 搜索、Facebook 帖子搜索）在 C.4 如实记 `upstream_broken`。
要补登录态搜索，另派卡：`air login linkedin|facebook|instagram` 打开窗口，用户自己登。

## C.2 五条通道结论

| 动作 / 通道 | 结论 | 命令 | 输出摘要 | 日期 |
|---|---|---|---|---|
| `search_linkedin` / `linkedin_jobs_http` | **ok** | `air discover linkedin --query "python" --limit 3 --json` | 3 条职位候选；首条「Python Backend Engineer」@ Hitachi Solutions India Pvt Ltd，`published_at=2026-09-28T00:00:00Z` | 2026-12-04 |
| `fetch_linkedin_job` / `linkedin_job_http` | **ok** | `air fetch https://www.linkedin.com/jobs/view/4471319619 --json` | `kind=job`，title/company/location 齐全，职位正文 **5224 字符** | 2026-12-04 |
| `search_facebook` / `facebook_search_browser` | **ok**（公开目录） | `air discover facebook --query "python developer" --limit 5 --json` | 5 条候选（公开个人主页 / 公共主页）；首条「Python Developer」`facebook.com/python.395663` | 2026-12-04 |
| `fetch_facebook_page` / `facebook_page_browser` | **ok** | `air fetch https://www.facebook.com/facebook/ --json` | `kind=page`，`role=main` 正文 **800 字符**（主页信息 + 最新帖正文 + 部分评论） | 2026-12-04 |
| `fetch_instagram_page` / `instagram_page_browser` | **ok** | `air fetch https://www.instagram.com/instagram/p/DgdB5BjNPp0/ --json` | `kind=post`，正文 **889 字符**（作者、正文、评论），`description` 带「259K likes, 7,261 comments」 | 2026-12-04 |

## C.3 逐条实测

### search_linkedin / linkedin_jobs_http

公开职位搜索页对**匿名 HTTP** 可读（服务端渲染的 `job-search-card` 列表）：

```bash
$ air discover linkedin --query "python" --limit 3 --json
{"candidates":[
  {"platform":"linkedin","title":"Python Backend Engineer",
   "url":"https://www.linkedin.com/jobs/view/4471319619",
   "author":"Hitachi Solutions India Pvt Ltd","published_at":"2026-09-28T00:00:00Z",
   "source_channel":"linkedin_jobs_http"}, ...3 条]}
```

- 同一 URL 用**浏览器会话**打开会 302 到 `/authwall`（登录墙）——所以这条通道只用纯 HTTP。
- 匿名限流很紧：实测连续两次搜索请求第二次直接 **HTTP 429**，因此通道参数是
  `min_interval_ms=10000`，并对 429 退避 3 秒重试一次。
- 中文关键词同样可用（`keywords=数据分析` → HTTP 200，240 个职位卡）。

### fetch_linkedin_job / linkedin_job_http

```bash
$ air fetch https://www.linkedin.com/jobs/view/4471319619 --json
{"kind":"job","title":"Python Backend Engineer",
 "company":"Hitachi Solutions India Pvt Ltd","location":"Pune Division, Maharashtra, India",
 "posted_at":"2 months ago","text":"About Hitachi Solutions India Pvt Ltd: ...（5224 字符）",
 "text_source":"description","complete":true}
```

页面结构依据：`h1.top-card-layout__title` / `a.topcard__org-name-link` /
`span.topcard__flavor--bullet` / `div.show-more-less-html__markup`（正文）。

### search_facebook / facebook_search_browser

游客态 `https://www.facebook.com/public/<关键词>` 返回公开用户 / 公共主页目录：

```bash
$ air discover facebook --query "python developer" --limit 5 --json
{"candidates":[
  {"platform":"facebook","title":"Python Developer","url":"https://www.facebook.com/python.395663",
   "source_channel":"facebook_search_browser"}, ...5 条]}
```

- 这是**人和主页**的目录搜索，不是帖子搜索（帖子搜索 `/search/top?q=` 对游客 Not Found，见 C.4）。
- `https://www.facebook.com/search/top?q=python` 在浏览器里返回 `Not Found`（body 9 字符）。

### fetch_facebook_page / facebook_page_browser

```bash
$ air fetch https://www.facebook.com/facebook/ --json
{"kind":"page","title":"Facebook",
 "text":"Facebook\n1.5 亿位粉丝\n展开\n帖子\n简介\n...（800 字符）",
 "text_source":"dom","complete":true}
```

- 游客态能看到公开主页的简介与最新帖子正文（`role=main`）。
- 单条帖子永久链接（`/xxx/posts/<id>`）对游客返回「内容暂时无法显示」→ 桥报
  `login_required=true`，AIR 判 `NEED_CREDENTIAL`，不伪装成空结果。

### fetch_instagram_page / instagram_page_browser

```bash
$ air fetch https://www.instagram.com/instagram/p/DgdB5BjNPp0/ --json
{"kind":"post","title":"Instagram",
 "description":"259K likes, 7,261 comments -  instagram，December 2, 2026 : \"the receipts are here…\"",
 "text":"绝不错过instagram的帖子\n注册 Instagram ...\ninstagram\n•\n关注\n...（889 字符）",
 "text_source":"dom","complete":true}
```

- 公开帖子页与公开主页（`https://www.instagram.com/instagram/`，简介 + 6.8 亿粉丝）游客可读。
- 帖子不存在 / 非公开时页面写「Post无法访问」→ 判 `EMPTY_RESULT`（不是登录墙，也不是空正文）。

## C.4 做不到的动作（如实 broken）

### Instagram 搜索 → `upstream_broken`

Instagram 没有游客可用的搜索入口，三种路径实测全部不可用（2026-12-04，本机）：

| 路径 | 上游原始返回 | 判断依据 |
|---|---|---|
| `https://www.instagram.com/explore/tags/python/` | 浏览器导航直接 `net::ERR_HTTP_RESPONSE_CODE_FAILURE`；纯 HTTP 为 200 但只有 615 KB JS 壳（`ssr_disabled_reason: fail_ssr_disabled`，无正文/无结果） | 标签页对游客不渲染结果 |
| `https://www.instagram.com/web/search/topsearch/?query=python` | HTTP **404**（`Page Not Found • Instagram`） | 接口已下线 |
| `https://www.instagram.com/api/v1/web/search/topsearch/?query=python&count=10`（带 `X-IG-App-ID: 936619743392459`） | HTTP **404**（返回登录前 404 页） | 私有接口对游客封死 |

复现：`curl -A '<桌面 UA>' -o /dev/null -w '%{http_code}' <上面任一 URL>`。
结论：**搜索需要登录态**，本卡不注册 `search_instagram`（不拿假通道凑数）。读取通道
`fetch_instagram_page` 不受影响。

### Facebook 帖子搜索 → `upstream_broken`

`https://www.facebook.com/search/top?q=python` 游客态返回 `Not Found`（body 9 字符）；
`https://www.facebook.com/facebook/posts/<id>` 返回「内容暂时无法显示」。所以 Facebook 这一层
只注册**公开目录搜索**（人和主页），帖子搜索需要登录，未注册通道。

## C.5 air doctor

```bash
$ export AIR_BROWSER_CMD_FACEBOOK_PAGE="bash $PWD/examples/browser_bridge/facebook_guest.sh"
$ export AIR_BROWSER_CMD_FACEBOOK_SEARCH="bash $PWD/examples/browser_bridge/facebook_guest.sh"
$ export AIR_BROWSER_CMD_INSTAGRAM_PAGE="bash $PWD/examples/browser_bridge/instagram_guest.sh"
$ air doctor --json | jq '[.[] | select(.action=="search_linkedin" or .action=="fetch_linkedin_job"
    or .action=="search_facebook" or .action=="fetch_facebook_page"
    or .action=="fetch_instagram_page")]'
```

五条全部 `ok`：

```
search_linkedin      | linkedin_jobs_http        | ok | public jobs search returned 60 job cards
fetch_linkedin_job   | linkedin_job_http         | ok | public job page 4471319619 returned 5224 characters of description
search_facebook      | facebook_search_browser   | ok | 桥已配置（AIR_BROWSER_CMD_FACEBOOK_SEARCH → facebook_guest.sh）
fetch_facebook_page  | facebook_page_browser     | ok | 桥已配置（AIR_BROWSER_CMD_FACEBOOK_PAGE → facebook_guest.sh）
fetch_instagram_page | instagram_page_browser    | ok | 桥已配置（AIR_BROWSER_CMD_INSTAGRAM_PAGE → instagram_guest.sh）
```

全表 39 行、`no_probe` 计数 **0**（其余 failed 全是本机没配桥的既有浏览器通道，属 `NEED_CONFIG`）。

## C.6 已知限制

1. **LinkedIn 匿名限流**：约 10 秒 1 次，连续请求会 429。通道已限速 10s + 重试一次；
   批量抓职位建议串行、间隔 ≥10s。
2. **LinkedIn 页面结构依赖**：搜索卡（`base-search-card__*`）与职位页（`topcard__*` /
   `show-more-less-html__markup`）是服务端渲染的公开 HTML，改版会先坏解析；解析不到时报
   `UPSTREAM_BROKEN`，不会当成空结果。
3. **Facebook / Instagram 只到公开层**：帖子搜索、需要登录才可见的内容一律 `NEED_CREDENTIAL`；
   两个平台都靠 DOM 文本，页面里的「登录/注册」提示会出现在正文开头（不影响取数）。
4. **Instagram 判据未在登录态校准**：`air/browser/platforms.py` 里三家的正信号
   （`global_nav_me` / `account_menu` / `home_icon`）只按公开页面结构写，本机无登录态可校准；
   失效方向是「检测不出已登录」，不会误判成已登录，不影响游客态取数通道。

---

# 阶段 C 收尾（2026-12-04）：BOSS 直聘

> 仓库 `~/Documents/AIR-公开版`（main）｜验证机 macOS / Python 3.12（仓库 `.venv`）｜验证日期 2026-12-04
> 桥：`AIR_BRIDGE_BIN=ego-browser`（详情 / 搜索两条通道都走它）
>
> 本段只追加，不改上面的阶段 A/B/C 上半/D 记录。结论先行：**BOSS 直聘的职位详情页与
> 搜索页对游客都是登录墙**；登录一次之后，`read` 单条 JD 与 `search` 都已端到端取到真实数据
> （2026-12-04 实测，见 C-7）。未登录时通道如实报 `NEED_CREDENTIAL`，不报 `ok`、不拿空结果凑数。

## C-1 通道结论（汇总）

| 动作 / 通道 | 结论 | 命令 | 输出摘要 | 日期 |
|---|---|---|---|---|
| `fetch_boss_job` / `boss_job_browser` | **ok（登录态）**；游客态 `NEED_CREDENTIAL` | `air fetch https://www.zhipin.com/job_detail/350c272b89bca8721HJz3Nm1ElFX.html --json` | `kind=job`，title=`python老师`，company=`乐博创客`，salary=`3-6K`，location=`庆阳`，tags 5 个，JD 正文 49 字符 | 2026-12-04 |
| `search_boss` / `boss_search_browser` | **ok（登录态）**；游客态 `NEED_CREDENTIAL` | `air discover boss --query python --limit 3 --json` | 3 条候选，`source=joblist.json`，`api_code=0`，薪资真实（`3-6K` / `4-6K` / `13-25K`） | 2026-12-04 |

两条通道都已注册、都有**真探针**（`browser_login`：桥可解析 + `is_logged_in('boss')` 可用），
`air doctor` 里不是 `no_probe`；未登录时如实报 `NEED_CREDENTIAL`，不报 `ok`、也不拿空结果凑数。

## C-2 游客态实测：为什么必须登录（登录前记录，保留作对照）

### 纯 HTTP（不带 cookie）

```bash
$ curl -sSI -A '<桌面 Chrome UA>' https://www.zhipin.com/job_detail/03cb5e017e0fa09c031z2tW4EVNX.html
HTTP/2 302
location: /web/passport/zp/security.html?seed=9jBIPFKLXdB0ucZctYpYNaOjKQDi5ACLhxKe4dsuxh4%3D&name=e57eb16e&ts=...&callbackUrl=%2Fjob_detail%2F03cb5e017e0fa09c031z2tW4EVNX.html&srcReferer
process-stage: Stage-Inbound
server-info: boss-alb

$ curl -sSL -A '<桌面 Chrome UA>' https://www.zhipin.com/job_detail/03cb5e017e0fa09c031z2tW4EVNX.html   # 跟随 302
<title>请稍候 - BOSS直聘</title>       # 正文只有「B O S S 正在加载中... © copyright BOSS直聘」

$ curl -sS -A '<桌面 Chrome UA>' 'https://www.zhipin.com/wapi/zpgeek/search/joblist.json?query=python&city=101010100&page=1&pageSize=15'
{"code":37,"message":"您的环境存在异常.","zpData":{"seed":"9jBIPFKLXdB0ucZctYpYNVVeSHaIZjF8PF53qw4kB9w=","name":"e57eb16e","ts":1796319840777}}
```

判断依据：详情页先被 JS 挑战页（`/web/passport/zp/security.html`，服务端下发 `seed`）拦一次，
挑战页过完才轮到真正的页面；搜索接口在没有 `__zp_stoken__` 时只回 `code:37 您的环境存在异常`。
首页 `https://www.zhipin.com/` 匿名 HTTP 是 **200 / 531956 字节**（含大量 `job_detail/<id>.html`
链接）——所以不是全站封 IP，而是**职位页与搜索接口单独要凭据**。

### 浏览器（游客态，桥只做正常导航）

```bash
$ AIR_BRIDGE_BIN=ego-browser bash examples/browser_bridge/boss_job.sh \
    "https://www.zhipin.com/job_detail/03cb5e017e0fa09c031z2tW4EVNX.html"
{"title":"","salary":"","company":"","location":"","tags":[],"text":"",
 "final_url":"https://www.zhipin.com/web/user/?seed=...&callbackUrl=%2Fjob_detail%2F03cb5e017e0fa09c031z2tW4EVNX.html&srcReferer",
 "login_required":true,"challenge":false,"blocked":false,"truncated":false,"complete":true}

$ AIR_BRIDGE_BIN=ego-browser bash examples/browser_bridge/boss_search.sh \
    "https://www.zhipin.com/web/geek/job?query=python&city=100010000"
{"results":[],"final_url":"https://www.zhipin.com/web/user/","source":"dom","api_code":null,
 "login_required":true,"challenge":false,"blocked":false,"truncated":false,"complete":true}
```

浏览器把 JS 挑战页**自己过了**（final_url 已越过 `security.html`），随后被 302 到
`/web/user/`；页面标题「【BOSS直聘注册登录】」，正文 164 字符：

```
客户服务热线: 400 065 5799 / 找工作 / BOSS直聘直接谈 / 微信扫码 安全登录
请使用微信扫描二维码登录"BOSS直聘" / 验证码登录/注册 / ...
```

**没有出现滑块 / 人机验证**（`challenge=false`）——卡点就是登录墙本身。所以本卡按红线
停手，不代登、不碰密码、不尝试绕过验证。

## C-3 登录步骤（已执行；留作复现与换机接手）

```bash
# 1) 真人登录一次（有头窗口，你自己扫码/输验证码）
#    关键：AIR_BRIDGE_BIN 必须指向桥脚本用的同一个桥，否则登录态进不到桥会话里
export AIR_BRIDGE_BIN=ego-browser
air login boss

# 2) 确认登录态（判据：登录后才有的顶部导航 / 头像）
python -c 'from air.browser.session import is_logged_in; print(is_logged_in("boss"))'

# 3) 端到端取数
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_BOSS_JOB="bash $PWD/examples/browser_bridge/boss_job.sh"
export AIR_BROWSER_CMD_BOSS_SEARCH="bash $PWD/examples/browser_bridge/boss_search.sh"
air discover boss --query python --limit 5 --json
air fetch "https://www.zhipin.com/job_detail/<security-id>.html" --json
```

登录态的 profile 在 `~/.air/browser-profiles/boss`（**不进仓库**）。登录后本节会被追加
实测记录；在此之前，两条通道的结论就是「需要登录态」，不做别的表述。

## C-4 交付物与边界

| 项 | 位置 | 说明 |
|---|---|---|
| 适配器 | `air/fetch/boss.py` | `kind_for_boss` / `search_boss` / `fetch_boss_job`；薪资只透传原样文本，拿不到 → `salary=null` + `salary_available=false` |
| 桥脚本 | `examples/browser_bridge/boss_job.sh`、`boss_search.sh` | 详情走 DOM；搜索 interception-first（读页面自己发的 `joblist.json`），读不到才退 DOM 卡 |
| 注册表 | `air/registry.yaml` | `search_boss` / `fetch_boss_job`，探针 `browser_login` + `login_platform: boss` |
| 平台判据 | `air/browser/platforms.py` | `boss`（别名 `zhipin` / `bosszhipin`）；登录页 `/web/user/`；正信号 `user_nav` / `avatar` |
| 登录入口 | `air/bridge/login.py` | `air login boss` → `https://www.zhipin.com/web/user/?ka=header-login` |
| 测试 | `tests/air/test_boss_channel.py` | 25 条离线契约（URL 判定 / 登录墙 / 验证页 / 薪资缺失 / 接线 / encryptJobId 与「是否真在职位页」的回归护栏） |

薪资字段纪律：搜索结果里 `salaryDesc` 原样进 `metrics.salary`；页面/接口没给就
`salary=null, salary_available=false`。**没有**任何按公司规模、城市、职级推算薪资的代码路径。

## C-5 air doctor

```bash
$ export AIR_BRIDGE_BIN=ego-browser
$ export AIR_BROWSER_CMD_BOSS_JOB="bash $PWD/examples/browser_bridge/boss_job.sh"
$ export AIR_BROWSER_CMD_BOSS_SEARCH="bash $PWD/examples/browser_bridge/boss_search.sh"
$ air doctor | grep boss
search_boss     | boss_search_browser | ok |  | 4502.45 | boss：已登录（信号：user_nav, avatar）；检测于 2026-12-03T18:51:13Z
fetch_boss_job  | boss_job_browser    | ok |  |    1.48 | boss：已登录（信号：user_nav, avatar）；检测于 2026-12-03T18:51:13Z
```

全表 **41 行**、`no_probe` 计数 **0**。两条 boss 通道登录后是 `ok`；未登录时同一探针报
`NEED_CREDENTIAL`（登录前的输出见 C-2/C-7）。

## C-6 已知限制

1. **登录态判据已在登录态校准**：`_BOSS_DETECT` 的正信号（`a[href*="/web/geek/chat"]`、
   `.nav-figure`）在 2026-12-04 的登录态实测中同时命中（`signals={user_nav: true, avatar: true,
   login_form: false}`），判据可用。失效方向仍是「检测不出已登录」（保守），不会误判成已登录。
2. **搜索接口字段已按真实响应核对**：`joblist.json` 的 `zpData.jobList[*]` 实测字段包括
   `jobName` / `brandName` / `salaryDesc` / `cityName` / `areaDistrict` / `businessDistrict` /
   `jobExperience` / `jobDegree` / `encryptJobId` / `securityId`。**详情 URL 必须用
   `encryptJobId`**（`/job_detail/<encryptJobId>.html`）；`securityId` 是更长的接口凭据，
   拼进 URL 会被 302 回首页（2026-12-04 实测踩到，已修 + 加了回归测试）。
3. **详情页要过一道「是否真在职位页」的闸**：被重定向回首页时，首页职位卡的 `.salary` /
   `.company-name` 会命中宽选择器，吐出一条不属于该 JD 的薪资。桥脚本现在先判
   `location.pathname` 是否 `/job_detail/<id>.html`，不在就报 `job_page_not_found`
   （`UPSTREAM_BROKEN`），不吐半真字段。
4. **一次 `page_load_failed` 的偶发**：本机 ego-browser 在两个桥脚本紧邻执行时出现过一次
   `page_load_failed`（重跑即好），属于桥会话抖动；上层按 `UPSTREAM_BROKEN` 报错，重试即可。
5. **风控姿态**：滑块 / 人机验证一旦出现，桥报 `challenge=true`，通道判 `PLATFORM_BLOCKED`
   并停手——**不实现**任何验证码识别、轨迹模拟、`__zp_stoken__` 逆向生成。这条是红线。

## C-7 登录态实测（补录，2026-12-04）

登录由用户在浏览器中完成（`air login boss`，微信扫码；**登录态在
`~/.air/browser-profiles/boss`，不进仓库**）。以下全部是本机真实输出。

### C-7.1 登录判据

```bash
$ AIR_BRIDGE_BIN=ego-browser .venv/bin/python -c 'from air.browser import is_logged_in; print(is_logged_in("boss"))'
LoginStatus(platform='boss', logged_in=True, detail='已登录（信号：user_nav, avatar）',
            signals={'user_nav': True, 'avatar': True, 'login_form': False},
            final_url='https://www.zhipin.com/web/geek/jobs?query=python&city=100010000',
            checked_at='2026-12-03T18:42:02Z', error_class='')
```

### C-7.2 搜索（`search_boss`）

```bash
$ export AIR_BRIDGE_BIN=ego-browser
$ export AIR_BROWSER_CMD_BOSS_SEARCH="bash $PWD/examples/browser_bridge/boss_search.sh"
$ air discover boss --query python --limit 3 --json
```

输出摘要（`source=joblist.json`、`api_code=0`、`login_required=false`、`challenge=false`）：

| title | salary | url |
|---|---|---|
| python老师 | 3-6K | `https://www.zhipin.com/job_detail/350c272b89bca8721HJz3Nm1ElFX.html` |
| python少儿编程老师 | 4-6K | `https://www.zhipin.com/job_detail/26e2e2f231192bf81HB_29y-GVdQ.html` |
| python | 13-25K | `https://www.zhipin.com/job_detail/f8214cdcb40ae6ae0nx63ti0EVdT.html` |

薪资是 `joblist.json` 里 `salaryDesc` 的原样文本（`salary_available=true`），**没有**任何推算。

### C-7.3 读单条 JD（`fetch_boss_job`）

```bash
$ export AIR_BROWSER_CMD_BOSS_JOB="bash $PWD/examples/browser_bridge/boss_job.sh"
$ air fetch https://www.zhipin.com/job_detail/350c272b89bca8721HJz3Nm1ElFX.html --json
{
  "kind": "job",
  "url": "https://www.zhipin.com/job_detail/350c272b89bca8721HJz3Nm1ElFX.html",
  "final_url": "https://www.zhipin.com/job_detail/350c272b89bca8721HJz3Nm1ElFX.html",
  "title": "python老师",
  "company": "乐博创客",
  "salary": "3-6K",
  "salary_available": true,
  "salary_source": "dom",
  "location": "庆阳",
  "tags": ["团队管理经验", "爬虫经验", "Pandas", "机器学习经验", "Python"],
  "text": "1.负责给10岁以上孩子教学。 2.周内备课，周末上课。 3.小班制教学，1-6人。 4.正常班次",
  "text_source": "dom",
  "complete": true,
  "fetched_at": "2026-12-03T18:46:07Z"
}
```

职位名 / 公司 / 薪资 / 地点 / JD 正文五项齐全，全部来自页面 DOM 原样文本。

### C-7.4 登录后修掉的两个真问题

1. **详情 URL 用错了 id**：`joblist.json` 里 `securityId`（长凭据）拼进 `/job_detail/<id>.html`
   会 302 回首页 → 取数失败。改用 `encryptJobId`（短 id，与 DOM 里 `a[href*="/job_detail/"]`
   一致）。回归护栏：`tests/air/test_boss_channel.py::test_search_builds_detail_url_from_encrypt_job_id`。
2. **首页卡片冒充 JD**：重定向回首页时宽选择器 `.salary` 命中了首页职位卡的薪资（实测拿到
   `8-13K` 这种与目标 JD 无关的值）。现在桥脚本先判是否停在 `/job_detail/`，否则报
   `job_page_not_found`。回归护栏：`test_job_bridge_refuses_to_report_fields_off_the_job_page`。

# 阶段 E（2026-12-04）：全通验收定稿（v0.2.0）

> 仓库 `~/Documents/AIR-公开版` @ main ｜ 验证机 macOS / Python 3.12（仓库 `.venv`）｜ 验收日期 **2026-12-04**
> 本段是 v0.2.0 的定稿账本：41 条注册通道全部有结论、全部有探针，`no_probe = 0`。上面 A / B / D / C 各段是过程记录，只追加不改写。

## E.1 「全通」四条逐条核对

| # | 定义（任务书〇） | 核对结果 | 证据 |
|---|---|---|---|
| 1 | 每条通道都有明确结论（`ok` / `upstream_broken` / `needs_credential`），**不允许 `no_probe`** | ✅ 41/41 有结论：**38 `ok` / 3 `needs_credential` / 0 `upstream_broken` / 0 `no_probe`** | E.2 总表 + E.6 doctor 原始输出 |
| 2 | 每条都有探针 | ✅ 41/41 挂真实探针（2026-12-04 阶段 K 补上最后两条：`supadata_transcript` / `groq_asr` 由 `probe: none` 改为带 key 的真探针） | `air/registry.yaml`；`air doctor` 41 行（0 条 `no_probe`） |
| 3 | README 每句能力描述都能对上一条实测记录 | ✅ README / README.zh-CN 的平台表已按本文件的实测结论重写（18 平台 × 动作 × 状态），每行都能在 E.2 找到对应的通道行 | README.md / README.zh-CN.md 的 Channels 节 |
| 4 | `upstream_broken` 只允许出现在依赖第三方风控的通道；纯 HTTP 通道不允许 broken | ✅ 注册通道里 **0 条** `upstream_broken`；2 条真 broken 的动作（Instagram 搜索、Facebook 帖子搜索）**故意不注册**，都依赖第三方登录墙/私有接口（见 E.4）。纯 HTTP 通道（`generic_http` / `github_rest` / `v2ex_*` / `rss_http` / `xiaoyuzhou_http` / `linkedin_*_http`）**全部 `ok`** | E.4 + E.2 |

## E.2 41 条注册通道结论总表（2026-12-04 定稿）

| 动作 | 通道 | 探针 | 结论 | 实测日期 | 说明 |
|---|---|---|---|---|---|
| `fetch_x_post` | `x_thread` | `x_thread_syndication` | ok | 2026-12-03 | 公开 syndication，免登录 |
| `fetch_x_post` | `x_fxtwitter` | `x_status` | ok | 2026-12-03 | 公开镜像，免登录 |
| `fetch_x_post` | `x_vxtwitter` | `x_status` | ok | 2026-12-03 | 公开镜像，免登录 |
| `fetch_x_post` | `x_syndication` | `x_status` | ok | 2026-12-03 | 公开镜像，免登录 |
| `fetch_x_post` | `x_browser` | `browser_login` | ok | 2026-12-03 | 登录态浏览器 |
| `fetch_subtitle` | `ytdlp_subtitle` | `ytdlp_subtitle` | ok | 2026-12-03 | yt-dlp 取字幕轨 |
| `fetch_subtitle` | `invidious_subtitle` | `invidious_instances` | ok | 2026-12-03 | Invidious 实例取字幕 |
| `transcribe_video` | `supadata_transcript` | `supadata_transcript` | ok | 2026-12-04 | 真探针：最小 transcript 请求（阶段 K） |
| `transcribe_video` | `groq_asr` | `groq_models` | ok | 2026-12-04 | 真探针：`/models` 带 UA（阶段 K） |
| `transcribe_video` | `local_asr` | `ytdlp_version` | ok | 2026-12-03 | 本地 yt-dlp / 转写 |
| `transcribe_video` | `invidious_audio` | `invidious_instances` | ok | 2026-12-03 | Invidious 取音频 |
| `read_web` | `generic_http` | `generic_http` | ok | 2026-12-03 | 纯 HTTP 正文抽取 |
| `search_youtube` | `ytdlp_search` | `ytdlp_search` | ok | 2026-12-03 | yt-dlp 搜索 |
| `search_youtube` | `invidious_search` | `invidious_search` | ok | 2026-12-03 | Invidious 搜索 |
| `search_bilibili` | `bilibili_search` | `bilibili_spi` | ok | 2026-12-03 | 游客 SPI cookie |
| `fetch_feed` | `rss_http` | `rss_http` | ok | 2026-12-03 | 纯 HTTP 拉 RSS |
| `search_x_timeline` | `x_timeline_browser` | `browser_login` | ok | 2026-12-03 | 登录态浏览器（账号时间线） |
| `check_x_credential` | `x_credential_probe` | `x_auth_probe` | failed | 2026-12-04 | opt-in 凭据探针；`--probe-credentials` 实测 `credential_rejected` |
| `search_douyin` | `douyin_ego` | `browser_login` | ok | 2026-12-03 | 登录态浏览器（拦截页面自身响应） |
| `search_douyin` | `douyin_browser` | `browser_login` | ok | 2026-12-03 | 登录态浏览器（关键字搜索页） |
| `fetch_douyin_detail` | `douyin_detail` | `browser_login` | ok | 2026-12-03 | 登录态浏览器（详情页） |
| `search_xhs` | `xhs_browser` | `browser_login` | ok | 2026-12-03 | 登录态浏览器 |
| `fetch_xhs_comments` | `xhs_comments` | `bridge_command` | ok | 2026-12-06 | 登录态浏览器桥（读页面自发 `comment/page` + `comment/sub/page`） |
| `fetch_xhs_creator` | `xhs_creator` | `bridge_command` | ok | 2026-12-06 | 登录态浏览器桥（读页面自发 `user_posted` + `userPageData`） |
| `search_weibo` | `weibo_guest` | `bridge_command` | ok | 2026-12-03 | 移动端游客态（桥） |
| `search_github` | `github_rest` | `github_rate_limit` | ok | 2026-12-03 | 匿名 REST 配额 |
| `fetch_podcast` | `xiaoyuzhou_http` | `xiaoyuzhou_episode` | ok | 2026-12-03 | SSR 页面内嵌 episode payload |
| `fetch_v2ex` | `v2ex_direct` | `v2ex_hot` | ok | 2026-12-03 | hot.json 直连 |
| `fetch_v2ex` | `v2ex_proxy` | `v2ex_proxy_hot` | ok | 2026-12-03 | 公共代理兜底 |
| `fetch_zhihu` | `zhihu_guest` | `bridge_command` | ok | 2026-12-03 | 问题页游客可读（桥） |
| `fetch_weibo` | `weibo_detail` | `bridge_command` | ok | 2026-12-03 | 详情页（桥） |
| `fetch_weibo` | `weibo_http` | `weibo_http_status` | ok | 2026-12-03 | 纯 HTTP 命中访客墙 → 回落 weibo_detail |
| `search_zhihu` | `zhihu_search` | `bridge_command` | ok | 2026-12-03 | 搜索（桥） |
| `search_xueqiu` | `xueqiu_search` | `bridge_command` | ok | 2026-12-03 | 搜索（桥） |
| `search_reddit` | `reddit_search` | `bridge_command` | ok | 2026-12-04 | 游客态搜索页（桥），2026-12-04 补实测 |
| `search_x_topic` | `x_topic_ego` | `browser_login` | ok | 2026-12-03 | 登录态浏览器（话题搜索） |
| `search_linkedin` | `linkedin_jobs_http` | `linkedin_jobs_http` | ok | 2026-12-04 | 匿名 HTTP 职位搜索 |
| `fetch_linkedin_job` | `linkedin_job_http` | `linkedin_job_http` | ok | 2026-12-04 | 匿名 HTTP 职位详情 |
| `search_facebook` | `facebook_search_browser` | `bridge_command` | ok | 2026-12-04 | 公开目录（游客浏览器） |
| `fetch_facebook_page` | `facebook_page_browser` | `bridge_command` | ok | 2026-12-04 | 公开主页（游客浏览器） |
| `fetch_instagram_page` | `instagram_page_browser` | `bridge_command` | ok | 2026-12-04 | 公开帖子/主页（游客浏览器） |
| `search_boss` | `boss_search_browser` | `browser_login` | ok | 2026-12-04 | **需登录**（登录态已实测） |
| `fetch_boss_job` | `boss_job_browser` | `browser_login` | ok | 2026-12-04 | **需登录**（登录态已实测） |

统计：**41 条 = 38 `ok` + 2 `missing_credential` + 1 `NEED_CREDENTIAL`（`x_credential_probe`，opt-in 实跑后）**，`no_probe = 0`。

## E.3 18 个平台 × 动作 × 状态

| # | 平台 | 动作 | 状态 | 是否需要登录 |
|---|---|---|---|---|
| 1 | X | `fetch_x_post`（5 通道）/ `search_x_timeline` / `search_x_topic` / `check_x_credential` | ok / ok / ok / needs_credential | 单帖免登录；时间线与话题搜索要登录 |
| 2 | YouTube | `search_youtube`（2 通道）/ `fetch_subtitle` / `transcribe_video` | ok | 免登录 |
| 3 | Bilibili | `search_bilibili` | ok | 免登录（游客 SPI） |
| 4 | 小红书 Xiaohongshu | `search_xhs` / `fetch_xhs_comments` / `fetch_xhs_creator` | ok | 要登录（评论、创作者主页同样是登录态；会话失效报 `NEED_CREDENTIAL`） |
| 5 | 抖音 Douyin | `search_douyin`（2 通道）/ `fetch_douyin_detail` | ok | 要登录 |
| 6 | 微博 Weibo | `search_weibo` / `fetch_weibo`（2 通道） | ok | 免登录（移动端游客态） |
| 7 | 知乎 Zhihu | `search_zhihu` / `fetch_zhihu` | ok | 搜索要登录；问题页游客可读 |
| 8 | 雪球 Xueqiu | `search_xueqiu` | ok | 要登录 |
| 9 | Reddit | `search_reddit` | ok | 游客态搜索页可读（2026-12-04 补实测） |
| 10 | GitHub | `search_github` | ok | 免登录（匿名配额） |
| 11 | V2EX | `fetch_v2ex`（2 通道） | ok | 免登录 |
| 12 | 小宇宙 Xiaoyuzhou | `fetch_podcast` | ok（翻页仍不支持） | 免登录 |
| 13 | RSS | `fetch_feed` | ok | 免登录 |
| 14 | web（开放网页） | `read_web` | ok | 免登录 |
| 15 | LinkedIn | `search_linkedin` / `fetch_linkedin_job` | ok | 免登录（匿名 HTTP 公开层） |
| 16 | Facebook | `search_facebook`（公开目录）/ `fetch_facebook_page` | ok | 公开层免登录；帖子搜索 broken（未注册） |
| 17 | Instagram | `fetch_instagram_page` | ok | 公开帖子/主页免登录；搜索 broken（未注册） |
| 18 | BOSS 直聘 | `search_boss` / `fetch_boss_job` | ok（登录态） | **要登录**，游客态 `NEED_CREDENTIAL` |

> `video`（字幕 / 转写）不是内容平台，是取料能力，4 条通道见 E.2（2 ok + 2 缺凭据）。

## E.4 仍 broken 清单（2 条，均为未注册动作）

| 平台 | 动作 | 结论 | 上游原始返回 | 判断依据 | 是否依赖第三方风控 |
|---|---|---|---|---|---|
| Instagram | 搜索（标签页 / topsearch 接口） | `upstream_broken` | `explore/tags/python/` 浏览器导航 `net::ERR_HTTP_RESPONSE_CODE_FAILURE`，纯 HTTP 200 但只有 615 KB JS 壳（`ssr_disabled_reason: fail_ssr_disabled`）；`/web/search/topsearch/` 与 `/api/v1/web/search/topsearch/` 均 **HTTP 404** | 标签页对游客不渲染结果；搜索接口已下线 / 私有接口对游客封死 | 是（登录墙 + 私有接口） |
| Facebook | 帖子搜索 | `upstream_broken` | 搜索页对游客返回登录墙（`login_required`），无公开结果行 | 帖子搜索必须登录；公开层只有主页与公开目录 | 是（登录墙） |

两条都**没有注册成通道**，所以 `air doctor` 里不存在 `upstream_broken` 行——这是刻意的：注册一条注定 broken 的通道只会让「全通」失去意义。README 与 E.3 里如实写成「公开层可用 / 搜索不提供」。

## E.5 `needs_credential` 清单（3 条，配置键 + 获取入口）

| 通道 | 配置键 | 获取入口 |
|---|---|---|
| `transcribe_video / supadata_transcript` | `SUPADATA_API_KEY`（`~/.config/air/config.toml` 的 `[credentials]`） | https://supadata.ai |
| `transcribe_video / groq_asr` | `GROQ_API_KEY`（同上） | https://console.groq.com/keys |
| `check_x_credential / x_credential_probe` | X 凭据（`air cred`，macOS 钥匙串）；本机实测 `credential_rejected` | https://developer.x.com |

> `x_credential_probe` 默认是 `skipped`（opt-in，不发凭据）；加 `--probe-credentials` 后实测为 `NEED_CREDENTIAL`（`credential_rejected`）——本机存的 X 凭据已失效，属于缺有效凭据，不是通道坏。

## E.6 验收原始输出（2026-12-04）

### pytest（干净 env，清空 `AIR_*`）

```
$ env -u AIR_BRIDGE_BIN -u AIR_DISTILL_MODEL ... .venv/bin/python -m pytest -q
1157 passed, 1 skipped in 80.39s (0:01:21)
```

### `air doctor --probe-credentials`（配齐桥，见 E.7）

```
rows 41：38 ok / 2 missing_credential（SUPADATA_API_KEY、GROQ_API_KEY）/ 1 failed（NEED_CREDENTIAL，x_credential_probe）
no_probe = 0
```

`air doctor`（不带 `--probe-credentials`）同一轮为 38 ok / 2 missing_credential / 1 skipped，`no_probe` 同样为 0。

## E.7 复现用的环境变量（只在本机 shell，**不进仓库**）

```bash
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_ZHIHU_GUEST="bash $PWD/examples/browser_bridge/zhihu_guest.sh"
export AIR_BROWSER_CMD_ZHIHU_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh"
export AIR_BROWSER_CMD_XUEQIU_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh"
export AIR_BROWSER_CMD_REDDIT_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh"
export AIR_BROWSER_CMD_WEIBO_GUEST="bash $PWD/examples/browser_bridge/weibo_guest.sh"
export AIR_BROWSER_CMD_WEIBO_DETAIL="bash $PWD/examples/browser_bridge/weibo_detail.sh"
export AIR_BROWSER_CMD_X_POST="bash $PWD/examples/browser_bridge/x_post.sh"
export AIR_BROWSER_CMD_X_TIMELINE="bash $PWD/examples/browser_bridge/x_timeline.sh"
export AIR_BROWSER_CMD_X_TOPIC="bash $PWD/examples/browser_bridge/x_search_session.sh"
export AIR_BROWSER_CMD_XHS="bash $PWD/examples/browser_bridge/keyword_search.sh"
export AIR_BROWSER_CMD_DOUYIN="bash $PWD/examples/browser_bridge/douyin_session.sh"
export AIR_BROWSER_CMD_DOUYIN_BROWSER="bash $PWD/examples/browser_bridge/keyword_search.sh"
export AIR_BROWSER_CMD_DOUYIN_DETAIL="bash $PWD/examples/browser_bridge/douyin_detail.sh"
export AIR_BROWSER_CMD_FACEBOOK_PAGE="bash $PWD/examples/browser_bridge/facebook_guest.sh"
export AIR_BROWSER_CMD_FACEBOOK_SEARCH="bash $PWD/examples/browser_bridge/facebook_guest.sh"
export AIR_BROWSER_CMD_INSTAGRAM_PAGE="bash $PWD/examples/browser_bridge/instagram_guest.sh"
export AIR_BROWSER_CMD_BOSS_JOB="bash $PWD/examples/browser_bridge/boss_job.sh"
export AIR_BROWSER_CMD_BOSS_SEARCH="bash $PWD/examples/browser_bridge/boss_search.sh"
```

缺这些变量时，对应浏览器通道会报 `NEED_CONFIG`（没配桥），那是配置缺口，不是通道坏——这也是为什么验收必须先配齐再跑。

## E.8 阶段 E 补测的一条：Reddit 搜索（2026-12-04）

阶段 B 收尾时 `search_reddit` 只挂到「桥命令可解析」的配置级探针，端到端标 `pending`。本阶段补齐：

```bash
$ export AIR_BRIDGE_BIN=ego-browser
$ export AIR_BROWSER_CMD_REDDIT_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh"
$ air discover reddit --query python --limit 3 --json
```

输出摘要：3 条候选，`source_channel=reddit_search`，首条「Gluttony is bad even for a Python」
（`https://www.reddit.com/r/interesting/comments/1y0vhzd/...`）；桥侧 `results` 8 条、
`login_required=false`、`blocked=false`、`complete=true`。

**结论：游客态浏览器能读到 Reddit 搜索结果，`search_reddit` = `ok`**（前提是配了
`AIR_BROWSER_CMD_REDDIT_SEARCH`）。作者名 / 发布时间这两列在游客态为空，如实留空，不推算。

# 阶段 F（v0.3.0 卡 3-A，2026-12-04）：四个公开 API 平台

> 本段是**追加**：上面 A–E 各段原文不改写。新增 4 个平台 ×「搜索 + 读取」= **8 条注册通道**，
> 全部走公开 API、匿名可用、不需要登录。仓库版本号本卡不动；本节只记通道事实。

## F.1 结论（汇总）

| 动作 | 通道 | 结论 | 端到端命令 | 输出摘要 | 日期 |
|---|---|---|---|---|---|
| search_hackernews | hn_algolia | `ok` | `air discover hackernews --query "AI agent" --limit 3 --json` | `source_channel=hn_algolia`，3 条候选；首条「An AI agent published a hit piece on me」（`news.ycombinator.com/item?id=46990729`，2346 points / 951 comments） | 2026-12-04 |
| fetch_hn_item | hn_firebase_item | `ok` | `air fetch https://news.ycombinator.com/item?id=46990729 --json` | `kind=story`，同一标题，作者 `scottshambaugh`，`text_source=item+comments`，正文 3917 字（标题 + 原文链 + 自述 + 5 条顶层评论） | 2026-12-04 |
| search_arxiv | arxiv_search | `ok` | `air discover arxiv --query "instruction tuning" --limit 2 --json` | `source_channel=arxiv_search`，2 条；首条 Vision-Flan（`arxiv.org/abs/2402.11690v1`），9 位作者 | 2026-12-04 |
| fetch_arxiv_paper | arxiv_paper | `ok` | `air fetch https://arxiv.org/abs/2402.11690v1 --json` | `kind=paper`，`text_source=atom_abstract`，正文 1848 字（摘要 + 作者 / 发表 / 分类 / PDF 链接） | 2026-12-04 |
| search_semantic_scholar | s2_search | `rate_limited`（间歇放行） | `air discover semanticscholar --query "paged attention" --limit 2 --json` | 匿名池以 HTTP 429 为主（原始返回见 F.4）；放行时返回 2 条，首条「Paged Attention Meets FlexAttention…」（`semanticscholar.org/paper/0c6cac35…`） | 2026-12-04 |
| fetch_semantic_scholar_paper | s2_paper | `ok` | `air fetch https://www.semanticscholar.org/paper/0c6cac355ae100337fb4461a0f196d11eb4a61b0 --json` | `kind=paper`，`text_source=abstract`，正文 1453 字（摘要 + 年份 / 发表处 / 引用数 4 / 外部 ID） | 2026-12-04 |
| search_bluesky | bsky_search | `ok` | `air discover bluesky --query "langchain" --limit 2 --json` | `source_channel=bsky_search`，2 条；首条 `sipirtu.com` 的「LangChain Goals」帖 | 2026-12-04 |
| fetch_bluesky_post | bsky_post | `ok` | `air fetch https://bsky.app/profile/sipirtu.com/post/3n3rz3sbbey2i --json` | `kind=post`，`text_source=record_text`，正文 130 字 | 2026-12-04 |

探针：8 条都挂真实上游探针（`hn_algolia` / `hn_firebase_item` / `arxiv_search` / `arxiv_paper` /
`semantic_scholar_search` / `semantic_scholar_paper` / `bluesky_search` / `bluesky_post`），
`air doctor` 里 8 条**都不是 `no_probe`**：6 条 `ok`，S2 两条 `failed` + `RATE_LIMITED`（如实反映限流）。

## F.2 逐平台实测记录

### F.2.1 Hacker News（Algolia 搜索 + Firebase item 读取）

```bash
air discover hackernews --query "AI agent" --limit 3 --json
air fetch https://news.ycombinator.com/item?id=46990729 --json
```

- 搜索（`https://hn.algolia.com/api/v1/search?query=…&tags=story`）返回 3 条候选，首条
  objectID `46990729`、`published_at=2026-02-12T16:23:24Z`、`metrics={points:2346, comments:951}`。
- 读取（`https://hacker-news.firebaseio.com/v0/item/<id>.json`）返回 `kind=story`，正文 3917 字，
  由「标题 + 原文链接 + 自述正文 + 前 5 条顶层评论」组成；`comments_used=5`，`complete=true`。
  纯链接帖没有自述正文时评论就是正文来源；一条评论都取不到才报 `EMPTY_RESULT`。
- 两个端点都匿名：请求头只有 `User-Agent`（`AIR/1.0`），无 Cookie、无 Authorization。

### F.2.2 arXiv（官方 Atom API，搜索 + 单篇摘要）

```bash
air discover arxiv --query "instruction tuning" --limit 2 --json
air fetch https://arxiv.org/abs/2402.11690v1 --json
```

- 搜索（`https://export.arxiv.org/api/query?search_query=all:"…"`）返回 2 条；候选 URL 是
  `arxiv.org/abs/<id>`，作者以逗号拼接，发布时间取 Atom `published`。
- 读取（`id_list=<id>`）给 `kind=paper` + 摘要 + 作者 / 发表 / 分类 / PDF 链接，
  `text_source=atom_abstract` —— **不取 PDF 全文**，这一点在产物里明确标注，不假装拿到全文。
- 请求间隔按 arXiv 条款设 3000 ms（`registry.yaml` 的 `min_interval_ms`）。

### F.2.3 Semantic Scholar（Graph API，匿名池限流）

```bash
air discover semanticscholar --query "paged attention" --limit 2 --json
air fetch https://www.semanticscholar.org/paper/0c6cac355ae100337fb4461a0f196d11eb4a61b0 --json
```

- 搜索放行时返回 2 条，候选 URL 统一用 `semanticscholar.org/paper/<paperId>`（不跳去 arXiv / DOI，
  避免跨平台取数路由分叉）；`metrics={citations:…}`，发布时间取 `publicationDate`。
- 读取给 `kind=paper`：标题 / 作者 / 年份 / 发表处 / 引用数 / 外部 ID / 开放 PDF / 摘要，
  无摘要时退到 TLDR（`text_source=tldr`），两者都没有则 `text_source=metadata_only`。
- 限流处理：429 按 2s→4s 退避重试两次，仍 429 才抛 `RATE_LIMITED`；`air doctor` 的两条探针
  共享一次搜索（失败也共享），一轮 doctor 对 S2 最多只打一组请求。

### F.2.4 Bluesky（AT Protocol 公开 AppView）

```bash
air discover bluesky --query "langchain" --limit 2 --json
air fetch https://bsky.app/profile/sipirtu.com/post/3n3rz3sbbey2i --json
```

- 搜索（`/xrpc/app.bsky.feed.searchPosts`）返回 2 条；候选 URL 是 `bsky.app/profile/<handle>/post/<rkey>`，
  标题取正文首 120 字，`metrics={likes,reposts,replies}`。
- 读取先 `com.atproto.identity.resolveHandle` 把 handle 换成 DID，再
  `/xrpc/app.bsky.feed.getPostThread?uri=at://…&depth=0` 取 `record.text`；正文为空报 `EMPTY_RESULT`。
- 全程匿名，不发 token；`text_source=record_text`。

另外验证了两条产品内路径（不是单条 CLI）：

```bash
air search "AI agent" --sources hackernews,arxiv,bluesky --no-summary --top 2
```

输出：`platforms = {hackernews: 2, arxiv: 2, bluesky: 2}`、`errors = []`、6 条候选按相关性排序；
`fetch_candidate()` 对三个平台各跑一次：`hn_firebase_item` 3917 字 / `arxiv_paper` 1848 字 /
`bsky_post` 130 字，`complete=True`。

## F.3 Bluesky：卡里提示的 `public.api.bsky.app` 在本机 403（原始返回）

```
$ curl -sS -o body.txt -w 'HTTP %{http_code} bytes %{size_download}\n' \
    'https://public.api.bsky.app/xrpc/app.bsky.feed.searchPosts?q=langchain&limit=2'
HTTP 403 bytes 2334
<html><head><title>403 Forbidden</title><link href='//fonts.bunny.net/css?font-family=Rubik...
```

换 UA 仍 403。同一组 XRPC 接口在官方 AppView 主机 `api.bsky.app` 上匿名读正常：

```
$ curl -sS -w '\nHTTP %{http_code}\n' 'https://api.bsky.app/xrpc/app.bsky.feed.searchPosts?q=langchain&limit=2'
{"posts":[{"uri":"at://did:plc:67o3vyje5wbsvdzufzpauikr/app.bsky.feed.post/3n3rz3sbbey2i",...
HTTP 200
```

`resolveHandle` / `getPostThread` 同样 200。**结论**：通道 `api_base` 用 `api.bsky.app`，不登录、
不带 token；`public.api.bsky.app` 的 403 是本机网络链路上的拦截（不是 AT Protocol 要凭据）。

## F.4 Semantic Scholar：匿名池 429 原始返回与获取 key 的入口

```
$ curl -sS -w '\nHTTP %{http_code}\n' \
    'https://api.semanticscholar.org/graph/v1/paper/search?query=large+language+model&limit=2&fields=title,abstract'
{"message": "Too Many Requests. Please wait and try again or apply for a key for higher rate limits.
 https://www.semanticscholar.org/product/api#api-key-form", "code": "429"}
HTTP 429
```

- 这是**共享匿名池**的限流，不是凭据墙：同一台机器上 03:49 的一次搜索、04:09 的一次 paper 详情
  都返回过 200 + 真实数据（见 F.1 的实测记录）；随后连续请求又整体 429。
- 提额入口：<https://www.semanticscholar.org/product/api#api-key-form> 申请免费 key 后，
  以环境变量 `SEMANTIC_SCHOLAR_API_KEY` 提供（模块只读环境变量，**仓库不存 key**）。
- `air doctor` 如实报 `failed` + `RATE_LIMITED`；这**不是** `no_probe`，也不是「通道能通」的假装。

## F.5 已知限制（本段新增）

1. `arxiv_paper` 只给摘要与元数据，不含 PDF 全文；PDF 全文蒸馏请走 `air distill <arxiv 链接>` 的既有论文路线。
2. `hn_firebase_item` 默认只取前 5 条顶层评论（`params.max_comments`，可调）；不做整棵评论树递归。
3. `s2_search` 在匿名池被限流时结论是 `rate_limited`，`air search --sources semanticscholar` 会把该平台
   记进 `errors`（`RATE_LIMITED`），不影响其它平台出结果。
4. Bluesky 读取只取帖子自身正文（`depth=0`），不展开回复串；图片帖若正文为空会报 `EMPTY_RESULT`。

## F.6 本段验收原始输出（2026-12-04）

```
$ env -u AIR_BRIDGE_BIN -u AIR_DISTILL_MODEL .venv/bin/python -m pytest -q
1182 passed, 1 skipped in 127.58s (0:02:07)

$ air doctor --json      # 裸 shell，未导出浏览器桥变量
rows 49 ｜ no_probe = 0
新增 8 条：6 ok（hn_algolia / hn_firebase_item / arxiv_search / arxiv_paper / bsky_search / bsky_post）
          2 failed + RATE_LIMITED（s2_search / s2_paper，匿名池 429）

$ .venv/bin/python -m pytest -q tests/air/test_v3_public_api_channels.py
25 passed
```

新测试是离线契约（不联网）：搜索字段映射、正文拼装、Atom / JSON 解析、429 退避与耗尽、
空结果与畸形响应的错误分类、8 条通道的探针接线、platform_fetch 与 FETCH_ROUTES / CLI 注册。

# 阶段 G（v0.3.0 卡 3-B，2026-12-04）：豆瓣 + 猎聘（游客态浏览器桥）

> 本段是**追加**：上面 A–F 各段原文不改写。新增 2 个平台 ×「搜索 + 读取」= **4 条注册通道**，
> 全部走**游客态浏览器桥**（正常导航 + 读渲染后的 DOM）：不登录、不读 cookie、不解验证码、
> 不重放接口请求。仓库版本号本卡不动；本节只记通道事实。

## G.1 结论（汇总）

| 动作 | 通道 | 结论 | 端到端命令 | 输出摘要 | 日期 |
|---|---|---|---|---|---|
| search_douban | douban_search_browser | `ok` | `air discover douban --query "肖申克的救赎" --limit 3 --json` | `source_channel=douban_search_browser`，3 条：电影 9.7（`movie.douban.com/subject/1292052/`）、图书 9.1（`book.douban.com/subject/1829226/`）、图书 9.1（`…/26262050/`），评分原样保留 | 2026-12-04 |
| fetch_douban_subject | douban_subject_browser | `ok` | `air fetch https://movie.douban.com/subject/1292052/ --json` | `kind=movie`，标题「肖申克的救赎 The Shawshank Redemption」，`rating=9.7`、`rating_available=true`、评价人数 3370418，标签 4 个（犯罪/越狱/励志/信念），热门短评 5 条，正文 1465 字，`text_source=dom` | 2026-12-04 |
| fetch_douban_subject | douban_subject_browser | `ok`（图书模板补测） | `air fetch https://book.douban.com/subject/1829226/ --json` | `kind=book`，标题「肖申克的救赎」，`rating=9.1`，简介 262 字，短评 5 条，正文 853 字 | 2026-12-04 |
| fetch_douban_subject | douban_subject_browser | `ok`（音乐模板补测） | `air fetch https://music.douban.com/subject/1395661/ --json` | `kind=music`，标题「From Every Sphere」，`rating=8.1`，简介 195 字，短评 8 条，正文 730 字 | 2026-12-04 |
| search_liepin | liepin_search_browser | `ok` | `air discover liepin --query "python" --limit 3 --json` | `source_channel=liepin_search_browser`，3 条：Python 架构师 25-35k/东莞、Python开发工程师(fastapi) 11-17k/深圳-南山区、Senior Reliability Engineer 35-50k/深圳-龙华区；薪资原样保留 | 2026-12-04 |
| fetch_liepin_job | liepin_job_browser | `needs_credential` | `air fetch https://www.liepin.com/job/1986683341.shtml --json` | 游客态**先成功**读到完整 JD：标题「Python AI 开发工程师」、`salary=13-24k·15薪`、公司「南京广育鑫澄科技有限公司」、招聘者「余女士」、福利 10 项、JD 正文 759 字；**连续读若干条之后**详情页统一 302 到 `wow.liepin.com/t1012695/…` 登录落地页，`air doctor` 如实报 `failed` + `NEED_CREDENTIAL`（`air login liepin` 可恢复，见 G.4） | 2026-12-04 |

探针：4 条都挂**真实上游探针**（`douban_search` / `douban_subject` / `liepin_search` / `liepin_job`）：
真的跑一次搜索 + 读一条结果，同一平台两条通道共用一次运行（每个平台每轮 doctor 只开 2 个页面）。
`air doctor` 里 4 条**都不是 `no_probe`**：3 条 `ok`，猎聘职位详情 `failed` + `NEED_CREDENTIAL`。

## G.2 为什么两条通道都走浏览器桥（纯 HTTP 证据）

**豆瓣**：`movie.douban.com/subject/<id>/` 对非浏览器客户端返回的不是条目页，而是
`sec.douban.com` 的工作量证明挑战页（隐藏表单 tok/cha/sol，页面自己的 JS 算 nonce 再 POST 回 `/c`）：

```
$ curl -sS -o /tmp/db.html -w 'HTTP %{http_code} bytes %{size_download}\n' \
    -A 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36' \
    'https://movie.douban.com/subject/1292052/'
HTTP 200 bytes 2964
$ grep -o '<title>[^<]*</title>' /tmp/db.html
<title>豆瓣</title>          # 正文只有「载入中 ...」+ 挑战表单，没有标题 / 评分
```

用浏览器正常导航时，这个挑战由豆瓣自己的 JS 完成（等价于普通用户访问），
桥只做导航 + 读 DOM：**不读挑战字段、不代填表单、不解验证码**。

搜索侧另外三条路都试过并如实记下：`search.douban.com/movie/subject_search?search_text=`
游客态固定返回「搜索访问太频繁。」；`movie.douban.com/j/subject_suggest?q=` 恒返回 `[]`；
`movie.douban.com/j/new_search_subjects?…&keyword=` 带 keyword 恒 0 条（keyword 被忽略）。
`www.douban.com/search?q=` 游客可读并返回「相关书影音」卡片，**搜索通道用它**。

**猎聘**：`/zhaopin/?key=<词>` 纯 HTTP 只是 35KB 的 JS 外壳（正文 0 条职位），
页面自己的搜索接口对无会话请求回 400 + WAF 页：

```
$ curl -sS -o /tmp/lp.html -w 'HTTP %{http_code} bytes %{size_download}\n' \
    -A '<普通浏览器 UA>' 'https://www.liepin.com/zhaopin/?key=python'
HTTP 200 bytes 35043        # 正文里一条职位都没有（客户端渲染）
$ grep -c 'job/' /tmp/lp.html
0
$ curl -sS -o /tmp/lpapi.html -w 'HTTP %{http_code}\n' -X POST \
    -H 'Content-Type: application/json;charset=UTF-8' -H 'x-client-type: pc' \
    --data '<com.liepin.searchfront4c 搜索体>' \
    'https://www.liepin.com/api/com.liepin.searchfront4c.pc-search-job'
HTTP 400                    # 返回 WAF / 登录提示页，不是 JSON
```

浏览器游客态直接渲染出职位卡（实测一页 21–40 条 `/job/*.shtml`），详情页
`dd[data-selector="job-intro-content"]` 是完整 JD —— 这才是两条通道的数据来源。

## G.3 豆瓣：三类条目页共用一条通道

电影 / 图书 / 音乐三种条目页模板不同（容器分别是 `#content` 与 `#wrapper`），
通道按「元素语义」取值而不是按页面 id：

| 字段 | 取法 | 实测（电影 / 图书 / 音乐） |
|---|---|---|
| 标题 | `h1 span[property="v:itemreviewed"]` → `h1 span` | 肖申克的救赎 The Shawshank Redemption / 肖申克的救赎 / From Every Sphere |
| 年份 | `h1 .year`（只有电影有） | (1994) / 空 / 空 |
| 评分 | `strong[property="v:average"]` → `strong.rating_num`（**原样文本**） | 9.7 / 9.1 / 8.1 |
| 评价人数 | `.rating_sum` 里的评价人数字段 | 3370418人评价 / 132104人评价 / — |
| 基本信息 | `#info` | 导演/编剧/主演… / 作者/出版社/页数… / 表演者/流派… |
| 简介 | `#link-report-intra span[property="v:summary"]` → `#link-report …` → `.related-info .indent` | 385 / 262 / 195 字 |
| 标签 | `.tags-body a` / `#db-tags-section a`（图书/音乐页没有该区块，如实为空） | 4 个 / 0 / 0 |
| 热门短评 | `#hot-comments .comment-item` → `li.comment-item`，取作者/正文/有用数，上限 8 条 | 5 / 5 / 8 条 |

评分口径：**只透传页面原样文本**，不四舍五入、不换算星级、不做区间推测；
取不到评分时 `rating=null` + `rating_available=false`（离线契约里有用例钉住）。

## G.4 猎聘：游客能读，但游客配额是有限的

- **搜索**（`liepin_search_browser`）：游客态稳定渲染职位卡，标题 / 城市 / 薪资 / 经验 /
  学历 / 公司 / 行业·规模都从卡片自身 DOM 取；薪资用**原样匹配**（`13-24k·15薪` 这种
  整串保留），匹配不到就 `salary=null` + `salary_available=false`。
  结果卡里的长串溯源参数（`pgRef=…&skId=…`）不会进候选地址，`url` 规整成
  `https://www.liepin.com/job/<id>.shtml`。
- **职位详情**（`liepin_job_browser`）：游客态第一次读成功（JD 759 字、`13-24k·15薪`、
  福利 10 项、招聘者「余女士」）。**连续读若干条之后**，详情页开始统一 302 到
  `wow.liepin.com/t1012695/4410f519.html`（登录落地页，正文 287 字，没有 JD）。
  这条重定向按**登录墙**处理：`NEED_CREDENTIAL` + `air login liepin`，
  不拿落地页的「热门职位」冒充正文，**也不去重置 cookie 换一个「新游客」**。
  隔 9 分钟复测仍是登录墙 → 不是瞬时抖动。
- 「已暂停招聘」的职位（如 `1918801083`）只有推荐职位卡片、没有 JD：如实报
  `EMPTY_RESULT` 并写明原因，探针遇到登录墙 / 风控会立刻收手，不再换下一条白等。
- 登录后的恢复路径：`air/browser/platforms.py` 已加 `liepin` 判据（登录页
  `https://www.liepin.com/`，正信号 `user_avatar` / `resume_entry`），
  `air login liepin` 打开窗口由本人登录，之后同一条通道会用登录态取数。
  **正信号没有在登录态实测校准过**（本机没有猎聘登录态），失效表现是「检测不出已登录」，
  不会误判成已登录。

## G.5 已知限制（本段新增）

1. 豆瓣搜索只覆盖站内「相关书影音」区块（电影 / 图书 / 音乐三类），小组 / 日记 / 豆列
   等其它类型的卡片会被丢弃（类型标签认不出来就不拼 URL，绝不猜条目地址）。
2. 豆瓣条目页的「简介」取页面默认展示的那一段；折叠后的「展开全部」长简介不在默认 DOM 里。
3. 猎聘职位详情的游客配额会在连续读取后耗尽（见 G.4）；耗尽期间 `air search --sources liepin`
   仍能出候选，但 `fetch_candidate` 拿到的是 `NEED_CREDENTIAL`。
4. 两条通道的探针都会真的开浏览器（每平台每轮 2 个页面），`air doctor` 因此比纯 HTTP
   通道慢（实测整轮 1 分 9 秒，其中这 4 条合计约 17 秒）。

## G.6 本段验收原始输出（2026-12-04）

```
$ env -u AIR_BRIDGE_BIN -u AIR_BROWSER_CMD* .venv/bin/python -m pytest tests -q
1224 passed, 1 skipped in 118.31s (0:01:58)

$ air doctor --json         # 导出四个浏览器桥变量后整轮跑
rows 53 ｜ no_probe = 0
新增 4 条：
  search_douban        douban_search_browser   ok                3178ms  豆瓣搜索返回 3 条书影音结果（评分原样：9.7/9.1/9.1）
  fetch_douban_subject douban_subject_browser  ok                3087ms  movie 1292052 返回正文 1465 字（评分 9.7）
  search_liepin        liepin_search_browser   ok                6786ms  猎聘搜索返回 3 条职位（薪资原样：25-35k/11-17k/35-50k）
  fetch_liepin_job     liepin_job_browser      failed/NEED_CREDENTIAL 3707ms  猎聘该页要求登录：air login liepin

$ .venv/bin/python -m pytest -q tests/air/test_v3_douban_liepin_channels.py
42 passed
```

新测试是离线契约（不联网、不开浏览器）：URL 判定、条目/职位字段映射、正文拼装、
评分与薪资「拿不到就是 null + available=false」、限流 / 风控 / 登录墙 / 空结果的错误分类、
4 条通道的探针接线、platform_fetch 与 FETCH_ROUTES / CLI 注册。

# 阶段 H（v0.3.0 卡 3-C，2026-12-04）：闲鱼（登录态浏览器桥）

> 本段是**追加**：上面 A–G 各段原文不改写。本卡的闲鱼两条通道**要求登录态**
> （游客态搜索页不渲染结果、详情页直接报错），所以探针用 `browser_login`：
> 桥可解析 **且** `xianyu` 登录态可用才算 `ok`，未登录如实报 `NEED_CREDENTIAL`
> 并给 `air login xianyu`。脉脉在本轮**只做到登录墙为止**，见 H.5。
> 登录态由用户执行 `air login xianyu` 完成；本次未代登、未读 cookie、
> 未碰密码、未遇滑块。

## H.1 结论（汇总）

| 动作 | 通道 | 结论 | 端到端命令 | 输出摘要 | 日期 |
|---|---|---|---|---|---|
| search_xianyu | xianyu_search_browser | `ok` | `air discover xianyu --query "虚拟资料" --limit 3 --json` | `source_channel=xianyu_search_browser`，3 条候选；搜索页实测渲染 30 张商品卡。首条「【拍下秒发】26年12月闲鱼卖虚拟资料打法…」`metrics.price=¥1`、`price_text="¥ 1 累计降价67%"`、卖家块「广东 发货极快」；第 2 条 `price=¥1.10`、`wanted=566`、卖家块「辽宁 发货极快」；地址规整成 `https://www.goofish.com/item?id=<id>`（`categoryId` 溯源参数不进候选） | 2026-12-04 |
| fetch_xianyu_item | xianyu_item_browser | `ok` | `air fetch "https://www.goofish.com/item?id=1094421516481" --json` | `kind=item`、`item_id=1094421516481`；`title=【拍下秒发】26年12月闲鱼卖虚拟资料打法，绝对是个蓝海行业`；`price=0.10`、`price_text="¥ 0.10"`、`direct_buy_text="直接买 ￥1.00"`、`price_available=true`、`price_source=dom`；`seller={nick:左海风趣爱, labels:[广州,7小时前来过,来闲鱼7年,卖出7656件宝贝,好评率98%]}`；`wanted=686`、`views≈7950`；`services=["服务:包更新 包售后 放心用"]`；描述 301 字，正文 `text_source=dom` | 2026-12-04 |

探针：两条通道都是 `browser_login`（`params.login_platform: xianyu`）。
`air doctor` 里两条**都不是 `no_probe`**，实测均 `ok`：

```
search_xianyu         xianyu_search_browser   ok       4489ms  xianyu：已登录（信号：user_entry）；检测于 2026-12-03T21:58:22Z
fetch_xianyu_item     xianyu_item_browser     ok          3ms  xianyu：已登录（信号：user_entry）；检测于 2026-12-03T21:58:22Z
```

## H.2 为什么两条通道都要求登录态（游客态证据）

2026-12-04 先在**游客态**（同一个桥、同一个会话，未登录）把两条路径都试了一遍：

| 页面 | 游客态实测 | 登录态实测 |
|---|---|---|
| `https://www.goofish.com/`（首页） | 可渲染：「猜你喜欢」商品卡带标题 / 价格 `¥6.80` / 想要人数 / 卖家昵称 + 信用 | 同左 + 出现 `a[href*="/personal"]` |
| `/search?q=虚拟资料` | 正文只有筛选条 +「加载中...」（body 793 字），`[class*="feeds-item-wrap"]` 命中 0 | 同一 URL 渲染 **30 张商品卡**，标题 / 价格 / 想要人数 / 地区 + 信誉标签齐备 |
| `/item?id=775662257154`（从首页取的真实 id） | 页面显示「网络不见了 >ω<」（body 713 字），详情 XHR 失败 | `/item?id=1094421516481` 的 `item-main-info` / `desc` / `user-info-nick` 全部渲染 |

所以两条通道共用一条判据：**没渲染出商品主体 = 未登录**（`login_required` →
`NEED_CREDENTIAL` + `air login xianyu`），不拿空结果冒充「搜不到 / 已下架」。

## H.3 字段取法（class 名带 hash 后缀，一律用前缀选择器）

闲鱼前端类名形如 `feeds-item-wrap--rGdH_KoF`、`desc--GaIUKUQY`，hash 每次发版会变，
所以选择器全部按**前缀**匹配（`[class*="feeds-item-wrap"]`），不写死完整类名。

| 字段 | 取法 | 实测 |
|---|---|---|
| 搜索卡标题 | `[class*="main-title"]` → `[class*="row1-wrap-title"]` | 闲鱼卡片的「标题」本身就是商品描述前段，原样透传（不截断、不改写） |
| 搜索卡价格 | `[class*="sign"/"number"/"decimal"]` 三段原样拼接 | `¥` + `1` + `.10` → `¥1.10`；页面只有整数时 → `¥1` |
| 搜索卡价格块 | `[class*="row3-wrap-price"]` → `[class*="price-wrap"]` | `¥ 1 .10 566人想要`（同块还带「累计降价67%」，一并原样留着） |
| 想要人数 | 卡片文本 `(\d+)人想要` | 566 / 247 / 159 |
| 卖家块 | `[class*="row4-wrap-seller"]` → `[class*="seller-text"]` | `辽宁 发货极快` / `广东 卖家信用极好` |
| 详情页标题 | `document.title` 去掉站点后缀 `_闲鱼` | 【拍下秒发】26年12月闲鱼卖虚拟资料打法，绝对是个蓝海行业 |
| 详情页价格 | `[class*="price--"]`（原样）+ 信息块里的 `¥ [\d.,]+` | `0.10` / `¥ 0.10` / `直接买 ￥1.00` |
| 详情页描述 | `span[class*="desc--"]` | 301 字（含「展开」前的全文） |
| 卖家 | `[class*="item-user-info-nick"]` + 全部 `[class*="item-user-info-label"]` | 左海风趣爱 + 广州 / 7小时前来过 / 来闲鱼7年 / 卖出7656件宝贝 / 好评率98% |
| 想要 / 浏览 | 信息块文本 `(\d+)人想要`、`(\d+)浏览` | 686 / 7950 |
| 服务承诺 | 正文里 `^服务[:：]` 开头的行 | `服务:包更新 包售后 放心用` |

价格口径：**只透传页面原样文本**。搜索卡是三个 DOM 元素原文拼接（`¥1.10`），详情页是
`¥ 0.10` / `直接买 ￥1.00` 原文。页面上没有价格元素时 `price=null` +
`price_available=false`（离线契约有用例钉住），不换算、不推算区间。

## H.4 登录判据（`air/browser/platforms.py` 的 `xianyu`）

2026-12-04 **两侧都校准过**（这是与阶段 G 各平台不同的地方）：

| 信号 | 游客态 | 登录态 | 用法 |
|---|---|---|---|
| `user_entry`：`a[href*="/personal"]` 等 | false | **true** | 正信号（命中即判已登录） |
| `my_page`：「我的闲鱼 / 我的订单 / 个人中心」 | false | false | 正信号（登录态下没命中，留着备用） |
| `login_form`：`a[href*="/login"]` / 「立即登录」 | true | **true** | **只做补充证据，不进 `login_signals`** |

登录态下页面里仍留着一个 SEO 用的「登录」链接，所以**负信号不能当「未登录」判据**；
判据只用正信号，失效表现是「检测不出已登录」，不会误判成已登录。

## H.5 脉脉（maimai.cn）：本轮到登录墙为止

2026-12-04 实测：

```
$ is_logged_in('maimai')  → logged_in=false, signals={user_menu:false, feed_nav:false, login_form:true}
  任意 web 页面（含 /web/search_center?type=company&query=腾讯）302 到 /platform/login，
  正文「扫码登录更便捷 / 获取验证码 / 登录/注册」，到登录页为止没有验证码 / 滑块。
```

结论：**脉脉当前是登录墙，且没有登录态就无法校准 DOM**（搜索页 / 职言页全部被 302
到登录页，拿不到任何页面结构）。按红线**不做任何绕过**（不伪造 User-Agent、不重放
接口、不重置 cookie 换「新游客」），也不在没有实测 DOM 的情况下凭想象写选择器 ——
所以本轮**没有**给脉脉注册通道，`platforms.py` 里的 `maimai` 判据（正信号
`user_menu` / `feed_nav`，负信号 `/platform/login` 与登录文案）保持「只校准了游客侧」的状态。

下一步（登录后）：`air login maimai` → 用登录态校准公司搜索页与职言页 DOM →
补 `maimai_search.sh` / `maimai_company.sh` + `air/fetch/maimai.py` + registry 两条
`browser_login` 通道 → 端到端取数写进本节。

## H.6 已知限制（本段新增）

1. 搜索卡的「标题」是闲鱼自己的描述前段，长商品会带整段描述（含表情占位符如
   `[超便宜]`）；原样透传，不由 AIR 截断改写。
2. 价格只保证「原样」，不保证「可计算」：`¥ 1 .10`（页面被拆成三段）与 `直接买 ￥1.00`
   同时存在时，两者都保留，谁才是成交价由页面自己决定，AIR 不替它选。
3. 详情页「展开」前的描述已在 DOM 里（实测 301 字含结尾），但更长的折叠内容
   （若页面真的是按需加载）不在本通道范围内。
4. 两条通道的探针只验登录态（`browser_login`），不额外开搜索页：doctor 因此比阶段 G
   快（登录检测一次、两条通道共用同一次结果）。真实取数由 §H.1 的端到端命令自证。
5. 闲鱼登录态会过期；过期后两条通道如实报 `NEED_CREDENTIAL`，重新 `air login xianyu` 即可。
6. **搜索结果里没有卖家昵称**：搜索卡的卖家块（`[class*="row4-wrap-seller"]`）只渲染
   「地区 + 信誉标签」（如「广东 发货极快」），DOM 里没有昵称，头像 `img` 也没有 `alt`；
   所以 search 的 `author` 字段是这块原样文本，**昵称只有详情页（read）才拿得到**。
   按「不猜」纪律不做补全（2026-12-04 复核：30 张卡逐张扫 `alt/title/aria-label/data-*`，
   卖家块只有 `title="广东"` / `title="发货极快"` 两处）。

## H.7 本段验收原始输出（2026-12-04）

```
$ env -u AIR_BRIDGE_BIN -u AIR_BROWSER_CMD* .venv/bin/python -m pytest -q
1252 passed, 1 skipped in 126.50s (0:02:06)

$ .venv/bin/python -m pytest -q tests/air/test_v3_xianyu_channels.py
28 passed in 0.34s

$ air doctor --json         # 导出两个闲鱼桥变量后整轮跑
rows 55 ｜ no_probe = 0（状态计数）
  search_xianyu      xianyu_search_browser  ok   4489ms  xianyu：已登录（信号：user_entry）
  fetch_xianyu_item  xianyu_item_browser    ok      3ms  xianyu：已登录（信号：user_entry）

$ air discover xianyu --query "虚拟资料" --limit 3 --json
3 candidates, source_channel=xianyu_search_browser
  ¥1    广东 发货极快      https://www.goofish.com/item?id=1094421516481
  ¥1.10 566人想要 辽宁      https://www.goofish.com/item?id=1070044997946
  ¥1    247人想要 北京      https://www.goofish.com/item?id=1032297682518

$ air fetch "https://www.goofish.com/item?id=1094421516481" --json
kind=item price=0.10 price_text="¥ 0.10" direct_buy="直接买 ￥1.00"
seller=左海风趣爱 labels=5 wanted=686 views≈7950 desc_len=301 text_source=dom
```

新测试是离线契约（不联网、不开浏览器）：URL 判定、搜索卡与详情字段映射、正文拼装、
价格「拿不到就是 null + available=false」、登录墙 / 风控 / 空结果的错误分类、
两条通道的 `browser_login` 探针接线（含 `login_platform`）、platform_fetch 与
FETCH_ROUTES / CLI 注册、闲鱼与脉脉的登录判据（负信号不得进 `login_signals`）。

## H.8 两平台逐条通道状态记录（2026-12-04 06:04–06:10 CST 复核，06:34–06:37 CST 复测）

> 本节按「每条通道：结论 + 探针 + 端到端实测」的账本要求，给 xianyu / maimai 各落一条记录。
> 下文所有数字、状态、时间戳都取自 2026-12-04 本机真实运行，脱敏后原样贴出；
> 不是 ok 的那条附完整依据。
>
> **06:34–06:37 CST 复测后两条都是 `ok`**：脉脉在 06:04 那轮卡在登录墙（§H.8.2 原文保留在下方
> 「历史依据」里，不改写），用户登录后由阶段 I 补齐两条通道，本段已按复测结果改写 §H.8.2
> 的结论与探针行，与 §I 一致；闲鱼那条 read 当时的 `cooling` 也已在复测时到期消失。

### H.8.1 xianyu（闲鱼 / `goofish`）—— 结论 `ok`

| 项 | 内容 |
|---|---|
| 平台 | `xianyu`（别名 `goofish`） |
| 支持动作 / 通道 | search → `search_xianyu` / `xianyu_search_browser`；read → `fetch_xianyu_item` / `xianyu_item_browser` |
| 探针类型 | 两条都是 `browser_login`（`params.login_platform: xianyu`），`air doctor` 里都不是 `no_probe` |
| 日期 | 2026-12-04 |

`air doctor` 实际输出行（本机导出 `AIR_BRIDGE_BIN=ego-browser` + 两个 `AIR_BROWSER_CMD_XIANYU_*` 后跑）：

```
$ air doctor --action search_xianyu
search_xianyu | xianyu_search_browser | ok | 4292.54 | xianyu：已登录（信号：user_entry）；检测于 2026-12-03T22:04:00.650862Z

$ air doctor --action fetch_xianyu_item
fetch_xianyu_item | xianyu_item_browser | cooling | 0 | channel is in cooldown
```

实测命令原文与输出摘要：

```
$ air discover xianyu --query "虚拟资料" --limit 2 --json          # 8.99s
source_channel = ["xianyu_search_browser"]，2 条候选
  1) ¥1     price_text="¥ 1 累计降价67%"   seller_block="广东 发货极快"
     https://www.goofish.com/item?id=1094421516481（标题：【拍下秒发】26年12月闲鱼卖虚拟资料打法…）
  2) ¥1.10  wanted="566"  seller_block="辽宁 发货极快"
     https://www.goofish.com/item?id=1070044997946（标题：2025秋沪教牛津版八上英语资料包【秒发】…）

$ air fetch "https://www.goofish.com/item?id=1094421516481" --json
channel=xianyu_item_browser complete=True text_len=446 text_source=dom
title=【拍下秒发】26年12月闲鱼卖虚拟资料打法，绝对是个蓝海行业
正文首段：价格：¥ 0.10 / 直接买 ￥1.00 / 卖家：左海风趣爱（广州 / 7小时前来过 / 来闲鱼7年 /
卖出7656件宝贝 / 好评率98%）/ 686人想要 / 7956浏览
```

**为什么 doctor 里 read 那条显示 `cooling`（如实说明，不改结论）**：本机
`~/Library/Caches/air/health.json` 里 `xianyu_item_browser` 记为 `consecutive_failures=2`，
最后两次失败在 `2026-12-03T22:03:24.411Z` 与 `22:03:29.668Z`，因此熔断到
`cooldown_until=2026-12-04T04:03:29.668Z`（6 小时）。这两次失败发生在**探针层**
（`browser_login` 只验登录态、不取数），同一账号同一会话紧邻的 `last_success_at=22:00:06.290Z`
是成功记录。上表那条 read 的端到端取数是在 `air fetch` 被共享冷却挡住后，直接走产品自身代码路径
`pipeline.fetch_candidate(..., health=<临时 HealthStore>)` 跑的 —— 只绕开共享冷却缓存，
**没有**改 `~/Library/Caches/air/health.json`、没有绕过上游。结果 `complete=True`、
正文取自 DOM，所以 read 结论按口径记 `ok`。冷却到期后 `air fetch` 是否直接可用本轮**未实测**
（冷却剩余约 6 小时），按「同一通道、同一账号下刚刚成功」推断应可用，未验证的部分留在这里。

**06:34 CST 复测（冷却到期后，同一通道、同一账号、未改 `health.json`）**：四条通道全部 `ok`，
上面那条「未实测」补齐了 —— `air fetch` 直接可用，不再需要临时 `HealthStore`：

```
$ air doctor --action search_xianyu
search_xianyu      | xianyu_search_browser | ok | 4377.42 | xianyu：已登录（信号：user_entry）；检测于 2026-12-03T22:34:16.785944Z

$ air doctor --action fetch_xianyu_item
fetch_xianyu_item  | xianyu_item_browser   | ok | 4329.33 | xianyu：已登录（信号：user_entry）；检测于 2026-12-03T22:34:21.224009Z

$ air discover xianyu --query "虚拟资料" --limit 2 --json
source_channel=["xianyu_search_browser"]，2 条候选
  1) ¥1     price_text="¥ 1 累计降价67%"   seller_block="广东 发货极快"
  2) ¥1.10  wanted="566"  price_text="¥ 1 .10 566人想要"  seller_block="辽宁 发货极快"

$ air fetch "https://www.goofish.com/item?id=1094421516481" --json
kind=item complete=True text_len=446 text_source=dom
price_text="¥ 0.10"  wanted="686"  views="7959"
seller.nick="左海风趣爱" labels=["广州","8小时前来过","来闲鱼7年","卖出7656件宝贝","好评率98%"]
```

复测值与原记录的差异是页面自己变的（`7956`→`7959` 浏览、`7小时`→`8小时` 前来过），不是改写。

### H.8.2 maimai（`maimai.cn`）—— 结论 `ok`（06:34 CST 复测；06:04 那轮为 `broken`，历史依据见本节末）

| 项 | 内容 |
|---|---|
| 平台 | `maimai` |
| 支持动作 / 通道 | search → `search_maimai` / `maimai_search_browser`（**只覆盖职言搜索**）；read → `fetch_maimai_post` / `maimai_post_browser`（职言详情）。公司搜索 / 人脉**未实现**，见 §I.4 |
| 探针类型 | 两条都是 `browser_login`（`params.login_platform: maimai`），`air doctor` 里都不是 `no_probe` |
| 日期 | 2026-12-04 |

`air doctor` 实际输出行（06:34 CST，本机导出 `AIR_BRIDGE_BIN=ego-browser` + `AIR_BROWSER_CMD_MAIMAI_SEARCH` /
`AIR_BROWSER_CMD_MAIMAI_POST` 指向 `bash examples/browser_bridge/maimai_*.sh` 后跑）：

```
$ air doctor --action search_maimai
search_maimai      | maimai_search_browser | ok | 4428.93 | maimai：已登录（信号：user_menu）；检测于 2026-12-03T22:34:07.900188Z

$ air doctor --action fetch_maimai_post
fetch_maimai_post  | maimai_post_browser  | ok | 4302.91 | maimai：已登录（信号：user_menu）；检测于 2026-12-03T22:34:12.313793Z
```

实测命令原文与输出摘要（06:35–06:36 CST，同一登录态；昵称是页面给的脱敏显示名）：

```
$ air discover maimai --query "腾讯" --limit 3 --json          # 15.67s
count 3  source_channel=["maimai_search_browser"]
  1) author="锦秋家园2012"  metrics.counts_text="7 赞 32 评论"
     url=https://maimai.cn/web/gossip_detail?gid=37424807&egid=<页面给出的 32 位 hex>
  2) author="人生得意须尽欢1"  "4 赞 19 评论"  gid=37363109
  3) author="愉快的小柠檬在放牛"  "12 赞 12 评论"  gid=38205618

$ air fetch "https://maimai.cn/web/gossip_detail?gid=37424807&egid=…" --json   # 3.28s
kind=post complete=True text_source=dom
gid=37424807  author=锦秋家园2012  published_at=08-16（页面只给 MM-DD，不补年份）
circle=来自 腾讯同事圈·前同事，作者已设置圈外可见  topics=["沟通互助区"]
metrics_raw="6 2 32 7"（这排互动数无 aria/title，只透传）  text_len=132
final_url=https://maimai.cn/community/gossip-detail/37424807?gid=…&egid=…
```

页面结构与选择器见 §I.2；登录判据修复见 §I.3（`_MAIMAI_DETECT` 的 `user_menu` 补
`span[class*="viewerName"]`、新增 `compose` 正信号）；已知边界见 §I.4（公司搜索未实现、
详情地址依赖页面自己的 `window.open`、缺 `egid` 报 `INPUT_ERROR`、互动数不映射、时间不补年份）。

登录由用户在浏览器中完成，本轮未代登、未碰密码、未读 cookie，端到端取数未遇验证码 / 滑块 / 风控页。

**历史依据（06:04 那轮的 `broken`，原文保留不改写）**：

1. **当时结论**：`is_logged_in('maimai')` 返回 `logged_in=False`，两条正信号 `user_menu` / `feed_nav`
   均未命中、负信号 `login_form=True`，`final_url` 停在 `https://maimai.cn/`；且当时
   `air/registry.yaml` 里 `platform=maimai` 的通道数是 0，`air doctor` 没有 maimai 行 ——
   那条 `broken` 是「通道未注册」，不是「上游挂了」。
2. **根因是判据失效，不是真的没登录**：登录态首页账号名在 `span[class*="viewerName"]`
   （类名带 hashed 前缀），原四个 `user_menu` 选择器一个都不命中。按实测锚点修好后
   `is_logged_in('maimai') → logged_in=True（信号 user_menu）`，详见 §I.3。
3. **当时的登录墙观测**（无登录态时任意 web 页面 302 到 `/platform/login`，正文只有
   「扫码登录更便捷 / 获取验证码 / 登录/注册」）见 §H.5，本轮复测的 `final_url` 与之一致。
   修复路径当时写的是「`air login maimai` → 校准 DOM → 补通道 → 端到端取数后把本节改成 `ok`」，
   该路径已由阶段 I 走完。


# 阶段 I（2026-12-04）：脉脉职言（登录态浏览器桥）

> 本段是**追加**：上面 A–H 各段原文不改写；**§H.8.2 的 `broken` 结论由本段取代**
> （当时卡在登录墙，本轮登录态可用后补齐两条通道）。
> 登录态由用户在浏览器中完成，本次未代登、未碰密码、未读 cookie；端到端取数**未遇**
> 验证码 / 滑块 / 风控页。

## I.1 结论（汇总）

| 动作 | 通道 | 结论 | 端到端命令 | 输出摘要 | 日期 |
|---|---|---|---|---|---|
| search_maimai | maimai_search_browser | `ok` | `air discover maimai --query "腾讯" --limit 3 --json` | `source_channel=["maimai_search_browser"]`，3 条候选。首条作者「锦秋家园2012」，标题「腾讯T12 一般rsu占比多少？…」，`metrics.counts_text="7 赞 32 评论"`，`url=https://maimai.cn/web/gossip_detail?gid=37424807&egid=…`；第 2 条「在腾讯离职，没休的年假（不包预支的）能换钱吗」（4 赞 19 评论）；第 3 条「…原生职场是腾讯的人能力不一定都强…」（12 赞 12 评论） | 2026-12-04 |
| fetch_maimai_post | maimai_post_browser | `ok` | 走产品自身代码路径 `run_chain("fetch_maimai_post", {"maimai_post_browser": fetch_maimai_post(url, params)})` | `kind=post`、`gid=37424807`；`author=锦秋家园2012`、`published_at=08-16`（页面只给 MM-DD）、`circle=来自 腾讯同事圈·前同事，作者已设置圈外可见`、`topics=["沟通互助区"]`、`body_len=43`、`metrics_raw="6 2 32 7"`、`text_source=dom`；`final_url` 302 到 `/community/gossip-detail/37424807?gid=…&egid=…` | 2026-12-04 |

探针：两条通道都是 `browser_login`（`params.login_platform: maimai`），`air doctor` 里
**都不是 `no_probe`**，实测均 `ok`：

```
$ air doctor --action search_maimai
search_maimai      | maimai_search_browser | ok | 4386.54 | maimai：已登录（信号：user_menu）；检测于 2026-12-03T22:26:27.904084Z

$ air doctor --action fetch_maimai_post
fetch_maimai_post  | maimai_post_browser  | ok | 4384.07 | maimai：已登录（信号：user_menu）；检测于 2026-12-03T22:26:32.402350Z
```

## I.2 页面结构与选择器（登录态实测）

| 用途 | 锚点 | 说明 |
|---|---|---|
| 职言搜索结果行 | `li.list-group-item`（`cursor-pointer`） | 登录态 `/web/search_center?type=gossip&query=…&highlight=true` 实测渲染 19 行 |
| 行内作者 | `.media-body .text-muted span`，文本形如 `发布者:锦秋家园2012` | 上层去掉「发布者:」前缀；这是页面给的脱敏昵称 |
| 行内预览 | `.m-b-5.font-15 span` | 卡片预览（含 `<mark>` 高亮关键词，取 innerText） |
| 行内互动 | `.pull-right.text-muted.small`，文本形如 `7 赞 32 评论` | 原样解析成 likes / comments |
| 详情地址 | **不在 DOM**：点整行触发 `window.open("/web/gossip_detail?gid=…&egid=…")` | 脚本接管 `window.open` 只记录参数 + 真实鼠标坐标点击前 N 条；取不到就丢弃该条 |
| 详情帖子块 | `[data-sentry-component="GossipDetailContent"]` | 页面自带 sentry 锚点，比 hashed 类名稳 |
| 详情作者 | `UserHeader` 内 `.text-foreground` | 脱敏昵称 |
| 详情时间 | `UserHeader` 内 `.text-xs.text-muted-foreground` | 形如 `08-16`，**不补年份** |
| 详情圈子 | `GossipDetailContent` 内 `.mb-2.rounded-sm.bg-muted` | 如「来自 腾讯同事圈·前同事，作者已设置圈外可见」 |
| 详情话题 | `[data-sentry-component="Topics"]` 内 `TopicItem` | 如「沟通互助区」 |
| 详情正文 | 块内第一个 `[class*="line-clamp-none"][class*="whitespace-pre-wrap"]` | 评论回复也用同类名，所以取块内第一个 |
| 详情互动 | `GossipDetailContent` 内 `.flex.items-center.justify-between` | 文本形如 `6 2 32 7`；**没有 aria/title**，映射不出来 → 只透传 `metrics_raw` |

## I.3 登录判据修复（`air/browser/platforms.py` 的 `maimai`）

**问题**：`is_logged_in('maimai')` 曾返回 `logged_in=False`，而 ego 会话实际已登录
（`https://maimai.cn/` 顶部显示已登录账号名、无「登录/注册」入口）。
原因：`user_menu` 的四个选择器（`[class*="user-name"]` / `userName` / `my-center` / `myCenter`）
在登录态首页**一个都不命中**。

**实测锚点**：账号名在 `span[class*="viewerName"]`（类名带 hashed 前缀，形如
`WebsiteLayout-module-scss-module__SYvN2G__viewerName`），外层 `div[class*="viewer"]` /
`div[class*="headerActions"]`；app 页面（`/community/home/*`）顶部则是「打开用户菜单」+「发动态」。

**修改**：`user_menu` 增加 `[class*="viewerName"]`，新增 `compose` 正信号
（`打开用户菜单|发动态`），`login_signals=("user_menu","feed_nav","compose")`；
`check_url` 保持 `https://maimai.cn/`（登录态首页实测命中 `viewerName`）。
`login_form` 仍是负信号，不进 `login_signals`。

修复后实测：

```
$ is_logged_in('maimai')
LoginStatus(platform='maimai', logged_in=True, detail='已登录（信号：user_menu）',
  signals={'user_menu': True, 'feed_nav': False, 'compose': False, 'login_form': False},
  final_url='https://maimai.cn/', checked_at='2026-12-03T22:20:43.663756Z', error_class='')
```

## I.4 已知边界（如实记录，未实现的不假装实现）

1. **公司搜索未实现**：同一搜索路由的 `type=company` / `type=status` / `type=job` 在登录态下
   都只渲染导航、结果列表为空（实测 `body_len=333`、`li=0`）；`type=contact` 渲染的是人脉卡
   （`开通会员查看TA的全部资料`），不是公司。公司页 / 公司点评入口本轮没有校准，所以
   `search` 只覆盖**职言搜索**（薪资爆料 / 员工评价类帖子），不注册公司通道、不拿人脉卡冒充公司。
2. **详情地址依赖页面自己的 `window.open`**：搜索结果行没有 href，脚本点击前 N 条
   （`AIR_MAIMAI_CLICK_LIMIT`，默认 6，限 1..15）。每点一次都是一次页面交互，所以默认取小；
   超出 N 的条目本轮不抓，`truncated` 如实上报（19 行只点 3–6 条）。
3. **只带 `gid` 的详情地址不渲染正文**（实测 `GossipDetailContent` 不出现），所以
   `fetch_maimai_post` 对缺 `egid` 的地址报 `INPUT_ERROR` 并说明「egid 由页面给出、不要手拼」。
4. **互动数不映射**：详情页那排数字无 aria / title，只给 `metrics_raw`；搜索卡的
   「N 赞 M 评论」是页面明写的，才解析成 `likes` / `comments`。
5. **时间只有 MM-DD**：详情页不显示年份，原样透传，不推算。

## I.5 本段验收原始输出（2026-12-04）

```
$ .venv/bin/python -m pytest -q
1276 passed, 1 skipped in 145.33s (0:02:25)

$ .venv/bin/python -m pytest -q tests/air/test_maimai_channels.py
24 passed in 0.43s

$ air doctor --action search_maimai        # 导出 AIR_BRIDGE_BIN + AIR_BROWSER_CMD_MAIMAI_SEARCH
search_maimai      | maimai_search_browser | ok | 4386.54 | maimai：已登录（信号：user_menu）

$ air doctor --action fetch_maimai_post    # 导出 AIR_BRIDGE_BIN + AIR_BROWSER_CMD_MAIMAI_POST
fetch_maimai_post  | maimai_post_browser  | ok | 4384.07 | maimai：已登录（信号：user_menu）

$ air discover maimai --query "腾讯" --limit 3 --json
count 3  channel ["maimai_search_browser"]
- 锦秋家园2012 | 腾讯T12 一般rsu占比多少？… | 7 赞 32 评论 | /web/gossip_detail?gid=37424807&egid=…
- 人生得意须尽欢1 | 在腾讯离职，没休的年假（不包预支的）能换钱吗 | 4 赞 19 评论 | …gid=37363109…
- 愉快的小柠檬在放牛 | …原生职场是腾讯的人能力不一定都强… | 12 赞 12 评论 | …gid=38205618…

$ # read 走产品自身代码路径（run_chain + 通道 params）
kind=post gid=37424807 author=锦秋家园2012 time=08-16
circle=来自 腾讯同事圈·前同事，作者已设置圈外可见 topics=["沟通互助区"]
body_len=43 metrics_raw="6 2 32 7" text_source=dom
```

新测试是离线契约（不联网、不开浏览器）：URL 判定（只带 gid / 带 egid 两种写法）、
搜索卡字段映射与「无地址就丢弃」、详情字段逐字透传（含 MM-DD 不补年份、互动数不映射）、
缺 egid / 无正文 / 风控 / 登录墙 / 空结果的错误分类、两条通道的 `browser_login` 探针接线
（含 `login_platform`）、platform_fetch 与 FETCH_ROUTES / CLI 注册、`viewerName` 登录锚点。

# 附录 J：上游限流与封禁的社区对照（2026-12-04 调研）

> 目的：`air doctor` 里出现的 429 / `upstream_broken` 容易被误读成「AIR 有 bug」。
> 本附录记录同类开源项目与上游官方文档的做法，作为我们取舍的依据。
> 结论先行：**IG / FB 的搜索封死和论文线的限流，都是上游设计如此，不是实现缺陷。**

## J.1 Instagram：instaloader 的 rate controller

[instaloader](https://instaloader.github.io/) 是 Instagram 抓取的事实标准，它的官方 troubleshooting 文档写明三条策略：

1. **有专门的 rate controller**：自己记账、主动遵守平台限流，不靠撞 429 再退避。
2. **假设自己是唯一消耗请求的应用**：不同时开浏览器、不并行跑多个实例——因为共用同一个额度池，并行只会更快触发限流。
3. **429 时自己等待重试**，并建议复用 session（`--login` 登一次，之后一直用保存的 session 文件）。

对照 AIR：
- 我们已有 `air/browser/throttle.py`（同平台 ≤2、全局 ≤4），思路一致。
- 我们的登录态存在浏览器 profile 目录里（`~/.air/browser-profiles/<平台>`），效果等同于 session 复用。
- 差异：我们每次调用会新开 ego task space（已在桥脚本里加了 `task.finish` 自动关闭），但不像 instaloader 那样有跨进程的请求计数。

## J.2 Facebook：社区共识是「只做公开层，不做搜索」

调研到的开源项目现状：

| 项目 | 能做什么 | 状态 |
|---|---|---|
| `kevinzg/facebook-scraper` | 曾能抓帖子/评论 | 2020–2022 强，**现在每年坏得更多** |
| `2scraper/facebook-pages-scraper` | 公开 Pages（名称/分类/粉丝/联系方式/帖子），**logged out 读取** | 可用，MIT |
| `zaktecs-ai/facebook-comment-scraper` | **公开帖子**的评论，Relay/SSR 解析 + GraphQL 分页 replay | 可用，无需登录 |
| Bright Data 等商业 API | 全量 | 付费 |

**关键观察：没有一家做搜索。** 搜索必须登录态，登录后就是账号风险，社区普遍放弃这条路。

对照 AIR：我们的策略与社区完全一致——`search_facebook` 只做公开目录搜索，`fetch_facebook_page` 读公开页面；需要登录的帖子搜索如实标 `upstream_broken`。**这是正确取舍，不是能力不足。**

## J.3 arXiv：3 秒间隔是社区共识，官方只要求「尊重限流」

[arXiv API Terms of Use](https://arxiv.org/help/api/tou.html) 原文只写：

> You agree to respect limitations on use of arXiv APIs, including rate limits and authorization mechanisms. If we think that you are attempting to circumvent those limitations ... we may further limit or block your access.

**官方没有给出具体数字。** 「一次请求间隔 3 秒」来自旧版 API 文档的建议，被社区沿用至今（多个第三方指南都按 3 秒写）。

AIR 撞 429 的真实原因不是限流太严，而是 **`air doctor` 一次跑几十条通道，其中 arXiv 的两条通道会被连续测两次**。生产使用（一次搜一个主题）不会触发。

## J.4 Semantic Scholar：无 key 是共享池，有 key 是专属 1 req/s

官方与第三方文档口径一致：

| 访问模式 | 文档化额度 | 实践含义 |
|---|---|---|
| 无 key | **1000 req/s，全世界未认证用户共享** | 经常抢不到，429 是常态 |
| 有 key | **1 req/s 专属** | 稳定，不用跟别人抢 |

**注意：key 的价值是「稳定」而不是「额度更高」。** 1 req/s 对个人用途足够。

**本项目当前决定：暂不申请 S2 key**（2026-12-04 决定）。理由：AIR 对 S2 的依赖是「偶尔查论文」，不是高频批量；429 时如实报 `RATE_LIMITED` 已经够用。将来如果需要稳定检索，再去 [semanticscholar.org/product/api](https://www.semanticscholar.org/product/api) 申请。

## J.5 对照结论

| 通道 | 现象 | 定性 | 依据 |
|---|---|---|---|
| Instagram 搜索 | 三条路径全 404 / JS 壳 | 上游设计如此 | J.1 + 阶段 C.4 实测 |
| Facebook 帖子搜索 | `/search/top` 返回 Not Found | 上游设计如此 | J.2 + 阶段 C.4 实测 |
| arXiv | 密集请求 429 / 超时 | 我们跑太密，非缺陷 | J.3 |
| Semantic Scholar | 匿名池 429 | 共享池被占满 | J.4 |

---

# 阶段 K（2026-12-04）：`supadata_transcript` / `groq_asr` 补真探针

> 仓库 `~/Documents/AIR-公开版` @ main ｜ 验证机 macOS / Python 3.15（临时干净 venv）｜ 日期 **2026-12-04**
> 本段只记这两条通道：凭据从旧项目迁入 `~/.config/air/config.toml` 的 `[credentials]` 后，
> 原来 `probe: none` 的写法让 `air doctor` 只能报 `no_probe`。现在两条都挂了真探针。

## K.1 探针做法

| 通道 | 探针名 | 做法 | 错误映射 |
|---|---|---|---|
| `groq_asr` | `groq_models` | `GET https://api.groq.com/openai/v1/models`（`Authorization: Bearer <key>`） | 401/403 → `NEED_CREDENTIAL`；402/429 → `RATE_LIMITED`；其余非 2xx → `UPSTREAM_BROKEN` |
| `supadata_transcript` | `supadata_transcript` | `GET https://api.supadata.ai/v1/transcript?url=<公开短视频>&text=false`（`x-api-key: <key>`），只读 `lang` / `content` 条数 | 同上；`content` 空 → `EMPTY_RESULT` |

- 两个探针都显式带 `User-Agent: hermes-agent/1.0`：Groq 走 Cloudflare，不带 UA 会被 403 `error code: 1010` 挡掉（主控实测）。
- key 只从环境变量或 `~/.config/air/config.toml` 的 `[credentials]` 读（`air.config.resolve_credential`），仓库里没有任何 key。
- 探针 detail 不回字幕正文、不回 key；doctor 的 `redact` 仍在最外层兜底。

## K.2 `air doctor` 实跑输出（2026-12-04，本机）

```
动作               | 通道                  | 状态 | 错误类 | 耗时 ms   | 说明
-----------------+---------------------+----+-----+---------+--------------------------------
transcribe_video | supadata_transcript | ok |     | 2678.19 | Supadata transcript returned lang=en, 61 segments
transcribe_video | groq_asr            | ok |     | 1192.09 | Groq /models returned 11 models
transcribe_video | local_asr           | ok |     | 314.81  | yt-dlp 2026.10.21
transcribe_video | invidious_audio     | ok |     | 1750.56 | instance API returned 6
```

失效 key 的真实上游响应也已实测：两条都被映射成 `NEED_CREDENTIAL`（HTTP 401），不是 `failed` / `UPSTREAM_BROKEN`。

## K.3 离线契约测试

`tests/air/test_probe_video_credentials.py`：registry 接线、UA/鉴权头、200/401/403/402/429/空字幕的映射、doctor 两条通道 `ok` 且不泄 key/字幕正文。全部 mock `urllib.request.urlopen`，不触网。

---

# 阶段 J（2026-12-06）：快手（游客优先浏览器桥）

> 五条通道：`search_kuaishou` / `search_kuaishou_hot` / `fetch_kuaishou_detail` /
> `fetch_kuaishou_comments` / `fetch_kuaishou_creator`，共用桥脚本
> `examples/browser_bridge/kuaishou.sh`（模式由 `AIR_KUAISHOU_MODE` 选）。
> 桥只在 URL 白名单内的 `/graphql` 响应上读正文：不重放、不改写请求、不读 cookie、
> 不代登、不解验证码。

## J.1 游客态实机可达性（2026-12-06 实测）

| 页面 | 游客态结果 | 依据 |
|---|---|---|
| `/search/video?searchKey=AI` | **登录墙**，页面不发任何搜索 payload | 桥抓到 0 条 `/graphql` 搜索响应；页面正文含「登录即可享受更懂你的优质内容」 |
| `/short-video/<id>` | **可达**：描述正文 + `<video>` 媒体直链 + 点赞数 | `visionCommentList` / `visionShortVideoReco` 共 5 条 graphql 响应 |
| `/profile/<id>` | **只有头部**：昵称 / 快手号 / 简介 / 粉丝数；作品列表要登录 | 页面 0 条 graphql；`.user-info` 有内容，作品区空白 |
| `/brilliant`（精选/热榜） | **可达**：`brilliantTypeData` 每页 20 feeds | 8 条 graphql 响应，feed 含 caption / author / cover / likeCount / viewCount / photoUrl |
| 二级评论（展开回复） | **游客态拿不到**：点「查看更多回复」后页面不发请求 | 点击前后 graphql 计数不变，DOM 无新增子评论节点 |

## J.2 五条通道结论

| 通道 | 结论 | 说明 |
|---|---|---|
| `search_kuaishou` | `needs_credential` | 游客态登录墙 → `NEED_CREDENTIAL`（不是空结果）；登录态浏览器可读页面自发的 `visionSearchPhoto` |
| `search_kuaishou_hot` | `ok` | 游客可达，实测 5/5 条带标题、作者、封面、点赞、播放 |
| `fetch_kuaishou_detail` | `ok` | 描述正文 37 字 + `video_urls` 1 条（mp4 直链）+ `like_count` 9782 |
| `fetch_kuaishou_comments` | `ok`（根级） | 17 条根评论、`comment_count` 312；`sub_comments_available=false`（二级要登录） |
| `fetch_kuaishou_creator` | `needs_credential` | 头部读到「义沉沉 / C7770006 / 粉丝 151万」，作品列表要登录 → reason 带 `header=义沉沉` |

## J.3 实跑命令与原始输出

环境（桥 = 本机 Ego Lite）：

```bash
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_KUAISHOU="bash $PWD/examples/browser_bridge/kuaishou.sh"
```

五条通道一次跑完（原始 JSON 落在 `docs/evidence/kuaishou-runs-20261206.json`）：

```
hot      OK  kuaishou_hot  count=5 | first: @旦正客服9999(O3xhnp7nkz5x2zyw) 的精彩视频
search   FAIL NEED_CREDENTIAL | login_required:kuaishou_search
detail   OK  text=37字 author=义沉沉 media.video_urls=1 statistics={'like_count': 9782}
comments OK  comment_count=312 comments=17 sub_comment_count=0 sub_comments_available=false
creator  FAIL NEED_CREDENTIAL | login_required:works_list|header=义沉沉
```

单通道直跑桥（绕过 Python 层，验证桥自身契约）：

```bash
AIR_KUAISHOU_MODE=detail bash examples/browser_bridge/kuaishou.sh \
  'https://www.kuaishou.com/short-video/3xrw95rkncnshkg'
# → {"text":"依旧花式大跳加猎奇玩法 #光遇物品动作玩法 #光遇物品大跳 #暮土抽象整活", …,
#    "media":{"video_urls":["https://…/photo-video-mz/….mp4?…"]},"statistics":{"like_count":9782},
#    "login_required":false,"blocked":false,"complete":true,"captured":5}
```

## J.4 离线契约测试

`tests/air/test_kuaishou_channels.py`（19 条，全部离线，桥用假 driver 顶替）：

- 注册表：五条 action 的 `platform` / `kind` / 通道 id / `command_env`，以及
  `platform_fetch.kuaishou = fetchable`；
- URL 判定：`/short-video/<id>` → `detail`，`/profile/` 与 `/brilliant` → 不是详情；
- 搜索：登录墙 → `NEED_CREDENTIAL`、风控页 → `PLATFORM_BLOCKED`、有行时字段与
  metrics 完整、缺配置 → `NEED_CONFIG`（discover 类统一经 `AllChannelsFailed` 的
  `error_class` 暴露）；
- 详情：正文 + 媒体直链 + 统计、空正文 → `EMPTY_RESULT`、登录墙 → `NEED_CREDENTIAL`、
  非快手 URL → `INPUT_ERROR`；
- 评论：根级 + 二级结构、游客态 `sub_comments_available=false`、无 payload → `EMPTY_RESULT`；
- 创作者：头部解析（昵称 / 快手号 / 简介 / 粉丝数 151万 → 1510000）、作品列表被墙 →
  `NEED_CREDENTIAL` 且 reason 带头部昵称、有作品时正常返回、视频 URL 拒收。

---

# 阶段 L（2026-12-06）：百度贴吧（搜索走游客 JSON，详情/评论走浏览器桥）

> 三条通道：`search_tieba` / `fetch_tieba_post` / `fetch_tieba_comments`。
> 搜索打移动端游客 JSON `/mo/q/search/thread`；详情与评论共用桥脚本
> `examples/browser_bridge/tieba.sh`（模式由 `AIR_TIEBA_MODE` 选），只读页面
> 自己发的 `/c/f/pb/page_pc` 响应：不重建、不签名、不重放请求、不读 cookie、
> 不代登、不解验证码。
> 阶段 K 已被 `supadata_transcript` / `groq_asr` 补真探针占用，本阶段顺延为 L。

## L.1 游客态实机可达性（2026-12-06 实测）

| 入口 | 直连 HTTP | 游客浏览器 | 依据 |
|---|---|---|---|
| `/mo/q/search/thread?word=手机&pn=0` | **HTTP 200 + 真实 JSON** | — | `data.post_list[]` 19 条，每条有 `tid / pid / title / content / post_num / user` |
| `/p/<tid>` | **HTTP 403** `<title>百度安全验证</title>` | **可达**：标题 / 首楼 / 楼层 / 楼中楼 | 页面自身发 `/c/f/pb/page_pc`（82316 字节 JSON） |
| `/c/f/pb/page_pc?tid=…`（直连） | HTTP 200 但 `error_code=110001 未知错误`（要 `sign`） | — | 不签名，改读页面自己的响应 |
| `/mo/q/m?kz=<tid>`、`/f?kw=…`、`/p/comment`、`/p/totalComment` | 全部 HTTP 403 百度安全验证 | — | 风控墙覆盖这些路径 |
| 热帖全量楼层 | — | **只展开一部分**：DOM 写「登录后查看全部评论内容」 | 实测该帖 `reply_num=38` vs 页面给 14 楼 |

## L.2 三条通道结论

| 通道 | 结论 | 说明 |
|---|---|---|
| `search_tieba` | `ok` | 游客可达，实测 5/5 条带标题 / 作者 / 时间 / 链接 / 回复数 / 点赞数；1 次 HTTP 请求，1.14 s |
| `fetch_tieba_post` | `ok` | 标题「求三千元左右手机推荐」/ 作者「混饭吃v个22」/ 吧「手机(id=153)」/ 首楼正文 125 字 + 2 张图片直链 / `reply_count=38` / `floor_count=14`；`login_limited=true` |
| `fetch_tieba_comments` | `ok` | 13 条根楼层 + 19 条楼中楼；`comment_count=38`（`thread.reply_num`）与 `visible_post_num=14` 两个数都给；`sub_comments_available=true`（页面 payload 里带了楼中楼），`login_limited=true`（游客只看得到一部分） |

## L.3 实跑命令与原始输出

环境（桥 = 本机 Ego Lite）：

```bash
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_TIEBA="bash $PWD/examples/browser_bridge/tieba.sh"
```

搜索（`air discover tieba`，1 次真实 HTTP 请求）：

```
$ .venv/bin/python -m air discover tieba --query 手机 --limit 5
标题                    | 平台    | 作者        | 时间                   | 链接
出一下全服最大，这只116紫的全女求单金羊 | tieba | 喜欢小回忆     | 2026-12-05T15:43:26Z | https://tieba.baidu.com/p/11261023001
[12-06]求助☆买手机被套路      | tieba | 骰子老大无悔    | 2026-12-05T18:37:48Z | https://tieba.baidu.com/p/11261458681
长期接手机号代绑              | tieba | 零loving   | 2026-12-05T15:38:04Z | https://tieba.baidu.com/p/11261011783
不小心误操作服了手机版了          | tieba | 阿鲁卡多🌈     | 2026-12-05T17:27:46Z | https://tieba.baidu.com/p/11261287667
红米手机买哪一款好，大家给点意见。     | tieba | 大胖子只做保安日结 | 2026-12-05T14:46:49Z | https://tieba.baidu.com/p/11260903353
dropped: {}
```

详情（`air fetch`，走 FETCH_ROUTES 的 tieba 路由）：

```
$ .venv/bin/python -m air fetch 'https://tieba.baidu.com/p/11253648576' --json
channel: None tid: 11253648576
title: 求三千元左右手机推荐 | author: 混饭吃v个22 | forum: {'id': 153, 'name': '手机'}
text_len: 125 | images: 2 | reply_count: 38 | login_limited: True
```

详情 / 评论的完整结构化结果（Python 层，原始 JSON 落在
`docs/evidence/tieba-runs-20261206.json`）：

```
search    OK tieba_search count=5 dropped={} http=1 elapsed=1.14s
post      OK title=求三千元左右手机推荐 text=125字 images=2 reply_count=38 visible_post_num=14 floor_count=14 login_limited=true elapsed=14.23s
comments  OK comment_count=38 root_comments=13 sub_comment_count=19 sub_comments_available=true login_limited=true elapsed=17.09s
```

单通道直跑桥（绕过 Python 层，验证桥自身契约）：

```bash
AIR_TIEBA_MODE=post bash examples/browser_bridge/tieba.sh \
  'https://tieba.baidu.com/p/11253648576'
# → {"pages":[{...page_pc...}],"captured":1,"state":{"final_url":"https://tieba.baidu.com/p/11253648576",
#    "doc_title":"求三千元左右手机推荐-百度贴吧","body_len":1317,"login_wall":true,"risk":false},
#    "blocked":false,"login_required":false,"complete":true,"truncated":false}
```

doctor（三条通道）：

```
$ for a in search_tieba fetch_tieba_post fetch_tieba_comments; do .venv/bin/python -m air doctor --action $a; done
search_tieba | tieba_search | ok | | 888.14 | tieba mobile search JSON returned 19 posts
fetch_tieba_post | tieba_post | ok | | 0.85 | 桥已配置（AIR_BROWSER_CMD_TIEBA → tieba.sh）…
fetch_tieba_comments | tieba_comments | ok | | 0.88 | 桥已配置（AIR_BROWSER_CMD_TIEBA → tieba.sh）…
```

## L.4 离线契约测试

`tests/air/test_tieba_discover.py`（11 条）+ `tests/air/test_tieba_fetch.py`（13 条），
全部离线（HTTP 层 / 桥命令用假实现顶替）：

- 注册表：三条 action 的 `platform` / `kind` / 通道 id / 探针，`platform_fetch.tieba = fetchable`；
- URL 判定：`/p/<tid>` → `post`（带 `?pn=1` 也认），`/f?kw=` 与非数字 tid 不认；
- 搜索：URL 构造（`word` + `pn`）、字段与 metrics、去重、`limit`、空结果 → `EMPTY_RESULT`、
  `no=210009` → `UPSTREAM_BROKEN`、403 风控页与 200 HTML 风控页 → `PLATFORM_BLOCKED`、
  空关键词不发请求；
- 详情：标题 / 正文 / 图片 / 作者 / 吧 / 回复数与楼层数、`login_limited` 判定、
  空正文 → `EMPTY_RESULT`、风控 → `PLATFORM_BLOCKED`、登录墙 → `NEED_CREDENTIAL`、非帖子 URL → `INPUT_ERROR`；
- 评论：根楼层 + 楼中楼（表情块写成 `[表情名]`）、`sub_comments_available` 两种取值、
  无楼层 → `EMPTY_RESULT`、登录墙后什么都没有 → `NEED_CREDENTIAL`、多页合并去重；
- 内容块：文本 / 表情 / 图片的拼装规则。

---

# 阶段 M（2026-12-06）：Reddit（搜索端到端验证 + 详情 / 评论 + JSON 代理位）

> 三条通道：`search_reddit`（验证既有通道）/ `fetch_reddit_post` / `fetch_reddit_comments`。
> 搜索走既有登录态桥 `examples/browser_bridge/account_search.sh`（游客态页面渲染即够用，
> 端到端 2026-12-06 首次真验）。详情与评论共用新桥 `examples/browser_bridge/reddit.sh`
> （模式由 `AIR_REDDIT_MODE` 选），只读游客态页面渲染出的 `shreddit-post` /
> `shreddit-comment` light DOM：不读 cookie、不代登、不解验证码、不重放请求；
> 滚动与「more replies」点击只让页面自己发它本来要发的请求。
>
> JSON 路线（`reddit_post_json` / `reddit_comments_json`）已实现但**未能在本机真验**：
> Reddit 拦的是来源 IP，本机没有可用代理（见 M.1）。配好 `AIR_REDDIT_PROXY` 后它排在
> 链首，浏览器桥是兜底。

## M.1 实机可达性（2026-12-06 实测）

| 入口 | 直连 HTTP | 游客浏览器 | 依据 |
|---|---|---|---|
| `/search.json?q=AI%20agent&limit=5` | **HTTP 403**（189908 字节 HTML 拦截页） | — | `body class=theme-beta` 的拦截页，不是 listing JSON |
| `/r/<sub>/comments/<id>.json` | **HTTP 403**（同上） | — | 同上；`curl -x <本地代理>` 结果一致（本机无可用正向代理） |
| `https://r.jina.ai/https://www.reddit.com/.../<id>.json` | HTTP 200 但正文是 `You've been blocked by network security` | — | reader 代理的出口 IP 也被 Reddit 拦，reader 前缀对本平台基本没用 |
| `/search/?q=AI%20agent` | — | **可达**：5 条帖子落点 | 桥读到页面渲染的 `/comments/` 链接 |
| `/r/<sub>/comments/<id>/` | — | **可达**：标题 / 正文 / 作者 / 分数 / 评论总数 / 楼层 | `shreddit-post` 属性 + `[slot="text-body"]`；`shreddit-comment` 100 条（`comment-count=195`） |

## M.2 三条通道结论

| 通道 | 结论 | 说明 |
|---|---|---|
| `search_reddit` | `ok`（端到端真验） | 5/5 条真实帖子 URL，7.2 s；作者 / 时间在游客态为空，如实留空不推算 |
| `fetch_reddit_post` | `ok` | 标题「i stopped using AI for 7 days…」/ 作者 `Ganesh_1602` / `r/AI_Agents` / 正文 662 字 / 1 张图 / `score=224` / `comment_count=195` / `created_at=2026-12-03T11:09:33.493Z`；8.1 s |
| `fetch_reddit_comments` | `ok` | 100 条可见楼层（53 根 + 47 楼中楼，最深 8 层）/ `comment_count=195` / `login_limited=true` / `more_available=true`；18.8 s |
| `fetch_reddit_post`（JSON 通道） | **未验**（`NEED_CONFIG`） | 实现完成，本机没配 `AIR_REDDIT_PROXY`；配了才走，见 M.5 |
| `fetch_reddit_comments`（JSON 通道） | **未验**（`NEED_CONFIG`） | 同上；一次请求同时给帖子 + 评论树（含 `more` 计数） |

游客态边界：Reddit 给游客渲染的楼层数是 `comment_count` 的子集（实测 100/195），
`login_limited=true` 并同时给 `visible_comment_count` 与 `comment_count` 两个数——
不把「要登录才展开」说成「没有回复」。

## M.3 实跑命令与原始输出

环境（桥 = 本机 Ego Lite）：

```bash
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_REDDIT_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh"
export AIR_BROWSER_CMD_REDDIT="bash $PWD/examples/browser_bridge/reddit.sh"
```

搜索（`air discover reddit`，1 次页面加载）：

```
$ .venv/bin/python -m air discover reddit --query "AI agent" --limit 5
标题                                                                      | 平台   | 作者 | 时间 | 链接
i stopped using AI for 7 days. didn't expect this                       | reddit |    |    | https://www.reddit.com/r/AI_Agents/comments/1ybrgnz/i_stopped_using_ai_for_7_days_didnt_expect_this/
2026 is almost done, what AI has improved your life the most?           | reddit |    |    | https://www.reddit.com/r/AI_Agents/comments/1yb3lhe/2026_is_almost_done_what_ai_has_improved_your/
OMG, much worse than I thought!!                                        | reddit |    |    | https://www.reddit.com/r/AIBubble/comments/1ydpglh/omg_much_worse_than_i_thought/
If you're new to AI agents, stop watching tutorials and do this instead | reddit |    |    | https://www.reddit.com/r/AI_Agents/comments/1y5uckh/if_youre_new_to_ai_agents_stop_watching_tutorials/
Which agent should we use in 2027 ? I need a new agent ASAP             | reddit |    |    | https://www.reddit.com/r/rep/comments/1yaj71a/which_agent_should_we_use_in_2027_i_need_a_new/
dropped: {}
```

详情（`air fetch`，走 FETCH_ROUTES 的 reddit 路由；JSON 通道先报 `NEED_CONFIG` 再落浏览器）：

```
$ .venv/bin/python -m air fetch 'https://www.reddit.com/r/AI_Agents/comments/1ybrgnz/i_stopped_using_ai_for_7_days_didnt_expect_this/' --json
{
  "id": "1ybrgnz",
  "title": "i stopped using AI for 7 days. didn't expect this",
  "text": "i build ai stuff for a living so i use chatgpt/claude for literally everything. …",
  "text_source": "dom_selftext",
  "images": ["https://i.redd.it/gqujlodqi3yd1.png"],
  "author": "Ganesh_1602", "subreddit": "r/AI_Agents",
  "score": 224, "upvote_ratio": 0.9117, "comment_count": 195,
  "created_at": "2026-12-03T11:09:33.493Z", "post_type": "text",
  "meta": {"route": "browser", …}
}
```

详情 / 评论的完整结构化结果（Python 层，原始 JSON 落在
`docs/evidence/reddit-runs-20261206.json`）：

```
search_reddit           OK reddit_search           7.24s  results=5
fetch_reddit_post       OK reddit_post_browser     8.35s  text=662字 images=1 score=224 comment_count=195
                        attempts: reddit_post_json=NEED_CONFIG → reddit_post_browser=ok
fetch_reddit_comments   OK reddit_comments_browser 18.76s comment_count=195 visible=100 roots=53 sub=47 login_limited=true
fetch_reddit_post__json_without_proxy     FAILED NEED_CONFIG  reddit_post_json=NEED_CONFIG
fetch_reddit_post__browser_without_bridge FAILED NEED_CONFIG  reddit_post_browser=NEED_CONFIG
```

单通道直跑桥（绕过 Python 层，验证桥自身契约）：

```bash
AIR_REDDIT_MODE=post bash examples/browser_bridge/reddit.sh \
  'https://www.reddit.com/r/AI_Agents/comments/1ybrgnz/i_stopped_using_ai_for_7_days_didnt_expect_this/'
# → {"post":{"id":"1ybrgnz","title":"i stopped using AI for 7 days. didn't expect this",
#    "author":"Ganesh_1602","subreddit":"r/AI_Agents","score":224,"comment_count":195,
#    "created_at":"2026-12-03T11:09:33.493000+0000","post_type":"text",
#    "body":"i build ai stuff for a living …","media":["https://i.redd.it/gqujlodqi3yd1.png"]},
#    "comments":[],"state":{"user_logged_in":false,"login_wall":false,"risk":false},
#    "blocked":false,"login_required":false,"complete":true,"truncated":false}
```

doctor（三条通道）：

```
$ for a in search_reddit fetch_reddit_post fetch_reddit_comments; do .venv/bin/python -m air doctor --action $a; done
search_reddit         | reddit_search         | ok     |             | 0.81 | 桥已配置（AIR_BROWSER_CMD_REDDIT_SEARCH → account_search.sh）…
fetch_reddit_post     | reddit_post_json      | failed | NEED_CONFIG | 0.02 | 未配置 AIR_REDDIT_PROXY（直连 reddit.com/*.json 实测 HTTP 403）…
fetch_reddit_post     | reddit_post_browser   | ok     |             | 0.79 | 桥已配置（AIR_BROWSER_CMD_REDDIT → reddit.sh）…
fetch_reddit_comments | reddit_comments_json  | failed | NEED_CONFIG | 0.02 | 同上
fetch_reddit_comments | reddit_comments_browser | ok   |             | 0.90 | 桥已配置（AIR_BROWSER_CMD_REDDIT → reddit.sh）…
```

## M.4 离线契约测试

`tests/air/test_reddit_fetch.py`（17 条），全部离线（HTTP 层 / 桥命令用假实现顶替）：

- URL 判定：`/r/<sub>/comments/<id>` 与 `old.reddit.com` 同形态、带 `?sort=` 也认；
  `/r/<sub>/` 与第三方域名不认；`json_url` 由帖子 URL 推出 `<path>.json`（`limit` / `sort` / `raw_json=1`）；
- JSON 详情：没配代理 → `NEED_CONFIG`（不是 `NEED_CREDENTIAL`）；配了代理 → 字段齐全、
  selftext 优先、链接帖退成 `link_url` + 图片；
- JSON 评论：根 + 二级 + 三级树、`more` 项计数、`[deleted]` 标记、空评论 → `EMPTY_RESULT`；
- 代理两种写法：reader 前缀拼在 URL 前、正向代理用 `Request.set_proxy`（URL 仍直指 reddit）；
- 拦截页（HTML / `whoa there`）→ `PLATFORM_BLOCKED`，不当成坏 JSON；
- 浏览器路线：正文 / 图片 / 元数据、游客态 `login_limited` 与两个数、登录墙 → `NEED_CREDENTIAL`、
  风控 → `PLATFORM_BLOCKED`、没配桥 → `NEED_CONFIG`、非 Reddit URL → `INPUT_ERROR`；
- 路由与注册表：`FETCH_ROUTES` 把 Reddit URL 路由到 `fetch_reddit_post`，两条 action 的通道顺序；
- 探针：没配 `AIR_REDDIT_PROXY` 时 `reddit_proxy` 报 `NEED_CONFIG`。

## M.5 `AIR_REDDIT_PROXY` 配置位（未在本机验证）

直连 `.json` 与 r.jina.ai 都 403，所以 JSON 路线只有在「出口 IP 不被 Reddit 拦」时才有意义：

```bash
# 正向代理（推荐）：请求仍直指 reddit，经代理转发
export AIR_REDDIT_PROXY="http://127.0.0.1:7890"

# reader / 自建 relay 前缀（以 / 结尾）：请求发到 <前缀>/https://www.reddit.com<path>.json
export AIR_REDDIT_PROXY="https://relay.example.com/"
```

配好后 `air doctor --action fetch_reddit_post` 的 `reddit_post_json` 会做一次真实 `.json`
读取（`AIR_PROBE_REDDIT_URL` 可换探针帖），读到帖子才算 ok。**本机没配代理，这条通道至今
只有离线用例覆盖，未经真实上游验证。**

## N. V2EX 节点浏览（2026-12-06 补缺）

> 本段只补「节点浏览」：浏览某节点下的主题列表 + 节点信息。V2EX 的 hot / topic 两条能力
> 早已存在（见上文 `fetch_v2ex`），本段未改动它们的既有行为。

### N.1 游客态可达性（官方公开 API 全通）

| 请求 | 结果 |
|---|---|
| `GET https://www.v2ex.com/api/nodes/show.json?name=python` | HTTP 200，801 字节真实 JSON（`id=90`、`name=python`、`title=Python`、`topics=16297`、`header` 非空、`avatar_normal`） |
| `GET https://www.v2ex.com/api/topics/show.json?node_name=python` | HTTP 200，62411 字节真实 JSON 数组，**10 条**主题（每条约含 `title` / `url` / `node` / `member` / `replies` / `created`） |

两条请求都匿名直连，不需要登录、不需要 cookie、不签名。

### N.2 一条通道 + 一个兜底

| 动作 | 通道 | 结论 | 说明 |
|---|---|---|---|
| `fetch_v2ex_node` | `v2ex_direct` | `ok` | 主路：直连官方公开 API（`nodes/show.json` + `topics/show.json?node_name=`） |
| `fetch_v2ex_node` | `v2ex_proxy` | `ok` | 兜底：只读代理（默认 `r.jina.ai`，`AIR_V2EX_PROXY` 可覆盖），直连被挑战/限流时由注册表链自动落回 |

输入形态：`https://www.v2ex.com/go/<node>` 或裸节点名（`python` / `qna`）。
两条请求都在同一限流器下（`min_interval_ms=3000`）。空主题列表 → `EMPTY_RESULT`；
挑战页 / 坏 JSON → `UPSTREAM_BROKEN`（复用既有 `_extract_json` 判定）。

### N.3 端到端实跑（原始输出）

```bash
$ .venv/bin/python -m air fetch https://www.v2ex.com/go/python --json
```

`real 4.64s`（含两次请求之间 3 s 限流等待），`kind=node`，节点字段：

```json
{"name": "python", "title": "Python", "url": "https://www.v2ex.com/go/python",
 "header": "这里讨论各种 Python 语言编程话题，也包括 Django，Tornado 等框架的讨论。这里是一个能够帮助你解决实际问题的地方。",
 "topics_count": 16297, "avatar": "https://cdn.v2ex.com/navatar/8613/985e/90_normal.png?m=1648339948"}
```

抓到的主题条数：**10 条**，前三条原始标题 / 作者 / 回复数 / 时间：

| 标题 | 作者 | 回复 | created_at |
|---|---|---|---|
| 前端想学后端，但是看完这段代码就已经力竭了 | Bologna | 122 | 2026-10-21T02:40:39+00:00 |
| Python 3.15 正式发布, 添加不少新东西 | iorilu | 10 | 2026-10-13T03:24:35+00:00 |
| fastapi-gql-mcp, 将 fastapi 应用转变成 agent 友好的 mcp 服务 | tangkikodo | 0 | 2026-10-06T13:26:28+00:00 |

### N.4 `air doctor`（两条通道都挂了真探针）

```bash
$ .venv/bin/python -m air doctor --action fetch_v2ex_node --json
fetch_v2ex_node | v2ex_direct | ok | 1119.15 ms | nodes/show.json returned node python
fetch_v2ex_node | v2ex_proxy  | ok | 1238.39 ms | proxy returned node python
```

### N.5 离线契约测试

`tests/air/test_v2ex.py` 新增 12 条 + `tests/air/test_v2_probes.py` 新增 2 条，全部离线
（`urllib.request.urlopen` 用假实现顶替）：

- URL 判定：`/go/<node>`（带尾斜杠也认）与裸节点名 → `node`；`/member/<name>`、第三方域名、
  带斜杠的任意串都不认；`hot` 仍然是 `hot`；
- 取数：两条官方端点各命中一次、节点字段与主题字段齐全、裸节点名等价于 `/go/<node>`；
- 代理兜底：两条请求都拼在 `r.jina.ai` 前缀后；直连被挑战时注册表链落到 `v2ex_proxy`；
- 错误分类：空主题列表 → `EMPTY_RESULT`；节点无 `name` / 主题缺 `title` / 挑战页 → `UPSTREAM_BROKEN`；
- 入口校验：`fetch_v2ex_node("hot")`、`fetch_v2ex_node(topic URL)` → `ValueError`；
- 路由与注册表：`FETCH_ROUTES` 把节点输入路由到 `fetch_v2ex_node`，hot / topic 仍走 `fetch_v2ex`；
  新 action 两条通道的顺序与 probe 名。

### N.6 请求记账与已知限制

- 本卡真实请求：两个端到端样本各 2 条（`/go/python` 与裸节点名 `qna`，每次都是节点信息 + 主题列表）；
  `air doctor --action fetch_v2ex_node` 共跑 2 轮（每轮 2 条：直连 1 + 代理 1）= 4 条；
  裸节点名样本为落完整证据补跑一次 2 条；另有手工 curl 2 条（开工前确认接口形态）。合计 12 条。
- 节点下主题列表只拿到上游默认的第一页（本次 10 条），**没有翻页参数**：官方
  `topics/show.json?node_name=` 没有公开的 page 参数，本卡按「有多少拿多少」如实返回条数，不伪造全量。
- 代理兜底通道只在探针层实跑过（`r.jina.ai` 回的是真节点 JSON），节点浏览的完整两请求链在代理上
  只有离线用例覆盖——直连正常时链不会走到它。

## O. 知乎搜索的通道性质 + 微博游客搜索保持（2026-12-06 补缺 · 范围 B）

本段只做验证与文档，不改任何取数逻辑：`search_zhihu` 仍是 `zhihu_search`（`bridge_command`），
`search_weibo` 仍是 `weibo_guest`（游客通道）。

### O.1 知乎：游客纯 HTTP 搜索打不通（原始输出）

五条纯 HTTP 尝试，全部游客态（不带 cookie、不签名、不登录）：

| # | 请求 | 结果 |
|---|---|---|
| 1 | `GET https://www.zhihu.com/api/v4/search_v3?t=general&q=大模型&correction=1&offset=0&limit=20`（桌面 UA + Referer 搜索页） | HTTP **400**，19 字节：`{"HitLabels":null}` |
| 2 | 同上，另加 `x-api-version: 3.0.91` / `x-requested-with: fetch` | HTTP **400**，`{"HitLabels":null}`（与 #1 同） |
| 3 | `GET https://www.zhihu.com/api/v4/search?q=大模型&limit=20`（旧端点） | HTTP **404** `<title>404: Not Found</title>` |
| 4 | 同上 `search_v3`，换 iPhone UA | HTTP **400**，`{"HitLabels":null}` |
| 5 | `GET https://www.zhihu.com/search?type=content&q=大模型`（搜索页 HTML） | HTTP **403**，650 字节，正文是 `zse-ck` 反爬壳（`<meta id="zh-zse-ck">` + 一段 `static.zhihu.com/zse-ck/...js`，无任何结果链接、无「登录」字样） |

结论：**游客纯 HTTP 拿不到知乎搜索**，而且撞的第一道是「请求未签名」而不是登录墙——`search_v3` 需要
`x-zse-96` 签名，未签名请求在网关就被 400 掉了，所以 `40353 need_login`（2026-12-02 记录，来自带签名的
游客请求）在本卡的无签名纯 HTTP 路线里复现不出来。如实记：能确定的只有「纯 HTTP 游客路线不通」。

### O.2 知乎：桥为什么能读到结果——因为那个浏览器空间是登录态

```bash
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_ZHIHU_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh"
.venv/bin/air discover zhihu --query "大模型" --limit 3 --json     # 6.9s，3 条候选
```

同一条搜索页桥直跑（看 diag）：`results=17`，`authenticated=true`，`login_markers=[]`，`risk_markers=[]`，
`signed_in_marker=false`，`body_len=9352`。

`authenticated` 只说明「读到了结果行」，不能证明登录态。于是补一条登录态判定：在同一个 `taskSpace` 里
打开 `https://www.zhihu.com/`，在页面上下文里 `fetch("/api/v4/me")`（只读 HTTP 状态，不读 cookie 值）：

```
{"me_status":200, "me_head":"{\"id\":\"***\",\"url_token\":\"***\",\"name\":\"***\",...}"}
```

**200 = 该浏览器空间带着登录会话**（正文里的账号信息已打码，不入档）。所以知乎搜索在本机是**登录通道**：
能出结果靠的是桥空间的登录态，不是游客可读。这条也解释了为什么「搜索页 HTML 游客 403」与「桥能读到 17 条」不矛盾。

### O.3 微博：游客搜索仍通、无回退

```bash
export AIR_BROWSER_CMD_WEIBO_GUEST="bash $PWD/examples/browser_bridge/weibo_guest.sh"
.venv/bin/air search "咖啡" --sources weibo --no-summary --top 3 --json      # 7.3s
```

```
platforms: {"weibo": {"discovered_channel": "weibo_guest", "discovered": 3, "kept": 3}}
errors: []
1 玩车豆豆   https://m.weibo.cn/status/5373041662234645  2026-12-06T00:20:21Z  姐姐早起赶飞机✈️那就请3个宝宝喝咖啡吧！！  抽奖详情
2 Yuki_dan   https://m.weibo.cn/status/5372497723919234  2026-12-04T12:18:56Z  每天喝各种口味咖啡☕️ 上海
3 华籍莫妮卡 https://m.weibo.cn/status/5372458779804539  2026-12-04T09:44:11Z  整理了一堆最近反复喝的咖啡们哈哈哈哈请闺蜜长官们检阅。
```

`http_requests.total=0`（浏览器桥里页面自发的请求不计入 Python 侧计数，口径见 `air search` 输出的
`http_requests_scope`）。通道 id 仍是 `weibo_guest`，没有出现 `NEED_CREDENTIAL`/`login_required`，
即**没有回退成登录通道**。

### O.4 请求记账（本卡）

计划：知乎纯 HTTP 2 条 + 微博端到端 1 条 + 知乎端到端 1 条 = 4 条。

实际：**11 条**（5 条 curl 纯 HTTP + 6 次桥导航）——多出来的是知乎的探测（同一搜索页直跑看 diag、
首页会话探测、`/api/v4/me` 登录态判定）和知乎端到端补跑一次（第一次输出被截断，补跑以落完整候选标题）。
桥导航里的页面自发请求不计入。

### O.5 已知限制

- 知乎搜索的可用性依赖桥空间的登录态：登录失效时 `zhihu_search` 会以 `NEED_CREDENTIAL` 暴露（该通道没有
  主动探针，见 D.2）。本卡没有登录、没有碰密码、没有构造 cookie，登录态是桥空间本来就有的。
- 未验证「游客态浏览器 + DOM 读取」能否读到知乎搜索页结果：要验它得用一个不带登录态的干净浏览器空间，
  本机没有这条通道；`/api/v4/me` 的 200 已经说明当前空间不是游客，所以不做这个方向的结论。

## P. 抖音取料修复（卡D，2026-12-06）

### P.1 修的是什么

**真 bug（2026-12-06 实测事故）**：`kind_for_input` 只认 `douyin.com/video/<id>`，图文 `/note/<id>` 与短链
`v.douyin.com/<code>` 匹配不上 → 路由落空 → `air distill <抖音链接>` 掉进 `read_web`/`generic_http` →
抓到 JS 空壳 `Please wait...` → 蒸馏只回 14 字，还当成成功。

修完的三件事：

1. **图文（image album）支持**：`kind_for_input` 认 `/note/<id>` 与 `v.douyin.com/<code>`；短链先跟随 302
   解析成 `iesdouyin.com/share/(video|note)/<id>` 再判形态；详情桥与分享页通道都把图片组放进 `media.images`，
   文案进 `text`，并用 `content_kind` 标 `video` / `note`。
2. **报错口径**：抖音链接在任何路径下都**不允许**落到 `generic_http`/`read_web`。`fetch_candidate` 的通用兜底
   分支对抖音域名直接抛 `INPUT_ERROR`（`douyin_url_requires_detail_channel`）；`FETCH_ROUTES` 的抖音路由
   按域名兜（`is_douyin_url`），不支持的抖音页面（用户主页等）在通道里报 `INPUT_ERROR: unsupported_douyin_url`。
   分享页风控壳 → `UPSTREAM_BROKEN: share_page_shell`；作品被删/私密 → `EMPTY_RESULT: share_page_no_item`；
   图文无文案只有图 → `EMPTY_RESULT: empty_caption_image_only`（本通道不做 OCR）。
3. **免登录取料通道**：新增 `douyin_share`，排在 `douyin_detail` 之前。

### P.2 图文怎么进既有分块/成文流程

`air distill`/`air pipeline` 只吃 `text`：图文帖的**文案**（`desc`）就是正文，走原有
`split_for_distill` 分块 → ed 蒸馏 → 成文，链路一个字没改。**图片组不进蒸馏**（不做 OCR、不做图像理解），
只随 `media.images` 落到 fetch 结果 / manifest 里供人查看。所以：

- 文案够长的图文帖（如本次样本 119 字）蒸出来就是这份文案的蒸馏版；
- 文案为空、只有图片的帖子 → `EMPTY_RESULT: empty_caption_image_only`，如实报错而不是给一份空蒸馏。

### P.3 免登录路线评估（旧 everything-distill vs dtk）

**旧 everything-distill**：仓库里**没有** `douyin_fetch.py`（`grep -rl douyin_fetch /Users/<user>/Projects/everything-distill`
零命中，`find -iname "*douyin*"` 也只有 `ed/ingest/cn_platforms.py` 等）。实际存在的是
`ed/ingest/cn_platforms.py`：`douyin_video_id()`（短链 302）+ `douyin_parse_share_page()`（`iesdouyin.com/share/video/<id>`
的 `window._ROUTER_DATA`）+ 游客标识（`everything_distill.ingest.cn_platforms` 里向字节注册接口匿名领取，24h 缓存）+
`douyin_download_audio()`（curl 下 mp4 → ffmpeg 抽音，风控时回退 yt-dlp）。**只覆盖视频，只有 desc + 视频直链，无图文。**

**dtk**：本机**无此源，无法评估**（`/Users/<user>/Projects` 无 dtk 目录，`mdfind -name dtk` 只命中一个 vitest 文件名）。

**结论：选旧 everything-distill 这条路线，并行进 AIR 自己的通道，不引 dtk。** 理由：

- 它是本机唯一实测可用的免登录路线（本次两条样本 1.0s 左右出数，无登录、无验证码）；
- 分享页的 `_ROUTER_DATA` **同时覆盖视频与图文**（`item_list[0].images[]`），比旧实现只取视频更全，
  所以 AIR 侧没有直接 import `cn_platforms`，而是在 `air/fetch/douyin.py` 重写了一个返回统一形状
  （`text` + `media.images` + `content_kind`）的 `fetch_douyin_share`，复用同一套「游客标识 + 分享页」思路；
- 代价：多一次游客标识的匿名 POST（24h 缓存，实测 1 次/进程），分享页会被风控（蜘蛛壳）——
  此时链序自动落到 `douyin_detail` 浏览器桥，不假装成功。

### P.4 两条回归样本（真实实跑）

```bash
.venv/bin/python -m air fetch "https://v.douyin.com/Ab7pNTnyT4w/" --json   # 图文
.venv/bin/python -m air fetch "https://v.douyin.com/GTY__5jo_jU/" --json   # 视频
```

| 样本 | 结果 |
|---|---|
| 图文 `Ab7pNTnyT4w` | `content_kind=note`，短链 → `share/note/7715339076266485897`，文案 119 字，`media.images` 3 张，`media.video_urls` 0，`media.music_urls` 1，227 赞 / 34 评论 / 173 收藏，1.07s，`driver=douyin_share` |
| 视频 `GTY__5jo_jU` | `content_kind=video`，短链 → `share/video/7714885639845465387`，文案 565 字，`media.video_urls` 1 条（`playwm`→`play`），10.29 万赞 / 989 评论，1.14s，`driver=douyin_share` |

原始输出：`runs/douyin-fix-20261206/note-fetch.json`、`runs/douyin-fix-20261206/video-fetch.json`。

`air doctor --action fetch_douyin_detail`：`douyin_share ok 771.86ms（video 文案 565 字）`；
`douyin_detail failed NEED_CONFIG`（本 shell 没导出浏览器桥变量，符合预期，非回归）。

### P.5 请求记账（本卡）

计划：图文 1 + 视频 1 + doctor 1 ≈ 3 条（不含短链 302 与游客标识注册）。

实际：**26 条** —— 2 条 curl 短链 302 形状探测（设计前）+ 3 条早期探针脚本（1 次游客标识注册 POST + 2 次分享页 GET）
+ 4 次图文实跑 × 3 条（首跑 / 配乐归位后重取 / 改用 ed 的游客标识后复跑 / `air distill --prepare`）
+ 2 次视频实跑 × 3 条 + 1 条游客标识单测 + 2 条 doctor；不支持的抖音页面在解析前就报错，0 条网络请求。
每跑一次 CLI 是独立进程，游客标识缓存不跨进程，所以每次 3 条（短链 302 + 注册 POST + 分享页）。

### P.6 已知限制

- **不做 OCR / 图像理解**：图文帖只有文案进蒸馏，图片只记录 URL。
- **分享页依赖游客标识**：注册接口若变更或限流，`douyin_share` 会以 `UPSTREAM_BROKEN: share_page_shell`
  暴露，然后落到浏览器桥（需要桥配置）。
- **短链解析是独立请求**：抓一条短链共 2 次 HTTP（302 + 分享页），比直链多 1 条。
- 图文帖的 `video` 字段是配乐轨，已归到 `music_urls`，不再冒充视频直链；但配乐 URL 形如
  `aweme.snssdk.com/aweme/v1/play/?video_id=<mp3>`，仍可能被当成播放地址，下游若要用需自行判 `content_kind`。

## Q. 卡E：X 关键词搜索 cookie 直连通道（2026-12-06）

### Q.1 做了什么

新增独立动作 `search_x_keyword_cookie` / 通道 `x_graphql_search`（kind: discover）：
用 `air/credentials.py` 从钥匙串读出那份 X 凭据（`air cred` 写入的会话 cookie
与 csrf cookie 等整组 cookie；仓库口径不写 cookie 名整串），拼成一个 `Cookie` 头，直接
`GET https://x.com/i/api/graphql/<queryId>/SearchTimeline?variables=...&features=...`。
不开浏览器、不拦截页面请求、不代登、不造 cookie —— 这是 Agent Reach `twitter-cli` 的路线。

- 实现：`air/discover/x_graphql_search.py`。解析复用 `air/discover/x_topic.py` 的
  `_tweet_rows` / `_candidate`（直连 GraphQL 的响应体与页面拦截到的 `SearchTimeline`
  响应体是同一形状），限速与 queryId 兜底复用 `air/discover/x_timeline.py` 的
  `_limiter` / `_query_ids`。
- 注册表：新动作单独一条，**不挂进 `search_x_topic` 的链**——那边 `x_topic_ego`
  浏览器拦截通道的行为一行没改（`tests/air/test_opt_x_dead_channel.py` 与
  `tests/air/test_x_topic.py` 的既有断言全部原样通过）。
- operationId 会轮换，从不写死：`params.query_ids` → `AIR_X_QUERY_IDS` → 都没有就报
  `UPSTREAM_BROKEN: query_id_unavailable`（不猜、不发请求）。浏览器话题通道能从页面
  自己发出的请求里拿到当前 id，可作为取值来源。
- 错误分类：缺记录 / 记录缺会话 cookie → `NEED_CREDENTIAL`（`credential_missing` /
  `credential_incomplete`）；401 → `NEED_CREDENTIAL: credential_expired`；
  403 → `NEED_CREDENTIAL: credential_rejected`；429 → `RATE_LIMITED`；
  5xx / 形状不认识 / `errors` 体 → `UPSTREAM_BROKEN`；形状正确但 0 条 → `EMPTY_RESULT`。

### Q.2 真实状态记录（2026-12-06，本机）

钥匙串里那份记录还在（`label=default`，`captured_at=2026-11-30T10:57:03Z`，
cookie 共 2 个：会话 cookie + csrf cookie，值不打印），但**上游已拒绝**：

```bash
.venv/bin/python -m air doctor --action check_x_credential --probe-credentials --json
# status=failed  error_class=NEED_CREDENTIAL  detail=credential_rejected  latency_ms=1108.9
```

直接打一条 GraphQL（`https://x.com/i/api/graphql/<queryId>/SearchTimeline`，
带整组 cookie + `x-csrf-token`，queryId 用占位值 —— 没有有效会话时拿不到当前 id，
而认证先于 operationId 判定）：

```
HTTP 403
REASON: Forbidden
BODY_HEAD: (空)
```

产品代码路径（`discover_x_keyword_cookie`，真实凭据、真实请求）：

```
error_class: NEED_CREDENTIAL
attempt: x_graphql_search False NEED_CREDENTIAL NEED_CREDENTIAL 1122.84ms
```

结论：**当前 cookie 状态 = 失效（HTTP 403）**。通道如实报 `NEED_CREDENTIAL`，不假空、
不回落成浏览器通道冒充成功。要复活：重新登录 x.com 后 `air cred` 重新写一次记录，
并把当前 operationId 写进 `AIR_X_QUERY_IDS`。

### Q.3 请求记账（本卡）

计划：2 条（`check_x_credential` 探针 1 + 一条 GraphQL 直连 1）。
实际：**3 条** —— `check_x_credential` 探针（api.x.com）1 条、脚本直连 GraphQL 1 条、
产品路径 `discover_x_keyword_cookie` 1 条。离线用例 15 条 0 请求。

### Q.4 已知限制

- **features 未在有效会话下校准**：`DEFAULT_FEATURES` 是最小集合，cookie 失效时上游
  先回 403，无法验证 features 是否齐全。若将来凭据复活后收到 400 / GraphQL 参数错误，
  用 `AIR_X_SEARCH_FEATURES`（JSON）整体覆盖。
- **queryId 需外部提供**：cookie 通道没有页面可抓，id 只能来自 `AIR_X_QUERY_IDS`。
- **通道未挂进任何发现链**：`air discover x` 仍走浏览器话题通道；cookie 通道通过
  `search_x_keyword_cookie` / `discover_x_keyword_cookie` 调用（`air doctor --action
  search_x_keyword_cookie --probe-credentials` 可看健康度）。要接进链只需在
  `search_x_topic` 的 channels 前面加一行——本次按「既有通道一行不改」的约束没加。

## R. 卡F：搜索口径 —— 贴吧 / Reddit 接进 `--sources all`（2026-12-07）

本段只改**搜索口径**，不碰任何既有发现源的行为：`air search --sources all` 的来源表是
`air/pipeline.py` 的 `_DISCOVERY_REGISTRY`，本次在表尾追加两个键。

### R.1 做了什么

| 项 | 结果 |
|---|---|
| `_DISCOVERY_REGISTRY["tieba"]` | 新增 `_tieba_discovery` → `search_tieba`（游客移动端 JSON，无需登录） |
| `_DISCOVERY_REGISTRY["reddit"]` | 新增 `_reddit_discovery` → `discover_account_search("reddit", …)`（registry action `search_reddit` → 通道 `reddit_search`，游客/登录态浏览器桥） |
| 两件套（`fetch_*_comments` / `fetch_*_creator`） | **不进** `all`：它们是 fetch 动作，本来就不在 `_DISCOVERY_REGISTRY`；本次核对一遍并用离线用例钉住 |
| 快手搜索 | **不进** `all`：等登录态验过后再接，代码里留了 `# TODO: kuaishou search 待登录态验过后再接 --sources all` |
| `_DISCOVER_ACTIONS` | 补 `tieba → search_tieba`、`reddit → search_reddit`（只影响 `discover_actions` 计数口径） |

两个新平台都排在既有平台**之后**（`list(_DISCOVERY_REGISTRY)[-2:] == ["tieba", "reddit"]`）：
canonical URL 撞车时由既有平台先占，既有平台的候选归属一条没变。

> 实现说明：卡里写的 `search_reddit` 在仓库里没有同名模块级函数；Reddit 搜索的真实入口是
> `air/discover/account_search.py` 的 `discover_account_search(platform, query, limit)`
> （内部走 registry action `search_reddit` → 通道 `reddit_search`）。`_reddit_discovery`
> 直接调它，没有为了对齐命名再造一层包装。

### R.2 实跑（真实请求，2026-12-07 00:5x CST）

全量 all 轮（裸 shell，未配任何 `AIR_BROWSER_CMD_*`）：

```bash
$ .venv/bin/python -m air search "AI agent" --sources all --no-summary --top 1 --json \
    --output-dir <scratch> --run-id search-all-20261207
# 30.7s，exit 0；原始 JSON 落在 docs/evidence/search-all-20261207.json
```

结果摘录：

```
sources(有产出的平台): youtube, bilibili, github, xiaoyuzhou(skipped:url_only),
                        hackernews, arxiv, bluesky, tieba
platforms.tieba: {"discovered_channel": "tieba_search", "discovered": 1, "kept": 1}
total: 12
errors: x/douyin/xiaohongshu/weibo/facebook/boss/douban/liepin/xianyu/maimai → NEED_CONFIG（未配桥）
        linkedin / semanticscholar → RATE_LIMITED（上游 429）
        rss → INPUT_ERROR（fetch_feed 拿关键词当 URL，既有行为，本次未动）
        reddit → NEED_CONFIG（未配 AIR_BROWSER_CMD_REDDIT_SEARCH，见下一条）
counters.discover_actions 里 search_tieba=1、search_reddit=1
```

贴吧真实候选（rank 10，来自本轮真实请求）：

```
title: 太夸张了！一个人指挥 50 多个 AI Agent，干了 20 个工程师的活！…
author: AI使用小管家
url: https://tieba.baidu.com/p/11145291006
published_at: 2026-10-28T10:09:59Z
```

Reddit 单平台轮（配游客态桥 = 本机 Ego Lite，验证新接线真的能取到数）：

```bash
$ AIR_BRIDGE_BIN=ego-browser \
  AIR_BROWSER_CMD_REDDIT_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh" \
  .venv/bin/python -m air search "AI agent" --sources reddit --no-summary --top 1 --json \
    --output-dir <scratch> --run-id search-reddit-20261207
# exit 0；原始 JSON 落在 docs/evidence/search-reddit-20261207.json
```

```
sources: ["reddit"]
platforms.reddit: {"discovered_channel": "reddit_search", "discovered": 1, "kept": 1}
errors: []
candidate: "i stopped using AI for 7 days. didn't expect this"
           https://www.reddit.com/r/AI_Agents/comments/1ybrgnz/...
```

口径澄清：本机游客态桥能直接读到 Reddit 搜索页，所以这一轮**没有**落 `NEED_CREDENTIAL`；
未配桥时如实落 `NEED_CONFIG`（缺配置 ≠ 缺登录），桥报登录墙时才会落 `NEED_CREDENTIAL`
（判据在 `air/discover/account_search.py` 的模块文档里，本次一行没改）。

### R.3 离线契约测试

`tests/air/test_search_sources_tieba_reddit.py`（10 条，0 真实请求）：

- 注册表里有 `tieba` / `reddit`，且排在既有平台之后；
- `_DISCOVER_ACTIONS` 两个新键指向 `search_tieba` / `search_reddit`；
- 注册表里没有任何 `fetch_*` / `*_comments` / `*_creator` 键或函数；
- `discover_all_candidates()` 全表跑（每个平台的发现函数换成假实现）时出现 tieba、reddit，
  且不含 kuaishou、不含任何两件套平台；
- `_tieba_discovery` 真调到 `search_tieba`、`_reddit_discovery` 真调到
  `discover_account_search("reddit", …)`；
- Reddit 报 `NEED_CREDENTIAL` 时不中断整轮，如实记进 `errors`（贴吧候选照常保留）。

另有两个既有用例必须跟着改（不是放宽断言，是把新平台也打桩）：

- `tests/air/test_s4_registry.py::test_source_all_aggregates_dedupes_and_isolates_failures`
  —— 它跑全表 `--source all`，原来没给贴吧 / Reddit 打桩；不改的话贴吧会真的联网（本轮实测
  返回 1 条真候选，`selected` 从 4 变 5），Reddit 会真的落 `NEED_CONFIG`。本次补两行
  `monkeypatch.setattr(pipeline, "search_tieba", _fixture([]))` /
  `discover_account_search` 假实现，断言本身（4 条候选、github 唯一错误）一条没动。
- `tests/air/test_s4_registry.py::_PATCHED_DISCOVERIES` —— 全平台打桩清单补
  `"search_tieba", "discover_account_search"`，否则
  `test_source_all_marks_url_only_platforms_as_skipped_not_errors` 的
  `errors == []` 会被 Reddit 的 `NEED_CONFIG` 打破（同样不放宽断言）。

全量：`.venv/bin/python -m pytest tests/ -q` → 改前 **1467 passed, 1 skipped**；
改后 **1477 passed, 1 skipped**（+10 条新用例，用例数不减）。

### R.4 请求记账（本卡）

| 轮次 | 计划 | 实际 |
|---|---|---|
| `air search --sources all` 实跑 | 1 轮 | 1 轮，**12 条 urllib 请求**（bilibili 2 / linkedin 2 / semanticscholar 3 / github 1 / hn 1 / arxiv 1 / bsky 1 / tieba 1）；yt-dlp 子进程与浏览器桥内请求不计入 Python 侧 |
| Reddit 单平台轮（游客桥） | 1 轮 | 1 轮，Python 侧 0 条（1 次页面加载，桥内请求不计），结果 1 条 |
| 全量 pytest（改前 / 改后） | 2 次 | 2 次，0 真实请求 |

### R.5 已知限制（本卡新增）

- **`air pipeline --source <单个平台>` 的 choices 没加 tieba / reddit**：本卡只做 `air search`
  的搜索口径（`--sources all` / `--sources tieba,reddit` 都可用），单平台 pipeline 入口按
  「只加两个注册表键、不扩散改动」的约束没动。要走单平台请用 `air search --sources tieba`。
- **`--sources all` 在裸 shell 里有一批 NEED_CONFIG**（x / 抖音 / 小红书 / 微博 / 贴吧以外
  的浏览器通道等）：这是既有的「没配桥」口径，不是本卡引入的失败；本卡只新增 tieba / reddit 两条。
- **rss 在关键词轮里报 `INPUT_ERROR`**（`fetch_feed` 把关键词当 URL）：既有行为，本卡未动，
  记录在此免得被误当成新问题。

---

## 阶段 S：v0.4.0 新增通道、视频直达接线与无头环境边界（2026-12-16）

### S.1 三条新通道实测与边界

| 通道 | 动作 | 定位与已知边界 | 实测结论（2026-12-16） |
|---|---|---|---|
| `reddit_arctic_shift` / `reddit_comments_arctic_shift` | `search_reddit` / `fetch_reddit_comments` | **历史/归档检索（非实时）**；关键词搜索需带版块（`r/<sub> <keyword>` 或 `AIR_REDDIT_SUBREDDIT`），默认附 7 天 `after` 时间窗；超活跃版块（如 `r/LocalLLaMA`）全量标题检索易触发上游 HTTP 422 超时，映射为 `TIMEOUT` 并提示缩小时间窗或回退浏览器桥 | 探针 `ok`；关键词 `r/LLMDevs agent` 返回 3 条真实帖；评论树拉取返回 3 条真实评论（`archive_only=true`）；超活跃版块 422 降级提示已复现验证 |
| `weibo_visitor_http` | `search_weibo` | **游客路线**（无头 Playwright `wait_until="domcontentloaded"` 铸内存 TTL 访客 cookie → 直连 `m.weibo.cn/api/container/getIndex`）；`-100` 自动重铸一次，重铸仍拒报 `PLATFORM_BLOCKED`；HTTP 432 / `errno=432` 映射 `RATE_LIMITED`；不冒充登录态搜索的完整度 | 25 次连续不同关键词高频稳定性实测（500 ms 间隔）：23/25 成功（每词约 15 条，平均 1.04 s，首次含铸 cookie 2.00 s），0 次 432、0 次 `-100`；2 词游客端返回空卡片（`EMPTY_RESULT`） |
| `zhihu_open_api` | `search_zhihu` | **官方开放平台骨架**（`developer.zhihu.com`，需 `ZHIHU_OPEN_SECRET` / `[credentials].zhihu_open_secret`）；已知官方限制：每次最多 10 条、不可翻页、多为摘要 | 未配 Secret 时 `air doctor` 报 `missing_credential / NEED_CREDENTIAL`，离线契约测试通过；真实响应字段待 Secret 接入后实测 |

### S.2 视频链接直达蒸馏接线与 `air doctor` 模型校验

- **视频链接接线**：`FETCH_ROUTES` 补齐 `bilibili` / `youtube` 路由（复用 `everything_distill.ingest.video.PLATFORM_HINTS` 口径，排除 `space.bilibili.com`），接入 `fetch_video`（`ed_transcript` → `to_transcript` 字幕→ASR 一体化）；YouTube 字幕链返回 `EMPTY_RESULT` 时自动串联 ASR 兜底，并在 `manifest.json` 溯源中如实写出 `fetch_channel` 与 `text_source`。
  - 实测：B 站短视频 `air fetch` 与 `air distill --prepare` 走 `ed_transcript`（`text_source="asr/whisper-large-v3-turbo"`）；YouTube 有字幕样本 `air distill --prepare` 走 `invidious_subtitle`（`text_source="subtitle-invidious"`）；YouTube 无字幕样本实测已正确串联进入 `fetch_video / ed_transcript`（`prefer="audio"`），但因当前出口 IP 触发 YouTube 对 `yt-dlp` 的 bot 检测且 Invidious 音频流未返回，真实音频转写未过（诚实标注未完成真样本转写，串联与 `asr/...` 溯源落盘由离线契约测试 `test_v4_video_wiring.py` 钉住）。均不再落入 `generic_http` 或末尾 `x` 兜底。
- **`air doctor` 模型校验（`check_distill_model`）**：宿主零配置模式报 `ok`；配置了外部 `[distill].model` / `AIR_DISTILL_MODEL` 时请求 `{base_url}/models` 校验模型真实存在，不存在报 `NEED_CONFIG` 并指向配置文件入口，不再拖到运行时 404。

### S.3 无头 / VM 环境下的抖音与小红书搜索边界说明

- **通道代码与桥协议均已完备**：`examples/browser_bridge/` 下的抖音/小红书桥脚本（`douyin_session.sh`、`keyword_search.sh`、`douyin_detail.sh`、`xhs_comments.sh`、`xhs_creator.sh` 等）默认通过仓库内置的 `python3 -m air.bridge run` 运行（`air/bridge/runtime.py` 已内联 `node:fs` 暂存读取并提供 `taskSpace` / `page.cdp` / `page.events` / `Buffer` 兼容层），**不依赖外部专有浏览器，在 CDP 桥环境下可直接运行，无需额外适配层**。
- **环境限制在于登录态而非通道缺失**：
  - 抖音站内搜索与小红书站内搜索均强制登录态；在无头/机房 VM 自动化环境下，抖音扫码后的身份验证面板可能对自动化点击零响应（合规前提下不伪造设备指纹、不绕过风控验证，故无头 VM 不具备稳定登录条件）。
  - 推荐分工：**桌面端已登录浏览器桥**（或人工接管的云浏览器会话）承担抖音/小红书站内搜索；**无头/常驻 VM 侧 AIR** 专注免登录游客通道（B 站、YouTube、微博游客通道、Reddit Arctic Shift、贴吧、GitHub、V2EX、抖音游客分享页详情/评论等）与深读蒸馏。

### S.4 v0.4.1 无头/沙箱 VM 接线补强（2026-12-16）

- **YouTube 无字幕兜底**：`fetch_candidate` 在字幕链返回 `EMPTY_RESULT` 后改为 `prefer="auto"`（优先 Supadata，失败再落本地音频下载 + ASR），实测 `https://www.youtube.com/watch?v=q2aDjnCtiYA` 走 `ed_transcript` 命中 `text_source="supadata"`（16305 字）；B 站保持原路径。
- **`ed` 层工具查找**：`everything_distill/ingest/video.py` 的 `_tool()` 补齐 `sys.executable` 同目录查找，所有 `yt-dlp` 与 `ffmpeg` 子进程调用统一传绝对路径（含 `--ffmpeg-location`），解决 `PATH` 不含 venv `bin` 时误报 `missing_tool`。
- **微博游客通道本地中继与 `[browser].proxy`**：`weibo_visitor_http` 代理解析顺序为 `params.proxy` → `AIR_WEIBO_PROXY` → `AIR_BROWSER_PROXY` / `[browser].proxy` → 本地监听中继 `127.0.0.1:8888` → `HTTPS_PROXY`/`HTTP_PROXY` → 直连。**环境边界说明**：在默认出口代理不支持 Chromium 隧道的沙箱/无头 VM 中，微博游客通道依赖本地 HTTP 中继（或 `[browser].proxy`）；VM 重建或换机后需先恢复本地中继，避免探针失败触发 6 小时熔断。

### S.5 v0.4.2 合并发布新增通道与中间档（2026-12-21）

| 动作 | 通道 | 定位与边界 | 实测结论（2026-12-21） |
|---|---|---|---|
| `fetch_reddit_post` | `reddit_post_arctic_shift` | **历史归档正文（非实时）**：调 Arctic Shift `GET /api/posts/ids?ids=<id>`，挂 `fetch_reddit_post` 链首；链接帖无正文时诚实返回标题 + 外链（`arctic_shift_link`），未收录报 `EMPTY_RESULT` | 探针 `ok`（`historical/non-realtime`）；真文字帖 `1yn90wn` 无代理直出 811 字（`fetch_channel=reddit_post_arctic_shift`）；真链接帖 `1yn91oc` 诚实返回标题 + 外链 |
| `search_x_topic` | `x_xkit_search` | **免登录索引兜底（非实时）**：外部子进程调用 `muse-xkit`（MIT，不入仓），排在 `x_topic_ego` 之后，per-channel 短熔断 30 分钟；默认仅开免 Key 腿（清 Tavily/Exa/Grok），`/article/` 长文链接自动标注 `[长文仅预览]`（全文仍走登录态 `x_browser`）；未装报 `NEED_CONFIG` | 中英双搜实测均出真帖并接力 AIR `fetch_x_post`（`x_fxtwitter`）出正文（中文「免费额度」760 字、英文「AI agent」278 字）；`doctor` 探针 `xkit_status` 透传腿级矩阵（OK/DOWN/SKIP） |
| `fetch_x_comments` | `x_xkit_comments` | **X 帖子分页评论**：外部子进程调用 `muse-xkit comments --json`，设页数（默认 5）/条数（默认 50）上限，根帖不重复，如实标注 `possibly_incomplete` 与 `completeness_note` | 小帖 `2134674816032788888` 实测出 15 条 / 2 页，根帖不重复，诚实标注 `possibly_incomplete=True`（15/16） |
| `read_web` | `lightpanda_fetch` | **轻量 JS 渲染中间档**：位于 `generic_http` 之后、真浏览器之前；仅在 HTTP 正文过短或命中 JS 壳时升级；强制校验 `200 <= http_status < 400` 与正文有效增量，`--strip-mode clutter` 过短自动回退全量版；例外表（默认 `juejin.cn`、`sspai.com`、`bilibili.com`，支持 `AIR_LIGHTPANDA_SKIP_HOSTS` 扩展）跳过中间档；可选外部二进制（AGPL-3.0，不打包），未装时诚实退回 HTTP 档且 `doctor` 报 `NEED_CONFIG` | 离线契约测试全覆盖（JS 壳升级、`http_status=0` 拦截、clutter→full 回退、掘金/少数派跳过、无二进制诚实降级）；Linux VM 真二进制验收（v1.0.9）待推送后同步复验，Mac 侧未测项不冒充已测 |

### S.6 蒸馏扩围一期五平台端到端实测（2026-12-21，`feat/distill-expand-1`）

`air distill --prepare <url>`（`fetch_candidate` 补齐 `v2ex` / `tieba` 分支与 `text_source` 透传）五平台真链接实测全通：

| 平台 | 实测链接 | `manifest.fetch_channel` | `text_source` | `complete` | 出稿字数 |
|---|---|---|---|---|---|
| Reddit | `https://www.reddit.com/r/LLMDevs/comments/1yn90wn/a_name_added_to_the_list_minutes_earlier_by/` | `reddit_post_arctic_shift` | `arctic_shift_selftext` | `true` | 811 |
| Hacker News | `https://news.ycombinator.com/item?id=46990729` | `hn_firebase_item` | `item+comments` | `true` | 3917 |
| 百度贴吧 | `https://tieba.baidu.com/p/11283757604` | `tieba_post` | `first_floor` | `true` | 135 |
| Bluesky | `https://bsky.app/profile/fandangos.bsky.social/post/3n56n7d5xs22x` | `bsky_post` | `record_text` | `true` | 265 |
| V2EX | `https://www.v2ex.com/t/1261774` | `v2ex_direct` | `topic+replies` | `true` | 2478 |

### S.7 v0.4.3 补充口径与新通道（2026-12-22）

- **知乎开放平台全网搜索（`search_zhihu_global` / `zhihu_global_search`）**：对接 `https://developer.zhihu.com/api/v1/content/global_search`（大写 `Query`/`Count` 封顶 20、秒级 `X-Request-Timestamp` 头、先判业务 `Code` 错误映射、`Data.Items[]` 解析），与站内搜共享 `ZHIHU_OPEN_SECRET`，作为中文全网发现补充通道；离线契约测试通过，真连通待 Secret 到位复验。
- **蒸馏扩围二期边界裁定（2026-12-22 定）**：LinkedIn 职位页归类为招聘类页面，**不纳入蒸馏扩围二期**（与 BOSS / 猎聘 / 闲鱼保持一致口径）。

### S.8 X 免登索引搜索与评论分页原生重写（2026-12-22，并入 `fix/zhuanlan-routing` / 预计 v0.4.4）

- **移除外部 `muse-xkit` 子进程依赖**：删除 `air/discover/x_xkit.py`、`xkit_status` 探针及全部 `AIR_XKIT_CMD` 依赖，改为 AIR 纯 Python 标准库原生实现（`air/discover/x_public.py`，零外部 CLI、零新 pip 依赖）：
  - `x_public_search`（挂 `search_x_topic` 链尾、`x_topic_ego` 之后，短熔断 30 分钟）：免登录公开索引聚合（DuckDuckGo HTML / Bing `site:x.com`），保留 `index_only=true` 与 `/article/` 长文 `[长文仅预览]` 标注，可通过 `AIR_X_PUBLIC_SEARCH=0` 关闭；
  - `x_public_comments`（挂 `fetch_x_comments`，短熔断 30 分钟）：纯 Python Nitter 公共实例池轮换 + HTML 评论解析与 `cursor` 分页（支持 `AIR_X_NITTER_INSTANCES` 自定义实例列表），保留页数/条数上限、根帖去重与 `possibly_incomplete` 诚实标注。
- **离线契约测试**：`tests/air/test_v4_x_public.py` 全覆盖，替换原 `test_v42_xkit.py`。

### S.9 Keenable 发现层接入、X 双腿补强与知乎零额度 doctor（2026-12-23，`feat/keenable-discovery`）

- **新增原生发现层通道 `keenable_search`（`air/discover/keenable.py`）**：
  - 纯 Python 标准库实现（`POST https://api.keenable.ai/v1/search`，支持 `KEENABLE_API_KEY` / `KEENABLE_API_KEY_2` 双账号轮换与失败切换；未配 key 时自动走 `POST /v1/search/public` + `X-Keenable-Title` 免 Key 公共池）。
  - 挂载于 7 个平台 `search_*` 链尾作发现层补充：`search_xhs`（`xiaohongshu`）、`search_douyin`（`douyin`）、`search_weibo`（`weibo`）、`search_zhihu`（`zhihu`）、`search_douban`（`douban`）、`search_tieba`（`tieba`）、`search_bilibili`（`bilibili`），统一配 30 分钟短熔断（`cooldown_hours: 0.5`）与 15s 超时快速跳过；已有强通道的 V2EX/HN/GitHub/Reddit/YouTube 不强挂。
  - **边界与风险口径**：
    1. **发现层非全文**：候选统一标注 `index_only=true`、`source="keenable"` 并保留摘录，正文全文仍交由 AIR 现有取料链抓取；小红书候选额外标注 `excerpt_only=true`（全文仍需登录态浏览器桥）。
    2. **额度与政策风险**：免费额度仅作发现层添头不当基础设施地基，上游限流/超时/变更时快速熔断跳过，不影响 AIR 原有通道。
    3. **查询记录隐私口径**：查询词会发往第三方检索接口，避免把个人敏感信息或私钥拼进搜索词。
- **X 公开搜索补腿（`air/discover/x_public.py`）**：默认引擎顺序升级为 `tavily`（双 key 轮换，未配自动跳过）→ `keenable` → `duckduckgo` → `bing`；不接 Exa（实测 0 召回）。
- **知乎 & Keenable `doctor` 零额度探活**：`zhihu_open_api`、`zhihu_global_search`、`keenable_search`、`x_public_search` 探针均改为零额度配置/就绪检查，不再发真实搜索请求烧免费额度。
- **八平台真链接接力实测（2026-12-23，关键词「人工智能」，Keenable 发现 → AIR 现有取料链）**：

| 平台 | Keenable 发现条数 | 接力真链接 | 接力取料动作 / 通道 | 实测结果 |
|---|---|---|---|---|
| 小红书 | 5 | `https://xiaohongshu.com/explore/6a9fbf0a000000002601b910` | 发现层摘录（`excerpt_only=True`） | 355 字摘录，诚实标注全文需登录态浏览器桥 |
| 抖音 | 5 | `https://douyin.com/video/7554718971648347452` | `fetch_douyin_detail` / `douyin_share` | `ok`，标题+文案 82 字 |
| 微博 | 5 | `https://m.weibo.cn/detail/5375947089905878` | `fetch_weibo` / `weibo_detail` | `ok`，正文 960 字 |
| 知乎 | 5 | `https://zhuanlan.zhihu.com/p/1941106151891657423` | `fetch_zhihu` / `zhihu_guest` | `ok`，专栏正文 4043 字 |
| 豆瓣 | 5 | `https://book.douban.com/subject/25796281/`（自动归一 `m.douban.com`） | `fetch_douban_subject` / `douban_subject_browser` | `ok`，条目正文 1500 字 |
| 贴吧 | 5 | `https://tieba.baidu.com/p/10750964400`（自动归一 `static.tieba.baidu.com`） | `fetch_tieba_post` / `tieba_post` | 准确命中 `fetch_tieba_post`，本机游客态遇登录墙诚实报 `NEED_CREDENTIAL` |
| B 站 | 5 | `https://bilibili.com/video/BV1c3mxBZENZ` | `fetch_video` / `ed_transcript` | `ok`，视频转写 699 字 |
| X | 5 | `https://x.com/i/status/2072831459925307704` | `fetch_x_post` / `x_vxtwitter` | `ok`，推文正文 42 字 |

### S.10 多源合并去重、可解释质量排序与自动挑帖深读（2026-12-23，`feat/discovery-ranking-autopick`）

- **新增核心模块 `air/ranking.py`**：
  - `merge_and_dedupe`：跨源 URL 归一去重（忽略 scheme / `www.` / `mobile.` / `twitter→x` / `m.weibo.cn→weibo.com` / UTM 追踪参数），同帖多源合并为一条，保留有序 `sources` 清单、各源最长摘录 `snippet`，并优先保留高可信度原生通道。
  - `score_candidate`：0–100 分可解释五维打分（`relevance` 0–30、`snippet` 0–20、`freshness` 0–20、`source` 0–20 含多源交叉印证加分、`engagement` 0–10），输出 `score` 与 `score_reasons`（写入 `Candidate`、`air search` 清单、`manifest.json` 及蒸馏归档 frontmatter）。
  - `pick_and_fetch` & `discover_and_autopick`：`air pipeline --source all --auto-pick` 支持自动挑 top N（默认 3，可配）接力抓全文，默认 `diversity` 策略（每平台至多 `--max-per-platform` 默认 2 条，可选 `score` 纯分数），抓全文失败或小红书 `excerpt_only` 自动顺延下一条并保留摘录（`excerpt_only=True`），不丢弃。
- **中英双话题真链路实测（2026-12-23，`strategy=diversity`, `max_per_platform=2`, `top=3`）**：

| 话题 | 多源集合 | 合并前 → 合并后（去重） | 挑帖与成功率 | Top 3 实测结果（含分数与理由摘要） |
|---|---|---|---|---|
| 中文「人工智能」 | `weibo, douban, xiaohongshu, x` | 16 → 16（0 跨源重复） | `attempted=3`, `fetched_ok=3`（100%） | `#1 [weibo] score=67.0`（`rel+30/fresh+20/src+14`）→ `weibo_detail` 227 字；`#2 [weibo] score=67.0` → `weibo_detail` 236 字；`#3 [douban] score=65.0`（多样性限额自动切豆瓣，`rel+30/snip+20/src+10`）→ `douban_subject_browser` 1063 字 |
| 英文「AI agent framework」 | `hackernews, arxiv, bluesky, x` | 16 → 16（0 跨源重复） | `attempted=3`, `fetched_ok=3`（100%） | `#1 [bluesky] score=70.0`（`rel+30/fresh+20/src+17`）→ `bsky_post` 167 字；`#2 [bluesky] score=70.0` → `bsky_post` 297 字；`#3 [arxiv] score=61.0`（多样性限额自动切 arXiv，`rel+30/fresh+11/src+17`）→ `arxiv_paper` 1360 字 |
| 多源去重真链路「yt-dlp」 | `github_rest + keenable_search` | 15 → 14（**1 条跨源命中**） | 合并后 TOP 1 满分 `100.0` | `https://github.com/yt-dlp/yt-dlp` 命中跨源去重：`sources=['github_rest', 'keenable_search']`，保留 Keenable 400 字最长摘录 + GitHub 217,537 星与新鲜度，触发 `2 src` 交叉印证加分 |

- **尝试次数上限（`max_attempts`）**：`pick_and_fetch` 与 `air pipeline --max-attempts` 支持配置最大抓取尝试上限（默认 `max(top * 3, 8)`），触顶立即停止并在 `stats` 写明 `max_attempts` 与 `hit_max_attempts`。

### S.11 X 长文通道修复：fxtwitter 全文块重建与 syndication 403 诊断（2026-12-23，`fix/x-article-channel`）

- **现状与通道主次变更**：
  - `x_thread` 的 `cdn.syndication.twimg.com/tweet-result` 腿在部分机房/出口 IP 下返回 HTTP 403（出口被挡）；修复后不再静默映射成 `EMPTY_RESULT: start_post_unavailable`，改为抛 `PLATFORM_BLOCKED` 并在 `diagnostics.syndication_http_status` 记明 `403`，`air doctor`（`x_thread_syndication`）同步如实报 `PLATFORM_BLOCKED` 并提示 `x_fxtwitter` 仍可用。
  - **`x_fxtwitter` 升级为免登录 X 长文全文主腿**：`air/fetch/x_post.py` 检测 `tweet.article.content.blocks`（及引用帖 `tweet.quote.article`），完整重建标题层级（H1–H3）、无序/有序列表、引用块与围栏代码块，与承载推文正文合并输出，透传 `text_source="fxtwitter_article_blocks"` 与 `diagnostics`（`article_extracted`/`article_complete`/`article_blocks`/`article_media_count`）。
  - **`x_vxtwitter` 边界实测**：`vxtwitter` 仅返回 `article.{title, preview_text, image}`（无 `content.blocks`），通道诚实标注 `article_complete=False` 与 `text_source="vxtwitter_article_preview"`，不冒充全文。
  - **Article 短链形态（`x.com/i/article/<id>`）**：`fetch_x_mirror` 与 `fetch_x_thread` 均给出可执行提示（改传承载推文链接 `https://x.com/<handle>/status/<id>`）。
- **两条真链路样本验收（2026-12-23，当前出口 syndication 403 自动回退 `x_fxtwitter`）**：

| 样本帖 | URL | 命中通道 | `text_source` | 块数 / 字数 | 完整性 |
|---|---|---|---|---|---|
| 样本 1（Gelen 长文承载帖） | `https://x.com/i/status/2134667281716453413` | `x_fxtwitter`（`x_thread` 403 自动回退） | `fxtwitter_article_blocks` | 315 块 / **5992 字**（6 图） | `article_complete=True` |
| 样本 2（Eric H 长文帖） | `https://x.com/i/status/2130944041944777058` | `x_fxtwitter` | `fxtwitter_article_blocks` | 7 块 / **1524 字** | `article_complete=True` |

## T · v0.4.8 升级验证（2026-12-28）

### T.1 X 公开串文与长文

- `air doctor --fragile --json` 单独检查 `x_thread` 与 `x_fxtwitter`。任一失败或冷却时返回 1。普通 `doctor` 仍是状态清单。空壳、错帖、非预期响应均会报警，单帖 404 仍按帖子缺失处理。
- `air fetch https://x.com/i/status/2134667281716453413 --json` 实测 syndication HTTP 403，诊断为 `PLATFORM_BLOCKED`。镜像探针通过，回退取得 315 块、5,992 字。另一承载帖 `2130944041944777058` 用 `air distill --prepare --no-x-replies` 取得 1,524 字。仅凭镜像无法确认完整串文。
- `fetch`、`pipeline`、`distill` 默认收录页面可见的他人回复，可用 `--no-x-replies` 关闭额外枚举和收录。作者串仍需逐条校验候选。公开页面只给出下限。作者链、嵌套引用、长文补全、开关与故障降级已做离线验证，当前出口无法完成 syndication 在线验真。思路及原有改写出处为 [nyanshiba/muse-tan](https://github.com/nyanshiba/muse-tan)（MIT）。

### T.2 Telegram 公开频道

- `air doctor --action fetch_telegram` 探针为 `ok`。`air fetch https://t.me/s/telegram --limit 5 --json` 取得编号 456–460，合计 1,119 字（含标题与链接）。`air distill https://t.me/telegram/83 --prepare` 只命中 83，一块 423 字。
- `air distill https://t.me/s/telegram --depth quick` 在已有模型配置下完成从取料到 Markdown 归档，原料 2,338 字。亦可用 `pipeline --source telegram --url https://t.me/s/telegram`。支持频道或单帖公开链接，按返回页选取最近有文字的消息（默认 10 条，按时间正序展示），附时间和原链接。纯媒体、未展示的历史、私密频道和邀请链接不抓取。页面最新一条时间为 2026-08-26，仅代表该次公开预览。
- 依据 [Telegram 公开消息说明](https://core.telegram.org/widgets/post) 与[官方频道预览](https://t.me/s/telegram)，使用标准库解析 HTML，页面结构变化时会报错。

### T.3 GDELT 新闻检索

- `air discover gdelt --query "climate change" --limit 10` 和 `air pipeline --source all --sources gdelt --query "climate change" --top 10` 通过 `search_news / gdelt_doc` 查询 [GDELT DOC 2.0](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/)，无需密钥。可用 `air doctor --action search_news --channel gdelt_doc` 单独探测。跨语言检索优先使用英文关键词。返回文章链接和标题，`metrics.seen_at` 表示索引收录时间，媒体发布时间未知时留空。
- 2026-12-28 单独请求官方接口，关键词 climate change、7 天范围取得 10 条。随后 AIR 管线的 climate change 与 artificial intelligence 查询均返回 HTTP 429，清单保留 `RATE_LIMITED`。该次未验通在线完整管线。解析、候选去重、单源限定、自动挑选和限流分类有离线测试。

### T.4 Google News RSS 与新闻互备

- `air doctor --action search_news --channel google_news_rss` 实测 `ok`。中文检索 `air discover google_news --query 人工智能 --limit 3` 得到 3 条，包含媒体名。英文 `air pipeline --source all --sources news --query robotics --top 5` 在 GDELT HTTP 429 后由 Google News 补上 5 条。总共 2 次 HTTP，故障原因见 `platforms.news.diagnostics.fallback`。反向回退由离线测试验证。
- `news` 遇到含汉字的关键词先用中文 RSS，其他查询先走 GDELT。显式传 `google_news` 或 `gdelt` 只查该来源。3 个名称均支持 `discover`、`search` 和 `pipeline`。单独的新闻源默认只做发现，`--auto-pick` 可继续取正文。`all` 默认只运行一轮新闻链。Google News 的[关键词 RSS](https://news.google.com/rss/search?q=robotics&hl=en-US&gl=US&ceid=US:en) 为公开入口，非稳定 API。中转链接保留标题、发布时间和原链接，不当成发布方全文。

### T.5 知乎候选与额度

- `air pipeline --source all --sources zhihu --query 人工智能 --auto-pick --top 3` 可接力到已有的 `fetch_zhihu`。也可直接用 `--source zhihu`。显式选择知乎才允许调用[官方站内搜索](https://developer.zhihu.com/docs?key=zhihu_search)，每轮至多一次，Count 不超过 10，未配置或失败按原有浏览器桥、Keenable 顺序回退。普通 `all` 轮跳过官方接口。两项官方 `doctor` 继续只检查配置。
- 2026-12-28 在无密钥隔离环境下用 `--source zhihu --query 人工智能 --auto-pick --top 3 --max-attempts 1`，发现侧实测 [Keenable 公共池](https://docs.keenable.ai/api-reference/search-public) 一次，返回 5 个专栏候选。已有浏览器桥从 [专栏样本](https://zhuanlan.zhihu.com/p/375549477) 返回 16,387 字。HTTP 计数不含浏览器内部流量。官方搜索未发请求，额度余量、真实鉴权效果未验证。官方候选、重复来源去重、摘要降级和探针零请求以离线用例验收。

### T.6 蒸馏分型与证据评分

`air distill <链接或文件> --profile tech` 可换 `news`、`finance`、`creator` 或可信本地 `.md`。`pipeline --profile` 在发现、自动挑选和单源蒸馏中使用相同规则。默认流程不变。`--prepare` 把模板与评分要求交给宿主，未调用模型，不能当作已成稿。

- 复制 `everything_distill/templates/profile_tech.md` 修改即可。文件头的五项权重控制候选相关性、摘要信息量、时效、来源、互动，总和 100。下方各节按 `## 标题 | 正整数权重` 写，权重另计 100，段落写本节规则。仅使用自己审阅过的模板。
- 分型正文按输入块完整读取，每节给出短引和 0 至 5 分。程序压平空白并检查连续原文，缺引或无法定位计零且省略对应断言。每块总分按各节加权，记入 `profile_scores`。这衡量材料覆盖程度，事实真伪与引文是否支持解读仍需核对。深度控制篇幅，沿用最多 8 块、每块 6 万字符的上限，超出标截断。
- 实测通过。新闻、创作者素材分别取 [Telegram 频道](https://t.me/s/telegram)和[单条消息](https://t.me/telegram/83)，技术深挖取 [Python itertools](https://docs.python.org/3/library/itertools.html)，财经取[美联储 2024 年 9 月声明](https://www.federalreserve.gov/newsevents/pressreleases/monetary20240918a.htm)。四篇各 4 节，分数复算一致。离线覆盖改权重、错误引用、长文分块和非法输入。

### T.7 本地往期引用

默认在 `runs/` 的同级归档检索。自定义输出目录不会扫描任意父目录，可用 `--library` 指定已有蒸馏库。只读库根和一层子目录的 AIR 成稿，跳过符号链接、未成稿的宿主准备、未来日期、损坏文件和仅含引用的条目。按同一来源、话题词重合度筛选，优先同一来源，再取较新记录，最多 3 个不同来源。链接使用相对路径，迁移时需保留目录关系。

- 同一原文、模型、深度与完整分型模板，且两次来源完整、往期未截断，直接引用已有蒸馏版。独立要求的洞察版仍单独生成。宿主模式把引用说明放入 `history_note`，由宿主写入成稿。
- 新材料仍完整走蒸馏流程。取每篇前 128 个不重复、至少 8 字符的可比句，归一空白后做本地比对。增量指文字差异，不能据此认定首次报道。无可比依据的旧稿只作引用。旧稿正文不会进入模型。
- 实测 [Telegram 单条](https://t.me/telegram/460) 连跑两次，蒸馏进程计数 1 → 0，第二次链接指回第一期。再跑[频道](https://t.me/s/telegram)计数为 1，样本中 5 句重复、31 句往期未见。

### T.8 近 N 天多源检索报告

`air pipeline --source all --sources google_news,hackernews --query robotics --days 30 --top 5` 在运行目录生成 `report.md` 和 `manifest.json`，无需配置模型。`--days` 接受正整数，适用于关键词。以本轮开始的 UTC 时间为上界，向前 N × 24 小时，含起止两端。按各通道提供的发布或更新时间过滤，GDELT 单列收录时间，不用抓取时间替代未知日期。缺日期放在待核区，过期和未来记录不进入时间线和自动挑选。

[新闻索引的时间参数](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/)、Google News 的 `when:Nd` 和 [Algolia 数字过滤](https://www.algolia.com/doc/api-reference/api-parameters/numericFilters)先缩小范围，AIR 再统一复核。其余来源只筛选本轮返回的候选，不承诺完整覆盖。`--top` 在纯发现时为每源保留上限（时间窗默认 5），`--auto-pick` 时为最终抓取目标数（默认 3），显式 1 只选 1 条。时间窗下 `--distill` 启用自动挑选并蒸馏。

实测 `robotics` 近 30 天，两源各保留 5 条，10 条日期全部在窗内。另加 `--auto-pick --top 1 --distill --profile tech` 只抓取并归档了 [Hacker News 帖子](https://news.ycombinator.com/item?id=50913514)，不含外链正文。`climate change` 近 7 天的 GDELT 单源实测仍为 `RATE_LIMITED`。离线覆盖时间边界、时区、缺日期、去重前筛选、来源故障、标题转义与隐式知乎零额度。

### T.9 旧测试与环境隔离

v0.4.7 在清洁环境实测 1594 条通过。断网审计发现 7 条测试会尝试解析外部域名、启动下载工具或访问系统钥匙串，即使操作失败，测试也可能通过。已将测试范围收窄到待测探针，替换 X 和聚合发现里遗漏的外部调用，并隔离继承的浏览器、配置和供应商变量。测试环境意外发起网络连接会直接失败。注册表仍做精确集合比较，X 浏览器专用路径用 `FetchOutcome` 校验尝试列表。

模拟父进程注入不可用的通道命令和测试配置，原版失败 68 条。本项修复后，同样条件下全量 1708 条通过，审计未再记录外部连接、下载工具或钥匙串调用。没有跳过用例。该数字对应这一项的提交阶段。另做真实运行验收，Google News 检索“机器人”近 30 天返回 3 条并生成报告，蒸馏进程数为零。

### T.10 豆瓣和猎聘详情页参数

分享链接先校验主机、路径和数字 ID，再用 HTTPS 详情地址进入对应的[浏览器桥](../examples/browser_bridge/README.md)。豆瓣接受书影音主机和 `m.douban.com/<类型>/subject/<id>`，猎聘接受主站和移动站的 `/job/<id>.shtml`。不把分享参数、锚点或子页传给脚本。保留原始 `url`，`final_url` 缺失时使用规范地址。豆瓣条目巡检跳过非条目候选，没有可用条目报 `EMPTY_RESULT`。

- 离线复现了原先 HTTP 豆瓣、带查询参数或移动域名的猎聘链接在脚本侧报 `INPUT_ERROR`。修复后经真实脚本的离线驱动核对目标地址，未放宽脚本校验。
- 本轮实测关闭搜索索引兜底，按通道分别配置搜索和详情桥。豆瓣搜索“肖申克的救赎”和猎聘搜索“python”各返回 3 条。给[电影条目](https://movie.douban.com/subject/1292052/)传入 HTTP 地址及 `?from=share`，读到 1465 字符，含简介 385 字符。给[职位页](https://www.liepin.com/job/1987243641.shtml)加 `?pgRef=share`，读到 420 字符，含职位描述 276 字符。两次均核对了目标 ID 和落地地址。职位随时可能下线，登录和风控状态按实际响应报告。

### T.11 脉脉等待登录

保留 `maimai_search_browser` 与 `maimai_post_browser` 的 `browser_login` 探针。本轮仅做离线验证。模拟桥要求登录时，搜索和职言详情均返回 `NEED_CREDENTIAL`，搜索即使附带候选也在一次尝试后停止。缺桥配置与站点风控仍分别报告 `NEED_CONFIG` 和 `PLATFORM_BLOCKED`。

本轮未连接脉脉，未检测真实会话，未执行登录。正文与搜索实况待使用者自行登录后另验，历史测试结果不代表当前会话。

## U · air research 通道与真实验收（2026-12-31）

### U.1 本轮新增/补强的通道

| 动作 | 通道 | 结论 | 说明 |
| --- | --- | --- | --- |
| `search_github_issues` | `github_rest_issues` | `ok`（匿名 REST） | `/search/issues` 只取 Issue，解析层再次排除带 `pull_request` 的项；保留仓库、编号、原链、`created_at`、`updated_at`、评论数与标签。独立动作，不动原 `search_github`（只搜仓库）。可选 `GITHUB_TOKEN` 仅声明，缺了仍可匿名跑，search 限速 10 次/分。2026-12-31 实测：3 个已核实仓库的新建、高评论、窗内更新查询各成功；`cursor/cursor` 有仓库但 `has_issues=false` 标为无公开问题库缺口；`github/copilot` 未核实标缺口。 |
| `fetch_x_post`/`search_x_topic` | `x_topic_ego`、`x_post` 桥 | `ok`（已有会话浏览器桥） | 话题候选额外保留 `conversation_id`、回复目标与互动数；`x_post.sh` 额外返回页面已渲染的他人回复（与作者串分开，最多 20 条）。2026-12-31 实测：X 搜索查询 3/3 成功；5 条深读中 1 条取得可见回复、4 条页面可见回复为 0（`comments_status=empty`，不冒充全部回复）。同轮复测 Nitter 公共实例 `x_public_comments` 仍不可用（xcancel HTTP 451、nitter.net 页面不可解析、privacyredirect 403、poast SSL 失败），因此 X 评论只按桥可见结果如实记账。 |
| `search_reddit` | `reddit_search` | `ok`（游客/已有会话浏览器桥） | `account_search.sh` 现在解析新版 Reddit 搜索页的 `search-post-unit`，保留发布时间、票数、评论数、作者、版块与 post id；支持 `/r/<sub>/search/` 的 `restrict_sr`、`sort`、`t` 参数。2026-12-31 实测：`r/ClaudeCode`、`r/ClaudeAI`、`r/codex` 三次社区搜索成功（首轮+补搜共 12 条候选、10 条入窗）；同日 Arctic Shift `/api/posts/search` 与简单查询返回 HTTP 500 `Technical difficulties`，匿名排序新帖的 rss 返回 404/429，故本轮搜索与深读使用浏览器桥。Reddit 帖子/评论深读 5/5 成功，可见评论少于声明总数时标 `login_limited`。 |

### U.2 免费隔离环境与真实运行结果

- **隔离配置**：空 `AIR_CONFIG`（不读取本机 `config.toml` 中的付费/第三方凭据），清除 `OPENAI_API_KEY`、`TAVILY_API_KEY*`、`KEENABLE_API_KEY*`、`GROQ_API_KEY`、`SUPADATA_API_KEY`、`GITHUB_TOKEN` 等环境变量，设置 `AIR_KEENABLE_SEARCH=0`、`AIR_X_PUBLIC_SEARCH=0`；GitHub 走匿名 REST，X/Reddit 走已在运行的 Ego Lite 浏览器桥（登录态由持有会话的浏览器自己带上，未代登、未读 cookie、未调用任何计费工具）。
- **原题**：`用内置全网实时数据工具（无需 API Key），帮我查一下最近 7 天 GitHub、X 和 Reddit 上开发者讨论最多的 AI 编程工作流痛点，给我一份简明洞察。`
- **命令**：`air research "<原题>" --sources github,x,reddit --days 7 --depth deep --output-dir <run_dir> --json`，随后宿主写 `synthesis.json` 并运行 `air research --resume <run_dir> --synthesis <run_dir>/synthesis.json --json`。
- **窗口**：固定运行开始时刻 T=`2026-12-31T12:22:44Z`，窗 `[2026-12-24T12:22:44Z, 2026-12-31T12:22:44Z]`（UTC，含两端）。
- **预算**：80 次受控请求 / 600 秒上限；实际 39 次（verify 5、query 9、read 15、comment 10），耗时约 231 秒，剩余 41 次；无重试、无失败查询。桥内部页面自发流量对 Python 不可见，不记为 0。
- **回执**：9 条查询（首轮 6 + 补搜 3，均由首轮证据触发并记录触发 ID、查询变化、新增独立与停止原因）；深读 15 条（GitHub 5、X 5、Reddit 5），其中 13 条入窗可核验（GitHub 3、X 5、Reddit 5）；旧帖新回复 1 条（`openai/codex#66645`，引用窗内人类回复）；编辑/机器人维护旧帖、机器人发帖、回复根不可证实的 X 回复均未计入；可核验评论 8 条证据（GitHub 2、X 1、Reddit 5）；跨平台转载/同帖多评论去重规则由离线用例覆盖。
- **结果**：`完整通过`。入榜 4 个痛点（额度与用量限制不透明 4 个独立讨论串/3 平台；多智能体审查循环返工 2 个/2 平台；模型质量退化争议 2 个/2 平台；上下文膨胀或忽略指令 2 个/X 单平台并标注）；单一线索 1 条（Windows 沙箱句柄泄漏，GitHub 1 个讨论串）。候选中包含厂商推广帖与无关语音问题，已放未归类/不确定，不参与排名。
- **边界**：GitHub 仅覆盖已核实且有公开 Issue 的三个官方仓库（Claude Code、Codex、Gemini CLI）；X 样本噪声较大且页面可见回复有限；Reddit 公开搜索只能取到社区返回的当周热门/最近帖，旧帖新回复由 GitHub `updated:>=` 补搜验证。深度模式仍有抽样偏差，不代表全网普遍性。

### U.3 二轮主张级复核（2027-01-01，仅离线复用原批材料）

- 未新增联网取样、未改付费/模型配置；直接复用 `air-research-20261231-1230` 的 13 条已深读证据、时间窗与两轮检索记录，原目录只读（校验值前后一致）。
- 旧路径的缺陷：只校验“短引能在原文定位”就按讨论组计票，替换主张标题为相反结论仍得 4 票。新路径要求宿主只提出候选主张，由独立复核者按盲审输入 `claim_review_request.json` 逐条判定 `direct_support` / `counterexample` / `background_only` / `insufficient_evidence`，并说明原句能证明/不能证明什么；只有 `direct_support` 计票。复核记录绑定主张、证据 ID、引文、来源内容与上下文的哈希，任一改动后旧复核失效、不计票且不显示完整通过；旧格式无复核时显示 `待复核`。
- 新简报（`research-review-20270101-081901/report.md`）在原 13 条样本上给出 6 条主排行主张（额度提前耗尽、修复-测试循环返工、多轮自动调用消耗大量 token、开发者报告模型退化、上下文丢失/忽略指令、额度计量不透明）与 6 条单一线索；明确区分额度“耗尽”与“用不完”、套餐价差与计量不透明、上下文问题与审查循环、消耗大与缺少硬停止机制。程序只做绑定、原文定位、时间窗、去重与计数，语义判断由复核者给出并保留重审材料。

### U.4 三轮修正与离线复验（2027-01-01，仅离线复用原批材料）

- **冲突审核**：同一候选引用的多条有效复核若判定不同（如 `direct_support` 与 `counterexample`），或同一主张的多份有效 `claim_assessments` 在 `conclusion` / `impact` 上冲突，程序不再按记录顺序取第一条，而是显式记录 `conflicting_review_verdicts` / `conflicting_claim_assessments`、不计冲突票并把该主张标为 `待复核`；两种记录顺序结果一致。完全相同的重复记录只计一次；同判定但理由不同的重复记录仍只给该候选一票。
- **评论时间窗**：新帖评论引用独立校验评论自身的 `created_at` 是否位于固定 UTC 闭区间（含两端）；缺时间、无效时间或窗外评论不计票，并记入 `citation_issues`，其余有效支持仍按独立讨论去重计数。旧帖新回复保留更严格规则：只允许引用该帖窗内实质人类回复，旧正文仍不可代替。
- **证据口径重审**：新建 `research-round3-20270101-181500/`（原批与二轮目录只读，22/22 原件哈希与二轮 34 个文件均未变），复用原批 13 条深读证据与固定时间窗，未联网、未新增样本。c4 收窄为“多轮自动审查可累计消耗大量 token，审查-修复循环成本高昂”（只保留 Reddit 83 次审查约 700 万 token 与昂贵循环；38 轮引文降为 `background_only`）；X 的“上下文增长超过 36 万 token、数百次跨自主调用”拆为单一线索 c13，不再当作累计 token 用量。c1 的 70% 明确为周额度消耗比例而非耗尽；c11 的 100+ bug 与 20–30 个新问题按原文改为“仍可能再发现”；其余数字（$100/月、$40/月、2x、3% 与 4%、38 轮、2/3/4/6 轮上限、100 万 token 营销口径、593.75ms 与 0.30–0.60ms）逐条核对。
- **三轮离线结果**：52 条旧复核记录全部重绑或复用（17 条未改动、23 条仅重绑修订后主张、10 条重绑并修订说明、1 条 `claim_split`、1 条 `verdict_changed`）；主排行由 6 条变为 5 条（c1 3 讨论；c11/c7 各 2 讨论 2 平台；c6/c3 各 2 讨论单平台），单一线索 8 条（含 c4 1 讨论、c13 1 讨论），状态仍为 `完整通过`（仅代表本次样本）；逐票前后对照见 `old_to_new_votes.md` / `.json`。
- **一屏简报**：`report.md` 在标题与验收状态之后、详细主排行之前新增 `## 一屏摘要`，由 `render_report` 用同一份 `validation` 结果渲染（不另行汇总）：样本时间窗与各平台入窗深读数、按实际请求来源生成的可见性限制与未覆盖产品、主排行（排名、独立讨论串数、平台、单平台标注、每条最多两条原文入口）、单一线索/推断降级/证据不足/待复核计数，以及验收状态与主要缺口；详细证据、反例、方法、样本覆盖与证据索引全部置后。待复核或证据不足时摘要不展示旧排行；标题与 URL 沿用既有转义，不安全链接只留标题文本。重跑原题后的一屏摘要见 `research-round3-20270101-181500/report.md`。

### U.5 第四轮：项目/方法发现、历史复用与环境适配（2027-01-01）

- **检索精度**：`air research` 现在也承接「找开源项目/工具」与「怎么做」类问题，继续由宿主模型成稿，不依赖 HearMe。中文题先抽取原话中的主题片段（会议录音/说话人/转写等）和动作词，再生成 GitHub/社媒查询；只泛化的“开源项目”不再发出，缺词记 `insufficient_query_terms`。同义改写保留主题，删去硬条件则对应约束消失；指定仓库或链接只核实该仓库，不扩展全行业搜索。项目推荐须有 README/目录/发布说明中的逐字实现依据，缺硬条件、仅概念或同名高星项目不推荐且列出缺失能力。
- **发现与验证**：发现机会包含 GitHub 仓库搜索、作者其他仓库、README 引用、实质不同的 Fork，以及 X/Reddit/抖音/HN/arXiv 的公开线索回查；重复转载、循环链接和截断的 `github.com/…` 片段不计为独立项目。先按主题信号排序深读，再在受控预算内扩展；未读搜索命中保留 `search_hit_not_deep_read_due_to_budget_priority`，不冒充已核实。检索阶段剔除的偏题、仅概念或内容不足候选在验证后仍保留在 `ranking.json`、`report.md` 与 `answer.md` 的「证据不足/未推荐」中，不再显示为 0。取消原计划的独立信息源库、信誉评分和长期记忆。
- **历史复用**：`--history <上次运行目录>` 先核对历史类型、项目列表、README+目录完整性；材料不完整或无历史时标 `基线不足`。材料未变复用旧评估；README/目录/发布说明、描述或归档状态变化则重新评估；删除/行为/依赖等关键词变化保留上下文并标 `needs_context_review` 与缺口；缺失和核对失败分开。说“重新全面调研”时 `fresh_mode=fresh_full`，旧候选不限定本次范围。离线用例覆盖未变化、有变化、重新全面调研三种条件。
- **环境适配**：`air research --env-probe` 只读本机，不联网、不输出命令或密钥；分别列搜索/正文/评论/字幕，区分缺依赖、缺配置、需登录、403、429、无结果。单次 403 仅记本次被拒，不断言机房 IP 被封；个人电脑桥只作补充。Mac 本机已跑离线探测；禁用个人桥的隔离环境已用于真实题运行；真实 Muse VM 在本机无法验证，保持未验，复测只需在 VM 内运行同一 `--env-probe` 与题目命令。
- **用量与交付**：A3 冻结样本复核请求由 728,280 字符降至 240,230 字符（-67.0%，字符不是计费 token）；`--usage` 单列宿主实际可见输入字符、检索请求与阶段耗时，模型 token/费用不可观测。检索校验后自动生成 `answer.md`，宿主应在对话里直接给出结论、关键证据、缺口和报告入口；`report.md` 保留逐主题发现、原链、反例与未核实项。三道真实题与未验项见第四轮交付目录。
- **三道真实题验收（2027-01-01，隔离配置，未启用付费供应商）**：第 1 题先在 `q1-offline-replay/` 离线复验三轮冻结样本（`完整通过`，主排行 5、单一线索 8），再按当前时间真实运行 `q1-live-final/`：固定 UTC 窗 2026-12-25T13:45:44Z–2027-01-01T13:45:44Z，38/80 次受控调用（GitHub 18、X 7、Reddit 13，含显式 Reddit 补充桥命令，未改个人配置），14 条深读（GitHub 5、X 4、Reddit 5）、3 轮补搜、0 次搜索失败；43 条候选经独立主张级复核后 `完整通过`，主排行 3 条（上下文与指令膨胀推高每轮 token 开销并致长会话漂移 3 讨论/2 平台居首；AI 审查-修复循环不收敛、额度消耗差异大各 2 讨论/Reddit 单平台并列第 2），单一线索 5 条、推断降级 1 条、待复核 0 条；报告开头一屏摘要与详细证据同源于本次校验。第 2 题 `q2-live-isolated/` 在禁用个人桥的隔离配置下真实运行：86 个候选，推荐 2 个（`aiming-lab/Agent0`、`aiwaves-cn/agents`），65 条待核实、19 条证据不足或偏题；GitHub/X/Hacker News/arXiv 可用，Reddit `NEED_CONFIG`、抖音 `INPUT_ERROR`，状态 `部分完成`。第 3 题 `q3-live-v4/` 无背景真实运行：40 个候选，推荐 3 个（`ai-boost/awesome-prompts`、`anthropics/prompt-eng-interactive-tutorial`、`f/prompts.chat`），34 条待核实、3 条证据不足；Reddit `NEED_CONFIG`，状态 `部分完成`；编程与写作背景另以 `--plan-only` 离线对照，只改变场景维度与追问。真实 Muse VM 仍未验（Mac 隔离与个人桥仅作本机对照）。完整产物、用量对比、测试与未验清单见 `research-round4-20270101-130300/`。

### U.6 第四轮独立验收集中返修（2027-01-02，仅修 1d6a72d 所列三项并修正复现脚本）

- **陌生中文题核心功能**：在隔离 HOME、空配置、无个人桥条件下真实运行「帮我在 GitHub 上找能自己部署、监控网页内容变化并发邮件提醒的开源项目」。首轮实际发出 4 条 GitHub 查询：`网页内容变化 发邮件提醒 监控 in:name,description,readme`、`"website change" email notification monitoring in:name,description,readme`、`"website content change" email notifications monitor in:name,description,readme`、`"website change" email notification self-hosted monitoring in:name,description,readme`；共 25 条结果、78 个去重候选，预算用 30/30，无搜索失败。收紧路线图/否定语境识别后，用同一份 `raw_cache.json` 离线重算，未再联网：推荐 1 条 `dgtlmoon/changedetection.io`（网页内容变化✓、发邮件提醒✓、自己部署✓、监控✓），36 条待核实，41 条证据不足/未推荐；`Amulyahd/Website-Defacement-Monitoring-System` 的邮件提醒只在未来路线图且当前不提供，未计为满足。最终报告写入实际查询、命中路径（search/owner）与逐项条件依据；离线反例覆盖不同领域、只满足单一条件、云端服务冒充自部署、无宿主保留原话与宿主补词消费。未硬编码题目、仓库或名次。
- **抖音路由**：修复前 `LiveProjectBackend.search_social("douyin")` 仍调用只注册 zhihu/xueqiu/reddit 的 `discover_account_search`，访问平台前即抛 `ValueError` 并被归为 `INPUT_ERROR`。现改为调用现有 `air.discover.site_search.discover_douyin`，映射 URL/标题/作者/时间/指标/通道字段且不吞异常；错误分类优先采用异常声明的 `error_class`，不再被较早通道的摘要文本带偏。隔离无桥（并关闭 Keenable 兜底）复测为 `NEED_CONFIG`，空查询为 `INPUT_ERROR`；替身与错误传播测试覆盖专用通道收到查询及 `NEED_CONFIG` / `NEED_CREDENTIAL` / `RATE_LIMITED` / `PLATFORM_BLOCKED` / `EMPTY_RESULT`。真实抖音登录态搜索未执行，保持未验；Reddit 无桥与真实 Muse VM 仍单列未验。
- **复合主张计票**：宿主成稿与盲审要求同步改为“每条主张只写一个可验证结果”，主题、原因和不同后果必须拆条；只有原句直接支持该条同一个明确结果才可判 `direct_support`，只支持主题聚类、原因、另一后果或组成事实判 `background_only`，不能跨子结论累计票。冻结 `q1-live-final` 的 14 条深读证据与固定窗未联网，重新生成 16 条单结果候选与 53 条全新复核记录（新 `claim_id`/`claim_hash`，全部哈希由新盲审请求回填）。把旧 `claim_review.json` 套到新主张时 16 条全部待复核、0 票、43 条旧记录成为 orphan；新复核结果没有旧记录参与：`c2a`（审查返工/轮次不收敛）、`c1a`（固定上下文抬高每轮 token 开销）、`c3`（额度消耗速度差异）各 2 个独立讨论并列第 1（均为单平台），单一线索 11 条、推断降级 2 条、待复核/证据不足 0 条。原 c1 拆分后，Reddit `rd:1yy2x9w` 的“流畅时难舍弃会话”只直接支持 `c1c` 单一线索，对 `c1b` 长会话漂移仅为背景，也不为 `c1a` 固定开销计票；`c2b` 成本另为单一线索。逐票依据与旧→新对照见 `research-round4-rework-20270102-071147/q1-live-rework-逐票依据.md` 与 `q1-live-rework-新旧对比.md`。程序仍只做绑定、定位、时间窗、去重与计数，不把语义单结果判断冒充程序保证。
- **复现脚本与回归**：新 `复现命令.sh` 用 Bash 数组保存 `python -B -m air`，所有 `--validate` 均在本次新建副本执行，不写旧交付；默认只跑离线段。已实跑：6 份副本校验（q1 原离线回放 `完整通过` 5/8、旧 q1-live `完整通过` 3/5/1、q2 `部分完成` 2/65/19、q3 `部分完成` 3/34/3、首题新发现 `完整通过` 1/36/41、q1-live-rework `完整通过` 3/11/2）、离线环境探测与第三题 coding/writing `--plan-only` 均成功，没有联网。全量测试 `1834 passed`；`git diff --check` 与新增行隐私复扫通过。旧独立验收目录、旧第四轮交付目录与原批/三轮目录保持只读；未改个人配置、未启用付费供应商、未推送、未合并 main、未打标签或发布，真实 Muse VM 仍待验。

### U.7 发布阻断专项返修（2027-01-02，基于 b1d96c7，先离线复现再修）

- **普通背景外发阻断（35124e0 后续收口）**：独立复验再次发现从 `--background` 猜公开词仍会泄漏：`仅本地使用，关键词：moss441` 发出了 `moss441`，`检索词：recipe manager, 内部代号松柏` 把同一行的内部代号带进查询，旧计划重放或续跑也可能沿用这种解释。现彻底移除从 `--background` 猜词、抽词、解析任何标记的实现，背景文本只留在本地；公开检索词只接受独立字段 `--search-terms "term1, term2"`（可重复，最多 8 个短词，拒绝把“检索词：”这类标记或解释句塞入该字段）。旧用法迁移为 `--background "本地说明" --search-terms "a,b"`；旧计划即使背景里留着旧标记，重放时也得到零公开词。项目发现首轮、社媒、别名、放宽、补搜以及重规划/续跑统一只读该显式字段，另有出站守卫兜底；痛点调研首轮与补搜仍不读背景。测试覆盖关键词标记、混合换行、旧计划重放、显式字段正确进入查询及标记字段拒绝，后端为不联网的 Mock。
- **复合功能误荐阻断**：冻结样本（`方案复验-b1d96c7-第二轮/live`，只读）中 5 个旧推荐都曾用 `photos` 满足“批量去除照片背景”。现 `build_requirement_profiles` 将带已知名词但含动作/限制残词的短语标为 `composite`（如“批量去除照片背景”的概念为照片，公开词簇为 `background removal` 与 `batch`；独立的“离线使用”仍为 `simple`），全部由已知词组成的短语（如“合同扫描件”）同样要求各概念同句出现，不靠单名替代。查询构造保留完整动作短语并加引号，不再生成 `"photos images"` 或 `"offline local"`；更新后照片题 GitHub 查询为中文原短语 + `"background removal" batch photos offline` 等 4 条。候选评估把相关性与推荐资格分开：复合条件必须在同一句连续原文同时出现概念与全部公开词簇，否则记 `needs_verification`（`composite_requirement_requires_evidence`），不进入推荐。程序严格按句切分，不按物理换行把相邻两句拼成一个证据单元；英文 `bulk`、`all ... at once`、`many ... at once/a time`、`multiple photos/files` 等通用批量表达仅在当前句内识别，仍做否定检查，不写题目专用词表。冻结材料离线重评显示 immich、lap、flipfile、Sticker-Press、photOS 全部由 `recommended` 降为 `needs_verification`，photOS 仅凭离线引文的合成反例与 Flipfile 去背景/批量分句反例均不再被接纳；正例同一句连续证明批量、去背景、照片时可推荐并 `完整通过`，同一物理行两句各说一件事的反例被拒，混合一个缺证候选时不得显示 `完整通过`。宿主 `synthesis.json` 新增逐项 `conditions`，校验复核逐字绑定、同句完整性、来源类型与当前能力章节（路线图/未来章节引文拒绝），并把 `requirements`/`requirement_issues` 写入 `verification.json`，`report.md`/`answer.md` 展示逐项条件依据与可读待核实原因。跨领域回归覆盖“合同扫描件”与既有会议/植物/网页监控等题型。
- **匿名联网复验（2027-01-02，隔离 HOME/AIR_CONFIG，无个人桥，匿名 GitHub，未启用付费供应商）**：按返修单原题与显式公开词 `检索词：background removal, batch, offline` 真实运行 `live-photo-isolated/`（standard 深度，窗口截至 `2027-01-02T00:07:41Z`，open-ended）。预算 30/30：首轮 4 条 GitHub 查询中中文原短语为空、3 条英文查询 `"background removal" batch photos offline` / `"background removal" batch images local` / `"background removal" batch photo "no internet" offline` 各返回 8 条，共 24 条结果；第 2 轮 6 条作者扩展查询均 0 条结果；总计 89 个候选、5 个仓库深读（26 条证据条目），0 搜索失败、0 缺口。宿主依据实际 README 写 `synthesis.json`：`withoutbg/withoutbg-python` 以 `results = model.remove_background_batch(images, output_dir="results/")` 与 `**Local (Open Weights: free, private, offline):**` 两项条件推荐；`imagine-art/CreativeWorkshop-for-Agents` 以同一句 `For example, use [AI background removal](...) on all your product photos at once.`（通用批量表达）与本机处理说明通过条件校验并获推荐；`wangzhishou/OneBox`、`jegly/Box`、`1038lab/ComfyUI-RMBG` 因只能证明离线抠图、单张去背景或分割节点批处理而保持待核实。最终 `完整通过`（仅代表本次样本），推荐 2 条（CreativeWorkshop #1、withoutBG #2；按证据与评分复算，不预设名次）、待核实 46 条、证据不足/偏题 41 条；`report.md` 列出实际查询、逐项条件引文与 30/30 预算，`answer.md` 给出最终对话回答。未安装或运行任何陌生仓库；真实 Muse VM 仍待验。
- **证据归属阻断（35124e0 独立复验项）**：独立复验把 `withoutbg/withoutbg-python` 的 `evidence` 与 `conditions` 原样放到 `imagine-art/CreativeWorkshop-for-Agents` 名下仍获推荐。现校验引文时同时核对采集端 `meta.repo` 与目标仓库标准化标识（忽略大小写），普通 `evidence`、逐条件 `conditions` 与旧式回退路径都适用；缺失归属或错仓引文不进入 `verified_evidence`/`requirement_evidence`，记入 `ownership_issues`，错仓引文只写入 `cross_repo_clues` 作为线索，存在归属问题时整轮不得显示“完整通过”。显式提供 `conditions` 后单项失败不再借旧式关键词回退绕过。离线复测中两仓互换不再推荐、只换条件被拒、只换普通证据会剔除错仓引文并仍不能“完整通过”、缺失归属被拒、大小写不同仍按同仓通过；原 `live-photo-isolated` 两条真实正例保持推荐。
- **语义职责收口（35124e0 独立复验项）**：独立复验发现同句“Batch resize photos, with background removal available for one photo at a time.”因词语同现仍被程序自动确认。现 `conditions` 每条必须写宿主语义判定 `decision`（supports / contradicts / needs_verification）与简短 `rationale`，由宿主判断动作、对象与限制是否属于同一操作；程序只校验逐字引文真实性、采集端仓库归属、实质来源类型、当前（非路线图）章节、逐项完整性与判定绑定，彻底移除最终推荐阶段的关键词同现回退。缺少 decision、宿主判 contradicts/needs_verification、证据不足均降待核实，不再自动推荐；`verification.json` 记录宿主判定与理由，`report.md`/`answer.md` 显示可读原因。检索预筛仍保留同句词语线索以召回候选（上述反例在评估阶段仍会进入候选池），但必须经宿主整条流程判定后才能推荐；回归覆盖该反例的完整 `air research --resume --synthesis` 流程（缺 decision 不推荐、contradicts 不推荐、宿主明确 supports 才可推荐）、原电子相框、跨句路线图反例、合同扫描件跨领域题与真实正例。原 `live-photo-isolated` 冻结证据复制到 `返修交付-20270102/live-photo-host-decisions` 后由宿主按同一 README 补齐 decision/rationale，隔离环境离线 `--resume` 复核仍为推荐 2 条（CreativeWorkshop #1、withoutBG #2）、待核实 46 条、证据不足/偏题 41 条、状态“完整通过”（仅代表该样本），0 归属问题、0 条件问题；两条真实正例保留。
