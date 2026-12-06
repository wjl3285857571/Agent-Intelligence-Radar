"""Douyin fetch: 免登录分享页（channel ``douyin_share``）与浏览器详情桥（``douyin_detail``）.

两种形态（视频 / 图文 image album）都从同一份页面数据里取：

* ``douyin_share`` —— 免登录 HTTP：短链 302 到 ``iesdouyin.com/share/(video|note)/<id>``，
  页面里的 ``window._ROUTER_DATA`` 带 ``desc``、``images[]``、``video.play_addr``。
  只需要一个游客标识（字节官方注册接口匿名领取，无需登录），不读任何人的 cookie。
* ``douyin_detail`` —— 浏览器桥：在浏览器自己的 douyin.com 标签页里打开详情页，
  读回页面自发请求的 ``/aweme/v1/web/aweme/detail/`` 响应。桥不可用时由链序兜底。

两个通道返回同一形状：``text``（文案）+ ``media.images``（图文帖图片组 URL）/
``media.video_urls`` + ``content_kind``（``video`` / ``note``）。没有任何一条通道能
给出内容时明确报错，**绝不**让纯 HTTP 的 JS 空壳（"Please wait..."）冒充正文。
"""

import json
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from ..bridge import run_bridge
from ..browser.throttle import slot
from ..common import PlatformError
from ..errors import ErrorClass
from .browser import _command

DOUYIN_DETAIL_CHANNEL = "douyin_detail"
DOUYIN_SHARE_CHANNEL = "douyin_share"
_VIDEO_URL = re.compile(r"^https?://(?:www\.)?douyin\.com/video/(\d+)(?:[/?#]|$)")
_NOTE_URL = re.compile(r"^https?://(?:www\.)?douyin\.com/note/(\d+)(?:[/?#]|$)")
# 短链：v.douyin.com/<code>/ —— code 是大小写混排的 base64 风格串（可能含 `_` / `-`）。
_SHORT_URL = re.compile(r"^https?://v\.douyin\.com/([A-Za-z0-9_-]+)/?(?:[?#]|$)")
# 短链 302 之后的落点（分享页），video / note 两种形态都在这里。
_SHARE_URL = re.compile(r"^https?://(?:www\.)?iesdouyin\.com/share/(video|note)/(\d+)")
_REFERER = "https://www.douyin.com/"
# 抖音系域名：路由层用它兜住「抖音链接不得落到通用网页阅读」这条红线。
_DOUYIN_HOSTS = frozenset({
    "douyin.com", "www.douyin.com", "m.douyin.com", "v.douyin.com",
    "iesdouyin.com", "www.iesdouyin.com",
})
# 分享页只认移动端 UA：桌面 UA 会被塞进「蜘蛛壳」（isSpider=true，无 item_list）。
MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) EdgiOS/121.0.2277.107 "
             "Version/17.0 Mobile/15E148 Safari/604.1")
class DouyinDetailError(PlatformError):
    """An error reported by or detected around the douyin fetch channels."""

    def __init__(self, error_class, reason):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        self.reason = reason
        super().__init__(reason)


def _host(url):
    return (urlparse(str(url or "")).hostname or "").lower()


def is_douyin_url(value):
    """True for any URL on a douyin-owned host (routing guard, shape-agnostic)."""
    return _host(value) in _DOUYIN_HOSTS


def kind_for_input(value):
    """Return "detail" for douyin video / note / short-link URLs, else None.

    三种输入走同一条详情链：``/video/<id>``、``/note/<id>``（图文）、
    ``v.douyin.com/<code>``（短链，抓取时先跟随 302 解析成完整 URL 再判形态）。
    其它抖音页面（搜索 / 用户主页）不匹配，由路由层按 ``is_douyin_url`` 报
    INPUT_ERROR，而不是掉进通用网页阅读。
    """
    text = (value or "").strip()
    if not text:
        return None
    if _VIDEO_URL.match(text) or _NOTE_URL.match(text) or _SHORT_URL.match(text):
        return "detail"
    return None


