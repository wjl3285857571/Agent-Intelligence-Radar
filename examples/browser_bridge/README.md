# 浏览器桥：协议与示例

这个目录里是**参考实现**，不是 AIR 的依赖。需要登录态的通道（X 搜索、抖音、微博、知乎
问题页…）由使用者自己的浏览器提供登录态，AIR 只调用一个遵守下面协议的可执行程序。

## 用 AIR 自带适配器（不需要 Ego Lite）

AIR 自带两个适配器，遵守下面同样的协议（stdin 收 JS、stdout 一行 `__AIR_JSON__{...}`、
失败非零退出）：

| 模式 | 干什么 | 登录态从哪来 | 要装什么 |
|---|---|---|---|
| `playwright`（默认） | Playwright 起一个**专属浏览器 profile**（默认 `~/.air/browser-profile`） | 在这个 profile 里登录一次，长期复用 | `pip install playwright && playwright install chromium` |
| `cdp` | `connect_over_cdp` 接管**你自己已登录的浏览器**（默认 `http://127.0.0.1:9222`） | 你日常浏览器的登录态 | 浏览器以 `--remote-debugging-port=9222` 启动 |

第一次用先跑一次引导（`1` 专属浏览器 / `2` 接管已登录 / `3` 为什么默认不读 cookie）：

```bash
python -m air login zhihu          # 平台名或登录页 URL；非交互环境加 --mode playwright|cdp|import
```

然后把桥指过去（两条等价，任选一条）：

```bash
export AIR_BRIDGE_CMD="$(python -m air.bridge command)"   # 按下面的三级优先算出来
export AIR_BRIDGE_CMD="python -m air.bridge run"          # 或直接指定内置适配器
```

`python -m air.bridge command` 的解析顺序：

```
AIR_BRIDGE_CMD / AIR_BRIDGE_BIN               环境变量，最高优先
  → ~/.config/air/config.toml 的 [browser]    mode = playwright | cdp | custom-bridge
    → 默认 playwright（内置适配器）
```

配置模板（放仓库外）：

```toml
[browser]
mode = "playwright"        # playwright | cdp | custom-bridge
profile = "~/.air/browser-profile"
cdp_url = "http://127.0.0.1:9222"
# channel = "chrome"       # 用本机 Chrome，而不是 Playwright 的 Chromium
# command = "..."          # mode = "custom-bridge" 时用
```

没装 Playwright 时桥报 `NEED_CONFIG`，文案就是安装命令，不会给 traceback。

### Playwright 适配器

```bash
export AIR_BRIDGE_CMD="python -m air.bridge run"
bash examples/browser_bridge/keyword_search.sh 'https://www.douyin.com/search/咖啡'
```

- profile 默认 `~/.air/browser-profile`；用 `AIR_BROWSER_PROFILE` 或 `[browser].profile` 换位置。
- 默认用 Playwright 自带的 Chromium；想用本机已装的 Chrome 就设
  `AIR_BROWSER_CHANNEL=chrome`（或 `[browser].channel = "chrome"`），省掉
  `playwright install chromium` 那次下载。
- 脚本里的 `node:fs` 暂存读取由桥进程内联成字符串：页面本身拿不到本地文件系统。
- 脚本跑在**驱动页**（about:blank）里，读写真实页面请一律走 `page.evaluate(...)`；
  脚本里直接写 `document` / `location` 拿到的是驱动页，不是内容页。

### CDP 适配器

```bash
# 先以调试端口启动浏览器（Chrome 136 起默认 profile 不允许开调试端口）
open -na "Google Chrome" --args --remote-debugging-port=9222 --user-data-dir=/tmp/air-cdp-profile
export AIR_BRIDGE_CMD="python -m air.bridge run"
export AIR_BROWSER_MODE=cdp        # 或 [browser].mode = "cdp"
bash examples/browser_bridge/account_search.sh 'https://www.zhihu.com/search?type=content&q=%E5%88%86%E5%B8%83%E5%BC%8F%E7%B3%BB%E7%BB%9F'
```

- 桥自己开两个临时标签页（驱动页 + 内容页），跑完只关这两个；不动你原本的标签页，
  也不关你的浏览器。
- 只转发 `Network.enable` / `Network.disable` / `Network.getResponseBody` 三个 CDP
  方法；不读 cookie、不复制 profile、不写任何凭证。

## 协议三句话

