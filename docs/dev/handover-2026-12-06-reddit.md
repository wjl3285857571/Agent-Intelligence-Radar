# 交接说明 · 卡A-3 Reddit（搜索验证 + 详情 / 评论 + 代理位）

日期：2026-12-06 · 任务卡：`t_983f536b` · 分支：`main`（**未 push、未发布、未打 tag**）

## 在做什么

给 AIR 补 Reddit 的三件事：①端到端验证既有 `search_reddit`；②新增帖子详情
`fetch_reddit_post`；③新增评论（含二级）`fetch_reddit_comments`，并给详情/评论留
`AIR_REDDIT_PROXY` 的 JSON 路线配置位。

## 工作流程（按时间顺序）

1. 读现状：`air/registry.yaml` 的 `search_reddit`、`air/discover/account_search.py`、
   `examples/browser_bridge/account_search.sh`；参照 `air/fetch/tieba.py`（桥详情/评论）、
   `air/fetch/v2ex.py`（JSON + 代理 + 限流）。
2. 实测网络：`curl` 直连 `search.json` 与 `/r/.../<id>.json` → 都 HTTP 403（HTML 拦截页）；
   `r.jina.ai` 中继 → 200 但正文是 Reddit 的拦截提示；本机无可用正向代理。
3. 探针：用 Ego Lite 桥加载 Reddit 帖子页，确认 `shreddit-post` 属性齐全、正文在
   `[slot="text-body"]`、`shreddit-comment` 是 light DOM（不需要钻 shadow root）。
4. 写 `examples/browser_bridge/reddit.sh`（`AIR_REDDIT_MODE=post|comments`），单跑验证。
   踩坑：`page.evaluate` 里看不到 Node 侧变量，必须当参数传（`page.evaluate((mode)=>…, MODE)`）。
5. 写 `air/fetch/reddit.py`（JSON 路线 + 浏览器路线 + 树形拼装 + 登录墙/风控分类），
   接 registry（2 条 action × 2 通道）、adapters（`reddit_proxy` 探针 + 桥通道映射）、
   pipeline（`fetch_reddit_post` 路由）。
6. 写 17 条离线用例 + 2 条 doctor 熔断口径用例；跑全量 pytest。
7. 实跑：`air discover reddit`、`air fetch <post> --json`、评论链、两条负路径、doctor 三条。
8. 修两个实测发现的问题：
   - 搜索候选混进「评论永久链接」→ `account_search.sh` reddit 分支过滤 `/comment/`；
   - doctor 把 `NEED_CONFIG` 记成通道失败，导致 JSON 通道 6 小时冷却 → `air/doctor.py`
     不再为 `NEED_CONFIG` 记熔断。
9. 文档：`docs/channel-status.md` §M + §E 两处口径、`README.md` / `README.zh-CN.md`
   的 Reddit 行与代理说明、证据 JSON、交付报告。

## 已完成

- `search_reddit` 端到端真验：5/5 条真实帖子 URL，7.24 s（证据 JSON 的 `search_reddit`）。
- `fetch_reddit_post`：662 字正文 + 1 图 + 作者/分数/评论数/时间，8.35 s。
- `fetch_reddit_comments`：100 条可见（53 根 + 47 楼中楼，最深 8 层）/ `comment_count=195`
  / `login_limited=true`，18.76 s。
- JSON 路线实现完成（两种代理写法 + 拦截页分类 + `more` 计数 + 任意深度树），**未对真实上游验证**。
- 全量测试 1351 passed / 1 skipped（基线 1332 + 新增 19：17 条 Reddit + 2 条 doctor）。
- doctor 三条通道：搜索 ok，详情/评论浏览器通道 ok，两条 JSON 通道 NEED_CONFIG（预期）。

## 未完成 / 需要接手者知道

- JSON 路线上游真验：本机无可用代理（`lsof` 只有 proxy-client:1082，用它 curl 得到与直连
  **完全相同**的 403 响应体），`r.jina.ai` 也被 Reddit 拦。要验：配一个能过 Reddit 的
  正向代理，`export AIR_REDDIT_PROXY=http://127.0.0.1:<port>` 后
  `air doctor --action fetch_reddit_post`（会真发一次 `.json`），再
  `python -c` 走 `fetch_reddit_comments_json` 看评论树。
- 登录态全量评论（195 条全展开）：按红线未代登，只做到如实标 `login_limited`。
- Reddit 未接入 `air search --sources` / `pipeline --source`（与快手 / 贴吧同口子，口径待主管定）。

