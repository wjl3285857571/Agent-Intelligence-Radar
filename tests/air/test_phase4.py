import pytest
from pathlib import Path

from air.models import Candidate, ChannelAttempt, FetchOutcome


def _candidate(url, title, *, published="2026-11-29T00:00:00Z", play=0, query="AI agents"):
    return Candidate("youtube", title, url, "", "author", published,
                     {"view_count": play}, "ok", "ytdlp_search",
                     "2026-11-29T00:00:00Z", query)


def test_select_candidates_deduplicates_and_sorts_by_hits_then_metrics_then_freshness():
    from air.pipeline import select_candidates

    rows = [
        _candidate("https://example.com/one?utm_source=x", "AI release", play=9),
        _candidate("https://example.com/one", "AI agents duplicate", play=1),
        _candidate("https://example.com/two", "AI agents release", play=2),
        _candidate("https://example.com/three", "AI agents release", play=8,
                   published="2026-11-28T00:00:00Z"),
    ]
    selected, dropped = select_candidates(rows, query="AI agents", top=3)
    assert [row.url for row in selected] == [
        "https://example.com/three", "https://example.com/two", "https://example.com/one?utm_source=x"
    ]
    assert dropped["duplicate"] == 1


def test_archive_item_writes_required_yaml_front_matter(tmp_path):
    from air.pipeline import archive_item

    metadata = {
        "run_id": "run", "query": "q", "source": "youtube",
        "discovered_channel": "ytdlp_search", "fetch_channel": "ytdlp_subtitle",
        "url": "https://example.com/a", "fetched_at": "now",
        "distill_model": "model", "distilled_at": "now",
        "distill_depth": "quick", "distill_sampled": True, "complete": True,
        "pipeline_version": "0.1.0",
        "content_chars": 4, "distill_input_chars": 4, "truncated_for_distill": False,
        "title_source": "ed_generated", "title_patched": False,
    }
    path = archive_item(tmp_path, "01-youtube-a.md", metadata, "distilled body")
    text = path.read_text()
    assert text.startswith("---\n")
    assert "run_id: run" in text and "complete: true" in text
    assert text.rstrip().endswith("distilled body")


def test_doctor_channel_filter_only_probes_selected_channel(monkeypatch, tmp_path):
    from air import adapters
    from air.doctor import doctor
    from air.health import HealthStore

    calls = []
    monkeypatch.setattr(adapters, "PROBES", {"x_status": lambda timeout, channel: calls.append(channel["id"]) or (True, "ok")})
    rows = doctor(action="fetch_x_post", channel="x_vxtwitter", health=HealthStore(tmp_path / "h.json"))
    assert calls == ["x_vxtwitter"]
    assert len(rows) == 1 and rows[0]["channel_id"] == "x_vxtwitter"


def test_doctor_rejects_channel_not_in_selected_action(tmp_path):
    import pytest
    from air.doctor import doctor
    from air.health import HealthStore

    with pytest.raises(ValueError, match="not part of action"):
        doctor(action="fetch_x_post", channel="rss_http", health=HealthStore(tmp_path / "h.json"))


def test_pipeline_does_not_distill_or_archive_an_empty_fetch(monkeypatch, tmp_path):
    from air import pipeline

    candidate = _candidate("https://example.com/article", "AI agents")
    monkeypatch.setattr(pipeline, "_discover", lambda **kwargs: ([candidate], {}, "rss_http"))
    monkeypatch.setattr(pipeline, "fetch_candidate", lambda item, **kwargs: (_ for _ in ()).throw(
        pipeline.PipelineError("no_content", "EMPTY_RESULT")))
    monkeypatch.setattr(pipeline, "_distill", lambda *args, **kwargs: pytest.fail("must not distill empty text"))
    report = pipeline.run_pipeline(source="rss", query="AI agents", output_dir=tmp_path, run_id="empty")

    assert report["archived"] == []
    assert report["errors"][0]["error_class"] == "EMPTY_RESULT"
    assert report["manifest"].endswith("manifest.json")
    assert not list(tmp_path.glob("*.md"))


