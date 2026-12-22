"""Small shared records for AIR channel execution."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass
class ChannelAttempt:
    channel_id: str
    ok: bool
    error_class: Any = None
    detail: str = ""
    latency_ms: float = 0
    at: datetime | None = None
    skipped: bool = False


@dataclass
class ChannelHealth:
    consecutive_failures: int = 0
    last_failure_at: datetime | None = None
    last_success_at: datetime | None = None
    cooldown_until: datetime | None = None
    failures_24h: int = 0


@dataclass
class FetchOutcome:
    action: str
    value: Any
    attempts: list[ChannelAttempt]
    used_channel: str


@dataclass
class Candidate:
    platform: str
    title: str
    url: str
    canonical_url: str
    author: str
    published_at: str | None
    metrics: dict | None
    fetchability: str
    source_channel: str
    discovered_at: str
    query: str
    needs_browser: bool = False
    score: float | None = None
    score_reasons: list[str] | None = None