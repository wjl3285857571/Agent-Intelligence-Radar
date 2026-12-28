# AIR（Agent Intelligence Radar）

**给一个关键词或一条链接，AIR 自动跑完「发现 → 抓取 → 质检 → 蒸馏 → 归档」**，在
`runs/<run_id>/` 下留一份 Markdown 归档，和一份如实记录每一步的 `manifest.json`。

- 发现与抓取走注册表 `air/registry.yaml` 里的通道；一条通道失败就按链落回下一条，
  每次尝试都记进 manifest，不静默吞掉。
- 蒸馏调用同仓库的 `everything_distill` CLI。**仓库里没有内置默认模型**——模型和网关由你自己配，
  缺配置时报 `NEED_CONFIG`，错误文案直接告诉你要设哪个变量。
- 产物只有 Markdown + JSON：不建数据库，不上传任何地方。

一分钟版（细节在下面）：

```bash
pip install pyyaml && brew install yt-dlp ffmpeg        # 依赖
export AIR_DISTILL_MODEL=gpt-4o-mini OPENAI_API_KEY=sk-...   # 换成你自己的
python -m air search "AI agents"                        # 搜话题 → 归纳 + 清单
python -m air distill https://example.com/some-post     # 单个链接 → 蒸馏版
python -m air distill 某本书.epub --insights            # 再加一份洞察版
```

三个形态一句话：

| 形态 | 命令 | 你给什么 | 拿到什么 |
|---|---|---|---|
| **搜索** | `air search "<话题>"` | 一个话题 | 一段**对整批结果的归纳**（300–500 字）+ 前 10 条清单；**不抓正文、不逐条蒸馏** |
| **蒸馏** | `air distill <链接｜文件>` | 一条链接 / 一本书 / 一篇论文 | 完整**蒸馏版** Markdown |
| **洞察** | `air distill … --insights` | 同上 | 再加一份**洞察版**（给 AI 用，每条洞察挂原文依据 / 位置 / 编号） |

`air pipeline`（发现 → 抓取 → 蒸馏）留在原处没删，跑的时候会打一行提示，
告诉它现在拆成了上面三条；旧脚本不用改。

## 快速开始：从 clone 到第一份归档

### 第 1 步：依赖

| 依赖 | 必需 | 用途 | 装法 |
|---|---|---|---|
| Python 3.11+ | 是 | 跑 `air` 和 `everything_distill`；配置文件读 TOML 需要 `tomllib`（3.11 起进标准库） | 系统包管理器 / pyenv / uv |
| `PyYAML` | 是 | 读 `registry.yaml` 与归档 front matter | `pip install pyyaml` |
| `yt-dlp` | 视频路线必需 | YouTube/B 站搜索与字幕 | `brew install yt-dlp`（Linux 用发行版包或 pipx） |
| `ffmpeg` | 视频路线需要 | 音视频转码、音频转写前置 | `brew install ffmpeg` |
| 浏览器桥（内置 Playwright / CDP） | 可选 | 需要登录态的通道（X 搜索、抖音、微博、知乎问题页…） | `pip install playwright && playwright install chromium`；首次用 `air login` 引导 |
| `faster-whisper` | 可选 | 本地语音转写（`local_asr` 通道） | `pip install -r requirements-optional.txt` |
| `SUPADATA_API_KEY` / `GROQ_API_KEY` | 音视频主取料/转写凭据（非可选插件） | 视频字幕/转录与音频转写 | 统一写入 `~/.config/air/config.toml` 的 `[credentials]` 段 |

> **安装方式二选一**：`pip install -e .`（仓库有 `pyproject.toml`，会装出 `air` 命令），或者不装、
> 直接**在仓库根目录**跑 `python -m air ...`——`air/`、`everything_distill/` 就在仓库根目录。
> 只用文本类来源（RSS、网页、arXiv、本地文件）时不装 `yt-dlp` / `ffmpeg` 也能跑。

### 第 2 步：配置蒸馏模型（三个变量，最短两个）

| 变量 | 是什么 | 去哪拿 | 示例（公开占位） |
|---|---|---|---|
| `AIR_DISTILL_MODEL` | 蒸馏要用的模型 id，任何 OpenAI 兼容端点上的模型都行 | 你的模型服务商控制台 | `gpt-4o-mini` |
| `AIR_DISTILL_BASE_URL` | OpenAI 兼容端点地址；不设就是公开的 `https://api.openai.com/v1` | 服务商文档 | `https://api.openai.com/v1` |
| `OPENAI_API_KEY` | 上面那个端点的钥匙。**只从环境变量读，仓库不存、不落盘** | 同上 | `sk-你的钥匙`（占位） |

```bash
# 最短配置：用 OpenAI 官方端点（base_url 有公开默认值，可以不设）
export AIR_DISTILL_MODEL=gpt-4o-mini
export OPENAI_API_KEY=sk-...          # 换成你自己的钥匙，别提交进仓库

# 换服务商时再加一句（示例值，换成你自己那家的 /v1 地址）
export AIR_DISTILL_BASE_URL=https://api.your-provider.example/v1
```

也可以写进**仓库外**的配置文件（`tomllib` 读，Python 3.11+）：

```bash
mkdir -p ~/.config/air
cp examples/config.toml.example ~/.config/air/config.toml   # 改 model / base_url
# 想放别处：export AIR_CONFIG=/path/to/config.toml
```

解析顺序（环境变量优先于配置文件）：

```
模型：AIR_DISTILL_MODEL → $AIR_CONFIG（默认 ~/.config/air/config.toml）的 [distill].model
      → 都没有：NEED_CONFIG（错误文案带上面三个变量名和 README 指引）
网关：AIR_DISTILL_BASE_URL → [distill].base_url → https://api.openai.com/v1
```

- 单次运行想换模型：`--model <id>`（优先级最高）。
- **环回网关（自己起的本地模型服务）免钥匙**：`http://127.0.0.1:*` / `localhost` 这类
  地址不需要真的 key，AIR 会给 `everything_distill` 一个非机密的占位哨兵（走 `AIR_DISTILL_LOCAL_KEY`
  变量，不写进 `OPENAI_API_KEY`、不落盘）。
- 非环回网关缺 `OPENAI_API_KEY` 时报 `NEED_CREDENTIAL`，不会静默兜底。
- AIR **不读** `OPENAI_BASE_URL` / `OPENAI_MODEL`（那两个属于直接跑 `everything_distill`），
  避免你 shell 里别的 export 把管线悄悄改道。

### 第 3 步：跑一条（免登录路线）

```bash
# 形态一：搜索 —— 多平台找 + 对整批结果归纳 + 出清单（不抓正文、不蒸馏）
python -m air search "AI agents"
# 输出：归纳段 + 前 10 条（标题 / 平台 / 链接）+ 落盘路径

# 形态二：蒸馏 —— 单个目标（链接 / 本地文件）：书、论文、txt、pdf、epub、docx…
python -m air distill https://example.com/some-post
# 输出：蒸馏版路径 + 记录路径

# 形态三：洞察 —— 蒸馏时加 --insights，再出一份给 AI 用的洞察版
python -m air distill 某本书.epub --insights
# 输出：蒸馏版路径 + 洞察版路径
```

- `search`：`--top N` 是「展示多少条」，同时是「每个平台要多少条候选」（默认 10）；
  `--sources youtube,rss` 只跑指定平台（默认 `all` = 注册表里所有能按关键词发现
  的平台）；`--no-summary` 跳过归纳只出清单。**没配模型不会报错**，会退化成
  「只出清单 + 一句『未配置模型，未做归纳』」，退出码 0。
- `distill`：`--depth quick|standard|deep`（默认 `standard`）。`quick` 走 ed 的
  fast 采样（长文按章采样，快）；`standard` / `deep` 走完整通读 + 逐章讲述（慢但
  不采样）。`--model X` 覆盖模型；`--run-id` / `--output-dir` 换产物目录。
- `pipeline`：旧入口，行为不变（发现 → 抓取 → 蒸馏），只多一行改写提示。

```bash
# 旧 pipeline 的两种常用跑法（仍然可用）
python -m air pipeline --source youtube --query "AI agents"
# 输出形如：run_id=air-20261202-2326 selected=6 archived=1 errors=0
python -m air pipeline --source rss --query https://hnrss.org/frontpage --top 1
# run_id=air-docs-rss selected=1 archived=1 errors=0
```

- `--top N` 控制归档几篇（默认 1）。YouTube 路线会按排序最多试前六个候选，抓到第一份
  完整字幕就停；每个候选的失败原因都留在 `manifest.json` 的 `candidate_failures`。
- 加 `--json` 直接把完整 manifest 打到 stdout。
- `--run-id my-run` 指定目录名；`--output-dir /path/to/runs` 换产物根目录。

**没装 `yt-dlp`？** YouTube 的搜索和字幕会落回 Invidious 公共实例（HTTP 直连），
能用但慢且实例会挂——所以第 1 步把 `yt-dlp` 标成视频路线必需。

不想碰视频链路，用纯文本来源：

```bash
python -m air pipeline --source rss --query https://hnrss.org/frontpage --top 1
# run_id=air-docs-rss selected=1 archived=1 errors=0
python -m air fetch https://example.com/some-article          # 只抓一篇，不蒸馏
python -m air discover rss --feed https://hnrss.org/frontpage --limit 5 --json
```

## 产物在哪、每个字段什么意思

```txt
runs/<run_id>/
├── manifest.json                 # 这次运行的全量记录（发现/抓取/蒸馏/计数/失败）
└── 01-youtube-<slug>.md          # 一篇归档 = YAML front matter + 蒸馏正文
```

`air search` 的产物（只有清单 + 归纳，没有正文）：

