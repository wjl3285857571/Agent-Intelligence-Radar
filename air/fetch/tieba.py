"""百度贴吧帖子详情 / 评论（游客态浏览器桥）。

两条独立能力，共用一个桥脚本 ``tieba.sh``（模式由 ``AIR_TIEBA_MODE`` 选）：

* ``fetch_tieba_post``（通道 ``tieba_post``）— 帖子标题、作者、吧名、首楼正文、
  图片直链、回复数。
* ``fetch_tieba_comments``（通道 ``tieba_comments``）— 根楼层（每条回复）与它
  下面的楼中楼（``sub_post_list``）。

为什么走浏览器桥：2026-12-06 实测 ``https://tieba.baidu.com/p/<tid>`` 直连
是 HTTP 403 + ``<title>百度安全验证</title>``（风控墙），``/c/f/pb/page_pc``
直连要 ``sign``（``error_code=110001 未知错误``）。但真实浏览器里页面自己会发
``/c/f/pb/page_pc``，桥只读那条响应（URL 白名单 ``/c/f/pb/page``），不重建、
不签名、不重放请求、不读 cookie、不代登、不解验证码。

游客态边界（如实标注，不冒充「没有回复」）：页面 DOM 会写
「登录后查看全部评论内容」，``thread.reply_num`` 也可能大于页面实际给的楼层数
（实测 37 回复 vs 13 楼）。这种情况 ``login_limited=true`` 并给出
``visible_post_num`` / ``comment_count`` 两个数，由调用方决定要不要带登录态再取。
"""

import os
import re

from ..bridge import run_bridge
from ..browser.throttle import slot
from ..common import PlatformError, normalize_datetime
from ..errors import ErrorClass
from ..fetch.browser import _command

TIEBA_POST_CHANNEL = "tieba_post"
TIEBA_COMMENTS_CHANNEL = "tieba_comments"

_POST_URL = re.compile(r"^https?://(?:www\.)?tieba\.baidu\.com/p/(\d+)(?:[/?#]|$)")
# 内容块类型：0 = 文本，2 = 表情（c 是表情名），3 = 图片。
_TEXT_BLOCK = 0
_EMOJI_BLOCK = 2
_IMAGE_BLOCK = 3


class TiebaFetchError(PlatformError):
    """贴吧抓取通道的错误（带 AIR 错误分类 + reason）。"""

    def __init__(self, error_class, reason):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        self.reason = reason
        super().__init__(reason)


def post_id(value):
    """``https://tieba.baidu.com/p/<tid>`` → tid，其它输入返回 None。"""
    match = _POST_URL.match((value or "").strip())
    return match.group(1) if match else None


def kind_for_input(value):
    """贴吧帖子 URL → ``"post"``，其它返回 None。"""
    return "post" if post_id(value) else None


def _error_class_from(payload):
    declared = payload.get("error_class")
    if not declared:
        return ErrorClass.UPSTREAM_BROKEN
    try:
        return ErrorClass(declared)
    except ValueError:
        return ErrorClass.UPSTREAM_BROKEN


