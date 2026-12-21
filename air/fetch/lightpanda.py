"""Lightpanda lightweight JS-rendering middle tier for ``read_web`` (AGPL-3.0 external CLI).

Architecture (v0.4.2):
* Tier order: ``generic_http`` → ``lightpanda_fetch`` → live browser (if configured).
* Triggered only when ``generic_http`` returns short text or an obvious JS shell
  (empty root container, ``<noscript>`` warning, script-heavy payload).
* External binary only: AIR never bundles or modifies Lightpanda; when the
  binary is absent, ``read_web`` stays on ``generic_http`` and ``doctor``
  honestly reports ``NEED_CONFIG``.
* Strict validation prevents silent false-success (exit 0 + ``http_status=0``
  or empty body): checks ``200 <= http_status < 400``, minimum cleaned length,
  and significant gain over the HTTP baseline. If ``--strip-mode clutter`` is
  too short, retries once without clutter stripping before failing over.
* Configurable skip list (default: ``juejin.cn``, ``sspai.com``) bypasses the
  middle tier for sites verified to need a full browser.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import Any
from urllib.parse import urlparse

from ..common import PlatformError
from ..errors import ErrorClass

BIN_ENV = "AIR_LIGHTPANDA_BIN"
SKIP_HOSTS_ENV = "AIR_LIGHTPANDA_SKIP_HOSTS"
DISABLE_ENV = "AIR_LIGHTPANDA_DISABLE"
CHANNEL_ID = "lightpanda_fetch"
VERIFIED_VERSION = "1.0.9"
VERIFIED_SHA256 = "539417b087307056f3291b0792bfc4e50bec3cb408415b1fbc9af8ad66d58b06"

DEFAULT_SKIP_HOSTS = ("juejin.cn", "sspai.com", "bilibili.com")
DEFAULT_MIN_CHARS = 160
DEFAULT_HTTP_SHORT_THRESHOLD = 300
DEFAULT_MIN_GAIN_CHARS = 120
DEFAULT_WAIT_MS = 15000

INSTALL_HINT = (
    "lightpanda_not_installed: 未找到 lightpanda 可执行文件（可选外部依赖，AGPL-3.0，AIR 不打包）。"
    "安装官方二进制后加入 PATH，或设置 AIR_LIGHTPANDA_BIN=/path/to/lightpanda。"
)

_EMPTY_ROOT_RE = re.compile(
    r'<div[^>]+id=["\'](?:root|app|__next|__nuxt)["\'][^>]*>\s*</div>',
    re.IGNORECASE,
)
_NOSCRIPT_JS_RE = re.compile(
    r"<noscript[^>]*>.*?(?:javascript|enable\s+js|请开启|需要启用).*?</noscript>",
    re.IGNORECASE | re.DOTALL,
)
_SCRIPT_TAG_RE = re.compile(r"<script\b[^>]*>.*?</script>", re.IGNORECASE | re.DOTALL)


class LightpandaError(PlatformError):
    """Structured error from the Lightpanda middle-tier channel."""

    def __init__(self, detail: str, error_class: str | ErrorClass = ErrorClass.UPSTREAM_BROKEN):
        self.error_class = (
            error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        )
        super().__init__(detail)


def is_disabled(params: dict[str, Any] | None = None) -> bool:
    raw = (os.environ.get(DISABLE_ENV) or "").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    return bool((params or {}).get("disabled", False))


def resolve_lightpanda_bin(params: dict[str, Any] | None = None) -> str:
    """Locate ``lightpanda`` binary via AIR_LIGHTPANDA_BIN → params['binary'] → PATH."""
    for candidate in (
        (os.environ.get(BIN_ENV) or "").strip(),
        str((params or {}).get("binary") or "").strip(),
    ):
        if candidate:
            found = shutil.which(candidate) or (candidate if os.path.isfile(candidate) else None)
            if found:
                return found
    found = shutil.which("lightpanda")
    if found:
        return found
    raise LightpandaError(INSTALL_HINT, ErrorClass.NEED_CONFIG)


def skip_hosts_for(params: dict[str, Any] | None = None) -> tuple[str, ...]:
    """Return configured skip-list host suffixes (defaults + params + env)."""
    hosts = list((params or {}).get("skip_hosts") or DEFAULT_SKIP_HOSTS)
    raw_env = (os.environ.get(SKIP_HOSTS_ENV) or "").strip()
    if raw_env:
        hosts.extend(h.strip() for h in raw_env.split(",") if h.strip())
    deduped = []
    for h in hosts:
        norm = str(h).strip().lower().lstrip(".")
        if norm and norm not in deduped:
            deduped.append(norm)
    return tuple(deduped)


def skip_reason(url: str, params: dict[str, Any] | None = None) -> str | None:
    """If ``url`` matches the Lightpanda skip list, return a human-readable reason."""
    host = (urlparse(str(url or "")).hostname or "").lower()
    if not host:
        return None
    for suffix in skip_hosts_for(params):
        if host == suffix or host.endswith("." + suffix):
            return f"lightpanda_skipped_by_allowlist: 站点 {host} 在例外表（{suffix}）中，跳过中间档直达真浏览器"
    return None


def needs_js_render(
    raw_html: str,
    extracted_text: str,
    *,
    short_threshold: int = DEFAULT_HTTP_SHORT_THRESHOLD,
) -> tuple[bool, str]:
    """Decide whether HTTP output is too short or an obvious JS shell."""
    cleaned = re.sub(r"\s+", " ", str(extracted_text or "")).strip()
    if len(cleaned) < short_threshold:
        return True, f"http_text_short({len(cleaned)}<{short_threshold})"
    html_str = str(raw_html or "")
    if _EMPTY_ROOT_RE.search(html_str):
        return True, "js_empty_root_container"
    if _NOSCRIPT_JS_RE.search(html_str):
        return True, "js_noscript_warning"
    if len(html_str) > 4000:
        script_chars = sum(len(m.group(0)) for m in _SCRIPT_TAG_RE.finditer(html_str))
        if script_chars / max(len(html_str), 1) >= 0.65 and len(cleaned) < 1200:
            return True, "js_script_heavy_payload"
    return False, "http_sufficient"


def _clean_markdown_length(text: str) -> int:
    """Measure meaningful character count after collapsing blank/formatting noise."""
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    return len("\n".join(lines))


def _extract_json_fields(payload: dict[str, Any]) -> tuple[int, str, str]:
    """Extract ``(http_status, markdown_text, title)`` from Lightpanda ``--json`` output."""
    raw_status = (
        payload.get("http_status")
        if "http_status" in payload
        else payload.get("status", payload.get("status_code", 0))
    )
    try:
        status = int(raw_status or 0)
    except (TypeError, ValueError):
        status = 0
    content = str(
        payload.get("markdown")
        or payload.get("content")
        or payload.get("body")
        or payload.get("text")
        or ""
    ).strip()
    title = str(payload.get("title") or "").strip()
    return status, content, title


def _run_once(
    binary: str,
    url: str,
    *,
    strip_clutter: bool,
    wait_ms: int,
    timeout_s: float,
) -> tuple[int, str, str]:
    cmd = [
        binary,
        "fetch",
        url,
        "--dump",
        "markdown",
        "--json",
        "--fail-on-http-error",
        "--wait-until",
        "done",
        "--wait-ms",
        str(wait_ms),
    ]
    if strip_clutter:
        cmd.extend(["--strip-mode", "clutter"])
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except FileNotFoundError as exc:
        raise LightpandaError(INSTALL_HINT, ErrorClass.NEED_CONFIG) from exc
    except subprocess.TimeoutExpired as exc:
        raise LightpandaError(
            f"lightpanda_timeout: 渲染超过 {timeout_s:g}s",
            ErrorClass.TIMEOUT,
        ) from exc
    except OSError as exc:
        raise LightpandaError(f"lightpanda_exec_failed: {exc}", ErrorClass.UPSTREAM_BROKEN) from exc

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if proc.returncode != 0 and not stdout:
        raise LightpandaError(
            f"lightpanda_failed(rc={proc.returncode}): {stderr[:220] or 'empty output'}",
            ErrorClass.UPSTREAM_BROKEN,
        )
    if not stdout:
        raise LightpandaError("lightpanda_empty_output", ErrorClass.EMPTY_RESULT)
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise LightpandaError(
            f"lightpanda_invalid_json: {exc}",
            ErrorClass.UPSTREAM_BROKEN,
        ) from exc
    if not isinstance(payload, dict):
        raise LightpandaError("lightpanda_invalid_payload", ErrorClass.UPSTREAM_BROKEN)

    status, content, title = _extract_json_fields(payload)
    if status == 0 or not (200 <= status < 400):
        raise LightpandaError(
            f"lightpanda_bad_http_status: http_status={status}",
            ErrorClass.UPSTREAM_BROKEN,
        )
    return status, content, title


def _passes_validation(
    content: str,
    *,
    min_chars: int,
    http_baseline_chars: int,
    min_gain_chars: int,
) -> tuple[bool, int, str]:
    cleaned_len = _clean_markdown_length(content)
    if cleaned_len < min_chars:
        return False, cleaned_len, f"too_short({cleaned_len}<{min_chars})"
    if http_baseline_chars > 0:
        needed = max(int(http_baseline_chars * 1.5), http_baseline_chars + min_gain_chars)
        if cleaned_len < needed:
            return False, cleaned_len, f"insufficient_gain({cleaned_len}<{needed})"
    return True, cleaned_len, "ok"


def fetch_lightpanda(
    url: str,
    params: dict[str, Any] | None = None,
    *,
    http_baseline_chars: int = 0,
) -> dict[str, Any]:
    """Fetch a JS-rendered page via Lightpanda with clutter→full fallback and validation."""
    params = dict(params or {})
    if is_disabled(params):
        raise LightpandaError("lightpanda_disabled", ErrorClass.NEED_CONFIG)
    skipped = skip_reason(url, params)
    if skipped:
        raise LightpandaError(skipped, ErrorClass.INPUT_ERROR)

    binary = resolve_lightpanda_bin(params)
    wait_ms = int(params.get("wait_ms", DEFAULT_WAIT_MS))
    timeout_s = float(params.get("timeout_s", max(wait_ms / 1000.0 + 15.0, 30.0)))
    min_chars = int(params.get("min_chars", DEFAULT_MIN_CHARS))
    min_gain = int(params.get("min_gain_chars", DEFAULT_MIN_GAIN_CHARS))

    # 1. Try clutter-stripped mode first.
    status, content, title = _run_once(
        binary, url, strip_clutter=True, wait_ms=wait_ms, timeout_s=timeout_s
    )
    ok, cleaned_len, reason = _passes_validation(
        content,
        min_chars=min_chars,
        http_baseline_chars=http_baseline_chars,
        min_gain_chars=min_gain,
    )
    used_strip_mode = "clutter"

    # 2. If clutter-stripped output is too short, retry full dump once.
    if not ok:
        status2, content2, title2 = _run_once(
            binary, url, strip_clutter=False, wait_ms=wait_ms, timeout_s=timeout_s
        )
        ok2, cleaned_len2, reason2 = _passes_validation(
            content2,
            min_chars=min_chars,
            http_baseline_chars=http_baseline_chars,
            min_gain_chars=min_gain,
        )
        if not ok2:
            raise LightpandaError(
                f"lightpanda_validation_failed: clutter={reason}; full={reason2}",
                ErrorClass.EMPTY_RESULT,
            )
        status, content, title = status2, content2, title2 or title
        cleaned_len = cleaned_len2
        used_strip_mode = "full"

    result: dict[str, Any] = {
        "url": url,
        "text": content,
        "complete": True,
        "text_source": f"lightpanda_{used_strip_mode}",
        "http_status": status,
        "strip_mode": used_strip_mode,
        "cleaned_chars": cleaned_len,
    }
    if title:
        result["title"] = title
    return result


def probe_lightpanda(timeout: float, channel: dict[str, Any]) -> tuple[bool, str]:
    """Doctor probe: verify Lightpanda binary availability (honest NEED_CONFIG when absent)."""
    params = dict((channel or {}).get("params") or {})
    if is_disabled(params):
        raise LightpandaError("lightpanda_disabled (AIR_LIGHTPANDA_DISABLE=1)", ErrorClass.NEED_CONFIG)
    binary = resolve_lightpanda_bin(params)
    try:
        proc = subprocess.run(
            [binary, "version"],
            capture_output=True,
            text=True,
            timeout=min(float(timeout or 5), 10.0),
            check=False,
        )
        ver = (proc.stdout or proc.stderr or "").strip().splitlines()
        ver_str = ver[0][:80] if ver else "unknown"
    except Exception:
        ver_str = "available"
    return True, f"lightpanda middle tier ready ({ver_str}; skip_hosts={','.join(skip_hosts_for(params))})"
