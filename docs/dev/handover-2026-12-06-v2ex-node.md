# Handover：卡 A-4 V2EX 节点浏览（2026-12-06）

## 在做什么

给 AIR 补「V2EX 节点浏览」一条能力：输入节点名或 `v2ex.com/go/<node>`，返回节点信息 + 该节点下
的主题列表。仓库 `/Users/<user>/Documents/AIR-公开版`，分支 `main`，一个 commit（`feat(v2ex): 节点浏览…`，`main` 顶端），未 push。

## 工作流程（按时间顺序）

1. 读 `air/fetch/v2ex.py`（既有 hot / topic 两条能力）、`air/registry.yaml`、`air/pipeline.py`
   的 `FETCH_ROUTES`、`air/adapters.py` 的 `PROBES`，确认只缺节点浏览。
2. 跑基线：`.venv/bin/python -m pytest tests/ -q` → `1351 passed, 1 skipped`。
3. 手工 `curl` 确认官方接口形态（2 条请求，均 HTTP 200 真 JSON）。
4. 改 `air/fetch/v2ex.py`：常量 + 正则 + `_node_name` / `parse_node` / `_fetch` 的 node 分支 +
   `fetch_v2ex_node` / `fetch_v2ex_node_via_proxy`；`kind_for_input` / `_kind_for_path` 认节点。
5. registry 新 action、adapters 新探针、pipeline 新路由。
6. 补离线用例（`test_v2ex.py` 12 条、`test_v2_probes.py` 2 条、`test_skeleton.py` 集合 1 处）。
7. 全量测试 → `1365 passed, 1 skipped`。
8. 真实端到端：`air fetch https://www.v2ex.com/go/python --json` → 节点 python + 10 条主题，4.64s；
   再跑一次裸节点名 `air fetch qna --json` → 节点 qna（topics_count 243450）+ 主题列表。
9. `air doctor --action fetch_v2ex_node --json` → 两行 ok（1119 ms / 1238 ms）。
10. 落证据 `docs/evidence/v2ex-node-runs-20261206.json`，补 `docs/channel-status.md` §N、
    README / README.zh-CN 矩阵。

## 已完成

- `fetch_v2ex_node`（直连）+ `fetch_v2ex_node_via_proxy`（兜底），两条请求都在共享限流器下。
- 注册表 action `fetch_v2ex_node`（kind: fetch，`v2ex_direct` → `v2ex_proxy`）。
- 探针 `v2ex_node` / `v2ex_proxy_node`，`air doctor` 均 ok。
- 路由：`air fetch <node>` 命中 `fetch_v2ex_node`；hot / topic 仍命中 `fetch_v2ex`。
- 错误分类：空主题 → `EMPTY_RESULT`；节点无 name / 主题缺 title / 挑战页 → `UPSTREAM_BROKEN`。
- 文档与证据、离线用例、全量测试全绿。

## 未完成 / 未覆盖

- 节点主题**翻页**：官方 `topics/show.json?node_name=` 无公开 page 参数，只拿默认第一页（10 条）。
- `v2ex_proxy` 的完整两请求链只在离线用例覆盖；真实只验到探针（节点信息）。
- 未接 `air search --sources` / `pipeline --source`（V2EX 本来就没有搜索/发现通道，本卡不扩）。

## 卡在哪里

无阻塞。

## 下一步（接手者第一件事）

如果要扩节点主题翻页或把 V2EX 接进搜索/发现链路，先跟主管定口径（官方 API 无翻页参数，
得换 `/go/<node>?p=N` 页面解析，属于新通道，不要塞进本 action）。

## 本地文件路径

- 代码：`/Users/<user>/Documents/AIR-公开版/air/fetch/v2ex.py`、`air/registry.yaml`、
  `air/adapters.py`、`air/pipeline.py`
