"""O2 · 选优引入可抓取性（registry-driven fetchability）。

覆盖三件事：
1. 注册表 ``platform_fetch`` 段能被解析，坏数据会被拒；
2. ``select_candidates`` 在相关性同档时把不可抓取者排后（行为变更点）；
3. ``--source all`` 的 manifest 每条候选带可抓取性标注。

排序语义用一份临时注册表钉死（AIR_REGISTRY_PATH），不依赖线上某个平台
当前是否可抓取 —— 平台状态一变，机制本身仍要成立。

全部离线：不发任何真实请求。
"""

import json

import pytest

from air.models import Candidate
from air.registry import RegistryError, load_registry

MINIMAL_REGISTRY = """version: 1
defaults:
  failure_window_hours: 24
  max_consecutive_failures: 2
  cooldown_hours: 6
platform_fetch:
  fetchable_platform:
    fetchable: true
    channel: some_channel
    evidence: "离线测试夹具"
  unfetchable_platform:
    fetchable: false
    channel: generic_http
    evidence: "离线测试夹具：实测 0 字符"
actions:
  read_web:
    platform: web
    kind: fetch
    channels:
      - {id: generic_http, probe: none}
"""


def _write_registry(tmp_path, body=MINIMAL_REGISTRY):
    path = tmp_path / "registry.yaml"
    path.write_text(body, encoding="utf-8")
    return path


@pytest.fixture
def fixture_registry(tmp_path, monkeypatch):
    """Point AIR_REGISTRY_PATH at a registry with one fetchable and one unfetchable platform."""
    path = _write_registry(tmp_path)
    monkeypatch.setenv("AIR_REGISTRY_PATH", str(path))
    return path


def _candidate(platform, title, url, *, published="2026-12-01T00:00:00Z", play=0):
    return Candidate(platform, title, url, url, "author", published,
                     {"play": play} if play else None, "ok", "fixture",
                     "2026-12-01T00:00:00Z", "AI智能体记忆系统")


# ---------------------------------------------------------------- 注册表段


def test_registry_declares_platform_fetch_for_the_measured_platforms():
    registry = load_registry()
    section = registry["platform_fetch"]
    for platform in ("x", "youtube", "xiaoyuzhou", "bilibili", "rss", "douyin"):
        assert platform in section, platform
        assert section[platform]["evidence"]
    assert section["douyin"]["channel"] == "douyin_detail"


def test_registry_rejects_a_non_boolean_fetchable_flag(tmp_path):
    path = _write_registry(tmp_path, MINIMAL_REGISTRY.replace(
        "    fetchable: false", "    fetchable: maybe"))
    with pytest.raises(RegistryError, match="fetchable must be a boolean"):
        load_registry(path)


def test_registry_rejects_an_unknown_field_in_platform_fetch(tmp_path):
    path = _write_registry(tmp_path, MINIMAL_REGISTRY.replace(
        "    evidence: \"离线测试夹具：实测 0 字符\"",
        "    evidence: \"离线测试夹具：实测 0 字符\"\n    mystery: 1"))
    with pytest.raises(RegistryError, match="mystery"):
        load_registry(path)


def test_registry_section_is_optional(tmp_path):
    path = _write_registry(tmp_path, """version: 1
defaults:
  failure_window_hours: 24
  max_consecutive_failures: 2
  cooldown_hours: 6
actions:
  read_web:
    platform: web
    kind: fetch
    channels:
      - {id: generic_http, probe: none}
""")
    registry = load_registry(path)
    assert registry.get("platform_fetch") in (None, {})


# ---------------------------------------------------------------- 选优排序


def test_unfetchable_candidate_ranks_after_fetchable_one_in_the_same_relevance_tier(
        fixture_registry):
    """行为变更点：同相关性档（同标题命中数）内，不可抓取者排后。"""
    from air.pipeline import select_candidates

    unfetchable = _candidate("unfetchable_platform", "AI智能体记忆系统",
                             "https://example.com/a", play=99999)
    fetchable = _candidate("fetchable_platform", "AI智能体记忆系统",
                            "https://example.com/b", play=0)

    selected, _ = select_candidates([unfetchable, fetchable],
                                    query="AI智能体记忆系统", top=2)

    assert [item.platform for item in selected] == ["fetchable_platform", "unfetchable_platform"]
    # 不可抓取者的互动量再高也不改变同档内的顺序。
    assert unfetchable.metrics["play"] == 99999


def test_relevance_still_wins_over_fetchability_across_tiers(fixture_registry):
    """相关性仍是第一键：命中数更多的不可抓取候选仍排在命中数少的可抓取候选之前。"""
    from air.pipeline import select_candidates

    unfetchable = _candidate("unfetchable_platform", "AI智能体记忆系统 完整版",
                             "https://example.com/a")
    fetchable = _candidate("fetchable_platform", "AI 智能体", "https://example.com/b")

    selected, _ = select_candidates([unfetchable, fetchable],
                                    query="AI智能体记忆系统", top=2)

    assert [item.platform for item in selected] == ["unfetchable_platform", "fetchable_platform"]


