"""Small, credential-free probes used by ``air doctor``."""

import json
import os
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_X_URL = "https://x.com/ai_jacksaku/status/2124807056117178682"


class ProbeError(Exception):
    """A probe failure that carries AIR's error taxonomy tag.

    ``doctor`` classifies probe failures through ``errors.classify``; a plain
    ``ValueError`` would be reported as ``INPUT_ERROR`` (wrong: the input was
    fine, the upstream or the config was not), so probes raise this instead.
    """

    def __init__(self, detail, error_class):
        self.error_class = error_class
        super().__init__(detail)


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
    try:
        payload = json.loads(_request(url, timeout))
    except urllib.error.HTTPError as exc:
        exc.close()
        error = {403: "PLATFORM_BLOCKED", 429: "RATE_LIMITED"}.get(exc.code, "UPSTREAM_BROKEN")
        raise ProbeError(f"X mirror HTTP {exc.code}", error) from None
    tweet = payload.get("tweet", payload) if isinstance(payload, dict) else None
    text = tweet.get("text") if isinstance(tweet, dict) else None
    if (not isinstance(text, str) or not text.strip()
            or str(tweet.get("id_str") or tweet.get("id") or match.group(2)) != match.group(2)):
        raise ProbeError("X mirror returned no matching post text", "UPSTREAM_BROKEN")
    return True, f"public post returned {len(text)} characters"


def invidious_instances(timeout, channel):
    payload = json.loads(_request("https://inv.nadeko.net/api/v1/stats", timeout))
    return True, f"instance API returned {len(payload) if isinstance(payload, dict) else 'data'}"


def _find_ytdlp():
    """定位 yt-dlp：PATH 优先，其次 sys.executable 同目录，缺失报 FileNotFoundError。"""
    import shutil
    import sys
    from pathlib import Path

    found = shutil.which("yt-dlp")
    if found:
        return found
    sibling = Path(sys.executable).resolve().parent / "yt-dlp"
    if sibling.is_file():
        return str(sibling)
    raise FileNotFoundError("yt-dlp is not installed (not found in PATH or beside sys.executable)")


def ytdlp_version(timeout, channel):
    import subprocess

    executable = _find_ytdlp()
    result = subprocess.run([executable, "--version"], capture_output=True, text=True,
                            timeout=timeout, check=True)
    return True, f"yt-dlp {result.stdout.strip()}"


def ytdlp_search(timeout, channel):
    import json
    import subprocess
    executable = _find_ytdlp()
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


