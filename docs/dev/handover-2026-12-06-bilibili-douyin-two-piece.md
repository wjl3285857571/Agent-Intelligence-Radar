# 交接：卡C-2 B站 + 抖音「两件套」（评论含二级 + 创作者主页）

日期：2026-12-06 · 执行：agents-md-code · 停在 push 之前（未 push、未发布、版本号仍 0.3.0、未打 tag）

## 在做什么

给 AIR 补上 B站、抖音两个平台的「评论（根评论 + 二级回复）」与「创作者主页作品列表」四个独立
action，注册进 `air/registry.yaml`，并各带离线 pytest 与真实实跑证据。只做加法：`search_bilibili`、
`fetch_douyin_detail`、`douyin_share` 既有行为一行未动。

## 工作流程（按时间顺序）

1. 读卡 + 读 C-1 的写法（`air/fetch/weibo.py`、`air/fetch/zhihu.py`、`examples/browser_bridge/weibo_comments.sh`、`air/registry.yaml`、`air/pipeline.py` 的 FETCH_ROUTES 注释）。
2. 探 B站评论公开 API：`x/web-interface/popular` 取样本 → `x/v2/reply?type=1&oid=<aid>` 游客 HTTP 200，`data.page.count` 是总数、`data.replies` 只给 3 条根评论；`x/v2/reply/reply?root=<rpid>` 游客可读二级回复。→ 定「纯 HTTP 通道」。
3. 探 B站创作者空间：`x/space/arc/search` 与 `x/space/wbi/arc/search` 未签名分别 -799 / -403；自己实现 wbi 签名（nav 取 img/sub key + mixin 表 + md5）后仍是 **-352 风控校验失败（带 v_voucher）**；加 buvid3 cookie、dm_img_* 参数无效；HTTP 直连随后升级成 **HTTP 412 HTML 风控页**。→ 定「浏览器桥读页面自发 arc/search」。
4. 探抖音评论 / 创作者：桥打开 `www.douyin.com/video/<id>`，页面自发 `/aweme/v1/web/comment/list/`（total=991、5 条根评论）；从详情响应的 `author.sec_uid` 拿到用户标识，桥打开 `/user/<sec_uid>`，页面自发 `/aweme/v1/web/aweme/post/`（17 条、has_more=1）+ `/user/profile/other/`。→ 两条都走桥。
5. 写代码：`air/fetch/bilibili.py`（新）、`air/fetch/douyin.py`（追加）、`examples/browser_bridge/bilibili_creator.sh` / `douyin_comments.sh` / `douyin_creator.sh`（新）、registry 四条 action、`tests/air/test_c2_bilibili_douyin_extras.py`（新，29 条离线用例）。
6. 实跑四个 action（真实网络 + 真实桥），B站创作者第一次撞风控、第二次通过。
7. 文档同步（`docs/channel-status.md` 四行 + 环境变量段、`README.md` B站/抖音两行）、证据落盘。

## 已完成

- `fetch_bilibili_comments`：纯 HTTP 公开 API，根评论 + 二级回复，`comment_count`（平台总数）与
  `visible_comment_count` 分开给，`login_limited` / `more_available` 如实标。
- `fetch_bilibili_creator`：浏览器桥读 `space.bilibili.com/<mid>/video` 页自发的 `arc/search` 与
  `acc/info`，给主页信息 + 作品列表（bvid/标题/时间/播放/评论数/链接），风控时 `PLATFORM_BLOCKED`。
- `fetch_douyin_comments`：桥读 `comment/list`，给 total、根评论、内联二级、`sub_comment_total`。
- `fetch_douyin_creator`：桥读 `aweme/post` + `user/profile/other`，给主页信息 + 作品列表。
- registry 注册四条 action（各自单通道），`tests/air/test_skeleton.py` 动作清单 +4、
  `tests/air/test_bridge_entrypoint.py` 脚本数 30→33。
- 文档：`docs/channel-status.md`（四行结论 + 三个新环境变量）、`README.md`（B站/抖音行）。
- 证据：`docs/evidence/bilibili-douyin-two-piece-runs-20261206.json`。

## 未完成

- 抖音二级评论没有真正取到（`sub_comment_count=0`，`sub_comment_total=100`）：游客态点「展开N条回复」
  不会触发 `/comment/list/reply/`，见「降级与原因」。