1. **stdin 收 JS** —— 一段 JS 从标准输入喂进来（不通过 argv、不靠环境变量传动态参数）。
2. **stdout 出一行 JSON** —— 只认 `__AIR_JSON__` 前缀的那一行，其余输出忽略；诊断写 stderr。
3. **失败非零退出** —— 退出码非 0 + stderr 说人话，调用方据此报结构化错误，不假装成功。

## 怎么接自己的浏览器

```bash
# 方式一：AIR_BRIDGE_CMD —— 整条命令，最高优先，不会再追加任何 argv
export AIR_BRIDGE_CMD='node my-playwright-bridge.mjs'
# 或对着已经开着的 Chrome 打 CDP
export AIR_BRIDGE_CMD='node cdp-bridge.mjs --port 9222'

# 方式二：AIR_BRIDGE_BIN —— 只换可执行文件名，按 `$BIN nodejs` 调用，JS 仍走 stdin
export AIR_BRIDGE_BIN=my-bridge
```

解析顺序（脚本这一层）：`AIR_BRIDGE_CMD` → `AIR_BRIDGE_BIN` → 默认
`python3 -m air.bridge run`（就是上一节那个 AIR 自带适配器：仓库里直接可用，不用装任何外部桥）。
`AIR_BRIDGE_CMD` 里写什么就用什么；`AIR_BRIDGE_BIN` 只换可执行名，调用形如 `$BIN nodejs`。
找不到可执行文件时 `air_bridge_run` 会在 stderr 写明缺什么、两个覆盖变量怎么设，并退出 127。

**参考实现（可选，不是依赖）**：Ego Lite 的 `ego-browser` —— 设 `AIR_BRIDGE_BIN` 指到它
就能接回来；脚本和 Python 侧都不假设它存在。

## 两层变量的区别（别混）

| 变量 | 收什么 | 谁用 |
|---|---|---|
| `AIR_BROWSER_CMD`（及 `AIR_BROWSER_CMD_DOUYIN_DETAIL` 等通道级变量） | **URL 走 argv 最后一个参数**，stdout 一行 JSON（`{"text":...,"complete":true}` 这类） | AIR 的通道驱动层：`fetch_x_post` 兜底、以及下面那些 `*.sh` 脚本 |
| `AIR_BRIDGE_CMD` / `AIR_BRIDGE_BIN` | **JS 走 stdin**，stdout 一行 `__AIR_JSON__{...}` | `*.sh` 脚本内部（`bridge_common.sh` 的 `air_bridge_run`） |

`ego.mjs` 属于第一层的一个小适配器：它接收 URL、把你配置的外部提取命令的输出转成 AIR
的 JSON 契约。任何满足契约的命令都可以替换它。

Configure your own extraction command through `AIR_BROWSER_BRIDGE`, then expose the example as the AIR driver:

```bash
export AIR_BROWSER_BRIDGE="your-browser-extraction-command"
export AIR_BROWSER_CMD="node examples/browser_bridge/ego.mjs"
python -m air fetch "https://x.com/user/status/123" --json
```

The command must emit one line such as:

```json
{"text":"...","final_url":"https://x.com/...","complete":true,"login_required":false,"truncated":false}
```

This example does not perform login, read credentials, or export cookies. Replace it with your own bridge and preserve those boundaries.

## Bridge protocol (what a bridge has to implement)

The `*.sh` scripts here never call a browser directly: they go through one entry
point, `air_bridge_run` in `bridge_common.sh`. A bridge is **any** executable
that speaks three rules:

1. **Input** — the JS snippet arrives on **stdin** (one heredoc, nothing else).
2. **Output** — **stdout** carries exactly one line of the form
   `__AIR_JSON__{...}`: the marker followed by a single-line JSON object
   (`air_extract_json` takes the last marked line). Other stdout noise is
   tolerated and ignored; real diagnostics belong on **stderr**.
3. **Failure** — a **non-zero exit code** plus a human-readable message on
   **stderr**. The script then emits its own error payload
   (`{"error_class": ..., "reason": ...}`) instead of pretending success.

The bridge gets **no URL on argv** and cannot rely on the environment: the
scripts stage every dynamic value (URL, caps) in a private `0700` temp dir that
the JS reads back with `node:fs` — see `air_input_dir` / `air_input_write`. A
bridge that runs the snippet inside a real page only has to provide the runtime
the snippets assume (`taskSpace`, `page`, …), or answer with its own JSON.

### Choosing the implementation

```
AIR_BRIDGE_CMD   full command line, highest priority — no extra argv is appended
  → AIR_BRIDGE_BIN   executable name only, invoked as `$AIR_BRIDGE_BIN nodejs`
    → default        `python3 -m air.bridge run` (AIR's built-in adapter)
```

