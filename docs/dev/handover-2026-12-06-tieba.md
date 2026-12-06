# 交接说明 · 卡 A-2：百度贴吧（搜索 / 详情 / 评论）

- 任务卡：`t_47d18079`（AIR 补缺批次 · 卡 A-2）
- 日期：2026-12-06 ｜ 仓库：`/Users/<user>/Documents/AIR-公开版` ｜ 分支：`main`（**未 push**）
- 交付报告：`docs/dev/tieba-report-20261206.md`

## 在做什么

给 AIR 补上百度贴吧三条通道：`search_tieba`（关键词搜索，走游客移动端 JSON）、
`fetch_tieba_post`（帖子详情）、`fetch_tieba_comments`（根楼层 + 楼中楼）。
搜索走 HTTP，详情/评论走游客态浏览器桥读页面自己发的 `/c/f/pb/page_pc`。

## 工作流程（按时间顺序）

1. 读参照实现：`air/discover/kuaishou.py`、`air/fetch/kuaishou.py`、`examples/browser_bridge/kuaishou.sh`、`air/fetch/v2ex.py`（http_json + 限流）、`air/registry.yaml` 的 actions / platform_fetch、`air/adapters.py` 探针表、`air/pipeline.py` 的 `FETCH_ROUTES`。
2. 实测入口（curl）：搜索 JSON HTTP 200 真实数据；`/p/<tid>`、`/mo/q/m?kz=`、`/p/totalComment`、`/p/comment`、`/f?kw=`、`/c/f/pb/page(_pc)` 全部 403 或 `error_code=110001`（要 `sign`）。
3. 实测浏览器：ego-browser 游客态能正常渲染 `/p/<tid>`，页面自己发 `/c/f/pb/page_pc`（82316 字节），含 `thread` / `first_floor` / `post_list` / `sub_post_list` / `user_list`。**这是详情/评论的唯一可行来源。**
4. 写 `air/discover/tieba.py` + registry + doctor 探针 + CLI，11 条离线用例，实跑 `air discover tieba`，全量测试 1317 passed，提交 `1fe15ea`。
5. 写 `examples/browser_bridge/tieba.sh`（`AIR_TIEBA_MODE=post|comments`）+ `air/fetch/tieba.py` + 两条 registry action + `_BRIDGE_CHANNELS` + throttle + `FETCH_ROUTES`，15 条离线用例，实跑取证，1330 passed，提交 `da31c15`。
6. 文档：`docs/channel-status.md` 阶段 L + README 中英矩阵与计数 + 证据 JSON，1330 passed，提交 `9bdd39a`。
7. 自查发现 `login_limited` 判据过宽（桥把「立即登录」按钮文案当折叠提示，恒为真）→ 改为以 `reply_num + 1` 与楼层数比较为主判据，补 2 条用例，重跑取证，1332 passed，提交 `ed46cce`。

## 已完成

- 三条通道实现 + 注册 + CLI 路由（`air discover tieba`、`air fetch <帖子 URL>`）+ doctor 探针，`air doctor --action <每条>` 全 `ok`。
- 26 条离线用例（11 discover + 15 fetch），全量 `1332 passed, 1 skipped`（基线 1306 + 1，用例数不减）。
- 真实样本实跑：搜索 5/5 条；详情 125 字正文 + 2 图 + 38 回复 / 14 楼；评论 13 根楼层 + 19 楼中楼 / `comment_count=38`。
- 证据：`docs/evidence/tieba-runs-20261206.json`（真实取数原样落盘，含 `http_requests` 计数）。
- 文档：`docs/channel-status.md` 阶段 L、README 中英通道矩阵贴吧行、顶部账本计数（28 平台 / 65 通道 / 57 ok）。

## 未完成

- **多页评论合并只在离线用例里验证过**：本次样本 `page.total_page=1`，没在真实多页帖上跑过 `_posts()` 的跨页去重。
- **登录态未做**：按红线未代登。热帖全量楼层要登录态浏览器才有（本卡只做到如实标 `login_limited`）。
- **贴吧没接进 `air search --sources` / `pipeline --source`**：与快手同口径，主管未定口径前不动（见「下一步」）。

