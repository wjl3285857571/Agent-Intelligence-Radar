"""X (Twitter) external-subprocess channels backed by ``muse-xkit`` (MIT).

Design boundary (v0.4.2):
* External subprocess only: AIR never vendors xkit source code and never
  invokes ``media`` downloads or ``grok`` legs.
* Guardrails are enforced on every invocation: ``XKIT_SEARXNG_AUTOSTART=0``,
  ``XKIT_TOR_AUTOPROBE=0``, isolated temporary ``XKIT_STATE``, and keyed
  search legs (Tavily/Exa/Keenable/AIMLAPI) stripped/disabled by default so
  AIR's own discovery quotas are not silently consumed.
* Search (``x_xkit_search``) is index-based (non-realtime) discovery only;
  post body fetching remains on AIR's existing ``fetch_x_post`` chain.
* Article links (``x.com/i/article/...`` or ``x.com/<handle>/article/...``)
  are explicitly tagged as preview-only; full articles stay on ``x_browser``.
* Comments (``x_xkit_comments``) enforce page/count caps, deduplicate the
  root tweet, and honestly report completeness (``possibly_incomplete``).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..common import PlatformError, normalize_datetime
from ..errors import ErrorClass

CMD_ENV = "AIR_XKIT_CMD"
ALLOW_KEYED_ENV = "AIR_XKIT_ALLOW_KEYED"
CHANNEL_SEARCH = "x_xkit_search"
CHANNEL_COMMENTS = "x_xkit_comments"
ACTION_COMMENTS = "fetch_x_comments"

INSTALL_HINT = (
    "xkit_not_installed: 未找到 xkit 可执行文件。"
    "可安装 muse-xkit（MIT）并加入 PATH，或设置 AIR_XKIT_CMD=\"python3 /path/to/xkit.py\"。"
)

_ARTICLE_URL_RE = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/(?:i|[A-Za-z0-9_]{1,15})/article/\d+",
    re.IGNORECASE,
)
_STATUS_URL_RE = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/(\d+)",
    re.IGNORECASE,
)
_COMMENT_HEADER_RE = re.compile(
    r"^@([A-Za-z0-9_]+)\s+\((\d+)\)\s+\[(.*?)\]\s*$"
)
_REPLIES_SUMMARY_RE = re.compile(
    r"^---\s+replies\s+\((\d+)\s+shown,\s+(\d+)\s+page\(s\)\)\s+---$"
)
_STAT_PAIR_RE = re.compile(r"\b(likes|reposts|replies|bookmarks|views)=(\d+)\b")

_KEYED_ENV_KEYS = (
    "XKIT_TAVILY_API_KEY",
    "XKIT_EXA_API_KEY",
    "TAVILY_API_KEY",
    "EXA_API_KEY",
    "XKIT_KEENABLE_API_KEY",
    "XKIT_AIMLAPI_API_KEY",
    "XKIT_WEIR_CMD",
)


class XkitError(PlatformError):
    """Structured error from the xkit subprocess channel."""

    def __init__(self, detail: str, error_class: str | ErrorClass = ErrorClass.UPSTREAM_BROKEN):
        self.error_class = (
            error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        )
        super().__init__(detail)


def resolve_xkit_command(params: dict[str, Any] | None = None) -> list[str]:
    """Locate xkit CLI: AIR_XKIT_CMD → params['command'] → PATH (xkit / xkit.py)."""
    raw_env = (os.environ.get(CMD_ENV) or "").strip()
    if raw_env:
        parts = shlex.split(raw_env)
        if parts:
            return parts
    raw_param = str((params or {}).get("command") or "").strip()
    if raw_param:
        parts = shlex.split(raw_param)
        if parts:
            return parts
    for binary in ("xkit", "xkit.py"):
        found = shutil.which(binary)
        if found:
            return [found]
    raise XkitError(INSTALL_HINT, ErrorClass.NEED_CONFIG)


def _allow_keyed(params: dict[str, Any] | None = None) -> bool:
    raw = (os.environ.get(ALLOW_KEYED_ENV) or "").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    return bool((params or {}).get("allow_keyed_legs", False))


def _build_env(state_file: Path, params: dict[str, Any] | None = None) -> dict[str, str]:
    """Build hardened environment for xkit subprocess."""
    env = dict(os.environ)
    env["XKIT_SEARXNG_AUTOSTART"] = "0"
    env["XKIT_TOR_AUTOPROBE"] = "0"
    env["XKIT_STATE"] = str(state_file)
    if not _allow_keyed(params):
        for key in _KEYED_ENV_KEYS:
            env.pop(key, None)
        env["XKIT_TAVILY"] = "0"
        env["XKIT_EXA"] = "0"
        env["XKIT_KEENABLE"] = "0"
        env["XKIT_AIMLAPI"] = "0"
    probe_cap = (params or {}).get("status_probe_cap_s")
    if probe_cap is not None:
        env["XKIT_STATUS_PROBE_CAP"] = str(probe_cap)
    return env


def _classify_error_message(message: str) -> ErrorClass:
    low = (message or "").lower()
    if "429" in low or "rate limit" in low or "too many request" in low:
        return ErrorClass.RATE_LIMITED
    if "timeout" in low or "timed out" in low or "deadline" in low:
        return ErrorClass.TIMEOUT
    if "could not parse" in low or "invalid" in low:
        return ErrorClass.INPUT_ERROR
    return ErrorClass.UPSTREAM_BROKEN


def _run_xkit_json(
    subargs: list[str],
    *,
    params: dict[str, Any] | None = None,
    timeout_s: float = 45.0,
) -> tuple[dict[str, Any], str]:
    """Run xkit with ``--json`` and parse its JSON envelope."""
    cmd = resolve_xkit_command(params)
    full_cmd = [*cmd, *subargs]
    if "--json" not in full_cmd:
        full_cmd.append("--json")

    with tempfile.TemporaryDirectory(prefix="air-xkit-") as tmpdir:
        state_path = Path(tmpdir) / "state.json"
        env = _build_env(state_path, params)
        try:
            proc = subprocess.run(
                full_cmd,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                env=env,
                check=False,
            )
        except FileNotFoundError as exc:
            raise XkitError(INSTALL_HINT, ErrorClass.NEED_CONFIG) from exc
        except subprocess.TimeoutExpired as exc:
            raise XkitError(
                f"xkit_timeout: xkit 超过 {timeout_s:g}s 未返回",
                ErrorClass.TIMEOUT,
            ) from exc
        except OSError as exc:
            raise XkitError(f"xkit_exec_failed: {exc}", ErrorClass.UPSTREAM_BROKEN) from exc

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if not stdout:
        err_msg = stderr[:240] or f"xkit exited {proc.returncode} with empty stdout"
        raise XkitError(f"xkit_empty_output: {err_msg}", _classify_error_message(err_msg))

    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise XkitError(
            f"xkit_invalid_json: {exc} (head={stdout[:120]!r})",
            ErrorClass.UPSTREAM_BROKEN,
        ) from exc

    if not isinstance(payload, dict):
        raise XkitError("xkit_invalid_envelope: expected JSON object", ErrorClass.UPSTREAM_BROKEN)

    if payload.get("ok") is False or proc.returncode != 0:
        err_detail = str(
            payload.get("error")
            or payload.get("message")
            or stderr
            or f"exit code {proc.returncode}"
        ).strip()[:240]
        raise XkitError(
            f"xkit_failed: {err_detail}",
            _classify_error_message(err_detail),
        )
    return payload, stderr


def _has_article_link(url: str, text: str) -> str:
    for candidate in (url, text):
        m = _ARTICLE_URL_RE.search(candidate or "")
        if m:
            return m.group(0)
    return ""


def _parse_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def search_x_xkit(
    query: str,
    params: dict[str, Any] | None = None,
    *,
    limit: int = 10,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run ``xkit search <query> --json`` and return ``(rows, diagnostics)`` for ``search_x_topic``."""
    params = dict(params or {})
    count = max(1, min(int(params.get("count") or limit or 10), 50))
    timeout_s = float(params.get("timeout_s", 45))

    payload, stderr = _run_xkit_json(
        ["search", query, "--count", str(count), "--json"],
        params=params,
        timeout_s=timeout_s,
    )
    raw_posts = payload.get("posts")
    if raw_posts is None and isinstance(payload.get("data"), dict):
        raw_posts = payload["data"].get("posts")
    if not isinstance(raw_posts, list) or not raw_posts:
        raise XkitError(
            "xkit_no_results: xkit 索引搜索未返回匹配帖子",
            ErrorClass.EMPTY_RESULT,
        )

    rows: list[dict[str, Any]] = []
    article_preview_count = 0
    for item in raw_posts:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        handle = str(item.get("handle") or "").lstrip("@").strip()
        tid = str(item.get("id") or "").strip()
        if not url and handle and tid:
            url = f"https://x.com/{handle}/status/{tid}"
        if not url:
            continue
        text = str(item.get("text") or "").strip()
        article_url = _has_article_link(url, text)
        is_article_preview = bool(article_url)
        if is_article_preview:
            article_preview_count += 1
        stats = item.get("stats") if isinstance(item.get("stats"), dict) else {}
        metrics: dict[str, Any] = {}
        for k in ("likes", "reposts", "replies", "bookmarks", "views"):
            val = _parse_int(stats.get(k))
            if val is not None:
                metrics[k] = val
        if is_article_preview:
            metrics["article_preview_only"] = True
        rows.append({
            "id": tid,
            "url": url,
            "author": f"@{handle}" if handle else "",
            "text": text,
            "published_at": normalize_datetime(item.get("date"), "auto") if item.get("date") else None,
            "metrics": metrics or None,
            "engine": str(item.get("engine") or ""),
            "index_only": True,
            "freshness": "index",
            "article_preview_only": is_article_preview,
            "article_url": article_url,
            "preview_note": (
                "X 长文仅预览，完整全文请走登录态 x_browser 通道"
                if is_article_preview
                else ""
            ),
        })

    if not rows:
        raise XkitError(
            "xkit_no_valid_posts: xkit 返回结果缺少有效链接",
            ErrorClass.EMPTY_RESULT,
        )

    diagnostics = {
        "via": str(payload.get("via") or ""),
        "xkit_channel": str(payload.get("channel") or ""),
        "index_only": True,
        "freshness": "index",
        "keyed_legs_enabled": _allow_keyed(params),
        "article_preview_count": article_preview_count,
        "row_count": len(rows),
        "stderr_note": stderr[:200] if stderr else "",
    }
    return rows, diagnostics


