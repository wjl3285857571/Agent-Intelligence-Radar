# 交接：卡C-3 小红书「两件套」（评论含二级 + 创作者主页）

日期：2026-12-06 · 执行：agents-md-code · 停在 push 之前（未 push、未发布、版本号仍 0.3.0、未打 tag）

## 在做什么

给 AIR 补上小红书（xiaohongshu/xhs）的「评论（根评论 + 二级/楼中楼）」与「创作者主页笔记列表」
两个独立 action：`fetch_xhs_comments`、`fetch_xhs_creator`。两条都是**登录态**通道（小红书未登录
拿不到搜索/详情/评论/主页），走浏览器桥读页面**自己发出**的请求响应，不重放、不签名、不读
cookie、不代登。既有 `search_xhs` 一行未动。

## 工作流程（按时间顺序）

1. 读卡 + 读 C-1/C-2 的写法（`air/fetch/weibo.py`、`bilibili.py`、`douyin.py`、对应桥脚本、
   `air/registry.yaml`、`tests/air/test_c2_bilibili_douyin_extras.py`）。
2. 本机 ego 浏览器里小红书已是登录态（首轮实跑直接拿到评论与主页数据，无需任何登录动作）。
3. 写 `air/fetch/xiaohongshu.py`（新）+ `examples/browser_bridge/xhs_comments.sh` /
   `xhs_creator.sh`（新）+ registry 两条 action + `tests/air/test_c3_xiaohongshu_extras.py`（新）。
4. 实跑两条产品路径（`AIR_BRIDGE_BIN=ego-browser`，通道变量指向仓库桥脚本），两轮共 4 次请求，
   结果一致。
5. 拆成两个提交（评论 / 创作者），文档与证据单独一个提交。

## 已完成

- `fetch_xhs_comments(note_url_or_id)`：桥打开笔记页，读页面自发的
  `/api/sns/web/v2/comment/page`（根评论）与 `/api/sns/web/v2/comment/sub/page`（二级，
  由桥点页面自己的「展开N条回复」触发）；`comment_count` 取页面
  `__INITIAL_STATE__` 的 `interactInfo.commentCount`，与 `visible_comment_count` 分开给，
  `login_limited` / `more_available` 如实标；二级另给 `sub_comment_total`（页面声明的回复数之和）。
  归一化保留 `xsec_token`（去掉它笔记页打不开）。
- `fetch_xhs_creator(user_id_or_profile_url)`：桥读主页页自发的
  `/api/sns/web/v1/user_posted`（cursor 翻页，滚动触发）+ `userPageData`（昵称/小红书号/
  简介/IP/关注/粉丝/获赞与收藏），返回笔记列表（标题/类型/点赞/时间/带 `xsec_token` 的链接）。
- registry 注册两条 action（各单通道，`command_env` = `AIR_BROWSER_CMD_XHS_COMMENTS` /
  `AIR_BROWSER_CMD_XHS_CREATOR`，`fallback_command_env` = `AIR_BROWSER_CMD`）。
- 离线用例 19 条（`tests/air/test_c3_xiaohongshu_extras.py`，全部假 driver 子进程，不触网）；
  `tests/air/test_skeleton.py` 动作清单 +2；`tests/air/test_bridge_entrypoint.py` 脚本数 33→35。
- 文档：`docs/channel-status.md`（两行结论 + 两个新环境变量 + 通道总表/平台矩阵两处）、
  `README.md` / `README.zh-CN.md` 小红书行。
- 证据：`docs/evidence/xiaohongshu-two-piece-runs-20261206.json`（两轮实跑的真实数值）。

## 未完成

- 评论不做全量翻页：页面首页只加载 10 条根评论，`comment_count=470`，如实给两个数 + `login_limited=true`。
- 二级回复只展开到 `AIR_XHS_COMMENT_EXPANDS`（默认 2 轮，1..5 可调）：本次 18 条 / 页面声明 43 条，
  差额如实进 `sub_comment_total`。
- 创作者只滚 `AIR_XHS_CREATOR_SCROLLS`（默认 3 轮，0..8）：本次 118 条且 `has_more=false`，
  即该账号全部作品；作品数超过约 4 批的账号会返回部分并在 `more_available=true` 标出。

## 卡在哪里

无阻塞。未撞登录墙（本机 ego 浏览器小红书为登录态）。

## 下一步

接手者第一件事：`git log --oneline -3` 确认三个提交在 main、工作区干净；然后
`.venv/bin/python -m pytest tests/ -q` 复核 1452 passed / 1 skipped。发布按批次统一口径，本卡不 push。

## 本地文件路径

