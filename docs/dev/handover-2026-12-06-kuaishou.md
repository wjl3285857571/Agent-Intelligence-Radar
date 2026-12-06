# handover-2026-12-06-kuaishou

## 在做什么

给 AIR 补上快手整家通道（卡A-1）：搜索 / 热榜 / 详情 / 评论 / 创作者五条，
游客优先，不可达就如实报 NEED_CREDENTIAL，不许假空结果。

## 工作流程（按时间顺序）

1. 读参照实现：`air/fetch/douyin.py`、`air/discover/{weibo,bilibili,site_search}.py`、
   `examples/browser_bridge/{douyin_detail,douyin_session}.sh`、`air/registry.yaml`。
2. 用 Ego Lite 探针（`AIR_BRIDGE_BIN=ego-browser`）实测快手游客态四类页面：
   `/search/video`（登录墙、0 条 graphql）、`/short-video/<id>`（可达）、
   `/profile/<id>`（只有头部）、`/brilliant`（可达，20 feeds/页）。
3. 写单脚本五模式桥 `examples/browser_bridge/kuaishou.sh`（`AIR_KUAISHOU_MODE`）。
4. 写 `air/discover/kuaishou.py`（搜索 + 热榜）、`air/fetch/kuaishou.py`
   （详情 + 评论 + 创作者），注册五条 action，接 CLI / pipeline / doctor。
5. 写 19 条离线用例；跑全量测试；跑真实样本落 `docs/evidence/`。
6. 更新 `docs/channel-status.md` §J、两份 README 的通道矩阵；写本文件与交付报告。

## 已完成

- 桥脚本五模式，含 URL 守卫、输入暂存（不把 URL 拼进 JS）、每条退出路径
  `task.finish({keep: []})`。
- 五条 action 注册（`probe: bridge_command`）+ `platform_fetch.kuaishou = fetchable`。
- 真实取数：热榜 5 条、详情正文 37 字 + mp4 直链 + 点赞 9782、根评论 17 条
  （`comment_count` 312）。
- 游客被墙三项如实报错：搜索、创作者作品列表、二级评论。
- 全量 `pytest tests/ -q` → **1306 passed, 1 skipped**（基线 1287 passed + 1 skipped）。
- 4 个提交在 `main`：`30a20e3` `84d55e0` `63cbe15` `dc41b23`。未 push。

## 未完成

1. **登录态实跑**：搜索、创作者作品列表、二级评论三项只做到「游客态如实报
   NEED_CREDENTIAL」。需要主管自己 `air login kuaishou` 登录后复跑（不代登）。
2. **二级评论的 payload 字段名未在登录态核实**：代码同时兼容 `subComments` /
   `subCommentList`，但真实登录态下挂在哪个 key、是否要点击才发请求，未测。
3. **未进 `air search --sources all` / pipeline `--source`**：口径待定（见下）。

## 卡在哪里 / 待决定

- 要不要把快手放进跨平台 `all` 搜索：默认会多一条必然 NEED_CREDENTIAL 的通道。
  建议保持「显式 `--sources kuaishou` 才用」，由主管定。
- 二级评论要不要为此加「登录态通道」变体（`command_env` 指同一个脚本，只是
  桥指向已登录 profile）。

## 下一步（接手者第一件事）

`air login kuaishou` 登录一次，然后复跑：

```bash
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_KUAISHOU="bash $PWD/examples/browser_bridge/kuaishou.sh"
.venv/bin/python -c 'from air.discover.kuaishou import search_kuaishou; print(search_kuaishou("AI",5)[0][:2])'
.venv/bin/python -c 'from air.fetch.kuaishou import fetch_kuaishou_creator as f; print(f("https://www.kuaishou.com/profile/3x5dun6q86m358s", {})["meta"])'
```

把登录态结果补进 `docs/channel-status.md` §J.2 对应行。

## 本地文件路径

- 桥脚本：`/Users/<user>/Documents/AIR-公开版/examples/browser_bridge/kuaishou.sh`
- 发现模块：`/Users/<user>/Documents/AIR-公开版/air/discover/kuaishou.py`
- 抓取模块：`/Users/<user>/Documents/AIR-公开版/air/fetch/kuaishou.py`
- 注册表：`/Users/<user>/Documents/AIR-公开版/air/registry.yaml`（`actions:` 末尾 + `platform_fetch:`）
- 测试：`/Users/<user>/Documents/AIR-公开版/tests/air/test_kuaishou_discover.py`、
  `tests/air/test_kuaishou_fetch.py`
