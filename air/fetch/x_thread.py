"""X 串文与长文补全通道：免登录 syndication + 未登录状态页 HTML。

串文思路与早期改写来源为 nyanshiba 的 muse-tan（MIT），以下注明出处与许可。

    来源仓库：https://github.com/nyanshiba/muse-tan
    原始文件：workspace/custom-connectors/custom.x_thread/bin/x_thread.py
    上游来源：nyanshiba 的 OpenCode 插件 `x-thread`
              https://github.com/nyanshiba/harness-bonsai
              （.config/opencode/plugins/x-thread/
               https://github.com/nyanshiba/harness-bonsai/tree/main/.config/opencode/plugins/x-thread）

    Copyright (c) 2026 nyanshiba
    MIT License（许可全文见仓库 LICENSE）

移植范围（参考其实现）：上行到根的父帖回溯、候选 ID 抓取与逐条 syndication
验真、作者自回复/他人回复的分流、note 帖全文找回与 t.co 展开、Article 帖
content_state 逐块重建（含标题层级与代码块拼接规则）。

AIR 侧自写部分：可注入传输（离线 fixture 测试）、请求预算记账（串行、单次
构建上限，超限如实标注）、错误类映射到 AIR 的七类错误、纯文本渲染（供蒸馏）、
完整度诊断字段（chain_ok / uncompleted_longform / tco_remaining 等）。

全程免登录、不读 cookie、不带任何凭据；请求串行，单帖为单位，不批量爬取、
不轮询（上游作者的用法边界）。
"""

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import unescape as html_unescape
from urllib.parse import parse_qs, urlparse

from ..common import PlatformError, note_http_request
from ..errors import ErrorClass

CHANNEL_ID = "x_thread"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
CDN_HOST = "cdn.syndication.twimg.com"
SYND_PATH = "/tweet-result?id={post_id}&lang=en&token=0"

MAX_HOPS = 12
MAX_UP_POSTS = 500
DEFAULT_TIMEOUT_S = 20.0

STATUS_URL = re.compile(
    r"https?://(?:www\.|mobile\.|m\.)?(?:x|twitter)\.com/([^/]+)/status(?:es)?/(\d+)"
)
# Article 的两种形态：短链 x.com/i/article/<id> 与正规形态 x.com/<screen_name>/article/<id>。
# 短链没有作者段，group(1) 为 None。
ARTICLE_URL = re.compile(
    r"https?://(?:www\.|mobile\.|m\.)?(?:x|twitter)\.com/(?:i|([A-Za-z0-9_]+))/article/(\d+)"
)
MIRROR_HOST = re.compile(r"^(?:api\.)?(?:fxtwitter|vxtwitter)\.com$")
BARE_ID = re.compile(r"\d{5,25}")
REST_ID_RE = re.compile(r'\\?"rest_id\\?":\\?"(\d{19})\\?"')
CONVERSATION_RE = re.compile(r"conversationthread-(\d{19})")
FALLBACK_ID_RE = re.compile(r"\b2\d{18}\b")
TEXT_RE = re.compile(r'"text":"((?:[^"\\]|\\.)*)"')
EXPANDED_RE = re.compile(
    r'"expanded_url":"((?:[^"\\]|\\.)*)"[^{}]{0,240}?"url":"((?:[^"\\]|\\.)*)"'
)
TCO_RE = re.compile(r"https://t\.co/\w+")


class XThreadError(PlatformError):
    """失败带上 AIR 错误类，交由 registry 的熔断与回退处理。"""

    def __init__(self, error_class, reason, *, diagnostics=None):
        self.error_class = (error_class.value if isinstance(error_class, ErrorClass)
                            else str(error_class))
        self.diagnostics = dict(diagnostics or {})
        super().__init__(reason)


class RequestBudgetExhausted(RuntimeError):
    """本次构建的请求预算（max_requests）已用完，不再发出任何请求。"""


# --------------------------------------------------------------------------
# 目标解析
# --------------------------------------------------------------------------

def article_target(url):
    """Return ``(author_or_None, article_id)`` for an X Article link, else None.

    接受 ``x.com/i/article/<id>`` 短链与 ``x.com/<screen_name>/article/<id>``。
    Article id **不是**推文 id（syndication 对它返回 404），它只能定位文章本身。
    """
    if not isinstance(url, str):
        return None
    match = ARTICLE_URL.search(url)
    return (match.group(1), match.group(2)) if match else None


