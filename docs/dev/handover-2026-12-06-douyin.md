# 交接：卡D · 抖音取料修复（图文支持 + 报错修正 + 免登录 adapter 评估）

- 任务卡：`t_aa08a3a6`（kanban，assignee `agents-md-code`）
- 仓库：`/Users/<user>/Documents/AIR-公开版`，分支 `main`，**未 push**
- 日期：2026-12-06
- 实际模型：`workbuddy-ai/deepseek-v4.1-flash-sg`（provider `custom:magpie`）。本轮**没有调用任何蒸馏模型**：只做取料通道与路由修复，`air distill`/`air search` 的模型调用未触发（`model_used: none`）。

## 在做什么（一句话）

抖音链接取料修复：`/note/<id>` 图文与 `v.douyin.com` 短链不再识别失败，也不再掉进 `generic_http` 抓回 `"Please wait..."` 空壳；新增免登录分享页通道，视频与图文同形返回。

## 工作流程（按时间）

1. 复现根因：读 `air/fetch/douyin.py` 的 `kind_for_input`（只认 `/video/<id>`）、`air/distill.py::platform_for_url`（走 `FETCH_ROUTES`，抖音不匹配就落到 `web`）、`air/pipeline.py::fetch_candidate` 的 `else` 分支（`read_web`/`generic_http`）。事故路径确认为：`air distill <抖音短链>` → `platform=web` → `generic_http` → JS 空壳。
2. 设计前实测（3 条请求）：`curl` 看两个样本短链的 302 落点（→ `iesdouyin.com/share/note/...`、`/share/video/...`），再用一个探针脚本确认分享页 `_ROUTER_DATA` 带 `desc` / `images[]` / `video.play_addr`，且需要游客标识才不是蜘蛛壳。
3. 实现：
   - `air/fetch/douyin.py`：`_NOTE_URL` / `_SHORT_URL` / `_SHARE_URL`、`is_douyin_url()`、`kind_for_input()` 扩展、`resolve_short_link()`、`aweme_ref()`、`guest_cookie()`、`_share_item()`、`_image_urls()`、`fetch_douyin_share()`；`fetch_douyin_detail()` 支持 `/note/` 与短链、返回 `media.images` + `content_kind`。
   - `everything_distill/ingest/cn_platforms.py`：新增公开包装 `douyin_guest_cookie()`（复用既有游客标识注册，避免在 `air/` 里复制，也避开仓库的凭据字样 lint）。
   - `air/registry.yaml`：`fetch_douyin_detail` 增加 `douyin_share` 通道（排在 `douyin_detail` 之前）、`platform_fetch.douyin.channel` 改 `douyin_share`。
   - `air/adapters.py`：新增 `douyin_share` 探针（真抓一次公开视频）。
   - `air/pipeline.py`：`_douyin_channels()`、路由改按域名 `is_douyin_url`、`fetch_candidate` 通用分支加抖音红线。
   - `examples/browser_bridge/douyin_detail.sh`：接受 `/note/`，输出 `media.images` + `content_kind`。
4. 测试：新增 `tests/air/test_douyin_share.py`（16 条，离线）、`tests/air/test_douyin_guard.py`（2 条，离线）；改 3 处旧断言（见「偏差」）。
5. 实跑两条回归样本 + `air doctor --action fetch_douyin_detail`，原始输出落 `runs/douyin-fix-20261206/`。
6. 文档：`docs/channel-status.md`（汇总表两行 + §B.4 两节 + 新增 §P）、`README.md` / `README.zh-CN.md` 抖音行、`docs/evidence/douyin-fix-runs-20261206.json`。

## 已完成

- 图文 `/note/<id>`、短链 `v.douyin.com/<code>` 识别 + 短链 302 解析后再判形态。
- 详情桥与分享页通道都返回 `text`（文案）+ `media.images`（图片组 URL）+ `content_kind`。
- 免登录通道 `douyin_share` 上线并作为链首；`douyin_detail` 作兜底。
- 报错口径：抖音链接不落 `generic_http`；不支持形态 `INPUT_ERROR`，风控壳 `UPSTREAM_BROKEN`，作品不存在 / 图文无文案 `EMPTY_RESULT`。
- 两条回归样本实跑通过（见下）。
- 全量测试：改前 `1365 passed, 1 skipped` → 改后 `1383 passed, 1 skipped`（`126.16s`）。
- 四个提交在 `main`：`9072793`（图文 + 分享页通道）、`742f856`（报错修正）、`docs(douyin): §P …`（文档/证据/交接）、`docs(douyin): 交付报告 …`（三级报告）。

