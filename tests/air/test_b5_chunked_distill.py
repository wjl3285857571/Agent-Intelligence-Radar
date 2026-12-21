"""B5：长内容分块蒸馏（超 60,000 字切块 → 逐块蒸馏 → 合并 + 溯源）。

离线：ed 子进程被 `_distill` 的假实现换掉，不触网。
"""

import pytest

from air import pipeline


# ------------------------------------------------------------------ 切块


def test_a_short_text_stays_one_chunk():
    chunks, dropped = pipeline.split_for_distill("短正文" * 10)
    assert len(chunks) == 1
    assert dropped == 0


def test_chunks_split_on_paragraph_boundaries_and_cover_every_char():
    paragraph = "第一段内容。" * 100  # 600 字
    text = "\n\n".join([paragraph] * 10)  # ~6000 字
    chunks, dropped = pipeline.split_for_distill(text, chunk_chars=2000, max_chunks=10)

    assert dropped == 0
    assert all(len(chunk) <= 2000 for chunk in chunks)
    assert sum(len(chunk) for chunk in chunks) == len(text)
    # 段落边界优先：每块都以完整段落结尾（不会从句子中间断开）；分隔符留在块尾。
    assert all(chunk.rstrip().endswith("第一段内容。") for chunk in chunks)


def test_an_oversized_single_paragraph_is_hard_split():
    text = "x" * 6500
    chunks, dropped = pipeline.split_for_distill(text, chunk_chars=2000, max_chunks=10)
    assert [len(chunk) for chunk in chunks] == [2000, 2000, 2000, 500]
    assert dropped == 0


def test_the_chunk_cap_reports_what_was_dropped():
    text = "y" * 10000
    chunks, dropped = pipeline.split_for_distill(text, chunk_chars=2000, max_chunks=2)
    assert len(chunks) == 2
    assert dropped == 10000 - 4000


def test_invalid_chunk_parameters_are_rejected():
    with pytest.raises(ValueError):
        pipeline.split_for_distill("x", chunk_chars=0)
    with pytest.raises(ValueError):
        pipeline.split_for_distill("x", max_chunks=0)


# ------------------------------------------------------------------ 合并


def test_merged_document_keeps_the_title_and_every_block():
    parts = [(10, "# 标题\n\n第一块正文"), (12, "# 标题\n\n第二块正文")]
    merged = pipeline.merge_chunk_distillations(parts, "候选标题")

    assert merged.startswith("# 候选标题\n")
    assert "长文分块蒸馏：共 2 块" in merged
    assert "## 第 2 块（原文 11-22 字）" in merged
    assert "第一块正文" in merged and "第二块正文" in merged
    # 每块自己的 H1 标题被去掉，不出现重复标题。
    assert merged.count("# 候选标题") == 1
    assert "# 标题" not in merged


# ------------------------------------------------------------------ 蒸馏入口


def _fake_distill(monkeypatch, calls):
    def fake(content, **kwargs):
        calls.append({"content": content, "max_chars": kwargs.get("max_chars"),
                      "title": kwargs.get("title")})
        return f"# 候选标题\n\n第{len(calls)}块产物"

    monkeypatch.setattr(pipeline, "_distill", fake)


def test_a_short_document_takes_the_plain_path(monkeypatch, tmp_path):
    calls = []
    _fake_distill(monkeypatch, calls)
    body, provenance = pipeline._distill_document(
        "短正文" * 10, run_dir=tmp_path, run_id="r", title="候选标题")

    assert len(calls) == 1
    assert provenance["distill_input_chars"] == 30
    assert provenance["truncated_for_distill"] is False
    assert "distill_chunks" not in provenance
    assert body.startswith("# 候选标题")


def test_a_long_document_is_chunked_and_each_chunk_is_distilled(monkeypatch, tmp_path):
    calls = []
    _fake_distill(monkeypatch, calls)
    text = "z" * 25000
    body, provenance = pipeline._distill_document(
        text, run_dir=tmp_path, run_id="r", title="候选标题",
        chunk_threshold=10000, chunk_chars=10000, max_chunks=5)

    assert [len(call["content"]) for call in calls] == [10000, 10000, 5000]
    assert provenance == {
        "distill_input_chars": 25000,
        "truncated_for_distill": False,
        "distill_chunks": 3,
        "distill_chunk_chars": [10000, 10000, 5000],
    }
    assert "长文分块蒸馏：共 3 块" in body
    assert "第3块产物" in body


def test_exceeding_the_chunk_cap_is_reported_as_truncation(monkeypatch, tmp_path):
    calls = []
    _fake_distill(monkeypatch, calls)
    body, provenance = pipeline._distill_document(
        "w" * 30000, run_dir=tmp_path, run_id="r", title="候选标题",
        chunk_threshold=10000, chunk_chars=10000, max_chunks=2)

    assert provenance["distill_chunks"] == 2
    assert provenance["distill_input_chars"] == 20000
    assert provenance["truncated_for_distill"] is True
    assert "第2块产物" in body


def test_the_title_callback_fires_once_for_a_chunked_document(monkeypatch, tmp_path):
    _fake_distill(monkeypatch, [])
    seen = []
    pipeline._distill_document(
        "q" * 25000, run_dir=tmp_path, run_id="r", title="候选标题",
        chunk_threshold=10000, chunk_chars=10000, max_chunks=5,
        on_title_patched=seen.append)

    assert seen == [True]


# ------------------------------------------------------------------ 溯源落盘


def test_archive_writes_the_chunk_provenance(monkeypatch, tmp_path):
    metadata = {
        "run_id": "r", "query": "q", "source": "youtube", "discovered_channel": "c",
        "fetch_channel": "c", "url": "https://example.com/1",
        "fetched_at": "2026-12-02T00:00:00Z", "distill_model": "m",
        "distilled_at": "2026-12-02T00:01:00Z", "distill_depth": "quick",
        "distill_sampled": True, "complete": True, "pipeline_version": "1.0",
        "content_chars": 93320, "distill_input_chars": 93320,
        "truncated_for_distill": False, "title_source": "candidate_title",
        "title_patched": True, "distill_chunks": 2,
        "distill_chunk_chars": [60000, 33320],
    }
    path = pipeline.archive_item(tmp_path, "01-youtube-x.md", metadata, "正文")
    import yaml

    front = yaml.safe_load(path.read_text(encoding="utf-8").split("---", 2)[1])
    assert front["distill_chunks"] == 2
    assert front["distill_chunk_chars"] == [60000, 33320]


def test_dropped_whitespace_only_chunks_do_not_trigger_truncation(monkeypatch, tmp_path):
    """纯空白块被过滤后不计入截断字数，truncated_for_distill 保持 False。"""
    text = ("a" * 100) + "\n\n" + (" " * 120) + "\n\n" + ("b" * 100) + "\n\n" + ("   \n\n")
    chunks, dropped = pipeline.split_for_distill(text, chunk_chars=100, max_chunks=5)
    assert len(chunks) == 2
    assert dropped == 0

    _fake_distill(monkeypatch, [])
    _, provenance = pipeline._distill_document(
        text, run_dir=tmp_path, run_id="r", title="候选标题",
        chunk_threshold=100, chunk_chars=100, max_chunks=5)
    assert provenance["truncated_for_distill"] is False

    # 真正超过 max_chunks 时，截断字数只计被丢弃的非空块，不含纯空白块
    kept, dropped_cap = pipeline.split_for_distill(text, chunk_chars=100, max_chunks=1)
    assert len(kept) == 1
    assert dropped_cap == len(chunks[1])