def parse_target(url):
    """Return ``(author_or_None, post_id)`` for the accepted URL shapes, else None.

    接受：x.com/twitter.com 状态链（含 www./mobile./m. 与 /statuses/）、
    fxtwitter/vxtwitter 镜像链、publish.twitter.com oembed 包装链、裸帖子 ID、
    以及 X Article 的两种链接形态（``/i/article/<id>`` 与 ``/<name>/article/<id>``，
    返回的是 article id，不是推文 id）。
    """
    if not isinstance(url, str):
        return None
    match = STATUS_URL.search(url)
    if match:
        return match.group(1), match.group(2)
    article = article_target(url)
    if article is not None:
        return article
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.hostname and MIRROR_HOST.match(parsed.hostname):
        match = re.match(r"^/([^/]+)/status(?:es)?/(\d+)", parsed.path)
        return (match.group(1), match.group(2)) if match else None
    if parsed.hostname == "publish.twitter.com":
        inner = parse_qs(parsed.query).get("url", [None])[0]
        if inner:
            match = STATUS_URL.search(inner)
            if match:
                return match.group(1), match.group(2)
        return None
    stripped = url.strip()
    if BARE_ID.fullmatch(stripped):
        return None, stripped
    return None


def id_cmp_key(post_id):
    """雪花 ID 的排序键：先比长度再比字典序（与参考实现逐位一致）。"""
    return (len(post_id), post_id)


# --------------------------------------------------------------------------
# 传输层（可注入：测试用离线 fixture 替换，不触网）
# --------------------------------------------------------------------------

class XThreadTransport:
    """串行、免凭据的 HTTPS 传输，自带出站台账。"""

    def __init__(self, timeout_s=DEFAULT_TIMEOUT_S):
        self.timeout_s = float(timeout_s)
        self.requests = []

    def _get(self, url, accept):
        record = {"at": datetime.now(timezone.utc).isoformat(), "url": url.split("&token=")[0],
                  "status": None, "bytes": 0}
        self.requests.append(record)
        request = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT, "Accept": accept, "Accept-Language": "en"})
        try:
            note_http_request(request.full_url)
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                body = response.read()
                record["status"] = response.status
                record["bytes"] = len(body)
                return response.status, (response.headers.get("content-type") or ""), body
        except urllib.error.HTTPError as exc:
            record["status"] = exc.code
            record["error"] = f"http_{exc.code}"
            try:
                exc.close()
            except Exception:  # pragma: no cover - 关闭失败不影响分类
                pass
            return exc.code, "", b""
        except (OSError, ValueError) as exc:
            # URLError / socket.timeout / TLS 失败都落在 OSError 上
            record["status"] = "error"
            record["error"] = type(exc).__name__
            return None, "", b""

    def get_json(self, post_id):
        """单帖 syndication。返回 payload / {"__status": ...} / None（传输失败）。"""
        status, _content_type, body = self._get(
            f"https://{CDN_HOST}" + SYND_PATH.format(post_id=post_id), "application/json")
        if status is None:
            return None
        if status != 200:
            return {"__status": status}
        text = body.decode("utf-8", "replace")
        if len(text) <= 2:
            return {"__status": "empty"}
        try:
            data = json.loads(text)
        except ValueError:
            return None
        if (not isinstance(data, dict) or not isinstance(data.get("id_str"), str)
                or not data["id_str"].isdigit()):
            return None
        return data

    def get_page(self, post_id, author):
        """未登录状态页 HTML；失败返回空串（页面只用于补全与索引）。"""
        status, content_type, body = self._get(
            f"https://x.com/{author}/status/{post_id}",
            "text/html,application/xhtml+xml,*/*;q=0.8")
        if status != 200:
            return ""
        lowered = (content_type or "").lower()
        if lowered and "html" not in lowered:
            return ""
        return body.decode("utf-8", "replace")


class _Session:
    """在传输外再套一层请求预算：串行、计数、超限即停（不再发出请求）。"""

    def __init__(self, transport, max_requests=None):
        self.transport = transport
        self.max_requests = int(max_requests) if max_requests else None
        self.count = 0

    def _spend(self):
        if self.max_requests is not None and self.count >= self.max_requests:
            raise RequestBudgetExhausted()
        self.count += 1

    def json(self, post_id):
        self._spend()
        if not re.fullmatch(r"[0-9]{1,25}", str(post_id)):
            return {"__status": "invalid_id"}
        data = self.transport.get_json(post_id)
        if data is None or isinstance(data, dict) and "__status" in data:
            return data
        if not valid_post(data, post_id):
            return {"__status": "invalid_payload"}
        return data

    def page(self, post_id, author):
        self._spend()
        return self.transport.get_page(post_id, author)