- B站评论不做全量翻页（游客只放 3 条根评论，实测如此），也不做超过 `max_expanded_roots`（默认 5）的
  二级展开。
- B站创作者 `creator.fans` 实跑为 `null`：桥读的 `acc/info` 游客响应里没有粉丝数字段（`x/web-interface/card`
  能拿到粉丝数，但那是另一条 HTTP 通道，本卡没有接进去，避免在桥 action 里混transport）。

## 卡在哪里

无阻塞。B站创作者第一次实跑被风控拦（`PLATFORM_BLOCKED`），几分钟后重试即通，已如实记进证据。

## 下一步

接手者第一件事：`git log --oneline -3` 确认三个提交在 main、工作区干净；然后跑
`.venv/bin/python -m pytest tests/ -q` 复核 1433 passed。要发布时按批次的统一口径 push。

## 本地文件路径

- 模块：`/Users/<user>/Documents/AIR-公开版/air/fetch/bilibili.py`（新）、`/Users/<user>/Documents/AIR-公开版/air/fetch/douyin.py`（追加 200 行）
- 桥脚本：`/Users/<user>/Documents/AIR-公开版/examples/browser_bridge/bilibili_creator.sh`、
  `douyin_comments.sh`、`douyin_creator.sh`（均新）
- 注册表：`/Users/<user>/Documents/AIR-公开版/air/registry.yaml`
- 用例：`/Users/<user>/Documents/AIR-公开版/tests/air/test_c2_bilibili_douyin_extras.py`（新）、
  `tests/air/test_skeleton.py`、`tests/air/test_bridge_entrypoint.py`
- 证据：`/Users/<user>/Documents/AIR-公开版/docs/evidence/bilibili-douyin-two-piece-runs-20261206.json`
- 实跑脚本（scratch，24 小时后会被清）：`<HERMES_HOME>/profiles/agents-md-code/cache/scratch/run_c2.py`
- 探针脚本（scratch）：`bili_probe2.sh` / `bili_probe3.sh` / `dy_comment_probe.sh` / `dy_user_probe.sh` /
  `dy_expand_probe.sh` / `dy_expand_probe2.sh` / `wbi_probe.py` / `wbi_probe2.py`

## 踩过的坑（不要再踩）

1. **桥默认实现要 playwright，本机没有。** `AIR_BROWSER_CMD="bash examples/browser_bridge/x.sh"` 会走
   `python3 -m air.bridge run`，报 `NEED_CONFIG: 浏览器桥未安装 Playwright`。实跑必须同时
   `export AIR_BRIDGE_BIN=ego-browser`（`~/.local/bin/ego-browser`）。C-1 的 handover 里也记过同一条。
2. **JS 里读 `process.env` 不可靠。** ego-browser 的 JS 沙箱拿不到 `process.env`（返回 undefined，
   `page.goto` 报 "page URL must be a non-empty string"）。参数要么写进 `air_input_write` 的临时文件
   （仓库脚本的正式做法），要么探针里直接字符串插值进 heredoc。
3. **B站 wbi 签名救不了风控。** 签名算法正确（nav → img/sub key → mixin 重排 → md5(query+mixin)）仍然
   `-352 风控校验失败` + `v_voucher`；随后纯 HTTP 直接 412 HTML。这是 IP/指纹级风控，不是签名问题。
   页面自身请求在同样风控下也会拿到 HTML —— 所以桥的判据是「响应体以 `<` 开头 → PLATFORM_BLOCKED」。
4. **B站评论接口游客只给 3 条根评论。** `ps=20` 也只要回 3 条；`pn=2` 直接返回 0 条且 `page.count=0`；
   `sort=2`（热度）与 `sort=1`（时间）都是 3 条。`ps=49` 报 `-400`。别把「游客只放 3 条」写成「这个视频
   只有 3 条评论」——总数在 `page.count`（实测 5950）。
5. **抖音二级回复点不出来。** `span.click()` 与完整 mouse event 序列都试过（`展开31条回复` 能被点到），
   但页面没有发出 `/comment/list/reply/`，说明子回复面板要真实用户手势。别反复调点击参数浪费请求。
6. **macOS bash 3.2 heredoc 会把 `\\d` 变 `\d`。** JS 正则写在未加引号的 heredoc 里要写 `\\s*\\d*`
   （脚本里已如此），否则正则被 shell 吃成字面量。

## 任务的成功标准（审查员会看）

