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
  <img src="https://img.shields.io/badge/tests-1855%20passed-brightgreen.svg" alt="Tests: 1855 passed" />
  <img src="https://img.shields.io/badge/version-0.5.0-informational.svg" alt="Version: 0.5.0" />
</p>

<p align="center">
  <a href="README.md">English</a> | <strong>简体中文</strong> | <a href="docs/agent-starter-sop.zh-CN.md">新手用 Agent 四步 SOP</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.png" />
    <img src="docs/assets/banner.png" alt="A.I.R 架构横幅" width="100%" />
  </picture>
</p>

A.I.R（Agent Intelligence Radar）是给 AI agent 用的全网情报工具：跨 26 个平台搜话题，把链接、书籍、论文和视频蒸成干货。装进 agent 当 skill 就能直接用——零模型配置，直接走宿主对话自带的模型，管线负责取料、分块、模板与归档；每份产物都带着可核对的完整溯源，绝不靠猜。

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

# 专题调研（拆题 → 首搜 → 证据触发补搜 → 深读正文与评论 → 引用校验 → 中文简报）
air research "最近 7 天 GitHub、X 和 Reddit 上开发者讨论最多的 AI 编程工作流痛点" --sources github,x,reddit --days 7 --depth deep --output-dir runs/air-research --json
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
| `air research <问题>` | 一句话多源调研：拆题路由 → 首搜 → 证据触发补搜 → 深读正文与评论 → 宿主提出候选主张 → 独立主张级复核（逐条 `direct_support` / `counterexample` / `background_only` / `insufficient_evidence`，并说明能证明/不能证明什么）→ 绑定校验与可复算排名 → 中文简报。`--sources`、`--days`、`--depth quick\|standard\|deep`、`--output-dir`、`--json`；`--resume <run_dir> --synthesis <file>` 生成盲审输入 `claim_review_request.json` 并进入 `待复核`，`--resume <run_dir> --claim-review <claim_review.json>` 校验成稿，`--validate <run_dir>` 复算复核。每条主张只写一个明确结果；只有原句直接支持该条同一结果的 `direct_support` 计票，主题相同、原因、另一后果或只支持组成事实只算背景；复合主张拆分后新 `claim_hash` 会使旧复核失效。改主张/引文/源内容后旧复核失效；缺失、过期或不可定位不显示完整通过；同一候选或主张出现冲突的有效复核时冲突票不计并标待复核（与顺序无关，完全相同记录只计一次）；评论引用独立校验固定时间窗（含两端，缺时间/窗外不计票）；单条证据降为线索、同平台多条标单平台、无有效主排行标证据不足。`report.md` 开头先给 `## 一屏摘要`（样本时间窗与各平台入窗深读数、样本限制、核心发现的排名/独立讨论数/平台/最多两条原文入口、单一线索与待复核计数、验收状态），与 `ranking.json` 同源于同一份校验结果，详细证据置后；待复核或证据不足时摘要不展示旧排行。写 `report.md`、`evidence.json`、`rounds/`、`coverage.json`、`budget.json`、`synthesis.json`、`claim_review_request.json`、`claim_review.json`、`ranking.json`、`verification.json` |
| `air research <项目/方法问题>` | 同一命令承接项目与方法调研（宿主模式，无需新模型服务或 HearMe）。`--plan-only` 展示显式/推断意图、场景、判断维度、必要来源与证据标准；`--background`、`--search-terms`、`--language`、`--exclude`、`--replan <run_dir>` 保留修订记录。`--background` 只用于本地理解，不切词、不解析“检索词：/关键词：/query terms:”等说明、不翻译，也不进入首轮、补搜、别名、放宽、续跑或重规划的任何外部请求。公开检索词必须用独立字段 `--search-terms "term1, term2"`（可重复，最多 8 个短词）；旧用法迁移为 `--background "本地说明" --search-terms "a,b"`，旧计划中的标记文本不会在重放时自动变成公开词。中文或英文主题保留在真实 GitHub/社媒查询中，不空泛搜索“开源项目”；缺词记 `insufficient_query_terms`；硬条件按 README/目录/发布说明核对；指定仓库直查。含已知名词与动作/限制的复合需求（如“批量去除照片背景”）保留完整公开动作短语，不强制拼接同义词（不生成 `"photos images"`、`"offline local"`）；检索预筛可用同句词语线索挑候选，但最终语义由宿主逐条判断并写入 `conditions: [{requirement, evidence_id, quote, decision, rationale}]`。`decision` 取 supports / contradicts / needs_verification：像“批量缩放照片，但去背景仅支持单张”这种同句不同操作应判 contradicts 或 needs_verification。程序只校验逐字引文、仓库归属、来源类型、当前能力章节、逐项完整性与判定绑定，不再把词语同现当成语义确认；缺少 decision 或宿主未判 supports 的候选降为待核实。普通 `evidence`、逐条件 `conditions` 与旧式回退路径都核对采集端 `meta.repo` 与目标仓库标准化标识（忽略大小写）：缺失归属或错仓写入 `ownership_issues`，错仓引文只进入 `cross_repo_clues` 作为线索，不能给本仓能力背书；存在归属问题时整轮不得显示“完整通过”。发现路径覆盖搜索、作者仓库、README 引用、实质 Fork 与社媒别名回查，去重转载与循环，不运行陌生代码。宿主读 `synthesis_request.json`（长文落 `chunks/` 与 `digest.json`，可按需 `--expand <run_dir> --evidence <id>`）并写 `synthesis.json`（`air.research.discovery_synthesis.v1`）；校验逐字引文、标记自拟示例、排序并生成 `report.md`（含逐项条件依据）与 `answer.md`。`--history <上次目录>` 仅在确认项目类型、历史时间与材料完整后复用未变化 README/目录/发布说明；变化或归档重新评估，删除/行为/依赖变化保留上下文；无可靠历史标基线不足；“重新全面调研”不圈旧候选。`--env-probe` 离线探测依赖、可选个人桥与搜索/正文/评论/字幕能力（缺依赖、缺配置、登录、403、429、无结果）；单次 403 不推断机房 IP 被封；无实机时真实 Muse VM 标未验。`--answer <run_dir>` 输出已校验答复，`--usage <run_dir>` 列可观测字符与请求（宿主模型 token 不可观测）。 |
| `air distill <链接\|文件>` | 抓取/读取 → 蒸馏 → 归档。宿主模式加 `--prepare`（零模型配置）；不加则走独立 CLI 模式。仅在需要喂给 AI 深度分析时加 `--insights` 额外启动洞察蒸馏 |
| `air login <平台>` | 一次性浏览器设置：给 A.I.R 一个专属 profile，或接管你已登录的浏览器 |
| `air doctor` | 通道健康、凭据状态、熔断状态（注：`air cred` 钥匙串管理仅限 macOS，浏览器桥全平台通用） |
| `air discover <平台>` | 只发现，不抓取不蒸馏 |
| `air fetch <url>` | 只抓单篇正文 |
| `air pipeline` | 旧版整链管线入口，保留兼容 |