# --------------------------------------------------------------------------
# 单帖整形
# --------------------------------------------------------------------------

def valid_post(data, post_id):
    """Reject login shells, empty successes and results for a different post."""
    return (isinstance(data, dict) and data.get("id_str") == post_id
            and bool((isinstance(data.get("text"), str) and data["text"].strip())
                     or (isinstance(data.get("article"), dict) and data["article"].get("title"))))


def _note_text(payload):
    node = payload.get("note_tweet")
    for key in ("note_tweet_results", "result"):
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    full = node.get("text") if isinstance(node, dict) else None
    original = payload.get("text") or ""
    if (isinstance(full, str) and len(full) > len(original)
            and _norm(full).startswith(_note_key(original))):
        return full
    return None


def links_of(payload):
    out = []
    entities = (payload or {}).get("entities") or {}
    for entry in list(entities.get("urls") or []) + list(entities.get("media") or []):
        if not isinstance(entry, dict):
            continue
        expanded = entry.get("expanded_url") or entry.get("media_url_https")
        if entry.get("url") and expanded:
            out.append({"tco": entry["url"], "url": expanded})
    return out


def to_post(payload):
    """把 syndication payload 整形成本模块内部使用的帖子记录。"""
    quoted_raw = (payload or {}).get("quoted_tweet") or {}
    quotes = []
    if quoted_raw.get("id_str"):
        quotes.append({
            "id": str(quoted_raw["id_str"]),
            "author": (quoted_raw.get("user") or {}).get("screen_name") or "?",
            "favorite_count": (quoted_raw.get("favorite_count")
                               if isinstance(quoted_raw.get("favorite_count"), int) else None),
            "text": quoted_raw.get("text") or "",
            "links": links_of(quoted_raw),
        })
    article = (payload or {}).get("article") or {}
    return {
        "id": payload["id_str"],
        "author": str((payload.get("user") or {}).get("screen_name") or "?"),
        "created_at": payload.get("created_at"),
        "favorite_count": (payload.get("favorite_count")
                           if isinstance(payload.get("favorite_count"), int) else None),
        "text": payload.get("text") or "",
        "is_note": "note_tweet" in payload,
        "is_article": bool(article),
        "article_title": article.get("title"),
        "article_preview": article.get("preview_text"),
        "full_text": _note_text(payload),
        "parent": str(payload.get("in_reply_to_status_id_str") or "") or None,
        "quotes": quotes,
        "links": links_of(payload),
    }


# --------------------------------------------------------------------------
# 页面内嵌数据：候选 ID / note 全文 / article 正文
# --------------------------------------------------------------------------

def candidates_in(page_html, known, min_id):
    """页面里出现的帖子 ID，按雪花序升序，过滤掉已知与不新的。"""
    primary = REST_ID_RE.findall(page_html) + CONVERSATION_RE.findall(page_html)
    found = list(dict.fromkeys(primary))
    if not found:
        found = list(dict.fromkeys(FALLBACK_ID_RE.findall(page_html)))
    return sorted((value for value in found
                   if id_cmp_key(value) > id_cmp_key(min_id) and value not in known),
                  key=id_cmp_key)


_WHITESPACE = re.compile(r"\s+")


def _norm(text):
    return _WHITESPACE.sub(" ", text).strip()


def _json_str(raw):
    try:
        value = json.loads(f'"{raw}"')
        return value if isinstance(value, str) else None
    except ValueError:
        return None


def _unescape_page(page_html):
    return page_html.replace('\\"', '"').replace("\\\\", "\\")


def _embedded_texts(page_html):
    out = []
    for match in TEXT_RE.finditer(_unescape_page(page_html)):
        value = _json_str(match.group(1))
        if value is not None:
            out.append(value)
    return out


def _note_key(text):
    normalized = _norm(text)
    normalized = re.sub(r"\s*https?://t\.co/\w+\s*$", "", normalized, flags=re.I)
    normalized = re.sub(r"…\s*$", "", normalized).strip()
    return normalized[:120]