## 卡在哪里

没有卡住项。无阻塞、无待决定的前置条件。

## 下一步（接手者第一件事）

1. 跑一次回归：`.venv/bin/python -m pytest tests/ -q`（应 `1332 passed, 1 skipped`）。
2. 如果要验证真实取数：`export AIR_BRIDGE_BIN=ego-browser` + `export AIR_BROWSER_CMD_TIEBA="bash $PWD/examples/browser_bridge/tieba.sh"`，再跑 `air discover tieba --query 手机 --limit 5` 与 `air fetch 'https://tieba.baidu.com/p/11253648576' --json`。
3. 若要收口「贴吧进 `air search --sources`」：先请主管定口径（快手那张卡也留了同一个口子）。

## 本地文件路径（全部绝对路径）

新增：
- `/Users/<user>/Documents/AIR-公开版/air/discover/tieba.py`
- `/Users/<user>/Documents/AIR-公开版/air/fetch/tieba.py`
- `/Users/<user>/Documents/AIR-公开版/examples/browser_bridge/tieba.sh`
- `/Users/<user>/Documents/AIR-公开版/tests/air/test_tieba_discover.py`
- `/Users/<user>/Documents/AIR-公开版/tests/air/test_tieba_fetch.py`
- `/Users/<user>/Documents/AIR-公开版/docs/evidence/tieba-runs-20261206.json`
- `/Users/<user>/Documents/AIR-公开版/docs/dev/tieba-report-20261206.md`
- `/Users/<user>/Documents/AIR-公开版/docs/dev/handover-2026-12-06-tieba.md`（本文件）

改动：
- `air/registry.yaml`（`platform_fetch.tieba` + 3 条 action）
- `air/adapters.py`（doctor 探针 `tieba_search` + `_BRIDGE_CHANNELS` 两条）
- `air/__main__.py`（`discover` 子命令加 `tieba` + 分支）
- `air/pipeline.py`（`FETCH_ROUTES` 加 tieba 路由）
- `air/browser/throttle.py`（`tieba.baidu.com` → `tieba` 槽）
- `tests/air/test_skeleton.py`（期望 action 集合）
- `tests/air/test_bridge_entrypoint.py`（桥脚本计数 24 → 25）
- `docs/channel-status.md`、`README.md`、`README.zh-CN.md`

一次性脚本（不在仓库里，需要可重建）：
- `/tmp/tieba_evidence.py`（取证脚本）、`/tmp/tb_probe.sh`、`/tmp/tb_probe2.sh`、`/tmp/tb_dump.sh`（探针）

## 踩过的坑（不要再踩）

1. **默认浏览器桥在这台机器上不可用**：`python3 -m air.bridge run` 报 `NEED_CONFIG: 未安装 Playwright`（`.venv` 里也没有 playwright）。本机要用 `AIR_BRIDGE_BIN=ego-browser`（`/Users/<user>/.local/bin/ego-browser`）。不设这个变量，所有桥通道都会 `NEED_CONFIG`，不是代码问题。
2. **贴吧的直连路径几乎全是 403**：`/p/<tid>`、`/mo/q/m?kz=`、`/p/comment`、`/f?kw=`、`/p/totalComment` 都是 HTTP 403 + `百度安全验证`；`/c/f/pb/page`、`/c/f/pb/page_pc` 直连返回 HTTP 200 但 `error_code=110001 未知错误`（要 `sign`）。别再试「换个 UA 直连」——桌面 UA / 移动 UA 都试过。
3. **`/mo/q/newcomment`、`/mo/q/comment` 返回的是 SPA 空壳**（HTTP 200、5821 字节、无数据），别把「200」当「有数据」。
4. **`thread.reply_num` ≠ 页面给的楼层数**：实测 38 回复 / 14 楼（游客折叠）。写判据时不要用 DOM 里的「立即登录」——每个页面都有，会让 `login_limited` 恒为真。已改成 `reply_num + 1 > 楼层数`。
5. **阶段字母别抢**：`docs/channel-status.md` 里「阶段 K」已被 `supadata_transcript` / `groq_probe` 占用（编号是乱序的），贴吧这一批顺延成**阶段 L**。下次加阶段先 `grep -n "^# 阶段"`。
6. **`post_list` 里的 `floor` 字段实测全是 0**（只有 `first_floor` 是 1），别拿它当楼层号，用顺序或 pid。
7. **`user_list` 不一定覆盖所有 author_id**：实测有个楼中楼作者不在 `user_list` 里，`author` 落空串。要显示昵称得自己判空，不要造名字。
8. **`air doctor --action` 只认最后一个**（多次传只跑最后一条），要逐条跑。
9. **`air fetch --json` 的 raw 结果里没有 `channel` 键**（`raw_value=True` 的路由直接打印结果字典），与快手一致，别以为是丢字段。

