"""Public Telegram channel previews. One anonymous HTML page per request."""

import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit

from ..common import PlatformError, normalize_datetime, note_http_request


_HOSTS = {"t.me", "telegram.me"}
_PATH = re.compile(r"/(?:s/)?([A-Za-z][A-Za-z0-9_]{3,31})(?:/([1-9][0-9]{0,15}))?/?")
_RESERVED = {"joinchat", "share", "login", "proxy", "socks", "addstickers",
             "addemoji", "confirmphone", "instantview", "boost", "contact"}
_MAX_BYTES = 3 * 1024 * 1024


class TelegramError(PlatformError):
    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(detail)


def is_telegram_url(url):
    try:
        return urlsplit(url).hostname in _HOSTS
    except ValueError:
        return False


def _target(url):
    if is_telegram_url(url):
        parsed = urlsplit(url)
        hit = _PATH.fullmatch(parsed.path)
        if (parsed.netloc.lower() in _HOSTS and parsed.scheme in ("https", "http")
                and hit and hit[1].lower() not in _RESERVED):
            return hit[1].lower(), hit[2]
    raise TelegramError("expected a public https://t.me/<channel>[/<message>] link", "INPUT_ERROR")


class _Messages(HTMLParser):
    """Keep only message bodies and timestamps within their own data-post card."""

    def __init__(self, channel):
        super().__init__()
        self.channel = channel
        self.messages = {}
        self.cards = 0
        self.depth = 0
        self.text_depth = 0
        self.ignored = False
        self.post_id = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div":
            if self.depth:
                self.depth += 1
            else:
                handle, _, number = (attrs.get("data-post") or "").partition("/")
                if handle.lower() != self.channel or not re.fullmatch(r"[0-9]{1,16}", number):
                    return
                self.depth = 1
                self.cards += 1
                self.post_id = number
                self.published_at = None
                self.parts = []
            if "tgme_widget_message_text" in (attrs.get("class") or "").split():
                self.text_depth = self.depth
        if not self.depth:
            return
        if tag == "time" and attrs.get("datetime"):
            self.published_at = normalize_datetime(attrs["datetime"], "iso")
        elif tag == "br" and self.text_depth:
            self.parts.append("\n")
        elif tag in ("style", "script"):
            self.ignored = True

    def handle_data(self, data):
        if self.text_depth and not self.ignored:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.ignored = False
        if tag != "div" or not self.depth:
            return
        if self.depth == self.text_depth:
            self.text_depth = 0
        self.depth -= 1
        if self.depth == 0:
            text = "".join(self.parts).strip()
            if text:
                self.messages[self.post_id] = {
                    "id": self.post_id, "text": text, "published_at": self.published_at,
                    "url": f"https://t.me/{self.channel}/{self.post_id}",
                }


def fetch_telegram(url, params=None):
    params = params or {}
    channel, post = _target(url)
    limit = params.get("limit", 10)
    if type(limit) is not int or not 1 <= limit <= 20:
        raise TelegramError("Telegram limit must be 1..20", "INPUT_ERROR")
    endpoint = f"https://t.me/s/{channel}" + (f"/{post}" if post else "")
    request = urllib.request.Request(endpoint, headers={"User-Agent": "Mozilla/5.0 AIR/1.0"})
    try:
        note_http_request(endpoint)
        with urllib.request.urlopen(request, timeout=params.get("timeout_s", 15)) as response:
            raw = response.read(_MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        exc.close()
        category = {401: "NEED_CREDENTIAL", 403: "PLATFORM_BLOCKED", 404: "EMPTY_RESULT",
                    429: "RATE_LIMITED"}.get(exc.code, "UPSTREAM_BROKEN")
        raise TelegramError(f"Telegram HTTP {exc.code}", category) from None
    except TimeoutError:
        raise TelegramError("Telegram timed out", "TIMEOUT") from None
    except OSError:
        raise TelegramError("Telegram public preview unreachable") from None
    if len(raw) > _MAX_BYTES:
        raise TelegramError("Telegram preview exceeds the size limit")
    parser = _Messages(channel)
    parser.feed(raw.decode("utf-8", "replace"))
    parser.close()
    if not parser.cards or parser.depth:
        raise TelegramError("Telegram returned no complete public channel page")
    ids = [post] if post else sorted(parser.messages, key=int)[-limit:]
    messages = [parser.messages[i] for i in ids if i in parser.messages]
    if not messages:
        raise TelegramError("no matching public text messages", "EMPTY_RESULT")
    title = f"Telegram @{channel}" + (f" / {post}" if post else "")
    blocks = [f"### {row['published_at'] or '时间未知'} · {row['url']}\n\n{row['text']}"
              for row in messages]
    return {
        "channel": "telegram_public", "url": url, "final_url": endpoint, "title": title,
        "messages": messages, "text": "\n\n".join(blocks), "complete": True,
        "text_source": "telegram_public_post" if post else "telegram_public_preview",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
