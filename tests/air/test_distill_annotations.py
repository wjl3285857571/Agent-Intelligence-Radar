"""修复-2：归档新增 distill_depth / distill_sampled 标注。

quick 深度是采样模式（_digest() 只保留首尾），full 不是；两个字段必须
同时出现在归档头（front matter）与 manifest 中，采样时正文头部还有可读说明。
"""
import json
from pathlib import Path

import yaml

from air.models import Candidate


def _candidate(url, title):
    return Candidate("youtube", title, url, "", "author", "2026-11-29T00:00:00Z",
                     {"view_count": 0}, "ok", "ytdlp_search",
                     "2026-11-29T00:00:00Z", "AI agents")


def _run(monkeypatch, tmp_path, run_id, distill_depth=None):
    from air import pipeline

    captured = {}

    def fake_distill(content, **kwargs):
        captured.update(kwargs)
        kwargs["on_title_patched"](False)
        return "# distilled body"

    monkeypatch.setattr(pipeline, "_discover",
                        lambda **kwargs: ([_candidate("https://youtube.com/watch?v=1", "AI agents")], {}, "ytdlp_search"))
    monkeypatch.setattr(pipeline, "fetch_candidate", lambda item, **kwargs: {
        "text": "transcript", "complete": True, "channel": "ytdlp_subtitle", "text_len": 10})
    monkeypatch.setattr(pipeline, "_distill", fake_distill)
    kwargs = {"source": "youtube", "query": "AI agents", "output_dir": tmp_path, "run_id": run_id}
    if distill_depth:
        kwargs["distill_depth"] = distill_depth
    report = pipeline.run_pipeline(**kwargs)
    archived = (tmp_path / report["archived"][0]).read_text(encoding="utf-8")
    metadata = yaml.safe_load(archived.split("---", 2)[1])
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    return archived, metadata, manifest, captured


def test_quick_depth_is_marked_sampled(monkeypatch, tmp_path):
    archived, metadata, manifest, captured = _run(monkeypatch, tmp_path, "fix2-quick")
    assert metadata["distill_depth"] == "quick"
    assert metadata["distill_sampled"] is True
    # 修复-3：提示语不再无条件宣称「仅覆盖首尾」。本例输入只有 10 个字，
    # ed 走的是全文单次路径，没有截断，所以这行只说「采样模式」。
    # 长输入才补「可能仅覆盖首尾」——见 tests/air/test_fix3_tails.py。
    assert "> 蒸馏深度：quick（采样模式；引用请回原文核对）" in archived
    assert "仅覆盖首尾" not in archived
    assert manifest["distill_depth"] == "quick"
    assert manifest["distill_sampled"] is True
    # 深度从调用参数取：实际传给 ed 的就是归档里标注的那个
    assert captured["depth"] == "quick"


def test_full_depth_is_not_sampled(monkeypatch, tmp_path):
    archived, metadata, manifest, captured = _run(monkeypatch, tmp_path, "fix2-full",
                                                  distill_depth="full")
    assert metadata["distill_depth"] == "full"
    assert metadata["distill_sampled"] is False
    # 非采样模式不带可读说明
    assert "蒸馏深度" not in archived
    assert manifest["distill_depth"] == "full"
    assert manifest["distill_sampled"] is False
    assert captured["depth"] == "full"


def test_distill_command_receives_depth_parameter(monkeypatch, tmp_path):
    from air import pipeline

    observed = {}

    def fake_run(command, **kwargs):
        observed["command"] = command
        Path(command[command.index("--out") + 1]).write_text("out", encoding="utf-8")

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    pipeline._distill("input", run_dir=tmp_path, run_id="run", title="T", depth="full")
    assert observed["command"][observed["command"].index("--depth") + 1] == "full"