def note_full_text(page_html, truncated):
    """note 帖：从页面内嵌数据里找回被 syndication 截断的全文。"""
    candidates = [text for text in _embedded_texts(page_html)
                  if len(text) > len(truncated) + 20]
    if not candidates:
        return None
    key = _note_key(truncated)
    if not key:
        return None
    matching = [text for text in candidates if _norm(text).startswith(key)]
    if not matching:
        return None
    return max(matching, key=len)


def links_from_html(page_html):
    """页面内嵌的 t.co -> 真实链接映射（note 帖补全后用它展开）。"""
    unescaped = _unescape_page(page_html)
    out, seen = [], set()
    for match in EXPANDED_RE.finditer(unescaped):
        expanded = _json_str(match.group(1))
        tco = _json_str(match.group(2))
        if expanded is None or tco is None or not tco.startswith("https://t.co/"):
            continue
        if tco in seen:
            continue
        seen.add(tco)
        out.append({"tco": tco, "url": expanded})
    return out


def _extract_json_array(text, start):
    """从 text[start] == '[' 起做带字符串感知的括号配对，返回解析结果或 None。"""
    depth, in_string, escaped = 0, False, False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:index + 1])
                except ValueError:
                    return None
    return None


def article_code_blocks(page_html):
    """Article 里的代码块渲染成 x-article-code div，按出现顺序取纯文本。"""
    unescaped = _unescape_page(page_html)
    codes = []
    for match in re.finditer(r'class="x-article-code group', unescaped):
        pre_start = unescaped.find("<pre", match.start())
        if pre_start < 0:
            continue
        pre_end = unescaped.find("</pre>", pre_start)
        if pre_end < 0:
            continue
        text = html_unescape(re.sub(r"<[^>]+>", "", unescaped[pre_start:pre_end])).strip()
        if text and text not in codes:
            codes.append(text)
    return codes


def _content_state_blocks(page_html):
    """页面内嵌的 Article ``content_state.blocks``；不存在或解析不出就返回 None。"""
    unescaped = _unescape_page(page_html)
    index = unescaped.find('"content_state"')
    if index < 0:
        return None
    blocks_index = unescaped.find('"blocks":', index)
    if blocks_index < 0:
        return None
    start = unescaped.find("[", blocks_index)
    if start < 0:
        return None
    blocks = _extract_json_array(unescaped, start)
    return blocks if isinstance(blocks, list) and blocks else None


def page_has_content(page_html, truncated=""):
    """状态页里是否真的带正文数据（登录引导壳、空框架页都是 False）。

    判据只有两条：内嵌了非空的 Article ``content_state.blocks``，或页面里的
    内嵌文本比 syndication 的截断正文长出 20 字以上（note 全文）。只看「有没有
    数据」，不看解析是否成功 —— 它与 ``start_page_ok``（导航是否拿到 HTML）
    是两件事。普通短帖本来就没有长文正文，值为 False 不代表抓取异常。
    """
    if not page_html:
        return False
    if _content_state_blocks(page_html):
        return True
    return any(len(text) > len(truncated) + 20 for text in _embedded_texts(page_html))


def article_full_text(page_html, title, preview):
    """Article 帖：按 content_state 内容块顺序重建正文（标题层级照参考实现）。"""
    blocks = _content_state_blocks(page_html)
    if not blocks:
        return None
    parts = []  # ("text", str) 或 ("atomic", None)：保留占位以决定代码块位置
    for block in blocks:
        if not isinstance(block, dict):
            continue
        block_type = block.get("type") or "unstyled"
        text = block.get("text") or ""
        if block_type == "atomic":
            parts.append(("atomic", None))
            continue
        if not text.strip():
            continue
        parts.append(("text", f"## {text}" if block_type.startswith("header") else text))
    texts = [value for kind, value in parts if kind == "text"]
    if not texts:
        return None
    if preview:
        plain = re.sub(r"^## ", "", "\n\n".join(texts), flags=re.M)
        if not _norm(plain).startswith(_norm(preview)[:40]):
            return None
    # 代码块插入规则照参考实现：恰好一个时放在最后一个 atomic 占位处
    # （通常就是「把这段提示词粘进去」的位置）；多个时按序追加在末尾，不猜位置。
    codes = article_code_blocks(page_html)
    atomic_at = [position for position, (kind, _value) in enumerate(parts) if kind == "atomic"]
    if len(codes) == 1 and atomic_at:
        parts[atomic_at[-1]] = ("text", f"```\n{codes[0]}\n```")
    elif codes:
        for code in codes:
            parts.append(("text", f"```\n{code}\n```"))
    body = "\n\n".join(value for kind, value in parts if kind == "text")
    if title and _norm(title) not in _norm(body):
        body = f"# {title}\n\n{body}"
    return body


