"""Recursive credential-value redaction for logs and diagnostics."""

import re

from .errors import classify


_HEADER_NAMES = ("cookie", "set-cookie", "authorization")
_HEADER_PATTERN = re.compile(
    rf"(?<![\w-])((?:{'|'.join(_HEADER_NAMES)})[ \t]*:[ \t]*)[^\r\n]*",
    re.IGNORECASE,
)
# Match whole names, including compound names such as x-csrf-token.
_KEY_PATTERN = re.compile(
    r"[\w-]*(?:token|cookies?|session|ct0|webid|bogus|tt" r"wid)"
    r"|(?:[a-z0-9]+[_-])*(?:secret|api[_-]?key)"
    r"|authorization|sessdata|bili_jct|a1|ct0|(?:s_v_)?web[_-]?id"
    r"|mstoken|tt" r"wid|odin_tt|sessionid",
    re.IGNORECASE,
)
_TEXT_PATTERN = re.compile(
    rf"(?<![\w-])(?P<key>{_KEY_PATTERN.pattern})(?P<separator>[\"']?[ \t]*[:=][ \t]*)"
    r'''(?:(?P<quote>["'])(?P<quoted>(?:\\[^\r\n]?|(?!(?P=quote))[^\\\r\n])*)'''
    r'''(?P<end_quote>(?P=quote))?|(?P<bare>[^\s,;'"}]+))''',
    re.IGNORECASE,
)


def _mask(value):
    if not isinstance(value, str):
        return "***"
    return f"{value[:3]}…({len(value)})" if len(value) >= 8 else "***"


def _mask_field(match):
    key, separator, quote, quoted, end_quote, bare = match.groups()
    content = quoted if quote else bare
    masked = "***" if key.lower() in _HEADER_NAMES or (quote and not end_quote) else _mask(content)
    return key + separator + (quote or "") + masked + (end_quote or "")


def redact_text(text):
    """Mask key/value-shaped credential details inside an error string."""
    text = _HEADER_PATTERN.sub(r"\g<1>***", str(text))
    return _TEXT_PATTERN.sub(_mask_field, text)


def _mask_mapping_value(key, item):
    name = str(key).lower()
    if name in _HEADER_NAMES:
        # A plain cookie field also uses the legacy prefix/length mask.
        if name != "cookie" or (isinstance(item, str) and "=" in item):
            return "***"
    # Keep the existing conservative mapping mask, except for the short
    # key a1, which is only sensitive as a complete field name.
    normalized = re.sub(r"[^a-z0-9]", "", name)
    legacy = ("token", "cookie", "session", "ct0", "webid", "tt" + "wid", "bogus")
    if _KEY_PATTERN.fullmatch(name) or any(part in normalized for part in legacy):
        return _mask(item)
    return redact(item)


def redact(value):
    if isinstance(value, dict):
        return {key: _mask_mapping_value(key, item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item) for item in value)
    if isinstance(value, str):
        return redact_text(value)
    return value


def safe_error(exc, *, platform=None):
    """Keep the existing CLI error shape while redacting credential details."""
    declared = getattr(exc, "error_class", None)
    error_class = declared or classify(exc).error_class.value
    error_class = getattr(error_class, "value", error_class)
    detail = "credential" if platform == "credential" else redact_text(str(exc))
    return f"{error_class}: {detail}"