```txt
runs/search-YYYYmmdd-HHMM/
├── search.md                     # 归纳段 + 前 N 条清单 + 边界说明
└── search.json                   # 完整清单（全部候选）+ 归纳 + 平台记录 + 边界说明
```

- `search.json` 里 `summary.status` 是归纳的实况：`ok` / `skipped`（`--no-summary`）/
  `not_configured`（没配模型）/ `failed`（模型调用失败）/ `empty`（一条候选都没发现）。
- `boundary` 是这份产物的边界说明：归纳只基于标题一层、最多看前 40 条、
  没读正文 —— 以及「归纳里出现了候选集之外的链接」这类机器可查的越界提示。
- 候选只做标题级去重与相关性排序；**不抓正文、不逐条蒸馏**。

`air distill` 的产物（单目标）：

```txt
runs/distill-YYYYmmdd-HHMM/
├── <名>-蒸馏版.md                # 默认产物：YAML front matter + 蒸馏正文
├── <名>-洞察版.md                # 只在 --insights 时出现：给 AI 用，挂依据
└── manifest.json                 # 目标 / 模型 / 深度 / 产物路径 / 溯源字段
```

- `<名>` 取自目标标题（本地文件用文件名去掉扩展名；网页用标题）。
- 洞察版由 ed 的 `--deep` 渲染：每条洞察带编号引用 `[#1]`，文末「依据」一节给出
  块号（位置）与原文引文 —— 那些引文是程序回原文逐字核对过的。
- 蒸馏版的 front matter 与 pipeline 归档同一套 18 个溯源字段（`source: distill`、
  `fetch_channel: ed_ingest`（本地文件）/ 实际抓取通道（链接）、`title_source:
  target_title` 等）。

归档文件名是 `NN-<source>-<标题 slug>.md`。front matter 固定带 18 个溯源字段：

| 字段 | 含义 |
|---|---|
| `run_id` | 本次运行 id（`--run-id` 指定，默认 `air-YYYYMMDD-HHMM`） |
| `query` | 本次的关键词或 URL |
| `source` | 管线入口（`youtube` / `rss` / `bilibili` / `x` / …） |
| `discovered_channel` | 发现用的通道 id（`registry.yaml` 里的，如 `ytdlp_search`） |
| `fetch_channel` | **真正抓到正文**的通道 id（如 `invidious_subtitle`） |
| `url` | 这篇归档对应的原始链接 |
| `fetched_at` | 抓取完成时间（UTC ISO-8601） |
| `distill_model` | 本次实际使用的蒸馏模型 id（来自你的配置） |
| `distilled_at` | 蒸馏完成时间（UTC ISO-8601） |
| `distill_depth` | 蒸馏深度：`quick`（`ed --fast`，采样）或 `full` |
| `distill_sampled` | 是否属于采样模式：为 `true` 时产物可能只覆盖长文首尾，正文头部会带一句可读提示 |
| `complete` | **抓取**是否完整；它不描述蒸馏覆盖度 |
| `pipeline_version` | 归档格式版本（当前 `1.0`） |
| `content_chars` | 抓到的正文字符数 |
| `distill_input_chars` | 实际喂给模型的字符数（分块蒸馏时是各块之和） |
| `truncated_for_distill` | 正文超过 8 块上限、尾部被丢弃时为 `true` |
| `title_source` | 标题来源：`candidate_title`（AIR 用候选题名替换了 `everything_distill` 的占位标题）/ `ed_generated`（`everything_distill` 自己生成，AIR 没动） |
| `title_patched` | AIR 是否改写过首行标题（`true` 表示首行被换成候选标题） |

条件字段（只在真的发生时出现，不补默认值）：

| 字段 | 何时出现 |
|---|---|
| `text_source` | 抓取侧能区分正文来源时（如微博 `detail_response` / `dom` / `http_fallback`） |
| `distill_chunks` / `distill_chunk_chars` | 正文超过阈值、真的分块蒸馏时（块数 / 每块字数） |
| `x_thread_chain_ok` / `x_thread_uncompleted_longform` / `x_thread_tco_remaining` | X 串文通道：自回复链是否连续、没补全的长文数、没展开的 t.co 链接数（未知写 `null`，不写 0） |
| `x_thread_content_missing` / `x_thread_page_has_content` | X 串文通道的两个布尔诊断：长文正文是否缺（`true` 时正文只有「标题 + 预览 + 一句说明」）；起始帖状态页里是否真的有正文数据（`false` 表示页面是登录引导壳/空框架，跟 `x_thread_chain_ok` 一起看；普通短帖本来就没有长文正文，也是 `false`）。回落镜像链时为 `null` |

`manifest.json` 主要字段：

| 字段 | 含义 |
|---|---|
| `selected` / `selected_candidates[]` | 过质检并按相关性排序后的候选（含 `fetchability`） |
| `archived[]` | 真正写出的归档文件名 |
| `fetches[]` | 每个被尝试抓取的候选：通道、是否完整、正文长度 |
| `candidate_failures[]` | 失败候选：错误类、以及每条通道尝试的错误类与原文 |
| `errors[]` | 运行级错误（发现阶段就挂时只有这一项） |
| `quality_dropped` | 质检丢弃计数（按原因分桶） |
| `counters` | 发现动作/抓取通道尝试/`everything_distill` 子进程的次数，以及 `http_requests`（本进程 urllib 请求总量与按 host 计数，见 `http_requests_scope`） |
| `discovered_channel` | 发现通道 id |
| `discover_diagnostics` | 发现侧诊断（目前是 X 话题搜索的翻页情况：`pages_requested` / `pages_captured` / `cursor_followed` / `end_of_results` / `rows`） |

## 通道矩阵（诚实版）

列含义：**需要登录？** = 免登录 / 需要浏览器登录态 / 需要 API key；**依赖** = 纯 HTTP /
浏览器桥 / yt-dlp / 本地程序；**现状** = 可用 / 未登录报 `NEED_CREDENTIAL` / 骨架未真验。

