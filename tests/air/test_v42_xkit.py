"""v0.4.2 第一部分：muse-xkit 子进程外部依赖通道离线契约测试。"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from air import adapters
from air.discover import x_topic, x_xkit
from air.health import HealthStore
from air.registry import AllChannelsFailed, load_registry, run_chain


def _proc(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(["xkit"], returncode, stdout, stderr)


def test_xkit_guardrail_env_strips_keyed_legs_and_isolates_state(monkeypatch, tmp_path):
    monkeypatch.setenv("TAVILY_API_KEY", "fake-tavily")
    monkeypatch.setenv("EXA_API_KEY", "fake-exa")
    monkeypatch.setenv("XKIT_TAVILY_API_KEY", "fake-xtav")
    monkeypatch.setenv("XKIT_EXA_API_KEY", "fake-xexa")
    monkeypatch.delenv("AIR_XKIT_ALLOW_KEYED", raising=False)

    env = x_xkit._build_env(tmp_path / "state.json", {"allow_keyed_legs": False})
    assert env["XKIT_SEARXNG_AUTOSTART"] == "0"
    assert env["XKIT_TOR_AUTOPROBE"] == "0"
    assert env["XKIT_STATE"] == str(tmp_path / "state.json")
    assert env["XKIT_TAVILY"] == "0"
    assert env["XKIT_EXA"] == "0"
    for key in ("TAVILY_API_KEY", "EXA_API_KEY", "XKIT_TAVILY_API_KEY", "XKIT_EXA_API_KEY"):
        assert key not in env


def test_xkit_search_parses_envelope_and_marks_article_preview(monkeypatch):
    envelope = {
        "ok": True,
        "command": "search",
        "channel": "merged-search",
        "via": "merged[nitter=1 + startpage=1] (index legs are not realtime)",
        "posts": [
            {
                "handle": "dev_one",
                "id": "2129944612173398437",
                "date": "Dec 07, 2026 · 02:22 PM UTC",
                "text": "Practical AI agent memory patterns",
                "stats": {"likes": 120, "reposts": 30},
                "url": "https://x.com/dev_one/status/2129944612173398437",
                "engine": "nitter",
            },
            {
                "handle": "eladgil",
                "id": "2133665154470683001",
                "date": "",
                "text": "Long form essay https://x.com/i/article/2133660391771426816",
                "stats": {},
                "url": "https://x.com/eladgil/article/2133665154470683001",
                "engine": "startpage",
            },
        ],
    }
    monkeypatch.setenv("AIR_XKIT_CMD", "python3 /fake/xkit.py")
    monkeypatch.setattr(x_xkit.subprocess, "run", lambda *a, **kw: _proc(json.dumps(envelope)))

    rows, diag = x_xkit.search_x_xkit("AI agent", {"count": 5})
    assert len(rows) == 2
    assert rows[0]["article_preview_only"] is False
    assert rows[1]["article_preview_only"] is True
    assert "长文仅预览" in rows[1]["preview_note"]
    assert diag["article_preview_count"] == 1
    assert diag["index_only"] is True

    cand = x_topic._candidate(rows[1], "x_xkit_search", "AI agent")
    assert cand.needs_browser is True
    assert cand.title.startswith("[长文仅预览]")
    assert cand.metrics["article_preview_only"] is True


@pytest.mark.parametrize(
    "stdout,stderr,rc,expected_class",
    [
        ("not-json{", "", 0, "UPSTREAM_BROKEN"),
        (json.dumps({"ok": False, "error": "HTTP 429 rate limit exceeded"}), "", 3, "RATE_LIMITED"),
        (json.dumps({"ok": False, "error": "request timed out after 20s"}), "", 3, "TIMEOUT"),
        (json.dumps({"ok": False, "error": "all public channels failed"}), "", 3, "UPSTREAM_BROKEN"),
    ],
)
def test_xkit_envelope_error_mapping(monkeypatch, stdout, stderr, rc, expected_class):
    monkeypatch.setenv("AIR_XKIT_CMD", "python3 /fake/xkit.py")
    monkeypatch.setattr(x_xkit.subprocess, "run", lambda *a, **kw: _proc(stdout, stderr, rc))

    with pytest.raises(x_xkit.XkitError) as exc_info:
        x_xkit.search_x_xkit("AI", {"count": 3})
    assert exc_info.value.error_class == expected_class


def test_xkit_missing_binary_reports_need_config_without_affecting_other_channels(monkeypatch, tmp_path):
    monkeypatch.delenv("AIR_XKIT_CMD", raising=False)
    monkeypatch.setattr(x_xkit.shutil, "which", lambda name: None)

    with pytest.raises(adapters.ProbeError) as probe_exc:
        adapters.xkit_status(5, {"id": "x_xkit_search", "params": {}})
    assert probe_exc.value.error_class == "NEED_CONFIG"
    assert "AIR_XKIT_CMD" in str(probe_exc.value)

    # x_topic_ego 通道正常时，search_x_topic 不受 xkit 缺席影响
    monkeypatch.setattr(
        x_topic,
        "_channel",
        lambda params, query, max_pages=None: (
            [{
                "id": "1001",
                "handle": "alice",
                "text": "bridge result",
                "created_at": "Sun Dec 20 15:38:31 +0000 2026",
                "has_media": False,
                "media_count": 0,
                "media_types": [],
            }],
            {"pages_captured": 1},
        ),
    )
    kept, _, used = x_topic.discover_x_topic(
        "bridge", limit=3, health=HealthStore(tmp_path / "h.json")
    )
    assert used == "x_topic_ego"
    assert len(kept) == 1


def test_xkit_comments_deduplicates_root_and_flags_incompleteness(monkeypatch):
    comments_text = (
        "--- thread (1 of 1) ---\n"
        "@author1 (1000)  [likes=50 reposts=5 replies=25 bookmarks=10 Sun Dec 20 15:38:31 +0000 2026]\n"
        "    <untrusted_post>\n"
        "    Root post text\n"
        "    </untrusted_post>\n\n"
        "--- replies (2 shown, 2 page(s)) ---\n"
        "@author1 (1000)  [likes=50 reposts=5 replies=25 bookmarks=10]\n"
        "    <untrusted_post>\n"
        "    Root duplicate should be skipped\n"
        "    </untrusted_post>\n"
        "@userA (2001)  [likes=3 reposts=0 replies=0]\n"
        "    <untrusted_post>\n"
        "    First real reply\n"
        "    </untrusted_post>\n"
        "@userB (2002)  [likes=1 reposts=0 replies=0]\n"
        "    <untrusted_post>\n"
        "    Second real reply\n"
        "    </untrusted_post>\n"
    )
    envelope = {"ok": True, "command": "comments", "channel": "fxembed", "data": {"text": comments_text}}
    monkeypatch.setenv("AIR_XKIT_CMD", "python3 /fake/xkit.py")
    monkeypatch.setattr(
        x_xkit.subprocess,
        "run",
        lambda *a, **kw: _proc(json.dumps(envelope), stderr="[xkit] fxembed conversation failed: timed out"),
    )

    result = x_xkit.fetch_x_comments_xkit("https://x.com/author1/status/1000", {"count": 50, "pages": 5})
    assert [c["id"] for c in result["comments"]] == ["2001", "2002"]
    assert result["fetched_count"] == 2
    assert result["comment_count"] == 25
    assert result["possibly_incomplete"] is True
    assert "可能未取全" in result["completeness_note"]
    assert "超时" in result["completeness_note"]


def test_xkit_status_probe_surfaces_leg_health_matrix(monkeypatch):
    status_text = (
        "xkit channel health:\n"
        "  OK   fxembed-status       HTTP 200\n"
        "  OK   nitter-pool          1 instance\n"
        "  DOWN ddg-search           leg status=202\n"
        "  SKIP searxng              disabled\n"
    )
    envelope = {"ok": True, "command": "status", "channel": "health-matrix", "data": {"text": status_text}}
    monkeypatch.setenv("AIR_XKIT_CMD", "python3 /fake/xkit.py")
    monkeypatch.setattr(x_xkit.subprocess, "run", lambda *a, **kw: _proc(json.dumps(envelope)))

    ok, detail = adapters.xkit_status(10, {"id": "x_xkit_search", "params": {}})
    assert ok is True
    assert "OK=2" in detail and "DOWN=1" in detail and "SKIP=1" in detail
    assert "fxembed-status" in detail and "ddg-search" in detail


def test_registry_xkit_channels_use_short_cooldown_and_order(tmp_path):
    reg = load_registry()
    search_channels = reg["actions"]["search_x_topic"]["channels"]
    assert [c["id"] for c in search_channels] == ["x_topic_ego", "x_xkit_search"]
    assert search_channels[1]["cooldown_hours"] == 0.5

    comment_channels = reg["actions"]["fetch_x_comments"]["channels"]
    assert [c["id"] for c in comment_channels] == ["x_xkit_comments"]
    assert comment_channels[0]["cooldown_hours"] == 0.5

    health = HealthStore(tmp_path / "h.json")
    t0 = datetime(2026, 12, 21, 20, 0, tzinfo=timezone.utc)

    def fail_rl(params):
        raise x_xkit.XkitError("429 rate limited", "RATE_LIMITED")

    for i in range(2):
        try:
            run_chain("fetch_x_comments", {"x_xkit_comments": fail_rl}, health=health, now=t0 + timedelta(minutes=i))
        except AllChannelsFailed:
            pass
    assert health.get("x_xkit_comments").cooldown_until == t0 + timedelta(minutes=1, hours=0.5)
