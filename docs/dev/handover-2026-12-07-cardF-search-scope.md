# 交接：卡F · 搜索口径（贴吧 / Reddit 接进 `--sources all`）

- 任务卡：kanban `t_a6941343`
- 日期：2026-12-07（CST）
- 仓库：`/Users/<user>/Documents/AIR-公开版`，分支 `main`，**未 push**（红线）
- 基线：开工时 HEAD `75b06bc`，工作区干净；`.venv` Python 3.12
- 实际模型：`workbuddy-ai/deepseek-v4.1-flash-sg`（provider `custom:magpie`）

## 1. 在做什么

把**搜索口径**落地：`air search --sources all` 的来源表 `_DISCOVERY_REGISTRY`
（`air/pipeline.py`）里追加贴吧、Reddit 两条发现源；确认两件套（评论 / 创作者主页）
不进 all；快手搜索不进 all（留 TODO）。只动这一件事，不碰既有发现源行为。

## 2. 工作流程（按时间）

1. `kanban_show` 读卡 → `git status --porcelain` / `git log` 确认 HEAD `75b06bc`、工作区干净。
2. 摸清现状：`_DISCOVERY_REGISTRY`（pipeline.py:979 起）、`_DISCOVER_ACTIONS`、
   `air/discover/tieba.py::search_tieba`、Reddit 搜索的真实入口
   `air/discover/account_search.py::discover_account_search`（registry action `search_reddit`
   → 通道 `reddit_search`）、`air/registry.yaml` 里两条 action 都已存在。
3. 改 `air/pipeline.py`：加两个 import、`_tieba_discovery` / `_reddit_discovery`、
   注册表两个键（表尾）、`_DISCOVER_ACTIONS` 两个键、kuaishou 的 TODO 注释。
4. 写 `tests/air/test_search_sources_tieba_reddit.py`（10 条离线用例）。
5. 先跑全量基线（改前）：**1467 passed, 1 skipped**（160.00s）。
6. 实跑 `air search "AI agent" --sources all --no-summary --top 1 --json`（裸 shell）：
   30.7s，exit 0，贴吧出 1 条真候选，Reddit 落 `NEED_CONFIG`（裸 shell 没配桥）。
7. 再实跑 Reddit 单平台轮（配游客态桥 `ego-browser` + `account_search.sh`）：exit 0，
   `discovered_channel=reddit_search`，1 条真候选，`errors=[]`。
8. 写文档：`docs/channel-status.md` §R、`README.md` / `README.zh-CN.md` 的 `--sources all` 口径段。
9. 全量跑：**2 failed, 1475 passed** —— 两个既有 `test_s4_registry.py` 用例因新平台没打桩
   而失败（贴吧真联网、Reddit 真落 NEED_CONFIG）。补打桩（不放宽断言）后重跑：
   **1477 passed, 1 skipped**（169.20s）。
10. 提交代码 + 用例（`d18f805`），再提交文档与实跑证据。

## 3. 已完成 / 未完成

已完成：

- `_DISCOVERY_REGISTRY["tieba"]` → `search_tieba`；`_DISCOVERY_REGISTRY["reddit"]` →
  `discover_account_search("reddit", …)`；两者排在表尾（`list(...)[-2:] == ["tieba","reddit"]`）。
- `_DISCOVER_ACTIONS`：`tieba → search_tieba`、`reddit → search_reddit`。
- 注册表里 kuaishou 的 TODO 注释。
- 两件套核对：注册表里没有任何 `fetch_*` / `*_comments` / `*_creator`（离线用例钉住）。
- 10 条新离线用例 + 2 处既有用例补打桩。
- 两次真实实跑（全量 all 轮、Reddit 单平台轮）+ 原始 JSON 落 `docs/evidence/`。
- 文档：channel-status §R、README（英文）/ README.zh-CN 口径段。

未完成 / 刻意不做：

