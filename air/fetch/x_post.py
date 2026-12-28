"""Public X mirror adapters used before the browser fallback.

Supports full X Article reconstruction when mirror payloads include
``tweet.article.content.blocks`` (confirmed on ``fxtwitter``; ``vxtwitter``
only exposes ``preview_text`` and is honestly annotated as preview-only).
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..common import PlatformError, note_http_request
from ..errors import ErrorClass

_ARTICLE_PATH_RE = re.compile(r"^/(?:i|[A-Za-z0-9_]{1,15})/article/(\d+)(?:/|$)", re.IGNORECASE)
_STATUS_PATH_RE = re.compile(r"/(\w+)/status/(\d+)")
_HEADER_PREFIX = {
    "header-one": "# ",
    "header-two": "## ",
    "header-three": "### ",
}


class XPostFetchError(PlatformError):
    def __init__(self, error_class, reason, *, diagnostics=None):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else error_class
        self.diagnostics = dict(diagnostics or {})
        super().__init__(reason)


def _norm(text):
    return re.sub(r"\s+", "", str(text or "")).lower()


def reconstruct_article_blocks(blocks, *, title=""):
    """Rebuild Markdown full text from X Article ``content.blocks``.

    Follows the same block-order convention as ``air.fetch.x_thread`` while
    also preserving headings (H1–H3), unordered/ordered list items, blockquotes,
    and fenced code blocks from fxtwitter's structured ``blocks`` array.
    """
    if not isinstance(blocks, list) or not blocks:
        return ""

    parts = []
    code_buf = []
    ordered_index = 0

    def _flush_code():
        nonlocal code_buf
        if code_buf:
            parts.append("```\n" + "\n".join(code_buf) + "\n```")
            code_buf = []

    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = str(block.get("type") or "unstyled").strip().lower()
        raw_text = str(block.get("text") or "")

        if btype == "code-block":
            ordered_index = 0
            code_buf.append(raw_text.rstrip("\r\n"))
            continue

        _flush_code()

        if btype == "atomic":
            ordered_index = 0
            continue

        text = raw_text.strip()
        if not text:
            ordered_index = 0
            continue

        if btype in _HEADER_PREFIX:
            ordered_index = 0
            parts.append(f"{_HEADER_PREFIX[btype]}{text}")
        elif btype == "unordered-list-item":
            ordered_index = 0
            parts.append(f"- {text}")
        elif btype == "ordered-list-item":
            ordered_index += 1
            parts.append(f"{ordered_index}. {text}")
        elif btype == "blockquote":
            ordered_index = 0
            quoted = "\n".join(f"> {line}" for line in text.splitlines())
            parts.append(quoted)
        else:
            ordered_index = 0
            parts.append(text)

    _flush_code()
    body = "\n\n".join(parts).strip()
    if not body:
        return ""
    clean_title = str(title or "").strip()
    if clean_title and _norm(clean_title) not in _norm(body):
        body = f"# {clean_title}\n\n{body}"
    return body


def extract_mirror_article(tweet, *, mirror_name="fxtwitter"):
    """Extract X Article full text (or honest preview) from a mirror tweet payload.

    Returns ``(article_text, diagnostics_dict)``. If no article exists on the
    tweet or its quoted tweet, returns ``("", {})``.
    """
    if not isinstance(tweet, dict):
        return "", {}

    article = tweet.get("article")
    from_quote = False
    if not isinstance(article, dict):
        quote = tweet.get("quote")
        if isinstance(quote, dict) and isinstance(quote.get("article"), dict):
            article = quote["article"]
            from_quote = True
    if not isinstance(article, dict):
        return "", {}

    title = str(article.get("title") or "").strip()
    content = article.get("content") if isinstance(article.get("content"), dict) else {}
    blocks = content.get("blocks") if isinstance(content.get("blocks"), list) else []
    media_entities = article.get("media_entities") if isinstance(article.get("media_entities"), list) else []
    preview = str(article.get("preview_text") or "").strip()

    rebuilt = reconstruct_article_blocks(blocks, title=title)
    if rebuilt:
        source_tag = f"{mirror_name}_article_blocks"
        return rebuilt, {
            "article_extracted": True,
            "article_complete": True,
            "article_source": source_tag,
            "article_from_quote": from_quote,
            "article_title": title,
            "article_blocks": len(blocks),
            "article_media_count": len(media_entities),
        }

    # Mirror payload has article metadata/preview only (e.g. vxtwitter without content.blocks).
    if title or preview:
        lines = []
        if title:
            lines.extend([f"# {title}", ""])
        lines.append("> 本文为 X Article，当前镜像仅返回预览，完整正文请走 fxtwitter 或登录态 x_browser。")
        if preview:
            lines.extend(["", preview])
        return "\n".join(lines).strip(), {
            "article_extracted": False,
            "article_complete": False,
            "article_source": f"{mirror_name}_article_preview",
            "article_from_quote": from_quote,
            "article_title": title,
            "article_blocks": 0,
            "article_media_count": len(media_entities),
        }
    return "", {}


def _mirror_name(base_url):
    low = str(base_url or "").lower()
    if "fxtwitter" in low:
        return "fxtwitter"
    if "vxtwitter" in low:
        return "vxtwitter"
    if "syndication" in low:
        return "syndication"
    return "mirror"


def fetch_x_mirror(url, params):
    path = urllib.parse.urlparse(url).path or ""
    if _ARTICLE_PATH_RE.match(path):
        raise XPostFetchError(
            ErrorClass.INPUT_ERROR,
            "article_url_without_carrying_post: X Article 短链无法直接定位承载推文，"
            "请改传承载该长文的推文链接（https://x.com/<handle>/status/<id>）",
        )
    match = _STATUS_PATH_RE.search(path)
    if not match:
        raise XPostFetchError(ErrorClass.INPUT_ERROR, "invalid_x_post_url")
    base_url = params["base_url"]
    m_name = _mirror_name(base_url)
    if "syndication.twimg.com" in base_url:
        endpoint = f"{base_url}/tweet-result?id={match.group(2)}&token=x"
    else:
        endpoint = f"{base_url}/{match.group(1)}/status/{match.group(2)}"
    request = urllib.request.Request(endpoint, headers={"User-Agent": "AIR/1.0"})
    try:
        note_http_request(request.full_url)
        with urllib.request.urlopen(request, timeout=params.get("timeout_s", 20)) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code == 429:
            category = ErrorClass.RATE_LIMITED
        elif exc.code == 403:
            category = ErrorClass.PLATFORM_BLOCKED
        else:
            category = ErrorClass.UPSTREAM_BROKEN
        raise XPostFetchError(
            category,
            f"mirror_http_{exc.code}",
            diagnostics={"mirror": m_name, "http_status": exc.code},
        ) from exc
    except (OSError, TimeoutError, json.JSONDecodeError) as exc:
        raise XPostFetchError(ErrorClass.UPSTREAM_BROKEN, "mirror_fetch_failed") from exc
    tweet = payload.get("tweet", payload) if isinstance(payload, dict) else None
    if not isinstance(tweet, dict) or str(tweet.get("id_str") or tweet.get("id") or match.group(2)) != match.group(2):
        raise XPostFetchError(ErrorClass.UPSTREAM_BROKEN, "mirror_invalid_payload")

    base_text = str(tweet.get("text") or tweet.get("full_text") or tweet.get("article_text") or "").strip()
    article_body, article_diag = extract_mirror_article(tweet, mirror_name=m_name)

    if article_body:
        # Merge carrying post text with reconstructed article body when post text adds context.
        if base_text and not re.fullmatch(r"https?://t\.co/\S+", base_text):
            merged = f"{base_text}\n\n---\n\n{article_body}"
        else:
            merged = article_body
        return {
            "url": url,
            "final_url": url,
            "title": article_diag.get("article_title") or "",
            "text": merged,
            "complete": True,
            "channel": f"x_{m_name}",
            "text_source": article_diag.get("article_source") or f"{m_name}_article",
            "diagnostics": article_diag,
            "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "meta": {},
        }

    if not base_text:
        raise XPostFetchError(ErrorClass.UPSTREAM_BROKEN, "mirror_missing_text")
    return base_text
