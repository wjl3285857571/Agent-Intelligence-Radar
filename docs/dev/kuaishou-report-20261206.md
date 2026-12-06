# 卡A-1 交付报告：快手整家通道（2026-12-06）

任务：AIR 补缺批次 · 卡A-1，快手五条通道（搜索 / 详情 / 评论 / 创作者 / 热榜）。
仓库 `/Users/<user>/Documents/AIR-公开版`，分支 `main`，基线 HEAD `857f4e2`。
本次共 4 个提交（`30a20e3` `84d55e0` `63cbe15` `dc41b23`），**未 push、未发布、未改版本号、未打 tag**。

桥：本机 Ego Lite（`AIR_BRIDGE_BIN=ego-browser`），
`AIR_BROWSER_CMD_KUAISHOU="bash $PWD/examples/browser_bridge/kuaishou.sh"`。
全程游客态（未登录任何快手账号），未代登、未读 cookie、未造 Cookie、未解验证码。

---

## 一、已实测通过（游客态真实取数）

### 1. 精选 / 热榜 `search_kuaishou_hot`（kind: discover）

- 样本：`https://www.kuaishou.com/brilliant`
- 命令：`AIR_BRIDGE_BIN=ego-browser AIR_BROWSER_CMD_KUAISHOU="bash $PWD/examples/browser_bridge/kuaishou.sh" .venv/bin/python -c 'from air.discover.kuaishou import discover_kuaishou_hot; ...'`
- 原始输出（`docs/evidence/kuaishou-runs-20261206.json`，`hot` 段）：

```
hot OK kuaishou_hot count=5
1  @旦正客服9999(O3xhnp7nkz5x2zyw) 的精彩视频  作者 旦正客服9999  赞 17000   播 1045932  https://www.kuaishou.com/short-video/3x2nd8pqfxqvq9q
2  #周深 #刘欢 唱的太好了                      作者 车载音乐🎵、 赞 5200    播 174550
3  就冷一天 风雨雪齐上阵 #起伦说天气 …          作者 主播 起伦   赞 2819    播 184495
4  那咋整 半道买点吧 #我跟辉大爷种地 …          作者 ，大虫儿，刘辉 赞 32000 播 3374523
5  同盟军的好兄弟德昂军200人向缅军投降          作者 宇润吃瓜   赞 1350    播 142291
```

字段：标题 / 链接 / 作者 / 作者 id / 封面 / 点赞 / 播放 / 时长 / 发布时间。
数据来自页面自己发的 `brilliantTypeData`（每次页面加载 20 feeds，本次抓 2 页共 40 feeds，去重后取前 5）。

### 2. 视频详情 `fetch_kuaishou_detail`（kind: fetch）

- 样本：`https://www.kuaishou.com/short-video/3xrw95rkncnshkg`
- 原始输出：

```
detail OK text=37字 author=义沉沉 media.video_urls=1 statistics={'like_count': 9782}
text: 依旧花式大跳加猎奇玩法 #光遇物品动作玩法 #光遇物品大跳 #暮土抽象整活
media: https://k0u6fy3ey38y57zw2409x8c04x1104x1x2xx17z.djvod.ndcimgs.com/bs2/photo-video-mz/5191806155284983873_042d198933ddfbb3_5635_hd15.mp4?…（<video> 元素 currentSrc）
meta: {driver: bash, text_len: 37, elapsed_ms: 7591.88, captured: 5}
```

错误分类已覆盖：`login_required` → NEED_CREDENTIAL、风控 → PLATFORM_BLOCKED、
空正文 → EMPTY_RESULT、非快手 URL → INPUT_ERROR。

### 3. 评论（根级）`fetch_kuaishou_comments`（kind: fetch，与详情分开的独立 action）

- 样本：同上 `3xrw95rkncnshkg`
- 原始输出：

```
comments OK comment_count=312 comments=17 sub_comment_count=0 sub_comments_available=false
首条：幸福得意「这是什`么？动画还是动慢片？」timestamp=1796502369430 like=0
```

每条含 `comment_id / author_id / author / content / timestamp / like_count /
has_sub_comments / sub_comments[]`，`comment_count` 取页面的 `commentCountV2`（312），
根评论取页面自发的 `visionCommentList.rootCommentsV2`（17 条）。

---

## 二、已实现待身份验证（游客态被挡，登录后可验证）

### 4. 关键词搜索 `search_kuaishou`（kind: discover）

- 样本：`https://www.kuaishou.com/search/video?searchKey=AI`
- 实测：桥抓到 **0 条** `/graphql` 响应，页面正文含「登录即可享受更懂你的优质内容」。
- 输出：`search FAIL NEED_CREDENTIAL | login_required:kuaishou_search`（**不是空列表**）。
- 登录态后同一条桥会读页面自发的 `visionSearchPhoto` 并把结果映射成
  Candidate（字段映射已有离线用例覆盖），但**本次没有登录账号，未做登录态实跑**。

### 5. 创作者主页 `fetch_kuaishou_creator`（kind: fetch）