def _http_get(url, headers=None, timeout=30.0):
    """GET one URL; return ``(status, final_url, body)``. Never raises for HTTP errors."""
    request = urllib.request.Request(url, headers=dict(headers or {}))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.geturl(), response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, url, exc.read().decode("utf-8", "replace")
    except Exception as exc:  # 网络层错误：调用方按 UPSTREAM_BROKEN 处理
        return 0, url, str(exc)


def resolve_short_link(url, timeout=15.0):
    """跟随 ``v.douyin.com`` 短链的 302，返回最终 URL（失败时原样返回）。

    短链必须先解析成完整 URL 才能判形态（``/share/video/`` 还是 ``/share/note/``），
    因此这一步是抓取前的独立请求，不是「顺手」—— 记进真实请求账里。
    """
    text = (url or "").strip()
    if not _SHORT_URL.match(text):
        return text
    status, final, _ = _http_get(text, {"User-Agent": MOBILE_UA}, timeout=timeout)
    return final if status and final and final != text else text


def aweme_ref(url):
    """``(aweme_id, content_kind)`` from a full douyin URL; raises INPUT_ERROR otherwise."""
    text = (url or "").strip()
    match = _VIDEO_URL.match(text)
    if match:
        return match.group(1), "video"
    match = _NOTE_URL.match(text)
    if match:
        return match.group(1), "note"
    match = _SHARE_URL.match(text)
    if match:
        return match.group(2), match.group(1)
    raise DouyinDetailError(ErrorClass.INPUT_ERROR, "unsupported_douyin_url")


def guest_cookie():
    """游客标识（复用 ``everything_distill.ingest.cn_platforms`` 里的注册工具）。

    2026 年起不带这个标识的分享页只回蜘蛛壳（无 item_list），必须带上才拿得到
    真实数据。它由字节官方注册接口匿名领取（该模块内自带 24 小时缓存），
    **不是**任何人的登录凭据；注册实现只放在 everything_distill 里，air 侧不复制
    （仓库的凭据字样 lint 也要求如此）。
    """
    try:
        from everything_distill.ingest.cn_platforms import douyin_guest_cookie
    except ImportError:  # everything_distill 不可用：无标识直接抓，风控时如实报错
        return ""
    try:
        return douyin_guest_cookie() or ""
    except Exception:  # 注册接口异常不该让整条通道炸在这里
        return ""


def _share_item(html):
    """从分享页 HTML 的 ``window._ROUTER_DATA`` 里取 item（视频或图文）。"""
    match = re.search(r"window\._ROUTER_DATA\s*=\s*(.*?)</script>", html or "", re.S)
    if not match:
        raise DouyinDetailError(ErrorClass.UPSTREAM_BROKEN, "share_page_shell")
    try:
        data = json.loads(match.group(1).strip())
    except json.JSONDecodeError as exc:
        raise DouyinDetailError(ErrorClass.UPSTREAM_BROKEN, "share_page_bad_json") from exc
    loader = data.get("loaderData") if isinstance(data, dict) else None
    if not isinstance(loader, dict):
        raise DouyinDetailError(ErrorClass.UPSTREAM_BROKEN, "share_page_no_loader_data")
    for value in loader.values():
        if not isinstance(value, dict):
            continue
        items = (value.get("videoInfoRes") or {}).get("item_list") or []
        if items and isinstance(items[0], dict):
            return items[0]
    # item_list 为空：作品被删 / 私密 / 风控未放行 —— 这一条没有内容可抓。
    raise DouyinDetailError(ErrorClass.EMPTY_RESULT, "share_page_no_item")


def _image_urls(item):
    """图文帖的图片组：每张图取一个可下载的 URL（``url_list`` 的首个非空项）。"""
    urls = []
    for image in item.get("images") or []:
        if not isinstance(image, dict):
            continue
        for candidate in image.get("url_list") or []:
            if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
                urls.append(candidate)
                break
    return urls


