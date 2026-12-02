"""Small, credential-free probes used by ``air doctor``."""

import json
import os
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_X_URL = "https://x.com/ai_jacksaku/status/2124807056117178682"


def _request(url, timeout):
    request = urllib.request.Request(url, headers={"User-Agent": "AIR-doctor/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def x_status(timeout, channel):
    post_url = os.environ.get("AIR_PROBE_X_URL", DEFAULT_X_URL)
    parsed = urllib.parse.urlparse(post_url)
    match = __import__("re").search(r"/(\w+)/status/(\d+)", parsed.path)
    if not match:
        raise ValueError("AIR_PROBE_X_URL must identify a public X status")
    base_url = channel.get("params", {}).get("base_url", "https://api.fxtwitter.com")
    if "syndication.twimg.com" in base_url:
        url = f"{base_url}/tweet-result?id={match.group(2)}&token=x"
    else:
        url = f"{base_url}/{match.group(1)}/status/{match.group(2)}"
    payload = json.loads(_request(url, timeout))
    tweet = payload.get("tweet", payload)
    text = tweet.get("text", "")
    if not text:
        raise ValueError("probe returned no post text")
    return True, f"public post returned {len(text)} characters"


def invidious_instances(timeout, channel):
    payload = json.loads(_request("https://inv.nadeko.net/api/v1/stats", timeout))
    return True, f"instance API returned {len(payload) if isinstance(payload, dict) else 'data'}"


def ytdlp_version(timeout, channel):
    import shutil
    import subprocess

    executable = shutil.which("yt-dlp")
    if not executable:
        raise FileNotFoundError("yt-dlp is not installed")
    result = subprocess.run([executable, "--version"], capture_output=True, text=True,
                            timeout=timeout, check=True)
    return True, f"yt-dlp {result.stdout.strip()}"


def ytdlp_search(timeout, channel):
    import json
    import shutil
    import subprocess
    executable = shutil.which("yt-dlp") or "/opt/homebrew/bin/yt-dlp"
    result = subprocess.run(
        [executable, "ytsearch1:test", "--flat-playlist", "--dump-json", "--no-warnings"],
        capture_output=True, text=True, timeout=timeout, check=True,
    )
    rows = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    if not any(row.get("id") for row in rows if isinstance(row, dict)):
        raise ValueError("yt-dlp search probe returned no video")
    return True, "yt-dlp search returned one video"


def invidious_search(timeout, channel):
    import json
    import urllib.parse
    instances = json.loads(_request("https://api.invidious.io/instances.json?sort_by=type,users", timeout))
    checked = 0
    for row in instances if isinstance(instances, list) else []:
        if not isinstance(row, list) or len(row) < 2 or not row[1].get("api"):
            continue
        if checked >= 3:
            break
        checked += 1
        query = urllib.parse.urlencode({"q": "test", "type": "video"})
        try:
            payload = json.loads(_request(f"https://{row[0]}/api/v1/search?{query}", timeout))
            if any(item.get("videoId") for item in payload if isinstance(item, dict)):
                return True, f"Invidious {row[0]} search returned one video"
        except Exception:
            continue
    raise RuntimeError("no API-enabled Invidious search probe succeeded")


def bilibili_spi(timeout, channel):
    from .discover.bilibili import _visitor_cookie

    _visitor_cookie(channel.get("params", {}).get("api_base", "https://api.bilibili.com"))
    return True, "Bilibili visitor SPI returned cookie identifiers"


def _x_auth_probe(timeout, channel):
    from .credentials import parse_reference
    from .health import HealthStore
    from .registry import get_credential_store
    from .x_auth_probe import x_auth_probe

    reference = os.environ.get("AIR_CRED_X", "air.cred.x")
    try:
        platform, label = parse_reference(reference)
    except ValueError:
        platform, label = "x", None

    def http_get(url, headers, timeout):
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return type("ProbeResponse", (), {
                    "status": response.status, "body": response.read(),
                })()
        except urllib.error.HTTPError as exc:
            return type("ProbeResponse", (), {"status": exc.code, "body": exc.read()})()

    x_auth_probe(get_credential_store(), http_get, health=HealthStore(),
                 timeout=timeout, platform=platform, label=label)
    return True, "X credential probe succeeded"


def rss_http(timeout, channel):
    request = urllib.request.Request(
        "https://hnrss.org/frontpage", headers={"User-Agent": "Mozilla/5.0 AIR/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        chunk = response.read(1024)
    if b"<item" not in chunk and b"<rss" not in chunk:
        raise ValueError("RSS probe returned no feed XML")
    return True, "RSS feed returned XML"


PROBES = {
    "x_status": x_status,
    "invidious_instances": invidious_instances,
    "ytdlp_version": ytdlp_version,
    "ytdlp_search": ytdlp_search,
    "invidious_search": invidious_search,
    "bilibili_spi": bilibili_spi,
    "rss_http": rss_http,
    "x_auth_probe": _x_auth_probe,
}