def _http_get(url, timeout, *, headers=None):
    """GET ``url`` and return the body; HTTP errors surface as exceptions.

    Every probe below is anonymous: no cookie, no Authorization header, nothing
    read from the credential store.
    """
    request = urllib.request.Request(url, headers=headers or {"User-Agent": "AIR-doctor/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def generic_http(timeout, channel):
    """read_web / generic_http: one public page in, extractable text out."""
    from .pipeline import _read_web

    url = os.environ.get("AIR_PROBE_WEB_URL", "https://example.com")
    result = _read_web(url, {"timeout_s": timeout})
    text = (result or {}).get("text", "")
    if not text.strip():
        raise ProbeError("generic_http probe extracted no text", "EMPTY_RESULT")
    return True, f"{url} returned {len(text)} characters of text"


def github_rate_limit(timeout, channel):
    """search_github / github_rest: anonymous REST quota endpoint answers."""
    base = channel.get("params", {}).get("api_base", "https://api.github.com")
    payload = json.loads(_http_get(f"{base}/rate_limit", timeout, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "AIR-doctor/1.0",
    }))
    search = (payload.get("resources") or {}).get("search")
    if not isinstance(search, dict) or "remaining" not in search:
        raise ProbeError("GitHub rate_limit probe returned no search quota", "UPSTREAM_BROKEN")
    return True, f"anonymous REST quota readable (search remaining={search['remaining']})"


def reddit_proxy(timeout, channel):
    """fetch_reddit_* / reddit_*_json: AIR_REDDIT_PROXY 配好且真能读到 listing。

    没配代理是 NEED_CONFIG（缺配置，不是缺登录）；配了就发一次真实的
    ``/r/<sub>/comments/<id>.json``，读不到帖子才算坏。
    """
    from .fetch.reddit import RedditError, _get_json, _proxy_for, json_url, parse_post

    params = dict(channel.get("params", {}))
    proxy = _proxy_for(params)
    if not proxy:
        raise ProbeError(
            "未配置 AIR_REDDIT_PROXY（直连 reddit.com/*.json 实测 HTTP 403）；"
            "配正向代理如 http://127.0.0.1:7890（reader 前缀 r.jina.ai 实测同样 403）",
            "NEED_CONFIG")
    url = os.environ.get(
        "AIR_PROBE_REDDIT_URL",
        "https://www.reddit.com/r/AI_Agents/comments/1ybrgnz/")
    try:
        post = parse_post(_get_json(json_url(url, params), proxy, timeout))
    except RedditError as exc:
        raise ProbeError(str(exc), exc.error_class) from None
    return True, f"代理读回帖子「{post['title'][:40]}」，正文 {len(post['text'])} 字符"


def tieba_search(timeout, channel):
    """search_tieba / tieba_search: 移动端游客搜索 JSON 返回真实帖子行。"""
    from .discover.tieba import parse_search, search_url, _get_payload

    rows = parse_search(_get_payload(search_url("手机", 0), timeout))
    return True, f"tieba mobile search JSON returned {len(rows)} posts"


def v2ex_hot(timeout, channel):
    """fetch_v2ex / v2ex_direct: the official public API answers with topics."""
    payload = json.loads(_http_get("https://www.v2ex.com/api/topics/hot.json", timeout))
    topics = payload if isinstance(payload, list) else []
    if not any(isinstance(item, dict) and item.get("id") for item in topics):
        raise ProbeError("V2EX hot.json probe returned no topic", "EMPTY_RESULT")
    return True, f"hot.json returned {len(topics)} topics"


def v2ex_proxy_hot(timeout, channel):
    """fetch_v2ex / v2ex_proxy: the reader proxy still relays the public API."""
    from .fetch.v2ex import _extract_json, _proxy_for

    proxy = _proxy_for(dict(channel.get("params", {})))
    body = _http_get(f"{proxy}https://www.v2ex.com/api/topics/hot.json", timeout,
                     headers={"User-Agent": "Mozilla/5.0 AIR/1.0"})
    # ``_extract_json`` already parses; keep tolerating a str in case it changes.
    topics = _extract_json(body.decode("utf-8", errors="replace"))
    if isinstance(topics, (str, bytes)):
        topics = json.loads(topics)
    if not isinstance(topics, list) or not any(
            isinstance(item, dict) and item.get("id") for item in topics):
        raise ProbeError("V2EX proxy probe returned no topic", "EMPTY_RESULT")
    return True, f"proxy returned {len(topics)} topics"


def v2ex_node(timeout, channel):
    """fetch_v2ex_node / v2ex_direct: nodes/show.json answers with the node."""
    payload = json.loads(_http_get(
        "https://www.v2ex.com/api/nodes/show.json?name=python", timeout))
    if not isinstance(payload, dict) or not payload.get("name"):
        raise ProbeError("V2EX nodes/show.json probe returned no node", "EMPTY_RESULT")
    return True, f"nodes/show.json returned node {payload['name']}"


def v2ex_proxy_node(timeout, channel):
    """fetch_v2ex_node / v2ex_proxy: the reader proxy still relays nodes/show.json."""
    from .fetch.v2ex import _extract_json, _proxy_for

    proxy = _proxy_for(dict(channel.get("params", {})))
    body = _http_get(f"{proxy}https://www.v2ex.com/api/nodes/show.json?name=python",
                     timeout, headers={"User-Agent": "Mozilla/5.0 AIR/1.0"})
    node = _extract_json(body.decode("utf-8", errors="replace"))
    if isinstance(node, (str, bytes)):
        node = json.loads(node)
    if not isinstance(node, dict) or not node.get("name"):
        raise ProbeError("V2EX proxy node probe returned no node", "EMPTY_RESULT")
    return True, f"proxy returned node {node['name']}"


def xiaoyuzhou_episode(timeout, channel):
    """fetch_podcast / xiaoyuzhou_http: the anonymous SSR page carries data."""
    url = os.environ.get(
        "AIR_PROBE_XIAOYUZHOU_URL",
        "https://www.xiaoyuzhoufm.com/episode/606c5b5b3f9959311fbfa128")
    page = _http_get(url, timeout, headers={"User-Agent": "Mozilla/5.0 AIR/1.0"})
    html = page.decode("utf-8", errors="replace")
    if "__NEXT_DATA__" not in html:
        raise ProbeError("Xiaoyuzhou probe returned a page without __NEXT_DATA__", "UPSTREAM_BROKEN")
    if "episode" not in html:
        raise ProbeError("Xiaoyuzhou probe page carries no episode payload", "UPSTREAM_BROKEN")
    return True, f"SSR page returned {len(page)} bytes with an episode payload"


def _bridge_configured(channel_id):
    """True when that channel's browser-bridge command resolves (env or config)."""
    from .registry import load_registry

    for action in load_registry()["actions"].values():
        for channel in action["channels"]:
            if channel["id"] == channel_id:
                try:
                    bridge_command(0, channel)
                except ProbeError:
                    return False
                return True
    return False


def _weibo_visitor_wall(reason):
    """Guest HTTP hit Sina's visitor wall: a fallback verdict, not a dead channel.

    A browser channel solves the visitor cookie silently, so the honest verdict
    depends on whether that fallback is configured: with it the action still
    fetches (走浏览器兜底), without it the channel genuinely needs a credential.
    """
    if _bridge_configured("weibo_detail"):
        return True, (f"{reason}; fallback channel weibo_detail is configured "
                      "(走浏览器兜底)")
    raise ProbeError(f"{reason}; no browser bridge is configured for weibo_detail "
                     "(set AIR_BROWSER_CMD_WEIBO_DETAIL)", "NEED_CREDENTIAL")


def weibo_http_status(timeout, channel):
    """fetch_weibo / weibo_http: plain HTTP read of a status page.

    The mobile status page is a JS app behind Sina's visitor wall: as a guest
    the server answers with the "Sina Visitor System" shell (or bounces to it).
    That is a credential wall, not a health signal — the probe says so with
    NEED_CREDENTIAL instead of quietly reporting an empty page as fine.
    """
    url = os.environ.get("AIR_PROBE_WEIBO_URL", "https://m.weibo.cn/status/5372071463881017")
    try:
        body = _http_get(url, timeout, headers={"User-Agent": "Mozilla/5.0 AIR/1.0"})
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 418):
            return _weibo_visitor_wall(f"weibo answered HTTP {exc.code} to a guest read")
        raise
    text = body.decode("utf-8", errors="replace")
    if "Sina Visitor System" in text or "visitor/visitor" in text:
        return _weibo_visitor_wall("plain HTTP guest read hit the Sina visitor wall")
    return True, f"plain HTTP status page returned {len(body)} bytes"


# 取料/转写通道的 API-key 探针。上游（Groq 走 Cloudflare）对不带 User-Agent
# 的请求直接 403 `error code: 1010`，所以这里必须显式带 UA。
PROBE_USER_AGENT = "hermes-agent/1.0"

# Supadata 探针用的公开短视频：一次最小 transcript 请求，只花少量额度。
SUPADATA_PROBE_VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def _keyed_probe_get(url, timeout, headers):
    """带 API key 的 GET，把上游状态码映射成 AIR 的错误类。

    401/403 = key 失效（NEED_CREDENTIAL，不是 failed）；402/429 = 额度/限流；
    其余非 2xx 与网络错误交给 ``errors.classify`` 归类。
    """
    merged = {**headers, "User-Agent": PROBE_USER_AGENT}
    request = urllib.request.Request(url, headers=merged)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        if status in (401, 403):
            raise ProbeError(f"upstream rejected the API key (HTTP {status})",
                             "NEED_CREDENTIAL") from None
        if status in (402, 429):
            raise ProbeError(f"upstream quota or rate limit hit (HTTP {status})",
                             "RATE_LIMITED") from None
        raise ProbeError(f"upstream returned HTTP {status}", "UPSTREAM_BROKEN") from None


