# AIR · Agent Intelligence Radar

**搜一个话题，蒸一篇东西，给你的 AI 的是证据，不是感觉。**

AIR 是一个命令行工具，也是一份给 agent 用的 skill，只做三件事：

| 你手上的东西 | 你敲的命令 | 你拿到的东西 |
|---|---|---|
| 一个**话题**（"智能体记忆系统"） | `air search` | 对整批结果的归纳 + 排序后的清单 |
| 一个**链接 / 书 / 论文 / 视频** | `air distill` | 一份能读的蒸馏版 |
| 同上，但你要**喂给 AI** | `air distill --insights` | 额外一份洞察版（每条洞察挂原文、位置、ID） |

它是一个独立的 Python 程序，不绑定任何宿主：任何能跑 shell 的 agent 都能用，人也能直接用。

---

## 快速开始

```bash
git clone https://github.com/wjl3285857571/air.git
cd air
python3 -m pip install PyYAML          # 唯一必需依赖
```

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
| `air distill <链接\|文件>` | 抓取/读取 → 蒸馏 → 归档；`--insights` 额外出洞察版 |
| `air login <平台>` | 一次性浏览器设置：给 AIR 一个专属 profile，或接管你已登录的浏览器 |
| `air doctor` | 通道健康、凭据状态、熔断状态 |
| `air discover <平台>` | 只发现，不抓取不蒸馏 |
| `air fetch <url>` | 只抓单篇正文 |
| `air pipeline` | 旧命令，`distill` 的兼容别名，保留不删 |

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

## 相关

`ed/` 作为独立的深度阅读 CLI 一起发布（逐章讲述、编排模式），AIR 不依赖它。

## 许可证

MIT，见 [LICENSE](LICENSE)。© 2026 LeoooWan
