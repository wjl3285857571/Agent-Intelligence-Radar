---
name: air
description: 搜索话题 / 蒸馏链接书籍论文 / 出给 AI 的洞察版。Use when 搜索、调研、蒸馏、讲透、提取洞察。
---

# AIR · Agent Intelligence Radar

给 agent 用的三种能力：**搜索话题**、**蒸馏单篇**、**出洞察版给 AI**。
底层是一个独立的 Python 程序，任何能跑 shell 的 agent 都能用；不依赖任何特定宿主。

## 三种形态（先分清要哪个）

| 你手上的东西 | 用哪个 | 产出 |
|---|---|---|
| 一个**话题**（"记忆系统"、"杭州"） | `air search` | 对整批结果的归纳 + 清单（**不抓正文、不逐条蒸馏**） |
| 一个**链接 / 书 / 论文 / 视频** | `air distill` | 蒸馏版（讲清这篇在说什么） |
| 同上，但你要**喂给 AI** | `air distill --insights` | 额外一份洞察版：结构表 + 逐条洞察（挂原文、位置、ID） |

**判断口诀**：给的是"词"→ 搜索；给的是"东西"→ 蒸馏；要"给 AI 看的证据"→ 加 `--insights`。

## 一、搜索

```bash
python -m air search "智能体记忆系统" --sources bilibili,weibo --top 8
```

- 跨平台发现 → 去重 → 相关性排序 → **1 次模型调用做整体归纳**
- 终端输出：归纳段 + 前 N 条；同时落盘 `runs/<run_id>/search.md` 与 `search.json`
- 归纳**只基于标题/平台/作者**，不读正文——产物里会自己写明这个边界
- **不逐条摘要**（设计选择，不是缺陷）；需要逐条深挖就用 `distill`
- 没配模型时**不报错**：只出清单，并说明"未配置模型，未做归纳"
- `--no-summary` 强制只出清单

## 二、蒸馏

```bash
python -m air distill "https://x.com/xxx/status/123"           # 链接
python -m air distill ./book.epub                               # 本地文件
python -m air distill ./paper.pdf --depth deep                  # 更深
```

- 产物：`runs/<run_id>/<名字>-蒸馏版.md` + `manifest.json`
- 深度：`quick`（只概述）/ `standard`（默认，通读）/ `deep`（充分展开）
- 长内容会自动分块蒸馏再合并，溯源字段记分块数与每块字数

## 三、洞察蒸馏（专门给 AI 看，按需启动）

```bash
python -m air distill ./paper.pdf --insights
```

- **与普通蒸馏是分开的能力**：普通 `air distill` 给人读；只有当用户明确要求「蒸给 AI 看 / 喂给 AI 讨论、核查或推理」时，才加 `--insights` 额外启动洞察蒸馏。
- 额外产出 `<名字>-洞察版.md`：包含文档结构表 + 逐条原子洞察，每条都强制锚定 **类型 / 原文位置（块号或章节） / 逐字原文依据 / 唯一 ID**。
- 用途：把整份洞察版喂给 AI，让它严格围绕可回溯的原文证据跟你推理和讨论，杜绝无根据的自由发挥。

## 前置条件（缺了会明确报错，不会静默降级）

| 需要 | 怎么配 |
|---|---|
| **模型** | `AIR_DISTILL_MODEL` + `OPENAI_API_KEY`（+ 可选 `AIR_DISTILL_BASE_URL`），或写 `~/.config/air/config.toml` 的 `[distill]` 段。**没有内置默认模型**，缺了报 `NEED_CONFIG` |
| **浏览器**（只有登录态通道需要） | `python -m air login zhihu` 一次性引导：给它一个专属浏览器 profile，或接管你已登录的浏览器 |
| **视频路线**（可选） | `yt-dlp` + `ffmpeg` |

## 交付格式（重要）

每次跑完，先给用户 3–5 句「这份东西讲的是什么」，再说文件在哪。
不要把「文件已生成，路径是…」当成回答——用户要的是先听懂，再看细节。

## 不要做

- 不要把扫描件当文本硬蒸（会直接报错，让用户先 OCR）
- 不要撞付费墙（会报 `paywalled`，如实转告）
- 不要为了「有个人关联」硬凑（找不到有依据的关联就留空）
- 不要用「讲述版」作为文件名后缀：默认叫 `-蒸馏版`，给 AI 的叫 `-洞察版`
- 不要把 `runs/` 里的产物提交进仓库

## 常见坑

- **"没配" ≠ "没登录"**：桥没配置报 `NEED_CONFIG`；页面确实是登录墙才报 `NEED_CREDENTIAL`。看到 `NEED_CONFIG` 去配桥，别去重复登录。
- **搜索结果只是标题级归纳**：不要把它当成"这些文章讲了什么"的结论；要结论就对单篇跑 `distill`。
- **没有默认模型是刻意的**：装完必须自己配一次。

## 退出码与错误类

`NEED_CONFIG` / `NEED_CREDENTIAL` / `INPUT_ERROR` / `EMPTY_RESULT` / `TIMEOUT` / `UPSTREAM_BROKEN` / `PLATFORM_BLOCKED` / `RATE_LIMITED`——按类判断下一步，不要只看出没出结果。

## 更多

- 完整通道矩阵、溯源字段、每平台的登录要求：`air/README.md`
- 浏览器桥协议（自己实现适配器）：`examples/browser_bridge/README.md`
- `ed/` 是内置的文档解析与蒸馏引擎（支撑 `air distill` 与 `air search` 归纳），同时也可作为独立的深度阅读 CLI（逐章讲透与编排模式）单独使用