def expand_links(text, links):
    out = text
    for link in sorted(links, key=lambda item: -len(item["tco"])):
        if link["tco"] in out:
            out = out.replace(link["tco"], link["url"])
    return out


ARTICLE_PREVIEW_NOTE = "本文为 X Article，未登录只能取到预览，正文未取到。"
ARTICLE_URL_REASON = "article_url_without_carrying_post"


def article_preview_text(post):
    """Article 正文没补上时的诚实降级：标题 + 预览 + 一句说明（不假装重建成功）。"""
    lines = []
    title = post.get("article_title")
    if title:
        lines.extend([f"# {title}", ""])
    lines.append(f"> {ARTICLE_PREVIEW_NOTE}")
    preview = (post.get("article_preview") or "").strip()
    if preview:
        lines.extend(["", preview])
    return "\n".join(lines)


def post_text(post):
    if post.get("full_text"):
        body = post["full_text"]
    elif post.get("content_missing"):
        body = article_preview_text(post)
    else:
        body = post["text"]
    return expand_links(body, post["links"])


# --------------------------------------------------------------------------
# 串文组装
# --------------------------------------------------------------------------

@dataclass
class Thread:
    start_id: str
    posts: list = field(default_factory=list)
    ancestors: list = field(default_factory=list)
    replies: list = field(default_factory=list)
    quoted: list = field(default_factory=list)
    excluded: int = 0
    start_page_ok: bool = True
    page_has_content: bool = False
    uncompleted_longform: int = 0
    budget_exhausted: bool = False
    probes_truncated: bool = False
    up_truncated: bool = False
    replies_enabled: bool = True
    unresolved_quotes: int = 0
    unavailable_posts: int = 0


def _adopt(thread, post, known):
    """作者本人的自回复进正文；他人回复进独立分区；其余计入 excluded。"""
    if post["author"].casefold() == thread.posts[0]["author"].casefold():
        if post["parent"] and any(item["id"] == post["parent"] for item in thread.posts):
            thread.posts.append(post)
            known.add(post["id"])
            return True
    elif thread.replies_enabled and any(
            item["id"] == post["parent"] for item in thread.posts + thread.replies):
        thread.replies.append(post)
        known.add(post["id"])
        return False
    thread.excluded += 1
    known.add(post["id"])
    return False


def _probe(thread, ids, known, session, max_probe):
    added = 0
    selected = ids if max_probe is None else ids[:int(max_probe)]
    if max_probe is not None and len(ids) > len(selected):
        thread.probes_truncated = True
    for post_id in selected:
        try:
            payload = session.json(post_id)
        except RequestBudgetExhausted:
            thread.budget_exhausted = True
            return added
        if not payload or "__status" in payload:
            thread.unavailable_posts += 1
            thread.excluded += 1
            known.add(post_id)
            continue
        if _adopt(thread, to_post(payload), known):
            added += 1
    return added


