"""YouTube metadata discovery through yt-dlp and Invidious."""

import json
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from ..common import normalize_datetime, note_http_request, require_query_and_limit, watch_tail
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain


def _ytdlp_executable():
    found = shutil.which("yt-dlp")
    if found:
        return found
    homebrew = Path("/opt/homebrew/bin/yt-dlp")
    if sys.platform == "darwin" and homebrew.exists():
        return str(homebrew)
    raise FileNotFoundError("yt-dlp not found in PATH")


def _run_ytdlp(query, limit, timeout=60):
    executable = _ytdlp_executable()
    result = subprocess.run(
        [executable, f"ytsearch{limit}:{query}", "--flat-playlist", "--dump-json", "--no-warnings"],
        capture_output=True, text=True, timeout=timeout, check=True,
    )
    rows = []
    for line in result.stdout.splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            rows.append(value)
    if not rows:
        raise RuntimeError("yt-dlp returned no results")
    return rows[:limit]


def _run_ytdlp_details(url, timeout=30):
    executable = _ytdlp_executable()
    result = subprocess.run(
        [executable, url, "--dump-json", "--no-warnings"],
        capture_output=True, text=True, timeout=timeout, check=True,
    )
    for line in result.stdout.splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise RuntimeError("yt-dlp detail returned no JSON")


def _invidious_instances(timeout=15):
    request = urllib.request.Request(
        "https://api.invidious.io/instances.json?sort_by=type,users",
        headers={"User-Agent": "Mozilla/5.0 AIR/1.0"},
    )
    note_http_request(request.full_url)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read())
    instances = []
    for row in payload if isinstance(payload, list) else []:
        if not isinstance(row, list) or len(row) < 2 or not isinstance(row[1], dict):
            continue
        if row[1].get("api") is True:
            instances.append("https://" + row[0].rstrip("/"))
    return instances


def _invidious_search(query, limit, timeout=15):
    instances = _invidious_instances(timeout)
    last_error = None
    for base_url in instances[:3]:
        try:
            params = urllib.parse.urlencode({"q": query, "type": "video"})
            request = urllib.request.Request(
                f"{base_url}/api/v1/search?{params}",
                headers={"User-Agent": "Mozilla/5.0 AIR/1.0"},
            )
            note_http_request(request.full_url)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read())
            rows = [row for row in payload if isinstance(row, dict) and row.get("videoId")]
            if rows:
                return rows[:limit]
            last_error = RuntimeError("Invidious returned no video results")
        except Exception as exc:
            last_error = exc
    raise last_error or RuntimeError("No API-enabled Invidious instance available")


def _date_from_ytdlp(value):
    if not value:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")
    text = str(value)
    if len(text) == 8 and text.isdigit():
        # yt-dlp 的 upload_date 是 UTC 日期（YYYYMMDD），只到天：按当天 00:00Z 写。
        return f"{text[:4]}-{text[4:6]}-{text[6:]}T00:00:00Z"
    # 其余形态（ISO / RFC-2822 / 其它字符串）统一成 UTC ISO；解析不了就 None。
    return normalize_datetime(text, "auto")


def _candidate(row, source_channel, query):
    video_id = row.get("id") or row.get("videoId")
    url = row.get("webpage_url") or row.get("url")
    if video_id:
        url = f"https://www.youtube.com/watch?v={video_id}"
    return Candidate(
        platform="youtube", title=str(row.get("title") or ""), url=str(url or ""),
        canonical_url=canonicalize_url(url or "", youtube_id=video_id),
        author=str(row.get("uploader") or row.get("author") or ""),
        published_at=_date_from_ytdlp(row.get("timestamp") or row.get("upload_date") or row.get("published")),
        metrics={key: row[key] for key in ("view_count", "duration") if key in row} or None,
        fetchability=platform_fetchability("youtube"),
        source_channel=source_channel,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), query=query,
    )


def discover_youtube(query, limit=5, *, health=None, watch=False, source_id=None,
                     watermark_store=None, with_dates=False, warnings=None):
    require_query_and_limit(query, limit)
    outcome = run_chain("search_youtube", {
        "ytdlp_search": lambda params: _run_ytdlp(query, limit),
        "invidious_search": lambda params: _invidious_search(query, limit),
    }, health=health)
    candidates = [_candidate(row, outcome.used_channel, query) for row in outcome.value]
    kept, dropped = filter_candidates(candidates)
    final = watch_tail(watermark_store, source_id, kept, limit, watch=watch)
    if with_dates:
        warnings = warnings if warnings is not None else []
        for candidate in final[:5]:
            try:
                details = _run_ytdlp_details(candidate.url, timeout=30)
                candidate.published_at = _date_from_ytdlp(
                    details.get("upload_date") or details.get("timestamp")
                )
                if candidate.published_at is None:
                    warnings.append(f"date lookup returned no upload date for {candidate.url}")
            except Exception as exc:
                warnings.append(f"date lookup failed for {candidate.url}: {exc}")
    return final, dropped, outcome.used_channel