| 动作 / 通道 | 平台 | 需要登录？ | 依赖 | 现状 |
|---|---|---|---|---|
| `search_youtube` / `ytdlp_search` | YouTube | 免登录 | yt-dlp | 可用（本次文档批真跑：`discovered_channel=ytdlp_search`） |
| `search_youtube` / `invidious_search` | YouTube | 免登录 | 纯 HTTP（公共 Invidious 实例） | 可用（兜底；实例会挂） |
| `search_bilibili` / `bilibili_search` | B 站 | 免登录（游客 cookie 自取） | 纯 HTTP | 可用 |
| `search_github` / `github_rest` | GitHub | 免登录（`GITHUB_TOKEN` 仅声明、可提额，不配也能跑） | 纯 HTTP | 可用（匿名配额 10 次/分） |
| `search_weibo` / `weibo_guest` | 微博 | 免登录（移动端游客态） | 浏览器桥 | 可用（拦截优先、DOM 兜底） |
| `search_xhs` / `xhs_browser` | 小红书 | 需要浏览器登录态 | 浏览器桥 | 可用（2026-12-03 登录态实测：5 条笔记）；未登录报 `NEED_CREDENTIAL` |
| `search_douyin` / `douyin_ego` | 抖音 | 需要浏览器登录态 | 浏览器桥 | 可用（主路，拦截页面自发搜索响应） |
| `search_douyin` / `douyin_browser` | 抖音 | 需要浏览器登录态 | 浏览器桥 | 可用（兜底，渲染后 DOM） |
| `search_x_timeline` / `x_timeline_browser` | X 订阅源时间线 | 需要浏览器登录态 | 浏览器桥 | 可用（需登录） |
| `search_x_topic` / `x_topic_ego` | X 话题搜索 | 需要浏览器登录态 | 浏览器桥 | 可用（实测 2 页 40 条；翻页靠滚动触发） |
| `search_zhihu` / `zhihu_search` | 知乎搜索 | 需要浏览器登录态 | 浏览器桥（`AIR_BROWSER_CMD_ZHIHU_SEARCH`） | 已真验（2026-12-02：查询「人工智能」返回 **17 条**）；前提是「已登录 + 配了桥」；没配桥直接报 `NEED_CONFIG`（点名变量），不会假装没登录；配了桥但没登录返回 `NEED_CREDENTIAL` |
| `search_xueqiu` / `xueqiu_search` | 雪球搜索 | 需要浏览器登录态 | 浏览器桥（`AIR_BROWSER_CMD_XUEQIU_SEARCH`） | 已真验（2026-12-02：查询「人工智能」返回 **19 条**，含 `/S/BK0559` 这类标的落点）；同上两个前提；没配桥 → `NEED_CONFIG`，配了桥没登录 → `NEED_CREDENTIAL` |
| `search_reddit` / `reddit_search` | Reddit 搜索 | 需要浏览器登录态 | 浏览器桥（`AIR_BROWSER_CMD_REDDIT_SEARCH`） | 已真验（2026-12-02：查询「artificial intelligence」返回 **8 条**）；同上两个前提；没配桥 → `NEED_CONFIG`，配了桥没登录 → `NEED_CREDENTIAL` |
| `fetch_feed` / `rss_http` | RSS / Atom | 免登录 | 纯 HTTP | 可用 |
| `read_web` / `generic_http` | 任意网页 | 免登录 | 纯 HTTP | 可用（正文按文本密度抽取） |
| `fetch_subtitle` / `ytdlp_subtitle` | 视频字幕 | 免登录 | yt-dlp | 可用（YouTube 有时要求登录态 → 报 `UPSTREAM_BROKEN` 并落下一通道） |
| `fetch_subtitle` / `invidious_subtitle` | 视频字幕 | 免登录 | 纯 HTTP（公共实例） | 可用（本次文档批真跑：`fetch_channel=invidious_subtitle`，36233 字） |
| `transcribe_video` / `supadata_transcript` | 视频转写 | 需要 API key（`SUPADATA_API_KEY`） | 纯 HTTP | 可用（免费 100 积分/月） |
| `transcribe_video` / `groq_asr` | 音频转写 | 需要 API key（`GROQ_API_KEY`） | 纯 HTTP | 可用（免费 2000 请求/天） |
| `transcribe_video` / `local_asr` | 本地转写 | 免登录 | 本地 `faster-whisper` | 装可选依赖才可用，否则报 `missing_tool` |
| `transcribe_video` / `invidious_audio` | 音频 | 免登录 | 纯 HTTP（公共实例） | 可用（最慢的兜底） |
| `fetch_x_post` / `x_thread` | X 单帖/串文 | 免登录 | 纯 HTTP（syndication + 状态页） | 可用（主力，长文补全） |
| `fetch_x_post` / `x_thread` · **X Article 全文** | X 长文 | 免登录（正文在承载它的推文 `/status/` 页里） | 纯 HTTP | 可用（2026-12-03 实测：11,674 字全文、5 个 `##` 小节）；**Article 短链 `x.com/i/article/<id>` 定位不到承载推文** → 0 请求报 `UPSTREAM_BROKEN: article_url_without_carrying_post`，不是 `INPUT_ERROR` |
| `fetch_x_post` / `x_fxtwitter` | X 单帖 | 免登录 | 纯 HTTP（第三方镜像） | 可用（镜像，可能失效） |
| `fetch_x_post` / `x_vxtwitter` | X 单帖 | 免登录 | 纯 HTTP（第三方镜像） | 可用（镜像，可能失效） |
| `fetch_x_post` / `x_syndication` | X 单帖 | 免登录 | 纯 HTTP | 可用 |
| `fetch_x_post` / `x_browser` | X 单帖 | 免登录 | 浏览器桥（`AIR_BROWSER_CMD`） | 需自备桥；未配置报 `NEED_CONFIG`（点名变量） |
| `check_x_credential` / `x_credential_probe` | X 凭据 | 需要已存凭据（`air cred` 写进钥匙串的 X cookie） | 纯 HTTP | 只有探针、不做发现；只有 `air doctor --probe-credentials` 才真的发请求 |
| `fetch_zhihu` / `zhihu_guest` | 知乎问题页 | 免登录（游客态） | 浏览器桥 | 可用（标题 + 描述 + 首屏回答；`vote` 等字段可能为 `null`） |
| `fetch_weibo` / `weibo_detail` | 微博单条 | 免登录（游客态） | 浏览器桥 | 可用（补长文全文） |
| `fetch_weibo` / `weibo_http` | 微博单条 | 免登录 | 纯 HTTP | 兜底，通常只拿到壳文本 |
| `fetch_douyin_detail` / `douyin_detail` | 抖音详情 | 需要浏览器登录态 | 浏览器桥 | 可用（正文是描述文案；要口播正文需开 `transcribe`） |
| `fetch_v2ex` / `v2ex_direct` | V2EX | 免登录 | 纯 HTTP（官方 API） | 可用（主路） |
| `fetch_v2ex` / `v2ex_proxy` | V2EX | 免登录 | 纯 HTTP（`r.jina.ai` 代理） | 兜底（直连被挑战/限流时自动落回） |
| `fetch_podcast` / `xiaoyuzhou_http` | 小宇宙单集/播客页 | 免登录 | 纯 HTTP（SSR `__NEXT_DATA__`） | 可用（单集详情 + 首屏列表）；**分页不支持（需登录）**（见下） |
| `search_linkedin` / `linkedin_jobs_http` | LinkedIn 职位搜索 | 免登录（匿名 HTTP） | 纯 HTTP | 可用（2026-12-04 实测：`python` 返回 60 个职位卡）；匿名限流约 10 秒 1 次，通道已限速 + 429 退避重试；被送 `/authwall` 报 `NEED_CREDENTIAL` |
| `fetch_linkedin_job` / `linkedin_job_http` | LinkedIn 职位详情 | 免登录（匿名 HTTP） | 纯 HTTP | 可用（2026-12-04 实测：职位正文 5224 字符） |
| `search_facebook` / `facebook_search_browser` | Facebook 公开目录搜索 | 免登录（游客态） | 浏览器桥（`AIR_BROWSER_CMD_FACEBOOK_SEARCH`） | 可用（2026-12-04 实测：`python developer` 返回 5 个公开用户/主页）；**只搜人和主页，帖子搜索要登录 → 记 `upstream_broken`** |
| `fetch_facebook_page` / `facebook_page_browser` | Facebook 公开主页 | 免登录（游客态） | 浏览器桥（`AIR_BROWSER_CMD_FACEBOOK_PAGE`） | 可用（2026-12-04 实测：主页正文 800 字符）；单条帖子永久链接对游客不可见 → `NEED_CREDENTIAL` |
| `fetch_instagram_page` / `instagram_page_browser` | Instagram 公开帖子/主页 | 免登录（游客态） | 浏览器桥（`AIR_BROWSER_CMD_INSTAGRAM_PAGE`） | 可用（2026-12-04 实测：帖子正文 889 字符 + `og:description` 点赞/评论数）；**搜索没有公开入口（tag 页 / topsearch 全 404）→ 不注册 `search_instagram`** |
| `search_boss` / `boss_search_browser` | BOSS 直聘搜索 | **需要浏览器登录态**（游客 302 到 `/web/user/`，搜索接口无会话只回 `code:37`） | 浏览器桥（`AIR_BROWSER_CMD_BOSS_SEARCH`） | 可用（2026-12-04 登录态实测：3 条候选，薪资为真实 `salaryDesc`）；未登录报 `NEED_CREDENTIAL` |
| `fetch_boss_job` / `boss_job_browser` | BOSS 直聘职位详情 | **需要浏览器登录态** | 浏览器桥（`AIR_BROWSER_CMD_BOSS_JOB`） | 可用（2026-12-04 登录态实测：职位名/公司/薪资/地点/正文齐全）；被重定向出 `/job_detail/` 时报 `job_page_not_found`，不吐首页卡片字段 |

### 登录态搜索通道（知乎 / 雪球 / Reddit）的使用前提

这三条通道要**两个条件同时满足**才跑得通，缺一个就失败：

1. **浏览器里已登录对应站点**（登录态由浏览器自己带上，AIR 不读 cookie）；
2. **配了桥命令**：

```bash
export AIR_BROWSER_CMD_ZHIHU_SEARCH="bash $(pwd)/examples/browser_bridge/account_search.sh"
export AIR_BROWSER_CMD_XUEQIU_SEARCH="bash $(pwd)/examples/browser_bridge/account_search.sh"
export AIR_BROWSER_CMD_REDDIT_SEARCH="bash $(pwd)/examples/browser_bridge/account_search.sh"
```

真验记录（2026-12-02，本机已登录 + 桥已配）：知乎「人工智能」17 条、雪球「人工智能」19 条、
Reddit「artificial intelligence」8 条，都是真实结果而不是空壳。

**已修复（2026-12-03）**：以前桥命令**没配**时 `air/discover/account_search.py::_resolve_command`
返回 `None`，调用方一律报 `NEED_CREDENTIAL` +「请先在 Ego Lite 里登录」——「已登录但没配桥」
的人会看到一条误导性的“请登录”。现在**没配桥和没登录是两回事**：

| 情况 | 现在报什么 | 真实原因 |
|---|---|---|
| 没配 `AIR_BROWSER_CMD_*`（含显式配成空值） | `NEED_CONFIG` + 点名该设的变量（+ 示例脚本、`examples/browser_bridge/README.md`、`AIR_BRIDGE_CMD` / `AIR_BRIDGE_BIN`） | **没配桥命令** |
| 配了桥，页面是登录墙 / 桥报 `authenticated: false` | `NEED_CREDENTIAL` +「请先登录…」+ 登录地址 | 确实没登录 |
| 配了桥，可执行文件不存在 / 跑不起来 | `UPSTREAM_BROKEN`（`browser_driver_unavailable`） | 桥本身坏了 |

同一套分类也适用于共享桥 `AIR_BROWSER_CMD`（`air/fetch/browser.py`，含 `AIR_BROWSER_CMD_DOUYIN_DETAIL`
这类通道专用变体）：没配 → `NEED_CONFIG` + 变量名，配了跑不起来 → `UPSTREAM_BROKEN`。

**未实现 / 仅调研笔记**（不在 `registry.yaml` 里，不要当成可用通道）：

| 平台 | 状态 |
|---|---|
| 小宇宙搜索 | 未实现（网页无 `/search` 路由，实测无该接口） |
| 小宇宙列表翻页 | **分页不支持（需登录）**：匿名分页接口 `POST api.xiaoyuzhoufm.com/v1/episode/list` 实测 HTTP 401，页面 SSR 既不带 `cursor`/`loadMoreKey` 也不认 `?page=N`（2026-12-03 分页探针，3 次出站）。要翻页只能用户自带 access token，本仓不实现，也不假装能翻：请求第 2 页会**在发请求之前**被拒绝为 `INPUT_ERROR: pagination_unsupported`（0 出站）；首屏差额由 `episodes_missing` / `episodes_truncated` 如实标注 |
| BOSS 直聘 | **需要登录态**：详情页与搜索页游客态一律 302 到 `/web/user/`，搜索接口无会话只回 `code:37`（2026-12-04 实测）→ 已注册 `search_boss` / `fetch_boss_job`，探针 `browser_login`，未登录报 `NEED_CREDENTIAL`；登录后两条均已端到端实测取数 |
| Instagram 搜索 | **没有公开入口**：`/explore/tags/<tag>/` 对游客 `net::ERR_HTTP_RESPONSE_CODE_FAILURE`（纯 HTTP 只有 615 KB JS 壳），`/web/search/topsearch/` 与 `/api/v1/web/search/topsearch/` 均 HTTP 404（2026-12-04）→ 只注册读取通道 |
| Facebook 帖子搜索 | **需要登录**：`/search/top?q=` 游客态 `Not Found`，`/xxx/posts/<id>` 报「内容暂时无法显示」→ 只注册公开目录搜索 |

