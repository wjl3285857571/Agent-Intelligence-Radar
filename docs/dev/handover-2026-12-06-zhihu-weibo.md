# Handover — 卡B：知乎免登录验证 + 微博保持（2026-12-06）

## 在做什么

一句话目标：实测知乎搜索的游客纯 HTTP 路线是否可行（不可行就如实记「搜索是登录通道」），复测微博游客搜索确认无回退，并把结论写进 `docs/channel-status.md` 与两份 README 的矩阵。**本卡不改任何取数代码。**

## 工作流程（按时间）

1. `git status --porcelain` 确认工作区干净，HEAD = `080097d`（卡A-4 的 V2EX 节点提交）。
2. 读 `air/fetch/zhihu.py`、`air/fetch/weibo.py`、`air/discover/site_search.py`、`air/registry.yaml`（`search_zhihu` / `search_weibo` 两段）、`docs/channel-status.md` 的知乎/微博行。
3. **知乎游客纯 HTTP**：5 条 curl 尝试（`search_v3` ×3 变体、旧端点 `search`、搜索页 HTML），记录真实状态码与正文。
4. **微博端到端**：`AIR_BRIDGE_BIN=ego-browser` + `AIR_BROWSER_CMD_WEIBO_GUEST=.../weibo_guest.sh`，跑 `air search "咖啡" --sources weibo --no-summary --top 3 --json`，落 3 条真实候选。
5. **知乎端到端**：同法跑 `air discover zhihu --query "大模型" --limit 3 --json`，拿到 3 条候选（第一次输出被 tail 截断，补跑一次以落完整标题）。
6. 发现「桥能读到 17 条知乎结果」与「游客 HTML 403」矛盾，于是查桥的会话状态：直跑 `account_search.sh` 看 diag，再在同一 `taskSpace` 里 `fetch("/api/v4/me")` → **200**，证明桥的浏览器空间带登录态（关键判断，见下）。
7. 更新文档：`docs/channel-status.md` 汇总表知乎/微博两行 + 两节逐条记录 + 新增 §O；`README.md` / `README.zh-CN.md` 矩阵两行；新增证据 JSON。
8. 干净 shell（清空 `AIR_*`）跑全量测试：1365 passed, 1 skipped。
9. 提交（docs only），**未 push**。

## 已完成 / 未完成

已完成：

- 知乎游客纯 HTTP 搜索实测（5 条请求，全部失败，原始响应已记）；
- 知乎「搜索是登录通道」的机制确认：桥空间 `/api/v4/me` = 200；
- 微博游客搜索端到端复测：`weibo_guest`，3/3 条真实候选，无回退；
- `docs/channel-status.md`：汇总表两行 + §search_zhihu / §search_weibo 两节 + 新增 §O（含请求记账、已知限制）；
- `README.md` / `README.zh-CN.md`：知乎、微博矩阵两行；
- `docs/evidence/zhihu-weibo-runs-20261206.json`：本次全部原始输出；
- 全量测试 1365 passed, 1 skipped（与改前一致）。

未完成（本卡范围外，如实记）：

- 没有验证「干净游客浏览器空间 + DOM 读取」能否读到知乎搜索结果——本机桥空间是登录态，没有干净的等价通道可用；不做无证据结论。
- `README` 顶部平台/通道计数（英文 65/28、中文 69/29）与阶段字母表（缺 N）是前卡遗留的过时描述，本卡未动（超出「更新知乎/微博两行」的范围）。

## 卡在哪里

无阻塞。任务书要求的「撞登录墙 → block」不适用：本卡不需要登录，登录态是桥空间本来就有的，全程没有代登、没有碰密码、没有构造或读取 cookie 值。

## 下一步（接手者第一件事）

