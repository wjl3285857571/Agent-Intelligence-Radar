"""Douyin detail fetch through the browser bridge (channel ``douyin_detail``).

The bridge opens the video's detail page in the browser's own logged-in
douyin.com tab and reads back the JSON the page itself requested for
``/aweme/v1/web/aweme/detail/``.  Nothing is re-issued, no cookie is read,
no login is performed and no challenge is solved.

Two bodies come out of one page load:

* the description text the page renders (the caption), which is what the
  pipeline distills by default;
* the media handles the page exposes (video stream + music stream), which can
  be handed to the existing audio transcription chain
  (``everything_distill.ingest.video.transcribe``) when the channel is configured with
  ``transcribe: true``.
"""

import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from ..bridge import run_bridge
from ..browser.throttle import slot
from ..common import PlatformError
from ..errors import ErrorClass
from .browser import _command

DOUYIN_DETAIL_CHANNEL = "douyin_detail"
_VIDEO_URL = re.compile(r"^https?://(?:www\.)?douyin\.com/video/(\d+)(?:[/?#]|$)")
_REFERER = "https://www.douyin.com/"


class DouyinDetailError(PlatformError):
    """An error reported by or detected around the douyin detail bridge."""

    def __init__(self, error_class, reason):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        self.reason = reason
        super().__init__(reason)


def kind_for_input(value):
    """Return "detail" for douyin video URLs, else None."""
    text = (value or "").strip()
    if not text:
        return None
    return "detail" if _VIDEO_URL.match(text) else None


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
    """Fetch one douyin video's detail page; return its text and media."""
    params = dict(params or {})
    params.setdefault("command_env", "AIR_BROWSER_CMD_DOUYIN_DETAIL")
    command = _command(params)
    timeout = float(params.get("timeout_s", 60))
    with slot("douyin"):
        result = run_bridge(
            command, url, timeout=timeout, timeout_reason="browser_timeout",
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
    text_source = "detail_description"
    if params.get("transcribe") and video_urls:
        transcript = transcribe_media(video_urls[0], params)
        if transcript:
            text = transcript
            text_source = "audio_transcript"
    return {
        "url": url,
        "final_url": payload.get("final_url") or url,
        "text": text,
        "text_source": text_source,
        "title": payload.get("title") or text.split("\n")[0],
        "author": payload.get("author") or "",
        "complete": True,
        "media": {
            "video_urls": video_urls,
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