def _parse_comments_text(
    text: str,
    root_tid: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], int | None, int]:
    """Parse xkit ``comments --json`` ``data.text`` into root + deduplicated replies."""
    section = "unknown"
    pages_fetched = 0
    root_post: dict[str, Any] | None = None
    root_replies_total: int | None = None
    replies: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    lines = (text or "").splitlines()
    idx = 0
    while idx < len(lines):
        line = lines[idx].strip()
        if line.startswith("--- thread"):
            section = "thread"
            idx += 1
            continue
        m_rep = _REPLIES_SUMMARY_RE.match(line)
        if m_rep:
            section = "replies"
            pages_fetched = int(m_rep.group(2))
            idx += 1
            continue
        if line.startswith("### ROOT POST:"):
            section = "root"
            line = line[len("### ROOT POST:"):].strip()

        m_hdr = _COMMENT_HEADER_RE.match(line)
        if not m_hdr:
            idx += 1
            continue

        handle, tid, meta_blob = m_hdr.group(1), m_hdr.group(2), m_hdr.group(3)
        stats = {k: int(v) for k, v in _STAT_PAIR_RE.findall(meta_blob)}
        body_lines: list[str] = []
        idx += 1
        in_tag = False
        while idx < len(lines):
            cur = lines[idx]
            stripped = cur.strip()
            if stripped == "<untrusted_post>":
                in_tag = True
                idx += 1
                continue
            if stripped == "</untrusted_post>":
                idx += 1
                break
            if in_tag:
                body_lines.append(stripped)
                idx += 1
                continue
            if (
                stripped.startswith("--- ")
                or stripped.startswith("### ROOT POST:")
                or _COMMENT_HEADER_RE.match(stripped)
            ):
                break
            idx += 1

        body = "\n".join(b for b in body_lines if b).strip()
        article_url = _has_article_link("", body)
        entry = {
            "id": tid,
            "author": f"@{handle}",
            "url": f"https://x.com/{handle}/status/{tid}",
            "body": body,
            "metrics": stats or None,
            "article_preview_only": bool(article_url),
            "article_url": article_url,
        }
        if section in {"thread", "root"} and (tid == root_tid or root_post is None):
            root_post = entry
            if "replies" in stats:
                root_replies_total = stats["replies"]
            continue
        if tid == root_tid or tid in seen_ids:
            continue
        seen_ids.add(tid)
        replies.append(entry)

    return root_post, replies, root_replies_total, pages_fetched