`AIR_BRIDGE_CMD` — plug in any implementation you like:

```bash
# Playwright: read the JS from stdin, run it in a page, print the marked line
export AIR_BRIDGE_CMD='node my-playwright-bridge.mjs'
# or a CDP client against an already-running Chrome
export AIR_BRIDGE_CMD='node cdp-bridge.mjs --port 9222'

bash examples/browser_bridge/keyword_search.sh 'https://www.douyin.com/search/咖啡'
```

`AIR_BRIDGE_BIN` — keep the `nodejs` sub-command convention, swap the binary:

```bash
export AIR_BRIDGE_BIN=my-bridge     # executes `my-bridge nodejs`, JS on stdin
```

With neither set, the scripts run the **built-in adapter** (`python3 -m
air.bridge run`) — no external bridge to install. A missing `python3`/Playwright
is reported by that adapter itself (`NEED_CONFIG` plus the exact install
command), never as a bare shell `command not found`. If an explicitly requested
binary is missing, `air_bridge_run` writes `AIR_BRIDGE_ERROR: 找不到浏览器桥…`
on stderr — naming what is missing and both overrides — and exits 127.
**Ego Lite is one reference implementation among others, not a hard
dependency**: nothing in the scripts or the Python side assumes it.

## Keyword search bridge for Douyin / Xiaohongshu

抖音搜索结果卡 2026-12 起不再带 `<a href="/video/...">`，改成
`div#waterfall_item_<aweme_id>` + JS 点击：`keyword_search.sh` 的抖音分支按作品 id 组 URL
（跳过短 id / 带「粉丝：」的用户卡），老锚点路径保留为兜底。小红书的 `section.note-item` 分支不变。

`keyword_search.sh` extends the same contract to keyword discovery on
douyin.com and xiaohongshu.com. It dispatches on the URL host, drives whichever
bridge is configured (see 「Choosing the implementation」), and prints one JSON
line:

```json
{"results":[{"title":"...","url":"https://www.douyin.com/video/1","author":"...","published_at":null}],
 "final_url":"https://www.douyin.com/search/...","login_required":false,
 "blocked":false,"truncated":false,"complete":true}
```

- `login_required: true` — a login/QR overlay is present and no result list is readable.
- `blocked: true` — a captcha/slider/risk-control page is present and no result list is readable.
- `complete: false` (or omitting `complete`) — rejected upstream as `truncated_text`; a fragment is never reported as full output.
- An empty `results` array with `complete: true` is a legitimate empty result page, not an error.

Usage:

```bash
export AIR_BROWSER_CMD="bash examples/browser_bridge/keyword_search.sh"
.venv/bin/python -c "from air.discover.site_search import discover_douyin; print(discover_douyin('测试', 5))"
```

This bridge does not perform login, read cookies, or fill credentials; it only
reads the public search result page that the already-authenticated browser
profile renders.

## Douyin session bridge

`douyin_session.sh` implements the `douyin_ego` channel: it opens the douyin.com
search page in the browser's own logged-in Ego Lite tab, injects read-only
`fetch`/`XMLHttpRequest` hooks that capture only
`/aweme/v1/web/general/search/single/` responses (URL whitelist —
`notification`, `hot/search/list` etc. are ignored), scrolls `AIR_DOUYIN_MAX_PAGES`
times (1-3, default 2) to trigger the page's own pagination, maps
`data[].aweme_info` into the shared `{"results":[...]}` contract (title = first
line of `desc`, url = `https://www.douyin.com/video/<aweme_id>`, author =
`author.nickname`, published_at = `create_time`), and restores the native
hooks before finishing. Cookies are attached by the browser itself; no cookie
is read, no login is performed, no request is modified or re-issued.

```bash
export AIR_BROWSER_CMD="bash examples/browser_bridge/douyin_session.sh"
.venv/bin/python -c "from air.discover.site_search import discover_douyin; print(discover_douyin('咖啡', 5))"
```

Output contract is identical to `keyword_search.sh` plus a `captured` count.
Login wall → `NEED_CREDENTIAL`; challenge page → `PLATFORM_BLOCKED`; bridge
without a `complete: true` line is rejected as truncated. The Ego session is
the primary path (interception-first); shadow-DOM extraction via
`keyword_search.sh` stays as the fallback channel.

### X DOM timeline bridge (`x_timeline.sh`)

