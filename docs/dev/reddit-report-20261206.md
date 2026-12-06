# 卡A-3 交付报告：Reddit（搜索验证 + 详情 / 评论 + 代理位）

日期：2026-12-06 · 仓库：`/Users/<user>/Documents/AIR-公开版` · 分支：`main`（未 push）
基线：`.venv/bin/python -m pytest tests/ -q` → **1332 passed, 1 skipped**
收尾：同命令 → **1351 passed, 1 skipped**（新增 19 条用例：17 条 Reddit + 2 条 doctor 熔断口径）

---

## 一、已实测通过

### 1. `search_reddit`（验证既有通道，端到端首次真验）

命令（桥 = 本机 Ego Lite）：

```bash
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_REDDIT_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh"
.venv/bin/python -m air discover reddit --query "AI agent" --limit 5
```

原始输出（节选，全量在 `docs/evidence/reddit-runs-20261206.json`）：

```
i stopped using AI for 7 days. didn't expect this                       | reddit | | | https://www.reddit.com/r/AI_Agents/comments/1ybrgnz/i_stopped_using_ai_for_7_days_didnt_expect_this/
2026 is almost done, what AI has improved your life the most?           | reddit | | | https://www.reddit.com/r/AI_Agents/comments/1yb3lhe/2026_is_almost_done_what_ai_has_improved_your/
OMG, much worse than I thought!!                                        | reddit | | | https://www.reddit.com/r/AIBubble/comments/1ydpglh/omg_much_worse_than_i_thought/
If you're new to AI agents, stop watching tutorials and do this instead | reddit | | | https://www.reddit.com/r/AI_Agents/comments/1y5uckh/if_youre_new_to_ai_agents_stop_watching_tutorials/
Which agent should we use in 2027 ? I need a new agent ASAP             | reddit | | | https://www.reddit.com/r/rep/comments/1yaj71a/which_agent_should_we_use_in_2027_i_need_a_new/
dropped: {}
```

结论：**5/5 条真实帖子 URL，7.24 s，`source_channel=reddit_search`**。游客态就能读到，
不需要登录（桥的 `authenticated=true` 来自「读到结果行」，不是登录正证据——这一点在
registry 注释里如实写了）。作者 / 时间在游客态为空，如实留空不推算。

**必要修正（1 处）**：搜索结果页会同时列出评论永久链接（`/comments/<id>/comment/<cid>/`），
第一版实测混进了一条「评论」当帖子。已在 `account_search.sh` 的 reddit 分支加一行过滤
（跳过 `/comment/` 落点），复跑 5/5 全是帖子 URL。只动 reddit 分支，知乎 / 雪球分支未碰。

### 2. `fetch_reddit_post`（新增）

```bash
export AIR_BROWSER_CMD_REDDIT="bash $PWD/examples/browser_bridge/reddit.sh"
.venv/bin/python -m air fetch 'https://www.reddit.com/r/AI_Agents/comments/1ybrgnz/i_stopped_using_ai_for_7_days_didnt_expect_this/' --json
```

真实结果：`id=1ybrgnz` / 标题「i stopped using AI for 7 days. didn't expect this」/
作者 `Ganesh_1602` / `r/AI_Agents` / 正文 **662 字**（`text_source=dom_selftext`）/
1 张图 `https://i.redd.it/gqujlodqi3yd1.png` / `score=224` / `upvote_ratio=0.9117` /
`comment_count=195` / `created_at=2026-12-03T11:09:33.493Z` / `post_type=text`，8.35 s。
链式路由的两次 attempt：`reddit_post_json=NEED_CONFIG`（没配代理）→ `reddit_post_browser=ok`。

### 3. `fetch_reddit_comments`（新增，含二级回复）

同一帖，走 `run_chain("fetch_reddit_comments", …)`：

```
comment_count=195  visible_comment_count=100  roots=53  sub_comment_count=47
sub_comments_available=true  login_limited=true  more_available=true  18.76 s
```

首条根评论 `19tk9kb43mqrm`（作者 `Future_Childhood8229`，`score=84`，303 字，带 3 条二级回复），
最深嵌套 8 层。**游客态只渲染 100 / 195 条**，所以 `login_limited=true` 并同时给
`visible_comment_count` 与 `comment_count` 两个数——没有把「要登录才展开」说成「没有回复」。

### 4. 负路径（都实测到真实错误类，非假空）

| 场景 | 结果 |
|---|---|
| 只跑 JSON 通道、没配 `AIR_REDDIT_PROXY` | `NEED_CONFIG`：`reddit_proxy_not_configured: 直连 reddit.com/*.json 实测 HTTP 403…` |
| 只跑浏览器通道、没配桥 | `NEED_CONFIG`：`未配置浏览器桥：请设置 AIR_BROWSER_CMD_REDDIT…` |
| 直连 `https://www.reddit.com/search.json?q=AI%20agent&limit=5` | **HTTP 403，189908 字节 HTML 拦截页**（`body class=theme-beta`） |
| 直连 `/r/AI_Agents/comments/1ybrgnz.json?limit=5` | **HTTP 403**，同上 |
| `https://r.jina.ai/https://www.reddit.com/.../<id>.json` | HTTP 200，但正文是 `You've been blocked by network security` |

> 与卡面「无登录无代理 → NEED_CREDENTIAL」的偏差：没配**桥**时本仓库的既有约定是
> `NEED_CONFIG`（缺配置，不是缺登录；知乎 / 雪球 / 贴吧同口径），我沿用既有口径没有改成
> `NEED_CREDENTIAL`。真正撞登录墙（页面出现登录入口且拿不到内容）才报 `NEED_CREDENTIAL`，
> 这条路径有离线用例覆盖、本机没有真实样本（游客态能读，没撞墙）。

