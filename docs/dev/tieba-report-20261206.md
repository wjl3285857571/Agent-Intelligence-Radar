# 卡 A-2 交付报告：百度贴吧（搜索 / 详情 / 评论）

日期：2026-12-06 ｜ 仓库：`/Users/<user>/Documents/AIR-公开版` ｜ 分支：`main`（未 push）
基线：`1306 passed, 1 skipped`（改前）→ **`1332 passed, 1 skipped`**（改后，新增 26 条用例）

三条通道全部实测通过，无 `NEED_CREDENTIAL`、无假空结果。游客态能拿到的都拿到了，
拿不到的层级（热帖全量楼层）如实标 `login_limited=true` 并给出两个数。

---

## 一、已实测通过

### 1. `search_tieba`（discover）— 游客移动端 JSON

- 样本：关键词「手机」，`https://tieba.baidu.com/mo/q/search/thread?word=手机&pn=0`
- 命令：

  ```
  $ .venv/bin/python -m air discover tieba --query 手机 --limit 5
  ```
- 原始输出（节选，5 条全出）：

  ```
  标题                    | 平台    | 作者        | 时间                   | 链接
  出一下全服最大，这只116紫的全女求单金羊 | tieba | 喜欢小回忆     | 2026-12-05T15:43:26Z | https://tieba.baidu.com/p/11261023001
  [12-06]求助☆买手机被套路      | tieba | 骰子老大无悔    | 2026-12-05T18:37:48Z | https://tieba.baidu.com/p/11261458681
  长期接手机号代绑              | tieba | 零loving   | 2026-12-05T15:38:04Z | https://tieba.baidu.com/p/11261011783
  不小心误操作服了手机版了          | tieba | 阿鲁卡多🌈     | 2026-12-05T17:27:46Z | https://tieba.baidu.com/p/11261287667
  红米手机买哪一款好，大家给点意见。     | tieba | 大胖子只做保安日结 | 2026-12-05T14:46:49Z | https://tieba.baidu.com/p/11260903353
  dropped: {}
  ```
- 结构化字段（Python 层，`docs/evidence/tieba-runs-20261206.json` 第一条）：
  `title / url / author / published_at / metrics{reply_count, like_count, share_count, view_count}`；
  实测该行 `reply_count=109, like_count=81, share_count=2`。
- 计数：**1 次 HTTP 请求**（`http_requests: {"total": 1, "by_host": {"tieba.baidu.com": 1}}`），
  耗时 1.05–1.14 s；接口一次返回 19 条，本地按 `limit` 截断并去重。
- doctor：`search_tieba | tieba_search | ok | 888.14 ms | tieba mobile search JSON returned 19 posts`

### 2. `fetch_tieba_post`（fetch）— 游客态浏览器桥读 `page_pc`

- 样本：`https://tieba.baidu.com/p/11253648576`（手机吧，实测时 `reply_num=38`）
- 命令：

  ```
  $ export AIR_BRIDGE_BIN=ego-browser
  $ export AIR_BROWSER_CMD_TIEBA="bash $PWD/examples/browser_bridge/tieba.sh"
  $ .venv/bin/python -m air fetch 'https://tieba.baidu.com/p/11253648576' --json
  ```
- 原始输出摘要：

  ```
  title: 求三千元左右手机推荐 | author: 混饭吃v个22 | forum: {'id': 153, 'name': '手机'}
  text_len: 125 | images: 2 | reply_count: 38 | login_limited: True
  ```
- 正文原文（125 字，首楼）：

  ```
  我妈荣耀50Pro五年了，后置摄像坏了都舍不得换。
  最近想给她换个手机预算在三千左右，必要可以加几百，256G的就够，要求屏幕好点的，我妹玩我妈手机的伤害小点，然后拍照好点，能用久点的，感谢各位大佬
  现在看了magic9超能版这个怎样？荣耀
  ```
- 图片直链 2 条（`tiebapic.baidu.com/forum/pic/item/...jpg?tbpicau=...`）。
- 计数：1 次页面加载（页面自身发 1 条 `/c/f/pb/page_pc`），耗时 14.26 s。

### 3. `fetch_tieba_comments`（fetch）— 根楼层 + 楼中楼

- 同一样本，同一桥脚本（`AIR_TIEBA_MODE=comments`）
- 原始输出摘要（`docs/evidence/tieba-runs-20261206.json`）：

  ```
  comment_count: 38  (thread.reply_num)
  root_comments: 13
  sub_comment_count: 19   sub_comments_available: true
  login_limited: true
  ```