---

## 支持的通道

29 个平台、69 条注册通道，全部实测过（其余平台 2026-12-04，快手 / 贴吧 / Reddit 2026-12-06）：**59 条 `ok`、6 条 `needs_credential`、2 条 `rate_limited`（Semantic Scholar 匿名池，见阶段 F.4）、2 条 `NEED_CONFIG`（Reddit 的两条 JSON 通道，本机没配 `AIR_REDDIT_PROXY`，见 §M.5）、`no_probe` 为 0、`upstream_broken` 为 0**。59 条 `ok` 里包含 36 条浏览器通道按 [`docs/channel-status.md`](docs/channel-status.md) §E.7 / §G / §H / §I / §J / §L / §M 的桥变量测得；裸 shell 下它们会报 `NEED_CONFIG`。下表每一行都能在该文件（阶段 E / F / G / H / I / J / L / M）找到对应的实测记录——命令、输出摘要、日期都在。

| 平台 | 动作 | 结论 | 是否要登录 |
|---|---|---|---|
| X | `fetch_x_post`（5 通道）、`search_x_timeline`、`search_x_topic`、`search_x_keyword_cookie` | `ok`（cookie 关键词通道本身：`needs_credential`——本机存的 X cookie 已被上游拒绝，见下） | 单帖免登录（公开 syndication）；时间线 / 话题搜索要登录态浏览器；cookie 关键词搜索要 `air cred` 的 X 记录，本机已失效 |
| YouTube | `search_youtube`（2）、`fetch_subtitle`、`transcribe_video` | `ok` | 免登录 |
| B 站 | `search_bilibili` | `ok` | 免登录（游客 SPI） |
| 小红书 | `search_xhs`、`fetch_xhs_comments`、`fetch_xhs_creator` | `ok`（评论：470 条总数 / 可见 10 条根评论 + 18 条二级；创作者：118 条笔记，2026-12-06） | **三条都要登录**——搜索、笔记评论、创作者主页都只对登录态浏览器放行。桥只读页面自己发出的 `/api/sns/web/v2/comment/page` + `/comment/sub/page` 与 `/api/sns/web/v1/user_posted` 响应（不重放、不签名、不读 cookie）；首页评论只覆盖一部分时同时给 `comment_count`（笔记自己的计数）与 `visible_comment_count`，并标 `login_limited=true`。会话失效报 `NEED_CREDENTIAL`，不返回空列表 |
| 抖音 | `search_douyin`（2）、`fetch_douyin_detail`（2） | `ok`（取料：免登录分享页，视频 + **图文 image album** 都支持，文案进 `text`、图片组进 `media.images`；2026-12-06） | 搜索要登录；取料**免登录**（只用匿名游客标识），浏览器桥作兜底 |
| 微博 | `search_weibo`、`fetch_weibo`（2） | `ok` | 免登录（移动端游客态；2026-12-06 复测 3/3 条） |
| 知乎 | `search_zhihu`、`fetch_zhihu` | `ok` | 搜索要登录（游客纯 HTTP 是 400 未签名 / 403 反爬壳，2026-12-06 实测）；问题页游客可读 |
| 雪球 | `search_xueqiu` | `ok` | 要登录 |
| Reddit | `search_reddit`、`fetch_reddit_post`、`fetch_reddit_comments` | `ok`（游客：搜索 5/5 条；帖子正文 662 字 + 1 张图 + 分数 / 评论总数；可见 100 条评论 = 53 根 + 47 楼中楼，`comment_count=195`） | 游客态浏览器路线免登录。直连 `reddit.com/*.json` 返回 **HTTP 403**（Reddit 官方政策已关停匿名 `.json` 与公开 RSS 访问，`r.jina.ai` 同样被拦），所以 JSON 通道要配 `AIR_REDDIT_PROXY` 才走（见下）；不配就落到游客态浏览器桥，读页面渲染出的 `shreddit-post` / `shreddit-comment`。热帖对游客只渲染一部分（`login_limited=true`，同时给 `visible_comment_count` 与 `comment_count`），如实标出而不是假装没有更多回复 |
| GitHub | `search_github` | `ok` | 免登录（匿名配额） |
| V2EX | `fetch_v2ex`（2）、`fetch_v2ex_node`（2） | `ok`（节点浏览：官方公开 API 拿到节点信息 + 节点 `python` 下 10 条主题） | 免登录 |
| 小宇宙 | `fetch_podcast` | `ok`（翻页不支持） | 免登录 |
| RSS | `fetch_feed` | `ok` | 免登录 |
| 开放网页 | `read_web` | `ok` | 免登录 |
| LinkedIn | `search_linkedin`、`fetch_linkedin_job` | `ok` | 免登录（匿名公开层） |
| Facebook | `search_facebook`（公开目录）、`fetch_facebook_page` | `ok` | 只到公开层；帖子搜索 `upstream_broken`（登录墙，故意不注册） |
| Instagram | `fetch_instagram_page` | `ok` | 只到公开帖子 / 主页；搜索 `upstream_broken`（游客接口 404，故意不注册） |
| BOSS 直聘 | `search_boss`、`fetch_boss_job` | `air login boss` 后 `ok` | **要登录**（游客 302 到 `/web/user/`）；未登录报 `NEED_CREDENTIAL` |
| Hacker News | `search_hackernews`（Algolia）、`fetch_hn_item`（Firebase） | `ok` | 免登录（公开 API） |
| arXiv | `search_arxiv`、`fetch_arxiv_paper` | `ok`（只给摘要 + 元数据） | 免登录（公开 Atom API） |
| Semantic Scholar | `search_semantic_scholar`、`fetch_semantic_scholar_paper` | 搜索 `rate_limited`（匿名池 429）；读取实测成功过 | 免登录；可用 `SEMANTIC_SCHOLAR_API_KEY` 提额 |
| Bluesky | `search_bluesky`、`fetch_bluesky_post` | `ok` | 免登录（公开 AppView XRPC） |
| 豆瓣 | `search_douban`、`fetch_douban_subject`（电影 / 图书 / 音乐条目页） | `ok` | 免登录（游客态浏览器；条目页的 JS 挑战由站点自己的 JS 完成） |
| 猎聘 | `search_liepin`、`fetch_liepin_job` | 搜索 `ok`；职位详情 `needs_credential`（游客配额用完后 302 到登录落地页） | 搜索免登录；读 JD 建议 `air login liepin` |
| 闲鱼 | `search_xianyu`、`fetch_xianyu_item` | `ok`（登录态；搜索卡带原样价格 / 想要人数 / 卖家块，详情页给标题 / 价格 / 描述 / 卖家标签） | **要登录**（游客态搜索页不渲染结果、详情页「网络不见了」）→ `air login xianyu` |
| 脉脉 | `search_maimai`（职言搜索）、`fetch_maimai_post`（单条职言） | `ok`（登录态；搜索卡给脱敏作者 / 预览 / 赞 / 评论，详情页给作者 / 时间 / 圈子 / 话题 / 正文） | **要登录**（游客态任意 web 页 302 到 `/platform/login`）→ `air login maimai` |
| 快手 | `search_kuaishou`、`search_kuaishou_hot`、`fetch_kuaishou_detail`、`fetch_kuaishou_comments`、`fetch_kuaishou_creator` | 热榜 / 详情 / 评论（根级）`ok`；搜索与创作者作品列表 `needs_credential` | 热榜（`/brilliant`）、详情、根级评论免登录；**搜索页与创作者作品列表要登录**（游客态不发请求）→ `air login kuaishou`；二级评论游客态拿不到（页面展开回复不发请求），如实标 `sub_comments_available=false` |
| 百度贴吧 | `search_tieba`、`fetch_tieba_post`、`fetch_tieba_comments` | `ok`（游客：搜索 5/5 条带标题 / 作者 / 回复数；帖子正文 125 字 + 2 张图；13 条根楼层 + 19 条楼中楼） | 搜索免登录（移动端游客 JSON `/mo/q/search/thread`）。帖子页直连是 HTTP 403「百度安全验证」，所以详情 / 评论由游客态浏览器读页面自己发的 `/c/f/pb/page_pc`；热帖对游客只展开一部分（`login_limited=true`，同时给 `comment_count` 与 `visible_post_num`），如实标出而不是假装帖子只有这么多回复 |