def build_thread(start_id, transport, *, max_hops=MAX_HOPS, max_probe=None,
                 max_requests=None, include_replies=True):
    """从任一条帖子 ID 出发，组装整条作者串文（含长文补全）。"""
    thread = Thread(start_id, replies_enabled=include_replies)
    known = set()
    pages = {}
    session = _Session(transport, max_requests)

    def load_page(post_id, author):
        key = f"{author}/{post_id}"
        if key in pages:
            return pages[key]
        try:
            page = session.page(post_id, author)
        except RequestBudgetExhausted:
            thread.budget_exhausted = True
            return ""
        pages[key] = page
        return page

    # 功能一（上行）：顺着父帖指针回溯到根。
    current = start_id
    first = True
    start_http_status = None
    while current and current not in known and len(thread.posts) < MAX_UP_POSTS:
        known.add(current)
        try:
            payload = session.json(current)
        except RequestBudgetExhausted:
            thread.budget_exhausted = True
            break
        if payload is None:
            if first:
                raise XThreadError(
                    ErrorClass.UPSTREAM_BROKEN,
                    "syndication_unreachable",
                    diagnostics={"syndication_http_status": None},
                )
            thread.unavailable_posts += 1
            break
        if "__status" in payload:
            if first:
                start_http_status = payload["__status"]
            else:
                thread.unavailable_posts += 1
            thread.excluded += 1
            break
        thread.posts.append(to_post(payload))
        first = False
        current = thread.posts[-1]["parent"]
    # 触到上行帖数上限就如实标记：这条链到此为止，未必回溯到根。chain_ok 只
    # 检查已抓到的帖是否首尾相接，不会因为截断变成 False，所以必须单独标。
    if current and len(thread.posts) >= MAX_UP_POSTS:
        thread.up_truncated = True
    if not thread.posts:
        diag = {"syndication_http_status": start_http_status}
        if start_http_status == 403:
            raise XThreadError(
                ErrorClass.PLATFORM_BLOCKED,
                "start_post_unavailable (syndication HTTP 403: egress blocked)",
                diagnostics=diag,
            )
        if start_http_status == 429:
            raise XThreadError(
                ErrorClass.RATE_LIMITED,
                "start_post_unavailable (syndication HTTP 429)",
                diagnostics=diag,
            )
        if start_http_status not in (404, 410):
            raise XThreadError(
                ErrorClass.UPSTREAM_BROKEN,
                f"start_post_unavailable (syndication status {start_http_status})",
                diagnostics=diag,
            )
        detail = (
            f"start_post_unavailable (syndication HTTP {start_http_status})"
            if start_http_status is not None
            else "start_post_unavailable"
        )
        raise XThreadError(ErrorClass.EMPTY_RESULT, detail, diagnostics=diag)
    thread.posts.sort(key=lambda item: id_cmp_key(item["id"]))

    # 起始帖到根之间的他人帖：从正文里摘出来，单独成区。
    root_author = thread.posts[0]["author"].casefold()
    thread.ancestors = [item for item in thread.posts if item["author"].casefold() != root_author]
    if thread.ancestors:
        thread.posts = [item for item in thread.posts if item["author"].casefold() == root_author]

    # 起始帖的状态页只导航一次，供下行种子、回复枚举与长文补全共用。
    start_post = (next((item for item in thread.posts if item["id"] == start_id), None)
                  or next((item for item in thread.ancestors if item["id"] == start_id), None))
    start_page = load_page(start_id, start_post["author"]) if start_post else ""
    thread.start_page_ok = bool(start_page)
    # 导航成功 ≠ 页面里有正文：登录引导壳也能拿到 200 和非空 HTML。
    thread.page_has_content = page_has_content(start_page, (start_post or {}).get("text") or "")

    # 功能一（下行）：从最新帖的页面捞候选 ID，逐条 syndication 验真。
    for _hop in range(int(max_hops)):
        if not thread.posts or thread.budget_exhausted:
            break
        newest = max(thread.posts, key=lambda item: id_cmp_key(item["id"]))["id"]
        # 每个页面只导航一次（同一页缓存复用），不重试、不轮询：薄页面就让下行
        # 停在这里，由完整度说明如实标注，而不是反复打同一个页面。
        page_html = load_page(newest, thread.posts[0]["author"])
        candidates = candidates_in(page_html, known, newest)
        if not candidates:
            break
        added = _probe(thread, candidates, known, session, max_probe)
        if not added or thread.budget_exhausted:
            break

    # 功能二：起始页上可见的他人回复（下限口径，页面不登录只暴露这些）。
    if include_replies and start_page and not thread.budget_exhausted:
        _probe(thread, candidates_in(start_page, known, "0"), known, session, max_probe)

    # 功能四：长文补全（note 帖找全文，Article 帖按内容块重建）。
    # 页面已在缓存里的帖不收请求费：即使预算刚好用尽，也照常补全；
    # 只有「需要新导航」的帖才因预算耗尽记未补全。
    for post in thread.posts:
        if post["full_text"]:
            continue
        if post["is_article"] or post["is_note"]:
            if thread.budget_exhausted and f"{post['author']}/{post['id']}" not in pages:
                post["content_missing"] = post["is_article"]
                thread.uncompleted_longform += 1
                continue
        if post["is_article"]:
            page_html = load_page(post["id"], post["author"])
            full = article_full_text(page_html, post["article_title"], post["article_preview"])
            if full:
                post["full_text"] = full
            else:
                # 正文拿不到就降级成「标题 + 预览 + 一句说明」，不假装重建成功。
                post["content_missing"] = True
                thread.uncompleted_longform += 1
            continue
        if not post["is_note"]:
            continue
        page_html = load_page(post["id"], post["author"])
        full = note_full_text(page_html, post["text"])
        if full and len(full) > len(post["text"]):
            post["full_text"] = full
            seen = {link["tco"] for link in post["links"]}
            for link in links_from_html(page_html):
                if link["tco"] not in seen:
                    post["links"].append(link)
        else:
            thread.uncompleted_longform += 1

    thread.posts.sort(key=lambda item: id_cmp_key(item["id"]))
    thread.replies.sort(key=lambda item: id_cmp_key(item["id"]))

    # 功能三：引用帖逐层跟进，直到没有新的引用。
    # 按发现次序跟随引用。串内已有的帖子不再请求，环与共享引用只处理一次。
    seen = {post["id"] for post in thread.posts}
    pending = [(post["id"], quote) for post in thread.posts for quote in post["quotes"]]
    for parent_id, quote in pending:
        quote_id = quote["id"]
        if quote_id in seen:
            continue
        seen.add(quote_id)
        payload = None
        if not thread.budget_exhausted:
            try:
                payload = session.json(quote_id)
            except RequestBudgetExhausted:
                thread.budget_exhausted = True
        if not payload or "__status" in payload:
            thread.unresolved_quotes += 1
        else:
            target = to_post(payload)
            if (target["is_article"] or target["is_note"]) and not target["full_text"]:
                page = load_page(quote_id, target["author"])
                if target["is_article"]:
                    target["full_text"] = article_full_text(
                        page, target["article_title"], target["article_preview"])
                    target["content_missing"] = not target["full_text"]
                else:
                    target["full_text"] = note_full_text(page, target["text"])
                if not target["full_text"]:
                    thread.unresolved_quotes += 1
            quote = {**quote, "author": target["author"], "text": post_text(target),
                     "favorite_count": target["favorite_count"], "links": target["links"]}
            pending.extend((quote_id, nested) for nested in target["quotes"])
        thread.quoted.append({**quote, "quote_of": parent_id})

    return thread