Implements the `x_timeline_browser` channel contract: it renders
the logged-in profile page and scrapes the visible tweets into the
`{"complete":true,"tweets":[...]}` payload (tweet id/text/time/author from
the DOM). Configure it directly as the channel driver (`_command` splits the
value with shell rules; `ego.mjs` is only needed when the extraction command
must stay a single executable path):

```bash
export AIR_BROWSER_CMD="bash examples/browser_bridge/x_timeline.sh"
```

It performs no login, reads no cookies, and reports a login wall as
`NEED_CREDENTIAL` / a challenge page as `PLATFORM_BLOCKED` like the other
bridges. Retweeted posts are attributed to the original author's handle from
the status link; that is a DOM-scraping limitation, not exact GraphQL data.

### X post bridge (`x_post.sh`)

Implements the `x_browser` channel contract: it opens one post URL in the
logged-in tab and reads the rendered text out of the DOM
(`article[data-testid="tweet"]` → `tweetText`; the author's self-replies are
appended). **Article-type posts** have no `tweetText` — the body lives in
`twitterArticleReadView`, so the bridge reads that view too (this is how the
long-form text that HTTP mirrors cannot reach is recovered).

```bash
export AIR_BROWSER_CMD_X_POST="bash examples/browser_bridge/x_post.sh"
.venv/bin/python -c "from air.fetch.browser import browser_fetch; r = browser_fetch('https://x.com/user/status/123', {'command_env': 'AIR_BROWSER_CMD_X_POST'}); print(len(r.text))"
```

Output: `{"text": "...", "title": "...", "author": "...", "published_at": "...",
"final_url": "...", "login_required": false, "blocked": false, "truncated": false,
"complete": true, "articles_seen": N}`. No login, no cookie reads, no challenge solving.

## X topic-search bridge (第三部分-B)

`x_search_session.sh` implements the `x_topic_ego` channel: it opens the
x.com search page in Ego Lite **in the browser's own logged-in tab**, turns on
CDP `Network.enable` **before** navigation, and reads back only the
`/i/api/graphql/<queryId>/SearchTimeline` responses (URL whitelist) with
`Network.getResponseBody`. The page issues the GraphQL request itself — the
bridge never constructs, patches, or replays a request. Pagination is
scroll-triggered (`AIR_X_MAX_PAGES`, 1-3, default 1): the page sends the
follow-up request with the cursor and the bridge keeps intercepting it.

The operation id (`queryId`) rotates upstream, so it is never hardcoded: it is
read at runtime from the intercepted request URL, then from the SPA bundle's
operation table, with `AIR_X_QUERY_IDS` as the manual last resort.

Cookies are attached by the browser itself; the bridge reads no cookie, no
request header and no response header, performs no login and solves no
challenge.

```bash
export AIR_BROWSER_CMD="bash examples/browser_bridge/x_search_session.sh"
.venv/bin/python -c "from air.discover.x_topic import search_x_topic; print(search_x_topic('AI智能体记忆系统', 5))"
```

Login wall reports `NEED_CREDENTIAL`, a challenge page `PLATFORM_BLOCKED`,
HTTP 429 `RATE_LIMITED` (one backoff, one retry), zero captured responses
`UPSTREAM_BROKEN` (`no_search_response_captured`), and a captured response
that parses to zero tweets `EMPTY_RESULT`.

## Douyin detail bridge

`douyin_detail.sh` implements the `douyin_detail` channel: it opens one
douyin video page in the logged-in Ego Lite tab, turns on CDP
`Network.enable` **before** navigation, and reads back only the
`/aweme/v1/web/aweme/detail/` response the page itself requested (URL
whitelist). The page's `aweme_detail` carries the description text, author,
duration, engagement counts and the media streams (video + music), which the
caller can hand to the audio transcription chain.

```bash
export AIR_BROWSER_CMD_DOUYIN_DETAIL="bash examples/browser_bridge/douyin_detail.sh"
python -m air fetch https://www.douyin.com/video/7686522193719122929 --json
```

The bridge never replays or rewrites a request, reads no cookie, performs no
login and solves no challenge. It runs its own TaskSpace page, so it can be
configured next to the discovery bridge (`AIR_BROWSER_CMD`).

## Weibo guest bridge

