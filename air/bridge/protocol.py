"""One-shot JSON-line bridge skeleton shared by the browser-backed channels.

Bridge contract: the configured command receives the target URL as its final
argument, prints exactly one JSON object line on stdout, and reports failures
either through a nonzero exit code with a declared ``error_class`` in that
line or through structured flags (``login_required``, ``complete``,
``truncated``). ``run_bridge`` executes the command (timeout, captured
stderr), reads the single JSON line, and maps the mechanical failures --
timeout, unavailable driver, empty / multi-line / unparseable / non-dict
output -- to ``TIMEOUT`` | ``UPSTREAM_BROKEN``. Everything platform-specific
(declared error-class mapping, login / blocked / truncated handling, payload
shape validation) stays with the caller's domain validation.
"""

import json
import subprocess
import time
from dataclasses import dataclass

from ..errors import ErrorClass


@dataclass
class BridgeResult:
    """One completed bridge invocation, before any domain validation."""

    payload: dict
    elapsed_ms: float
    returncode: int
    stderr: str

    @property
    def login_required(self):
        return bool(self.payload.get("login_required"))

    @property
    def complete(self):
        return self.payload.get("complete") is True

    @property
    def truncated(self):
        return bool(self.payload.get("truncated"))


def run_bridge(command, url, *, timeout, timeout_reason, error, env=None):
    """Run ``command + [url]`` once and parse its single JSON output line.

    ``error`` builds the caller's exception from ``(ErrorClass, reason)``;
    this skeleton raises it for the mechanical failures and returns a
    :class:`BridgeResult` otherwise, leaving the payload's declared
    ``error_class`` and domain flags to the caller. ``env=None`` inherits
    ``os.environ``.
    """
    started = time.monotonic()
    try:
        completed = subprocess.run(
            list(command) + [url], capture_output=True, text=True,
            timeout=timeout, check=False, env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise error(ErrorClass.TIMEOUT, timeout_reason) from exc
    except (OSError, ValueError) as exc:
        raise error(ErrorClass.UPSTREAM_BROKEN, "browser_driver_unavailable") from exc
    elapsed_ms = round((time.monotonic() - started) * 1000, 2)
    output = completed.stdout.strip()
    if not output:
        raise error(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_json")
    # 行数判定不能靠 str.splitlines()：它按 Unicode 断行属性切分，U+2028 / U+0085 /
    # U+2029 这些码位都算换行，可在 JSON 字符串里合法出现的正文一旦带上它们，单行
    # JSON 就会被判成多行 → UPSTREAM_BROKEN。真正的契约是「stdout 是一个 JSON
    # 对象」，所以直接按契约解析：解析得过就接受，行数不必再数。
    try:
        payload = json.loads(output)
    except (json.JSONDecodeError, TypeError) as exc:
        if completed.returncode:
            raise error(ErrorClass.UPSTREAM_BROKEN, "browser_driver_error") from exc
        raise error(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_json") from exc
    if not isinstance(payload, dict):
        raise error(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_json")
    return BridgeResult(
        payload=payload, elapsed_ms=elapsed_ms,
        returncode=completed.returncode, stderr=completed.stderr or "",
    )
