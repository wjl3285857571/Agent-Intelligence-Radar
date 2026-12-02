"""Public X mirror adapters used before the browser fallback."""

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from ..common import PlatformError, note_http_request
from ..errors import ErrorClass


class XPostFetchError(PlatformError):
    def __init__(self, error_class, reason):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else error_class
        super().__init__(reason)


def fetch_x_mirror(url, params):
    match = re.search(r"/(\w+)/status/(\d+)", urllib.parse.urlparse(url).path)
    if not match:
        raise XPostFetchError(ErrorClass.INPUT_ERROR, "invalid_x_post_url")
    base_url = params["base_url"]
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
        category = ErrorClass.RATE_LIMITED if exc.code == 429 else ErrorClass.UPSTREAM_BROKEN
        raise XPostFetchError(category, f"mirror_http_{exc.code}") from exc
    except (OSError, TimeoutError, json.JSONDecodeError) as exc:
        raise XPostFetchError(ErrorClass.UPSTREAM_BROKEN, "mirror_fetch_failed") from exc
    tweet = payload.get("tweet", payload)
    if not isinstance(tweet, dict):
        raise XPostFetchError(ErrorClass.EMPTY_RESULT, "empty_result")
    text = tweet.get("text") or tweet.get("full_text") or tweet.get("article_text") or ""
    if not text.strip():
        raise XPostFetchError(ErrorClass.EMPTY_RESULT, "empty_result")
    return text