`weibo_guest.sh` implements the `weibo_guest` channel: it opens the m.weibo.cn
search page in Ego Lite **as a guest** (no login), turns on CDP
`Network.enable` before navigation, captures only
`m.weibo.cn/api/container/getIndex` responses (URL whitelist), scrolls
`AIR_WEIBO_MAX_PAGES` times (1-3, default 2) to trigger the page's own
pagination, and maps `mblog` cards into the shared `{"results":[...]}` contract
(title = first line of the text with HTML stripped, url =
`https://m.weibo.cn/status/<id>`, author = `user.screen_name`, published_at =
ISO 8601 from `created_at`). If interception captures the search JSON but
parses no card, extraction falls back to the rendered DOM (`.weibo-text`
cards, best effort). Zero captured search responses is reported as
`UPSTREAM_BROKEN` (page-load breakage, not an empty result); a
login/visitor wall maps to `NEED_CREDENTIAL`, a challenge page to
`PLATFORM_BLOCKED`. Cookies are attached by the browser itself; no cookie is
read, no login is performed, no request is modified or re-issued.

```bash
export AIR_BROWSER_CMD="bash examples/browser_bridge/weibo_guest.sh"
.venv/bin/python -c "from air.discover.site_search import discover_weibo; print(discover_weibo('咖啡', 5))"
```

> Guest-state boundary (2026-11-30, empirically confirmed): the PC search page
> `s.weibo.com/weibo?q=...` redirects to the SSO QR-login wall even in a real
> guest browser, so this bridge only supports `https://m.weibo.cn/search?*`
> URLs and rejects anything else with `INPUT_ERROR`. Long posts (list JSON
> `isLongText`) arrive truncated ("…全文"); full text needs a detail-page
> fetch channel (out of scope here).

## zhihu_guest.sh (batch2-2)

`zhihu_guest.sh` implements the `zhihu_guest` channel: it opens a zhihu
question page (`https://www.zhihu.com/question/<id>`) as a **guest** and
extracts the hydrated DOM (title, description, `.AnswerItem` cards). CDP
`Network.enable` runs before navigation and counts the page's own
`/api/v4/(questions|answers)` responses as a load probe (`captured`); the
guest question page never requests a feeds API, so DOM is the data source. It
polls for SPA hydration (3s×8, break past 4000 body chars) before extraction —
the spike's first navigation showed a 961-char unhydrated shell that reports
as `UPSTREAM_BROKEN` (`page_shell_not_rendered`). Answer cap via
`AIR_ZHIHU_MAX_ANSWERS` (1-10, default 10). No login, no cookie access, no
signing, no UA change, no challenge solving.

```bash
export AIR_BROWSER_CMD="bash examples/browser_bridge/zhihu_guest.sh"
air fetch https://www.zhihu.com/question/27605636 --json
```


## 登录态搜索桥（已真验 2026-12-02）

`account_search.sh` 是三家登录态搜索通道的桥骨架（知乎搜索 / 雪球搜索 /
Reddit 搜索），契约与 `keyword_search.sh` 相同，另加 `authenticated`：

```json
{"results":[{"title":"...","url":"...","author":"","published_at":null}],
 "authenticated":true,"final_url":"...","login_required":false,"blocked":false,
 "truncated":false,"complete":true}
```

- `authenticated` 只在拿到「已登录」正证据（页面有退出登录入口，或读到结果行）
  时为 true。拿不到正证据就是 false —— AIR 会据此报 `NEED_CREDENTIAL`，**不把
  登录墙当成空结果**。代价是「已登录但零结果」也可能被保守判成未登录，激活时
  按各家真实页面补登录标记。
- 结果行从渲染后的链接里取（知乎 `/question/`、`/p/`；Reddit `/comments/`；
  雪球 `/S/<code>` 与 `/<uid>/<statusId>`），不读 cookie、不重放请求。

```bash
export AIR_BROWSER_CMD_ZHIHU_SEARCH="bash examples/browser_bridge/account_search.sh"
export AIR_BROWSER_CMD_XUEQIU_SEARCH="bash examples/browser_bridge/account_search.sh"
export AIR_BROWSER_CMD_REDDIT_SEARCH="bash examples/browser_bridge/account_search.sh"
python -m air discover zhihu --query "分布式系统" --json
```

**已真验（2026-12-02）**：在本机「浏览器已登录 + 桥命令已配置」的条件下，三条通道都返回
真实结果（知乎 17 条 / 雪球 19 条 / Reddit 8 条；实测记录）。
两个前提必须**同时**满足，用法与坑见 `air/README.md` 的「登录态搜索通道的使用前提」。

**Reddit 补测（2026-12-04）**：`search_reddit` 在**游客态**（未登录）+ 配好
`AIR_BROWSER_CMD_REDDIT_SEARCH` 时也能读到搜索结果——`air discover reddit --query python
--limit 3` 返回 3 条候选（桥侧 8 条结果，`login_required=false`）。游客态拿不到作者名与
发布时间，这两列如实为空。