- `air pipeline --source <单个平台>` 的 argparse `choices` **没加** tieba / reddit（本卡只做
  `air search` 搜索口径；加 choices 属于扩散改动）。要用单平台请 `air search --sources tieba`。
- 没 push、没改版本号（`pyproject.toml` 仍 0.3.0）、没打 tag（红线）。

## 4. 卡在哪里

无阻塞。唯一一次返工是两个既有 `test_s4_registry.py` 用例（见 §9 踩坑），已修好。

## 5. 下一步

接手者第一件事：`git log --oneline -3` 看 `d18f805` + 文档提交，然后
`.venv/bin/python -m pytest tests/ -q` 复核 1477 passed。之后按主管口径决定是否 push。

## 6. 本地文件路径

- 代码：`/Users/<user>/Documents/AIR-公开版/air/pipeline.py`
- 新用例：`/Users/<user>/Documents/AIR-公开版/tests/air/test_search_sources_tieba_reddit.py`
- 改过的既有用例：`/Users/<user>/Documents/AIR-公开版/tests/air/test_s4_registry.py`
- 文档：`/Users/<user>/Documents/AIR-公开版/docs/channel-status.md`（§R）、
  `/Users/<user>/Documents/AIR-公开版/README.md`、`/Users/<user>/Documents/AIR-公开版/README.zh-CN.md`
- 实跑证据：`/Users/<user>/Documents/AIR-公开版/docs/evidence/search-all-20261207.json`、
  `/Users/<user>/Documents/AIR-公开版/docs/evidence/search-reddit-20261207.json`
- 临时产物（scratch，24h 清理，不要依赖）：
  `<HERMES_HOME>/profiles/agents-md-code/cache/scratch/air-f-search-all/`
  （`pytest-after2.log`、`stderr.log`、`reddit-stderr.log`、search.md/search.json）

## 7. 踩过的坑（不要再踩）

- **卡里写的 `search_reddit` 在仓库里不存在同名模块级函数**。Reddit 搜索的真实入口是
  `air/discover/account_search.py::discover_account_search(platform, query, limit)`，
  内部 `run_chain("search_reddit", {"reddit_search": …})`。`_reddit_discovery` 直接调它，
  没有再造一层 `search_reddit` 包装（避免为对齐命名引入重复 API）。若将来有人加
  `search_reddit`，记得同步 `_DISCOVERY_REGISTRY["reddit"]`。
- **全表 `--source all` 的既有用例会真的联网**：`test_s4_registry.py` 用
  `_PATCHED_DISCOVERIES` 逐个人工打桩，新增注册表键就必须同步补打桩，否则贴吧会真发
  HTTP（本次实测真的返回了 1 条候选，把 `selected` 从 4 顶成 5），Reddit 会真落
  `NEED_CONFIG`。改法是**补打桩**，不是放宽断言。
- `_fixture(query, limit, **kwargs)` 这种形状的假实现**不能**直接塞给
  `discover_account_search`（第一个位置参数是 platform），要么用
  `lambda platform, query, limit=5, **kw: ([], {}, "fixture_channel")`，要么用 `_silent(*args, **kwargs)`。
- 跑测试要用 `env -u AIR_BRIDGE_BIN` 的干净 shell（既有约定，见 channel-status §验证环境）；
  带桥变量跑全量会改变若干用例的判定。
- 实跑输出重定向到 `docs/evidence/*.json` 时，`--output-dir` 要指到仓库外（本次指 scratch），
  否则 `runs/` 会污染工作区。

## 8. 任务的成功标准（审查员会看）

逐条对应用户卡「完成判据」：

1. `.venv/bin/python -m pytest tests/ -q` 全绿、用例数不减 —— **实测 1477 passed, 1 skipped**
   （改前基线 1467 passed, 1 skipped，+10 条新用例）。✅