## 卡在哪里

无阻塞。唯一的「没跑到」是 JSON 路线的上游真验，卡在「本机没有可用代理」这个客观条件，
不是代码问题，也不需要用户登录。

## 下一步（接手者第一件事）

如果主管要给 Reddit 的 JSON 路线做验收：提供一个能过 Reddit 的代理，按上面的命令跑一次
`air doctor --action fetch_reddit_post`；否则直接按 §成功标准 逐条复核本卡的浏览器路线结论。

## 本地文件路径（绝对路径）

- 新模块：`/Users/<user>/Documents/AIR-公开版/air/fetch/reddit.py`
- 新桥脚本：`/Users/<user>/Documents/AIR-公开版/examples/browser_bridge/reddit.sh`
- 改：`air/registry.yaml`、`air/adapters.py`、`air/pipeline.py`、`air/doctor.py`、
  `examples/browser_bridge/account_search.sh`、`tests/air/test_skeleton.py`、
  `tests/air/test_bridge_entrypoint.py`（均在同一仓库根下）
- 新测试：`tests/air/test_reddit_fetch.py`、`tests/air/test_doctor_health_policy.py`
- 证据：`docs/evidence/reddit-runs-20261206.json`
- 报告：`docs/dev/reddit-report-20261206.md`
- 本交接：`docs/dev/handover-2026-12-06-reddit.md`
- 临时脚本（不在仓库，24 小时内会被清理）：
  `<HERMES_HOME>/profiles/agents-md-code/cache/scratch/reddit_evidence_all.py`（证据脚本）、
  `reddit_probe.sh`、`reddit_arg_probe.sh`、`reddit_live_runs.py`（早期版本）

## 踩过的坑（不要再踩）

1. **`page.evaluate` 的作用域**：Node 侧的 `const MODE` 在页面上下文里不存在，直接引用报
   `ReferenceError: MODE is not defined`。ego 的 `page.evaluate(fn, arg)` **支持传参**（实测
   `page.evaluate((x)=>typeof x, "hello")` 返回 `"hello"`），把模式当参数传即可，不要把动态值
   拼进 JS 源码。
2. **`shreddit-comment` 是 light DOM**：不需要 `shadowRoot` 遍历，`el.querySelector('[slot="comment"]')`
   就能拿到正文；父子关系用 `el.parentElement.closest("shreddit-comment")` 推。
3. **`user-logged-in` 属性不可靠**：游客页上它也是空属性存在。判登录态改用「页头有没有
   `/login` / `/register` 链接 + 正文有没有 Log Out」。
4. **Reddit 拦的是 IP，不是 UA/cookie**：直连 `.json`、经本地 1082、经 `r.jina.ai` 全部 403，
   返回的都是同一张拦截页（189908 字节）。所以 JSON 路线必须配出口代理，浏览器路线才是在
   本机可用的那条。
5. **doctor 会把 NEED_CONFIG 记成通道失败**（本卡已修）：不修的话，裸 shell 跑两次 doctor
   就把 `reddit_post_json` 冻 6 小时，之后即使配好代理也调不到（链式路由报
   「cooling down」而不是 NEED_CONFIG）。验证时若看到 cooling，先看
   `~/Library/Caches/air/health.json`。
6. **`run_chain` 的 callables 必须覆盖 action 的全部通道**：只传一个通道的 callable、不传
   `channel_ids` 时，另一个通道会因 `KeyError` 记成 `UPSTREAM_BROKEN`，把负路径结论搞脏
   （我第一次就这么写，污染了 health 记录）。用 `channel_ids=[...]` 精确选择。

## 任务的成功标准（审查员会看，逐条）

1. `search_reddit` 端到端真实跑一次：**通过** —— 5/5 条真实帖子 URL、`source_channel=reddit_search`、
   7.24 s（证据 `docs/evidence/reddit-runs-20261206.json` → `runs.search_reddit`）。无登录/无桥时
   不报假空：无桥 → `NEED_CONFIG`（有负路径实跑），登录墙 → `NEED_CREDENTIAL`（离线用例覆盖）。
2. `fetch_reddit_post`（kind: fetch）注册 + 模块 + ≥1 离线用例 + 实跑：**通过** —— registry
   `fetch_reddit_post` 两通道；`air fetch <url> --json` 实跑返回 662 字正文 + 1 图 + 元数据；
   17 条离线用例中覆盖详情字段、selftext/链接帖、登录墙、风控、无桥、非 Reddit URL。