def _run(url, params, mode, channel_id):
    """跑一次桥；机械失败与声明失败都在这里变成领域错误。"""
    text = (url or "").strip()
    if not post_id(text):
        raise TiebaFetchError(ErrorClass.INPUT_ERROR, f"unsupported_url:{channel_id}")
    params = dict(params or {})
    params.setdefault("command_env", "AIR_BROWSER_CMD_TIEBA")
    command = _command(params)
    env = {**os.environ, "AIR_TIEBA_MODE": mode}
    with slot("tieba"):
        result = run_bridge(
            command, text, timeout=float(params.get("timeout_s", 90)),
            timeout_reason="browser_timeout",
            error=lambda error_class, reason: TiebaFetchError(error_class, reason),
            env=env,
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        raise TiebaFetchError(_error_class_from(payload),
                              payload.get("reason") or "browser_driver_error")
    if result.login_required:
        raise TiebaFetchError(ErrorClass.NEED_CREDENTIAL, f"login_required:{channel_id}")
    if payload.get("blocked"):
        raise TiebaFetchError(ErrorClass.PLATFORM_BLOCKED, "platform_challenge")
    if not result.complete or result.truncated:
        raise TiebaFetchError(ErrorClass.UPSTREAM_BROKEN, "truncated_text")
    pages = payload.get("pages")
    if not isinstance(pages, list) or not all(isinstance(item, dict) for item in pages):
        raise TiebaFetchError(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_results")
    return pages, _dict(payload.get("state")), result.elapsed_ms, command[0]


def _dict(value):
    """非 dict（含 None / list）一律当空 dict，读字段不必到处判类型。"""
    return value if isinstance(value, dict) else {}


def _first_page(pages):
    for page in pages:
        if isinstance(page.get("thread"), dict):
            return page
    return _dict(pages[0]) if pages else {}


def _thread(pages):
    return _dict(_first_page(pages).get("thread"))


def _users(pages):
    """``user_list`` → {author_id: 昵称}（楼层里只给 author_id）。"""
    users = {}
    for page in pages:
        for user in page.get("user_list") or []:
            if isinstance(user, dict) and user.get("id") is not None:
                users[str(user["id"])] = str(user.get("name") or "")
    return users


def _posts(pages):
    """所有页的 ``post_list`` 合并去重（按 pid，保持页面顺序）。"""
    rows, seen = [], set()
    for page in pages:
        for row in page.get("post_list") or []:
            if not isinstance(row, dict):
                continue
            pid = row.get("id")
            if pid is None or str(pid) in seen:
                continue
            seen.add(str(pid))
            rows.append(row)
    return rows


def blocks_text(blocks):
    """内容块 → (纯文本, 图片直链列表)。

    文本块按顺序用换行拼接；表情块写成 ``[表情名]``（``c`` 字段，缺了就丢）；
    图片块只收直链（``origin_src`` / ``big_cdn_src`` / ``cdn_src``）。
    """
    parts, images = [], []
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == _TEXT_BLOCK:
            text = str(block.get("text") or "")
            if text:
                parts.append(text)
        elif kind == _EMOJI_BLOCK:
            name = str(block.get("c") or "")
            if name:
                parts.append(f"[{name}]")
        elif kind == _IMAGE_BLOCK:
            src = (block.get("origin_src") or block.get("big_cdn_src")
                   or block.get("cdn_src") or "")
            if src:
                images.append(str(src))
    return "\n".join(parts).strip(), images


def _post_row(row, users):
    """一条楼层（或楼中楼）→ 结构化评论行。"""
    author_id = row.get("author_id")
    text, images = blocks_text(row.get("content"))
    agree = _dict(row.get("agree"))
    like = agree.get("agree_num")
    return {
        "comment_id": str(row.get("id") or ""),
        "author_id": str(author_id) if author_id is not None else "",
        "author": users.get(str(author_id), ""),
        "content": text,
        "images": images,
        "floor": row.get("floor") if isinstance(row.get("floor"), int) else None,
        "published_at": normalize_datetime(row.get("time"), "epoch"),
        "like_count": like if isinstance(like, int) and not isinstance(like, bool) else None,
        "sub_comments": [],
    }


def _sub_rows(row, users):
    subs = _dict(row.get("sub_post_list")).get("sub_post_list")
    return [_post_row(sub, users) for sub in (subs or []) if isinstance(sub, dict)]


def _login_limited(thread, state, loaded):
    """游客态只看到一部分时返回 True。

    判据以数字为准（``reply_num + 1`` 对得上楼层数就算完整，``reply_num`` 里
    含首楼之外的所有回复）；只有上游不给 ``reply_num`` 时才退回页面的折叠提示。
    不能只看提示：``立即登录`` 这类按钮文案每个页面都有，拿它当判据等于恒为真。
    """
    reply_num = thread.get("reply_num")
    if isinstance(reply_num, int) and not isinstance(reply_num, bool):
        return reply_num + 1 > loaded
    return bool(state.get("login_wall"))


def fetch_tieba_post(url, params):
    """读一条贴吧帖子：标题 / 作者 / 吧 / 首楼正文 + 图片。"""
    pages, state, elapsed_ms, driver = _run(url, params, "post", TIEBA_POST_CHANNEL)
    thread = _thread(pages)
    page = _first_page(pages)
    first = _dict(page.get("first_floor"))
    users = _users(pages)
    text, images = blocks_text(first.get("content"))
    title = str(thread.get("title") or first.get("title") or "").strip()
    if not text and not title:
        raise TiebaFetchError(ErrorClass.EMPTY_RESULT, "empty_post_text")
    forum = _dict(page.get("forum"))
    author = _dict(thread.get("author"))
    posts = _posts(pages)
    reply_num = thread.get("reply_num")
    visible = thread.get("valid_post_num")
    loaded = 1 + len(posts)
    return {
        "url": url,
        "final_url": state.get("final_url") or url,
        "tid": post_id(url) or "",
        "title": title,
        "text": text,
        "text_source": "first_floor",
        "images": images,
        "author": str(author.get("name") or users.get(str(first.get("author_id")), "")),
        "author_id": str(first.get("author_id") or ""),
        "forum": {"id": forum.get("id"), "name": str(forum.get("name") or "")},
        "reply_count": reply_num if isinstance(reply_num, int) else None,
        "visible_post_num": visible if isinstance(visible, int) else loaded,
        "floor_count": loaded,
        "created_at": normalize_datetime(thread.get("create_time"), "epoch"),
        # 游客态只看到一部分楼层时如实标出来，不假装是整条帖子。
        "login_limited": _login_limited(thread, state, loaded),
        "complete": True,
        "meta": {
            "driver": driver,
            "text_len": len(text),
            "elapsed_ms": elapsed_ms,
            "captured": len(pages),
            "body_len": state.get("body_len", 0),
        },
    }


def fetch_tieba_comments(url, params):
    """读一条贴吧帖子的根楼层 + 楼中楼（游客态能拿到多少给多少）。"""
    pages, state, elapsed_ms, driver = _run(url, params, "comments", TIEBA_COMMENTS_CHANNEL)
    thread = _thread(pages)
    users = _users(pages)
    comments = []
    for row in _posts(pages):
        comment = _post_row(row, users)
        comment["sub_comments"] = _sub_rows(row, users)
        comments.append(comment)
    if not comments:
        if state.get("login_wall"):
            raise TiebaFetchError(ErrorClass.NEED_CREDENTIAL, "login_required:tieba_comments")
        raise TiebaFetchError(ErrorClass.EMPTY_RESULT, "no_comments")
    sub_total = sum(len(comment["sub_comments"]) for comment in comments)
    reply_num = thread.get("reply_num")
    return {
        "url": url,
        "final_url": state.get("final_url") or url,
        "tid": post_id(url) or "",
        "title": str(thread.get("title") or ""),
        "comment_count": reply_num if isinstance(reply_num, int) else None,
        "comments": comments,
        "sub_comment_count": sub_total,
        # 楼中楼：页面 payload 里带了就有，没带就是游客态没展开。
        "sub_comments_available": sub_total > 0,
        "login_limited": _login_limited(thread, state, len(comments)),
        "complete": True,
        "meta": {
            "driver": driver,
            "elapsed_ms": elapsed_ms,
            "captured": len(pages),
            "root_comments": len(comments),
        },
    }