2. `discover_all_candidates()` 结果里出现 tieba、reddit 来源 —— 离线用例
   `test_discover_all_reports_tieba_and_reddit` 断言 `result["platforms"]` 含两者，
   且 `discover_actions` 里 `search_tieba` / `search_reddit` 各 1；真实 all 轮
   `docs/evidence/search-all-20261207.json` 的 `platforms.tieba` 有真实结果。✅
3. 不出现任何 `fetch_*_comments` / `fetch_*_creator` —— `test_two_piece_actions_are_not_in_the_discovery_registry`
   + `test_discover_all_has_no_two_piece_or_kuaishou_platforms`。✅
4. 不含 kuaishou —— `test_kuaishou_search_stays_out_of_all`。✅
5. 实跑 `air search "AI agent" --sources all --no-summary --top 1 --json`，确认 tieba、reddit
   被尝试，贴原始输出 —— 已跑（30.7s，exit 0）：tieba 出 1 条真候选（rank 10，
   `https://tieba.baidu.com/p/11145291006`），reddit 被尝试且落 `NEED_CONFIG`（裸 shell 没配桥）；
   另加一轮配桥的 Reddit 单平台实跑，取到 1 条真候选、`errors=[]`。原始 JSON 见
   `docs/evidence/search-all-20261207.json` / `search-reddit-20261207.json`。✅
6. `docs/channel-status.md` + README 说明「贴吧/Reddit 已接入 --sources all，两件套不进 all，
   快手待定」—— channel-status §R + README（英）/ README.zh-CN 各一段。✅

## 9. 本次 diff 的范围说明（审查员会看）

改动文件与理由：

| 文件 | 为什么属于任务范围 |
|---|---|
| `air/pipeline.py` | 注册表 + 两个 discovery 包装 + `_DISCOVER_ACTIONS` + kuaishou TODO（本卡唯一的功能改动） |
| `tests/air/test_search_sources_tieba_reddit.py` | 新增离线用例，钉住本卡的三条口径 |
| `tests/air/test_s4_registry.py` | 既有 all 轮用例必须给新平台打桩，否则会真联网 / 真落错误（补打桩，断言未放宽） |
| `docs/channel-status.md` | 新增 §R 记录口径、实跑输出、请求记账、已知限制 |
| `README.md` / `README.zh-CN.md` | `--sources all` 口径说明（中英双份，保持同步） |
| `docs/evidence/search-all-20261207.json`、`search-reddit-20261207.json` | 本卡两次真实实跑的原始输出 |

范围外的顺手改动：**无**。既有 discover 源（youtube / bilibili / x / 抖音 / 小红书 / github /
微博 / rss / 知乎搜索 / linkedin / facebook / boss / hn / arxiv / s2 / bsky / douban / liepin /
xianyu / maimai）的行为一行未改，只在表尾追加。

## 10. 已知未覆盖的风险点（审查员会看）

- **`--sources all` 现在每轮都会多一次 Reddit 尝试**：裸 shell 下这会让每轮 all 多一条
  `reddit NEED_CONFIG` 记录（与既有 x / 抖音 / 小红书等浏览器通道同性质）。卡里预期的是
  `NEED_CREDENTIAL`，实际裸 shell 落 `NEED_CONFIG`（缺配置 ≠ 缺登录，判据在
  `account_search.py` 未改）——已在 §R.2 如实写明。
- **贴吧在 `all` 轮里是真实网络请求**：若贴吧触发风控（HTTP 403 百度安全验证），该平台会落
  `PLATFORM_BLOCKED`，整轮不受影响（既有 `discover_all_candidates` 的 per-platform 隔离）。
  本轮未复现风控，未测该分支的实跑表现（离线用例覆盖了错误隔离逻辑）。
- **`air pipeline --source tieba|reddit` 仍不可用**（argparse choices 没加），只有
  `air search --sources tieba,reddit` 可用。属刻意不扩散，若需要是下一张小改动。
