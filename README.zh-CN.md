<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.png" />
    <img src="docs/assets/logo.png" alt="AIR · Agent Intelligence Radar" width="560" />
  </picture>
</p>

<p align="center">
  <strong>搜一个话题，蒸一篇东西，给你的 AI 的是证据，不是感觉。</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB.svg" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/tests-1000%20passed-brightgreen.svg" alt="Tests: 1000 passed" />
  <img src="https://img.shields.io/badge/version-0.1.0-informational.svg" alt="Version: 0.1.0" />
</p>

<p align="center">
  <a href="README.md">English</a> | <strong>简体中文</strong>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.png" />
    <img src="docs/assets/banner.png" alt="AIR 架构横幅" width="100%" />
  </picture>
</p>

Agent Intelligence Radar（AIR）把开放网络变成可核对的证据。给它一个话题，它扫过 14 个平台的 34 条通道，归纳结果真正说了什么；给它一个链接、一本书、一篇论文或一个视频，它蒸出一份给人读的清爽稿子，也可以按需再出一份给 AI 看的证据级洞察版——每条洞察都钉在逐字原文和出处上。每份产物都带完整溯源归档：来源、通道、模型、截断标记，一样不少。

| 你手上的东西 | 你敲的命令 | 你拿到的东西 |
|---|---|---|
| 一个**话题**（"智能体记忆系统"） | `air search` | 对整批结果的归纳 + 排序后的清单 |
| 一个**链接 / 书 / 论文 / 视频**（给**人**读） | `air distill` | 一份流畅可读的蒸馏版 |
| 同上，但你要**专门蒸给 AI 看** | `air distill --insights` | 按需额外启动的**洞察蒸馏**（`<名>-洞察版.md`）：结构表 + 逐条原子洞察，每条强制挂类型、原文位置、逐字摘录与编号 |

---

## 快速开始

```bash
git clone https://github.com/wjl3285857571/agent-intelligence-radar.git
cd agent-intelligence-radar
python3 -m pip install -e .            # 安装 PyYAML 并注册 `air` 命令
```

任选一个 OpenAI 兼容端点（AIR 刻意不带默认模型，未配置时直接报 `NEED_CONFIG`）：

```bash
export AIR_DISTILL_MODEL=gpt-4o-mini            # 你的服务商提供的任意模型 id
export OPENAI_API_KEY=sk-...                    # 你的钥匙，永远不要提交
# export AIR_DISTILL_BASE_URL=https://api.your-provider.example/v1   # 不是 OpenAI 才需要
```

也可以把 `examples/config.toml.example` 复制到仓库外的 `~/.config/air/config.toml` 并修改 `[distill]` 段（环境变量 `AIR_DISTILL_MODEL` 优先于 `$AIR_CONFIG`）。

```bash
# 搜话题（不抓正文、不逐条蒸馏，只做一次整体归纳）
air search "智能体记忆系统" --sources bilibili,weibo --top 8

# 蒸链接或本地书（需要给 AI 用的证据版时加 --insights）
air distill ./某本书.epub --insights
```

产物落在 `runs/<run_id>/`：一份 Markdown + 带完整溯源字段的 `manifest.json`（搜索为 `search.md` + `search.json`）。

---

## 设计原则

- **没有隐藏默认值**：不带内置模型、网关或本机路径，缺配置直接报 `NEED_CONFIG`。
- **失败要诚实**：8 个稳定错误类；「没配」绝不冒充「没登录」，熔断也绝不报「0 errors」。
- **搜索 ≠ 蒸馏**：搜索只做标题层归纳，不假装读过正文；蒸馏一次处理一篇。
- **没有溯源就不算数**：每份归档带 18 个必填字段（来源、通道、模型、时间、字数、截断标记），缺一个就报错。

---

## 命令一览

| 命令 | 干什么 |
|---|---|
| `air search <话题>` | 多平台发现 → 去重 → 排序 → **1 次**归纳调用。写 `search.md` + `search.json` |
| `air distill <链接\|文件>` | 抓取/读取 → 给人读的蒸馏版 → 归档；仅在需要喂给 AI 深度分析时加 `--insights` 额外启动洞察蒸馏 |
| `air login <平台>` | 一次性浏览器设置：给 AIR 一个专属 profile，或接管你已登录的浏览器 |
| `air doctor` | 通道健康、凭据状态、熔断状态（注：`air cred` 钥匙串管理仅限 macOS，浏览器桥全平台通用） |
| `air discover <平台>` | 只发现，不抓取不蒸馏 |
| `air fetch <url>` | 只抓单篇正文 |
| `air pipeline` | 旧版整链管线入口，保留兼容 |

---

## 支持的通道

X、YouTube、B 站、抖音、小红书、微博、知乎、雪球、Reddit、GitHub、V2EX、小宇宙、RSS 与开放网页，共 34 条注册通道。

- **免登录**：X 串文与长文（公开 syndication）、RSS、GitHub、V2EX、B 站搜索、微博游客态、小宇宙公开页、通用网页读取
- **需登录**：X 时间线/话题搜索、抖音、小红书、知乎、微博详情、知乎/雪球/Reddit 搜索。未登录返回 `NEED_CREDENTIAL`，**绝不假装搜空**
- **明确不支持**（写在文档里，而不是假装能做）：小宇宙翻页、LinkedIn、BOSS 直聘、Facebook、Instagram

完整矩阵（哪些需要浏览器、哪些需要 key、哪些刻意不支持）见 [`air/README.md`](air/README.md)。

---

## 两种分开的蒸馏能力

- **普通蒸馏（`air distill`）**：**给人读的**——提炼脉络、结构与重点，让你快速读懂这篇内容在讲什么。
- **洞察蒸馏（`air distill --insights`）**：**专门给 AI 看的证据级蒸馏，与普通蒸馏是分开的能力**。默认不会运行，只有在你明确要求“蒸给 AI 看 / 喂给 AI 做深度讨论、核查或推理”时加 `--insights` 才会额外启动。它会产出单独的 `<名>-洞察版.md`，包含文档结构表与逐条原子洞察——**每条洞察都强制锚定类型、原文位置（块号/章节）、逐字原文摘录与唯一编号**，让 AI 严格基于可核对的原文证据跟你对话，而不是靠印象自由发挥。

---

## 浏览器与登录

AIR 不绑定任何特定浏览器，只认一套 stdin 喂 JS / stdout 出 JSON 的极简桥协议，默认绝不读取 cookie 文件。
运行 `air login <平台>` 用专属 profile（`~/.air/browser-profile`）登录一次即可复用，也支持通过 CDP（`--remote-debugging-port=9222`）直接接管你已登录的浏览器。
协议细节与自定义适配器见 [`examples/browser_bridge/README.md`](examples/browser_bridge/README.md)。

---

## 相关

`ed/` 是内置的文档解析与蒸馏引擎，负责支撑 `air distill` 与 `air search` 的归纳能力，同时也可以作为独立的深度阅读 CLI（`python3 -m ed`）单独使用。本地文件（PDF / EPUB / DOCX 等）由 `ed.ingest` 解析（部分格式如 PDF 依赖系统工具如 `pdftotext`）。

## 许可证

MIT，见 [LICENSE](LICENSE)。© 2026 LeoooWan