def groq_models(timeout, channel):
    """transcribe_video / groq_asr: Groq 的 /models 用当前 key 能列出来。"""
    from .config import resolve_credential

    key = resolve_credential("GROQ_API_KEY")
    if not key:
        raise ProbeError("GROQ_API_KEY is not configured", "NEED_CREDENTIAL")
    base = (channel.get("params") or {}).get("api_base", "https://api.groq.com/openai/v1")
    payload = json.loads(_keyed_probe_get(f"{base}/models", timeout,
                                          {"Authorization": f"Bearer {key}"}))
    models = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(models, list) or not models:
        raise ProbeError("Groq /models returned no model list", "UPSTREAM_BROKEN")
    return True, f"Groq /models returned {len(models)} models"


def supadata_transcript(timeout, channel):
    """transcribe_video / supadata_transcript: 一次最小 transcript 请求能出字幕。"""
    from .config import resolve_credential

    key = resolve_credential("SUPADATA_API_KEY")
    if not key:
        raise ProbeError("SUPADATA_API_KEY is not configured", "NEED_CREDENTIAL")
    base = (channel.get("params") or {}).get("api_base", "https://api.supadata.ai")
    video = os.environ.get("AIR_PROBE_SUPADATA_URL", SUPADATA_PROBE_VIDEO)
    query = urllib.parse.urlencode({"url": video, "text": "false"})
    payload = json.loads(_keyed_probe_get(f"{base}/v1/transcript?{query}", timeout,
                                          {"x-api-key": key}))
    if not isinstance(payload, dict):
        raise ProbeError("Supadata returned a non-object payload", "UPSTREAM_BROKEN")
    content = payload.get("content")
    if not content:
        raise ProbeError("Supadata returned an empty transcript", "EMPTY_RESULT")
    lang = payload.get("lang") or "unknown"
    # 只回语言与规模：详情里不出现字幕正文。
    if isinstance(content, str):
        return True, f"Supadata transcript returned lang={lang}, {len(content)} characters"
    return True, f"Supadata transcript returned lang={lang}, {len(content)} segments"


def ytdlp_subtitle(timeout, channel):
    """fetch_subtitle / ytdlp_subtitle: yt-dlp lists the video's subtitles."""
    import subprocess

    executable = _find_ytdlp()
    url = os.environ.get("AIR_PROBE_YTDLP_URL",
                         "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    result = subprocess.run(
        [executable, url, "--skip-download", "--list-subs", "--no-warnings"],
        capture_output=True, text=True, timeout=max(timeout, 30),
    )
    if result.returncode != 0:
        raise ProbeError(f"yt-dlp --list-subs failed: {result.stderr.strip()[-200:]}",
                     "UPSTREAM_BROKEN")
    if "Available subtitles for" not in result.stdout:
        raise ProbeError("yt-dlp listed no subtitles for the probe video", "EMPTY_RESULT")
    # 只数语言行：表头（Language Name Formats）、[info] 行与格式列都不算轨道。
    languages = [first for first in
                 (line.split()[0] for line in result.stdout.splitlines()
                  if line.strip() and not line.startswith(("[", "Language")))
                 if _LANGUAGE_CODE.match(first)]
    return True, f"yt-dlp listed {len(languages)} subtitle tracks"


# 浏览器通道的探针：只验证「桥命令配置好了、指向的文件真的存在」，不启动浏览器。
# 每次 doctor 都开 5 个浏览器页面既不安全（风控、限速）也超出 doctor 的 10 秒
# 预算；上游能否真取到数由 docs/channel-status.md 的端到端实测记录背书。
_LANGUAGE_CODE = __import__("re").compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")

_BRIDGE_CHANNELS = {
    "zhihu_guest": "zhihu_guest.sh",
    "zhihu_search": "account_search.sh",
    "xueqiu_search": "account_search.sh",
    "reddit_search": "account_search.sh",
    "weibo_guest": "weibo_guest.sh",
    "weibo_detail": "weibo_detail.sh",
    "x_browser": "x_post.sh",
    "x_timeline_browser": "x_timeline.sh",
    "x_topic_ego": "x_search_session.sh",
    "xhs_browser": "keyword_search.sh",
    "douyin_ego": "douyin_session.sh",
    "douyin_browser": "keyword_search.sh",
    "douyin_detail": "douyin_detail.sh",
    "facebook_search_browser": "facebook_guest.sh",
    "facebook_page_browser": "facebook_guest.sh",
    "instagram_page_browser": "instagram_guest.sh",
    "boss_search_browser": "boss_search.sh",
    "boss_job_browser": "boss_job.sh",
    "kuaishou_search": "kuaishou.sh",
    "kuaishou_hot": "kuaishou.sh",
    "kuaishou_detail": "kuaishou.sh",
    "kuaishou_comments": "kuaishou.sh",
    "kuaishou_creator": "kuaishou.sh",
    "tieba_post": "tieba.sh",
    "tieba_comments": "tieba.sh",
    "reddit_post_browser": "reddit.sh",
    "reddit_comments_browser": "reddit.sh",
}


def bridge_command(timeout, channel):
    """Browser-bridge channels: the configured bridge command resolves to a file."""
    import shlex

    params = channel.get("params", {})
    env_name = params.get("command_env") or "AIR_BROWSER_CMD"
    fallback = params.get("fallback_command_env")
    raw = os.environ.get(env_name) or (os.environ.get(fallback) if fallback else None)
    hint = f"{env_name}（或通用 {fallback}）" if fallback and fallback != env_name else env_name
    if not raw:
        raise ProbeError(f"未配置浏览器桥，请设置 {hint}"
                         f"（示例：bash examples/browser_bridge/"
                         f"{_BRIDGE_CHANNELS.get(channel.get('id'), '<通道>.sh')}）",
                         "NEED_CONFIG")
    command = shlex.split(raw)
    script = next((item for item in command if item.endswith(".sh") or "/" in item), None)
    if script is not None:
        from pathlib import Path

        path = Path(script).expanduser()
        if not path.exists():
            raise ProbeError(f"{env_name} 指向的脚本不存在：{script}", "NEED_CONFIG")
        return True, (f"桥已配置（{env_name} → {path.name}）；"
                      "上游取数见 docs/channel-status.md 的端到端实测记录，探针不启动浏览器")
    import shutil

    if shutil.which(command[0]) is None:
        raise ProbeError(f"{env_name} 的首个可执行项不在 PATH 上：{command[0]}", "NEED_CONFIG")
    return True, (f"桥已配置（{env_name} → {command[0]}）；"
                  "上游取数见 docs/channel-status.md 的端到端实测记录，探针不启动浏览器")


