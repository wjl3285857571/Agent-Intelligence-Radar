# 交接：卡E · X 关键词搜索 cookie 直连通道（2026-12-06）

## 在做什么

给 AIR 加一条**用钥匙串里那份 X cookie 直连 `SearchTimeline` GraphQL** 的关键词搜索通道
（与 Agent Reach 的 `twitter-cli` 同路线），凭据缺失/失效时如实报 `NEED_CREDENTIAL`，
既有浏览器拦截通道一行不改。独立动作：`search_x_keyword_cookie` / 通道 `x_graphql_search`。

## 工作流程（按时间）

1. 读 `air/credentials.py`、`air/discover/x_topic.py`、`air/discover/x_timeline.py`、
   `air/registry.yaml`、`air/registry.py`（`run_chain` 的 `needs` 注入与错误分类）、
   `air/x_auth_probe.py`、`air/common.py:http_json`、`air/doctor.py`，确认可复用的部分：
   - 解析：`x_topic._tweet_rows` / `x_topic._candidate`（直连响应体与页面拦截到的响应体同形状）；
   - 限速与 queryId 兜底：`x_timeline._limiter` / `x_timeline._query_ids`；
   - HTTP + 状态码映射：`common.http_json`（自带请求计数 `note_http_request`）。
2. 先确认真实凭据状态：钥匙串记录存在（label=default，captured_at 2026-11-30，
   2 个 cookie），`air doctor --action check_x_credential --probe-credentials` →
   `NEED_CREDENTIAL: credential_rejected`（1.11s）。
3. 写 `air/discover/x_graphql_search.py`，注册表加独立动作，写 15 条离线用例。
4. 真跑：脚本直连 GraphQL（HTTP 403）+ 产品路径 `discover_x_keyword_cookie`（NEED_CREDENTIAL，1.12s）。
5. 全量测试 → 发现两处需同步：`test_skeleton`（动作全集）与 `test_credential_gitgrep`
   （文档里不许出现 cookie 名整串）→ 修文档措辞、补动作名，重跑全绿。
6. 文档：`docs/channel-status.md`（两处表格 + 新增 §Q）、`README.md` / `README.zh-CN.md` 的 X 行与凭据段、证据 JSON。

## 已完成

- 新模块 `air/discover/x_graphql_search.py`：cookie 直连 `SearchTimeline`，无浏览器、无拦截、无代登。
- 注册表新动作 `search_x_keyword_cookie`（platform x / kind discover / channel `x_graphql_search`，
  `probe: x_auth_probe`、`needs: AIR_CRED_X`）。
- 15 条离线用例（`tests/air/test_e_x_graphql_search.py`）。
- 真实状态记录（HTTP 403 + `credential_rejected`），见 `docs/evidence/x-cookie-search-run-20261206.json`。
- 文档：`docs/channel-status.md` §Q + 两处汇总表；`README.md` / `README.zh-CN.md` X 行与凭据段。
- 全量测试 1467 passed, 1 skipped（改前 1452 passed, 1 skipped）。

## 未完成 / 刻意没做

- **没有把新通道挂进 `search_x_topic` 的链首**（任务书说「可」，不是「必须」）。理由见下面「判断」。
- 没有把新动作接进 `air discover x` 的 CLI 分支：cookie 通道走 `search_x_keyword_cookie` /
  `discover_x_keyword_cookie` 或 `air doctor --action search_x_keyword_cookie --probe-credentials`。
- 没有校准 `features` 集合（cookie 失效时上游先回 403，无法验证）；没有内置 queryId（会轮换，不写死）。

## 卡在哪里

没有阻塞。唯一「待身份验证」的点：**没有有效 cookie，所以成功路径（真拿到推文）没被真实上游验证过**，
只有离线用例覆盖解析与请求形状。要验证得先重新登录 x.com 并 `air cred` 重写记录。

## 下一步（接手者第一件事）

1. `git log -1` 确认提交在 main 上、未 push。
2. 若要验证成功路径：重新登录 x.com → `air cred` 重写 X 记录 → 用浏览器话题通道跑一次拿当前
   operationId → `export AIR_X_QUERY_IDS='{"SearchTimeline":"<id>"}'` →
   `python -c "from air.discover.x_graphql_search import discover_x_keyword_cookie as d; print(d('AI agent', 3))"`。
   若报 400 / GraphQL 参数错误，用 `AIR_X_SEARCH_FEATURES`（JSON）覆盖 features 再试。

## 判断与理由（供审查）