> 「需要登录？」一栏只有三种取值（免登录 / 需要浏览器登录态 / 需要 API key），唯一的例外是凭据探针那一行（它需要的是已存的钥匙串记录）。
> 现状一栏的依据是各批真跑记录与注册表里的实测备注（README 后半的「实现细节」逐条写了
> 证据）；文档不承诺「今天还一样」——平台改版后请以 `air doctor` 和实际运行为准。

## 常用 CLI

三个产品形态（用法细节见上面的「第 3 步」）：

| 命令 | 干什么 | 产物 |
|---|---|---|
| `python -m air search "<话题>" [--sources all] [--top 10] [--no-summary]` | 多平台搜 → **对整批结果归纳** → 出清单（不抓正文、不逐条蒸馏） | `search.md`（归纳 + 前 N 条）+ `search.json`（完整清单 + 归纳 + 边界说明） |
| `python -m air distill <链接｜文件> [--depth quick\|standard\|deep] [--model X]` | 单目标完整蒸馏（链接走抓取面；文件走 ed ingest：epub/pdf/docx/html/txt/md/srt/vtt/逐字稿 json） | `<名>-蒸馏版.md` + `manifest.json` |
| `python -m air distill … --insights` | 同上，再出一份给 AI 用的洞察版（挂原文依据 / 位置 / 编号） | 上面两份 + `<名>-洞察版.md` |

辅助命令：

| 命令 | 干什么 |
|---|---|
| `python -m air pipeline --source <src> ...` | 旧入口（发现 → 质检 → 抓取 → 蒸馏 → 归档），行为不变，带一行改写提示 |
| `python -m air discover <platform> --query ...` | 只发现单平台，不抓不蒸（输出候选 + 质检丢弃统计） |
| `python -m air fetch <url>` | 只抓一篇正文（`--json` 出结构化字段，`--max-pages N` 要列表翻页；小宇宙 N>1 会明确拒绝） |
| `python -m air doctor` | 跑注册表里的探针，看每条通道的前置条件与熔断状态（默认不发凭据） |
| `python -m air cred ls / status / delete / purge` | 管 macOS 钥匙串里的账号记录（只用服务名，不打印值） |
| `python -m air login <平台\|URL>` | 首次引导：AIR 专属浏览器 profile / 接管你已登录的浏览器 / 说明为什么默认不读 cookie |

`air doctor` 的细节、熔断规则、`AIR_REGISTRY_PATH` / `AIR_HEALTH_PATH` 覆盖见「实现细节」
一节的注册表与熔断。错误一律归到 8 个稳定类（`NEED_CONFIG` / `NEED_CREDENTIAL` / `PLATFORM_BLOCKED` /
`EMPTY_RESULT` / `UPSTREAM_BROKEN` / `INPUT_ERROR` / `TIMEOUT` / `RATE_LIMITED`），映射表见
「错误分类」一节。

## 浏览器桥：登录态通道怎么接

需要登录态的通道（X 搜索、抖音、微博、知乎问题页…）不自带浏览器，而是调用一个桥。
桥有**两层**，别混：

| 层 | 变量 | 契约 | 谁在用 |
|---|---|---|---|
| 通道驱动 | `AIR_BROWSER_CMD` / `AIR_BROWSER_CMD_<X>` | 接收 URL 作为最后一个参数，stdout 输出一行 JSON | `fetch_x_post` 兜底、各 `*.sh` 桥脚本 |
| 桥运行时 | `AIR_BRIDGE_CMD` / `AIR_BRIDGE_BIN` | **stdin 收一段 JS**，stdout 输出单行 `__AIR_JSON__{...}`，失败非零退出 | `examples/browser_bridge/*.sh` 内部 |

协议三句话：**stdin 收 JS、stdout 出一行 JSON、失败就用非零退出码并在 stderr 说人话**。
完整契约、两个变量的示例、以及「为什么 URL 不能拼进 JS 源码」见
[`examples/browser_bridge/README.md`](../examples/browser_bridge/README.md)。

**开箱两种模式**（不用自己写桥，也不要求 Ego Lite）：

| 模式 | 登录态从哪来 | 装什么 |
|---|---|---|
| `playwright`（默认） | AIR 专属 profile（`~/.air/browser-profiles/<平台>`，每平台一个，互不覆盖），登录一次长期复用，不影响日常浏览器 | `pip install playwright && playwright install chromium` |
| `cdp` | 接管你自己已登录的浏览器（`--remote-debugging-port=9222`） | 同上（CDP 也由 Playwright 驱动） |

```bash
python -m air login zhihu                        # 1 专属浏览器 / 2 接管已登录 / 3 为什么不做 cookie 导入
export AIR_BRIDGE_CMD="$(python -m air.bridge command)"   # 按三级优先算出来的桥命令
```

**`air login` 分两种模式**（按平台有没有登录检测判据）：X / 小红书 / 抖音有自动判据，
已登录直接返回、未登录才开有头窗口每 2 秒测一次；知乎 / 雪球 / Reddit / 微博 / B 站 /
GitHub 走「打开登录页 + 等你自己确认」（不自动判断）。登录要求、判据、失效处理的完整
18 平台表见 [`docs/channel-status.md`](../docs/channel-status.md) 的「阶段 D」。

解析顺序：`AIR_BRIDGE_CMD` / `AIR_BRIDGE_BIN` → `~/.config/air/config.toml` 的 `[browser]`
（`mode` / `profile` / `cdp_url` / `channel`）→ 默认 `playwright`。配置模板见
`examples/config.toml.example`；两种模式的实测、边界与安全说明见
[`examples/browser_bridge/README.md`](../examples/browser_bridge/README.md) 的「用 AIR 自带适配器」。
没装 Playwright 时报 `NEED_CONFIG`，文案就是能照做的安装命令——不会是 traceback。

**默认不需要任何外部桥**：`examples/browser_bridge/*.sh` 的默认实现就是这个内置适配器
（`python3 -m air.bridge run`，仓库里直接可用）；想换成别的实现（包括第三方 CLI）时，
用 `AIR_BRIDGE_CMD`（整条命令）或 `AIR_BRIDGE_BIN`（只换可执行名）指过来即可。

## 实现细节与逐通道记录

下面按通道记录实现口径、错误映射与实测边界。日期与「某批」字样都是当时的开发记录。

### 错误分类（8 个稳定类）

AIR exposes exactly eight stable error classes:

| Existing reason code | AIR class |
|---|---|
| 缺蒸馏模型/网关配置（`air/config.py` 直接抛，文案自带修复指引） | `NEED_CONFIG` |
| 没配浏览器桥（`AIR_BROWSER_CMD*`，`air/discover/account_search.py` / `air/fetch/browser.py` 直接抛，文案点名变量） | `NEED_CONFIG` |
| `missing_key`, `no_api_key`, `needs_login` | `NEED_CREDENTIAL` |
| `ip_blocked`, `platform_changed`, `geo_blocked`, `paywalled` | `PLATFORM_BLOCKED` |
| `no_content`, `no_subs_no_audio` | `EMPTY_RESULT` |
| `bad_json`, `asr_failed`, `network` | `UPSTREAM_BROKEN` |
| `unsupported`, `missing_tool` | `INPUT_ERROR` |
| `pagination_unsupported`（detail 前缀，当前只有小宇宙翻页：分页需要登录） | `INPUT_ERROR` |
| timeout exceptions (`TimeoutError`, `socket.timeout`) | `TIMEOUT` |
| rate-limit reason (`rate_limited`) | `RATE_LIMITED` |

Unknown reason strings are classified as `UPSTREAM_BROKEN`; their original value is retained in the detail text. Exception classification also treats `json.JSONDecodeError` as `UPSTREAM_BROKEN` and `ValueError` as `INPUT_ERROR`.

### 凭据存储（macOS 钥匙串）

Credential records are stored as one JSON value in the macOS Keychain under `air.cred.<platform>[.<label>]`. `python -m air cred ls` lists service names and capture timestamps only; `status`, `delete`, and `purge` operate on exact AIR service names.

To add a record locally, copy the complete validated JSON record to the clipboard yourself, then pass it directly to `security`. This keeps the value out of shell history and avoids a plaintext temporary file:

```bash
security add-generic-password -U -s air.cred.x -a air -w "$(pbpaste)"
```

The Keychain protects against plaintext-at-rest exposure and other OS users; it does not protect against other processes running as the same user.

### 注册表、健康状态与熔断

`registry.yaml` is the ordered source of actions and channels. `AIR_REGISTRY_PATH` may point to a temporary or alternate registry. Channel health is stored outside the repository: `AIR_HEALTH_PATH` overrides the platform default (`~/Library/Caches/air/health.json` on macOS and `~/.cache/air/health.json` elsewhere). Two failures within 24 hours open a six-hour cooldown; a success resets consecutive failures and closes the cooldown.

Run the registered checks, or limit probing to one action and channel:

```bash
python -m air doctor [--json] [--action ACTION_ID] [--timeout 10]
python -m air doctor --action fetch_x_post --channel x_browser --json
```

**`air doctor` sends no credentials by default.** The one probe that would (`x_credential_probe`) is opt-in: it sends the stored cookie set to `https://api.x.com/1.1/account/settings.json` (with the CSRF header when available) only when you pass `--probe-credentials`; without it the row is reported as `skipped` with that instruction in its detail. Channels without a registered probe are reported as `no_probe` once their prerequisites are satisfied.

### X 通道（钥匙串 GraphQL 直连已退役）