def test_x_candidate_can_restrict_fetch_chain_to_browser(monkeypatch, tmp_path):
    from air import pipeline

    calls = []
    def browser_only(action, callables, **kwargs):
        calls.append(kwargs["channel_ids"])
        return FetchOutcome(action, {"text": "full", "complete": True},
                            [ChannelAttempt("x_browser", True)], "x_browser")

    monkeypatch.setattr(pipeline, "run_chain", browser_only)
    candidate = Candidate("x", "post", "https://x.com/u/status/1", "https://x.com/u/status/1",
                          "", None, None, "ok", "direct", "now", "", True)
    result = pipeline.fetch_candidate(candidate)
    assert calls == [["x_browser"]]
    assert result["channel"] == "x_browser"
    assert result["attempts"] == ["x_browser"]


def test_youtube_subtitle_uses_android_client_and_retries_ranked_candidates(monkeypatch, tmp_path):
    from air import pipeline

    candidates = [
        _candidate(f"https://youtube.com/watch?v={index}", f"AI agents {index}")
        for index in range(1, 4)
    ]
    monkeypatch.setattr(pipeline, "_discover", lambda **kwargs: (candidates, {}, "ytdlp_search"))
    attempted = []

    def fetch(candidate, **kwargs):
        attempted.append(candidate.url)
        if len(attempted) < 3:
            raise pipeline.PipelineError("no_subs_no_audio", "EMPTY_RESULT")
        return {"text": "transcript", "complete": True, "channel": "ytdlp_subtitle",
                "text_len": 10, "fetched_at": "now"}

    monkeypatch.setattr(pipeline, "fetch_candidate", fetch)
    monkeypatch.setattr(pipeline, "_distill", lambda *args, **kwargs: "distilled")
    report = pipeline.run_pipeline(source="youtube", query="AI agents", top=1,
                                   output_dir=tmp_path, run_id="youtube-retry")

    assert attempted == [candidate.url for candidate in candidates]
    assert len(report["archived"]) == 1
    assert [row["error_class"] for row in report["candidate_failures"]] == [
        "EMPTY_RESULT", "EMPTY_RESULT"
    ]


def test_youtube_pipeline_discovers_and_retries_up_to_six_candidates(monkeypatch, tmp_path):
    from air import pipeline

    candidates = [
        _candidate(f"https://youtube.com/watch?v={index}", f"AI agents {index}")
        for index in range(1, 7)
    ]
    observed = {}

    def discover(**kwargs):
        observed["top"] = kwargs["top"]
        return candidates, {}, "ytdlp_search"

    monkeypatch.setattr(pipeline, "_discover", discover)
    monkeypatch.setattr(pipeline, "fetch_candidate", lambda candidate, **kwargs:
                        (_ for _ in ()).throw(pipeline.PipelineError("no subtitles", "EMPTY_RESULT")))
    report = pipeline.run_pipeline(source="youtube", query="AI agents", top=1,
                                   output_dir=tmp_path, run_id="youtube-six-retry")

    assert observed["top"] == 6
    assert [row["url"] for row in report["candidate_failures"]] == [candidate.url for candidate in candidates]


def test_youtube_subtitle_command_uses_android_player_client(monkeypatch, tmp_path):
    from air import pipeline

    observed = {}

    def fake_run(command, **kwargs):
        observed["command"] = command
        output_pattern = command[command.index("--output") + 1]
        Path(output_pattern.replace("%(ext)s", "en.vtt")).write_text("WEBVTT\n\nhello", encoding="utf-8")
        return type("Result", (), {})()

    monkeypatch.setattr(pipeline.shutil, "which", lambda _: "/bin/yt-dlp")
    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    result = pipeline._fetch_subtitle("https://youtube.com/watch?v=abc", {})

    assert "youtube:player_client=android" in observed["command"]
    assert result["text"] == "hello"


