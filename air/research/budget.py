"""Bounded request/bridge-call budget with an auditable ledger and cache hooks."""

import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone


class BudgetExhausted(RuntimeError):
    """Raised when a bounded research run would exceed its allowance."""

    def __init__(self, reason, detail=""):
        self.reason = reason
        super().__init__(f"budget_exhausted:{reason}" + (f" ({detail})" if detail else ""))


@dataclass(frozen=True)
class Limits:
    max_queries_per_platform: int = 4
    max_reads_per_platform: int = 5
    max_comments_per_post: int = 20
    max_total_requests: int = 80
    deadline_seconds: float = 600.0
    max_retries_per_request: int = 2


def _env_int(name, default):
    raw = (os.environ.get(name) or "").strip()
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _env_float(name, default):
    raw = (os.environ.get(name) or "").strip()
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def limits_for_depth(depth="standard", *, overrides=None):
    """Return bounded limits for the requested depth.

    Deep mode follows the task design: first search + one supplement, up to 4
    queries / 5 deep-read roots / 20 comments per post / 80 controlled
    requests / 10 minutes.  Environment overrides exist for tests and
    operator-side tightening only; they never raise the deep-mode defaults.
    """
    base = {
        "quick": Limits(1, 1, 0, 12, 90.0, 1),
        "standard": Limits(3, 2, 5, 30, 180.0, 1),
        "deep": Limits(4, 5, 20, 80, 600.0, 2),
    }.get(depth, Limits())
    if overrides:
        base = Limits(**{**base.__dict__, **{k: v for k, v in overrides.items() if v is not None}})
    return Limits(
        max_queries_per_platform=min(base.max_queries_per_platform,
                                     _env_int("AIR_RESEARCH_MAX_QUERIES_PER_PLATFORM", base.max_queries_per_platform)),
        max_reads_per_platform=min(base.max_reads_per_platform,
                                   _env_int("AIR_RESEARCH_MAX_READS_PER_PLATFORM", base.max_reads_per_platform)),
        max_comments_per_post=min(base.max_comments_per_post,
                                  _env_int("AIR_RESEARCH_MAX_COMMENTS_PER_POST", base.max_comments_per_post)),
        max_total_requests=min(base.max_total_requests,
                               _env_int("AIR_RESEARCH_MAX_REQUESTS", base.max_total_requests)),
        deadline_seconds=min(base.deadline_seconds,
                             _env_float("AIR_RESEARCH_DEADLINE_S", base.deadline_seconds)),
        max_retries_per_request=base.max_retries_per_request,
    )


class Budget:
    """Tracks every controlled network request / bridge call made by research.

    ``kind`` values: ``query`` (search query), ``read`` (root post/issue body),
    ``comment`` (comment/reply fetch), ``verify`` (repository identity check),
    ``retry`` (extra attempt), ``read_extra`` (additional fallback channel
    attempt inside one logical read).  Bridge-internal page traffic is not
    visible to Python; each bridge invocation is charged as one unit and the
    ledger notes ``internal_network_visible=False``.
    """

    def __init__(self, limits, *, clock=time.monotonic, sleep=time.sleep,
                 started_at=None, state=None):
        self.limits = limits
        self._clock = clock
        self._sleep = sleep
        self._started = clock()
        self.started_at = started_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        self.ledger = []
        self.counts = {"query": 0, "read": 0, "comment": 0, "verify": 0, "retry": 0, "read_extra": 0}
        self.per_platform = {}
        self.stopped_reason = None
        self._lock = threading.Lock()
        if state:
            self.ledger = list(state.get("ledger") or [])
            self.counts.update(state.get("counts") or state.get("used") or {})
            self.per_platform = dict(state.get("per_platform") or {})
            self.stopped_reason = state.get("stopped_reason")
            if state.get("started_at"):
                self.started_at = state["started_at"]

    @property
    def used_total(self):
        return sum(self.counts.values())

    def remaining_total(self):
        return max(0, self.limits.max_total_requests - self.used_total)

    def elapsed_seconds(self):
        return max(0.0, self._clock() - self._started)

    def time_left(self):
        return max(0.0, self.limits.deadline_seconds - self.elapsed_seconds())

    def _platform(self, platform):
        return self.per_platform.setdefault(platform, {"queries": 0, "reads": 0, "comments": 0})

    def _check(self, kind, platform, count=1):
        if self.time_left() <= 0:
            return "deadline"
        if self.used_total + count > self.limits.max_total_requests:
            return "total_requests"
        bucket = self._platform(platform)
        if kind == "query" and bucket["queries"] + count > self.limits.max_queries_per_platform:
            return f"queries_per_platform:{platform}"
        if kind == "read" and bucket["reads"] + count > self.limits.max_reads_per_platform:
            return f"reads_per_platform:{platform}"
        if kind == "comment" and bucket["comments"] + count > self.limits.max_reads_per_platform:
            return f"comments_per_platform:{platform}"
        return None

    def can(self, kind, platform, count=1):
        with self._lock:
            return self._check(kind, platform, count) is None

    def charge(self, kind, platform, label, *, count=1, meta=None):
        """Consume budget and append a ledger entry; raise BudgetExhausted if over."""
        with self._lock:
            reason = self._check(kind, platform, count)
            if reason:
                self.stopped_reason = reason
                raise BudgetExhausted(reason, label)
            bucket = self._platform(platform)
            if kind == "query":
                bucket["queries"] += count
            elif kind == "read":
                bucket["reads"] += count
            elif kind == "comment":
                bucket["comments"] += count
            self.counts[kind] = self.counts.get(kind, 0) + count
            entry = {
                "seq": len(self.ledger) + 1,
                "kind": kind,
                "platform": platform,
                "label": label,
                "count": count,
                "remaining": self.remaining_total(),
                "elapsed_s": round(self.elapsed_seconds(), 3),
                "internal_network_visible": kind in ("read", "comment", "query") and meta is not None and meta.get("bridge", False) is True,
            }
            if meta:
                entry.update({k: v for k, v in meta.items() if k not in {"bridge"}})
            self.ledger.append(entry)
            return entry

    def sleep_backoff(self, seconds):
        self._sleep(seconds)

    def snapshot(self):
        with self._lock:
            return {
                "limits": self.limits.__dict__.copy(),
                "used": dict(self.counts),
                "used_total": self.used_total,
                "remaining_total": self.remaining_total(),
                "per_platform": {k: dict(v) for k, v in self.per_platform.items()},
                "started_at": self.started_at,
                "elapsed_s": round(self.elapsed_seconds(), 3),
                "time_left_s": round(self.time_left(), 3),
                "stopped_reason": self.stopped_reason,
                "ledger": list(self.ledger),
                "note": "每次桥调用计 1 次受控调用；桥内部页面自发的网络流量对 Python 不可见，不记为 0。",
            }