**Reddit 的 JSON 路线（`AIR_REDDIT_PROXY`，可选）。** Reddit 对被拦 IP 一律回 HTTP 403，所以 `reddit_post_json` / `reddit_comments_json` 只在你有「Reddit 不拦的出口」时才跑：

```bash
export AIR_REDDIT_PROXY="http://127.0.0.1:7890"     # 正向代理（请求仍直指 reddit，经代理转发）
export AIR_REDDIT_PROXY="https://relay.example/"    # reader / relay 前缀（以 / 结尾）
```

配了以后 JSON 通道排在链首，游客态浏览器桥继续做兜底；`air doctor --action fetch_reddit_post` 会做一次真实 `.json` 读取。不配时这两条报 `NEED_CONFIG`（缺配置，不是缺登录），请求由浏览器路线完成。**这条 JSON 路线在本机没有可用代理，未对真实上游验证过**——见 [`docs/channel-status.md`](docs/channel-status.md) §M.5。

**近 N 天检索报告**。`air pipeline --source all --sources google_news,hackernews --query robotics --days 30 --top 5` 输出时间线、来源统计、缺日期条目和失败记录。加 `--auto-pick --top 1` 最多抓取 1 条成功结果，`--distill` 可继续成文。[时间与覆盖口径](docs/channel-status.md#t8-近-n-天多源检索报告)。

**免密钥新闻检索**。用 `air search "机器人" --sources news --no-summary` 按标题检索，或用 `air pipeline --source news --query robotics` 写发现清单。含汉字的查询先搜 Google News RSS，其他查询先搜 GDELT，首选失败时换另一路。可单独指定 `gdelt` 或 `google_news`。RSS 中转链接仅作线索，自动挑选保留标题与来源。Telegram 公开频道支持 `air fetch https://t.me/s/telegram --limit 5` 与按单条消息链接蒸馏。

**知乎额度**。聚合检索默认只走既有浏览器桥与 Keenable。显式指定 `--sources zhihu` 或 `pipeline --source zhihu` 才允许搜索链使用官方额度。发现层摘要会保留，全文未取到时不生成全文归档。官方搜索的 doctor 只检查配置。

**`--sources all` 的口径。** `air search --sources all` 跑的是平台注册表（`air/pipeline.py` 的 `_DISCOVERY_REGISTRY`）里的默认发现入口，同一组新闻通道只跑一次。**贴吧**（`search_tieba`，游客移动端 JSON，不读 cookie、不需登录）与 **Reddit**（`search_reddit`，游客/登录态浏览器桥；没配桥报 `NEED_CONFIG`，桥报登录墙报 `NEED_CREDENTIAL`）现在都在这轮里，排在既有平台之后，不会抢既有平台的 canonical URL 归属。两样东西**刻意不进** all：**两件套**（`fetch_*_comments` / `fetch_*_creator`）是 fetch 不是 discover，不在 `all` 轮里；**快手关键词搜索**等登录态验过再接（注册表里留了 `# TODO` 标位）。见 [`docs/channel-status.md`](docs/channel-status.md) §R。

4 条 `needs_credential` 里，3 条是缺配置键的通道（第 4 条是猎聘职位详情的登录墙，见上表），每条都写明配置键：

- `transcribe_video / supadata_transcript` → `SUPADATA_API_KEY`（[supadata.ai](https://supadata.ai)）
- `transcribe_video / groq_asr` → `GROQ_API_KEY`（[console.groq.com/keys](https://console.groq.com/keys)）
- `check_x_credential / x_credential_probe` → X API 凭据（`air cred`）；opt-in 探针，本机存的凭据已失效，报 `NEED_CREDENTIAL`
- `search_x_keyword_cookie / x_graphql_search` → 同一份 `air cred` X 记录，当真正的会话 cookie 用：整组 cookie 拼成一个 `Cookie` 头，直接 GET `https://x.com/i/api/graphql/<queryId>/SearchTimeline`（不开浏览器、不拦截页面、不代登）。operationId 会轮换、从不写死，用 `AIR_X_QUERY_IDS='{"SearchTimeline":"<id>"}'` 传入（浏览器话题通道跑一次就能从页面里拿到当前 id）。本机这份记录上游返回 **HTTP 403**，所以通道如实报 `NEED_CREDENTIAL`（`credential_rejected`），不假空；重新登录后再 `air cred` 一次即可复活。详见 `docs/channel-status.md` §Q

没有任何一条是编的：取不到就报 `NEED_CREDENTIAL` / `PLATFORM_BLOCKED` / `UPSTREAM_BROKEN`，附上游原始返回，**绝不假装搜空**。唯一还没打通的能力是小宇宙翻页——欢迎来补，通过文末邮箱联系我或直接提 PR。

## 两种分开的蒸馏能力

**同话题往期**。默认在 `runs/` 内查找同源或相近话题的成稿。`air distill ./新材料.md --topic 机器人 --library ./往期` 指定已有库和话题。`--prepare` 会给宿主返回 `history_note`。同一原文和设置可直接引用完整旧稿，其他情况标注文字增量。[比对范围与限制](docs/channel-status.md#t7-本地往期引用)。

**可选分型**。`air distill ./论文.pdf --profile tech --prepare` 交给宿主按技术规则成文。另有 `news`（新闻）、`finance`（财经）和 `creator`（创作者素材）。`pipeline` 同样支持 `--profile`。复制 [Markdown 模板](everything_distill/templates/profile_tech.md)后可用 `--profile ./自定.md` 调整候选权重、正文小节与评分规则。[评分和证据边界](docs/channel-status.md#t6-蒸馏分型与证据评分)详见通道记录。

- **普通蒸馏（`air distill`）**：**给人读的**——提炼脉络、结构与重点，让你快速读懂这篇内容在讲什么。
- **洞察蒸馏（`air distill --insights`）**：**专门给 AI 看的证据级蒸馏，与普通蒸馏是分开的能力**。默认不会运行，只有在你明确要求“蒸给 AI 看 / 喂给 AI 做深度讨论、核查或推理”时加 `--insights` 才会额外启动。它会产出单独的 `<名>-洞察版.md`，包含文档结构表与逐条原子洞察——**每条洞察都强制锚定类型、原文位置（块号/章节）、逐字原文摘录与唯一编号**，让 AI 严格基于可核对的原文证据跟你对话，而不是靠印象自由发挥。

---

## 能蒸什么，蒸完给你什么

**能蒸的内容**，给链接或给文件都行：

- **平台内容**：抖音、小红书、B 站、YouTube、微博、知乎、雪球、小宇宙、Reddit、Hacker News、百度贴吧、Bluesky、V2EX 的链接，X 的串文与长文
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

要登录的平台分两类，`air login <平台>` 自动走对应模式：

| 平台 | 登录方式 | 判定 |
|---|---|---|
| **X / 小红书 / 抖音 / BOSS 直聘** | 自动检测：先查是否已登录，已登录直接返回；没登录才开有头浏览器让你自己登，窗口每 2 秒测一次，测到就自动关窗保存 | 登录后才有的元素（账号切换/发帖、「发布」+个人主页、`user/self`+消息入口、BOSS 顶部导航+头像） |
| **LinkedIn / Facebook / Instagram** | 自动检测，但判据尚未在真实登录态下校准：只有拿到「已登录」正证据才判已登录，认不出的页面一律当未登录（保守方向，不会误判成已登录） | 登录后才有的元素；未实机校验 |
| **知乎 / 雪球 / Reddit / 微博 / B 站 / GitHub** | 确认模式：只打开登录页，你自己登完关掉窗口即完成，不自动判断是否已登录 | 无判据 |

- **怎么登**：`air login <平台>`，每个平台一个独立 profile（`~/.air/browser-profiles/<平台>`），互不覆盖、长期复用。X / 小红书 / 抖音 / BOSS 直聘有已校准的自动判据，LinkedIn / Facebook / Instagram 有未校准的；其余六家是「打开页面 + 等你自己确认」。
- **登不上会怎样**：没配浏览器桥（Playwright 没装、`AIR_BRIDGE_CMD` / `AIR_BRIDGE_BIN` 没指）时报 `NEED_CONFIG`，文案就是能照做的安装命令；桥可用但确实没登录，搜索时报 `NEED_CREDENTIAL`，detail 给登录地址——**绝不假装搜空**。
- **非交互环境**（CI / 无桌面）：`air login` 不挂死，直接报 `INPUT_ERROR` 并列出 `--mode playwright|cdp|import` 三个非交互参数。
- **登录失效怎么发现**：X / 小红书 / 抖音 / BOSS 直聘有主动探针，`air doctor` 会重检登录态（24 小时缓存），失效时对应通道从 `ok` 变 `NEED_CREDENTIAL`；知乎 / 雪球 / Reddit 没有主动探针，失效只在搜索时以 `NEED_CREDENTIAL` 暴露。登录态缓存有效期 24 小时，过期自动重新检测。

协议细节与自定义适配器见 [`examples/browser_bridge/README.md`](examples/browser_bridge/README.md)；完整平台登录要求表（是否要登录 × 判据 × 失效处理）见 [`docs/channel-status.md`](docs/channel-status.md)。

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

## 可选轻量 JS 渲染引擎档位

- **Lightpanda（AGPL-3.0）**：可选的轻量无头 JS 渲染引擎（`read_web` → `lightpanda_fetch`，位于 `generic_http` 之后、完整浏览器之前；仅按需调用外部二进制，不打包进仓库）。仅在 HTTP 正文过短或命中 JS 壳特征时升级；严格校验 `200 <= http_status < 400` 与有效正文增量，`--strip-mode clutter` 过短时自动回退全量版再验；掘金（`juejin.cn`）、少数派（`sspai.com`）、B 站（`bilibili.com`）等例外表站点自动跳过中间档（支持 `AIR_LIGHTPANDA_SKIP_HOSTS` 扩展）。通过 `PATH` 或 `AIR_LIGHTPANDA_BIN` 定位；未安装时正常走 HTTP 档并在 `air doctor` 如实报 `NEED_CONFIG`。

*（X 免登公开索引搜索 `x_public_search` 与 X 帖子分页评论 `x_public_comments` 均已由 A.I.R 纯 Python 原生实现，零外部 CLI 依赖。）*

## 相关

`everything_distill/` 是内置的文档解析与蒸馏引擎，负责支撑 `air distill` 与 `air search` 的归纳能力，同时也可以作为独立的深度阅读 CLI（`python3 -m everything_distill`）单独使用。本地文件（PDF / EPUB / DOCX 等）由 `everything_distill.ingest` 解析（部分格式如 PDF 依赖系统工具如 `pdftotext`）。

## 许可证

MIT，见 [LICENSE](LICENSE)。© 2026 LeoooWan

## 反馈与漏洞报告

有好的建议、发现了 bug，或者想提个问题，欢迎发邮件到 **wjl3285857571@gmail.com**。涉及安全性的问题也请直接 email 我，不要公开提 issue。另外，暂不支持的那个平台（小宇宙翻页），如果你有意愿打通，非常欢迎你一起来补上。