def fetch_x_comments_xkit(
    url: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fetch paginated X post comments via ``xkit comments --json`` with caps & honesty flags."""
    raw_url = str(url or "").strip()
    if _ARTICLE_URL_RE.search(raw_url):
        raise XkitError(
            "x_article_preview_only: X 长文（/article/）链接不支持评论抓取，完整全文请走登录态 x_browser 通道",
            ErrorClass.INPUT_ERROR,
        )
    m_status = _STATUS_URL_RE.search(raw_url)
    if not m_status:
        raise XkitError(
            f"invalid_x_status_url: 非有效 X 帖子链接（{raw_url!r}）",
            ErrorClass.INPUT_ERROR,
        )
    root_handle, root_tid = m_status.group(1), m_status.group(2)

    params = dict(params or {})
    max_count = max(1, min(int(params.get("count", 50)), 200))
    max_pages = max(1, min(int(params.get("pages", 5)), 10))
    timeout_s = float(params.get("timeout_s", 60))

    payload, stderr = _run_xkit_json(
        ["comments", raw_url, "--count", str(max_count), "--pages", str(max_pages), "--json"],
        params=params,
        timeout_s=timeout_s,
    )

    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    structured_replies = payload.get("replies") or data.get("replies") or payload.get("comments")
    root_post: dict[str, Any] | None = None
    root_replies_total: int | None = None
    pages_fetched = 0

    if isinstance(structured_replies, list):
        replies: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in structured_replies:
            if not isinstance(item, dict):
                continue
            tid = str(item.get("id") or "").strip()
            if not tid or tid == root_tid or tid in seen:
                continue
            seen.add(tid)
            handle = str(item.get("handle") or item.get("author") or "").lstrip("@").strip()
            body = str(item.get("text") or item.get("body") or "").strip()
            article_url = _has_article_link("", body)
            replies.append({
                "id": tid,
                "author": f"@{handle}" if handle else "",
                "url": f"https://x.com/{handle}/status/{tid}" if handle else "",
                "body": body,
                "metrics": item.get("stats") if isinstance(item.get("stats"), dict) else None,
                "article_preview_only": bool(article_url),
                "article_url": article_url,
            })
        pages_fetched = int(payload.get("pages") or data.get("pages") or 1)
        root_replies_total = _parse_int(payload.get("total_replies") or data.get("total_replies"))
    else:
        raw_text = str(data.get("text") or payload.get("text") or "")
        root_post, replies, root_replies_total, pages_fetched = _parse_comments_text(
            raw_text, root_tid
        )

    if not replies:
        raise XkitError(
            "no_comments: xkit 未获取到评论（帖子可能无评论或上游分页超时）",
            ErrorClass.EMPTY_RESULT,
        )

    hit_timeout_in_stderr = "timed out" in stderr.lower() or "timeout" in stderr.lower()
    possibly_incomplete = bool(
        hit_timeout_in_stderr
        or (pages_fetched >= max_pages)
        or (len(replies) >= max_count)
        or (root_replies_total is not None and len(replies) < root_replies_total)
    )
    reasons = []
    if hit_timeout_in_stderr:
        reasons.append("上游分页单页超时")
    if pages_fetched >= max_pages:
        reasons.append(f"已达页数上限({max_pages})")
    if len(replies) >= max_count:
        reasons.append(f"已达条数上限({max_count})")
    if root_replies_total is not None and len(replies) < root_replies_total:
        reasons.append(f"已取 {len(replies)} / 根帖标称 {root_replies_total} 条")

    completeness_note = (
        f"已取 {len(replies)} 条（{pages_fetched} 页），可能未取全：" + "；".join(reasons)
        if possibly_incomplete
        else f"已取 {len(replies)} 条（{pages_fetched} 页）"
    )

    rendered = "\n".join(
        f"- {item['author'] or 'unknown'} ({item['id']}): {item['body']}"
        for item in replies
    )
    return {
        "platform": "x",
        "channel": CHANNEL_COMMENTS,
        "url": raw_url,
        "post_id": root_tid,
        "author": f"@{root_handle}",
        "root_post": root_post,
        "comments": replies,
        "fetched_count": len(replies),
        "comment_count": root_replies_total if root_replies_total is not None else len(replies),
        "visible_comment_count": len(replies),
        "pages_fetched": pages_fetched,
        "max_pages": max_pages,
        "max_count": max_count,
        "possibly_incomplete": possibly_incomplete,
        "completeness_note": completeness_note,
        "complete": not possibly_incomplete,
        "text": rendered,
        "text_source": "xkit_comments",
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def probe_xkit_status(timeout: float, channel: dict[str, Any]) -> tuple[bool, str]:
    """Doctor probe: run ``xkit status --json`` and surface per-leg health matrix."""
    params = dict((channel or {}).get("params") or {})
    # Keep doctor fast while still exercising the real status matrix.
    params.setdefault("status_probe_cap_s", min(max(int(timeout or 10), 3), 10))
    payload, _stderr = _run_xkit_json(
        ["status", "--json"],
        params=params,
        timeout_s=max(float(timeout or 15), 25.0),
    )
    text = str((payload.get("data") or {}).get("text") or payload.get("text") or "")
    ok_legs, down_legs, skip_legs = [], [], []
    for line in text.splitlines():
        s = line.strip()
        m = re.match(r"^(OK|DOWN|SKIP)\s+([A-Za-z0-9_.-]+)", s)
        if not m:
            continue
        state, name = m.group(1), m.group(2)
        if state == "OK":
            ok_legs.append(name)
        elif state == "DOWN":
            down_legs.append(name)
        else:
            skip_legs.append(name)
    summary = (
        f"xkit ok (index-only/non-realtime; legs: OK={len(ok_legs)} "
        f"DOWN={len(down_legs)} SKIP={len(skip_legs)}"
    )
    if ok_legs:
        summary += f"; up={','.join(ok_legs[:6])}"
    if down_legs:
        summary += f"; down={','.join(down_legs[:6])}"
    summary += ")"
    return True, summary
