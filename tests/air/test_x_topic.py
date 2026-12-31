"""Phase 3-B tests: the X topic-search channel over fixture payloads.

Every case drives ``air.discover.x_topic.search_x_topic`` through a fake
bridge command (one JSON line on stdout, the shared browser-bridge contract),
so the suite stays offline: no browser, no network, no cookie.
"""

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from air.errors import ErrorClass
from air.health import HealthStore
from air.registry import AllChannelsFailed, load_registry

# `fixtures/x_search_page1.json` 为公开搜索页采样：里面的账号名均为页面原文，
# 不是本项目的内部代号，审计脚本对这一处按「页面数据」处理。
FIXTURES = Path(__file__).with_name("fixtures")
BRIDGE = Path(__file__).resolve().parents[2] / "examples" / "browser_bridge" / "x_search_session.sh"
QUERY_ID = "fixtureQueryId0000000000"
PAGE_URL = "https://x.com/i/api/graphql/" + QUERY_ID + "/SearchTimeline?variables=%7B%7D&features=%7B%7D"


@pytest.fixture(autouse=True)
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


def _fixture(name):
    return json.loads((FIXTURES / name).read_text())


def _page(body, status=200, url=PAGE_URL):
    return {"url": url, "status": status, "body": body}


def _payload(pages=None, **flags):
    payload = {
        "captured": len(pages or []),
        "pages": pages if pages is not None else [],
        "bundle_pairs": [],
        "login_wall": False,
        "challenge": False,
        "rate_limited": False,
        "final_url": "https://x.com/search?q=test",
        "truncated": False,
        "complete": True,
    }
    payload.update(flags)
    return payload


def _driver(tmp_path, payload, exit_code=0):
    """A fake bridge command: prints one JSON line, like the real bridges."""
    driver = tmp_path / "x_search_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(payload)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return driver


@pytest.fixture(autouse=True)
def _isolate_public_x_search(monkeypatch):
    """隔离原生免登兜底通道 x_public_search，确保本文件只测 x_topic_ego 且完全离线。"""
    monkeypatch.setenv("AIR_X_PUBLIC_SEARCH", "0")


def _install(monkeypatch, tmp_path, payload, exit_code=0):
    driver = _driver(tmp_path, payload, exit_code)
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    return driver


def _search(monkeypatch, tmp_path, payload, query="AI智能体记忆系统", limit=20):
    from air.discover.x_topic import search_x_topic
    _install(monkeypatch, tmp_path, payload)
    return search_x_topic(query, limit, health=HealthStore(tmp_path / "health.json"))


# ---------------------------------------------------------------- 1. normal page

def test_single_page_yields_twenty_complete_candidates(monkeypatch, tmp_path):
    candidates = _search(monkeypatch, tmp_path, _payload([_page(_fixture("x_search_page1.json"))]))

    assert len(candidates) == 20
    first = candidates[0]
    assert first.platform == "x"
    assert first.title.startswith("Agent memory systems")
    assert first.author == "vectorstore"
    assert first.url == "https://x.com/vectorstore/status/2127423205627646133"
    assert first.canonical_url == first.url
    assert first.published_at == "2026-11-30T15:23:12Z"
    assert first.metrics["tweet_id"] == "2127423205627646133"
    assert first.metrics["has_media"] is False
    assert first.query == "AI智能体记忆系统"
    assert first.source_channel == "x_topic_ego"


def test_media_flag_counts_photos_cards_and_quotes(monkeypatch, tmp_path):
    candidates = _search(monkeypatch, tmp_path, _payload([_page(_fixture("x_search_page1.json"))]))
    by_id = {item.metrics["tweet_id"]: item for item in candidates}

    # extended_entities.media
    photo = by_id["2127423205627646134"]
    assert photo.metrics["has_media"] is True
    assert photo.metrics["media_count"] == 1
    assert photo.metrics["media_types"] == ["photo"]
    video = by_id["2127423205627646136"]
    assert video.metrics["media_count"] == 2
    assert video.metrics["media_types"] == ["photo", "video"]
    # legacy.card only
    card = by_id["2127423205627646135"]
    assert card.metrics["has_media"] is True
    assert card.metrics["media_count"] == 0
    # quoted_status_result only
    quoted = by_id["2127423205627646150"]
    assert quoted.metrics["has_media"] is True
    assert quoted.metrics["media_count"] == 0


