"""Load and execute AIR's ordered channel registry."""

import os
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .common import PlatformError
from .errors import ErrorClass, classify
from .health import HealthStore
from .models import ChannelAttempt, FetchOutcome
from .credentials import CredentialError, get_credential_store, parse_reference
from .redact import redact_text


class RegistryError(ValueError):
    pass


# 只有这几类说明「通道自己坏了」，才计入熔断（consecutive_failures → cooldown）。
# INPUT_ERROR / EMPTY_RESULT 是这一次输入或这一次结果的问题，NEED_CREDENTIAL 是
# 配置问题：三类都只记一次 attempt，不推进熔断，否则调用方换个输入就再也试不到
# 这条通道了（历史上正是这样把好好的通道冻住的）。
CIRCUIT_BREAKING_ERRORS = frozenset({
    ErrorClass.UPSTREAM_BROKEN,
    ErrorClass.TIMEOUT,
    ErrorClass.PLATFORM_BLOCKED,
    ErrorClass.RATE_LIMITED,
})


class AllChannelsFailed(RuntimeError):
    def __init__(self, action, attempts, original_exceptions, cooling_until=None):
        self.action = action
        self.attempts = attempts
        self.original_exceptions = original_exceptions
        self.cooling_until = dict(cooling_until or {})
        if original_exceptions:
            self.error_class = classify(original_exceptions[-1]).error_class.value
            message = f"All channels failed for {action}: {len(original_exceptions)} errors"
            summary = "; ".join(
                f"{attempt.channel_id}={getattr(attempt.error_class, 'value', attempt.error_class)}"
                for attempt in attempts if not attempt.skipped and not attempt.ok
            )
            if summary:
                # 逐通道摘要（E5）：只留最后一个错误类会把前面的 NEED_CREDENTIAL
                # 完全盖掉，读者看不出「其实有一条只是没凭据」。
                message += f" (attempts: {redact_text(summary)})"
                # 子类型只活在 detail 里（如 INPUT_ERROR: pagination_unsupported），
                # 只印错误类等于把「为什么」吞掉，所以把最后一个错误的 detail
                # 也带上；凭据通道的占位 detail 与摘要重复，会被下面判重跳过。
                last_detail = redact_text(str(original_exceptions[-1]))
                if last_detail and last_detail not in message:
                    message += f" — {last_detail}"
        else:
            # 一条通道都没真正跑过 = 全部在冷却里。报成「0 errors」会让调用方
            # 以为链路没被尝试，也看不出什么时候能再试。
            self.error_class = ErrorClass.UPSTREAM_BROKEN.value
            thaw = min((value for value in self.cooling_until.values() if value), default=None)
            if self.cooling_until:
                stamped = thaw.isoformat() if thaw else "unknown (no cooldown timestamp recorded)"
                message = (f"All channels for {action} are cooling down: none was attempted; "
                           f"earliest thaw at {stamped}")
            else:
                message = f"All channels failed for {action}: no channel was available to run"
        super().__init__(message)


class MissingCredential(PlatformError):
    error_class = "NEED_CREDENTIAL"

    def __init__(self):
        super().__init__("NEED_CREDENTIAL")


class SafeChannelError(PlatformError):
    def __init__(self, error_class):
        self.error_class = error_class
        super().__init__(error_class)


def _keys(value, allowed, required, label):
    if not isinstance(value, dict):
        raise RegistryError(f"{label} must be a mapping")
    missing = required - value.keys()
    unknown = value.keys() - allowed
    if missing:
        raise RegistryError(f"{label} missing field(s): {', '.join(sorted(missing))}")
    if unknown:
        raise RegistryError(f"{label} unknown field(s): {', '.join(sorted(unknown))}")


def _validate_platform_fetch(section):
    """Validate the optional ``platform_fetch`` section.

    Each entry names one discovery platform and states whether that platform
    has a fetch channel able to produce body text (``fetchable``), optionally
    with the channel id and the measured evidence behind the flag.
    """
    if section is None:
        return
    if not isinstance(section, dict):
        raise RegistryError("platform_fetch must be a mapping")
    for platform, entry in section.items():
        label = f"platform_fetch.{platform}"
        if not isinstance(entry, dict):
            raise RegistryError(f"{label} must be a mapping")
        _keys(entry, {"fetchable", "channel", "evidence"}, {"fetchable"}, label)
        if not isinstance(entry["fetchable"], bool):
            raise RegistryError(f"{label}.fetchable must be a boolean")
        for field in ("channel", "evidence"):
            if field in entry and not isinstance(entry[field], str):
                raise RegistryError(f"{label}.{field} must be a string")