def test_pipeline_chunk_distills_a_long_text_and_records_the_chunks(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    from air import pipeline
    import yaml

    candidate = _candidate("https://youtube.com/watch?v=long", "A real candidate title")
    text = "x" * 93320
    timestamps = iter([
        datetime(2026, 11, 29, 14, 0, 0, tzinfo=timezone.utc),
        datetime(2026, 11, 29, 14, 1, 0, tzinfo=timezone.utc),
    ])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(timestamps)

    monkeypatch.setattr(pipeline, "datetime", Clock)
    monkeypatch.setattr(pipeline, "_discover", lambda **kwargs: ([candidate], {}, "ytdlp_search"))
    monkeypatch.setattr(pipeline, "fetch_candidate", lambda *args, **kwargs: {
        "text": text, "complete": True, "channel": "invidious_subtitle", "text_len": len(text),
    })
    calls = []

    def fake_distill(content, **kwargs):
        calls.append((content, kwargs))
        # 分块路径的单块蒸馏不带标题回调（合并稿才决定标题），所以用 get。
        callback = kwargs.get("on_title_patched")
        if callback:
            callback(True)
        return "# candidate title"

    monkeypatch.setattr(pipeline, "_distill", fake_distill)
    report = pipeline.run_pipeline(source="youtube", query="AI agents", output_dir=tmp_path,
                                   run_id="provenance", distill_model="test-model")

    assert report["archived"], report
    # B5：93,320 字不再一截了之，而是切成 2 块各自蒸馏（60,000 + 33,320）。
    assert [len(content) for content, _ in calls] == [60000, 33320]
    assert [kwargs["title"] for _, kwargs in calls] == [candidate.title, candidate.title]
    assert [kwargs["max_chars"] for _, kwargs in calls] == [60000, 60000]
    archived = (tmp_path / report["archived"][0]).read_text(encoding="utf-8")
    metadata = yaml.safe_load(archived.split("---", 2)[1])
    assert metadata["fetched_at"] == "2026-11-29T14:00:00+00:00"
    assert metadata["distilled_at"] == "2026-11-29T14:01:00+00:00"
    assert metadata["fetched_at"] < metadata["distilled_at"]
    assert metadata["content_chars"] == 93320
    assert metadata["distill_input_chars"] == 93320
    assert metadata["truncated_for_distill"] is False
    assert metadata["distill_chunks"] == 2
    assert metadata["distill_chunk_chars"] == [60000, 33320]
    assert metadata["title_source"] == "candidate_title"
    assert metadata["title_patched"] is True
    # 合并后的正文带分块注记，且两块的内容都在。
    body = archived.split("---", 2)[2]
    assert "长文分块蒸馏：共 2 块" in body
    assert "## 第 2 块（原文 60001-93320 字）" in body


@pytest.mark.parametrize("title", ["Actual title", "-Agent", "--flag"])
def test_distill_passes_title_and_max_chars_to_ed(monkeypatch, tmp_path, title):
    import argparse
    from air import pipeline

    observed = {}

    def fake_run(command, **kwargs):
        observed["command"] = command
        Path(command[command.index("--out") + 1]).write_text("# input.md\n\nbody", encoding="utf-8")

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    result = pipeline._distill("input", run_dir=tmp_path, run_id="run", title=title)

    command = observed["command"]
    parser = argparse.ArgumentParser()
    parser.add_argument("--title")
    parser.add_argument("--max-chars", type=int)
    args, _ = parser.parse_known_args(command[4:])
    assert (args.title, args.max_chars) == (title, 60000)
    assert result == f"# {title}\n\nbody"


def test_registry_channel_ids_skip_every_unselected_channel(tmp_path):
    from air.health import HealthStore
    from air.registry import run_chain

    calls = []
    outcome = run_chain("fetch_x_post", {
        "x_fxtwitter": lambda params: calls.append("mirror") or "wrong",
        "x_vxtwitter": lambda params: calls.append("mirror-2") or "wrong",
        "x_syndication": lambda params: calls.append("mirror-3") or "wrong",
        "x_browser": lambda params: calls.append("browser") or "right",
    }, health=HealthStore(tmp_path / "h.json"), channel_ids=["x_browser"])
    assert outcome.value == "right"
    assert outcome.used_channel == "x_browser"
    assert calls == ["browser"]