def test_metrics_keep_conversation_identity_and_platform_engagement(monkeypatch, tmp_path):
    body = _fixture("x_search_page1.json")
    # 给第一条推文补上会话/互动字段，模拟真实 SearchTimeline 的 legacy 形状。
    def walk(node):
        if isinstance(node, dict):
            if node.get("rest_id") == "2127423205627646133" and isinstance(node.get("legacy"), dict):
                node["legacy"].update({"conversation_id_str": "2127423205627640000",
                                        "favorite_count": 321, "reply_count": 12,
                                        "retweet_count": 5, "quote_count": 2,
                                        "in_reply_to_status_id_str": "2127423205627640001",
                                        "in_reply_to_screen_name": "someone"})
                return True
            return any(walk(v) for v in node.values())
        if isinstance(node, list):
            return any(walk(v) for v in node)
        return False
    assert walk(body)
    candidates = _search(monkeypatch, tmp_path, _payload([_page(body)]))
    first = candidates[0]
    assert first.metrics["conversation_id"] == "2127423205627640000"
    assert first.metrics["is_reply"] is True
    assert first.metrics["in_reply_to_status_id"] == "2127423205627640001"
    assert first.metrics["like_count"] == 321
    assert first.metrics["reply_count"] == 12
    assert first.metrics["retweet_count"] == 5
    # 没有 conversation_id_str 的旧样本退回 tweet_id 自身作为会话根。
    second = candidates[1]
    assert second.metrics["conversation_id"] == second.metrics["tweet_id"]
    assert second.metrics.get("is_reply") is None


# ---------------------------------------------------------------- 2. pagination

def test_second_page_with_cursor_is_merged_and_deduplicated(monkeypatch, tmp_path):
    candidates = _search(monkeypatch, tmp_path, _payload([
        _page(_fixture("x_search_page1.json")),
        _page(_fixture("x_search_page2.json"), url=PAGE_URL + "&cursor=CURSOR"),
    ]), limit=100)

    ids = [item.metrics["tweet_id"] for item in candidates]
    assert len(candidates) == 38          # 20 + 20 - 2 overlapping ids
    assert len(set(ids)) == len(ids)      # no duplicate survived
    assert ids[:20] == [str(2127423205627646133 + i) for i in range(20)]
    assert ids[20] == "2127423205627646235"


# ---------------------------------------------------------------- 3. no capture

def test_no_search_response_captured_is_upstream_broken(monkeypatch, tmp_path):
    with pytest.raises(AllChannelsFailed) as caught:
        _search(monkeypatch, tmp_path, _payload([]))

    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.attempts[0].detail == "no_search_response_captured"
    assert caught.value.attempts[0].channel_id == "x_topic_ego"


# ---------------------------------------------------------------- 4. login wall

def test_login_wall_is_need_credential(monkeypatch, tmp_path):
    with pytest.raises(AllChannelsFailed) as caught:
        _search(monkeypatch, tmp_path, _payload([], login_wall=True))

    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert caught.value.attempts[0].detail == "login_required"


# ---------------------------------------------------------------- 5. challenge page

def test_challenge_page_is_platform_blocked(monkeypatch, tmp_path):
    with pytest.raises(AllChannelsFailed) as caught:
        _search(monkeypatch, tmp_path, _payload([], challenge=True))

    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value
    assert caught.value.attempts[0].detail == "platform_challenge"


def test_challenge_outranks_truncation_when_nothing_was_captured(monkeypatch, tmp_path):
    """4.2：风控先于截断。

    风控页的产物常常是「truncated=true / complete=false 且 0 页」，先判截断就会
    把「被封」当成上游抖动，链重试几次也不会回退。
    """
    with pytest.raises(AllChannelsFailed) as caught:
        _search(monkeypatch, tmp_path,
                _payload([], challenge=True, truncated=True, complete=False))

    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value
    assert caught.value.attempts[0].detail == "platform_challenge"


def test_login_wall_outranks_truncation_and_challenge(monkeypatch, tmp_path):
    """登录墙仍然排在最前（登录墙比风控更具体，可 actionable）。"""
    with pytest.raises(AllChannelsFailed) as caught:
        _search(monkeypatch, tmp_path,
                _payload([], login_wall=True, challenge=True,
                         truncated=True, complete=False))

    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert caught.value.attempts[0].detail == "login_required"