The keychain-cookie GraphQL direct-connect channel was retired: the spike measured
the stored cookie as 401/403-expired upstream, so that route could only ever
fail. It is gone from `registry.yaml` and from `air/discover/x_timeline.py`.

What remains for X:

| Action | Channel | What it does |
|---|---|---|
| `fetch_x_post` | `x_thread` | 单帖 URL → 整条作者串文 + 长文补全（免登录 syndication + 状态页，见下节） |
| `search_x_topic` | `x_topic_ego` | keyword/topic search — navigation + CDP interception of the page's own `SearchTimeline` response |
| `search_x_timeline` | `x_timeline_browser` | subscription-source account timeline — the DOM bridge |
| `check_x_credential` | `x_credential_probe` | probe only: reports whether the stored keychain X cookie is still alive |

The **credential layer is untouched** by that retirement: `air cred` and the
macOS Keychain backend still store, list, and delete records, so another
channel can adopt `air.cred.x` later without re-plumbing credentials. The
`x_auth_probe` probe stays too — it judges the *whole* stored cookie set and
distinguishes missing / rejected(403) / expired(401), which is exactly the
signal an operator needs before wiring a credential into a new channel. It now
lives on the probe-only `check_x_credential` action, so `air doctor
--probe-credentials` still answers "is that cookie still usable?" without the
retired channel being reachable — and without sending the cookie anywhere by
default.

The parts of `air/discover/x_timeline.py` that other channels share — the
keyed rate limiter and the GraphQL operation-id resolution — are kept;
`air/discover/x_topic.py` imports both from there.

### 管线细节（选择、分块蒸馏、计数）

Run discovery through provenance-aware archive with a single selected candidate:

```bash
python -m air pipeline --source youtube --query "AI 智能体" --top 1 --json
python -m air pipeline --source rss --query https://hnrss.org/frontpage --top 1 --json
python -m air pipeline --source bilibili --query "AI智能体" --top 1 --json
python -m air pipeline --source x --url https://x.com/user/status/123 --top 1 --json
```

The pipeline reuses the discovery modules and registered fetch chains, then invokes the existing `everything_distill` CLI and writes one Markdown file per distilled item plus `manifest.json` under `runs/`. Input over 60,000 characters is **chunk-distilled, not truncated**: the body is split on paragraph boundaries into chunks of at most 60,000 characters, each chunk goes through `everything_distill`, and the results are merged back in original order with per-chunk section headers. Provenance records `distill_chunks` and `distill_chunk_chars`; `distill_input_chars` is the real fed length and `truncated_for_distill` stays `false` unless the text exceeded the 8-chunk cap (then the dropped tail is reported honestly). For Douyin, when the fetcher supplies `text_source`, both the archive front matter and `manifest.fetches[]` retain it. It identifies the input to distillation, not the form of the archived body. Archive front matter records `content_chars`, `distill_input_chars`, and `truncated_for_distill`; `complete` describes fetch completeness only, not distillation coverage. The distillation runner reaches the gateway directly. A **loopback** gateway (one you configure yourself, e.g. a local model server) needs no API key at all: `everything_distill` still insists on a non-empty key, so AIR hands it a non-secret sentinel through its own variable (`AIR_DISTILL_LOCAL_KEY`, never persisted) instead of pretending `OPENAI_API_KEY` is required. Any **non-loopback** gateway — including the default public endpoint — still requires `OPENAI_API_KEY` in the process environment and fails with `NEED_CREDENTIAL` when it is absent; its value is never stored. The browser fallback uses `AIR_BROWSER_CMD` as described above.

**There is no built-in distillation model.** The repository ships nothing machine-specific, so the model is resolved when a run actually distils: `AIR_DISTILL_MODEL` → `[distill].model` in the config file at `$AIR_CONFIG` (default `~/.config/air/config.toml`, always outside the repository) → otherwise a `NEED_CONFIG` error whose text names the three variables and points at this README's configuration section. The gateway follows the same order: `AIR_DISTILL_BASE_URL` → `[distill].base_url` → the public `https://api.openai.com/v1`; no loopback or vendor address is ever assumed. `examples/config.toml.example` is the placeholder template (no real key, no private endpoint) — copy it outside the repository, edit, and point `AIR_CONFIG` at it if you keep it elsewhere. A run that only discovers (`--source all`) needs no model at all. An explicit `--model` wins for that run. **AIR reads neither `OPENAI_BASE_URL` nor `OPENAI_MODEL`** — those belong to running `everything_distill` directly; the pipeline decides its own gateway and model so an unrelated shell export cannot silently redirect it. Credentials never live in this repository.

Archives of sampled distillation carry a readable header note. For long inputs (over 2,000 characters, where `everything_distill` switches to its head/tail block sampling) the note says the artifact covers only the head and tail; shorter inputs are summarized whole and the note says so instead of claiming a truncation that did not happen.

Selection deduplicates canonical URLs, then sorts descending by title keyword-hit count, fetchability, interaction metric, and publication freshness, preserving discovery order for exact ties. For interaction, only `view_count`, `play`, `likes`, `like`, `comments`, `comment`, and `favorites` contribute (maximum numeric value). Other collected counters do not affect this ordering. `--top N` is applied after sorting. The YouTube pipeline walks up to the first six ranked candidates and stops at the first complete subtitle; each failed candidate and registered channel attempt is retained in `manifest.json`.

**`published_at` is one format everywhere:** UTC ISO-8601 with a `Z` suffix, microseconds trimmed (`.525000` → `.525`, whole seconds carry no fraction). A source value without a timezone is read as UTC — GitHub's API, yt-dlp's `upload_date`, xiaoyuzhou's `pubDate` and the weibo guest bridge all hand out UTC, so local time would shift dates by the machine's offset. A date that parses under no known format becomes `null` instead of leaking the raw string, because selection and the watch watermark compare `published_at` as a timestamp.

**Fetchability is a registry signal, not a hardcoded guess.** `registry.yaml` carries a `platform_fetch` section that says, per platform, whether a usable fetch channel exists (`fetchable`), which channel it is, and the measured evidence behind the flag. `select_candidates` reads it and orders candidates whose platform cannot produce body text (for example a JavaScript-rendered detail page) **behind** the fetchable ones *inside the same relevance tier* (same title keyword-hit count). Relevance stays the first key, so a strictly more relevant unfetchable candidate still outranks a less relevant fetchable one. Platforms absent from the section are `unknown` (never measured, never demoted). This is an approved behaviour change: a mixed-pool `top-N` selection no longer spends its slots on candidates that cannot be distilled. Every candidate carries the resolved value in `Candidate.fetchability`, and `--source all` writes it into the manifest as `selected_candidates[].fetchability`.

Each manifest also records observable `counters` for discovery actions, registered fetch-channel attempts, and `everything_distill` subprocesses. Those are action-level counts. **On top of them, `counters.http_requests` counts raw HTTP requests**: `{"total": n, "by_host": {...}}`, taken as a delta of every urllib request this process actually issued — `http_json` plus each channel that calls `urllib.request.urlopen` directly (rss / youtube-invidious / bilibili / x_thread / x_post / weibo-http / generic `read_web`). What it does **not** count is written next to it in `counters.http_requests_scope` and stays honest: requests the page fires inside the browser bridge (they happen in the bridge process), and requests made inside yt-dlp / ffmpeg / `everything_distill` subprocesses — Python cannot see those, so they are never guessed at.

### 发现（discover）细节

```bash
python -m air discover youtube --query "AI 智能体" --limit 5 --json
python -m air discover rss --feed https://hnrss.org/frontpage --limit 5 --json
python -m air discover rss --source hn --watch --json
python -m air discover bilibili --query "AI智能体" --limit 5 --json
python -m air discover youtube --query "AI agents 2026" --limit 2 --with-dates --json
```

Discovery output uses the `Candidate` model and applies URL/field/deduplication quality gates. Watch watermarks are stored at `~/.cache/air/watermarks.json` or the path in `AIR_WATERMARKS_PATH`. A watermark file that is not valid JSON stops the run with `INPUT_ERROR` naming the file and the parse position; the file is left untouched (repair it by hand, or move it aside so the next run recreates an empty one) — it is never silently reset, because a reset re-delivers every historical item as new.

`Candidate.published_at` may be null. YouTube's flat search results commonly omit upload dates, so the default YouTube discovery does not make extra detail requests. Pass `--with-dates` to run `yt-dlp` detail parsing for the final candidates (up to five); an unavailable date leaves the candidate in the output with a warning.

一期不实现 X 订阅源增量，推迟到二期凭据层（需要登录态）；一期保留单帖镜像链。Registry 不注册 X 搜索或订阅占位。

### X 单帖的浏览器兜底（fetch_x_post）

`fetch_x_post` runs, in order: `x_thread` → `x_fxtwitter` → `x_vxtwitter` →
`x_syndication` → the configured browser bridge. Each channel's failure is
recorded in the health store, and two failures within 24 hours open the usual
six-hour cooldown, so a failing `x_thread` falls through to the mirrors and is
skipped while cooling.

