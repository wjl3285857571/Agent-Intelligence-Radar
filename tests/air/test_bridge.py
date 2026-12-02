"""Contract tests for the shared one-shot JSON-line bridge skeleton (S3).

The skeleton owns: command execution (timeout / env / captured stderr), the
single-JSON-line check, JSON parsing, and the mechanical failure mapping
(``TIMEOUT`` / ``UPSTREAM_BROKEN``). Everything declared in the payload
stays with the caller -- the skeleton returns it untouched.
"""

import json
import sys

import pytest

from air.bridge import BridgeResult, run_bridge
from air.errors import ErrorClass


class _FakeBridgeError(Exception):
    def __init__(self, error_class, reason):
        self.error_class = (
            error_class.value if hasattr(error_class, "value") else str(error_class)
        )
        self.reason = reason
        super().__init__(reason)


def _error(error_class, reason):
    return _FakeBridgeError(error_class, reason)


def _driver(tmp_path, stdout, exit_code=0):
    script = tmp_path / "bridge_driver.py"
    script.write_text(
        "import sys\n"
        f"sys.stdout.write({stdout!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return [sys.executable, str(script)]


def _raw_driver(tmp_path, text, exit_code=0):
    """A driver that writes ``text`` byte-for-byte (no escaping through repr)."""
    import base64

    script = tmp_path / "raw_driver.py"
    blob = base64.b64encode(text.encode("utf-8")).decode("ascii")
    script.write_text(
        "import base64, sys\n"
        f"sys.stdout.write(base64.b64decode({blob!r}).decode('utf-8'))\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return [sys.executable, str(script)]


def _run(command, url="https://x.example/1", **kwargs):
    return run_bridge(command, url, timeout=30.0,
                      timeout_reason="skeleton_timeout", error=_error, **kwargs)


def test_run_bridge_returns_structured_result_with_url_as_last_argument(tmp_path):
    script = tmp_path / "argv_driver.py"
    script.write_text(
        "import json, sys\n"
        "print(json.dumps({'url': sys.argv[-1], 'complete': True, "
        "'login_required': False, 'truncated': False}))\n",
        encoding="utf-8",
    )
    url = "https://x.example/2"
    result = _run([sys.executable, str(script)], url=url)
    assert isinstance(result, BridgeResult)
    assert result.payload["url"] == url
    assert result.returncode == 0
    assert isinstance(result.elapsed_ms, float) and result.elapsed_ms >= 0
    assert result.complete is True
    assert result.login_required is False
    assert result.truncated is False


def test_run_bridge_maps_timeout_to_timeout_class(tmp_path):
    script = tmp_path / "slow_driver.py"
    script.write_text("import time; time.sleep(2)\n", encoding="utf-8")
    with pytest.raises(_FakeBridgeError) as caught:
        run_bridge([sys.executable, str(script)], "https://x.example/1",
                   timeout=0.1, timeout_reason="skeleton_timeout", error=_error)
    assert caught.value.error_class == ErrorClass.TIMEOUT.value
    assert caught.value.reason == "skeleton_timeout"


def test_run_bridge_maps_missing_driver_to_upstream_broken():
    with pytest.raises(_FakeBridgeError) as caught:
        _run(["/nonexistent/bridge-binary-no-such-file"])
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.reason == "browser_driver_unavailable"


@pytest.mark.parametrize("stdout,exit_code,reason", [
    ("", 0, "invalid_browser_json"),
    ("\n", 0, "invalid_browser_json"),
    ("line one\nline two\n", 0, "invalid_browser_json"),
    ("not json at all\n", 0, "invalid_browser_json"),
    ("42\n", 0, "invalid_browser_json"),
    ("not json at all\n", 3, "browser_driver_error"),
])
def test_run_bridge_maps_broken_output_to_upstream_broken(tmp_path, stdout, exit_code, reason):
    with pytest.raises(_FakeBridgeError) as caught:
        _run(_driver(tmp_path, stdout, exit_code=exit_code))
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.reason == reason


def test_run_bridge_returns_nonzero_exit_for_caller_to_classify(tmp_path):
    result = _run(_driver(tmp_path, '{"error_class": "NEED_CREDENTIAL"}\n', exit_code=2))
    assert result.returncode == 2
    assert result.payload["error_class"] == "NEED_CREDENTIAL"


def test_run_bridge_keeps_captured_stderr(tmp_path):
    script = tmp_path / "noisy_driver.py"
    script.write_text(
        "import sys\n"
        "sys.stderr.write('bridge exploded\\n')\n"
        "sys.stdout.write('{}\\n')\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    result = _run([sys.executable, str(script)])
    assert result.returncode == 1
    assert "bridge exploded" in result.stderr


def test_run_bridge_passes_env_through_to_the_driver(tmp_path):
    script = tmp_path / "env_driver.py"
    script.write_text(
        "import json, os, sys\n"
        "print(json.dumps({'probe': os.environ.get('AIR_BRIDGE_PROBE', '')}))\n",
        encoding="utf-8",
    )
    import os
    result = _run([sys.executable, str(script)], env={**os.environ, "AIR_BRIDGE_PROBE": "on"})
    assert result.payload["probe"] == "on"


def test_run_bridge_flags_reflect_payload(tmp_path):
    result = _run(_driver(tmp_path, json.dumps(
        {"login_required": True, "complete": False, "truncated": True}) + "\n"))
    assert result.login_required is True
    assert result.complete is False
    assert result.truncated is True


def test_single_line_json_with_unicode_line_separators_is_accepted(tmp_path):
    """U+2028 / U+0085 是合法的 JSON 字符串内容，不能把它们当换行（4.1）。

    旧口径 len(output.splitlines()) != 1 会把这种单行 JSON 判成多行 →
    UPSTREAM_BROKEN。下面第一段断言就是当时的复现基线。
    """
    text = '{"t":"a\u2028b\u0085c"}'
    # 复现基线：splitlines() 把这两个码位当断行，旧口径据此拒收
    assert len(text.splitlines()) != 1

    result = _run(_raw_driver(tmp_path, text))

    assert result.payload == {"t": "a\u2028b\u0085c"}
    assert result.returncode == 0


def test_multi_line_json_output_is_still_accepted_when_it_parses(tmp_path):
    """口径说明：契约是「stdout 是一个 JSON 对象」，不是「恰好一行」。"""
    result = _run(_raw_driver(tmp_path, '{\n  "complete": true\n}\n'))

    assert result.payload == {"complete": True}
    assert result.complete is True
