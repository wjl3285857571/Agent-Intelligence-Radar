<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.png" />
    <img src="docs/assets/logo.png" alt="A.I.R · Agent Intelligence Radar" width="560" />
  </picture>
</p>

<p align="center">
  <strong>搜一个话题，蒸一篇东西，给你的 AI 的是证据，不是感觉。</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB.svg" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/tests-1004%20passed-brightgreen.svg" alt="Tests: 1004 passed" />
  <img src="https://img.shields.io/badge/version-0.1.0-informational.svg" alt="Version: 0.1.0" />
</p>

<p align="center">
  <a href="README.md">English</a> | <strong>简体中文</strong>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.png" />
    <img src="docs/assets/banner.png" alt="A.I.R 架构横幅" width="100%" />
  </picture>
</p>

A.I.R（Agent Intelligence Radar）是给 AI agent 用的全网情报工具：跨 14 个平台搜话题，把链接、书籍、论文和视频蒸成干货。装进 agent 当 skill 就能直接用——零模型配置，直接走宿主对话自带的模型，管线负责取料、分块、模板与归档；每份产物都带着可核对的完整溯源，绝不靠猜。

| 你手上的东西 | 你跟 agent 说的话 | 你拿到的东西 |
|---|---|---|
| 一个**话题**（"智能体记忆系统"） | 「帮我搜一下＊＊＊（话题）」 | 对整批结果的归纳 + 排序后的清单 |
| 一个**链接 / 书 / 论文 / 视频**（给**人**读） | 「把这篇蒸馏一下」 | 一份流畅可读的蒸馏版 |
| 同上，但你要**专门蒸给 AI 看** | 「这篇蒸给 AI 看」 | 按需额外启动的**洞察蒸馏**（`<名>-洞察版.md`）：结构表 + 逐条原子洞察，每条强制挂类型、原文位置、逐字摘录与编号 |

---

## 快速开始

```bash
git clone https://github.com/wjl3285857571/Agent-Intelligence-Radar.git
cd Agent-Intelligence-Radar
python3 -m pip install -e .
```

装完直接用——默认**宿主模式零配置，不需要任何模型 API key**：

```bash
# 搜话题（管线跨平台收集并排序，宿主模型直接归纳）
air search "智能体记忆系统" --sources bilibili,weibo --top 8 --no-summary

# 蒸链接或本地书（管线取料、分块、出模板，宿主模型成文；加 --insights 额外出给 AI 看的证据版）
air distill ./某本书.epub --prepare --insights
```

产物落在 `runs/<run_id>/`：原文/分块、Markdown 产物以及带完整溯源字段的 `manifest.json`（搜索为 `search.md` + `search.json`）。

---

## 日常怎么用：跟你的 agent 说话就行

装进 agent 之后，日常使用不需要敲任何命令，直接说人话：

- 「帮我搜一下＊＊＊（话题）」→ 它跑搜索，给你归纳和清单
- 「把这篇蒸馏一下：<链接>」→ 它跑蒸馏，先口头跟你讲清这篇讲了什么
- 「这篇论文蒸给 AI 看」→ 它额外出一份洞察版

下面的命令一览是给独立 CLI 模式和想手动调用的开发者准备的参考。

---

## 设计原则

- **宿主优先，零模型配置**：作为 agent skill 使用时默认走宿主当前对话的模型，不逼用户重复配模型 key。
- **失败要诚实**：8 个稳定错误类；「没配」绝不冒充「没登录」，熔断也绝不报「0 errors」。
- **搜索 ≠ 蒸馏**：搜索只做标题层归纳，不假装读过正文；蒸馏一次处理一篇。
- **没有溯源就不算数**：每份归档带 18 个必填字段（来源、通道、模型、时间、字数、截断标记），缺一个就报错。

---

## 命令一览（独立 CLI / 开发者参考）

| 命令 | 干什么 |
|---|---|
| `air search <话题>` | 多平台发现 → 去重 → 排序 → 归纳（`--no-summary` 直接把清单交给宿主模型归纳）。写 `search.md` + `search.json` |
| `air distill <链接\|文件>` | 抓取/读取 → 蒸馏 → 归档。宿主模式加 `--prepare`（零模型配置）；不加则走独立 CLI 模式。仅在需要喂给 AI 深度分析时加 `--insights` 额外启动洞察蒸馏 |
| `air login <平台>` | 一次性浏览器设置：给 A.I.R 一个专属 profile，或接管你已登录的浏览器 |
| `air doctor` | 通道健康、凭据状态、熔断状态（注：`air cred` 钥匙串管理仅限 macOS，浏览器桥全平台通用） |
| `air discover <平台>` | 只发现，不抓取不蒸馏 |
| `air fetch <url>` | 只抓单篇正文 |
| `air pipeline` | 旧版整链管线入口，保留兼容 |

---

## 支持的通道

X、YouTube、B 站、抖音、小红书、微博、知乎、雪球、Reddit、GitHub、V2EX、小宇宙、RSS 与开放网页，共 34 条注册通道。

- **免登录**：X 串文与长文（公开 syndication）、RSS、GitHub、V2EX、B 站搜索、微博游客态、小宇宙公开页、通用网页读取
- **需登录**：X 时间线/话题搜索、抖音、小红书、知乎、微博详情、知乎/雪球/Reddit 搜索。未登录返回 `NEED_CREDENTIAL`，**绝不假装搜空**
- **暂不支持**：小宇宙翻页、LinkedIn、BOSS 直聘、Facebook、Instagram。这些只是还没打通，欢迎使用者来帮忙打通——有现成实现或思路，通过文末邮箱联系我，或者直接提 PR 都行

