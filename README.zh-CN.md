# AIR · Agent Intelligence Radar

**搜一个话题，蒸一篇东西，给你的 AI 的是证据，不是感觉。**

AIR 是一个命令行工具，也是一份给 agent 用的 skill，只做三件事：

| 你手上的东西 | 你敲的命令 | 你拿到的东西 |
|---|---|---|
| 一个**话题**（"智能体记忆系统"） | `air search` | 对整批结果的归纳 + 排序后的清单 |
| 一个**链接 / 书 / 论文 / 视频**（给**人**读） | `air distill` | 一份流畅可读的蒸馏版 |
| 同上，但你要**专门蒸给 AI 看** | `air distill --insights` | 按需额外启动的**洞察蒸馏**（`<名>-洞察版.md`）：结构表 + 逐条原子洞察，每条强制挂类型、原文位置、逐字摘录与编号 |

它是一个独立的 Python 程序，不绑定任何宿主：任何能跑 shell 的 agent 都能用，人也能直接用。

---

## 快速开始

```bash
git clone https://github.com/wjl3285857571/air.git
cd air
python3 -m pip install -e .            # 安装 PyYAML 并注册 `air` 命令
```

*（如果不想注册命令行入口，也可以只装 `python3 -m pip install PyYAML`，然后用 `python3 -m air ...` 运行。）*

### 1. 配一个模型（一次就好）

AIR **刻意不带默认模型**。任选一个 OpenAI 兼容端点：

```bash
export AIR_DISTILL_MODEL=gpt-4o-mini            # 你的服务商提供的任意模型 id
export OPENAI_API_KEY=sk-...                    # 你的钥匙，永远不要提交
# export AIR_DISTILL_BASE_URL=https://api.your-provider.example/v1   # 不是 OpenAI 才需要
```

或者写进**仓库外**的配置文件：

```bash
mkdir -p ~/.config/air
cp examples/config.toml.example ~/.config/air/config.toml   # 再改 [distill] 段
```

解析顺序：`AIR_DISTILL_MODEL` → `$AIR_CONFIG`（默认 `~/.config/air/config.toml`）里的 `[distill].model` → 都没有就报 `NEED_CONFIG`，文案会写明该设什么。

### 2. 跑一条

```bash
# 搜话题（不抓正文、不逐条蒸馏，只做一次整体归纳）
python3 -m air search "智能体记忆系统" --sources bilibili,weibo --top 8

# 蒸一个链接
python3 -m air distill "https://x.com/某人/status/123456"

# 蒸一本书，同时要一份给 AI 的洞察版
python3 -m air distill ./某本书.epub --insights
```

产物落在 `runs/<run_id>/`：一份 Markdown + 一份带溯源字段的 `manifest.json`。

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

## 浏览器与登录

AIR **不要求任何特定浏览器**。它只认一套很小的桥协议（stdin 喂 JS、stdout 出一行 JSON），自带两个适配器：

1. **专属 profile（默认）**：`air login <平台>` 弹一个浏览器窗口，你登录一次，之后长期复用 `~/.air/browser-profile`
2. **接管你自己的浏览器（CDP）**：如果你已经用 `--remote-debugging-port=9222` 跑着 Chrome/Edge，AIR 直接接管。**不读取任何 cookie 文件**

默认不碰 cookie 文件。协议与自定义适配器见 `examples/browser_bridge/README.md`。

---

## 设计原则

- **没有隐藏默认值**：不带内置模型、网关或本机路径。没配就是明确的 `NEED_CONFIG`，不是静默兜底
- **失败要诚实**：8 个稳定错误类；「没配」绝不冒充「没登录」，熔断也绝不报「0 errors」
- **搜索 ≠ 蒸馏**：搜索只对标题层归纳，不假装读过正文；蒸馏是一次处理一篇
- **没有溯源就不算数**：每份归档带 18 个必填字段（来源、通道、模型、时间、字数、截断标记），缺一个就报错

## 两种分开的蒸馏能力

- **普通蒸馏（`air distill`）**：**给人读的**——提炼脉络、结构与重点，让你快速读懂这篇内容在讲什么。
- **洞察蒸馏（`air distill --insights`）**：**专门给 AI 看的证据级蒸馏，与普通蒸馏是分开的能力**。默认不会运行，只有在你明确要求“蒸给 AI 看 / 喂给 AI 做深度讨论、核查或推理”时加 `--insights` 才会额外启动。它会产出单独的 `<名>-洞察版.md`，包含文档结构表与逐条原子洞察——**每条洞察都强制锚定类型、原文位置（块号/章节）、逐字原文摘录与唯一编号**，让 AI 严格基于可核对的原文证据跟你对话，而不是靠印象自由发挥。

## 相关

`ed/` 是内置的文档解析与蒸馏引擎，负责支撑 `air distill` 与 `air search` 的归纳能力，同时也可以作为独立的深度阅读 CLI（`python3 -m ed`）单独使用。本地文件（PDF / EPUB / DOCX 等）由 `ed.ingest` 解析（部分格式如 PDF 依赖系统工具如 `pdftotext`）。

## 许可证

MIT，见 [LICENSE](LICENSE)。© 2026 LeoooWan