如果后续要真做「知乎搜索游客路线」，唯一没验过的方向是：用一个不带登录态的干净浏览器空间打开 `https://www.zhihu.com/search?type=content&q=<kw>`，看 DOM 里有没有结果链接（`a[href*="/question/"]`）。本机 ego-browser 的 `taskSpace` 继承了登录会话，验不了这条；需要另一个浏览器 profile 或干净的桥。

## 本地文件路径

- 仓库：`/Users/<user>/Documents/AIR-公开版`（分支 `main`）
- 改动文件：
  - `/Users/<user>/Documents/AIR-公开版/docs/channel-status.md`
  - `/Users/<user>/Documents/AIR-公开版/README.md`
  - `/Users/<user>/Documents/AIR-公开版/README.zh-CN.md`
  - `/Users/<user>/Documents/AIR-公开版/docs/evidence/zhihu-weibo-runs-20261206.json`（新增）
  - `/Users/<user>/Documents/AIR-公开版/docs/dev/handover-2026-12-06-zhihu-weibo.md`（本文件，新增）
- 临时文件：`/tmp/airB/`（zh.out、zh2.out、zh3.html、zh4.out、zh_discover.json），可删。

## 踩过的坑（不要再踩）

1. **别假设桥的浏览器空间是游客。** 我第一次跑知乎搜索拿到 17 条结果，差点写成「游客 DOM 也能读知乎搜索」。实际是 ego-browser 的 `taskSpace` 继承了本机登录会话。判定办法（不读 cookie 值）：页面上下文 `fetch("/api/v4/me")` → 200 = 已登录。以后任何「桥到底是不是游客态」的问题，先跑这一条。
2. **`account_search.sh` 的 `authenticated=true` 不能当登录证据**——它只表示「读到了结果行」。diag 里的 `signed_in_marker` 在知乎页面上也不可靠（本次 false，但空间确实是登录态）。
3. **`/api/v4/search_v3` 的无签名请求拿不到 `40353 need_login`**，它在网关就被 400 `{"HitLabels":null}` 掉了。`40353` 是「带签名但未登录」的响应，纯 HTTP 复现不出来。写文档时不要混为一谈。
4. `air discover ... --json` 输出较长，直接 `| tail -40` 会把 rank 1 的标题截掉，导致证据缺字段。要落证据就重定向到文件再解析。

## 任务的成功标准（审查员会看）

1. 知乎：一条真实游客搜索尝试的原始输出，证明是登录墙或证明可游客。
   → §O.1 的 5 条表：`search_v3` HTTP 400 `{"HitLabels":null}`（3 次变体）、旧端点 404、搜索页 HTML HTTP 403 + `zse-ck` 反爬壳（0 个结果链接、无登录字样）。
2. 知乎通道性质写进文档。
   → `docs/channel-status.md` 汇总表知乎行标「**登录通道**」+ §search_zhihu 的「通道性质（2026-12-06 复核）」段 + §O.2 的 `/api/v4/me` = 200 证据。
3. 微博：一条真实游客搜索样本（真实标题/条数），且无回退。
   → §O.3：`discovered_channel=weibo_guest`、3 条候选、`errors: []`、7.3s；三条标题与链接、发布时间齐全。
4. README 矩阵知乎/微博两行按实测更新。
   → `README.md` 108–109 行、`README.zh-CN.md` 108–109 行。
5. 全量测试全绿、用例总数不减。
   → `env -u AIR_* .venv/bin/python -m pytest tests/ -q` → `1365 passed, 1 skipped in 138.35s`（改前同为 1365/1）。
6. 真实请求次数记账。
   → §O.4：计划 4、实际 11（5 条 curl 纯 HTTP + 6 次桥导航）。

## 本次 diff 的范围说明（审查员会看）

`git diff 080097d..HEAD`（本次提交）只动文档：

- `docs/channel-status.md`：汇总表 2 行、2 节逐条记录、新增 §O；
- `README.md` / `README.zh-CN.md`：矩阵 2 行；
- `docs/evidence/zhihu-weibo-runs-20261206.json`、`docs/dev/handover-2026-12-06-zhihu-weibo.md`：新增。

