"""Local-only archive comparisons. No old body enters a model call."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

import pytest
import yaml

from air import distill, pipeline

ONE = "第一期发布了机械臂的公开说明。"
TWO = "第二期新增了视觉定位的精度数据。"


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake(text, **options):
        seen.append(text)
        if options.get("profile"):
            options["on_profile_score"](80)
        if options.get("on_subprocess"):
            options["on_subprocess"]()
        return "# 机器人记录\n\n只供本地引用的旧稿内容。"

    monkeypatch.setattr(pipeline, "_distill", fake)
    return seen


def run(root, slug, text=ONE, *, source="doc", topic="机器人进展", **kw):
    root.mkdir(exist_ok=True)
    path = root.parent / (source + ".txt")
    path.write_text(text, encoding="utf-8")
    return distill.run_distill(str(path), output_dir=root / slug, run_id=slug, topic=topic,
                               model="offline", **kw)


def read_md(report):
    return Path(report["artifacts"]["distill"]).read_text(encoding="utf-8")


def test_same_source_same_recipe_reuses_original_and_never_links_a_stub(tmp_path, calls):
    root = tmp_path / "runs"
    first = run(root, "first #1")
    assert not first["provenance"]["history"]["references"]
    again = run(root, "second")
    last = run(root, "third")
    assert len(calls) == 1
    for current in (again, last):
        hist = current["provenance"]["history"]
        assert hist["reused"] and len(hist["references"]) == 1
        assert current["counters"]["ed_subprocesses"] == 0
        assert current["provenance"]["distill_input_chars"] == 0
        link = hist["references"][0]["path"]
        assert "%20%231" in link and str(tmp_path) not in link
        assert (Path(current["manifest"]).parent / unquote(link)).resolve() == Path(first["artifacts"]["distill"])
        assert "原文相同" in read_md(current) and "只供本地引用" not in read_md(current)


def test_changed_text_compares_distinct_sentences_and_keeps_the_new_one(tmp_path, calls):
    root = tmp_path / "runs"
    run(root, "one")
    update = run(root, "two", ONE + TWO + TWO, source="another")
    hist = update["provenance"]["history"]
    assert hist["delta"]["unseen"] == hist["delta"]["repeated"] == 1
    assert "文字增量" in read_md(update) and "未见 1" in read_md(update)
    assert TWO in read_md(update) and ONE not in read_md(update)
    assert TWO not in Path(update["manifest"]).read_text()
    assert calls == [ONE, ONE + TWO + TWO]
    assert hist == json.loads(Path(update["manifest"]).read_text())["provenance"]["history"]


def test_changed_profile_or_depth_and_partial_input_do_not_skip(tmp_path, calls):
    root = tmp_path / "runs"
    run(root, "one")
    run(root, "two", profile="tech")
    run(root, "three", depth="quick")
    path = Path(run(root, "four", TWO)["artifacts"]["distill"])
    path.write_text(path.read_text().replace("complete: true", "complete: false"))
    other = run(root, "five", TWO)
    assert not other["provenance"]["history"]["reused"]
    assert len(calls) == 5


def test_legacy_topic_matching_excludes_unrelated_future_corrupt_and_symlink_files(tmp_path, calls):
    root = tmp_path / "library"
    root.mkdir()

    def legacy(name, query, days=-1):
        data = {"query": query, "run_id": name, "source": "hackernews", "pipeline_version": "1.0",
                "url": "https://example.org/" + name,
                "distilled_at": (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()}
        path = root / (name + "-蒸馏版.md")
        path.write_text("---\n" + yaml.safe_dump(data) + "---\n\n# 旧文\n\n旧结论不能自动采信。")
        return path

    legacy("before", "机器人进展")
    legacy("other", "苹果季报")
    legacy("future", "机器人进展", days=5)
    (root / "bad-蒸馏版.md").write_text("---\n!bad yaml\n---\n\nbody")
    outside = tmp_path / "foreign.md"
    legacy("private", "机器人进展").rename(outside)
    (root / "link-蒸馏版.md").symlink_to(outside)
    (root / "escape").symlink_to(tmp_path, target_is_directory=True)
    report = run(tmp_path / "custom", "fresh", library=root)
    history = report["provenance"]["history"]
    assert len(history["references"]) == 1 and "before" in history["references"][0]["path"]
    assert "增量待核" in read_md(report)
    assert "旧结论" not in read_md(report)
    assert calls == [ONE]


def test_no_implicit_parent_scan_for_custom_output_and_missing_library_is_clear(tmp_path, calls):
    root = tmp_path / "unrelated"
    run(root, "one")
    run(root, "two")
    assert len(calls) == 2
    with pytest.raises(ValueError, match="library"):
        run(root, "three", library=tmp_path / "missing")
    assert len(calls) == 2


def test_prepare_includes_history_only_after_host_has_written_the_artifact(tmp_path, calls):
    path = tmp_path / "source.txt"
    path.write_text(ONE)
    root = tmp_path / "runs"

    def prep(slug):
        return distill.prepare_distill(str(path), output_dir=root / slug, run_id=slug)
    first = prep("one")
    assert not prep("two")["provenance"]["history"]["references"]
    Path(first["expected_outputs"]["distill"]).write_text("# 宿主稿\n\n第一期的内容")
    note = prep("three")
    assert "one/" in note["history_note"] and "原文相同" in note["history_note"]
    assert not calls


def test_no_override_for_a_new_recipe_with_same_profile_name(tmp_path, calls):
    from everything_distill.distill.profile import load_profile
    root = tmp_path / "runs"
    run(root, "first", profile="news")
    custom = tmp_path / "news.md"
    custom.write_text(load_profile("news").markdown.replace("事件与时间线", "时间线"))
    changed = run(root, "next", profile=custom)
    assert not changed["provenance"]["history"]["reused"]
    assert len(calls) == 2


def test_pipeline_and_autopick_share_previous_distillations(tmp_path, calls, monkeypatch):
    from air.models import Candidate
    root = tmp_path / "runs"
    candidate = Candidate("telegram", "机器人进展", "https://t.me/telegram/83", "", "", None,
                          {}, "ok", "telegram_public", "", "机器人进展")
    monkeypatch.setattr(pipeline, "discover_all_candidates", lambda **kw: {
        "candidates": [candidate], "quality_dropped": {}, "duplicates": [], "platforms": {},
        "errors": [], "counters": {}})
    fetched = {"channel": "telegram_public", "complete": True, "text_len": len(ONE),
               "text": ONE, "title": candidate.title, "fetched_at": "2026-12-01T00:00:00Z"}
    monkeypatch.setattr(pipeline, "fetch_candidate", lambda *a, **kw: fetched)
    first = pipeline.run_pipeline(source="telegram", url=candidate.url, output_dir=root / "first",
                                  run_id="first", distill_model="offline")
    assert first["archived"]
    second = pipeline.discover_and_autopick(
        query="机器人进展", output_dir=root / "second", run_id="second",
        distill=True, distill_model="offline", fetcher=lambda c: fetched)
    assert len(calls) == 1 and second["counters"]["ed_subprocesses"] == 0
    assert second["fetches"][0]["history"]["reused"]
    assert "../first/" in (root / "second" / second["archived"][0]).read_text()

def test_caps_distinct_links_and_marks_bounded_comparison(tmp_path, calls):
    root = tmp_path / "runs"
    for i in range(5):
        run(root, str(i), text=f"这是测试中的第 {i} 篇旧新闻。", source=str(i))
    report = run(root, "new", text="\n".join(f"本期可核实的第 {i} 句新闻。" for i in range(140)))
    hist = report["provenance"]["history"]
    assert len(hist["references"]) == 3
    assert hist["limited"] and len(hist["segments"]) == 128
    assert hist["delta"]["unseen"] == 128


def test_prepared_note_does_not_copy_material_into_cli_or_model(tmp_path, calls):
    root = tmp_path / "runs"
    run(root, "one")
    src = tmp_path / "doc.txt"
    src.write_text(ONE + TWO)
    result = distill.prepare_distill(str(src), output_dir=root / "two")
    assert "未见 1" in result["history_note"]
    assert TWO not in result["history_note"] and "只供本地引用" not in result["history_note"]

def test_bad_explicit_history_settings_fail_before_fetch_or_discovery(tmp_path, monkeypatch):
    monkeypatch.setattr(distill, "load_target", lambda *a, **kw: pytest.fail("unexpected fetch"))
    monkeypatch.setattr(pipeline, "discover_all_candidates", lambda **kw: pytest.fail("unexpected search"))
    with pytest.raises(ValueError, match="library"):
        distill.prepare_distill("https://example.org", library=tmp_path / "absent", output_dir=tmp_path)
    with pytest.raises(ValueError, match="topic"):
        pipeline.run_pipeline(source="all", query="robotics", topic="  ", output_dir=tmp_path)