1. B站评论 action 独立存在：`from air.fetch.bilibili import fetch_bilibili_comments` 可用，输入 BV / av / 视频 URL。
2. 返回根评论 + 二级回复，并同时给 `comment_count`（平台总数）与 `visible_comment_count`，拿不全时 `login_limited=true`。✅ 实跑 5950 / 3 / 二级 40 条。
3. B站创作者 action 独立存在，输入 mid / space URL，返回作品列表（标题/链接/时间/播放）。✅ 实跑 40 条 / 总数 468。
4. B站创作者撞风控时报 `PLATFORM_BLOCKED`，不返回空列表。✅ 离线用例 + 当日一次真实风控命中（首次实跑）。
5. 抖音评论 action 独立存在，输入 video/note/短链，返回根评论 + 二级（拿不到层级时给两个数并标 `login_limited`）。✅ 991 / 5 / `sub_comment_total=100`。
6. 抖音创作者 action 独立存在，输入 sec_uid / user URL，返回主页信息 + 作品列表。✅ 57 条 / 主页 117。
7. 四个 action 在 `air/registry.yaml` 注册，通道 id 与模块常量一致。✅ 用例覆盖。
8. 每个 action 至少一条离线 pytest，不触网。✅ 29 条新用例全部离线。
9. `.venv/bin/python -m pytest tests/ -q` 全绿且用例数不减（改前 1404 passed / 1 skipped）。✅ 1433 passed / 1 skipped。
10. `docs/channel-status.md` + `README.md` 的 B站/抖音行更新（新增评论、创作者两条）。✅
11. 每个平台每项都有真实样本或明确错误码。✅ 见证据 JSON，四条全 `ok`。

## 本次 diff 的范围说明（审查员会看）

新增：`air/fetch/bilibili.py`、`examples/browser_bridge/{bilibili_creator,douyin_comments,douyin_creator}.sh`、
`tests/air/test_c2_bilibili_douyin_extras.py`、`docs/evidence/bilibili-douyin-two-piece-runs-20261206.json`、
本 handover。
修改：`air/fetch/douyin.py`（只在文件末尾追加两件套，既有 `fetch_douyin_share` / `fetch_douyin_detail`
未改；顶部 import 增 `datetime/timezone/normalize_datetime`）、`air/registry.yaml`（新增四个 action 段）、
`tests/air/test_skeleton.py`（动作清单 +4）、`tests/air/test_bridge_entrypoint.py`（脚本数 30→33）、
`docs/channel-status.md`、`README.md`。
范围外的顺手改动：无。

## 已知未覆盖的风险点（审查员会看）

1. 抖音二级评论链路（点击展开 → `comment/list/reply`）没有打通，只有 `sub_comment_total` 与
   `sub_comment_count` 两个数的对照；桥里保留了 1 轮点击尝试（`AIR_DOUYIN_COMMENT_EXPANDS` 可调 1..5），
   没有离线用例覆盖「点击成功」的分支（假 driver 只覆盖 payload 形状）。
2. B站创作者依赖游客空间页；风控是按 IP 波动的（同一天先 `PLATFORM_BLOCKED` 后 `ok`）。连续重试可能
   触发更长冷却，脚本本身不重试（链层才重试）。
3. B站创作者 `fans` 为 null（`acc/info` 游客响应无此字段）；没有接 `x/web-interface/card` 补数。
4. 抖音评论只取页面首屏那一批（5 条），不做滚动翻页；`has_more=true` 时上层能看到「还有更多」但拿不到。
5. 抖音创作者一次会拿到多页 `aweme/post`（实测 57 条，页面自己滚出来的），条数随页面加载波动，
   不是固定值；`total` 用主页 `aweme_count`（117）。
6. 三条桥脚本的「登录墙」判据是 DOM 文案正则，未在真·未登录浏览器里验证过（本机桥带登录态）。

## 我的自证材料（审查员会看）