- 证据：`/Users/<user>/Documents/AIR-公开版/docs/evidence/kuaishou-runs-20261206.json`
- 交付报告：`/Users/<user>/Documents/AIR-公开版/docs/dev/kuaishou-report-20261206.md`
- 探针脚本（临时，scratch，24h 清）：`<HERMES_HOME>/profiles/agents-md-code/cache/scratch/ks_probe*.sh`、`/tmp/ks_p11.sh`

## 踩过的坑（不要再踩）

1. **macOS bash 3.2 + `$( ... <<EOF )` 里单引号必须是偶数个**：heredoc 体里有奇数
   个 `'` 时 `bash -n` 直接报 `unexpected EOF while looking for matching `''`，
   而且报错行号指向文件末尾，看不出真凶。`kuaishou.sh` 里 JS 的 5 个单引号选择器
   + 注释里一个 `page's` 正好凑成 11 → 报错；把注释里的撇号去掉即可。
2. **Ego 的 nodejs 不继承 shell 环境变量**（`bridge_common.sh` 里已有记录）：
   URL 和模式都必须经暂存文件读，不能 `process.env.X`。
3. **`export VAR=...` 在 terminal 工具的这条链路里对后续 heredoc python 不生效**，
   要写成 `VAR=... .venv/bin/python - <<'PY'`（inline 前缀）才传得进去。
4. **`run_chain` 会把通道异常包成 `AllChannelsFailed`**，错误类在 `.error_class` 上；
   直接调 `fetch_*` 函数才拿到 `KuaishouFetchError`。写测试时别混。
5. **游客态「点展开回复」不产生请求**：不要靠点击+抓包实现二级评论，登录态下
   行为也未验证。

## 任务的成功标准（审查员会看）

逐条来自任务书「完成判据」，我的细化：

1. `pytest tests/ -q` 全绿且用例数不减 → 实测 1306 passed / 1 skipped（基线 1287+1），
   新增 19 条。✅
2. 每项一条真实样本实跑记录（关键词 / 链接）+ 命令 + 原始输出（含真实字数 / 条数）
   → 热榜 5 条、详情 37 字、评论 17 条 / 312，见 `docs/evidence/` 与报告 §一。✅
   搜索、创作者、二级评论：按第 3 条如实记 NEED_CREDENTIAL（这是任务书允许的降级路径）。
3. 游客不可达项记 `NEED_CREDENTIAL` / `PLATFORM_BLOCKED` + 具体原因，不假空结果
   → 搜索 `login_required:kuaishou_search`、创作者 `login_required:works_list|header=义沉沉`、
   二级评论 `sub_comments_available=false`。✅
4. `docs/channel-status.md` 与 README 通道矩阵同步快手行 → §J 新增；两份 README 加行
   并把总数 26→27 / 57→62 / ok 51→54 / needs_credential 4→6。✅
5. 每项注册 + 模块 + 至少 1 条 pytest + 真实样本 → 五条 action 全部注册；模块两个文件；
   19 条用例；真实样本见上。✅（登录态三项只有游客态证据）

## 本次 diff 的范围说明（审查员会看）

- `examples/browser_bridge/kuaishou.sh`（新增）— 五模式桥。
- `air/discover/kuaishou.py`（新增）、`air/fetch/kuaishou.py`（新增）— 五条能力。
- `air/registry.yaml` — `platform_fetch.kuaishou` + 5 条 action（追加，未改任何既有条目）。
- `air/adapters.py` — `_BRIDGE_CHANNELS` 加 5 个 id→kuaishou.sh（纯追加）。
- `air/browser/throttle.py` — `_HOSTS` 加 `kuaishou.com`（纯追加，未改既有映射）。
- `air/pipeline.py` — `FETCH_ROUTES` 加一条 kuaishou 路由 + 一个 import（纯追加）。
- `air/__main__.py` — discover 子命令加 `kuaishou` / `kuaishou-hot` 两个平台与两个分支。
- `tests/air/test_skeleton.py` — 注册表 action 清单加五条（清点断言）。
- `tests/air/test_bridge_entrypoint.py` — 桥脚本数 23→24（清点断言）。
- `tests/air/test_kuaishou_{discover,fetch}.py`（新增）— 19 条离线用例。
- `docs/channel-status.md`（追加 §J）、`README.md` / `README.zh-CN.md`（加行 + 总数）、
  `docs/evidence/kuaishou-runs-20261206.json`（新增）、`docs/dev/kuaishou-report-*.md`（新增）。