# --------------------------------------------------------------------------
# 渲染与诊断
# --------------------------------------------------------------------------

def render_text(thread):
    """把组装结果渲染成可直接进蒸馏的纯文本（Markdown 分节）。"""
    lines = []
    if thread.posts:
        author = thread.posts[0].get("author") or "?"
        lines.append(f"@{author} 的 X 串文，共 {len(thread.posts)} 帖"
                     f"（根帖 {thread.posts[0]['id']}，起始帖 {thread.start_id}）")
        lines.append("")
    for index, post in enumerate(thread.posts, 1):
        lines.append(f"[{index}] {post['id']} · {post.get('created_at') or '时间未知'}")
        lines.append(post_text(post))
        lines.append("")
    if thread.quoted:
        lines.append(f"## 引用帖（{len(thread.quoted)} 条）")
        for quote in thread.quoted:
            lines.append(f"- {quote['id']} · @{quote['author']} · 被 {quote['quote_of']} 引用")
            lines.append(f"  {expand_links(quote['text'], quote['links']).replace(chr(10), ' ')}")
        lines.append("")
    if thread.ancestors:
        lines.append(f"## 起始帖到根之间的他人帖（{len(thread.ancestors)} 条）")
        for post in thread.ancestors:
            lines.append(f"- {post['id']} · @{post['author']} · {post.get('created_at') or '时间未知'}"
                         f" → {post['parent'] or '-'}")
            lines.append(f"  {post_text(post).replace(chr(10), ' ')}")
        lines.append("")
    if thread.replies:
        lines.append(f"## 他人回复（{len(thread.replies)} 条 · 未登录页面只暴露这些，"
                     "是下限不是全量）")
        for post in thread.replies:
            lines.append(f"- {post['id']} · @{post['author']} · {post.get('created_at') or '时间未知'}"
                         f" → {post['parent']}")
            lines.append(f"  {post_text(post).replace(chr(10), ' ')}")
        lines.append("")
    notes = thread_notes(thread)
    if notes:
        lines.append("## 完整度说明")
        lines.extend(f"- {note}" for note in notes)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def thread_notes(thread):
    notes = []
    if not thread.start_page_ok:
        notes.append("起始帖的状态页没抓到：后续自回复、他人回复与长文补全可能缺失；"
                     "上面正文来自 syndication，各自完整但未必是全串。")
    elif not thread.page_has_content and thread.uncompleted_longform:
        notes.append("起始页导航成功，但页面里没有正文数据（登录引导壳或空框架页）："
                     "长文正文只能给到标题与预览，缺失已计入未补全长文数。")
    if thread.uncompleted_longform:
        notes.append(f"{thread.uncompleted_longform} 篇长文（note/Article）没能从页面补全，"
                     "其正文可能被截断。")
    if thread.replies:
        notes.append("他人回复只包含公开页面在未登录状态下展示的部分，条数是下限、不是全量。")
    if thread.unresolved_quotes:
        notes.append(f"{thread.unresolved_quotes} 条引用未能核对全文，只保留公开片段。")
    if thread.unavailable_posts:
        notes.append(f"{thread.unavailable_posts} 条父帖或候选帖无法验证，串文可能不全。")
    if thread.budget_exhausted:
        notes.append("本次构建的请求预算已耗尽，抓取提前停止；串文或回复可能有缺。")
    if thread.probes_truncated:
        notes.append("候选帖验真按单次上限截断，可能有自回复未纳入；条数可能少于实际。")
    if thread.up_truncated:
        notes.append(f"父链超过 {MAX_UP_POSTS} 帖上限，可能未回溯到根。")
    return notes