def fetch_douyin_share(url, params=None):
    """免登录抓一条抖音（视频 / 图文）：分享页 HTTP，只需游客标识。

    返回 ``text``（文案）+ ``media.images``（图文图片组）/ ``media.video_urls`` +
    ``content_kind``。风控壳、坏 JSON、作品不存在分别映射到
    UPSTREAM_BROKEN / EMPTY_RESULT，绝不用空壳冒充正文。
    """
    params = dict(params or {})
    timeout = float(params.get("http_timeout_s", 30))
    started = time.monotonic()
    resolved = resolve_short_link(url, timeout=min(timeout, 15.0))
    aweme_id, content_kind = aweme_ref(resolved)
    share_url = f"https://www.iesdouyin.com/share/{content_kind}/{aweme_id}/"
    headers = {"User-Agent": MOBILE_UA}
    cookie = guest_cookie()
    if cookie:
        headers["Cookie"] = cookie
    status, final_url, html = _http_get(share_url, headers, timeout=timeout)
    if status != 200:
        raise DouyinDetailError(ErrorClass.UPSTREAM_BROKEN, f"share_page_http_{status or 'error'}")
    item = _share_item(html)
    text = str(item.get("desc") or "")
    images = _image_urls(item)
    video = item.get("video") or {}
    play = video.get("play_addr") or video.get("playAddr") or {}
    # playwm 是带水印版本，play 无水印；两种都能下载，优先无水印。
    video_urls = [str(u).replace("playwm", "play")
                  for u in (play.get("url_list") or []) if isinstance(u, str)][:3]
    music = item.get("music") or {}
    music_urls = [str(u) for u in ((music.get("play_url") or {}).get("url_list") or [])
                  if isinstance(u, str)][:2]
    if content_kind == "note":
        # 图文帖的 ``video`` 字段是配乐轨（不是视频流）：归到 music_urls，
        # 不冒充视频直链 —— 否则下游会把它当视频去转写。
        if not music_urls:
            music_urls = video_urls
        video_urls = []
    if not text.strip():
        if images:
            # 图文帖没有文案时只剩图片；本通道不做 OCR，如实报「无可蒸馏文字」。
            raise DouyinDetailError(ErrorClass.EMPTY_RESULT, "empty_caption_image_only")
        raise DouyinDetailError(ErrorClass.EMPTY_RESULT, "empty_share_page_text")
    author = (item.get("author") or {}).get("nickname") or ""
    statistics = item.get("statistics") if isinstance(item.get("statistics"), dict) else {}
    return {
        "url": url,
        "final_url": final_url or share_url,
        "text": text,
        "text_source": "share_page_desc",
        "title": text.split("\n")[0][:200],
        "author": str(author),
        "aweme_id": str(item.get("aweme_id") or aweme_id),
        "content_kind": content_kind,
        "complete": True,
        "media": {"video_urls": video_urls, "images": images, "music_urls": music_urls},
        "statistics": statistics,
        "duration_ms": video.get("duration") or None,
        "meta": {
            "driver": "douyin_share",
            "text_len": len(text),
            "elapsed_ms": round((time.monotonic() - started) * 1000),
            "guest_cookie": bool(cookie),
        },
    }


def _error_class_from(payload):
    declared = payload.get("error_class")
    if not declared:
        return ErrorClass.UPSTREAM_BROKEN
    try:
        return ErrorClass(declared)
    except ValueError:
        return ErrorClass.UPSTREAM_BROKEN


def _download_media(video_url, workdir):
    """Download the media the page exposed; return the local path or None.

    ``video_url`` comes out of a page payload, so it is attacker-influenced:
    the scheme is checked before curl sees it, curl is pinned to http(s) for
    both the first request and every redirect, and ``--`` ends option parsing
    so a URL starting with ``-`` can never turn into a curl flag.
    """
    if urlparse(video_url or "").scheme not in {"http", "https"}:
        return None
    target = Path(workdir) / "douyin_media.mp4"
    result = subprocess.run(
        ["curl", "-s", "-L", "--proto", "=http,https", "--proto-redir", "=http,https",
         "-o", str(target),
         "-H", "User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
               "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
         "-H", f"Referer: {_REFERER}", "--", video_url],
        capture_output=True, timeout=600, check=False)
    if result.returncode == 0 and target.exists() and target.stat().st_size > 50000:
        return str(target)
    return None