范围外顺手改动：无。两个清点断言（23→24、action 清单）属于「新增注册项必须同步」的
必然改动，不是放宽断言。

## 已知未覆盖的风险点（审查员会看）

1. 登录态三条（搜索 / 创作者作品列表 / 二级评论）完全没有端到端证据，只有游客态
   NEED_CREDENTIAL 证据与离线字段映射用例。
2. 快手页面结构随时会变：`visionSearchPhoto` / `brilliantTypeData` / `rootCommentsV2`
   都是页面内部字段名，没有版本保证；`.user-info` 的文本布局（昵称 / 快手号 / 性别 /
   简介 / 关注粉丝）靠正则解析，站点改版会静默解析出空字段（有测试兜住格式，但兜不住改版）。
3. 详情页的正文与媒体都取 DOM（`<video>` 的 currentSrc、`.video-info-title`）；
   若页面改成纯 JS 注入且首屏无 `<video>`，会报 `empty_detail_text`（不会给假数据）。
4. 热榜可能返回与「热榜」语义不完全一致的推荐流（本次第 1 条是某客服号视频），
   标题里带 `@xxx 的精彩视频` 这种自动生成文案；未做「热榜条」与「推荐流」的区分。
5. 未做限速压测：`min_interval_ms: 6000` 只是声明，单次跑没触发风控，连续多跑未验证。

## 我的自证材料（审查员会看）

- 全量测试：`cd /Users/<user>/Documents/AIR-公开版 && .venv/bin/python -m pytest tests/ -q`
  → `1306 passed, 1 skipped in 129.21s`。
- 离线子集：`.venv/bin/python -m pytest tests/air/test_kuaishou_discover.py tests/air/test_kuaishou_fetch.py -q`
  → `19 passed`。
- `air doctor`（带桥环境）五条快手通道 `ok`。
- 真实取数原始 JSON：`docs/evidence/kuaishou-runs-20261206.json`。
- 界面类证据：无（纯数据通道，无 UI）。

## 复现与验证命令（审查员会看）

```bash
cd /Users/<user>/Documents/AIR-公开版
export AIR_BRIDGE_BIN=ego-browser
export AIR_BROWSER_CMD_KUAISHOU="bash $PWD/examples/browser_bridge/kuaishou.sh"

# 1) 热榜（游客可达，应出 5 条带标题/作者/链接/封面/点赞）
.venv/bin/python -c 'from air.discover.kuaishou import discover_kuaishou_hot as f; c,d,ch=f(5); print(ch, len(c), c[0].title, c[0].url)'

# 2) 详情（应出正文 + mp4 直链）
.venv/bin/python -c 'from air.fetch.kuaishou import fetch_kuaishou_detail as f; r=f("https://www.kuaishou.com/short-video/3xrw95rkncnshkg", {}); print(len(r["text"]), r["author"], len(r["media"]["video_urls"]), r["statistics"])'

# 3) 评论（游客态应出根评论、sub_comments_available=false）
.venv/bin/python -c 'from air.fetch.kuaishou import fetch_kuaishou_comments as f; r=f("https://www.kuaishou.com/short-video/3xrw95rkncnshkg", {}); print(r["comment_count"], r["meta"]["root_comments"], r["sub_comments_available"])'

# 4) 搜索 / 创作者（游客态应报 NEED_CREDENTIAL，不能是空列表）
.venv/bin/python -c 'from air.discover.kuaishou import search_kuaishou as f
try: f("AI",5)
except Exception as e: print(getattr(e,"error_class",None), str(e)[:120])'
.venv/bin/python -c 'from air.fetch.kuaishou import fetch_kuaishou_creator as f
try: f("https://www.kuaishou.com/profile/3x5dun6q86m358s", {})
except Exception as e: print(getattr(e,"error_class",None), e)'

# 5) 离线：不发任何真实请求
.venv/bin/python -m pytest tests/air/test_kuaishou_discover.py tests/air/test_kuaishou_fetch.py -q
```

## 回滚办法（审查员会看）

四笔提交都是纯追加，回滚按提交回退即可：

```bash
git revert --no-edit dc41b23 63cbe15 84d55e0 30a20e3   # 或 git reset --hard 857f4e2（本地未 push）
```

回滚后需同时恢复两处清点断言（`tests/air/test_skeleton.py` 的 action 清单、
`tests/air/test_bridge_entrypoint.py` 的 24）——它们随第一笔提交一起进来，
`git revert` 会自动带回。数据面无影响：没有任何迁移、没有改动既有通道行为。