# ---------------------------------------------------------------- 6. rate limited

def test_rate_limited_backs_off_once_and_then_reports_rate_limited(monkeypatch, tmp_path):
    from air.discover import x_timeline

    sleeps = []
    monkeypatch.setattr(x_timeline, "_sleep", lambda seconds: sleeps.append(seconds))
    state = tmp_path / "state.txt"
    state.write_text("0", encoding="utf-8")
    driver = tmp_path / "counting_driver.py"
    driver.write_text(
        "import json, os, pathlib, sys\n"
        "state = pathlib.Path(os.environ['AIR_X_TOPIC_STATE'])\n"
        "n = int(state.read_text() or '0') + 1\n"
        "state.write_text(str(n))\n"
        "payload = {'captured': 0, 'pages': [], 'bundle_pairs': [],\n"
        "           'login_wall': False, 'challenge': False, 'rate_limited': True,\n"
        "           'truncated': False, 'complete': True}\n"
        "sys.stdout.write(json.dumps(payload))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_X_TOPIC_STATE", str(state))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))

    from air.discover.x_topic import search_x_topic
    with pytest.raises(AllChannelsFailed) as caught:
        search_x_topic("关键词", 5, health=HealthStore(tmp_path / "health.json"))

    assert caught.value.error_class == ErrorClass.RATE_LIMITED.value
    assert caught.value.attempts[0].detail == "rate_limited"
    assert state.read_text() == "2"        # one retry after the first 429
    assert sleeps.count(5.0) == 1          # exactly one backoff, no more


def test_rate_limited_retry_succeeds_when_the_second_attempt_is_clean(monkeypatch, tmp_path):
    from air.discover import x_timeline

    monkeypatch.setattr(x_timeline, "_sleep", lambda seconds: None)
    state = tmp_path / "state.txt"
    state.write_text("0", encoding="utf-8")
    driver = tmp_path / "flaky_driver.py"
    driver.write_text(
        "import json, os, pathlib, sys\n"
        "state = pathlib.Path(os.environ['AIR_X_TOPIC_STATE'])\n"
        "n = int(state.read_text() or '0') + 1\n"
        "state.write_text(str(n))\n"
        "rate = n == 1\n"
        "payload = {'captured': 1, 'pages': [], 'bundle_pairs': [], 'login_wall': False,\n"
        "           'challenge': False, 'rate_limited': rate, 'truncated': False,\n"
        "           'complete': True}\n"
        "if not rate:\n"
        "    body = json.loads(pathlib.Path(os.environ['AIR_X_TOPIC_BODY']).read_text())\n"
        "    payload['pages'] = [{'url': 'https://x.com/i/api/graphql/qid/SearchTimeline',\n"
        "                         'status': 200, 'body': body}]\n"
        "sys.stdout.write(json.dumps(payload))\n",
        encoding="utf-8",
    )
    body_file = tmp_path / "body.json"
    body_file.write_text(json.dumps(_fixture("x_search_page1.json")), encoding="utf-8")
    monkeypatch.setenv("AIR_X_TOPIC_STATE", str(state))
    monkeypatch.setenv("AIR_X_TOPIC_BODY", str(body_file))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))

    from air.discover.x_topic import search_x_topic
    candidates = search_x_topic("关键词", 5, health=HealthStore(tmp_path / "health.json"))

    assert len(candidates) == 5
    assert state.read_text() == "2"


# ---------------------------------------------------------------- 7. empty result

def test_captured_but_zero_rows_is_empty_result(monkeypatch, tmp_path):
    with pytest.raises(AllChannelsFailed) as caught:
        _search(monkeypatch, tmp_path, _payload([_page(_fixture("x_search_empty.json"))]))

    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value
    assert caught.value.attempts[0].detail == "no_results"


def test_unparseable_payload_is_upstream_broken_not_empty_result(monkeypatch, tmp_path):
    with pytest.raises(AllChannelsFailed) as caught:
        _search(monkeypatch, tmp_path, _payload([_page({"data": {"unexpected": True}})]))

    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.attempts[0].detail == "invalid_search_response"