- 结构样例（节选真实数据）：

  ```
  根楼层 154208676801 作者 个性开放网友「可以换荣耀的X50gt芯片比原来的好，还耐摔1000多」
    └ 楼中楼 154208690944 混饭吃v个22「想换个新款点的\n[吐舌]」
    └ 楼中楼 154208717288 （作者未在 user_list 内，author 为空串）
    └ 楼中楼 154212449674 i师承GSD「回复 \n :\n[黑线]」
  ```
- 计数：1 次页面加载，耗时 17.16 s。
- doctor：`fetch_tieba_post | tieba_post | ok`、`fetch_tieba_comments | tieba_comments | ok`（桥探针只验命令配置，不启动浏览器，与既有浏览器通道同口径）。

### 4. 全量测试

```
$ .venv/bin/python -m pytest tests/ -q
1332 passed, 1 skipped in 111.75s
```

新增用例：`tests/air/test_tieba_discover.py` 11 条 + `tests/air/test_tieba_fetch.py` 15 条 = 26 条，
全部离线（HTTP 层 / 桥命令用假实现顶替，不触网）。

---

## 二、已实现待身份验证

**无。** 三条通道都在游客态实跑通过，不需要登录，也没有被登录墙挡住。

（唯一「没跑到」的分支是**多页评论合并**：`_posts()` 会合并页面发出的多条
`page_pc` 响应并按 pid 去重，离线用例覆盖了，但本次样本 `page.total_page=1`，
没能在真实多页帖上跑一次。见第四节风险。）

---

## 三、降级与原因

| 项 | 状态 | 原因与处置 |
|---|---|---|
| 热帖全量楼层 | **部分降级（如实标注）** | 游客态只展开一部分楼层：实测该帖 `reply_num=38`、页面给 14 楼，DOM 写「登录后查看全部评论内容」。所以 `login_limited=true`，同时给 `comment_count`（38）与 `visible_post_num`（14）两个数，不把「登录才展开」说成「没有回复」。要全量得带登录态浏览器（本卡按红线未代登）。 |
| 帖子详情直连 HTTP | **不可用（已绕过）** | `/p/<tid>` 直连 HTTP 403 + `<title>百度安全验证</title>`；`/c/f/pb/page_pc`、`/c/f/pb/page` 直连返回 `error_code=110001 未知错误`（要 `sign`）。不签名、不重放，改由游客态浏览器读页面自己发的响应。 |
| 二级评论（楼中楼） | **可用** | 页面 payload 自带 `sub_post_list`，实测拿到 19 条，`sub_comments_available=true`。这与快手不同（快手游客态展开回复不发请求），是平台差异，不是实现差异。 |
| `min_interval_ms`（桥通道） | **声明但未强制** | 与既有浏览器通道同口径：并发由 `air/browser/throttle.py` 的 `slot("tieba")` 限（同平台 ≤2），频率未在桥通道里强制。搜索通道的 `min_interval_ms=3000` 是真实生效的（`_limiter_for`）。 |

---

## 四、真实请求次数记账

| 类别 | 计划 | 实际 | 说明 |
|---|---|---|---|
| 通道实跑（每项 1 次） | 3 | 3 项各跑 ≥2 次 | 首次取证 + 修完 `login_limited` 后重跑一次，证据取最后一次 |
| HTTP 搜索请求 | — | **6 次**（`search_tieba`）+ 4 次 curl 探针 | 每次搜索 1 个请求，`http_requests` 计数在证据里 |
| 浏览器页面加载 `/p/<tid>` | — | **9 次** | 3 次结构探针 + 1 次桥脚本直跑 + 4 次取证 + 1 次 `air fetch` CLI |
| 其它 curl 探针（详情接口试错） | — | 13 次 | `/p/`、`/mo/q/m`、`/p/totalComment`、`/p/comment`、`/mo/q/comment`、`/c/f/pb/page(_pc)`、`/f?kw=` 等，全部 403 或 `error_code=110001` |

计数为手工记账（仓库没有对桥内请求埋点，如实说明：浏览器页面内部请求在桥进程里，Python 侧看不见）。

## 五、实际模型

**没有任何模型调用。** 本卡只做通道实现 + 实跑取数：没有跑 `air search`（多平台归纳）、
没有跑 `air distill` / `pipeline`，所以没有 distillation 模型参与。证据里也没有摘要文本，
全部是上游原样字段。日后再跑 `air search` 才会用到模型（配置在 `~/.config/air/config.toml`
的 `[distill].model`，不在本卡范围）。

## 六、提交

```
ed46cce fix(tieba): login_limited 以楼层数为主判据
9bdd39a docs(tieba): 阶段 L 通道状态、README 矩阵与实跑证据
da31c15 feat(tieba): 帖子详情与评论（浏览器桥读页面自发的 page_pc）
1fe15ea feat(tieba): 关键词搜索通道（游客移动端 JSON）
```

未 push、未打 tag、版本仍 `0.3.0`。