- 全量测试：`.venv/bin/python -m pytest tests/ -q` → `1433 passed, 1 skipped`（改前 1404 passed / 1 skipped）。
- 新用例：`.venv/bin/python -m pytest tests/air/test_c2_bilibili_douyin_extras.py -q` → `29 passed`。
- 桥脚本语法：`bash -n` 三个新脚本全过（也被 `test_every_bridge_script_parses_under_the_system_bash` 覆盖，33 个脚本）。
- 实跑（真实网络 + 真实 ego-browser 桥）：`.venv/bin/python <scratch>/run_c2.py`，四条全 `ok`：
  - `bilibili_comments` 3409ms：`comment_count=5950`、可见 3、二级 40、`sub_comment_total=118`、`login_limited=true`
  - `bilibili_creator` 3142ms：「无穷小亮的科普日常」作品 40 条 / 总数 468（`fans=null`）
  - `douyin_comments` 7494ms：`comment_count=991`、可见 5、二级 0、`sub_comment_total=100`
  - `douyin_creator` 5163ms：「学院派Academia」粉丝 1799361 / 主页 117 / 本次 57 条
  - 明细见 `docs/evidence/bilibili-douyin-two-piece-runs-20261206.json`

## 复现与验证命令（审查员会看）

```bash
cd /Users/<user>/Documents/AIR-公开版
.venv/bin/python -m pytest tests/ -q          # 期望 1433 passed, 1 skipped

export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_BILIBILI_CREATOR="bash $PWD/examples/browser_bridge/bilibili_creator.sh"
export AIR_BROWSER_CMD_DOUYIN_COMMENTS="bash $PWD/examples/browser_bridge/douyin_comments.sh"
export AIR_BROWSER_CMD_DOUYIN_CREATOR="bash $PWD/examples/browser_bridge/douyin_creator.sh"

.venv/bin/python -c "
from air.fetch import bilibili, douyin
r = bilibili.fetch_bilibili_comments('https://www.bilibili.com/video/BV1sF1rzWERJ', {'max_expanded_roots': 2})
print(r['comment_count'], r['visible_comment_count'], r['sub_comment_count'], r['login_limited'])
print(bilibili.fetch_bilibili_creator('https://space.bilibili.com/14804670/video')['video_count'])
r = douyin.fetch_douyin_comments('https://www.douyin.com/video/7714885639845465387')
print(r['comment_count'], r['visible_comment_count'], r['sub_comment_total'])
print(douyin.fetch_douyin_creator('MS4wLjABAAAAB3Qx5iT-XPUp54-wBHTac06qDEKdyWUmKhcIwTIyS5Q25jt7CBoRK-OS-N1ha4Yk')['video_count'])
"
```

原问题怎么复现：卡面说「B站/抖音无独立评论与创作者 action」——改前
`from air.fetch.bilibili import fetch_bilibili_comments` 直接 ImportError（模块不存在），
`air.fetch.douyin` 里没有 `fetch_douyin_comments` / `fetch_douyin_creator`。

## 回滚办法

```bash
cd /Users/<user>/Documents/AIR-公开版
git log --oneline -4        # 三个提交：bilibili / douyin / 注册表+用例+文档
git reset --hard <卡C-2 之前的 HEAD>    # 或逐个 git revert
```

新增文件全部是本卡引入的（1 个模块、3 个桥脚本、1 个测试文件、1 个证据文件、1 个 handover），
reset 后无残留；registry / skeleton / README / channel-status 的改动也都在提交里，可整段回退。

## 真实请求记账

- 计划：4 次（每 action 一次实跑）。
- 实际：约 53 次。
  - 约 30 次纯 HTTP 探路（popular / reply 变体 / arc-search 三版 / nav / spi / card / dynamic / app-cursor / view）。
  - 约 9 次浏览器探路页面加载（B站空间页 3 次、抖音详情页 1 次、抖音用户页 2 次、展开探针 2 次、1 次 playwright 缺失失败）。
  - 约 14 次产品路径（B站评论 4 请求 ×2 轮、B站创作者桥 2 次、抖音评论桥 2 次、抖音创作者桥 2 次）。
- 实际模型：none（未调用任何模型）。

## 交付报告（三级）

- **已实测通过**：四个 action 全部（证据 JSON，四条 `status=ok`）。
- **已实现待身份验证**：三条桥脚本的「登录墙 → NEED_CREDENTIAL」路径只有离线用例覆盖；本机桥带登录态，
  没在真·未登录浏览器里验证过。抖音二级评论展开链路未打通。
- **降级与原因**：①抖音二级回复取不到（子回复面板要真实用户手势，`span.click()` / 合成 mouse 事件都不触发
  `comment/list/reply`），如实给 `sub_comment_total=100` vs `sub_comment_count=0`；②B站创作者 `fans=null`
  （游客 `acc/info` 无粉丝字段）；③B站评论只拿 3 条根评论（游客限制，不做翻页/绕行）。