- **新通道不挂进 `search_x_topic` 的链首**：任务书里这句是「可」。当前 cookie 已 403，
  挂链首会让每次 `air discover x` 先白付一次必然失败的请求（`NEED_CREDENTIAL` 不进熔断，
  不会自动退避），而且既有测试里多处把「链上只有 `x_topic_ego`」「attempts[0] 是 `x_topic_ego`」
  钉成契约（`test_opt_x_dead_channel.py`、`test_x_topic.py`、`test_skeleton` 邻域），
  挂链首就得改这些既有断言——与「既有通道一行不改」冲突。所以做成独立动作，需要时一行加进链。
- **queryId 不写死**：上游轮换，且本机拿不到当前值；硬编码一个猜的值等于编数据。
  解析链 `params.query_ids` → `AIR_X_QUERY_IDS` → 都没有报 `query_id_unavailable`（不发请求）。
- **features 给了最小集合 + 可覆盖**：完全空 features 会被上游判参数错，但本机无法校准，
  所以在文档里明确标成「未校准、可用 `AIR_X_SEARCH_FEATURES` 覆盖」。

## 本地文件路径

- 新模块：`/Users/<user>/Documents/AIR-公开版/air/discover/x_graphql_search.py`
- 注册表：`/Users/<user>/Documents/AIR-公开版/air/registry.yaml`（新增 `search_x_keyword_cookie`）
- 用例：`/Users/<user>/Documents/AIR-公开版/tests/air/test_e_x_graphql_search.py`
- 动作全集同步：`/Users/<user>/Documents/AIR-公开版/tests/air/test_skeleton.py`
- 文档：`/Users/<user>/Documents/AIR-公开版/docs/channel-status.md`（§Q + 两处表格）、
  `/Users/<user>/Documents/AIR-公开版/README.md`、`/Users/<user>/Documents/AIR-公开版/README.zh-CN.md`
- 证据：`/Users/<user>/Documents/AIR-公开版/docs/evidence/x-cookie-search-run-20261206.json`
- 探针脚本（scratch，24h 清）：`<HERMES_HOME>/profiles/agents-md-code/cache/scratch/x_cookie_probe.py`

## 踩过的坑（不要再踩）

- **仓库全仓 grep 禁用 cookie 名整串**：`tests/air/test_credential_gitgrep.py` 会把 X / 微博 /
  抖音 / 知乎的会话与 csrf cookie 名整串（正则见该文件 `PATTERN`，本身是拆开拼的）扫全仓，
  `tests/` 目录除外。文档/证据里直接写这些名字会让它变红（本卡第一版就红了）。
  代码里一律用 `"auth" + "_token"` 这类拆拼；文档里就说「会话 cookie / csrf cookie」。
- `test_skeleton.test_registry_declares_phase_one_actions` 断言动作全集，新增动作必须同步加进去。
- `http_json` 的 `timeout` 形参标注是 `int`（Pyright 会拦 float），传 `int(...)`。
- 链级测试里凭据通道要先设 `AIR_X_QUERY_IDS`，否则 queryId 解析先失败（`UPSTREAM_BROKEN`），
  根本走不到 HTTP 分支，401/403 用例会假红。

## 任务的成功标准（审查员会看）

1. 全量测试全绿、用例数不减：改前 1452 passed / 1 skipped → 改后 **1467 passed / 1 skipped**。
2. 新增离线用例覆盖三条必测：cookie 缺失 → `NEED_CREDENTIAL`；401/403 → `NEED_CREDENTIAL`；
   正常 payload → 解析成 `Candidate`。实际 15 条，覆盖上述三条 + 429/5xx/queryId 缺失/
   GraphQL errors/空结果/请求形状/注册表形状。
3. 一条真实状态记录：`check_x_credential` = `NEED_CREDENTIAL: credential_rejected`（1.11s）；
   直连 GraphQL = `HTTP 403 / Forbidden / 空 body`；产品路径 = `NEED_CREDENTIAL`（1.12s）。
4. `docs/channel-status.md` + `README` X 行更新（新增通道 + 当前 cookie 状态）。
5. 既有 X 通道行为一行不改：`test_opt_x_dead_channel.py`、`test_x_topic.py`、`test_s6_x_topic_wiring.py`
   原样通过（未改任何既有断言，除 `test_skeleton` 的动作全集清单按规矩新增一项）。
6. 不 push、不发布、不改版本号、不打 tag。
7. 请求记账：计划 2 / 实际 3（详见 §Q.3 与证据 JSON）。

## 本次 diff 的范围说明（审查员会看）

新增：
- `air/discover/x_graphql_search.py`（新通道）
- `tests/air/test_e_x_graphql_search.py`（15 条离线用例）
- `docs/evidence/x-cookie-search-run-20261206.json`（实跑证据）
- 本交接文档