def load_registry(path=None):
    selected = path or os.environ.get("AIR_REGISTRY_PATH") or Path(__file__).with_name("registry.yaml")
    try:
        data = yaml.safe_load(Path(selected).expanduser().read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise RegistryError(f"Cannot load registry {selected}: {exc}") from exc
    _keys(data, {"version", "defaults", "actions", "platform_fetch"},
          {"version", "defaults", "actions"}, "registry")
    if data["version"] != 1:
        raise RegistryError("registry.version must be 1")
    _keys(data["defaults"], {"failure_window_hours", "max_consecutive_failures", "cooldown_hours"},
          {"failure_window_hours", "max_consecutive_failures", "cooldown_hours"}, "defaults")
    _validate_platform_fetch(data.get("platform_fetch"))
    if not isinstance(data["actions"], dict):
        raise RegistryError("actions must be a mapping")
    for action_id, action in data["actions"].items():
        label = f"actions.{action_id}"
        _keys(action, {"platform", "kind", "channels"}, {"platform", "kind", "channels"}, label)
        if action["kind"] not in {"fetch", "search", "discover"}:
            raise RegistryError(f"{label}.kind must be fetch, search, or discover")
        if not isinstance(action["channels"], list):
            raise RegistryError(f"{label}.channels must be a list")
        seen = set()
        for channel in action["channels"]:
            channel_id = channel.get("id", "<missing>") if isinstance(channel, dict) else "<invalid>"
            channel_label = f"{label} channel {channel_id}"
            _keys(channel, {"id", "probe", "params", "needs", "optional_needs", "cooldown_hours"}, {"id", "probe"}, channel_label)
            if channel["id"] in seen:
                raise RegistryError(f"{channel_label}: duplicate id")
            seen.add(channel["id"])
            if not isinstance(channel.get("params", {}), dict):
                raise RegistryError(f"{channel_label} field params must be a mapping")
            for field in ("needs", "optional_needs"):
                if field in channel and not isinstance(channel[field], str):
                    raise RegistryError(f"{channel_label} field {field} must be a string")
            if "cooldown_hours" in channel:
                ch_cd = channel["cooldown_hours"]
                if isinstance(ch_cd, bool) or not isinstance(ch_cd, (int, float)) or ch_cd <= 0:
                    raise RegistryError(f"{channel_label} field cooldown_hours must be a positive number")
    return data


def ordered_channels(action, health=None, now=None, registry=None):
    registry = registry or load_registry()
    if action not in registry["actions"]:
        raise RegistryError(f"Unknown action: {action}")
    health = health or HealthStore()
    now = now or datetime.now(timezone.utc)
    channels = registry["actions"][action]["channels"]
    available, cooling = [], []
    for channel in channels:
        selected = dict(channel)
        selected["skipped"] = not health.is_available(channel["id"], now)
        (available if not selected["skipped"] else cooling).append(selected)
    return available + cooling


def _is_credential_need(reference):
    return reference == "AIR_CRED_X" or reference.startswith("air.cred.")


def _credential_for_need(reference):
    if reference == "AIR_CRED_X":
        reference = os.environ.get(reference, "air.cred.x")
    try:
        platform, label = parse_reference(reference)
        return get_credential_store().get(platform, label)
    except CredentialError:
        return None


def run_chain(action, callables, *, health=None, now=None, channel_ids=None,
              preferred_channel=None):
    registry = load_registry()
    defaults = registry["defaults"]
    health = health or HealthStore()
    now = now or datetime.now(timezone.utc)
    ordered = ordered_channels(action, health, now, registry)
    if channel_ids is not None:
        selected = set(channel_ids)
        known = {channel["id"] for channel in ordered}
        unknown = selected - known
        if unknown:
            raise RegistryError(f"Unknown channel(s) for {action}: {', '.join(sorted(unknown))}")
        ordered = [channel for channel in ordered if channel["id"] in selected]
    if preferred_channel is not None:
        # Preference never adds a disabled channel or removes its cooldown.
        ordered.sort(key=lambda item: item["id"] != preferred_channel)
    skipped_attempts = [ChannelAttempt(channel["id"], False, detail="cooling", at=now, skipped=True)
                        for channel in ordered if channel["skipped"]]
    attempts = []
    exceptions = []
    for channel in ordered:
        channel_id = channel["id"]
        if channel["skipped"]:
            continue
        started = time.monotonic()
        try:
            needs = channel.get("needs")
            if needs:
                if _is_credential_need(needs):
                    credential = _credential_for_need(needs)
                    if credential is None:
                        raise MissingCredential()
                    params = dict(channel.get("params", {}))
                    params["credential"] = credential
                else:
                    params = channel.get("params", {})
            else:
                params = channel.get("params", {})
            optional = channel.get("optional_needs")
            if optional and _is_credential_need(optional):
                # 可选凭据：有就注入，没有照跑（这类通道本身能匿名工作）。
                optional_credential = _credential_for_need(optional)
                if optional_credential is not None:
                    params = dict(params)
                    params["credential"] = optional_credential
            value = callables[channel_id](params)
        except Exception as exc:
            elapsed = (time.monotonic() - started) * 1000
            classified = classify(exc)
            credential_channel = _is_credential_need(channel.get("needs", ""))
            detail = classified.error_class.value if credential_channel else classified.detail
            attempts.append(ChannelAttempt(channel_id, False, classified.error_class,
                                           detail, elapsed, now))
            exceptions.append(SafeChannelError(classified.error_class.value) if credential_channel else exc)
            if classified.error_class in CIRCUIT_BREAKING_ERRORS:
                channel_cooldown = channel.get("cooldown_hours", defaults["cooldown_hours"])
                health.record_failure(channel_id, now,
                                      failure_window_hours=defaults["failure_window_hours"],
                                      max_consecutive_failures=defaults["max_consecutive_failures"],
                                      cooldown_hours=channel_cooldown)
            continue
        elapsed = (time.monotonic() - started) * 1000
        attempts.append(ChannelAttempt(channel_id, True, detail="ok", latency_ms=elapsed, at=now))
        health.record_success(channel_id, now)
        attempts.extend(skipped_attempts)
        return FetchOutcome(action, value, attempts, channel_id)
    attempts.extend(skipped_attempts)
    cooling = {channel["id"]: health.get(channel["id"]).cooldown_until
               for channel in ordered if channel["skipped"]}
    raise AllChannelsFailed(action, attempts, exceptions, cooling_until=cooling)