# ---------------------------------------------------------------- queryId extraction

def test_query_id_is_extracted_from_the_intercepted_request_url():
    from air.discover.x_topic import _query_id_from_url

    assert _query_id_from_url(PAGE_URL) == QUERY_ID
    assert _query_id_from_url("https://x.com/i/api/graphql/abc123/SearchTimeline?variables=x") == "abc123"
    assert _query_id_from_url("https://x.com/search?q=test") is None
    assert _query_id_from_url("") is None


def test_query_id_is_extracted_from_the_spa_bundle_pairs():
    from air.discover.x_topic import _query_id_from_bundle

    assert _query_id_from_bundle(['queryId:"bundleQid123",operationName:"SearchTimeline"']) == "bundleQid123"
    assert _query_id_from_bundle(['operationName:"SearchTimeline",queryId:"bundleQid456"']) == "bundleQid456"
    assert _query_id_from_bundle(['queryId:"otherQid000",operationName:"UserTweets"']) is None
    assert _query_id_from_bundle([]) is None


def test_captured_body_wins_over_a_spurious_wall_signal(monkeypatch, tmp_path):
    # The wall/challenge signals come from a page-text regex, and a tweet can
    # legitimately contain "sign in to x" or 验证码. A body that really was
    # captured is the stronger signal, so it is trusted.
    candidates = _search(monkeypatch, tmp_path, _payload(
        [_page(_fixture("x_search_page1.json"))], login_wall=True, challenge=True))

    assert len(candidates) == 20


def test_query_id_failure_is_upstream_broken(monkeypatch, tmp_path):
    monkeypatch.delenv("AIR_X_QUERY_IDS", raising=False)
    with pytest.raises(AllChannelsFailed) as caught:
        _search(monkeypatch, tmp_path, _payload([
            _page(_fixture("x_search_page1.json"), url="https://x.com/i/api/graphql//SearchTimeline"),
        ]))

    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.attempts[0].detail == "query_id_unavailable"


def test_air_x_query_ids_is_the_manual_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("AIR_X_QUERY_IDS", json.dumps({"SearchTimeline": "envQid000000"}))
    candidates = _search(monkeypatch, tmp_path, _payload([
        _page(_fixture("x_search_page1.json"), url="https://x.com/i/api/graphql//SearchTimeline"),
    ]))
    assert len(candidates) == 20


# ---------------------------------------------------------------- registry contract

def test_registry_adds_the_x_topic_channel_without_touching_other_actions():
    registry = load_registry()
    spec = registry["actions"]["search_x_topic"]
    assert spec["platform"] == "x"
    assert spec["kind"] == "discover"
    assert spec["channels"][0] == {
        "id": "x_topic_ego",
        "probe": "browser_login",
        "params": {
            "command_env": "AIR_BROWSER_CMD_X_TOPIC",
            "fallback_command_env": "AIR_BROWSER_CMD",
            "min_interval_ms": 3000,
            "max_per_minute": 6,
            "max_pages": 3,
            "timeout_s": 60,
            "login_platform": "x",
        },
    }
    assert [c["id"] for c in spec["channels"]] == ["x_topic_ego", "x_public_search"]
    # Every pre-existing action keeps its exact shape.
    assert [c["id"] for c in registry["actions"]["search_douyin"]["channels"]] == ["douyin_ego", "douyin_browser", "keenable_search"]
    assert [c["id"] for c in registry["actions"]["search_x_timeline"]["channels"]] == ["x_timeline_browser"]
    assert "search_x_topic" in registry["actions"]


def test_max_pages_is_clamped_into_the_bridge_range():
    from air.discover.x_topic import _max_pages

    assert _max_pages({}) == 1
    assert _max_pages({"max_pages": 2}) == 2
    assert _max_pages({"max_pages": 9}) == 3
    assert _max_pages({"max_pages": 0}) == 1


def test_empty_query_is_rejected():
    from air.discover.x_topic import search_x_topic

    with pytest.raises(ValueError):
        search_x_topic("   ")


# ---------------------------------------------------------------- bridge script