完整矩阵（哪些需要浏览器、哪些需要 key、哪些刻意不支持）见 [`air/README.md`](air/README.md)。

---

## 两种分开的蒸馏能力

- **普通蒸馏（`air distill`）**：**给人读的**——提炼脉络、结构与重点，让你快速读懂这篇内容在讲什么。
- **洞察蒸馏（`air distill --insights`）**：**专门给 AI 看的证据级蒸馏，与普通蒸馏是分开的能力**。默认不会运行，只有在你明确要求“蒸给 AI 看 / 喂给 AI 做深度讨论、核查或推理”时加 `--insights` 才会额外启动。它会产出单独的 `<名>-洞察版.md`，包含文档结构表与逐条原子洞察——**每条洞察都强制锚定类型、原文位置（块号/章节）、逐字原文摘录与唯一编号**，让 AI 严格基于可核对的原文证据跟你对话，而不是靠印象自由发挥。

---

## 能蒸什么，蒸完给你什么

**能蒸的内容**，给链接或给文件都行：

- **平台内容**：抖音、小红书、B 站、YouTube、微博、知乎、雪球、小宇宙的链接，X 的串文与长文
- **网页文章**：普通网页、RSS 文章
- **书、论文与文档**：EPUB、PDF、DOCX、TXT、Markdown，本地文件或在线链接（含 arXiv 等论文页面，论文有专门的处理路线）
- **视频与音频**：有字幕的直接取字幕，没有字幕的先自动转写再蒸

**蒸完你拿到**：

- 一份**蒸馏版** Markdown：先连贯地把内容讲清楚——它是什么、核心主张是什么、怎么展开、最值得记住的几点；再提炼结构与重点。全程只依据原文，原文没说的不补、不猜。
- 按需多一份**洞察版**：结构表加逐条原子洞察，每条挂类型、原文位置、逐字摘录与编号。
- 一份**归档记录** `manifest.json`：来源、通道、实发模型、时间、字数、截断标记等 18 个字段，和产物一起落在 `runs/` 里，随时可回头核对。

---

## 浏览器与登录

A.I.R 不绑定任何特定浏览器，只认一套 stdin 喂 JS / stdout 出 JSON 的极简桥协议，默认绝不读取 cookie 文件。
运行 `air login <平台>` 用专属 profile（`~/.air/browser-profile`）登录一次即可复用，也支持通过 CDP（`--remote-debugging-port=9222`）直接接管你已登录的浏览器。
协议细节与自定义适配器见 [`examples/browser_bridge/README.md`](examples/browser_bridge/README.md)。

---

## 凭据与独立运行

### 1. 音视频取料与转写凭据（唯一入口，一次填齐）

**Supadata**（视频字幕/转录）与 **Groq**（音视频转写）是蒸馏主管线上的核心取料/转写服务，**不是可选插件**。装 skill 时统一填进 `~/.config/air/config.toml`（可从 `examples/config.toml.example` 复制），之后全程复用、不再重复索要：

```toml
[credentials]
supadata_api_key = "sd_..."    # https://supadata.ai
groq_api_key = "gsk_..."       # https://console.groq.com/keys
```

缺失时统一报 `NEED_CREDENTIAL` 并只指向 `~/.config/air/config.toml`（可用 `$AIR_CONFIG` 覆盖路径）。纯文字网页与本地文档不需要任何 key。

**怎么拿到这两把 key**：两家都用邮箱注册、免费起步。去 [Supadata](https://supadata.ai) 和 [Groq](https://console.groq.com/keys) 各注册一个账号，在控制台里创建 API key。拿到之后不用自己改配置文件，直接把 key 发给你的 agent，它会替你填进上面这个唯一的凭据入口，填一次，以后不再问你。

### 2. 独立 CLI 模式（脱离 AI agent 单独运行）

如果你不在 AI agent 对话里、而是在终端单独跑 `air distill <目标>`（不带 `--prepare`），A.I.R 会自己调用外部 OpenAI 兼容端点完成成文。**只有在这个独立 CLI 模式下**才需要配置 `AIR_DISTILL_MODEL` + `OPENAI_API_KEY`（可选 `AIR_DISTILL_BASE_URL`），或写入 `~/.config/air/config.toml` 的 `[distill]` 段；未配置时报 `NEED_CONFIG` 也只发生在这个模式里。

---

## 相关

`everything_distill/` 是内置的文档解析与蒸馏引擎，负责支撑 `air distill` 与 `air search` 的归纳能力，同时也可以作为独立的深度阅读 CLI（`python3 -m everything_distill`）单独使用。本地文件（PDF / EPUB / DOCX 等）由 `everything_distill.ingest` 解析（部分格式如 PDF 依赖系统工具如 `pdftotext`）。

## 许可证

MIT，见 [LICENSE](LICENSE)。© 2026 LeoooWan

## 反馈与漏洞报告

有好的建议、发现了 bug，或者想提个问题，欢迎发邮件到 **wjl3285857571@gmail.com**。涉及安全性的问题也请直接 email 我，不要公开提 issue。另外，暂不支持的那些平台（小宇宙翻页、LinkedIn、BOSS 直聘、Facebook、Instagram），如果你有意愿打通，非常欢迎你一起来补上。