## 未完成 / 未验证

- 浏览器桥 `douyin_detail` 的图文路径**没有真跑**：本 shell 未导出 `AIR_BROWSER_CMD_DOUYIN_DETAIL`，`air doctor` 对该通道报 `NEED_CONFIG`（预期）。桥脚本的 `/note/` 放行与 `images[]` 提取只有离线用例 + 代码审查覆盖，没有真机取数。
- 分享页风控（蜘蛛壳）→ 兜底到桥这条链，只在离线用例里模拟过，没有真实触发过。
- 图文帖的图片只记录 URL，**不做 OCR / 图像理解**，因此「只有图没有文案」的帖子报 `EMPTY_RESULT: empty_caption_image_only`，不会产出蒸馏。
- 抖音搜索（`search_douyin`）仍是登录通道，本卡没动。

## 卡在哪里

无阻塞。仅一条口径判断请主 profile / 审查员确认：`douyin_share` 排在 `douyin_detail` 之前（免登录优先），属于对既有通道顺序的改动——卡面第 3 条要求做免登录 adapter，我按「免登录优先、桥兜底」落地；若要求保持桥优先，改 `registry.yaml` 与 `_douyin_channels()` 的顺序即可（两处）。

## 下一步（接手者第一件事）

配置 `AIR_BROWSER_CMD_DOUYIN_DETAIL="bash $PWD/examples/browser_bridge/douyin_detail.sh"`，用同一条图文样本 `https://v.douyin.com/Ab7pNTnyT4w/` 真跑一次 `douyin_detail` 通道，确认桥能读 `/note/` 页面的 `images[]`（本卡未覆盖的那一格）。

## 本地文件路径

- 代码：`/Users/<user>/Documents/AIR-公开版/air/fetch/douyin.py`、`air/pipeline.py`、`air/registry.yaml`、`air/adapters.py`、`everything_distill/ingest/cn_platforms.py`、`examples/browser_bridge/douyin_detail.sh`
- 测试：`tests/air/test_douyin_share.py`（新）、`tests/air/test_douyin_guard.py`（新）、`tests/air/test_opt_douyin_detail.py`（改）、`tests/air/test_opt_fetchability.py`（改）
- 文档：`docs/channel-status.md`（§B.4 + §P）、`README.md`、`README.zh-CN.md`
- 证据：`docs/evidence/douyin-fix-runs-20261206.json`
- 实跑原始输出：`runs/douyin-fix-20261206/note-fetch.json`、`runs/douyin-fix-20261206/video-fetch.json`
- 交接：`docs/dev/handover-2026-12-06-douyin.md`

## 踩过的坑（不要再踩）

1. **仓库的凭据字样 lint 会拦 `air/` 里的游客标识字面量**：`tests/air/test_credential_gitgrep.py` 用 `tt`+`wid` 拼出正则，扫全仓非测试文件，唯一豁免是 `everything_distill/ingest/cn_platforms.py`。第一次实现把注册逻辑抄进 `air/fetch/douyin.py` → 2 条测试红。正解：在 `cn_platforms.py` 加公开包装 `douyin_guest_cookie()`，`air` 侧只调用，且代码/注释/文档里不出现该字样（文档里改称「游客标识」）。
2. **`cn_platforms` 里那个私有注册函数返回的是 token 值，不是整条 Cookie**：直接塞进 `headers["Cookie"]` 会变成 `Cookie: 1%7C2Xjf...`（名字丢了）。包装函数里要补 `name=` 前缀。
3. **`env -u AIR_*` 在 zsh 下会报 `no matches found`**：要逐个别名 `unset`，或用 bash。
4. **短链必须先解析再判形态**：`resolve_short_link` 走的是同一个 `_http_get`，单测里如果只 patch `_http_get` 返回分享页 HTML，短链解析会拿到自己当「最终 URL」→ `INPUT_ERROR`。单测里直接 patch `resolve_short_link`。
5. **图文帖的 `video` 字段是配乐轨**：形如 `aweme.snssdk.com/aweme/v1/play/?video_id=<mp3>`，若直接当 `video_urls` 会被下游当视频转写。已按 `content_kind == "note"` 归到 `music_urls`。