## 任务的成功标准（逐条，审查员会看）

任务卡「完成判据」+ 我在实现中细化的可验证条目，逐条对照：

| # | 标准 | 结果 | 证据 |
|---|---|---|---|
| 1 | `.venv/bin/python -m pytest tests/ -q` 全绿，用例总数不减 | ✅ `1332 passed, 1 skipped`（基线 1306 + 1） | 报告 §一.4 |
| 2 | `search_tieba` 有 registry 注册 + 模块 + ≥1 条 pytest + 真实样本实跑 | ✅ registry `search_tieba`/`tieba_search`；11 条用例；实跑 5/5 条 | `docs/evidence/tieba-runs-20261206.json` 的 `search` 段、阶段 L.3 |
| 3 | 搜索返回结构化字段（标题/链接 tid/作者/回复数） | ✅ `title / url(https://tieba.baidu.com/p/<tid>) / author / metrics.reply_count` 等 | `test_search_returns_structured_candidates` |
| 4 | `fetch_tieba_post` 注册 + 模块 + 测试 + 实跑，正文 + 楼层 | ✅ 正文 125 字 + 2 图 + `floor_count=14` | 报告 §一.2 |
| 5 | 详情 JSON 接口优先，探不到才走桥，且要说明探到了什么 | ✅ 探了 8 个直连路径全 403/110001，结论写进模块 docstring 与阶段 L.1 表 | `air/fetch/tieba.py` 头部注释 |
| 6 | 评论/回复是与详情分开的独立能力（根楼层 + 楼中楼） | ✅ 独立 action `fetch_tieba_comments` / 通道 `tieba_comments` | registry + `test_comments_keep_root_floors_and_sub_floors` |
| 7 | 游客拿不到的层级如实标 `sub_comments_available=false`，不把「登录才展开」说成「没有回复」 | ✅ 楼中楼实测拿到了（19 条）→ `true`；热帖楼层不全 → `login_limited=true` + `comment_count` vs `visible_post_num` 两个数 | 阶段 L.2、`test_comments_mark_sub_comments_unavailable_when_the_page_gives_none` |
| 8 | 游客不可达的项如实记 `NEED_CREDENTIAL`/`PLATFORM_BLOCKED`，不许假空 | ✅ 代码路径齐：风控 → `PLATFORM_BLOCKED`、登录墙 → `NEED_CREDENTIAL`、真空 → `EMPTY_RESULT`；本卡无触发项（三条都可达） | 用例 6 条错误映射 |
| 9 | 每项有真实样本实跑记录（关键词/链接），证据落 `docs/evidence/`，报告贴命令 + 原始输出 | ✅ `docs/evidence/tieba-runs-20261206.json` + 报告 §一 | 报告 |
| 10 | `docs/channel-status.md` 与 README 通道矩阵同步加贴吧行 | ✅ 阶段 L + README 中英矩阵 + 计数 | 提交 `9bdd39a` |
| 11 | 不 push、不改版本号、不打 tag、不碰已有通道既有行为 | ✅ 4 个提交在 `main`，未 push，`0.3.0` 未动 | `git log` |
| 12 | 真实请求次数记账（计划/实际） | ✅ 报告 §四 | 报告 §四 |

