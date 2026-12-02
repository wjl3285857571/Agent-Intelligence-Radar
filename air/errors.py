"""AIR's stable error classes and legacy reason-code mapping."""

import json
import socket
import subprocess
import urllib.error
from dataclasses import dataclass
from enum import Enum


class ErrorClass(str, Enum):
    INPUT_ERROR = "INPUT_ERROR"
    NEED_CONFIG = "NEED_CONFIG"
    NEED_CREDENTIAL = "NEED_CREDENTIAL"
    RATE_LIMITED = "RATE_LIMITED"
    TIMEOUT = "TIMEOUT"
    UPSTREAM_BROKEN = "UPSTREAM_BROKEN"
    PLATFORM_BLOCKED = "PLATFORM_BLOCKED"
    EMPTY_RESULT = "EMPTY_RESULT"


@dataclass(frozen=True)
class ClassifiedError:
    error_class: ErrorClass
    detail: str


_REASONS = {
    **dict.fromkeys(("missing_key", "no_api_key", "needs_login"), ErrorClass.NEED_CREDENTIAL),
    **dict.fromkeys(("ip_blocked", "platform_changed", "geo_blocked", "paywalled"), ErrorClass.PLATFORM_BLOCKED),
    **dict.fromkeys(("no_content", "no_subs_no_audio"), ErrorClass.EMPTY_RESULT),
    **dict.fromkeys(("bad_json", "asr_failed", "network"), ErrorClass.UPSTREAM_BROKEN),
    **dict.fromkeys(("unsupported", "missing_tool"), ErrorClass.INPUT_ERROR),
    "rate_limited": ErrorClass.RATE_LIMITED,
}


def classify(exc_or_reason) -> ClassifiedError:
    if isinstance(exc_or_reason, BaseException):
        declared_class = getattr(exc_or_reason, "error_class", None)
        if declared_class:
            try:
                category = ErrorClass(declared_class)
            except ValueError:
                category = ErrorClass.UPSTREAM_BROKEN
        elif isinstance(exc_or_reason, (TimeoutError, socket.timeout, subprocess.TimeoutExpired)):
            category = ErrorClass.TIMEOUT
        elif isinstance(exc_or_reason, urllib.error.HTTPError) and exc_or_reason.code == 429:
            category = ErrorClass.RATE_LIMITED
        elif isinstance(exc_or_reason, json.JSONDecodeError):
            category = ErrorClass.UPSTREAM_BROKEN
        elif isinstance(exc_or_reason, ValueError):
            category = ErrorClass.INPUT_ERROR
        else:
            category = ErrorClass.UPSTREAM_BROKEN
        return ClassifiedError(category, str(exc_or_reason) or type(exc_or_reason).__name__)
    reason = str(exc_or_reason)
    category = _REASONS.get(reason, ErrorClass.UPSTREAM_BROKEN)
    detail = reason if reason in _REASONS else f"Unknown reason: {reason}"
    return ClassifiedError(category, detail)