- 测试：`tests/air/test_v2ex.py`、`tests/air/test_v2_probes.py`、`tests/air/test_skeleton.py`
- 证据：`/Users/<user>/Documents/AIR-公开版/docs/evidence/v2ex-node-runs-20261206.json`
- 报告：`/Users/<user>/Documents/AIR-公开版/docs/dev/v2ex-node-report-20261206.md`
- 文档：`docs/channel-status.md` §N、`README.md`、`README.zh-CN.md`
- 临时文件（可删）：`/tmp/v2ex_node.json`、`/tmp/v2ex_node_topics.json`、`/tmp/v2ex_node_fetch.json`

## 踩过的坑（不要再踩）

1. `test_non_v2ex_input_is_input_error` 原来拿 `https://www.v2ex.com/go/life` 当「不认识的输入」，
   扩节点支持后它变成合法输入 —— 改样例为 `/member/alice`。以后动 `kind_for_input` 先 grep 这条用例。
2. `FETCH_ROUTES` 是「第一个 matches 命中的路由胜出」，节点路由必须排在通用 `v2ex` 路由**之前**，
   否则永远走不到 `fetch_v2ex_node`（虽然 `fetch_v2ex` 也能处理节点，但 action 名会错）。
3. registry 的 channel id 允许跨 action 复用（`v2ex_direct` / `v2ex_proxy` 两个 action 都在用），
   校验只查 action 内部重复。健康度按 channel id 记账，所以两条 action 共用同一条通道状态是预期行为。
4. 本机 `python3` 是 3.14（无 pip），测试必须用仓库 `.venv/bin/python`。

## 任务的成功标准（审查员会看）

1. `fetch_v2ex_node` 接受 `https://www.v2ex.com/go/<node>` 与裸节点名，返回
   `{kind: "node", node: {name,title,url,header,topics_count,avatar}, topics_url, topics: [...]}`，
   两条官方端点各请求一次，均在 `min_interval_ms=3000` 的共享限流器下。
   → 验证：`tests/air/test_v2ex.py::test_node_fetch_hits_the_two_official_endpoints`（断言两次 URL 顺序）
   + 真实实跑 4.64s（含 3s 限流等待）。
2. 空主题列表 → `EMPTY_RESULT`；挑战页 / 坏 JSON / 节点缺 name / 主题缺 title → `UPSTREAM_BROKEN`。
   → 验证：`test_node_with_no_topics_is_empty_result`、`test_node_payload_without_a_name_is_upstream_broken`、
   `test_node_topic_missing_title_is_upstream_broken`、`test_node_challenge_page_is_upstream_broken`。
3. registry 注册 `fetch_v2ex_node`（kind: fetch，链 `v2ex_direct` → `v2ex_proxy` 兜底），两条通道挂真探针。
   → 验证：`test_registry_registers_the_node_action_with_the_same_two_transports` +
   `air doctor --action fetch_v2ex_node --json` 两行 `ok`。
4. 离线用例新增，不触网；全量 pytest 全绿且总数不减。
   → 验证：`1351 passed, 1 skipped`（改前）→ `1365 passed, 1 skipped`（改后）。
5. 真实样本实跑：节点 `python`，节点信息 + 10 条主题，原始输出落 `docs/evidence/`。
   → 验证：`docs/evidence/v2ex-node-runs-20261206.json`。
6. `docs/channel-status.md` 与 README 矩阵补「节点浏览」。
   → 验证：`docs/channel-status.md` §N；`README.md` / `README.zh-CN.md` 平台矩阵 V2EX 行。
7. 红线：不 push、不发布、不改版本号、不打 tag；hot / topic 既有行为不变。
   → 验证：`git log --oneline -1`、`git status --porcelain`（干净）、`pyproject` 仍 0.3.0；
   `test_fetch_v2ex_hot_parses_structured_fields` 等 8 条旧用例原样通过。

## 本次 diff 的范围说明（审查员会看）

改动文件（`git diff 4936e00..HEAD`，13 个文件 +956/-12）：

