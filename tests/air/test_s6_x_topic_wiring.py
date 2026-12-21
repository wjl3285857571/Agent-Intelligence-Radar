"""S6 tests: X topic search is wired into the discovery entry points.

The X platform has two entry paths:

* a URL in hand -> one direct candidate (the ``--source x --url`` flow),
  unchanged since Phase 2;
* a keyword in hand -> topic search through the ``x_topic_ego`` channel
  (``search_x_topic``), which is what the topic flow and the ``--source all``
  aggregation need.

The subscription-source channel (``discover_x_timeline``, reached via
``air discover x --source <id>``) is a different entry point and stays as it
was. Every case here is offline: no browser, no network, no cookie.
"""

import json
import os
import shlex
import sys
from pathlib import Path

import pytest

from air.errors import ErrorClass
from air.health import HealthStore
from air.models import Candidate
from air.registry import AllChannelsFailed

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


@pytest.fixture(autouse=True)
def _isolate_optional_xkit(monkeypatch):
    """隔离可选外部子进程 xkit，确保本文件在装有 xkit 的环境同样密封。"""
    from air.discover import x_xkit

    monkeypatch.delenv("AIR_XKIT_CMD", raising=False)
    monkeypatch.setattr(
        x_xkit,
        "resolve_xkit_command",
        lambda params=None: (_ for _ in ()).throw(
            x_xkit.XkitError(x_xkit.INSTALL_HINT, ErrorClass.NEED_CONFIG)
        ),
    )


def _install(monkeypatch, tmp_path, payload, exit_code=0):
    driver = tmp_path / "x_search_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(payload)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    return driver


# ---------------------------------------------------------------- discover_x_topic

def test_discover_x_topic_returns_the_three_part_shape(monkeypatch, tmp_path):
    from air.discover.x_topic import discover_x_topic

    _install(monkeypatch, tmp_path, _payload([_page(_fixture("x_search_page1.json"))]))
    kept, dropped, channel = discover_x_topic("AI智能体记忆系统", 3,
                                              health=HealthStore(tmp_path / "health.json"))

    assert channel == "x_topic_ego"
    assert len(kept) == 3
    assert kept[0].platform == "x"
    assert kept[0].url.startswith("https://x.com/")
    assert dropped == {}


def test_discover_x_topic_and_search_x_topic_agree(monkeypatch, tmp_path):
    """The discovery-shaped entry and the flat one return the same candidates."""
    from air.discover.x_topic import discover_x_topic, search_x_topic

    _install(monkeypatch, tmp_path, _payload([_page(_fixture("x_search_page1.json"))]))
    kept, _dropped, _channel = discover_x_topic("AI智能体记忆系统", 4,
                                                health=HealthStore(tmp_path / "health.json"))
    flat = search_x_topic("AI智能体记忆系统", 4,
                           health=HealthStore(tmp_path / "health2.json"))

    assert [item.url for item in kept] == [item.url for item in flat]


def test_discover_x_topic_propagates_the_channel_error_class(monkeypatch, tmp_path):
    from air.discover.x_topic import discover_x_topic

    _install(monkeypatch, tmp_path, _payload([], login_wall=True))
    with pytest.raises(AllChannelsFailed) as caught:
        discover_x_topic("AI智能体记忆系统", 5, health=HealthStore(tmp_path / "health.json"))

    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert caught.value.attempts[0].detail == "login_required"


def test_discover_x_topic_rejects_an_empty_query():
    from air.discover.x_topic import discover_x_topic

    with pytest.raises(ValueError):
        discover_x_topic("   ")


# ---------------------------------------------------------------- pipeline wiring

def test_pipeline_x_discovery_uses_the_topic_channel_for_a_keyword(monkeypatch):
    import air.pipeline as pipeline

    seen = {}

    def topic(query, limit, **kwargs):
        seen["args"] = (query, limit)
        return ([Candidate("x", "topic hit", "https://x.com/a/status/1",
                           "https://x.com/a/status/1", "author", None, None, "ok",
                           "x_topic_ego", "2026-11-30T00:00:00Z", "AI agents", False)],
                {}, "x_topic_ego")

    monkeypatch.setattr(pipeline, "discover_x_topic", topic)
    candidates, dropped, channel = pipeline._discover(source="x", query="AI agents",
                                                      url=None, top=1)

    assert seen["args"] == ("AI agents", 1)
    assert channel == "x_topic_ego"
    assert dropped == {}
    assert [item.url for item in candidates] == ["https://x.com/a/status/1"]