## 本次 diff 的范围说明（审查员会看）

`git diff --stat 51fc0d3..HEAD` → 16 文件、+1532 / −4。逐个说明为什么在范围内：

- `air/discover/tieba.py`（新，187 行）：卡 A-2 第 1 项。
- `air/fetch/tieba.py`（新，287 行）：卡 A-2 第 2、3 项。
- `examples/browser_bridge/tieba.sh`（新，157 行）：详情/评论的取数载体，卡 A-2 第 2 项要求「探不到走浏览器桥」。
- `tests/air/test_tieba_discover.py`（新，177 行）、`tests/air/test_tieba_fetch.py`（新，302 行）：每项 ≥1 条用例。
- `air/registry.yaml`（+32）：`platform_fetch.tieba` + 3 条 action，任务书明确要求。
- `air/adapters.py`（+11）：doctor 探针 `tieba_search`（HTTP 通道需要探针，否则 doctor 报 `no_probe`）+ `_BRIDGE_CHANNELS` 两条（`bridge_command` 探针靠它把命令映射到脚本名）。
- `air/__main__.py`（+8）：`discover` 子命令加 `tieba` + 分支。
- `air/pipeline.py`（+3）：`FETCH_ROUTES` 加 tieba 路由，让 `air fetch <帖子 URL>` 能走通。
- `air/browser/throttle.py`（+1）：`tieba.baidu.com` → `tieba` 并发槽。
- `tests/air/test_skeleton.py`（+2）：期望 action 集合是硬编码的，不加会红。
- `tests/air/test_bridge_entrypoint.py`（+1/−1）：桥脚本数量断言 24 → 25，是新增脚本的必要同步。
- `docs/channel-status.md`（+105）、`README.md` / `README.zh-CN.md`（各 +3/−1）：完成判据要求。
- `docs/evidence/tieba-runs-20261206.json`（新，256 行）：实跑证据。

**范围外的顺手改动：无。** 两处刻意没动：
1. `air/registry.yaml` 里 `platform_fetch.kuaishou` 有一条重复的 `evidence` 键（内容是脉脉的），是上一张卡留下的 YAML 重复键（`yaml.safe_load` 只保留最后一条），不属于本卡范围，未修。
2. `README.md` 第 30 行「search any topic across 26 platforms」是改前就已过时的数字（改前实际 27），未改，避免混进无关 diff。

## 已知未覆盖的风险点（审查员会看）

1. **多页评论**：`_posts()` 跨页合并 + pid 去重只有离线用例覆盖；真实多页帖（`page.total_page > 1`）没跑到。桥只捕获页面在加载/滚动中自己发出的 `page_pc`，不点「下一页」，所以长帖大概率仍只拿到第一页 → 表现是 `login_limited=true` 而不是报错。
2. **`login_limited` 的语义是「可见楼层数 < 回复数 + 1」**：如果上游 `reply_num` 包含已删除楼层，会把「删楼」误报成「被折叠」。这是保守方向的误报（宁可说可能不全），但确实是误报。
3. **`author` 可能为空**：`user_list` 不覆盖所有 `author_id`（实测有楼中楼作者缺失），此时返回空串而不是猜昵称。
4. **桥通道的 `min_interval_ms` 未强制**：并发由 `slot("tieba")` 限制，频率没有强制。搜索通道的 3000 ms 是真实生效的。与既有浏览器通道同口径，但属于「声明了没落实」。
5. **`post_list[].floor` 实测全为 0**，所以输出里的 `floor` 字段不可靠（保留原值，未编造楼层号）。
6. **依赖本机 ego-browser**：换成默认内置桥需要 `pip install playwright && playwright install chromium`，否则 `NEED_CONFIG`。
7. **未做登录态**：热帖全量楼层、以及可能的更多折叠区（「展开」类）都拿不到，按红线不代登。

## 我的自证材料（审查员会看）

实际跑过的命令与关键结果：