3. `fetch_reddit_comments`（kind: fetch，独立 action）：**通过** —— 根评论 + 二级（及更深）
   回复树（实跑 53 根 + 47 楼中楼）；游客拿不到的层级如实标 `login_limited=true` +
   `visible_comment_count` / `comment_count` 两个数，且 `more_available=true`。
4. JSON 代理配置位（`AIR_REDDIT_PROXY` 环境变量/param，走 `https://www.reddit.com<path>.json`）：
   **实现完成、上游未验** —— 两条 JSON 通道注册在链首，未配时 `NEED_CONFIG` 并落浏览器通道；
   两种代理写法有离线用例；本机无可用代理，未对真实上游跑过（如实写进报告与 §M.5）。
5. 全量 pytest 全绿、用例数不减：**通过** —— `1351 passed, 1 skipped`（基线 1332，新增 19）。
6. 每项实跑记录（真实输出或被拦的原因 + 错误码）：**通过** —— 见报告 §一/§二 与证据 JSON；
   被拦的写了 `HTTP 403` + 189908 字节拦截页 + `r.jina.ai` 的具体正文。
7. 代理配置位写进 README / 通道文档：**通过** —— `README.md` / `README.zh-CN.md` 的 Reddit 段
   与 `docs/channel-status.md` §M.5。
8. `docs/channel-status.md` + README 矩阵同步 Reddit 行：**通过** —— §M 新增、§E 汇总行与
   注意事项 3/5 更新、两个 README 的 Reddit 行与通道计数更新。
9. 不 push、不发布、不改版本号、不打 tag：**通过** —— 见文末状态。
10. 不碰已有通道既有行为（search_reddit 只做验证与必要修正）：**通过** —— 唯一改动是
    reddit 分支过滤评论永久链接；知乎 / 雪球分支与 `account_search.py` 未动。
11. 浏览器桥脚本退出必关空间：**通过** —— `reddit.sh` 结尾
    `try { await task.finish({ keep: [] }); } catch (e) {}`。

## 本次 diff 的范围说明（审查员会看）

完整 diff：`git diff c0db074..HEAD`（本卡 4 个提交：`06740d0` doctor 熔断口径 / `0938bd7`
搜索过滤评论链接 / `d1879fe` 详情 + 评论 + 代理位 / 最后一个 `docs(reddit)` 文档提交）。

| 文件 | 为什么在范围内 |
|---|---|
| `air/fetch/reddit.py`（新） | 详情 / 评论两条通道的实现 |
| `examples/browser_bridge/reddit.sh`（新） | 详情 / 评论共用的桥脚本 |
| `air/registry.yaml` | 2 条 action × 2 通道 + `platform_fetch.reddit` + `search_reddit` 注释按实测更新 |
| `air/adapters.py` | `reddit_proxy` 探针 + `_BRIDGE_CHANNELS` 两条桥通道映射 |
| `air/pipeline.py` | `fetch_reddit_post` 的 FETCH_ROUTES 路由（`air fetch <reddit url>` 需要） |
| `air/doctor.py` | **范围外但必要**：不修的话 doctor 一次就把 JSON 通道冻 6 小时，本卡的代理位等于配了也用不上 |
| `examples/browser_bridge/account_search.sh` | reddit 分支过滤评论永久链接（验证中发现的问题，仅 reddit 分支） |
| `tests/air/test_reddit_fetch.py`（新） | 17 条离线用例 |
| `tests/air/test_doctor_health_policy.py`（新） | 2 条用例锁住 doctor 的熔断口径 |
| `tests/air/test_skeleton.py`、`tests/air/test_bridge_entrypoint.py` | action 清单 + 桥脚本计数（25→26）同步 |
| `docs/channel-status.md`、`README.md`、`README.zh-CN.md`、`docs/evidence/…`、`docs/dev/…` | 文档与证据同步 |

范围外顺手改动：无（`air/doctor.py` 已在上面单独标为必要改动）。

## 已知未覆盖的风险点（审查员会看）

- **JSON 路线从未对真实上游跑过**：只有离线用例。风险集中在 `_get_json` 的代理分支
  （`Request.set_proxy` 走 CONNECT）与 Reddit listing 的真实字段名；一旦配了代理可能发现
  字段缺失或代理不支持 CONNECT。
- **`reddit_proxy` 探针会真发一次请求**：doctor 每次跑 `fetch_reddit_*` 都会请求一次
  `AIR_PROBE_REDDIT_URL`（默认一篇固定帖子）。与 `v2ex_proxy_hot` 同口径，但确实是网络副作用。