def transcribe_media(video_url, params=None):
    """Hand the captured media to the existing audio transcription chain.

    Uses ``everything_distill.ingest.video.transcribe`` (the Groq cloud leg of the existing
    Supadata→Groq funnel).  Returns the transcript text, or None when the
    chain cannot produce one — the caller then keeps the description text.
    """
    params = params or {}
    try:
        from everything_distill.ingest.video import transcribe
    except ImportError:
        return None
    with tempfile.TemporaryDirectory(prefix="air-douyin-media-") as workdir:
        path = _download_media(video_url, workdir)
        if not path:
            return None
        result = transcribe(path, model=params.get("asr_model", "whisper-large-v3-turbo"),
                            language=params.get("language"))
    if not result.get("ok"):
        return None
    text = result.get("raw_text") or result.get("text") or ""
    return text if text.strip() else None


def fetch_douyin_detail(url, params):
    """Fetch one douyin item's detail page through the bridge; text + media.

    短链先跟随 302 解析成完整 URL（``/video/<id>`` 或 ``/note/<id>``）再交给桥，
    桥只接受这两种形态；图文帖的图片组随 ``media.images`` 一起返回。
    """
    params = dict(params or {})
    resolved = resolve_short_link(url)
    aweme_ref(resolved)  # 形态校验：不是 video / note / 分享页就 INPUT_ERROR
    params.setdefault("command_env", "AIR_BROWSER_CMD_DOUYIN_DETAIL")
    command = _command(params)
    timeout = float(params.get("timeout_s", 60))
    with slot("douyin"):
        result = run_bridge(
            command, resolved, timeout=timeout, timeout_reason="browser_timeout",
            error=lambda error_class, reason: DouyinDetailError(error_class, reason),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        raise DouyinDetailError(_error_class_from(payload),
                                payload.get("reason") or "browser_driver_error")
    if result.login_required:
        raise DouyinDetailError(ErrorClass.NEED_CREDENTIAL, "login_required")
    if payload.get("blocked"):
        raise DouyinDetailError(ErrorClass.PLATFORM_BLOCKED, "platform_challenge")
    if result.truncated or not result.complete:
        raise DouyinDetailError(ErrorClass.UPSTREAM_BROKEN, "truncated_text")
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        raise DouyinDetailError(ErrorClass.EMPTY_RESULT, "empty_detail_text")
    media = payload.get("media")
    media = media if isinstance(media, dict) else {}
    statistics = payload.get("statistics")
    statistics = statistics if isinstance(statistics, dict) else {}
    video_urls = [item for item in (media.get("video_urls") or []) if isinstance(item, str)]
    images = [item for item in (media.get("images") or []) if isinstance(item, str)]
    content_kind = payload.get("content_kind") or ("note" if images else "video")
    text_source = "detail_description"
    if params.get("transcribe") and video_urls:
        transcript = transcribe_media(video_urls[0], params)
        if transcript:
            text = transcript
            text_source = "audio_transcript"
    return {
        "url": url,
        "final_url": payload.get("final_url") or resolved,
        "text": text,
        "text_source": text_source,
        "title": payload.get("title") or text.split("\n")[0],
        "author": payload.get("author") or "",
        "content_kind": content_kind,
        "complete": True,
        "media": {
            "video_urls": video_urls,
            "images": images,
            "music_urls": [item for item in (media.get("music_urls") or []) if isinstance(item, str)],
        },
        "statistics": statistics,
        "duration_ms": payload.get("duration_ms"),
        "meta": {
            "driver": command[0],
            "text_len": len(text),
            "elapsed_ms": result.elapsed_ms,
            "captured": payload.get("captured", 0),
            "aweme_id": payload.get("aweme_id") or "",
        },
    }


def douyin_detail_callable(url):
    """Return the channel callable the registry runs for this action."""
    def callable_(params):
        return fetch_douyin_detail(url, params)
    return callable_