**已修复（2026-12-03）**：桥命令没配时 `air/discover/account_search.py::_resolve_command` 曾返回
`None`，上层一律报 `NEED_CREDENTIAL`（文案「请先登录」），把「已登录但没配桥」的人误导成没登录。
现在没配桥直接报 `NEED_CONFIG` 并点名该设的 `AIR_BROWSER_CMD_*`；配了桥但页面是登录墙才是
`NEED_CREDENTIAL`；配了桥但可执行文件不存在/跑不起来是 `UPSTREAM_BROKEN`。共享桥
`AIR_BROWSER_CMD`（`air/fetch/browser.py`）同一套分类。

## facebook_guest.sh（2026-12-04）

`facebook_guest.sh` 实现 `facebook_search_browser` / `facebook_page_browser` 两条通道：
游客态打开 Facebook 页面，按 URL 形态分两种输出。

- `https://www.facebook.com/public/<关键词>` → **公开目录搜索**，返回
  `{"results":[{"title","url","author"}...]}`（公开个人主页 / 公共主页，不是帖子）。
- 其它公开主页 URL → **读页面**，返回 `{"text","title","final_url",...}`（`role=main` 的文本）。
- 单条帖子永久链接对游客报「内容暂时无法显示」→ `login_required=true`，AIR 判 `NEED_CREDENTIAL`。
- 不登录、不读 cookie、不解验证码；登录态由桥自己的浏览器会话带上（如果使用者已登录）。

```bash
export AIR_BROWSER_CMD_FACEBOOK_PAGE="bash examples/browser_bridge/facebook_guest.sh"
export AIR_BROWSER_CMD_FACEBOOK_SEARCH="bash examples/browser_bridge/facebook_guest.sh"
air fetch https://www.facebook.com/facebook/ --json
air discover facebook --query "python developer" --json
```

## instagram_guest.sh（2026-12-04）

`instagram_guest.sh` 实现 `instagram_page_browser`：游客态打开 Instagram 帖子
（`/p/<code>/`、`/reel/<code>/`、`/<用户名>/p/<code>/`）或公开主页，返回
`{"kind":"post"|"profile","text","title","description","final_url",...}`。

- 正文取 `role=main` 的文本；`description` 取 `og:description`（带点赞/评论数）。
- 帖子不存在 / 非公开 → 页面写「Post无法访问」→ `unavailable=true`，AIR 判 `EMPTY_RESULT`
  （不冒充登录墙，也不冒充空正文）。
- **搜索没有公开入口**：`/explore/tags/<tag>/` 对游客 `net::ERR_HTTP_RESPONSE_CODE_FAILURE`，
  `/web/search/topsearch/` 与 `/api/v1/web/search/topsearch/` 均 HTTP 404 —— 所以不注册搜索通道。

```bash
export AIR_BROWSER_CMD_INSTAGRAM_PAGE="bash examples/browser_bridge/instagram_guest.sh"
air fetch https://www.instagram.com/instagram/p/DgdB5BjNPp0/ --json
```

## douban_subject.sh / douban_search.sh（2026-12-04）

豆瓣的两条通道都是**游客态**：不登录、不读 cookie、不解验证码。条目页对非浏览器客户端
会落到 `sec.douban.com` 的工作量证明挑战页；浏览器正常导航时该挑战由豆瓣自己的 JS 完成，
脚本只做导航 + 读渲染后的 DOM。

- `douban_subject.sh` → `douban_subject_browser`：`https://<movie|book|music>.douban.com/subject/<id>/`，
  返回 `{"title","year","rating","rating_count","info","intro","tags":[],"hot_comments":[{"author","text","votes"}],...}`。
  三种条目页模板的容器 id 不同（电影 `#content`，图书 / 音乐 `#wrapper`），脚本按元素语义取值：
  标题 `h1 span[property="v:itemreviewed"]` → `h1 span`，评分 `strong[property="v:average"]`
  （**原样文本**，取不到就留空），简介 `#link-report-intra span[property="v:summary"]` → `#link-report`。
- `douban_search.sh` → `douban_search_browser`：`https://www.douban.com/search?q=<词>`，返回
  `{"results":[{"type":"[电影]","title","href","rating","rating_count","subtitle"}...]}`。卡片 href 是
  `?uri=/movie/<id>` 形式，条目类型与 id 从 uri 取；认不出来就丢弃，不拼猜的地址。