- 模块：`/Users/<user>/Documents/AIR-公开版/air/fetch/xiaohongshu.py`（新，270 行）
- 桥脚本：`/Users/<user>/Documents/AIR-公开版/examples/browser_bridge/xhs_comments.sh`、
  `/Users/<user>/Documents/AIR-公开版/examples/browser_bridge/xhs_creator.sh`（均新）
- 注册表：`/Users/<user>/Documents/AIR-公开版/air/registry.yaml`
- 用例：`/Users/<user>/Documents/AIR-公开版/tests/air/test_c3_xiaohongshu_extras.py`（新）、
  `tests/air/test_skeleton.py`、`tests/air/test_bridge_entrypoint.py`
- 证据：`/Users/<user>/Documents/AIR-公开版/docs/evidence/xiaohongshu-two-piece-runs-20261206.json`
- 实跑脚本（scratch，24 小时后清理）：`<HERMES_HOME>/profiles/agents-md-code/cache/scratch/run_c3.py`、
  原始输出 `<HERMES_HOME>/profiles/agents-md-code/cache/scratch/c3_run_20261206.json`

## 踩过的坑（不要再踩）

1. **桥默认实现要 playwright，本机没有。** 实跑必须 `export AIR_BRIDGE_BIN=ego-browser`，
   否则报 `NEED_CONFIG: 浏览器桥未安装 Playwright`（C-1/C-2 也踩过同一条）。
2. **笔记页没有 `xsec_token` 打不开详情/评论。** 输入归一不能把查询串丢掉（`note_ref` 特意保留）。
3. **评论区是懒加载的**：`goto` 后要轮询 `page.events()` 等页面自己发 `comment/page`（桥里 8 轮 × 2.5s），
   抓早了就是空。
4. **`Network.enable` 必须在 `goto` 之前**，否则首屏请求抓不到响应体；`page.events()` 里旧事件要先按
   requestId 去重（`stale` 集合），不然会重复计数。
5. **两个 action 共用一个模块文件**，为满足「每项独立 commit」，第一个提交用的是「评论部分」的中间版本
   模块（creator 函数与 creator 用例在第二个提交补上）；不要以为 c890754 的 `xiaohongshu.py` 是最终形态。
6. **脚本数断言读的是文件系统**：拆提交时如果工作区里同时有两个新桥脚本，`len(SCRIPTS)` 已经是 35，
   第一个提交的断言要按当次真实文件数写。

## 任务的成功标准（审查员会看）

1. `air/registry.yaml` 的 `actions:` 下注册 `fetch_xhs_comments`、`fetch_xhs_creator` 两条，
   各单通道、`kind: fetch`、`platform: xiaohongshu`（用例 `test_registry_registers_the_two_xhs_actions` 断言）。
2. 模块 `air/fetch/xiaohongshu.py` 提供两个独立可调用 action，输入归一接受裸 ID 与 URL。
3. 评论含二级：根评论 + `sub_comments`；总数与可见数分开给，`login_limited` / `more_available` 如实标，
   不把「没展开」说成「没有回复」。
4. 创作者：输入 user_id/主页 URL → 昵称/小红书号/简介/关注/粉丝/获赞与收藏 + 笔记列表（标题/类型/点赞/时间/链接）。
5. 登录墙：桥输出 `NEED_CREDENTIAL` 时模块原样抛 `XhsError(error_class=NEED_CREDENTIAL)`，不代登、不造 cookie。
6. 每项至少 1 条离线 pytest（不触网）：共 19 条，假 driver 子进程。
7. `.venv/bin/python -m pytest tests/ -q` 全绿且用例总数不减：改前 1433 passed / 1 skipped →
   改后 1452 passed / 1 skipped（+19）。
8. 每项有真实样本（登录态实跑）：见证据 JSON 与下方自证材料。
9. `docs/channel-status.md` + `README.md`/`README.zh-CN.md` 小红书行更新，新增评论、创作者两条。
10. 不碰既有 `search_xhs`：用例 `test_search_xhs_channel_untouched` 断言其 kind/channel/params 未变；
    `git diff` 中 `air/discover/site_search.py`、`air/browser/*` 零改动。
11. 不 push、不发布、不改版本号、不打 tag：`pyproject.toml` 未动（仍 0.3.0），`git status` 干净，
    `origin/main` 未更新。
12. 请求记账：计划 2 次，实际产品路径 6 次（本次 2 轮 × 2 action = 4，加尝试 1 的 2 次），无额外探路请求。

## 本次 diff 的范围说明（审查员会看）

`git diff 919ccce..HEAD`：

