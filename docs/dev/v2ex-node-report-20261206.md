# 卡 A-4 交付报告：V2EX 节点浏览（2026-12-06）

## 0. 一句话结论

`fetch_v2ex_node` 落地：输入 `https://www.v2ex.com/go/<node>` 或裸节点名，走官方公开 API
`nodes/show.json` + `topics/show.json?node_name=`，两条请求都在共享限流器下，返回
`{kind: "node", node: {...}, topics: [...]}`。真实样本实跑节点 `python` 拿到节点信息 +
**10 条主题**；注册表两条通道（`v2ex_direct` → `v2ex_proxy` 兜底）`air doctor` 均 `ok`。
全量测试 **1365 passed / 1 skipped**（改前 1351 / 1），停在 push 之前。

## 1. 改了什么

| 文件 | 改动 |
|---|---|
| `air/fetch/v2ex.py` | 新增 `NODE_API` / `NODE_TOPICS_API`、`_NODE_PATH` / `_NODE_NAME`、`_node_name()`、`parse_node()`、`fetch_v2ex_node()`、`fetch_v2ex_node_via_proxy()`；`kind_for_input` / `_kind_for_path` 支持节点；`_fetch` 加 node 分支（两条请求，第二次 `limiter.reserve()`） |
| `air/registry.yaml` | 新 action `fetch_v2ex_node`（kind: fetch，通道 `v2ex_direct` probe `v2ex_node` → `v2ex_proxy` probe `v2ex_proxy_node`） |
| `air/adapters.py` | 新探针 `v2ex_node` / `v2ex_proxy_node` 并登记进 `PROBES` |
| `air/pipeline.py` | `_v2ex_node_channels()` + `FETCH_ROUTES` 新路由（kind `v2ex_node`，排在通用 `v2ex` 路由之前） |
| `tests/air/test_v2ex.py` | 新增 12 条离线用例；原 `/go/life is None` 断言改为 `== "node"`，`test_non_v2ex_input_is_input_error` 的样例由 `/go/life` 换成 `/member/alice` |
| `tests/air/test_v2_probes.py` | 新增 2 条探针用例 |
| `tests/air/test_skeleton.py` | 注册表 action 集合加 `fetch_v2ex_node` |
| `docs/channel-status.md` | 新增 §N「V2EX 节点浏览」（可达性 / 通道 / 实跑 / doctor / 离线用例 / 请求记账） |
| `README.md` / `README.zh-CN.md` | 平台矩阵 V2EX 行补 `fetch_v2ex_node` |
| `docs/evidence/v2ex-node-runs-20261206.json` | 新增：端到端原始 JSON + doctor 原始行 + 请求记账 |

## 2. 样本与命令（三级：命令 + 原始输出 + 模型）

### 2.1 端到端（真实请求 2 条）

```bash
$ .venv/bin/python -m air fetch https://www.v2ex.com/go/python --json
real 4.64s      # 两条请求之间还有 3s 限流等待
```

原始输出（节选自 `docs/evidence/v2ex-node-runs-20261206.json`）：

```
kind node
node {"name": "python", "title": "Python", "url": "https://www.v2ex.com/go/python",
      "header": "这里讨论各种 Python 语言编程话题，也包括 Django，Tornado 等框架的讨论。这里是一个能够帮助你解决实际问题的地方。",
      "topics_count": 16297, "avatar": "https://cdn.v2ex.com/navatar/8613/985e/90_normal.png?m=1648339948"}
topics_count 10
- 前端想学后端，但是看完这段代码就已经力竭了 | https://www.v2ex.com/t/1250533 | Bologna | replies 122 | 2026-10-21T02:40:39+00:00
- Python 3.15 正式发布, 添加不少新东西 | https://www.v2ex.com/t/1248327 | iorilu | replies 10 | 2026-10-13T03:24:35+00:00
- fastapi-gql-mcp, 将 fastapi 应用转变成 agent 友好的 mcp 服务 | https://www.v2ex.com/t/1246683 | tangkikodo | replies 0 | 2026-10-06T13:26:28+00:00
```