- **不要用 `search.douban.com`**：游客态固定返回「搜索访问太频繁。」（限流墙）。

```bash
export AIR_BROWSER_CMD_DOUBAN_SUBJECT="bash examples/browser_bridge/douban_subject.sh"
export AIR_BROWSER_CMD_DOUBAN_SEARCH="bash examples/browser_bridge/douban_search.sh"
air fetch https://movie.douban.com/subject/1292052/ --json
air discover douban --query "肖申克的救赎" --limit 3 --json
```

## liepin_job.sh / liepin_search.sh（2026-12-04）

猎聘的两条通道同样游客态（纯 HTTP 拿到的只是 JS 外壳，页面自己的接口对无会话请求回 400）。

- `liepin_search.sh` → `liepin_search_browser`：`https://www.liepin.com/zhaopin/?key=<词>[&city=<城市>]`，
  返回 `{"results":[{"title","url","salary","location","experience","education","company","tags"}...]}`。
  薪资是**原样匹配**（`13-24k·15薪` 整串保留），匹配不到就留空由上层标 `salary_available=false`。
- `liepin_job.sh` → `liepin_job_browser`：`https://www.liepin.com/job/<id>.shtml`，返回
  `{"title","salary","properties","company","recruiter","welfare":[],"description","job_status","login_redirect",...}`。
  正文取 `dd[data-selector="job-intro-content"]`；「已暂停招聘」的页面报 `job_status=paused`（上层判 `EMPTY_RESULT`）。
- **游客配额有限**：连续读若干条 JD 之后，详情页统一 302 到 `wow.liepin.com/t<id>/<hash>.html`
  登录落地页 —— 脚本报 `login_redirect=true` / `login_required=true`，上层判 `NEED_CREDENTIAL`，
  提示 `air login liepin`。搜索页不受影响。

```bash
export AIR_BROWSER_CMD_LIEPIN_SEARCH="bash examples/browser_bridge/liepin_search.sh"
export AIR_BROWSER_CMD_LIEPIN_JOB="bash examples/browser_bridge/liepin_job.sh"
air discover liepin --query "python" --limit 3 --json
air fetch https://www.liepin.com/job/1986683341.shtml --json
```

## xianyu_search.sh / xianyu_item.sh（2026-12-04）

闲鱼的这两条通道**都要求登录态**：游客态搜索页只渲染筛选条 +「加载中...」（一个商品卡都没有），
商品详情页直接显示「网络不见了 >ω<」，详情 XHR 失败。登录态（`air login xianyu`，由本人操作）
下同一 URL 渲染 30 张商品卡 / 完整详情。

- `xianyu_search.sh` → `xianyu_search_browser`：`https://www.goofish.com/search?q=<词>`，返回
  `{"results":[{"url","title","price","price_block","wanted","seller_block"}...],"card_count","login_required",...}`。
  `price` 由卡片的 `sign` / `number` / `decimal` 三个元素**原样拼接**（`¥1.10`，页面只有整数时 `¥1`）；
  `price_block` 是同一区块的原文（`¥ 1 .10 566人想要`，可能还带「累计降价N%」）。
- `xianyu_item.sh` → `xianyu_item_browser`：`https://www.goofish.com/item?id=<id>`，返回
  `{"title","price","price_text","direct_buy_text","description","seller":{"nick","labels":[]},"wanted","views","services":[],...}`。
  标题取 `document.title` 去掉 `_闲鱼`；价格是 `[class*="price--"]` 原文（`0.10`）+ 信息块里原样的 `¥ 0.10` /
  `直接买 ￥1.00`；卖家昵称 `[class*="item-user-info-nick"]`，标签是全部 `[class*="item-user-info-label"]`。
- 前端类名带 hash 后缀（`feeds-item-wrap--rGdH_KoF`），脚本一律用**前缀选择器**
  （`[class*="feeds-item-wrap"]`），不写死完整类名。
- 未登录时搜索页 `card_count=0` + 页面有登录文案 → 脚本报 `login_required=true`，上层判
  `NEED_CREDENTIAL` 并提示 `air login xianyu`；遇到滑块 / 人机验证如实报 `challenge`（上层判
  `PLATFORM_BLOCKED` 停手），不做任何绕过。

```bash
export AIR_BROWSER_CMD_XIANYU_SEARCH="bash examples/browser_bridge/xianyu_search.sh"
export AIR_BROWSER_CMD_XIANYU_ITEM="bash examples/browser_bridge/xianyu_item.sh"
air discover xianyu --query "虚拟资料" --limit 3 --json
air fetch "https://www.goofish.com/item?id=1094421516481" --json
```

