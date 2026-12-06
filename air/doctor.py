"""Credential-free channel health command."""

import json
import os
import time
from datetime import datetime, timezone

from . import adapters
from .config import config_path, resolve_credential
from .errors import ErrorClass, classify
from .health import HealthStore
from .registry import _credential_for_need, _is_credential_need, load_registry
from .redact import redact


STATUSES = {"ok", "cooling", "failed", "no_probe", "missing_credential", "skipped"}

# 凭据探针把钥匙串里的 cookie 集发到上游，属于「发凭据」的动作：默认不做，
# 必须由使用者显式要（D3）。默认 doctor 因此一条凭据都不发。
PROBE_CREDENTIALS_FLAG = "--probe-credentials"


def doctor(*, action=None, channel=None, timeout=10, health=None, probe_credentials=False):
    if timeout <= 0 or timeout > 10:
        raise ValueError("timeout must be greater than 0 and at most 10 seconds")
    registry = load_registry()
    health = health or HealthStore()
    now = datetime.now(timezone.utc)
    actions = registry["actions"]
    if action:
        if action not in actions:
            raise ValueError(f"Unknown action: {action}")
        actions = {action: actions[action]}
    if channel:
        if not action:
            raise ValueError("channel requires action")
        matching = [item for item in actions[action]["channels"] if item["id"] == channel]
        if not matching:
            raise ValueError(f"channel {channel} is not part of action {action}")
        actions[action] = dict(actions[action], channels=matching)
    rows = []
    for action_id, action_config in actions.items():
        for channel in action_config["channels"]:
            channel_id = channel["id"]
            probe_name = channel["probe"]
            row = {"action": action_id, "channel_id": channel_id,
                   "probe": probe_name, "status": "failed", "error_class": None,
                   "latency_ms": 0, "detail": ""}
            needs = channel.get("needs")
            credential_needs = bool(needs and _is_credential_need(needs))
            credential_missing = bool(
                needs and (
                    _credential_for_need(needs) is None
                    if credential_needs
                    else not resolve_credential(needs)
                )
            )
            if credential_missing:
                row.update(
                    status="missing_credential",
                    error_class="NEED_CREDENTIAL",
                    detail=f"{needs} is not configured (set [credentials] in {config_path()})",
                )
                rows.append(row)
                continue
            probe = adapters.PROBES.get(probe_name)
            if probe is None:
                row.update(status="no_probe", detail="no safe probe is registered")
                rows.append(row)
                continue
            if credential_needs and not probe_credentials:
                # 探针会把存着的 cookie 集发到上游。默认一条凭据都不发：
                # 想看这行结果就显式加 --probe-credentials。
                row.update(status="skipped",
                           detail=("credential probe is opt-in: rerun with "
                                   f"{PROBE_CREDENTIALS_FLAG} to send it"))
                rows.append(row)
                continue
            if not health.is_available(channel_id, now):
                row.update(status="cooling", detail="channel is in cooldown")
                rows.append(row)
                continue
            started = time.monotonic()
            try:
                ok, detail = probe(timeout, channel)
                row.update(status="ok" if ok else "failed", detail=str(detail))
                if ok:
                    health.record_success(channel_id, now)
                else:
                    row["error_class"] = classify(detail).error_class.value
                    health.record_failure(channel_id, now,
                                          failure_window_hours=registry["defaults"]["failure_window_hours"],
                                          max_consecutive_failures=registry["defaults"]["max_consecutive_failures"],
                                          cooldown_hours=registry["defaults"]["cooldown_hours"])
            except Exception as exc:
                classified = classify(exc)
                row.update(status="failed", error_class=classified.error_class.value,
                           detail=classified.detail)
                # NEED_CONFIG = 缺配置（没配桥 / 没配代理），不是通道坏了：
                # 记进熔断会让「装好配置后」的通道被冻 6 小时，与 run_chain 的
                # 熔断纪律（只有 UPSTREAM_BROKEN / TIMEOUT / BLOCKED / RATE_LIMITED
                # 才算通道自己的问题）保持一致。
                if classified.error_class != ErrorClass.NEED_CONFIG:
                    health.record_failure(channel_id, now,
                                          failure_window_hours=registry["defaults"]["failure_window_hours"],
                                          max_consecutive_failures=registry["defaults"]["max_consecutive_failures"],
                                          cooldown_hours=registry["defaults"]["cooldown_hours"])
            row["latency_ms"] = round((time.monotonic() - started) * 1000, 2)
            rows.append(row)
    return rows


def render(rows, as_json=False):
    rows = redact(rows)
    if as_json:
        return json.dumps(rows, ensure_ascii=False, indent=2)
    headers = ("动作", "通道", "状态", "错误类", "耗时 ms", "说明")
    values = [[r["action"], r["channel_id"], r["status"], r["error_class"] or "",
               str(r["latency_ms"]), r["detail"]] for r in rows]
    widths = [max(len(headers[i]), *(len(row[i]) for row in values)) for i in range(len(headers))]
    line = " | ".join(headers[i].ljust(widths[i]) for i in range(len(headers)))
    sep = "-+-".join("-" * width for width in widths)
    return "\n".join([line, sep] + [" | ".join(row[i].ljust(widths[i]) for i in range(len(headers)))
                                     for row in values])