def test_unknown_platforms_are_never_demoted(fixture_registry):
    """未在注册表登记的平台 = 未实测，不降权。"""
    from air.fetchability import UNKNOWN, platform_fetchability
    from air.pipeline import select_candidates

    assert platform_fetchability("unlisted_platform") == UNKNOWN

    unlisted = _candidate("unlisted_platform", "AI智能体记忆系统", "https://example.com/a")
    fetchable = _candidate("fetchable_platform", "AI智能体记忆系统", "https://example.com/b")
    selected, _ = select_candidates([unlisted, fetchable],
                                    query="AI智能体记忆系统", top=2)
    # 两者都未被降权，互动量与发现顺序决定先后（unlisted 先给，排在前面）。
    assert [item.platform for item in selected] == ["unlisted_platform", "fetchable_platform"]


def test_select_candidates_annotates_candidates_with_registry_fetchability(fixture_registry):
    from air.pipeline import select_candidates

    unfetchable = _candidate("unfetchable_platform", "AI智能体记忆系统", "https://example.com/a")
    fetchable = _candidate("fetchable_platform", "AI智能体记忆系统", "https://example.com/b")

    select_candidates([unfetchable, fetchable], query="AI智能体记忆系统", top=2)

    assert unfetchable.fetchability == "unfetchable"
    assert fetchable.fetchability == "ok"


# ---------------------------------------------------------------- manifest


def test_source_all_manifest_annotates_every_candidate_with_fetchability(
        monkeypatch, tmp_path, fixture_registry):
    import air.pipeline as pipeline

    def _fixture(rows):
        def discover(query, limit, **kwargs):
            return list(rows), {}, "fixture_channel"
        return discover

    monkeypatch.setattr(pipeline, "discover_youtube",
                        _fixture([_candidate("fetchable_platform", "AI智能体记忆系统 yt",
                                             "https://example.com/yt")]))
    monkeypatch.setattr(pipeline, "search_bilibili", _fixture([]))
    monkeypatch.setattr(pipeline, "discover_douyin",
                        _fixture([_candidate("unfetchable_platform", "AI智能体记忆系统 dy",
                                             "https://example.com/dy")]))
    monkeypatch.setattr(pipeline, "discover_xhs", _fixture([]))
    monkeypatch.setattr(pipeline, "search_github", _fixture([]))
    monkeypatch.setattr(pipeline, "discover_weibo", _fixture([]))
    monkeypatch.setattr(pipeline, "discover_rss", _fixture([]))
    monkeypatch.setattr(pipeline, "discover_x_topic",
                        _fixture([_candidate("fetchable_platform", "AI智能体记忆系统 x",
                                             "https://x.com/a/status/1")]))

    report = pipeline.run_pipeline(source="all", query="AI智能体记忆系统",
                                   output_dir=str(tmp_path), run_id="air-all-fetchability")

    by_platform = {entry["platform"]: entry for entry in report["selected_candidates"]}
    assert by_platform["unfetchable_platform"]["fetchability"] == "unfetchable"
    assert by_platform["fetchable_platform"]["fetchability"] == "ok"

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    manifest_by_platform = {entry["platform"]: entry for entry in manifest["selected_candidates"]}
    assert manifest_by_platform["unfetchable_platform"]["fetchability"] == "unfetchable"
    assert manifest_by_platform["fetchable_platform"]["fetchability"] == "ok"


def test_pipeline_fetch_failure_continues_with_the_next_candidate(tmp_path, fixture_registry):
    """抓取失败按既有口径处理：跳过并继续下一个候选（非 youtube 源同样如此）。"""
    import air.pipeline as pipeline

    first = _candidate("fetchable_platform", "AI智能体记忆系统 1", "https://example.com/1")
    second = _candidate("fetchable_platform", "AI智能体记忆系统 2", "https://example.com/2")
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(pipeline, "_discover",
                            lambda **kwargs: ([first, second], {}, "rss_http"))
        attempted = []

        def fetch(candidate, **kwargs):
            attempted.append(candidate.url)
            if len(attempted) == 1:
                raise pipeline.PipelineError("no_content", "EMPTY_RESULT")
            return {"text": "body", "complete": True, "channel": "generic_http",
                    "text_len": 4, "fetched_at": "now"}

        monkeypatch.setattr(pipeline, "fetch_candidate", fetch)
        monkeypatch.setattr(pipeline, "_distill", lambda *args, **kwargs: "distilled")
        report = pipeline.run_pipeline(source="rss", query="AI智能体记忆系统", top=2,
                                       output_dir=str(tmp_path), run_id="air-fail-continue")
    finally:
        monkeypatch.undo()

    assert attempted == [first.url, second.url]
    assert [failure["error_class"] for failure in report["candidate_failures"]] == ["EMPTY_RESULT"]
    assert report["archived"] == ["01-rss-ai-2.md"]