### 5. doctor 三条通道

```
search_reddit          | reddit_search           | ok     |             | 0.81 | 桥已配置（AIR_BROWSER_CMD_REDDIT_SEARCH → account_search.sh）…
fetch_reddit_post      | reddit_post_json        | failed | NEED_CONFIG | 0.02 | 未配置 AIR_REDDIT_PROXY（直连 .json 实测 403）…
fetch_reddit_post      | reddit_post_browser     | ok     |             | 0.79 | 桥已配置（AIR_BROWSER_CMD_REDDIT → reddit.sh）…
fetch_reddit_comments  | reddit_comments_json    | failed | NEED_CONFIG | 0.02 | 同上
fetch_reddit_comments  | reddit_comments_browser | ok     |             | 0.90 | 桥已配置（AIR_BROWSER_CMD_REDDIT → reddit.sh）…
```

## 二、已实现待身份验证（JSON 代理路线）

- `reddit_post_json` / `reddit_comments_json`：`https://www.reddit.com<path>.json`
  经 `AIR_REDDIT_PROXY` 读取，`limit` / `sort` / `raw_json=1`，一次请求同时给帖子与评论树
  （含 `more` 计数、`[deleted]` 标记、任意深度嵌套）。
- 两种代理写法：**正向代理**（`http://127.0.0.1:7890`，用 `Request.set_proxy`，URL 仍直指
  reddit）与 **reader/relay 前缀**（以 `/` 结尾，拼在 URL 前，与 `AIR_V2EX_PROXY` 同语义）。
- 为什么未验：本机没有任何可用代理（`lsof` 只有 proxy-client 的 1082，用它 curl 得到与直连
  **完全相同**的 403 响应体，等于没生效），`r.jina.ai` 出口也被 Reddit 拦。所以这条路线
  只有 6 条离线用例覆盖（URL 构造 / 两种代理的请求形态 / 拦截页分类 / 树形与 `more` 计数），
  **没有对真实上游跑过一次**。
- 配好后 `air doctor --action fetch_reddit_post` 会做一次真实 `.json` 读取
  （探针帖可用 `AIR_PROBE_REDDIT_URL` 覆盖），读到帖子才算 ok。

## 三、降级与原因

| 项 | 状态 | 原因 |
|---|---|---|
| JSON 路线上游真验 | 未验 | 本机无可用代理；直连与 reader 代理均被 Reddit 按 IP 拦（403） |
| 登录态评论全量（195 条全展开） | 未做 | 红线：不代登。游客态能拿 100 条，如实标 `login_limited` |
| 深层回复（>8 层）完整性 | 未单独验 | 页面只渲染可见部分，深度随页面结构变化；树形拼装逻辑有离线用例 |
| `search_reddit` 的作者 / 时间字段 | 空 | 游客态页面不给，不推算 |
| 三条通道接入 `air search --sources` / `pipeline --source` | 未接 | 与快手 / 贴吧同口子，口径待主管定（本卡不在范围内） |

## 四、请求记账（计划 / 实际）

计划：搜索 1 次页面加载 + 详情 1 次 + 评论 1 次 ≈ 3 次浏览器导航、0 次直连 HTTP。

实际：

| 类型 | 次数 | 说明 |
|---|---|---|
| 浏览器页面加载 | **17** | 探针 2 次、`air discover` 2 次、`air fetch` 1 次、评论链 3 次、证据脚本 3 轮 × 3 = 9 次 |
| 直连 HTTP（curl） | **3** | `search.json` 403、`-x <local-proxy>` 403、`r.jina.ai` 200+拦截正文 |
| doctor 探针网络请求 | **0** | `bridge_command` 探针不启动浏览器；`reddit_proxy` 未配置时在发请求前就返回 |
| 成功的 Reddit JSON 请求 | **0** | 无可用代理 |

超计划的主要原因是修评论/搜索的问题后复跑了 2 轮证据脚本（每轮 3 次导航）。

## 五、模型调用

**未调用任何模型**：没有跑蒸馏（`air distill`）、没有跑 `air search` 的归纳、没有跑
`pipeline`。全部输出都是通道层的真实取数结果。

## 六、交付物

- 代码：`air/fetch/reddit.py`（新）、`examples/browser_bridge/reddit.sh`（新）、
  `air/registry.yaml`（3 条 action + `platform_fetch.reddit`）、`air/adapters.py`
  （`reddit_proxy` 探针 + 两条桥通道映射）、`air/pipeline.py`（reddit fetch 路由）、
  `air/doctor.py`（`NEED_CONFIG` 不计熔断）、`examples/browser_bridge/account_search.sh`
  （reddit 分支过滤评论永久链接）
- 测试：`tests/air/test_reddit_fetch.py`（17 条，新增）、`tests/air/test_doctor_health_policy.py`
  （2 条，新增）；`tests/air/test_skeleton.py` /
  `tests/air/test_bridge_entrypoint.py` 各一处计数同步
- 证据：`docs/evidence/reddit-runs-20261206.json`
- 文档：`docs/channel-status.md` §M（+ §E 两处口径更新）、`README.md` / `README.zh-CN.md`
  的 Reddit 行与 `AIR_REDDIT_PROXY` 说明
- 交接：`docs/dev/handover-2026-12-06-reddit.md`