- 样本：`https://www.kuaishou.com/profile/3x5dun6q86m358s`
- 游客态只渲染头部：昵称「义沉沉」/ 快手号「C7770006」/ 简介 / 粉丝 151万；
  作品列表区空白，页面 0 条 graphql。
- 输出：`creator FAIL NEED_CREDENTIAL | login_required:works_list|header=义沉沉`
  —— 已读到的头部带在 reason 里，不返回空作品表。
- 登录态后 `visionProfilePhotoList` 会给作品列表，字段映射（feedRow）已被热榜
  与离线用例覆盖，但**登录态未实跑**。

### 二级评论（卡要求的「含二级评论」）

- 游客态**拿不到**：点「查看更多回复」后页面不发任何请求（点击前后 graphql
  计数不变、DOM 无新增子评论节点，两次实测）。
- 因此 `fetch_kuaishou_comments` 的契约是：root 评论 + **页面已带的**二级评论；
  一条都没有时如实给 `sub_comments_available=false`，不把「登录后才展开」说成
  「这条视频没有回复」。
- 待身份验证：登录态下点开回复是否发请求、payload 里二级评论挂在
  `subComments` 还是独立 data key，需要在登录账号下再测一次（代码已同时兼容
  `subComments` / `subCommentList` 两种字段名）。

---

## 三、降级与原因

| 项 | 结论 | 原因（实测依据） |
|---|---|---|
| 快手游客纯 HTTP | 不可行 | 搜索页 HTTP 200 但 SPA 空壳；`/graphql` 的 visionSearchPhoto 游客直打返回 `{"result":2}`（需签名）——主管已实测，本次未重跑 |
| 搜索（游客） | `NEED_CREDENTIAL` | 浏览器里也是登录墙，页面不发搜索请求 |
| 创作者作品列表（游客） | `NEED_CREDENTIAL` | 同上，只有头部渲染 |
| 二级评论（游客） | 不可达 | 展开回复不发请求 |

---

## 四、验证与计数

- 全量测试：`.venv/bin/python -m pytest tests/ -q` → **1306 passed, 1 skipped（129.21s）**。
  改前基线（HEAD `857f4e2`）为 1288 条收集（1287 passed + 1 skipped）；
  本次新增 19 条（`tests/air/test_kuaishou_discover.py` 10 条 +
  `tests/air/test_kuaishou_fetch.py` 9 条），**用例总数只增不减**。
- 同步修改的两处清点断言（非放宽）：桥脚本数 23→24、注册表 action 清单加五条。
- `air doctor`（带桥环境）：五条快手通道全部 `ok`，探针不启动浏览器：
  ```
  search_kuaishou         | kuaishou_search   | ok | 0.49ms
  search_kuaishou_hot     | kuaishou_hot      | ok | 0.43ms
  fetch_kuaishou_detail   | kuaishou_detail   | ok | 0.43ms
  fetch_kuaishou_comments | kuaishou_comments | ok | 0.57ms
  fetch_kuaishou_creator  | kuaishou_creator  | ok | 0.48ms
  ```

### 真实请求次数记账

| 项 | 计划 | 实际 |
|---|---|---|
| 真实页面加载（浏览器导航） | 每通道 1 次，共 5 次 | **26 次**：可达性探针 14 次（含 3 个 URL 一轮的多页探针）、桥脚本调试/复跑 7 次、交付证据批量跑 5 次 |
| 纯 HTTP 请求 | 0（主管已实测，不重跑） | 0 |
| 写操作 / 登录 / 评论 / 点赞 | 0 | 0（只读页面，唯一交互是点「查看更多回复」触发页面自身逻辑） |

### 实际用的模型

本次**没有调用任何模型**：没有跑蒸馏、没有跑 `air search` 的归纳、没有跑
pipeline。所以「从日志核模型」这一项无记录可核——报告里不写模型名，避免编造。

---

## 五、偏差与未做项（如实记）

1. **「每项一个独立 commit」未能严格做到**：五个能力共用一份桥脚本、一份注册表
   和两份测试文件，按「基础设施 / discover / fetch / docs」拆成 4 个提交
   （`30a20e3` 基础设施 + 五条注册；`84d55e0` 搜索 + 热榜；`63cbe15` 详情 +
   评论 + 创作者；`dc41b23` 文档与证据）。理由：注册表与桥脚本无法按 action
   干净切分，硬拆会产生「注册了但没有实现」的中间态提交。
2. **登录态未实跑**：搜索、创作者作品列表、二级评论三项需要账号，按红线没有
   代登，只做到「游客态如实报 NEED_CREDENTIAL」。
3. **未接 `air search --sources all` 与 pipeline 的 `--source` 列表**：只接了
   `air discover kuaishou|kuaishou-hot` 和 `air fetch <short-video URL>`。
   把快手加进跨平台 `all` 会让默认搜索多一条必然 NEED_CREDENTIAL 的通道，
   需要主管先定口径（要不要把「游客态被墙」的平台放进 all）。