```
$ .venv/bin/python -m pytest tests/ -q
1332 passed, 1 skipped in 111.75s

$ .venv/bin/python -m pytest tests/air/test_tieba_discover.py tests/air/test_tieba_fetch.py -q
26 passed in 0.40s

$ .venv/bin/python -m air discover tieba --query 手机 --limit 5
（5 行结果，见报告 §一.1；dropped: {}）

$ AIR_BRIDGE_BIN=ego-browser AIR_BROWSER_CMD_TIEBA="bash $PWD/examples/browser_bridge/tieba.sh" \
  .venv/bin/python -m air fetch 'https://tieba.baidu.com/p/11253648576' --json
title: 求三千元左右手机推荐 | author: 混饭吃v个22 | forum: {'id': 153, 'name': '手机'}
text_len: 125 | images: 2 | reply_count: 38 | login_limited: True

$ AIR_TIEBA_MODE=post bash examples/browser_bridge/tieba.sh 'https://tieba.baidu.com/p/11253648576'
{"pages":[{...}],"captured":1,"state":{"body_len":1317,"login_wall":true,"risk":false},"complete":true}

$ for a in search_tieba fetch_tieba_post fetch_tieba_comments; do .venv/bin/python -m air doctor --action $a; done
search_tieba | tieba_search | ok | 888.14 | tieba mobile search JSON returned 19 posts
fetch_tieba_post | tieba_post | ok | 0.85 | 桥已配置（AIR_BROWSER_CMD_TIEBA → tieba.sh）
fetch_tieba_comments | tieba_comments | ok | 0.88 | 桥已配置（AIR_BROWSER_CMD_TIEBA → tieba.sh）
```

界面截图：无（纯 CLI 通道，不涉及界面）。

## 复现与验证命令（审查员会看）

原问题怎么复现（改前状态）：仓库里零贴吧实现 —— `grep -ri "tieba\|贴吧" air/` 改前无命中；
`air discover tieba` 改前是 argparse 的 `invalid choice`。

建议审查员跑：

```bash
cd /Users/<user>/Documents/AIR-公开版

# 1) 离线全量（不触网、不开浏览器）
.venv/bin/python -m pytest tests/ -q

# 2) 只跑本卡新增
.venv/bin/python -m pytest tests/air/test_tieba_discover.py tests/air/test_tieba_fetch.py -q

# 3) 真实取数（会触网 + 开浏览器；每次搜索 1 个 HTTP 请求，每条桥通道 1 次页面加载）
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_TIEBA="bash $PWD/examples/browser_bridge/tieba.sh"
.venv/bin/python -m air discover tieba --query 手机 --limit 5
.venv/bin/python -m air fetch 'https://tieba.baidu.com/p/11253648576' --json
.venv/bin/python -m air doctor --action search_tieba

# 4) 直连 HTTP 风控墙（复现「为什么不用直连」）
curl -sS -o /dev/null -w '%{http_code}\n' 'https://tieba.baidu.com/p/11253648576'   # 403
```

## 回滚办法（审查员会看）

四个提交都是新增文件 + 少量接线，回滚用反向提交即可，不涉及数据迁移：

```bash
cd /Users/<user>/Documents/AIR-公开版
git revert --no-edit ed46cce 9bdd39a da31c15 1fe15ea   # 保留历史
# 或直接退回上一张卡的状态（快手交付点）
git reset --hard 51fc0d3
```

回滚后需要一起退的接线点（都在上面 4 个提交里）：`air/registry.yaml` 的 `tieba`
条目、`air/adapters.py` 的 `tieba_search` 探针与两条 `_BRIDGE_CHANNELS`、
`air/__main__.py` 的 `tieba` 子命令、`air/pipeline.py` 的 `FETCH_ROUTES` 条目、
`air/browser/throttle.py` 的 host 映射、`tests/air/test_skeleton.py` 与
`tests/air/test_bridge_entrypoint.py` 的两处计数/集合断言。

无生产配置、无凭据、无用户数据被改动，所以不存在需要清理的外部状态。