- **游客态楼层数上限不稳定**：实测 100 条，Reddit 可能调这个上限；`login_limited` 判据是
  「可见数 < comment_count」，上限变化不会产生错判，但可见数会变。
- **深层回复**：树形拼装靠 `parent_id`；若页面把某层折叠掉，该层回复会变成根节点（`parent_id`
  仍保留，不会丢数据，但层级会被拉平）。
- **`reddit.sh` 的登录/风控判据未按登录态校准**：`login_wall` 正则
  （`log in to continue|登录后查看`）只在本机游客态验过「不为真」；真实登录墙长什么样没有样本。
- **doctor 熔断口径的改动影响所有通道**：`NEED_CONFIG` 不再记失败（这是修 bug），但会改变
  既有 health 文件里那些被冻住的通道的后续行为（它们解冻后不再因为缺配置被重新冻住）。

## 我的自证材料（审查员会看）

```
$ .venv/bin/python -m pytest tests/ -q
1351 passed, 1 skipped in 139.08s (0:02:19)        # 改前：1332 passed, 1 skipped

$ .venv/bin/python -m pytest tests/air/test_reddit_fetch.py tests/air/test_doctor_health_policy.py -q
19 passed in 9.50s

$ air discover reddit --query "AI agent" --limit 5        → 5/5 条真实帖子 URL，7.24 s
$ air fetch <reddit post> --json                         → 662 字正文 + 1 图 + score 224 + comment_count 195
$ run_chain("fetch_reddit_comments", …)                  → 100 visible / 195 total，53 根 + 47 楼中楼，login_limited=true
$ air doctor --action {search_reddit,fetch_reddit_post,fetch_reddit_comments}  → ok / (NEED_CONFIG+ok) / (NEED_CONFIG+ok)
```

原始输出全在 `docs/evidence/reddit-runs-20261206.json`（含每次 attempt 的通道、错误类、耗时）。
界面截图：不涉及（纯 CLI / 库）。

## 复现与验证命令（审查员会看）

```bash
cd /Users/<user>/Documents/AIR-公开版
.venv/bin/python -m pytest tests/ -q                      # 期望 1351 passed, 1 skipped

# 浏览器路线（需要 Ego Lite 或任何符合桥协议的实现）
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_REDDIT_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh"
export AIR_BROWSER_CMD_REDDIT="bash $PWD/examples/browser_bridge/reddit.sh"
.venv/bin/python -m air discover reddit --query "AI agent" --limit 5
.venv/bin/python -m air fetch 'https://www.reddit.com/r/AI_Agents/comments/1ybrgnz/i_stopped_using_ai_for_7_days_didnt_expect_this/' --json
.venv/bin/python -m air doctor --action fetch_reddit_post

# 复现「直连被拦」的原始结论
curl -sS -o /dev/null -w '%{http_code} %{size_download}\n' \
  'https://www.reddit.com/search.json?q=AI%20agent&limit=5'      # 期望 403 189908
```

注意：`air fetch` 的 Reddit 路由会先试 `reddit_post_json`（没配代理 → NEED_CONFIG）再落
浏览器通道，两次 attempt 都记在输出的 `meta` / 证据里，属预期行为。

## 回滚办法（审查员会看）

```bash
cd /Users/<user>/Documents/AIR-公开版
git revert --no-edit <docs commit> d1879fe 0938bd7 06740d0   # 或直接
git reset --hard 51fc0d3                                     # 回到卡A-2 交付点（会丢本卡全部改动）
rm -f air/fetch/reddit.py examples/browser_bridge/reddit.sh tests/air/test_reddit_fetch.py \
      tests/air/test_doctor_health_policy.py                  # 若只删新增文件
```

`air/doctor.py` 单独回滚：`git checkout 06740d0^ -- air/doctor.py`（熔断口径会退回「NEED_CONFIG
也记失败」，届时 doctor 一次就会把 JSON 通道冻 6 小时）。

## 收尾状态

- 4 个提交在 `main`：`06740d0`（doctor 熔断口径）、`0938bd7`（搜索过滤评论链接）、
  `d1879fe`（详情 + 评论 + JSON 代理位）、文档提交（阶段 M / README / 证据 / 报告 / 本文件）。
- 未 push、未发布、`pyproject.toml` 仍 `0.3.0`、未打 tag、工作区干净。
- 审查卡请主 profile 派给 `agents-md-review`。