def browser_login(timeout, channel):
    """登录态浏览器通道：通道命令能解析 + 该平台登录态可用。

    两道检查，缺一不可 —— 只验桥、不验平台，doctor 会在「桥配好了但这个平台没登录」
    时报 ok，而通道实际只会拿到 NEED_CREDENTIAL。

    登录检测走 :func:`air.browser.session.checked_or_cached`：现场跑一次
    ``is_logged_in``（预算内），跑不成（超时 / 桥抖）才回落到 24 小时内的缓存，
    并**在 detail 里写明是缓存**。检测结果按平台缓存在 profile 目录，一次 doctor
    里 x 的四条通道只开一次页面，不反复刷新招风控。
    """
    from .fetch.browser import BrowserFetchError, _command

    params = channel.get("params", {}) or {}
    try:
        _command(params)
    except BrowserFetchError as exc:
        raise ProbeError(exc.reason, exc.error_class) from None

    platform = params.get("login_platform")
    if not platform:
        return True, "桥已配置（该通道未声明 login_platform，跳过登录检测）"

    from .browser.session import checked_or_cached

    status = checked_or_cached(platform, timeout=timeout)
    if status.logged_in:
        return True, f"{platform}：{status.detail}；检测于 {status.checked_at}"
    if status.checked:
        # 检测跑成了，结论就是「没登录」：这是缺凭据，不是上游坏。
        raise ProbeError(
            f"{platform}：{status.detail}（登录入口：air login {platform}）",
            "NEED_CREDENTIAL")
    if status.error_class in {"NEED_CONFIG", "NEED_CREDENTIAL"}:
        raise ProbeError(
            f"{platform}：{status.detail}"
            f"（登录入口：air login {platform}）", status.error_class)
    raise ProbeError(
        f"{platform}：登录态没测成 —— {status.error_class}：{status.detail}",
        status.error_class or "UPSTREAM_BROKEN")


def _linkedin_probe_cards(timeout, channel):
    """探针共用的一次搜索：``air doctor`` 会并行跑两条 LinkedIn 探针，
    各搜一次就变成 3 个请求同时打过去 —— 实测会被 429。这里用进程内缓存 +
    锁把两条探针串起来：整个 doctor 轮次只搜一次，第二次直接复用。"""
    import time

    from .fetch.linkedin import SEARCH_BASE, LinkedInError, _open, parse_search_cards

    with _LINKEDIN_PROBE_LOCK:
        fresh = (_LINKEDIN_PROBE_CACHE["cards"]
                 and time.monotonic() - _LINKEDIN_PROBE_CACHE["at"] < 60)
        if fresh:
            return _LINKEDIN_PROBE_CACHE["cards"]
        query = os.environ.get("AIR_PROBE_LINKEDIN_QUERY", "python")
        location = channel.get("params", {}).get("location", "Worldwide")
        url = (f"{SEARCH_BASE}?keywords={urllib.parse.quote(query)}"
               f"&location={urllib.parse.quote(location)}")
        try:
            _final_url, page = _open(url, float(timeout))
        except LinkedInError as exc:
            raise ProbeError(str(exc), exc.error_class) from None
        cards = parse_search_cards(page)
        if not cards:
            raise ProbeError("LinkedIn search page returned no job cards", "UPSTREAM_BROKEN")
        _LINKEDIN_PROBE_CACHE.update(at=time.monotonic(), cards=cards)
        return cards


_LINKEDIN_PROBE_LOCK = __import__("threading").RLock()
_LINKEDIN_PROBE_CACHE = {"at": 0.0, "cards": []}


def linkedin_jobs_http(timeout, channel):
    """search_linkedin / linkedin_jobs_http：公开职位搜索页仍返回职位卡。"""
    cards = _linkedin_probe_cards(timeout, channel)
    return True, f"public jobs search returned {len(cards)} job cards"


def linkedin_job_http(timeout, channel):
    """fetch_linkedin_job / linkedin_job_http：搜索页首条职位详情仍可读。"""
    from .fetch.linkedin import LinkedInError, _open, parse_job_page

    with _LINKEDIN_PROBE_LOCK:
        cards = _linkedin_probe_cards(timeout, channel)
        try:
            _job_url, job_page = _open(cards[0]["url"], float(timeout))
        except LinkedInError as exc:
            raise ProbeError(str(exc), exc.error_class) from None
    parsed = parse_job_page(job_page)
    if parsed is None or not parsed["text"]:
        raise ProbeError("LinkedIn job page carried no description", "UPSTREAM_BROKEN")
    return True, (f"public job page {cards[0]['id']} returned "
                  f"{len(parsed['text'])} characters of description")


def x_thread_syndication(timeout, channel):
    """fetch_x_post / x_thread：免登录 syndication 主腿能取到帖子正文。

    x_thread 的整条链是「syndication JSON → 状态页 HTML 补全」。探针只跑第一腿：
    它是免凭据的公开接口，返回带正文的 JSON 就说明这条链的入口还活着；长文补全
    依赖页面结构，由 ``docs/channel-status.md`` 的端到端记录背书。
    """
    from .fetch.x_thread import XThreadTransport, valid_post

    post_id = os.environ.get("AIR_PROBE_X_POST_ID", "2127439289357369854")
    if not post_id.isascii() or not post_id.isdigit() or len(post_id) > 25:
        raise ValueError("AIR_PROBE_X_POST_ID must be a numeric post ID")
    transport = XThreadTransport(timeout_s=float(timeout))
    payload = transport.get_json(post_id)
    if payload is None:
        raise ProbeError("syndication transport failed", "UPSTREAM_BROKEN")
    if "__status" in payload:
        status = payload["__status"]
        if status == 403:
            raise ProbeError(
                "syndication HTTP 403 (blocked; check x_fxtwitter for posts/articles)",
                "PLATFORM_BLOCKED",
            )
        if status == 429:
            raise ProbeError("syndication answered 429 (rate limited)", "RATE_LIMITED")
        raise ProbeError(f"syndication answered {status}", "UPSTREAM_BROKEN")
    if not valid_post(payload, post_id):
        raise ProbeError("syndication payload has no matching post", "UPSTREAM_BROKEN")
    text = str(payload.get("text") or payload["article"]["title"])
    return True, f"syndication returned post {post_id} with {len(text)} characters"