def test_pipeline_x_discovery_keeps_the_direct_url_path(monkeypatch):
    import air.pipeline as pipeline

    def topic(*args, **kwargs):
        raise AssertionError("the URL path must not reach the topic channel")

    monkeypatch.setattr(pipeline, "discover_x_topic", topic)
    candidates, dropped, channel = pipeline._discover(source="x", query=None,
                                                      url="https://x.com/user/status/123",
                                                      top=1)

    assert channel == "direct"
    assert dropped == {}
    assert candidates[0].url == "https://x.com/user/status/123"


def test_pipeline_x_without_url_and_without_query_is_an_input_error():
    import air.pipeline as pipeline

    with pytest.raises(ValueError, match="url is required for x source"):
        pipeline._discover(source="x", query=None, url=None, top=1)


def test_source_all_counts_the_x_topic_discover_action(monkeypatch, tmp_path):
    import air.pipeline as pipeline

    monkeypatch.setattr(pipeline, "discover_x_topic",
                        lambda query, limit, **kwargs: ([], {}, "x_topic_ego"))
    report = pipeline.run_pipeline(source="all", query="AI agents", output_dir=str(tmp_path),
                                   run_id="air-all-test")

    assert report["counters"]["discover_actions"]["search_x_topic"] == 1
    assert report["platforms"]["x"]["discovered_channel"] == "x_topic_ego"
    assert "x" not in {entry["platform"] for entry in report["errors"]}


def test_source_all_keeps_xiaoyuzhou_on_the_url_only_path(monkeypatch, tmp_path):
    import air.pipeline as pipeline

    monkeypatch.setattr(pipeline, "discover_x_topic",
                        lambda query, limit, **kwargs: ([], {}, "x_topic_ego"))
    report = pipeline.run_pipeline(source="all", query="AI agents", output_dir=str(tmp_path),
                                   run_id="air-all-test")

    errors = {entry["platform"]: entry["error_class"] for entry in report["errors"]}
    assert "xiaoyuzhou" not in errors
    assert report["platforms"]["xiaoyuzhou"] == {"skipped": "url_only"}


# ---------------------------------------------------------------- CLI wiring

def test_cli_discover_x_with_a_keyword_uses_the_topic_channel(monkeypatch, tmp_path, capsys):
    """``air discover x --query <keyword>`` searches by topic, not by handle."""
    from air import __main__

    _install(monkeypatch, tmp_path, _payload([_page(_fixture("x_search_page1.json"))]))
    monkeypatch.setattr(sys, "argv", ["air", "discover", "x", "--query", "AI智能体记忆系统",
                                      "--limit", "2", "--json"])
    __main__.main()

    payload = json.loads(capsys.readouterr().out)
    assert payload["source_channel"] == ["x_topic_ego"]
    assert len(payload["candidates"]) == 2
    assert all(item["platform"] == "x" for item in payload["candidates"])
    assert all(item["url"].startswith("https://x.com/") for item in payload["candidates"])


def test_cli_discover_x_with_a_subscription_source_keeps_the_timeline_channel(monkeypatch,
                                                                                tmp_path, capsys):
    """``--source <id>`` is the subscription-source semantic: account timeline."""
    from air import __main__

    driver = tmp_path / "timeline_driver.py"
    driver.write_text(
        "import json, sys\n"
        "sys.stdout.write(json.dumps({'complete': True, 'tweets': [{'rest_id': '300',"
        " 'legacy': {'full_text': 'hello'}, 'core': {'user_results': {'result':"
        " {'legacy': {'screen_name': 'alice', 'name': 'Alice'}}}}}]}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    monkeypatch.setattr(sys, "argv", ["air", "discover", "x", "--source", "x_elonmusk",
                                      "--json"])
    __main__.main()

    payload = json.loads(capsys.readouterr().out)
    assert payload["source_channel"] == ["x_timeline_browser"]
    assert payload["candidates"][0]["url"] == "https://x.com/alice/status/300"


# ---------------------------------------------------------------- bridge script

def test_bridge_script_is_syntactically_valid():
    result = __import__("subprocess").run(["bash", "-n", str(BRIDGE)], capture_output=True,
                                          text=True)
    assert result.returncode == 0, result.stderr


def test_bridge_script_is_the_one_the_topic_channel_uses():
    """The topic channel must be wired to the x_search_session bridge."""
    from air.discover.x_topic import _command

    params = {"command_env": "AIR_BROWSER_CMD"}
    os.environ["AIR_BROWSER_CMD"] = "bash examples/browser_bridge/x_search_session.sh"
    try:
        assert _command(params) == ["bash", "examples/browser_bridge/x_search_session.sh"]
    finally:
        del os.environ["AIR_BROWSER_CMD"]
