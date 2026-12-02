"""Atomic JSON persistence for channel health and circuit breakers."""

import json
import os
import platform
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import ChannelHealth

_LOCK = threading.RLock()


def _dt(value):
    return datetime.fromisoformat(value) if value else None


def _iso(value):
    return value.isoformat() if value else None


def _now(value=None):
    return value or datetime.now(timezone.utc)


def default_health_path():
    override = os.environ.get("AIR_HEALTH_PATH")
    if override:
        return Path(override).expanduser()
    if platform.system() == "Darwin":
        return Path.home() / "Library/Caches/air/health.json"
    return Path.home() / ".cache/air/health.json"


class HealthStore:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else default_health_path()

    def _read(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def get(self, channel_id):
        with _LOCK:
            item = self._read().get(channel_id, {})
        return ChannelHealth(
            consecutive_failures=item.get("consecutive_failures", 0),
            last_failure_at=_dt(item.get("last_failure_at")),
            last_success_at=_dt(item.get("last_success_at")),
            cooldown_until=_dt(item.get("cooldown_until")),
            failures_24h=len(item.get("failures_24h", [])),
        )

    def _record(self, channel_id, item):
        with _LOCK:
            data = self._read()
            data[channel_id] = item
            self._write(data)

    def record_probe(self, channel_id, *, status, consecutive_failures,
                     cooldown_until=None, last_ok_at=None, cred_label="default"):
        """Persist only the credential probe's approved state fields."""
        self._record(channel_id, {
            "status": status,
            "consecutive_failures": int(consecutive_failures),
            "cooldown_until": _iso(cooldown_until),
            "last_ok_at": _iso(last_ok_at),
            "cred_label": cred_label,
        })

    def record_success(self, channel_id, now=None):
        now = _now(now)
        with _LOCK:
            item = self.get(channel_id)
            self._record(channel_id, {
                "consecutive_failures": 0,
                "last_failure_at": _iso(item.last_failure_at),
                "last_success_at": _iso(now),
                "cooldown_until": None,
                "failures_24h": [_iso(value) for value in self._failure_datetimes(channel_id)
                                 if value > now - timedelta(hours=24)],
            })

    def record_failure(self, channel_id, now=None, *, failure_window_hours=24,
                       max_consecutive_failures=2, cooldown_hours=6):
        now = _now(now)
        with _LOCK:
            item = self.get(channel_id)
            cutoff = now - timedelta(hours=failure_window_hours)
            failures = [t for t in self._failure_datetimes(channel_id) if t > cutoff]
            failures.append(now)
            consecutive = (item.consecutive_failures + 1
                           if item.consecutive_failures and item.last_failure_at and item.last_failure_at > cutoff
                           else 1)
            cooldown = (now + timedelta(hours=cooldown_hours)
                        if consecutive >= max_consecutive_failures else item.cooldown_until)
            self._record(channel_id, {
                "consecutive_failures": consecutive,
                "last_failure_at": _iso(now),
                "last_success_at": _iso(item.last_success_at),
                "cooldown_until": _iso(cooldown),
                "failures_24h": [_iso(t) for t in failures],
            })

    def _failure_timestamps(self, channel_id):
        return self._read().get(channel_id, {}).get("failures_24h", [])

    def _failure_datetimes(self, channel_id):
        return [value for value in (_dt(item) for item in self._failure_timestamps(channel_id)) if value]

    def is_available(self, channel_id, now=None):
        cooldown = self.get(channel_id).cooldown_until
        return not cooldown or cooldown <= _now(now)