def google_news_rss(timeout, channel):
    from .discover.news import google_news

    rows, _ = google_news("robotics", 1, {"timeout_s": timeout})
    return True, f"Google News RSS returned {len(rows)} headline(s)"


def gdelt_doc(timeout, channel):
    from .discover.news import gdelt

    rows, _ = gdelt("climate change", 1, {"timeout_s": timeout})
    return True, f"GDELT returned {len(rows)} article link(s)"


def telegram_public(timeout, channel):
    from .fetch.telegram import fetch_telegram

    result = fetch_telegram("https://t.me/s/telegram", {"timeout_s": timeout, "limit": 1})
    return True, f"public text post {result['messages'][0]['id']} readable"


def rss_http(timeout, channel):
    request = urllib.request.Request(
        "https://hnrss.org/frontpage", headers={"User-Agent": "Mozilla/5.0 AIR/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        chunk = response.read(1024)
    if b"<item" not in chunk and b"<rss" not in chunk:
        raise ValueError("RSS probe returned no feed XML")
    return True, "RSS feed returned XML"


def _v3_params(channel, timeout, **extra):
    """公开 API 探针共用的参数合并：注册表 params + 探针超时 + 覆盖项。"""
    return {**dict(channel.get("params", {})), "timeout_s": timeout, **extra}


def hn_algolia(timeout, channel):
    """search_hackernews / hn_algolia：Algolia 公开搜索仍返回 story 命中。"""
    from .discover.hackernews import _search

    query = os.environ.get("AIR_PROBE_HN_QUERY", "test")
    hits = _search(_v3_params(channel, timeout), query)
    if not any(isinstance(hit, dict) and hit.get("objectID") for hit in hits):
        raise ProbeError("Algolia search returned no story hit", "EMPTY_RESULT")
    return True, f"Algolia search returned {len(hits)} story hits"


def hn_firebase_item(timeout, channel):
    """fetch_hn_item / hn_firebase_item：Firebase item 端点仍返回帖子。"""
    from .fetch.hackernews import fetch_hackernews_item

    item_id = os.environ.get("AIR_PROBE_HN_ITEM_ID", "1")
    result = fetch_hackernews_item(f"https://news.ycombinator.com/item?id={item_id}",
                                   _v3_params(channel, timeout, max_comments=1))
    return True, (f"item {item_id} returned {len(result['text'])} characters "
                  f"({result['comments_used']} comment(s))")


def arxiv_search(timeout, channel):
    """search_arxiv / arxiv_search：官方 Atom 搜索仍返回 entry。"""
    from .discover.arxiv import _search

    query = os.environ.get("AIR_PROBE_ARXIV_QUERY", "electron")
    papers = _search(_v3_params(channel, timeout, max_results=2), query)
    return True, f"arXiv Atom search returned {len(papers)} papers"


def arxiv_paper(timeout, channel):
    """fetch_arxiv_paper / arxiv_paper：单篇 Atom entry 仍带摘要。"""
    from .fetch.arxiv import fetch_arxiv_paper

    url = os.environ.get("AIR_PROBE_ARXIV_URL", "https://arxiv.org/abs/2312.10793")
    result = fetch_arxiv_paper(url, _v3_params(channel, timeout))
    if not result["text"].strip():
        raise ProbeError("arXiv entry carried no text", "EMPTY_RESULT")
    return True, (f"{result['paper_id']} returned {len(result['text'])} characters "
                  f"({result['text_source']})")


_S2_PROBE_LOCK = __import__("threading").RLock()
_S2_PROBE_CACHE = {"at": 0.0, "rows": [], "error": None}


def _s2_probe_rows(timeout, channel):
    """两条 S2 探针共用一次搜索：整个 doctor 轮次只花一次配额。

    失败也缓存：第一条探针 429 之后，第二条不再重复打三次请求，而是直接把
    同一个结论报出来 —— 匿名池已经明确拒绝，再试只是浪费配额。
    """
    import time

    from .fetch.semanticscholar import SemanticScholarError, search_payload

    with _S2_PROBE_LOCK:
        if _S2_PROBE_CACHE["at"] and time.monotonic() - _S2_PROBE_CACHE["at"] < 120:
            if _S2_PROBE_CACHE["error"] is not None:
                raise _S2_PROBE_CACHE["error"]
            return _S2_PROBE_CACHE["rows"]
        query = os.environ.get("AIR_PROBE_S2_QUERY", "large language model")
        try:
            rows = search_payload(query, _v3_params(channel, timeout, page_size=3))
        except SemanticScholarError as exc:
            failure = ProbeError(str(exc), exc.error_class)
            _S2_PROBE_CACHE.update(at=time.monotonic(), rows=[], error=failure)
            raise failure from None
        if not any(isinstance(row, dict) and row.get("paperId") for row in rows):
            failure = ProbeError("Semantic Scholar search returned no paper", "EMPTY_RESULT")
            _S2_PROBE_CACHE.update(at=time.monotonic(), rows=[], error=failure)
            raise failure
        _S2_PROBE_CACHE.update(at=time.monotonic(), rows=rows, error=None)
        return rows


def semantic_scholar_search(timeout, channel):
    """search_semantic_scholar / s2_search：匿名搜索仍返回论文（限流时如实报）。"""
    rows = _s2_probe_rows(timeout, channel)
    return True, f"Semantic Scholar search returned {len(rows)} papers"


def semantic_scholar_paper(timeout, channel):
    """fetch_semantic_scholar_paper / s2_paper：单篇详情仍带元数据。"""
    from .fetch.semanticscholar import paper_payload

    rows = _s2_probe_rows(timeout, channel)
    paper_id = str(rows[0]["paperId"])
    paper = paper_payload(paper_id, _v3_params(channel, timeout))
    return True, f"paper {paper_id} returned title {str(paper.get('title') or '')[:40]!r}"


_BSKY_PROBE_LOCK = __import__("threading").RLock()
_BSKY_PROBE_CACHE = {"at": 0.0, "posts": []}


def _bsky_probe_posts(timeout, channel):
    import time

    with _BSKY_PROBE_LOCK:
        if _BSKY_PROBE_CACHE["posts"] and time.monotonic() - _BSKY_PROBE_CACHE["at"] < 120:
            return _BSKY_PROBE_CACHE["posts"]
        from .fetch.bluesky import search_payload

        query = os.environ.get("AIR_PROBE_BSKY_QUERY", "langchain")
        posts = search_payload(query, _v3_params(channel, timeout, page_size=3))
        if not any(isinstance(post, dict) and post.get("uri") for post in posts):
            raise ProbeError("Bluesky searchPosts returned no post", "EMPTY_RESULT")
        _BSKY_PROBE_CACHE.update(at=time.monotonic(), posts=posts)
        return posts


def bluesky_search(timeout, channel):
    """search_bluesky / bsky_search：AppView searchPosts 仍返回帖子。"""
    posts = _bsky_probe_posts(timeout, channel)
    return True, f"Bluesky searchPosts returned {len(posts)} posts"


def bluesky_post(timeout, channel):
    """fetch_bluesky_post / bsky_post：getPostThread 仍能读到正文。"""
    from .fetch.bluesky import thread_payload

    posts = _bsky_probe_posts(timeout, channel)
    post = thread_payload(str(posts[0]["uri"]), _v3_params(channel, timeout))
    record = post.get("record") if isinstance(post.get("record"), dict) else {}
    text = str(record.get("text") or "").strip()
    if not text:
        raise ProbeError("Bluesky post carried no text", "EMPTY_RESULT")
    return True, f"getPostThread returned {len(text)} characters of post text"


# 浏览器桥平台（豆瓣 / 猎聘）的探针：真的跑一次上游（搜索一页 + 读一条结果），
# 不只看「桥配置好了没有」。同一平台两条通道共用一次运行，整个 doctor 轮次
# 每平台只开 2 个页面，不反复刷站招风控；失败结论也一并缓存。
_DOUBAN_PROBE_LOCK = __import__("threading").RLock()
_DOUBAN_PROBE_CACHE = {"at": 0.0, "rows": [], "error": None}

_LIEPIN_PROBE_LOCK = __import__("threading").RLock()
_LIEPIN_PROBE_CACHE = {"at": 0.0, "rows": [], "error": None}


def _douban_probe_rows(timeout, channel):
    import time

    from .fetch.douban import DoubanError, search_douban

    # 页面等待预算由通道 registry 的 timeout_s（90s）决定；doctor 传进来的
    # 10 秒只是默认值，不参与这里的导航等待。
    with _DOUBAN_PROBE_LOCK:
        if _DOUBAN_PROBE_CACHE["at"] and time.monotonic() - _DOUBAN_PROBE_CACHE["at"] < 300:
            if _DOUBAN_PROBE_CACHE["error"] is not None:
                raise _DOUBAN_PROBE_CACHE["error"]
            return _DOUBAN_PROBE_CACHE["rows"]
        query = os.environ.get("AIR_PROBE_DOUBAN_QUERY", "肖申克的救赎")
        try:
            rows, _dropped, _channel = search_douban(query, 3)
        except DoubanError as exc:
            failure = ProbeError(str(exc), exc.error_class)
            _DOUBAN_PROBE_CACHE.update(at=time.monotonic(), rows=[], error=failure)
            raise failure from None
        _DOUBAN_PROBE_CACHE.update(at=time.monotonic(), rows=rows, error=None)
        return rows


def douban_search(timeout, channel):
    """search_douban / douban_search_browser：游客态搜索页仍返回书影音卡片。"""
    rows = _douban_probe_rows(timeout, channel)
    ratings = [str((row.metrics or {}).get("rating")) for row in rows
               if (row.metrics or {}).get("rating")]
    return True, (f"豆瓣搜索返回 {len(rows)} 条书影音结果"
                  f"（评分原样：{'/'.join(ratings[:3]) or '无'}）")


def douban_subject(timeout, channel):
    """fetch_douban_subject / douban_subject_browser：条目页仍读到标题 + 评分。"""
    from .fetch.douban import fetch_douban_subject, kind_for_douban

    rows = _douban_probe_rows(timeout, channel)
    # 索引兜底可能返回小组或影评，不能把它们作为条目页的探针参数。
    url = next((row.url for row in rows if kind_for_douban(row.url)), None)
    if not url:
        raise ProbeError("豆瓣搜索没有可用的书影音条目", "EMPTY_RESULT")
    # 不走 _v3_params：它会把 doctor 的 10 秒预算写进 timeout_s，浏览器导航
    # 一次就要几秒，多点几下必然超时。通道 registry 的 timeout_s（90s）才是
    # 这里该用的预算。
    result = fetch_douban_subject(url, dict(channel.get("params", {})))
    if not result["text"].strip():
        raise ProbeError("豆瓣条目页没有正文", "EMPTY_RESULT")
    rating = result["rating"] if result["rating_available"] else "无评分"
    return True, (f"{result['kind']} {result['subject_id']} 返回正文 "
                  f"{len(result['text'])} 字（评分 {rating}）")


def _liepin_probe_rows(timeout, channel):
    import time

    from .fetch.liepin import LiepinError, search_liepin

    with _LIEPIN_PROBE_LOCK:
        if _LIEPIN_PROBE_CACHE["at"] and time.monotonic() - _LIEPIN_PROBE_CACHE["at"] < 300:
            if _LIEPIN_PROBE_CACHE["error"] is not None:
                raise _LIEPIN_PROBE_CACHE["error"]
            return _LIEPIN_PROBE_CACHE["rows"]
        query = os.environ.get("AIR_PROBE_LIEPIN_QUERY", "python")
        try:
            rows, _dropped, _channel = search_liepin(query, 3)
        except LiepinError as exc:
            failure = ProbeError(str(exc), exc.error_class)
            _LIEPIN_PROBE_CACHE.update(at=time.monotonic(), rows=[], error=failure)
            raise failure from None
        _LIEPIN_PROBE_CACHE.update(at=time.monotonic(), rows=rows, error=None)
        return rows


def liepin_search(timeout, channel):
    """search_liepin / liepin_search_browser：游客态搜索页仍渲染职位卡。"""
    rows = _liepin_probe_rows(timeout, channel)
    salaries = [str((row.metrics or {}).get("salary")) for row in rows
                if (row.metrics or {}).get("salary")]
    return True, (f"猎聘搜索返回 {len(rows)} 条职位"
                  f"（薪资原样：{'/'.join(salaries[:3]) or '无'}）")


def liepin_job(timeout, channel):
    """fetch_liepin_job / liepin_job_browser：职位详情页仍读到 JD 正文。

    搜索结果里混着「已暂停招聘」的职位（实测有），所以探针按顺序试前 3 条，
    直到读到 JD 正文为止；全都读不到才如实报 EMPTY_RESULT。
    """
    from .fetch.liepin import LiepinError, fetch_liepin_job

    rows = _liepin_probe_rows(timeout, channel)
    last = None
    for row in rows[:3]:
        try:
            result = fetch_liepin_job(row.url, dict(channel.get("params", {})))
        except LiepinError as exc:
            last = exc
            # 登录墙 / 风控是页级结论：换下一条职位只会重复同样的等待，直接收手。
            if exc.error_class in {"NEED_CREDENTIAL", "PLATFORM_BLOCKED", "NEED_CONFIG"}:
                break
            continue
        salary = result["salary"] if result["salary_available"] else "薪资不可读"
        return True, (f"职位 {result['job_id']} 返回 JD 正文 "
                      f"{len(result['description'])} 字（薪资 {salary}）")
    raise ProbeError(str(last or "猎聘搜索没有可用职位"), getattr(last, "error_class", "EMPTY_RESULT"))


def douyin_share(timeout, channel):
    """fetch_douyin_detail / douyin_share: 免登录分享页真抓一条（游客标识）。

    一次真实抓取：短链 302（若给的是短链）+ 分享页 HTTP。不需要登录态、不读
    任何人的 cookie。默认样本是 2026-12-06 实跑过的公开视频。
    """
    from .fetch.douyin import DouyinDetailError, fetch_douyin_share

    url = os.environ.get("AIR_PROBE_DOUYIN_URL",
                         "https://www.douyin.com/video/7714885639845465387")
    params = dict(channel.get("params", {}))
    params["http_timeout_s"] = min(float(params.get("http_timeout_s", 30)), timeout or 30)
    try:
        result = fetch_douyin_share(url, params)
    except DouyinDetailError as exc:
        raise ProbeError(f"抖音分享页取料失败：{exc.reason}", exc.error_class) from exc
    return True, (f"{result['content_kind']} 文案 {len(result['text'])} 字，"
                  f"图片 {len(result['media']['images'])} 张")


def distill_model_exists(timeout, channel):
    """校验已配置的蒸馏/归纳模型在目标网关的 /models 列表里真实存在。

    宿主零配置模式（既未设 AIR_DISTILL_MODEL 也没写 [distill].model）直接返回 ok；
    一旦配置了模型但在网关上不存在，报 NEED_CONFIG 并指向配置文件入口，不再拖到运行时 404。
    """
    from .config import (
        DISTILL_MODEL_ENV,
        NeedConfigError,
        _config_value,
        config_path,
        resolve_distill_base_url,
    )
    from .pipeline import is_loopback_base_url

    raw_env = (os.environ.get(DISTILL_MODEL_ENV) or "").strip()
    try:
        configured_model = raw_env or _config_value("model")
        base_url = resolve_distill_base_url()
    except NeedConfigError as exc:
        raise ProbeError(str(exc), "NEED_CONFIG") from exc

    if not configured_model:
        return True, "host mode: no external distill model configured"

    api_key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if not api_key and not is_loopback_base_url(base_url):
        raise ProbeError(
            f"OPENAI_API_KEY is required to verify model '{configured_model}' on {base_url}",
            "NEED_CREDENTIAL",
        )

    models_url = f"{str(base_url).rstrip('/')}/models"
    headers = {"User-Agent": "AIR-doctor/1.0", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(models_url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise ProbeError(
                f"gateway auth failed (HTTP {exc.code}) for {models_url}",
                "NEED_CREDENTIAL",
            ) from exc
        raise ProbeError(
            f"gateway /models failed (HTTP {exc.code}) for {models_url}",
            "UPSTREAM_BROKEN",
        ) from exc
    except TimeoutError as exc:
        raise ProbeError(f"gateway /models timed out after {timeout}s", "TIMEOUT") from exc
    except Exception as exc:
        if "timed out" in str(exc).lower():
            raise ProbeError(f"gateway /models timed out after {timeout}s", "TIMEOUT") from exc
        raise ProbeError(f"gateway /models request failed: {exc}", "UPSTREAM_BROKEN") from exc

    model_ids = []
    if isinstance(payload, dict):
        items = payload.get("data")
        if not isinstance(items, list):
            items = payload.get("models")
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    mid = item.get("id") or item.get("name")
                    if isinstance(mid, str) and mid.strip():
                        model_ids.append(mid.strip())
                elif isinstance(item, str) and item.strip():
                    model_ids.append(item.strip())

    if configured_model in model_ids:
        return True, f"model '{configured_model}' exists on {base_url} ({len(model_ids)} models)"

    sample = ", ".join(model_ids[:5]) if model_ids else "none"
    raise ProbeError(
        f"configured model '{configured_model}' not found on {base_url} "
        f"(available sample: {sample}); update [distill].model in {config_path()} "
        f"or {DISTILL_MODEL_ENV}",
        "NEED_CONFIG",
    )


def reddit_arctic_shift(timeout, channel):
    """Arctic Shift 历史归档 API 存活探针（免凭据、免代理，非实时）。"""
    base = str(channel.get("params", {}).get("base_url")
               or "https://arctic-shift.photon-reddit.com").rstrip("/")
    url = f"{base}/api/posts/search?subreddit=LLMDevs&limit=1&sort=desc"
    try:
        raw = _request(url, timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 422:
            raise ProbeError("Arctic Shift archive probe timed out (HTTP 422)", "TIMEOUT") from exc
        if exc.code == 429:
            raise ProbeError("Arctic Shift archive probe rate limited (HTTP 429)", "RATE_LIMITED") from exc
        raise ProbeError(f"Arctic Shift archive probe HTTP {exc.code}", "UPSTREAM_BROKEN") from exc
    payload = json.loads(raw.decode("utf-8", errors="replace"))
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ProbeError("Arctic Shift archive probe returned no posts", "EMPTY_RESULT")
    return True, f"Arctic Shift archive API returned {len(rows)} post (historical/non-realtime)"


def weibo_visitor(timeout, channel):
    """微博游客搜索通道探针（检查 Playwright 可用性并校验 m.weibo.cn 游客搜索）。"""
    from .discover.weibo_visitor import WeiboVisitorError, search_weibo_visitor

    params = dict(channel.get("params", {}))
    params["timeout_s"] = min(float(params.get("timeout_s", 20)), timeout or 10)
    params["mint_timeout_s"] = min(float(params.get("mint_timeout_s", 30)), max(timeout or 10, 10))
    params["max_pages"] = 1
    params["min_interval_ms"] = 0
    try:
        rows = search_weibo_visitor("AI", params)
    except WeiboVisitorError as exc:
        raise ProbeError(str(exc), exc.error_class) from exc
    return True, f"weibo visitor search returned {len(rows)} posts (guest route)"


def zhihu_open_api(timeout, channel):
    """知乎开放平台探针（零额度配置检查：只验 ZHIHU_OPEN_SECRET 存在，不发真搜索烧额度）。"""
    del timeout, channel
    from .config import resolve_credential

    if not resolve_credential("ZHIHU_OPEN_SECRET"):
        raise ProbeError("ZHIHU_OPEN_SECRET missing", "NEED_CREDENTIAL")
    return True, "ZHIHU_OPEN_SECRET configured (zero-quota check; live search skipped to preserve quota)"


def zhihu_global_search(timeout, channel):
    """知乎开放平台全网搜索探针（零额度配置检查：只验 ZHIHU_OPEN_SECRET 存在，不发真搜索烧额度）。"""
    del timeout, channel
    from .config import resolve_credential

    if not resolve_credential("ZHIHU_OPEN_SECRET"):
        raise ProbeError("ZHIHU_OPEN_SECRET missing", "NEED_CREDENTIAL")
    return True, "ZHIHU_OPEN_SECRET configured (zero-quota check; live global_search skipped to preserve quota)"


def keenable_search(timeout, channel):
    """Keenable 发现层探针（零额度配置/免 Key 公共池就绪检查，不发真搜索烧额度）。"""
    from .discover.keenable import KeenableError, probe_keenable_search

    try:
        return probe_keenable_search(timeout, channel)
    except KeenableError as exc:
        raise ProbeError(str(exc), exc.error_class) from exc


def lightpanda_fetch(timeout, channel):
    """read_web / lightpanda_fetch: optional Lightpanda JS-render middle tier probe."""
    from .fetch.lightpanda import LightpandaError, probe_lightpanda

    try:
        return probe_lightpanda(timeout, channel)
    except LightpandaError as exc:
        raise ProbeError(str(exc), exc.error_class) from exc


def x_public_search(timeout, channel):
    """X 原生免登公开索引搜索探针（纯 Python，零外部 CLI）。"""
    from .discover.x_public import XPublicError, probe_x_public_search

    try:
        return probe_x_public_search(timeout, channel)
    except XPublicError as exc:
        raise ProbeError(str(exc), exc.error_class) from exc


def x_public_comments(timeout, channel):
    """X 原生分页评论探针（纯 Python Nitter 实例池轮换，零外部 CLI）。"""
    from .discover.x_public import XPublicError, probe_x_public_comments

    try:
        return probe_x_public_comments(timeout, channel)
    except XPublicError as exc:
        raise ProbeError(str(exc), exc.error_class) from exc


PROBES = {
    "gdelt_doc": gdelt_doc,
    "google_news_rss": google_news_rss,
    "telegram_public": telegram_public,
    "x_status": x_status,
    "douyin_share": douyin_share,
    "generic_http": generic_http,
    "github_rate_limit": github_rate_limit,
    "v2ex_hot": v2ex_hot,
    "tieba_search": tieba_search,
    "v2ex_proxy_hot": v2ex_proxy_hot,
    "v2ex_node": v2ex_node,
    "v2ex_proxy_node": v2ex_proxy_node,
    "reddit_proxy": reddit_proxy,
    "xiaoyuzhou_episode": xiaoyuzhou_episode,
    "weibo_http_status": weibo_http_status,
    "ytdlp_subtitle": ytdlp_subtitle,
    "bridge_command": bridge_command,
    "browser_login": browser_login,
    "x_thread_syndication": x_thread_syndication,
    "linkedin_jobs_http": linkedin_jobs_http,
    "linkedin_job_http": linkedin_job_http,
    "invidious_instances": invidious_instances,
    "ytdlp_version": ytdlp_version,
    "ytdlp_search": ytdlp_search,
    "invidious_search": invidious_search,
    "bilibili_spi": bilibili_spi,
    "supadata_transcript": supadata_transcript,
    "groq_models": groq_models,
    "rss_http": rss_http,
    "x_auth_probe": _x_auth_probe,
    "hn_algolia": hn_algolia,
    "hn_firebase_item": hn_firebase_item,
    "arxiv_search": arxiv_search,
    "arxiv_paper": arxiv_paper,
    "semantic_scholar_search": semantic_scholar_search,
    "semantic_scholar_paper": semantic_scholar_paper,
    "bluesky_search": bluesky_search,
    "bluesky_post": bluesky_post,
    "douban_search": douban_search,
    "douban_subject": douban_subject,
    "liepin_search": liepin_search,
    "liepin_job": liepin_job,
    "distill_model_exists": distill_model_exists,
    "reddit_arctic_shift": reddit_arctic_shift,
    "weibo_visitor": weibo_visitor,
    "zhihu_open_api": zhihu_open_api,
    "zhihu_global_search": zhihu_global_search,
    "keenable_search": keenable_search,
    "x_public_search": x_public_search,
    "x_public_comments": x_public_comments,
    "lightpanda_fetch": lightpanda_fetch,
}