## 任务的成功标准（审查员会看）

逐条可验证：

1. `kind_for_input("https://www.douyin.com/note/7715339076266485897") == "detail"`；
   `kind_for_input("https://v.douyin.com/Ab7pNTnyT4w/") == "detail"`；`/search/` 页面仍为 `None`。
   验证：`tests/air/test_douyin_share.py::test_kind_for_input_recognises_video_note_and_short_links`。
2. 短链跟随 302 解析成完整 URL 后再判形态。验证：`test_short_link_is_resolved_before_judging_kind`。
3. 详情通道返回 `media.images`（图文）与 `content_kind`。验证：`test_detail_bridge_returns_image_group_for_note`、`test_fetch_share_returns_caption_and_image_group`。
4. 抖音链接不落 `generic_http`：`fetch_candidate`（platform=web、url=抖音短链）抛 `INPUT_ERROR` 且 `_read_web` 从未被调用；不支持的抖音页面抛 `INPUT_ERROR` 而非空壳文本。验证：`tests/air/test_douyin_guard.py` 两条。
5. 免登录通道实跑：图文样本 → `content_kind=note`、文案 119 字、3 张图、0 条 `video_urls`；视频样本 → `content_kind=video`、文案 565 字、1 条播放直链。验证：`runs/douyin-fix-20261206/*.json` + `docs/evidence/douyin-fix-runs-20261206.json`。
6. 全量测试全绿且用例数不减：改前 1365 passed / 1 skipped → 改后 1383 passed / 1 skipped。
7. adapter 评估结论写进报告：选 everything-distill 分享页路线、dtk 本机无源无法评估、代价（游客标识 + 风控时落桥）。验证：`docs/channel-status.md` §P.3 + 本文件。
8. 文档同步：`docs/channel-status.md`（汇总表 + §B.4 + §P）、`README.md` / `README.zh-CN.md` 抖音行（图文支持 / 免登录 / 报错口径）。

## 本次 diff 的范围说明（审查员会看）

- `air/fetch/douyin.py`：本卡核心（URL 判定、短链解析、分享页通道、详情通道图文）。
- `air/pipeline.py`：`_douyin_channels()`、抖音路由按域名兜、通用分支红线 —— 均属卡面第 1、2 条。
- `air/registry.yaml`：新增 `douyin_share` 通道 + `platform_fetch.douyin` 证据。
- `air/adapters.py`：`douyin_share` 探针（新通道必须挂探针，注册表校验强制）。
- `everything_distill/ingest/cn_platforms.py`：只加一个公开包装函数 `douyin_guest_cookie()`（11 行），不改既有逻辑；理由是仓库 lint 只允许该文件承载游客标识注册细节。
- `examples/browser_bridge/douyin_detail.sh`：`/note/` 放行 + `images[]` 输出 + 头注释。
- 测试：新增 2 个文件，改 3 处旧断言（见「偏差」）。
- 文档/证据/交接：`docs/channel-status.md`、两个 README、`docs/evidence/*.json`、本文件。
- **范围外的顺手改动：无。**

## 偏差（相对卡面/旧行为）

1. `platform_fetch.douyin.channel` 从 `douyin_detail` 改成 `douyin_share`，旧测试
   `test_opt_fetchability.py::test_registry_declares_platform_fetch_for_the_measured_platforms` 的 1 处断言随之改写。
2. 注册表通道顺序变成 `[douyin_share, douyin_detail]`，旧测试
   `test_opt_douyin_detail.py` 的 2 处断言（通道清单、pipeline 传参）随之改写。
3. `test_pipeline_archives_fetched_text_source` 的 4 个参数化用例原本只 patch `fetch_douyin_detail`；
   现在链首是分享页通道，若不 patch 会**真发网络请求**，所以补了一个让 `fetch_douyin_share` 抛
   `UPSTREAM_BROKEN` 的 patch（保持用例离线、断言不变）。
4. 卡面写「旧代码在 everything-distill 里找 `douyin_fetch.py`」——该文件**不存在**，实际实现是
   `ed/ingest/cn_platforms.py`（已按此评估，见 §P.3）。

## 已知未覆盖的风险点（审查员会看）

- 浏览器桥的图文取数未真跑（无桥变量）；`douyin_detail` 对 `/note/` 的 CDP 拦截是否同样命中
  `/aweme/v1/web/aweme/detail/` 未实测。