范围外顺手改动：无。代码零改动（`air/`、`tests/` 未动），版本号、tag、push 均未动。

## 已知未覆盖的风险点（审查员会看）

- 「游客态浏览器能否读知乎搜索 DOM」未验（本机没有干净会话的桥）——文档 §O.5 已如实写明不做结论。
- 微博只跑了一次搜索（1 个关键词、1 页），没有做多次重试的稳定性统计；`weibo_guest` 的 `EMPTY_RESULT` 偶发（channel-status §已知限制 里 2026-12-03 记过一次）本卡未复现也未排除。
- 知乎搜索的可用性依赖桥空间的登录态，登录失效时只在搜索时以 `NEED_CREDENTIAL` 暴露（该通道无主动探针），本卡没有触发失效路径。
- 证据 JSON 里对 `/api/v4/me` 的账号字段做了打码（`***`），只保留 HTTP 200 这一事实。

## 我的自证材料（审查员会看）

- 知乎纯 HTTP 5 条：`HTTP=400 size=19 {"HitLabels":null}` ×3、`HTTP=404`、`HTTP=403 size=650`（zse-ck 壳）。
- 知乎桥：`air discover zhihu --query 大模型 --limit 3` → 3 条候选，首条「如何评价Minimax 发布的模型 M4？」`https://www.zhihu.com/question/2111840738552047329`，6.9s；同页直跑 diag `results=17 / authenticated=true / login_markers=[] / risk_markers=[] / body_len=9352`。
- 登录态判定：`{"me_status":200, ...}`（账号字段已打码）。
- 微博：`platforms.weibo = {"discovered_channel":"weibo_guest","discovered":3,"kept":3}`、`errors: []`、7.3s，三条候选见 §O.3。
- 测试：`1365 passed, 1 skipped in 138.35s`。
- 无界面改动，无截图。

## 复现与验证命令（审查员会看）

```bash
cd /Users/<user>/Documents/AIR-公开版

# 1) 知乎游客纯 HTTP（只读，不需要任何桥）
curl -sS -o /tmp/zh.out -w 'HTTP=%{http_code}\n' \
  'https://www.zhihu.com/api/v4/search_v3?t=general&q=%E5%A4%A7%E6%A8%A1%E5%9E%8B&correction=1&offset=0&limit=20'
cat /tmp/zh.out            # 期望 400 + {"HitLabels":null}

# 2) 微博游客搜索（需要本机桥）
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_WEIBO_GUEST="bash $PWD/examples/browser_bridge/weibo_guest.sh"
.venv/bin/air search "咖啡" --sources weibo --no-summary --top 3 --json
# 期望 discovered_channel=weibo_guest，3 条候选，errors: []

# 3) 知乎搜索 + 登录态判定（需要本机桥，且会用到该空间已有的登录态）
export AIR_BROWSER_CMD_ZHIHU_SEARCH="bash $PWD/examples/browser_bridge/account_search.sh"
.venv/bin/air discover zhihu --query "大模型" --limit 3 --json
bash examples/browser_bridge/account_search.sh \
  'https://www.zhihu.com/search?type=content&q=%E5%A4%A7%E6%A8%A1%E5%9E%8B'   # 看 diag

# 4) 全量测试（干净 shell，先清 AIR_*）
env -u AIR_BROWSER_CMD -u AIR_BROWSER_CMD_WEIBO_GUEST -u AIR_BROWSER_CMD_ZHIHU_SEARCH \
    -u AIR_BRIDGE_BIN -u AIR_BRIDGE_CMD .venv/bin/python -m pytest tests/ -q
```

## 回滚办法（审查员会看）

本次只有文档改动，回滚 = `git revert <本次提交>`（或 `git checkout 080097d -- docs/ README.md README.zh-CN.md` 后删掉新增的两个文件）。代码与运行行为不受影响，回滚不会造成功能回归。