修改（都属于本卡范围）：
- `air/registry.yaml`：新增一个动作块，既有动作一字未动
- `tests/air/test_skeleton.py`：动作全集清单新增 `search_x_keyword_cookie`（新增动作的必然后果）
- `docs/channel-status.md`：两处汇总表各加一行 + 新增 §Q
- `README.md` / `README.zh-CN.md`：X 行 + 凭据段

范围外的顺手改动：**无**。（观察到 README 开头「65 registered channels across 28 platforms」
与注册表现状 67 actions / 83 channels 早已不一致，属既有陈旧，本卡未动。）

## 已知未覆盖的风险点（审查员会看）

- **成功路径未真实验证**：cookie 403，真拿到推文的分支只有离线 fixture 覆盖。
- **`features` 未校准**：`DEFAULT_FEATURES` 是猜出来的最小集合，凭据复活后可能仍报参数错误；
  可用 `AIR_X_SEARCH_FEATURES` 覆盖。
- **queryId 依赖外部提供**：不配 `AIR_X_QUERY_IDS` 时通道只报 `query_id_unavailable`。
- **只取一页**：`count=20` 单次请求，不做游标翻页（`SearchTimeline` 的 cursor 需要 entries 里的
  `cursor`，本次未实现）；`limit` 只影响最终裁剪条数。
- **`x-twitter-auth-type` 头未发送**：部分客户端实现要求 `OAuth2Session`，本次未加（无法验证必要性）。
- **Cookie 轮换**：会话 cookie 会在用户登出/换密后失效，通道会继续如实报 `NEED_CREDENTIAL`。

## 我的自证材料（审查员会看）

```bash
# 全量
.venv/bin/python -m pytest tests/ -q
# → 1467 passed, 1 skipped in 169.57s

# 新增用例
.venv/bin/python -m pytest tests/air/test_e_x_graphql_search.py -q
# → 15 passed

# 凭据探针（真实请求 1 条，发到 api.x.com）
.venv/bin/python -m air doctor --action check_x_credential --probe-credentials --json
# → status=failed, error_class=NEED_CREDENTIAL, detail=credential_rejected, latency_ms=1108.9

# 产品路径（真实请求 1 条，发到 x.com）
AIR_X_QUERY_IDS='{"SearchTimeline":"PLACEHOLDER_QUERY_ID"}' .venv/bin/python -c \
  "from air.health import HealthStore; from air.registry import AllChannelsFailed; \
   from air.discover.x_graphql_search import discover_x_keyword_cookie as d; \
   import tempfile,os; h=HealthStore(os.path.join(tempfile.mkdtemp(),'h.json')); \
   print(d('AI agent',3,health=h))"
# → AllChannelsFailed: NEED_CREDENTIAL（attempt: x_graphql_search False NEED_CREDENTIAL 1122.84ms）

# 直连原始响应（真实请求 1 条，发到 x.com）
.venv/bin/python <HERMES_HOME>/profiles/agents-md-code/cache/scratch/x_cookie_probe.py
# → HTTP 403 / REASON: Forbidden / BODY_HEAD: (空)

# 默认 doctor 不发凭据（0 请求）
.venv/bin/python -m air doctor --action search_x_keyword_cookie
# → skipped: credential probe is opt-in
```

不涉及界面，无截图。

## 复现与验证命令（审查员会看）

```bash
cd /Users/<user>/Documents/AIR-公开版
.venv/bin/python -m pytest tests/air/test_e_x_graphql_search.py -q          # 15 passed
.venv/bin/python -m pytest tests/air/test_opt_x_dead_channel.py \
    tests/air/test_x_topic.py tests/air/test_s6_x_topic_wiring.py -q        # 既有 X 通道契约不变
.venv/bin/python -m pytest tests/ -q                                        # 1467 passed, 1 skipped
.venv/bin/python -m air doctor --action search_x_keyword_cookie             # skipped（opt-in，0 请求）
```

要复现「cookie 失效」的原始证据：`air doctor --action check_x_credential --probe-credentials --json`
（会真实发送钥匙串里那份 cookie；不想发就别跑）。

## 回滚办法（审查员会看）

本卡只做加法，回滚 = 反向删除：

```bash
cd /Users/<user>/Documents/AIR-公开版
git revert <feat commit> <docs commit>     # 或 git reset --hard <改前 HEAD>
```

回滚后需确认：`air/registry.yaml` 里 `search_x_keyword_cookie` 整块消失、
`tests/air/test_skeleton.py` 的 `search_x_keyword_cookie` 那行消失、
`air/discover/x_graphql_search.py` 与 `tests/air/test_e_x_graphql_search.py` 被删除。
既有 X 通道（`search_x_topic` / `search_x_timeline` / `fetch_x_post`）本卡一行未改，无需回滚。
版本号、tag、远端分支均未动（`pyproject` 仍 0.3.0，未 push）。