def thread_diagnostics(thread, text):
    chain_ok = all(
        position == 0 or any(item["id"] == post["parent"] for item in thread.posts)
        for position, post in enumerate(thread.posts)
    )
    return {
        "chain_ok": chain_ok,
        "start_included": any(post["id"] == thread.start_id for post in
                              thread.posts + thread.ancestors + thread.replies),
        "start_page_ok": thread.start_page_ok,
        "page_has_content": thread.page_has_content,
        "posts": len(thread.posts),
        "replies": len(thread.replies),
        "replies_enabled": thread.replies_enabled,
        "unresolved_quotes": thread.unresolved_quotes,
        "unavailable_posts": thread.unavailable_posts,
        "ancestors": len(thread.ancestors),
        "start_article_missing": any(post["id"] == thread.start_id and post.get("content_missing")
                                     for post in thread.posts),
        "replies_are_floor": bool(thread.replies),
        "quoted": len(thread.quoted),
        "notes_completed": sum(1 for post in thread.posts if post.get("full_text")),
        "uncompleted_longform": thread.uncompleted_longform,
        "content_missing": bool(thread.uncompleted_longform),
        "tco_remaining": len(TCO_RE.findall(text)),
        "excluded": thread.excluded,
        "request_budget_exhausted": thread.budget_exhausted,
        "probes_truncated": thread.probes_truncated,
        "up_truncated": thread.up_truncated,
    }


def fetch_x_thread(url, params):
    """注册表通道入口：``fetch_x_post`` 的第一条通道。

    返回 ``{"text", "complete", "channel", "fetched_at", "diagnostics", "requests"}``；
    失败抛 :class:`XThreadError`，由 registry 记账并落回镜像链。
    """
    params = params or {}
    target = parse_target(url)
    if target is None:
        raise XThreadError(ErrorClass.INPUT_ERROR, "invalid_x_post_url")
    if article_target(url) is not None:
        # Article 短链只带 article id：X 没有公开的「article id → 承载推文 id」映射
        # （syndication 拿 article id 返回 404，实测），而未登录打开 x.com/i/article/<id>
        # 只会落到登录引导页。所以这里 0 请求就停下，并给出可执行的错误类 ——
        # 是「这个 URL 形态定位不到正文」，不是用户输错链接。
        raise XThreadError(
            ErrorClass.UPSTREAM_BROKEN,
            f"{ARTICLE_URL_REASON}: X Article 短链无法直接定位承载推文，"
            "请改传承载该长文的推文链接（https://x.com/<handle>/status/<id>）",
        )
    _author, start_id = target
    transport = params.get("transport") or XThreadTransport(
        timeout_s=float(params.get("timeout_s") or DEFAULT_TIMEOUT_S))
    thread = build_thread(
        start_id, transport,
        max_hops=params.get("max_hops") or MAX_HOPS,
        max_probe=params.get("max_probe"),
        max_requests=params.get("max_requests"),
        include_replies=params.get("include_replies", True),
    )
    text = render_text(thread)
    if not text.strip():
        raise XThreadError(ErrorClass.EMPTY_RESULT, "empty_result")
    return {
        "url": url,
        "text": text,
        "complete": True,
        "channel": CHANNEL_ID,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "diagnostics": thread_diagnostics(thread, text),
        "requests": getattr(transport, "requests", []),
    }