`x_thread` is the thread/long-form channel (`air/fetch/x_thread.py`, ported
from [nyanshiba/muse-tan](https://github.com/nyanshiba/muse-tan)'s
`x_thread.py`, MIT). It needs no account, cookie or API key: it reads post
bodies from `cdn.syndication.twimg.com/tweet-result` and uses the
unauthenticated `x.com/<author>/status/<id>` page only as an ID index and as
the source of long-form text. It:

- walks up `in_reply_to_status_id_str` to the thread root, then down along the
  author's self-reply chain, verifying every candidate ID through syndication —
  only the author's own replies join the body; other people's replies get their
  own section, marked as a floor (an unauthenticated page only exposes some);
- follows nested quotes once per ID, records missing quotes, and separates replies. Use
  `--no-x-replies` with fetch, distill or pipeline to omit the replies section
  and the extra reply pass. Self-reply verification still checks public candidate IDs.
  Run `air doctor --fragile` for both public X probes (exit 1 on a failure or cooldown).
- recovers note-tweet full text from structured data or the page and expands t.co
  links; rebuilds Article bodies block by block from `content_state` (every
  `header*` block renders as `##` — muse-tan's rule, no finer levels; a single
  code block lands at the last embedded-media position, several are appended in
  order).

> **X Article 长文：走承载它的推文 `/status/` 页，免登录能拿全文 —— 2026-12-03 实测。**
> `x.com/i/article/<id>` 短链未登录会跳到
> `/i/jf/onboarding/web?redirect_after_login=…&mode=login`：32,120 字节的客户端
> 空壳，`content_state` / `blocks` / `rest_id` / `x-article-code` 全是 0；article id
> 也不是推文 id（syndication 对它返回 404）。但**同一篇文章**用承载它的推文
> `x.com/<author>/status/<tweet_id>` 打开时，页面内嵌了完整的
> `ArticleEntityResultByRestId` → `content_state.blocks`：140 块（135 `unstyled` +
> 5 `header-two`）重建出 11,674 字、140 段、5 个 `##` 小节，文章标题作为 `# ` 补在最前，
> 预览校验（正文是否以 `preview_text` 开头）通过。所以 Article 分支**是免登录可用的**，
> 前提是拿到承载推文的 status 链接；`x.com/i/article/<id>` 这个短链本身定位不到推文，
> 通道 0 请求就报 `UPSTREAM_BROKEN: article_url_without_carrying_post`（`parse_target`
> 接受这种链接，但不会把它当推文 id 去猜）。
>
> 两种已知边界：① 标题层级照 muse-tan 的规则，所有 `header*` 块都渲染成 `##`，不细分
> 层级 —— 这篇只有 `header-two`，所以只验证了「`header-two` → `##`」这一档；② 这篇
> 没有代码块（0 个 `atomic` 块，`x-article-code` 的 22 次出现全在 CSS 里），代码块
> 落点规则仍只有离线 fixture 覆盖。
>
> 若页面只剩登录引导壳（`start_page_ok=true` 但 `page_has_content=false`），正文降级为
> 「`# 标题` + `> 本文为 X Article，未登录只能取到预览，正文未取到。` + `preview_text`」，
> 同时给 `content_missing=true` 并计入 `x_thread_uncompleted_longform` —— 不拿预览冒充
> 重建成功。本次实测：未登录状态页 HTTP 200 / 489,913 字节。

Requests are serial and a single thread build is the unit of work; `max_probe`
caps candidate verification per pass and `max_requests` caps the whole build
(registry defaults: 24 and 60). Hitting a cap is never silent: the text carries
a completeness note and the diagnostics below report it.

For `--source x` archives, completeness diagnostics are written to both
`manifest.fetches[]` and the artifact's YAML front matter:
`x_thread_chain_ok` (the self-reply chain is contiguous), and
`x_thread_uncompleted_longform` / `x_thread_tco_remaining` (long-form posts that
could not be completed, t.co links left unexpanded), plus the two booleans
`x_thread_content_missing` (long-form body missing — the text then only carries
title + preview + one explanatory line) and `x_thread_page_has_content`
(whether the start post's status page actually carried body data: `false` with
`start_page_ok` true means the page was a login shell or an empty frame). When
the fetch fell back to a mirror, `x_thread_chain_ok` is `false` and the counts
and booleans are `null` (unknown) — never `0`/`false`, which would claim nothing
was missing.

Set `AIR_BROWSER_CMD` to a command that accepts the URL as its final argument and writes exactly one JSON object to stdout:

```json
{"text":"full page text","final_url":"https://x.com/...","complete":true,"login_required":false,"truncated":false}
```

The command can also be supplied as `params.command` to `browser_fetch`. No login flow or credential handling is performed. Login walls return `NEED_CREDENTIAL`; empty text returns `EMPTY_RESULT`; incomplete or truncated text returns `UPSTREAM_BROKEN` and is never emitted as a successful result.

```bash
python -m air fetch https://x.com/user/status/123 [--json] [--timeout 60]
```

Any CLI bridge that implements the JSON contract can be configured; replace it with your own command.

### Douyin Ego session discovery

`search_douyin` tries the session channel `douyin_ego` first and falls back to
the DOM channel `douyin_browser`. The session channel drives
`examples/browser_bridge/douyin_session.sh`: it opens the douyin.com search
page in the bridge's own logged-in browser tab, installs read-only
`fetch`/`XMLHttpRequest` hooks, scrolls (1-3 times, `max_pages`, default 2)
to let the page paginate itself, and maps the captured
`/aweme/v1/web/general/search/single/` JSON responses into candidates.
Requests are never modified or re-issued; native hooks are restored afterwards.

**Prerequisite: the bridge's browser profile must be logged in to douyin.com.** Without a login
session the channel reports `NEED_CREDENTIAL`; a risk-control/captcha page
reports `PLATFORM_BLOCKED`; zero captured responses (e.g. the CDN edge
serving a 502 page) report `UPSTREAM_BROKEN`; captured responses with zero
videos report `EMPTY_RESULT`.

```bash
export AIR_BROWSER_CMD="bash examples/browser_bridge/douyin_session.sh"
.venv/bin/python -c "from air.discover.site_search import discover_douyin; print(discover_douyin('咖啡', 5))"
```

The signing library route (a_bogus etc.) is a documented fallback only; the
browser session remains the primary path (decision 2026-11-30).

### GitHub discovery

`search_github` / channel `github_rest` hits the official REST Search API
(`https://api.github.com/search/repositories`) **anonymously**. Requests carry
only `Accept: application/vnd.github+json` and a `User-Agent`; no token is
ever sent by this repo. Official anonymous quotas are pinned in the registry
params: `min_interval_ms: 6000` / `search_per_minute: 10` / `core_hourly: 60`.

- **PAT 只声明、不录入**：通道声明 `optional_needs: GITHUB_TOKEN`（仅作声明）。配 PAT 可提额
  （authenticated search 30 次/分、core 5,000 次/时），使用者自备凭据，本仓不写入
  任何凭据、不读钥匙串真实值；无凭据时匿名路径即可跑通。`optional_needs` 与 `needs`
  的区别就在这里：缺 `needs` 时 `doctor` 判 `missing_credential`，缺 `optional_needs`
  不降级（该通道状态仍是 `no_probe` 或正常探测），通道照跑。
- 错误映射：HTTP 401/403（含 rate limit）→ `RATE_LIMITED`；404 → `EMPTY_RESULT`；
  5xx/网络故障 → `UPSTREAM_BROKEN`；响应解析不到 items 或映射后无有效候选 →
  `EMPTY_RESULT`。
- 候选映射：`full_name → title`、`html_url → url`、`owner.login → author`、
  `pushed_at → published_at`、`stargazers_count/forks_count/open_issues_count → metrics`。
- **读取面复用 `read_web`**：仓库详情走 `https://api.github.com/repos/{owner}/{repo}`
  （JSON 原文透传），README 走
  `https://raw.githubusercontent.com/{owner}/{repo}/HEAD/README.md`（纯 Markdown），
  不新增 fetch action。

### Xiaoyuzhou detail fetch

`fetch_podcast` / channel `xiaoyuzhou_http` fetches podcast and episode detail
pages (`www.xiaoyuzhoufm.com/podcast/<pid>`, `/episode/<eid>`) without login
and parses the Next.js SSR `<script id="__NEXT_DATA__">` JSON. 搜索不在本通道
（归登录批）。

- 结构化输出（不硬凑 HTML 正文）：播客页返回
  `title/brief/description/author/subscribers(subscriptionCount)/episode_count/episodes_returned/episodes_missing/episodes_truncated/pagination_supported(恒 false)/latest_published_at/episodes[]`，
  单集条目 `{eid, title, duration_seconds, published_at, url, brief, play_count}`；
  单集页返回 `title/published_at/duration_seconds/enclosure_url/text(shownotes 纯文本)/podcast{...}`。
- **分页（明确不支持，需登录）**：SSR payload 只带首屏 episode 列表，
  因此播客页给出 `episodes_returned` / `episodes_missing`(= `episodeCount - 返回条数`) /
  `episodes_truncated` / `pagination_supported`，让「还有的没拿到」可见而不是静默当成全部。
  **翻页本体明确不做**：站点分页走 `POST https://api.xiaoyuzhoufm.com/v1/episode/list`
  （`loadMoreKey` 游标），匿名请求实测 HTTP 401；
  实测核查过两条替代路——页面 `__NEXT_DATA__` 里没有任何 cursor/loadMoreKey，
  带 `?page=N` 的页面请求返回与首页完全相同的字节（各 187,724 字节）——匿名没有第二条路，
  要翻页只能用户自带 access token（本仓不实现）。
  因此把「要第 2 页」的行为写死成明确拒绝：`air fetch <播客页> --max-pages 2`
  （通道参数 `max_pages`，注册表默认 1）**在发请求之前**就报
  `INPUT_ERROR: pagination_unsupported`，detail 写明「小宇宙分页需要登录」，
  出站计数为 0。语义选 `INPUT_ERROR` 而不是 `NEED_CREDENTIAL`：本仓根本没有 token 翻页的
  实现，报「缺凭据」会让人以为配个 token 就能翻。
- 诚实失败：页面缺 `__NEXT_DATA__` 或其 JSON 非法、结构漂移（无 pageProps/podcast/episode
  对象）→ `UPSTREAM_BROKEN`；关键字段缺失（无标题、无 episodes、单集无 shownotes/
  description）→ `EMPTY_RESULT`。绝不拿 HTML 壳文本生成结构化字段。
- 限速：上游无官方配额文档（RSSHub 缓存暗示频次敏感），未加限速参数；使用方自行控制频次。
- 管线接线：`air pipeline --source xiaoyuzhou --url <单集 URL>` 直通（无发现步骤，
  discovered_channel=direct）；抓取回填单集真实标题用于归档文件名。播客页 URL 进
  管线会如实报 `INPUT_ERROR`（无单集正文可蒸馏）。
- `air fetch <小宇宙 URL> --json` 输出完整结构化字段（按 URL 主机名自动分派，
  非 xiaoyuzhoufm URL 仍走原 fetch_x_post 链）。

### V2EX read-only fetch

`fetch_v2ex` now has **two channels, tried in this order**: `v2ex_direct`
（官方公开 API 直连）→ `v2ex_proxy`（Jina-Reader 代理兜底，默认
`https://r.jina.ai/`，可用 `AIR_V2EX_PROXY` 覆盖）。**只读、免登录、不碰 cookie**。

- 路线说明（2026-12-02 实测）：匿名直连 `https://www.v2ex.com/api/topics/hot.json`
  返回 HTTP 200 / 74,233 字节真实 JSON，`.../topics/show.json?id=<id>` 返回
  HTTP 200 / 6,328 字节真实 JSON —— 比批次一「直连撞 Cloudflare 盾」的结论更新，
  所以直连升为主路，代理降为兜底（直连被挑战/限流时注册表链自动落回，调用方
  不需要自己写兜底）。
- 两类输入：`air fetch hot --json`（热门列表：`title/node/replies/author/url/created_at`）；
  `air fetch https://www.v2ex.com/t/<id> --json`（主题页：`title/author/created_at/content/reply_count/replies[]`，
  回复默认取前 20 条，`max_replies` 可调）。
- 响应解析（两条通道共用）：优先按 JSON 直解；失败后再识别 Cloudflare 挑战页标记
  （"Just a moment..." 等）→ `UPSTREAM_BROKEN`（链会翻到下一通道）；
  r.jina.ai 的 Markdown 信封（`Markdown Content:` 之后）也兼容。空热门列表 /
  空主题 → `EMPTY_RESULT`；非 V2EX 输入 → `INPUT_ERROR`。
- 限速：`min_interval_ms: 3000`（两条通道共用同一份限速器）。
- manifest 标题回填：`selected_candidates[].title` 在通道解析出真实标题时
  回填（解决早期样本里 title 存成集 ID 的问题）。

### Weibo guest discovery

`search_weibo` / channel `weibo_guest` discovers weibo keyword search through
the m.weibo.cn **guest** page in Ego Lite (no account login). 2026-11-30 实测：
PC 搜索端 `s.weibo.com` 即便真实浏览器游客态也落 `passport.weibo.com/sso/signin`
登录墙，只有移动端 `m.weibo.cn` 游客态可达（`api/config` 返回 `login:false`）。
**拦截优先、DOM 兜底**：CDP `Network.enable` 先于导航，只读页面自己请求的
`m.weibo.cn/api/container/getIndex` JSON；拦截到但解析不出卡片时回退渲染后的
`.weibo-text` DOM 卡片（尽力而为）。滚动 `AIR_WEIBO_MAX_PAGES` 次（1-3，默认 2）
触发页面自身翻页。不修改/重发请求、不读 cookie、不登录、不解验证码。

- 错误映射：登录/游客墙 → `NEED_CREDENTIAL`；验证码/风控页 → `PLATFORM_BLOCKED`；
  页面加载但零拦截响应 → `UPSTREAM_BROKEN`；拦截到 JSON 但 0 条卡片 →
  `EMPTY_RESULT`；bridge 无 `complete: true` 行 → `truncated_text` 拒收。
- 候选映射：`text 首行(去 HTML) → title`、`https://m.weibo.cn/status/<id> → url`、
  `user.screen_name → author`、`created_at → published_at`（ISO 8601）。
- **互动量映射**：桥脚本把列表 JSON 里的
  `reposts_count` / `comments_count` / `attitudes_count` 随行带出，
  `air/discover/weibo.py:weibo_metrics` 把它们映射进 `Candidate.metrics`
  （缺哪个就不给哪个，不补 0；全缺时 metrics 为 None）。键名沿用上游原名，
  刻意不归一成 `comments`/`likes` 之类通用键——`pipeline._interaction` 读的
  通用键会直接参与混合池排序，用上游原名可做到「只备数据、不改今天的排序
  口径」；将来接热度排序时在 `_interaction` 里显式加键即可。
- 已知边界：移动端列表 JSON 对长文（`isLongText`）只给截断前文（"…全文"），
  完整正文由下面的详情通道 `fetch_weibo` 补上。
- 用法：
  `export AIR_BROWSER_CMD="bash examples/browser_bridge/weibo_guest.sh"`，然后
  `python -c "from air.discover.site_search import discover_weibo; print(discover_weibo('咖啡', 5))"`。

### Weibo status fetch / long-form full text

`fetch_weibo` has two channels, tried in this order:
`weibo_detail`（游客详情桥）→ `weibo_http`（纯 HTTP 兜底）。

`weibo_detail` / `examples/browser_bridge/weibo_detail.sh` opens the same
**guest** m.weibo.cn page for one status (`/status/<id>` or `/detail/<id>`) and
reads back only the two responses the page itself issues —
`/statuses/show?id=<id>` and, for long posts, `/statuses/extend?id=<id>`；后者
的 `data.longTextContent` 就是列表 JSON 截掉的那段全文。CDP `Network.enable`
先于导航，`getResponseBody` 只读不改不发。正文取最长一份；作者 / id /
发布时间从各个响应里合并（extend 响应只有正文），DOM 里的 `.weibo-text`
只在「一条响应都没拦到」时兜底；`text_source` 如实写明正文来自
`detail_response` 还是 `dom`，没配桥时的 HTTP 兜底写 `http_fallback`。

- 输出结构：`{kind: "status", url, final_url, id, title, author, text,
  text_source, published_at, captured, channel, fetched_at}`；`text` 是详情页
  正文（列表截断的「…全文」在这里是完整的）。
- 与列表的关系：`search_weibo` 的候选 `url` 就是 `https://m.weibo.cn/status/<id>`，
  pipeline 的 weibo 分支直接把它交给本通道，归档正文因此不再是截断文本；
  `manifest.fetches[].text_source` 与归档 front matter 都带来源标注。
- 错误映射：登录墙 → `NEED_CREDENTIAL`；风控页 → `PLATFORM_BLOCKED`；
  一条响应都没拦到且 DOM 无正文 → `UPSTREAM_BROKEN`；拦到但正文为空 →
  `EMPTY_RESULT`；桌面 `weibo.com` 链接不接受（那是 SSO 登录墙，见上节）。
- 已知边界：2026-12-02 真冒烟（3 次导航）里正文来自 DOM 兜底（283 字，比列表的
  截断文本长、末尾是列表里被截掉的收尾），`published_at` 为 `null`——详情页
  的 `.time` 选择器本次没命中，也**不拿列表时间冒充**；候选的 `published_at`
  由发现侧提供，不影响归档口径。
- 用法：`export AIR_BROWSER_CMD="bash examples/browser_bridge/weibo_detail.sh"`，
  然后 `air fetch https://m.weibo.cn/status/<id> --json`。

### Zhihu guest question fetch

`fetch_zhihu` / channel `zhihu_guest` fetches one zhihu **question page**
(`https://www.zhihu.com/question/<id>`) as structured data through a **guest**
browser session (no account login, no cookie access, no signing, no UA
change). 2026-11-30 尖峰实测（3 次导航）：游客态问题页可达，标题 + 描述 + 首
屏 3 条完整回答（作者、正文无「阅读全文」截断）；**回答数据走页面自身水合
DOM**——游客问题页不请求 `/api/v4/questions/<id>/feeds` 类接口，CDP 拦截
（`Network.enable` 先于导航，白名单 `/api/v4/(questions|answers)`）仅作页面
加载探针与零拦截计数，`getResponseBody` 只读不改不发。

- 输出结构：`{kind: "question", url, title, description, answers:
  [{author, content, vote, answered_at, vote_text, answered_at_text, truncated}],
  answer_count, captured, fetched_at}`；`max_answers` 钳制 1-10（桥内
  `AIR_ZHIHU_MAX_ANSWERS` + 通道侧双重截断）。
- 字段口径：`vote` 是把页面文本转成的整数——「赞同 896」→ 896、
  「1.2 万」→ 12000、「12,345」→ 12345，读不到就是 `null`（不写 0 冒充）
  ；`answered_at` 转成 UTC ISO——知乎页面不给时区，按北京时间（UTC+8）解释，
  「发布于 2020-03-01」→ `2020-02-29T16:00:00Z`。两者都保留原始文本在
  `vote_text` / `answered_at_text` 里，方便回查页面到底写了什么。
- 错误映射：登录墙 → `NEED_CREDENTIAL`；风控页 → `PLATFORM_BLOCKED`；页面
  壳未水合（tab title 已设但正文 <4000 字、无问题标题，尖峰导航 #1 签名）→
  `UPSTREAM_BROKEN`；渲染成功但 0 回答 → `EMPTY_RESULT`；非问题页输入 →
  `INPUT_ERROR`。
- 水合等待：导航后轮询（3s×8）直到正文超 4000 字符再提取，规避 SPA 首屏壳。
- 已知边界：知乎对长回答有「阅读全文」折叠，桥对每条回答记 `truncated`
  标记（页级 `.ContentItem-moreButton`）；`vote`/`answered_at` 选择器在
  2026-11-30 尖峰导航上未采到值（可缺字段）——此时两个字段都输出 `null`，
  不是 0 也不是空串。首次真实使用时如持续为空属选择器失效，不是数据缺失。
- 用法：`export AIR_BROWSER_CMD="bash examples/browser_bridge/zhihu_guest.sh"`，
  然后 `air fetch https://www.zhihu.com/question/<id> --json`。

### Douyin detail fetch

抖音详情页是 JS 渲染页：纯 HTTP 抓取实测 HTTP 200 / 72914 字节、可抽正文 0 字符，
所以 `fetch_douyin_detail` 借浏览器的登录态打开详情页，CDP 拦截**页面自己发的**
`/aweme/v1/web/aweme/detail/` 响应，从 `aweme_detail` 里取描述正文、作者、时长、
互动数与媒体直链。请求不复放、不改写、不读 cookie、不登录、不解验证码。

```bash
export AIR_BROWSER_CMD_DOUYIN_DETAIL="bash examples/browser_bridge/douyin_detail.sh"
python -m air fetch https://www.douyin.com/video/7686522193719122929 --json
```

- 通道：`fetch_douyin_detail` / `douyin_detail`，桥命令走 `AIR_BROWSER_CMD_DOUYIN_DETAIL`
  （与发现侧的 `AIR_BROWSER_CMD` 分开，两个桥可同时配置）。
- 错误映射：登录墙 → `NEED_CREDENTIAL`；风控/挑战页 → `PLATFORM_BLOCKED`；
  桥输出不完整 → `UPSTREAM_BROKEN`（`truncated_text`）；详情正文为空 → `EMPTY_RESULT`。
- 媒体交接：抓取结果带 `media.video_urls` / `media.music_urls`。把通道参数
  `transcribe: true` 打开时，媒体直链会交给既有音频转写链
  （`everything_distill.ingest.video.transcribe`，Supadata→Groq 漏斗的 Groq 云端腿）；
  默认 `false`，只用详情页描述正文，避免每次抓取都额外下载媒体并调用 ASR。
- 蒸馏正文长度取决于描述文案本身（实测 62～203 字符）；要拿到口播正文需开 `transcribe`。

### X topic search（第三部分-B · 路线 A）

`search_x_topic`（通道 `x_topic_ego`）做 X 话题/关键词搜索。它走
「浏览器导航 + CDP 拦截页面自发响应」这条路：桥脚本
`examples/browser_bridge/x_search_session.sh` 打开 x.com 搜索页，在导航
**之前**打开 CDP `Network.enable`，只拦
`/i/api/graphql/<queryId>/SearchTimeline` 这一条 URL 白名单，再用
`Network.getResponseBody` 读回页面已经取到的响应体。

请求由页面自己发出：桥脚本不构造 GraphQL 请求、不改写请求、不复放请求。
`features`（实测 42 个开关）与 `variables`（`rawQuery`/`count`/`product`/
`querySource`/翻页 `cursor`）都从**实时请求 URL 原样读**，不手抄。
queryId 是会轮换的 operation id，**代码里不写死**：依次从被拦截请求的
URL、SPA bundle 的 operation 表、`AIR_X_QUERY_IDS` 环境变量取。

翻页靠滚动（页面自己发带 cursor 的下一次请求，本桥继续拦），不额外导航。
每次追加页最多试 2 次「滚到底 + 3.5s」，拿到新响应就停；页面出现「到底了」
标记时直接停（`end_of_results`）。仍串行、不轮询。

```bash
export AIR_BROWSER_CMD="bash examples/browser_bridge/x_search_session.sh"
.venv/bin/python -c "from air.discover.x_topic import search_x_topic; print(search_x_topic('AI智能体记忆系统', 5))"
python -m air discover x --query "AI agent memory" --limit 5 --max-pages 2 --json
```

**翻页参数与诊断**：

- 页数上限是参数：`discover_x_topic(..., max_pages=N)` / `search_x_topic(..., max_pages=N)`
  钳制 1..3，CLI 用 `--max-pages N`，不传就用注册表里的 `max_pages`。
- 诊断进产物：`air discover x --json` 的 `diagnostics`，以及 `pipeline` manifest 的
  `discover_diagnostics`（`--source all` 时写在 `platforms.x.diagnostics`）：
  `pages_requested` / `pages_captured` / `responses_captured` / `cursor_followed` /
  `end_of_results` / `rows`。`cursor_followed=false` 才说明「只拿到第 1 页」，
  而不是靠猜。
- 实测（2026-12-02，2 次导航、每次 1 个搜索页）：`--max-pages 2` 拿到
  `pages_captured=2 / cursor_followed=true / rows=40`；同为 `--max-pages 2` 的
  首轮（`scrollBy` 只滚一次、只等 3s）只拿到 1 页（`pages_captured=1`），
  改成「滚到底 + 重试一次」后第 2 页才稳定跟进——诊断字段如实区分了这两种情况。

接入点：

```bash
python -m air discover x --query "AI智能体记忆系统" --limit 5 --json
python -m air pipeline --source x --query "AI智能体记忆系统" --top 1 --json
python -m air pipeline --source all --query "AI智能体记忆系统" --top 1 --json
```

**X 在有 query 时走话题搜索，订阅源通道不受影响**：`air discover x --source <id>`
（订阅源语义）仍走账号时间线 `x_timeline_browser`，本次接入没有改动它；
只有「有 query、无订阅源」这一路改走 `x_topic_ego` 话题搜索。
`--source all` 里的 `x` 平台同样按关键词走话题搜索（`xiaoyuzhou` 仍只接受 URL；
纯关键词轮次里它按 `{"skipped": "url_only"}` 记跳过，不再记一条假的 `INPUT_ERROR`）。

- 前置条件：桥的浏览器 profile 必须已登录 x.com。未登录 → `NEED_CREDENTIAL`；
  验证码/滑块 → `PLATFORM_BLOCKED`；HTTP 429 → `RATE_LIMITED`（退避一次
  后重试一次）；没拦到 SearchTimeline → `UPSTREAM_BROKEN`
  （`no_search_response_captured`）；抓到但解析出 0 条 → `EMPTY_RESULT`；
  抓到但结构不认识 → `UPSTREAM_BROKEN`（与「0 条」严格分开）。
- 限速：`min_interval_ms` 3000、`max_per_minute` 6（比既有 X 通道的 12
  收紧一半，先观察挑战页再放宽）、`max_pages` 3、`timeout_s` 60。
- 边界：**全程不读 cookie**（不调 `getCookies`、不读请求头/响应头），
  也不使用钥匙串 `air.cred.x`（尖峰实测该凭据已 401 失效且 csrf 仍对得上，
  半过期最危险）。
- 已接 `discover` CLI 与 `--source all`：`discover x --query` 走话题搜索，
  `pipeline --source x --query` 与 `--source all` 里的 `x` 平台同样走话题搜索。
- `f=top` 等其它 tab 的 product 值未实测，接入前必须先实测，不猜。

### 登录态搜索通道（已真验）

知乎搜索 `search_zhihu` / 雪球 `search_xueqiu` / Reddit `search_reddit` 三条
`discover` 通道按「登录态门 + 桥契约」建好，代码在
`air/discover/account_search.py`，桥骨架是
`examples/browser_bridge/account_search.sh`（三家共用）。

```bash
export AIR_BROWSER_CMD_ZHIHU_SEARCH="bash examples/browser_bridge/account_search.sh"
.venv/bin/python -m air discover zhihu --query "分布式系统" --json
```

- **未登录就是缺凭据**：桥报登录墙、桥说 `authenticated: false`、或结果为空
  但拿不到 `authenticated: true` 的正证据 → `NEED_CREDENTIAL`，detail 写明登录
  地址与环境变量；`EMPTY_RESULT` 只在桥明确已登录且零结果时出现。**没配桥不算
  未登录**：报 `NEED_CONFIG` 并点名该设的变量（2026-12-03 修复，见上）。
- 风控页 → `PLATFORM_BLOCKED`（先于截断/空结果判定）；页面不完整 → `UPSTREAM_BROKEN`。
- 边界：不读任何 cookie 值、不登录、不解验证码、不逆向签名；登录态由浏览器桥自己的
  会话带上。
- **上线状态（2026-12-02 更新）**：已在本机「已登录 + 桥已配置」的条件下真验通过 ——
  知乎「人工智能」17 条、雪球「人工智能」19 条、Reddit「artificial intelligence」8 条
  使用前提见上面「登录态搜索通道的使用前提」一节。
  桥命令没配时现在直接报 `NEED_CONFIG` 并点名该设的变量，**不会**再假装没登录
  （2026-12-03 修复；此前误报 `NEED_CREDENTIAL` 是已知问题）。
- 小宇宙搜索与翻页仍只有调研记录，未注册通道；LinkedIn / Facebook / Instagram 已按「公开层优先」注册（见上表，搜索层做不到的如实记 `upstream_broken`）；BOSS 直聘两条通道要求登录态，`air login boss` 之后已在登录态下实测取数（2026-12-04）。

### Browser-session channels prerequisite

所有基于浏览器会话的通道——weibo（`weibo_guest`）、zhihu（`zhihu_guest`）、
douyin（`douyin_ego` / `douyin_browser`）、x（`x_topic_ego` /
`x_timeline_browser`）、xhs（`xhs_browser`）——都要求 `AIR_BROWSER_CMD`
指向桥命令（接收 URL 作为最后一个参数、stdout 输出一行 JSON，见
`examples/browser_bridge/`）。**未设置时报 `NEED_CONFIG` 并点名该设的变量
（`AIR_BROWSER_CMD` 或该通道的 `AIR_BROWSER_CMD_*` 变体），这是使用前置条件，
不是通道坏了**（2026-12-03 前误报 `UPSTREAM_BROKEN / browser_driver_unavailable`）；
配了桥但可执行文件不存在/跑不起来才报 `UPSTREAM_BROKEN`。测试套件默认清空该
环境变量保证离线隔离（tests/conftest.py）。
