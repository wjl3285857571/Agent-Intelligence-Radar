# 卡D 交付报告：抖音取料修复（图文支持 + 报错修正 + 免登录 adapter 评估）

- 卡：`t_aa08a3a6`　日期：2026-12-06　分支 `main`（3 个提交，未 push）
- 实际模型：`workbuddy-ai/deepseek-v4.1-flash-sg`（provider `custom:magpie`）；本轮**未调用蒸馏模型**（`model_used: none`）

## 一、已实测通过（真实网络 + 真实 CLI 路径）

| 项 | 证据 |
|---|---|
| 图文短链取料 | `air fetch https://v.douyin.com/Ab7pNTnyT4w/ --json` → `content_kind=note`，302 落 `share/note/7715339076266485897`，文案 119 字，`media.images` 3 张，`video_urls` 0，`music_urls` 1，227 赞，1069ms，`driver=douyin_share` |
| 视频短链取料 | `air fetch https://v.douyin.com/GTY__5jo_jU/ --json` → `content_kind=video`，302 落 `share/video/7714885639845465387`，文案 565 字，`video_urls` 1（`playwm`→`play`），102807 赞，1136ms |
| 图文进既有分块流程 | `air distill https://v.douyin.com/Ab7pNTnyT4w/ --prepare --json` → `fetch_channel=douyin_share`，`content_chars=119`，1 块，`truncated_for_distill=false`，0 次模型调用 |
| 报错口径（原 bug 的闸门） | `air fetch https://www.douyin.com/user/MS4wLjABAAAAxxxx` → `INPUT_ERROR ... unsupported_douyin_url`；`air distill` 同一 URL 同样 `INPUT_ERROR`。**没有任何路径再返回 "Please wait..."** |
| 探针 | `air doctor --action fetch_douyin_detail` → `douyin_share ok 771.86ms`；`douyin_detail failed NEED_CONFIG`（本 shell 无桥变量，预期） |
| 全量测试 | `1365 passed, 1 skipped` → **`1383 passed, 1 skipped in 126.16s`**（+18 条，全离线） |

原始输出：`runs/douyin-fix-20261206/{note-fetch,video-fetch,note-prepare}.json`；
摘要证据：`docs/evidence/douyin-fix-runs-20261206.json`。

## 二、已实现待身份验证

- **浏览器桥 `douyin_detail` 的图文路径**：脚本已放行 `/note/` 并输出 `media.images` + `content_kind`，
  但本 shell 没有导出 `AIR_BROWSER_CMD_DOUYIN_DETAIL`，没有真机跑过「桥读 `/note/` 页面」这一格。
  离线用例（`test_detail_bridge_returns_image_group_for_note`）只验证了 payload 解析。
- **分享页被风控 → 落桥** 的自动兜底：只有离线用例模拟（`test_douyin_falls_back_to_bridge_when_share_page_is_blocked`），
  真实蜘蛛壳没有触发过。

## 三、降级与原因

- **图文不做 OCR / 图像理解**：图片只进 `media.images`（URL 列表），不参与蒸馏。没有文案的图文帖报
  `EMPTY_RESULT: empty_caption_image_only`，如实报错而不是产出一份空蒸馏。
- **抖音 title 未回填**：`air distill` 产物名仍是 `untitled`（`fetch_candidate` 的 `title_override` 本来就不含 douyin，
  属既有行为，本卡没动）。
- **`douyin_fetch.py` 不存在**：卡面假设的旧文件在 everything-distill 里没有；实际实现是
  `ed/ingest/cn_platforms.py`，按它评估。

## 四、免登录 adapter 评估（选哪条、为什么、代价）

- 候选 A：everything-distill 的 `ed/ingest/cn_platforms.py`（短链 302 + `iesdouyin.com/share/video/<id>` 的
  `_ROUTER_DATA` + 游客标识 + curl 下 mp4 / yt-dlp 兜底）。**只覆盖视频**，返回 desc + 视频直链。
- 候选 B：dtk 游客取料 —— **本机无此源，无法评估**（`/Users/<user>/Projects` 无 dtk，`mdfind -name dtk` 只命中 vitest 文件名）。
- **结论：选 A 的路线，但重写在 AIR 自己的通道里（`douyin_share`），不 import 其解析函数、不引 dtk。**
  - 为什么：本机唯一实测可用的免登录路线（1.0–1.1s 出数，无登录、无验证码）；且分享页数据**同时覆盖图文**
    （`item_list[0].images[]`），比旧实现只取视频更全，重写才能统一返回形状（`text` + `media.images` + `content_kind`）。
  - 复用点：游客标识的注册逻辑复用 `everything_distill.ingest.cn_platforms`，在那边加了公开包装
    `douyin_guest_cookie()`（11 行），避免在 `air/` 复制，也满足仓库「凭据字样只允许出现在该文件」的 lint。
  - 代价：每条短链多 1 次 302 请求；每次进程多 1 次游客标识注册 POST（模块内 24h 缓存，跨进程不共享）；
    分享页可能被风控 → 自动落到浏览器桥（需桥配置）。

## 五、两条回归样本（原文摘要）

- 图文 `https://v.douyin.com/Ab7pNTnyT4w/`：「大的来了，每天免费领取一亿token，完全免费绑定邮箱即可领取，
  免费的限制5并发…」119 字 + 3 张图。
- 视频 `https://v.douyin.com/GTY__5jo_jU/`：「昨天巴菲特去世了：带进坟墓的，还有旧美国的资本野望…」565 字 +
  1 条播放直链。

## 六、提交

1. `9072793` feat(douyin): 图文与短链识别 + 免登录分享页通道
2. `742f856` fix(pipeline): 抖音链接不再兜底 generic_http，改明确报错
3. `docs(douyin): §P 取料修复记录、README 抖音行、实跑证据与交接`

未 push、未发布、`pyproject` 仍 0.3.0、未打 tag、工作区干净。