- 分享页风控 / 限流路径未真实触发，只有离线模拟。
- 游客标识注册接口（字节官方注册端点，见 `cn_platforms.py`）若变更，`douyin_share` 会退化成无标识抓取 → 可能直接
  返回蜘蛛壳 → `UPSTREAM_BROKEN`，由桥兜底；没有对「注册失败」单独建错误类。
- 图文帖只取 `images[]` 每项的首个 URL；签名 URL 有时效（`x-expires`），落盘久了会失效。
- 未验证多进程并发下游客标识缓存的行为（进程内缓存，跨进程各领一次）。
- 抖音取料结果的 `title` 仍未回填到 `air distill` 产物名（`fetch_candidate` 的 `title_override`
  本来就不含 douyin，属既有行为，本卡未动）：实测 `air distill <图文短链> --prepare` 的 `title=untitled`。
  文案与分块正常（`content_chars=119`，1 块），只是文件名不好看。

## 我的自证材料（审查员会看）

- 全量测试：`.venv/bin/python -m pytest tests/ -q` → `1383 passed, 1 skipped in 126.16s`（改前 `1365 passed, 1 skipped`）。
- 新增用例：`tests/air/test_douyin_share.py` 16 条 + `tests/air/test_douyin_guard.py` 2 条，全部离线（HTTP/桥均被 monkeypatch）。
- 实跑（真实网络）：
  - `.venv/bin/python -m air fetch "https://v.douyin.com/Ab7pNTnyT4w/" --json`
    → `content_kind=note`，`final_url=https://www.iesdouyin.com/share/note/7715339076266485897/`，
    文案 119 字，`media.images` 3 张，`video_urls` 0，`music_urls` 1，`statistics.digg_count=227`，1069ms。
  - `.venv/bin/python -m air fetch "https://v.douyin.com/GTY__5jo_jU/" --json`
    → `content_kind=video`，`final_url=https://www.iesdouyin.com/share/video/7714885639845465387/`，
    文案 565 字，`video_urls` 1（`playwm`→`play`），`digg_count=102807`，1136ms。
  - `.venv/bin/python -m air doctor --action fetch_douyin_detail`
    → `douyin_share ok 771.86ms（video 文案 565 字，图片 0 张）`；`douyin_detail failed NEED_CONFIG`（无桥变量，预期）。
  - `.venv/bin/python -m air fetch "https://www.douyin.com/user/MS4wLjABAAAAxxxx"`
    → `INPUT_ERROR: All channels failed ... unsupported_douyin_url`（无 "Please wait..."）。
- 界面相关：无（CLI 通道）。

## 复现与验证命令（审查员会看）

```bash
cd /Users/<user>/Documents/AIR-公开版

# 1) 全量测试
.venv/bin/python -m pytest tests/ -q

# 2) 只跑本卡新增用例（离线，秒级）
.venv/bin/python -m pytest tests/air/test_douyin_share.py tests/air/test_douyin_guard.py -q

# 3) 两条回归样本（真实请求，各 3 条：短链 302 + 游客标识注册 + 分享页）
.venv/bin/python -m air fetch "https://v.douyin.com/Ab7pNTnyT4w/" --json   # 图文
.venv/bin/python -m air fetch "https://v.douyin.com/GTY__5jo_jU/" --json   # 视频

# 4) 原 bug 的复现方式（改前会打印 "Please wait..." 并蒸出 14 字）
#    改前：air distill <抖音短链> → platform=web → generic_http
#    改后：同上命令只会得到 INPUT_ERROR / 真实文案，不会出现 "Please wait..."
.venv/bin/python -m air distill "https://v.douyin.com/GTY__5jo_jU/" --prepare

# 5) 报错口径
.venv/bin/python -m air fetch "https://www.douyin.com/user/MS4wLjABAAAAxxxx"   # → INPUT_ERROR
```

## 回滚办法（审查员会看）

- 整体回滚：`git reset --hard 32b1a38`（本卡开始前的 HEAD，工作区干净）。
- 只回退报错口径：`git revert 742f856`。
- 只回退免登录通道优先级：把 `air/registry.yaml` 与 `air/pipeline.py::_douyin_channels()` 里的
  `douyin_share` / `douyin_detail` 两行顺序对调即可（不动代码逻辑）。
- 无数据迁移、无配置写入、无版本号变更，回滚不需要清理任何外部状态。