def test_bridge_script_is_syntactically_valid():
    result = subprocess.run(["bash", "-n", str(BRIDGE)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_bridge_rejects_a_non_x_search_url(tmp_path):
    env = {**os.environ, "PATH": os.environ["PATH"]}
    result = subprocess.run(["bash", str(BRIDGE), "https://example.com/search?q=x"],
                            capture_output=True, text=True, env=env)
    assert result.returncode == 2
    assert json.loads(result.stdout)["reason"] == "unsupported_search_url"


def test_bridge_reports_the_missing_url():
    result = subprocess.run(["bash", str(BRIDGE)], capture_output=True, text=True)
    assert result.returncode == 2
    assert json.loads(result.stdout)["reason"] == "missing_url"


# ------------------------------------------------------- B4 翻页参数与诊断


def test_max_pages_is_forwarded_to_the_bridge(monkeypatch, tmp_path):
    """页数上限是参数：discover_x_topic(max_pages=N) 传出 AIR_X_MAX_PAGES=N。"""
    env_file = tmp_path / "pages_seen.txt"
    driver = tmp_path / "x_search_env_driver.py"
    driver.write_text(
        "import os, sys, json\n"
        "open(os.environ['AIR_X_PAGES_FILE'], 'w').write(os.environ.get('AIR_X_MAX_PAGES', ''))\n"
        "sys.stdout.write(json.dumps({'captured': 1, 'pages': [], 'bundle_pairs': [],"
        " 'login_wall': False, 'challenge': False, 'rate_limited': False,"
        " 'final_url': 'https://x.com/search?q=t', 'truncated': False, 'complete': True,"
        " 'error_class': 'UPSTREAM_BROKEN', 'reason': 'no_search_response_captured'}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    monkeypatch.setenv("AIR_X_PAGES_FILE", str(env_file))

    from air.discover.x_topic import discover_x_topic
    from air.registry import AllChannelsFailed

    with pytest.raises(AllChannelsFailed):
        discover_x_topic("AI agents", 5, health=HealthStore(tmp_path / "h.json"), max_pages=2)

    assert env_file.read_text() == "2"


def test_diagnostics_show_that_the_cursor_follow_landed_a_second_page(monkeypatch, tmp_path):
    payload = _payload([_page(_fixture("x_search_page1.json")),
                        _page(_fixture("x_search_page2.json"))])
    _install(monkeypatch, tmp_path, payload)

    from air.discover.x_topic import discover_x_topic
    diagnostics = {}
    candidates, _dropped, channel = discover_x_topic(
        "AI智能体记忆系统", 20, health=HealthStore(tmp_path / "h.json"),
        max_pages=2, diagnostics=diagnostics)

    assert channel == "x_topic_ego"
    assert diagnostics["pages_requested"] == 2
    assert diagnostics["pages_captured"] == 2
    assert diagnostics["cursor_followed"] is True
    assert diagnostics["rows"] >= len(candidates)


def test_a_single_page_reports_cursor_not_followed(monkeypatch, tmp_path):
    payload = _payload([_page(_fixture("x_search_page1.json"))])
    _install(monkeypatch, tmp_path, payload)

    from air.discover.x_topic import discover_x_topic
    diagnostics = {}
    discover_x_topic("AI智能体记忆系统", 20, health=HealthStore(tmp_path / "h.json"),
                     diagnostics=diagnostics)

    assert diagnostics["pages_captured"] == 1
    assert diagnostics["cursor_followed"] is False
    # 不传 max_pages 时用注册表值（3），诊断如实写请求页数。
    assert diagnostics["pages_requested"] == 3


def test_pipeline_manifest_records_the_discover_diagnostics(monkeypatch, tmp_path):
    import air.pipeline as pipeline

    def fake_discover(*, source, query, url, top, diagnostics=None):
        if diagnostics is not None:
            diagnostics.update({"pages_requested": 2, "pages_captured": 2,
                                "cursor_followed": True, "rows": 3,
                                "channel": "x_topic_ego", "max_pages": 2})
        return [], {}, "x_topic_ego"

    monkeypatch.setattr(pipeline, "_discover", fake_discover)
    report = pipeline.run_pipeline(source="x", query="AI agents",
                                   output_dir=str(tmp_path), run_id="air-x-b4")

    assert report["discover_diagnostics"]["pages_captured"] == 2
    assert report["discover_diagnostics"]["cursor_followed"] is True