- 新增 `air/fetch/xiaohongshu.py`（270 行，两个 action）
- 新增 `examples/browser_bridge/xhs_comments.sh`（215 行）、`xhs_creator.sh`（231 行）
- `air/registry.yaml`：+22 行（两条 action）
- 新增 `tests/air/test_c3_xiaohongshu_extras.py`（19 条用例）
- `tests/air/test_skeleton.py`：+2 行（动作清单）
- `tests/air/test_bridge_entrypoint.py`：脚本数 33→35
- `docs/channel-status.md`、`README.md`、`README.zh-CN.md`：小红书行
- 新增 `docs/evidence/xiaohongshu-two-piece-runs-20261206.json`、本交接文档

范围外顺手改动：无。

## 已知未覆盖的风险点（审查员会看）

- 「登录墙 → NEED_CREDENTIAL」只有离线用例覆盖：本机浏览器是登录态，没有在真·未登录浏览器里跑过
  桥的这条分支（与 C-2 同类缺口）。
- 评论只取首页 10 条根评论，未做翻页；二级只展开 2 轮。大评论区会一直是 `login_limited=true`。
- 创作者翻页依赖滚动触发 `user_posted`：作品数远超 4 批（约 120+）的账号会返回部分，`more_available=true`。
- 桥对 `__INITIAL_STATE__` 结构有依赖（`noteDetailMap` / `user.userPageData`），小红书改前端结构会让
  `comment_count` 或 creator 字段变 null（不会崩，会降级成空字符串/null）。
- 小红书风控（滑块/验证码）只做了 `blocked` 文本判据 + `PLATFORM_BLOCKED`，本次未触发，未验证。

## 我的自证材料（审查员会看）

- `.venv/bin/python -m pytest tests/ -q` → `1452 passed, 1 skipped in 162.23s`（改前基线 1433 passed / 1 skipped，
  本卡新增 19 条）。
- 实跑（`AIR_BRIDGE_BIN=ego-browser`，走 `air.fetch.xiaohongshu` 真实产品代码路径）：
  - `fetch_xhs_comments('https://www.xiaohongshu.com/explore/6adcd708000000002c01502c?xsec_token=…')`
    → ok，9.9s，`comment_count=470` / 可见 10 条根评论 / 二级 18 条（`sub_comment_total=43`），
    8 条根评论带二级，`login_limited=true`，`captured=3`。
  - `fetch_xhs_creator('5a98c0ece8ac2b0c4e3b363c')` → ok，10.9s，「毒科技数码」，小红书号 63090142606，
    粉丝 2,566 / 关注 66 / 获赞与收藏 11,932，笔记 118 条，`more_available=false`，`captured=3`。
  - 两轮结果一致（第一轮 `sub_comment_total=41`、fans 2,565，差额来自二级展开轮次/主页计数实时变化，
    文档采用第二轮数值）。
- 不涉及界面截图。

## 复现与验证命令（审查员会看）

```bash
cd /Users/<user>/Documents/AIR-公开版
# 1) 离线：不需要网络、不需要登录
.venv/bin/python -m pytest tests/ -q
.venv/bin/python -m pytest tests/air/test_c3_xiaohongshu_extras.py -q

# 2) 真跑（需要本机 ego 浏览器 + 小红书登录态；会产生真实请求）
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_XHS_COMMENTS="bash $PWD/examples/browser_bridge/xhs_comments.sh"
export AIR_BROWSER_CMD_XHS_CREATOR="bash $PWD/examples/browser_bridge/xhs_creator.sh"
.venv/bin/python -c "
from air.fetch.xiaohongshu import fetch_xhs_comments, fetch_xhs_creator
r = fetch_xhs_comments('https://www.xiaohongshu.com/explore/6adcd708000000002c01502c?xsec_token=<从当前会话笔记页复制>')
print(r['comment_count'], r['visible_comment_count'], r['sub_comment_count'], r['login_limited'])
c = fetch_xhs_creator('5a98c0ece8ac2b0c4e3b363c')
print(c['creator']['name'], c['note_count'], c['more_available'])
"
```

原问题（改动前）怎么复现：`from air.fetch import xiaohongshu` → `ModuleNotFoundError`；
`air/registry.yaml` 的 `actions:` 下没有 `fetch_xhs_comments` / `fetch_xhs_creator`。

## 回滚办法（审查员会看）

本卡是纯加法，回滚只需退回提交：

```bash
git reset --hard 919ccce   # 回到卡C-2 结束点（会丢掉本卡三个提交）
# 或只撤某一个：git revert 6f3c4f7 / c890754 / <docs 提交>
```

不影响 `search_xhs` 与其它平台（未改它们的任何文件）。