- **Reddit 的 `NEED_CREDENTIAL` 分支只在离线用例里验证过**（本轮游客桥直接取到数，没触发登录墙）。
- **未测 `--top` 较大时两个新平台的截断行为**（本轮 top=1 / top=2）。

## 11. 我的自证材料（审查员会看）

改前基线：

```
$ .venv/bin/python -m pytest tests/ -q
1467 passed, 1 skipped in 160.00s (0:02:40)
```

改后全量：

```
$ env -u AIR_BRIDGE_BIN .venv/bin/python -m pytest tests/ -q
1477 passed, 1 skipped in 169.20s (0:02:49)
```

新用例单跑：

```
$ .venv/bin/python -m pytest tests/air/test_search_sources_tieba_reddit.py -q
..........                                                               [100%]
10 passed in 0.27s
```

真实 all 轮（裸 shell，30.709s，exit 0）：

```
sources(有产出): youtube, bilibili, github, xiaoyuzhou(skipped:url_only), hackernews, arxiv, bluesky, tieba
platforms.tieba: {"discovered_channel": "tieba_search", "discovered": 1, "kept": 1}
total: 12
errors 含 reddit → NEED_CONFIG（未配 AIR_BROWSER_CMD_REDDIT_SEARCH）
counters.discover_actions: search_tieba=1, search_reddit=1
```

Reddit 单平台轮（配游客态桥，exit 0）：

```
sources: ["reddit"]
platforms.reddit: {"discovered_channel": "reddit_search", "discovered": 1, "kept": 1}
errors: []
candidate: "i stopped using AI for 7 days. didn't expect this"
           https://www.reddit.com/r/AI_Agents/comments/1ybrgnz/...
```

## 12. 复现与验证命令（审查员会看）

```bash
cd /Users/<user>/Documents/AIR-公开版

# 1) 全量（应在干净 shell，不带 AIR_* 桥变量）
env -u AIR_BRIDGE_BIN .venv/bin/python -m pytest tests/ -q          # 1477 passed, 1 skipped

# 2) 本卡新用例
.venv/bin/python -m pytest tests/air/test_search_sources_tieba_reddit.py -q   # 10 passed

# 3) 注册表口径（不联网）
.venv/bin/python -c "from air.pipeline import _DISCOVERY_REGISTRY as R, _DISCOVER_ACTIONS as A; \
print(list(R)[-3:]); print('kuaishou' in R, A['tieba'], A['reddit']); \
print([k for k in R if k.startswith('fetch_') or '_comments' in k or '_creator' in k])"
# 期望：['maimai', 'tieba', 'reddit'] / False search_tieba search_reddit / []

# 4) 真实 all 轮（1 轮，约 12 条 urllib 请求 + yt-dlp 子进程）
.venv/bin/python -m air search "AI agent" --sources all --no-summary --top 1 --json \
  --output-dir /tmp/air-check --run-id check

# 5) Reddit 单平台轮（配游客态桥；1 次页面加载）
AIR_BRIDGE_BIN=ego-browser \
AIR_BROWSER_CMD_REDDIT_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh" \
.venv/bin/python -m air search "AI agent" --sources reddit --no-summary --top 1 --json \
  --output-dir /tmp/air-check --run-id check-reddit
```

## 13. 回滚办法（审查员会看）

改动集中在两个提交，且没有改任何既有数据/配置：

```bash
git log --oneline -3          # 找到 docs 提交与 d18f805
git revert <docs-commit> <d18f805>   # 或 git reset --hard 75b06bc（未 push，可硬退）
```

回滚后 `--sources all` 恢复成 20 个平台的旧口径（贴吧 / Reddit 只剩单平台 CLI 入口
`air discover tieba|reddit`）。不需要回滚数据：本卡没有写入任何持久状态，`runs/` 产物落在
仓库外 scratch，`docs/evidence/*.json` 只是证据文件。