- `air/fetch/v2ex.py` — 新增节点能力（加法为主；`kind_for_input` / `_kind_for_path` 扩展是卡面要求）
- `air/registry.yaml` — 新 action（加法）
- `air/adapters.py` — 两个新探针（加法）
- `air/pipeline.py` — 新路由 + 新通道 builder（加法）
- `tests/air/test_v2ex.py` — 新增 12 条；2 处旧断言因 `kind_for_input` 扩展而改写（见上「踩过的坑」1）
- `tests/air/test_v2_probes.py` — 新增 2 条
- `tests/air/test_skeleton.py` — action 集合加一项
- `docs/channel-status.md`、`README.md`、`README.zh-CN.md` — 文档同步
- `docs/evidence/v2ex-node-runs-20261206.json`、`docs/dev/v2ex-node-report-20261206.md`、本文件 — 新增

范围外顺手改动：无。已知既有问题（未动）：`air/registry.yaml` 里 `platform_fetch.kuaishou` 的
重复 `evidence` 键、`air/__init__.__version__ = 0.2.0` 与 `pyproject 0.3.0` 不一致、
README 顶部平台计数过时 —— 都是前几张卡遗留，本卡不碰。

## 已知未覆盖的风险点（审查员会看）

1. 节点主题无翻页：只返回上游默认第一页（本次 10 条）。这是官方 API 限制，不是实现漏取。
2. 代理兜底的完整两请求链只有离线用例；真实只验到 `v2ex_proxy_node` 探针。
3. 裸节点名识别是宽松匹配（`[A-Za-z0-9_-]+` 且不含 `/`、`:`）：CLI 里这类裸参数现在会被当作节点
   发起真实请求（改前是 INPUT_ERROR）。只影响 V2EX 路由，且与卡面「支持裸节点名」的要求一致。
4. 未做并发/多进程下的限流共享验证（沿用既有模块级 limiter，与 hot/topic 同口径）。

## 我的自证材料（审查员会看）

```bash
$ .venv/bin/python -m pytest tests/ -q
1365 passed, 1 skipped in 136.69s (0:02:16)      # 改前 1351 passed, 1 skipped

$ .venv/bin/python -m air fetch https://www.v2ex.com/go/python --json
# kind=node, node=python(topics_count 16297), topics=10 条, real 4.64s
# 前三条：前端想学后端…（Bologna/122）/ Python 3.15 正式发布…（iorilu/10）/
#         fastapi-gql-mcp…（tangkikodo/0）

$ .venv/bin/python -m air doctor --action fetch_v2ex_node --json
# v2ex_direct ok 1119.15ms "nodes/show.json returned node python"
# v2ex_proxy  ok 1238.39ms "proxy returned node python"
```

`air fetch qna --json`（裸节点名）返回 `kind=node`、`node.name=qna`、`topics_count=243450`。
本卡不涉及界面，无截图。

真实请求合计 12 条：curl 2 + python 样本 2 + qna 样本 2（另补跑一次落证据 2）+ doctor 两轮 4。

## 复现与验证命令（审查员会看）

```bash
cd /Users/<user>/Documents/AIR-公开版
.venv/bin/python -m pytest tests/air/test_v2ex.py tests/air/test_v2_probes.py tests/air/test_skeleton.py -q
.venv/bin/python -m pytest tests/ -q
.venv/bin/python -m air fetch https://www.v2ex.com/go/python --json     # 2 条真实请求
.venv/bin/python -m air fetch python --json                             # 裸节点名，2 条真实请求
.venv/bin/python -m air doctor --action fetch_v2ex_node --json          # 2 条真实请求
```

原问题（改前）复现：`kind_for_input("https://www.v2ex.com/go/python")` 返回 `None`，
`air fetch https://www.v2ex.com/go/python` 报 INPUT_ERROR；改后返回 `kind=node` 的真实数据。

## 回滚办法（审查员会看）

单 commit，无数据迁移、无配置写入、无外部副作用：

```bash
git revert HEAD   # 本卡是 main 顶端唯一一个未推送的 commit
```

回滚后 `fetch_v2ex_node` 从注册表消失、`air fetch /go/<node>` 回到 INPUT_ERROR，hot / topic 不受影响。