### 2.2 裸节点名（第二个样本，真实请求 2 条）

```bash
$ .venv/bin/python -m air fetch qna --json
{"kind": "node",
 "node": {"name": "qna", "title": "问与答", "url": "https://www.v2ex.com/go/qna",
          "header": "<!--\r\n一个更好的世界需要你持续地提出好问题。\r\n-->",
          "topics_count": 243450,
          "avatar": "https://cdn.v2ex.com/navatar/c20a/d4d7/12_normal.png?m=1777132346"},
 "topics_url": "https://www.v2ex.com/api/topics/show.json?node_name=qna",
 "topics": [{"title": "土耳其区的 Codex 暂停后，以后再想订阅会不会还是 10 刀？",
             "url": "https://www.v2ex.com/t/1262554", "node": "qna", ...}, ...]}
```

节点 `qna` 的 `header` 上游本身就带 HTML 注释标记，原样透传（不做清洗、不编造）。

### 2.3 `air doctor`（探针真实请求）

```bash
$ .venv/bin/python -m air doctor --action fetch_v2ex_node --json
[
  {"channel_id": "v2ex_direct", "probe": "v2ex_node", "status": "ok", "latency_ms": 1119.15,
   "detail": "nodes/show.json returned node python"},
  {"channel_id": "v2ex_proxy", "probe": "v2ex_proxy_node", "status": "ok", "latency_ms": 1238.39,
   "detail": "proxy returned node python"}
]
```

### 2.4 全量测试

```bash
$ .venv/bin/python -m pytest tests/ -q
1365 passed, 1 skipped in 136.69s (0:02:16)
```

改前基线（本卡开工时实测）：`1351 passed, 1 skipped in 137.49s`。新增 14 条，总数不减。

### 2.5 模型

**没调用任何模型**：没有跑 `air search` 归纳、没有 `air pipeline`、没有蒸馏。本卡全部是
确定性 HTTP 取数与离线用例。

## 3. 请求记账

| 用途 | 次数 |
|---|---|
| 开工前手工 `curl` 确认接口形态（`nodes/show.json` + `topics/show.json?node_name=`） | 2 |
| 端到端样本（节点信息 1 + 主题列表 1） | 2 |
| 裸节点名端到端（`air fetch qna --json`：节点信息 1 + 主题列表 1） | 2 |
| 裸节点名补跑一次（为了把完整原始输出落进 `docs/evidence/`） | 2 |
| `air doctor --action fetch_v2ex_node` 两轮（每轮直连 1 + 代理 1） | 4 |
| **合计** | **12** |

超出「2 次/样本」的部分是 doctor 探针（各通道各 1 条）和开工前的接口确认，均为显式验证用途，
没有额外重复抓取。

## 4. 与红线的对照

- 不 push、不发布、不改版本号（`pyproject` 仍 0.3.0）、不打 tag：✅ 单 commit 在 `main`。
- `fetch_v2ex` / `fetch_v2ex_via_proxy` 既有行为：hot / topic 分支代码未改一行，相关 8 条旧用例
  原样通过。**唯一的行为变化**是卡面要求的 `kind_for_input` 扩展带来的：`/go/<node>` 与裸节点名
  以前是 `ValueError`（INPUT_ERROR），现在按节点处理。这是「扩 kind_for_input 支持节点输入」的
  直接后果，已在上面测试改动里显式记录。

## 5. 已知限制 / 未覆盖

1. 节点下主题只拿上游默认第一页（本次 10 条）：`topics/show.json?node_name=` 没有公开翻页参数，
   如实返回条数，不伪造全量。
2. `v2ex_proxy` 兜底的完整两请求链只在离线用例里跑过；真实只验到探针（节点信息经 `r.jina.ai`
   拿到真节点 JSON）。直连正常时链不会走到它。
3. 裸节点名判定是「不含 `/` 和 `:` 的 `[A-Za-z0-9_-]+` 串」：CLI 里任何形如 `python` 的裸参数
   现在都会被当成节点去请求（以前直接 INPUT_ERROR）。影响面仅限 V2EX 路由，已在报告与 handover 记录。