## maimai_search.sh / maimai_post.sh（2026-12-04）

脉脉这两条通道**都要求登录态**：游客态任意 web 页面 302 到 `/platform/login`。登录态下
（`air login maimai`，由本人操作）职言搜索与详情都有真实数据。

- `maimai_search.sh` → `maimai_search_browser`：
  `https://maimai.cn/web/search_center?type=gossip&query=<词>&highlight=true`（职言交流标签页
  自己的路由）。同路由的 `type=status` / `type=company` / `type=job` 渲染不出结果列表。
  返回 `{"results":[{"url","author","preview","likes","comments","counts_raw"}...],"item_count",
  "login_required","challenge","blocked",...}`。
  **结果条目没有 href**：点整行由页面 handler 调 `window.open('/web/gossip_detail?gid=…&egid=…')`；
  脚本临时把 `window.open` 换成只记录参数的版本、再用真实鼠标坐标点击前 N 条
  （`AIR_MAIMAI_CLICK_LIMIT`，默认 6，限 1..15），把页面自己算出的详情地址读回来。
  取不到地址的条目直接丢弃，绝不拼路径。
- `maimai_post.sh` → `maimai_post_browser`：
  `https://maimai.cn/web/gossip_detail?gid=<id>&egid=<hash>`（302 到 `/community/gossip-detail/…`）。
  返回 `{"author","published_at","circle","topics":[],"body","body_len","metrics_raw",...}`。
  锚点是页面自带的 `data-sentry-component="GossipDetailContent" / "UserHeader"`：作者取
  `UserHeader .text-foreground`，时间取 `.text-xs.text-muted-foreground`（页面只给 `MM-DD`，
  不补年份），正文取块内第一个 `[class*="line-clamp-none"][class*="whitespace-pre-wrap"]`。
  **只有带 `egid` 的地址渲染正文**，只给 `gid` 时块不存在 —— 上层按 `INPUT_ERROR` 如实返回。
- 互动区那排数字没有 aria / title，映射不出来，只透传 `metrics_raw` 原文，不猜赞 / 评论。
- 未登录 / 滑块 / 风控文案如实上报（`login_required` / `challenge` / `blocked`），不做任何绕过。

```bash
export AIR_BROWSER_CMD_MAIMAI_SEARCH="bash examples/browser_bridge/maimai_search.sh"
export AIR_BROWSER_CMD_MAIMAI_POST="bash examples/browser_bridge/maimai_post.sh"
air discover maimai --query "腾讯" --limit 3 --json
air fetch "https://maimai.cn/web/gossip_detail?gid=37424807&egid=<hash>" --json
```

## Pitfalls seen in practice

- **Never splice the target URL into the JS source.** A bridge owns stdin (the script itself), gets no extra argv, and cannot be assumed to inherit the shell environment, so the URL is staged in a private temp directory and read with `await import("node:fs")` — see `air_input_dir` / `air_input_write` in `bridge_common.sh`. A URL containing `"` or a backtick spliced as `"$URL"` stops being data and becomes code.

- **`complete` is mandatory.** A bridge that omits `complete` (or sends `complete: false`) is rejected as `truncated_text` by design — never report a fragment as full text.
- **Some browser CLIs write their output to stderr.** Capture both streams (`2>&1`) and print only the JSON line, otherwise the driver sees empty stdout.
- **Wait for hydration.** Single-page apps render the body after the initial HTML; wait for the content selector before extracting, then read the first article/container instead of the whole page.
- **Reuse a named page, don't `newPage()` every run.** Ego Lite keeps the browser alive across bridge invocations and caps the page budget (8 pages observed). A script that calls `await task.newPage()` each time keeps adding pages; once the budget is full every later navigation fails with `pageBudgetError` and the driver sees no JSON (`bridge_no_json`). Use `const page = task.page("p1")` and `goto` again — the douban / liepin scripts do this.
- **macOS bash 3.2 counts parentheses inside a heredoc wrapped in `$( ... )`.** A JS body with `page.evaluate(() => {` inside `RAW=$(air_bridge_run <<EOF ... EOF)` can leave the substitution unbalanced and break the script with `unexpected EOF while looking for matching ')'`. Write the heredoc to a file instead: `air_bridge_run > "$DIR/out" 2>&1 <<EOF ... EOF` then `RAW=$(cat "$DIR/out")`.
