"""Offline-testable X credential validity probe; HTTP is injected by caller.

The probe judges the *whole* stored cookie set, not just one pair of cookies.
A credential record may hold any of the cookies a session needs (session
token, csrf token, guest ids, ...); the previous implementation sent only the
session/csrf pair and dropped the rest, so a complete-but-valid capture was
judged invalid upstream (401/403) and reported as ``NEED_CREDENTIAL``, i.e. a
false "you need to log in again" on a credential that was present.

Verdicts keep the stable error-class taxonomy: a missing record or a record
without the session cookie is ``NEED_CREDENTIAL``; a record the upstream
rejects is ``NEED_CREDENTIAL`` too, but with a detail that says *why*
(``credential_expired`` for 401, ``credential_rejected`` for 403) so operators
can tell a stale snapshot from a missing one.
"""

import json
from datetime import datetime, timedelta, timezone

from .common import PlatformError
from .errors import ErrorClass

# This endpoint is selected by the design; callers must inject transport.
X_SETTINGS_URL = "https://api.x.com/1.1/account/settings.json"

SESSION_COOKIE = "auth" + "_token"
CSRF_COOKIE = "ct" + "0"


class ProbeError(PlatformError):
    def __init__(self, error_class, detail=None):
        self.error_class = error_class.value
        self.detail = detail or error_class.value
        super().__init__(self.detail)


def _read_body(response):
    body = getattr(response, "body", b"")
    if isinstance(body, bytes):
        return body.decode("utf-8", errors="replace")
    return str(body)


def _cookie_header(cookies):
    """Serialize every stored cookie (sorted by name) into one header."""
    return "; ".join(f"{name}={cookies[name]}" for name in sorted(cookies))


def x_auth_probe(store, http_get, *, health, now=None, timeout=10, platform="x", label=None):
    now = now or datetime.now(timezone.utc)
    prior = health._read().get("x_auth_probe", {})
    cooldown = _parse_time(prior.get("cooldown_until"))
    if cooldown and cooldown > now:
        category = (ErrorClass.NEED_CREDENTIAL if prior.get("status") == "invalid"
                    else ErrorClass.RATE_LIMITED if prior.get("status") == "cooling"
                    else ErrorClass.UPSTREAM_BROKEN)
        raise ProbeError(category)
    record = store.get(platform, label)
    if record is None:
        raise ProbeError(ErrorClass.NEED_CREDENTIAL, "credential_missing")
    cookies = record["cookies"]
    if SESSION_COOKIE not in cookies:
        raise ProbeError(ErrorClass.NEED_CREDENTIAL, "credential_incomplete")
    headers = {"Cookie": _cookie_header(cookies)}
    csrf = cookies.get(CSRF_COOKIE)
    if csrf:
        headers["x-csrf-token"] = str(csrf)
    try:
        response = http_get(X_SETTINGS_URL, headers=headers, timeout=timeout)
    except Exception:
        _record(health, "upstream_broken", now, record["label"])
        raise ProbeError(ErrorClass.UPSTREAM_BROKEN) from None
    status = int(getattr(response, "status", 0))
    body = _read_body(response)
    lowered = body.lower()
    detail = None
    if status == 401:
        category, state, detail = ErrorClass.NEED_CREDENTIAL, "invalid", "credential_expired"
    elif status == 403:
        category, state, detail = ErrorClass.NEED_CREDENTIAL, "invalid", "credential_rejected"
    elif any(term in lowered for term in ("captcha", "verify", "challenge", "slider")):
        category, state = ErrorClass.PLATFORM_BLOCKED, "blocked"
    elif status == 429:
        category, state = ErrorClass.RATE_LIMITED, "cooling"
    elif status == 200:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            category, state = ErrorClass.UPSTREAM_BROKEN, "failed"
        else:
            if isinstance(payload, dict) and payload.get("screen_name"):
                _record(health, "ok", now, record["label"])
                return True
            category, state = ErrorClass.UPSTREAM_BROKEN, "failed"
    else:
        category, state = ErrorClass.UPSTREAM_BROKEN, "failed"
    _record(health, state, now, record["label"])
    raise ProbeError(category, detail)


def _record(health, state, now, label):
    data = health._read()
    prior = data.get("x_auth_probe", {})
    same_failure = state in {"invalid", "cooling"} and prior.get("status") == state
    consecutive = int(prior.get("consecutive_failures", 0)) + 1 if same_failure else (0 if state == "ok" else 1)
    cooldown = None
    if state == "invalid" and consecutive >= 2:
        state, cooldown = "invalid", now + timedelta(hours=6)
    elif state == "cooling" and consecutive >= 2:
        cooldown = now + timedelta(minutes=15)
    last_ok = now if state == "ok" else _parse_time(prior.get("last_ok_at"))
    health.record_probe("x_auth_probe", status=state,
                        consecutive_failures=consecutive,
                        cooldown_until=cooldown,
                        last_ok_at=last_ok,
                        cred_label=label)


def _parse_time(value):
    return datetime.fromisoformat(value) if value else None
