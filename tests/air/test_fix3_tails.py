"""修复-3：模型配置口径 + 采样提示语去绝对断言 + 失效 phase2.py。

三条尾巴各自的验收口径（第一条已随"仓库开源不带本机特征"改成新口径）：

1. 模型没有内置默认值：``AIR_DISTILL_MODEL`` 生效；不设时抛 ``NEED_CONFIG``
   （文案含三个变量名与 README 指引）；CLI ``--model`` 不再带默认值，显式传的
   才覆盖。
2. 采样归档的正文提示语：短输入不含「仅覆盖首尾」，长输入含「仅覆盖首尾」；
   这一行只在 ``distill_sampled`` 为真时出现。
3. ``runs/air-20261130-topicA/phase2.py`` 不再 import S4 删掉的那张平台恒等
   映射表，且脚本本身能跑通。
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

# S4 删除的平台恒等映射表的名字。主管的复验口径是
# `grep -rn "<这个名字>" --include=*.py .` 必须为空，所以本文件不能直接写出
# 这个字面量（连注释和测试断言都不行），只能拼出来。
REMOVED_SOURCE_MAP = "_source" + "_for"


# ---------------------------------------------------------------- 第一条


def test_a_missing_model_is_a_need_config_error(monkeypatch, tmp_path):
    """不设 AIR_DISTILL_MODEL、也没有配置文件时：NEED_CONFIG，不是猜一个默认值。"""
    from air import config, pipeline

    monkeypatch.delenv(pipeline.DISTILL_MODEL_ENV, raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "absent.toml"))

    with pytest.raises(config.NeedConfigError) as caught:
        pipeline.resolve_distill_model()
    assert caught.value.error_class == "NEED_CONFIG"

    # 模块级 DISTILL_MODEL 是同一个解析结果的活属性，未配置时同样抛错。
    with pytest.raises(config.NeedConfigError):
        pipeline.DISTILL_MODEL


def test_env_var_sets_the_model(monkeypatch):
    """设了 AIR_DISTILL_MODEL 后，解析结果跟着变。"""
    from air import pipeline

    monkeypatch.setenv(pipeline.DISTILL_MODEL_ENV, "vendor/some-model")
    assert pipeline.DISTILL_MODEL == "vendor/some-model"
    assert pipeline.resolve_distill_model() == "vendor/some-model"


def test_pipeline_run_uses_resolved_model(monkeypatch, tmp_path):
    """run_pipeline 不显式传模型时，用的也是解析后的模型。"""
    from air import pipeline

    monkeypatch.setenv(pipeline.DISTILL_MODEL_ENV, "vendor/pipeline-model")
    captured = {}

    def fake_distill(content, **kwargs):
        captured.update(kwargs)
        kwargs["on_title_patched"](False)
        return "# distilled body"

    monkeypatch.setattr(pipeline, "_distill", fake_distill)
    monkeypatch.setattr(pipeline, "_discover", lambda **kwargs: ([], {}, "chan"))
    monkeypatch.setattr(pipeline, "select_candidates",
                        lambda cands, query, top=1: ([_candidate()], {}))
    monkeypatch.setattr(pipeline, "fetch_candidate", lambda item, **kwargs: {
        "text": "body", "complete": True, "channel": "ytdlp_subtitle",
        "text_len": 4})
    pipeline.run_pipeline(source="youtube", query="q", output_dir=tmp_path,
                          run_id="fix3-model-probe")
    assert captured["model"] == "vendor/pipeline-model"


def test_cli_model_has_no_default(monkeypatch):
    """CLI --model 不再预填任何模型：解析留给运行期（尊重环境变量与配置文件）。"""
    from air import __main__ as air_main

    monkeypatch.setenv("AIR_DISTILL_MODEL", "vendor/cli-model")
    parser = air_main.build_parser()
    args = parser.parse_args(["pipeline", "--source", "youtube", "--query", "q"])
    assert args.model is None


def test_cli_explicit_model_still_wins(monkeypatch):
    """显式 --model 覆盖环境变量默认值。"""
    from air import __main__ as air_main

    monkeypatch.setenv("AIR_DISTILL_MODEL", "vendor/cli-model")
    parser = air_main.build_parser()
    args = parser.parse_args(["pipeline", "--source", "youtube", "--query", "q",
                              "--model", "explicit/model"])
    assert args.model == "explicit/model"


# ---------------------------------------------------------------- 第二条

def _metadata(distill_input_chars, sampled=True, depth="quick"):
    return {
        "run_id": "run", "query": "q", "source": "youtube",
        "discovered_channel": "ytdlp_search", "fetch_channel": "ytdlp_subtitle",
        "url": "https://example.com/a", "fetched_at": "now",
        "distill_model": "model", "distilled_at": "now",
        "distill_depth": depth, "distill_sampled": sampled, "complete": True,
        "pipeline_version": "1.0",
        "content_chars": distill_input_chars,
        "distill_input_chars": distill_input_chars,
        "truncated_for_distill": False,
        "title_source": "ed_generated", "title_patched": False,
    }


def test_short_input_note_does_not_claim_head_tail_only(tmp_path):
    """短输入（没进 ed 的采样路径）不能说「仅覆盖首尾」。"""
    from air.pipeline import ED_SAMPLE_HEAD_TAIL_MIN_CHARS, archive_item

    path = archive_item(tmp_path, "01-youtube-short.md",
                        _metadata(ED_SAMPLE_HEAD_TAIL_MIN_CHARS), "body")
    text = path.read_text(encoding="utf-8")
    assert "采样模式" in text
    assert "仅覆盖首尾" not in text


def test_long_input_note_mentions_head_tail_only(tmp_path):
    """长输入（ed 会按块采样）必须提示可能只覆盖首尾。"""
    from air.pipeline import ED_SAMPLE_HEAD_TAIL_MIN_CHARS, archive_item

    path = archive_item(tmp_path, "01-youtube-long.md",
                        _metadata(ED_SAMPLE_HEAD_TAIL_MIN_CHARS + 1), "body")
    text = path.read_text(encoding="utf-8")
    assert "采样模式" in text
    assert "仅覆盖首尾" in text


def test_note_absent_when_not_sampled(tmp_path):
    """非采样模式不写这行提示（修复-2 的既有约定不变）。"""
    from air.pipeline import archive_item

    path = archive_item(tmp_path, "01-youtube-full.md",
                        _metadata(99999, sampled=False, depth="full"), "body")
    text = path.read_text(encoding="utf-8")
    assert "蒸馏深度" not in text


def test_note_appears_only_when_sampled_in_real_run(monkeypatch, tmp_path):
    """走真 run_pipeline：短输入无「仅覆盖首尾」，长输入有。"""
    from air import pipeline

    def run(text, run_id):
        def fake_distill(content, **kwargs):
            kwargs["on_title_patched"](False)
            return "# distilled body"

        monkeypatch.setattr(pipeline, "_distill", fake_distill)
        monkeypatch.setattr(pipeline, "_discover", lambda **kwargs: ([], {}, "chan"))
        monkeypatch.setattr(pipeline, "fetch_candidate", lambda item, **kwargs: {
            "text": text, "complete": True, "channel": "ytdlp_subtitle",
            "text_len": len(text)})
        monkeypatch.setattr(pipeline, "select_candidates",
                            lambda cands, query, top=1: ([_candidate()], {}))
        report = pipeline.run_pipeline(source="youtube", query="q",
                                       output_dir=tmp_path, run_id=run_id)
        return (tmp_path / report["archived"][0]).read_text(encoding="utf-8")

    short = run("x" * 100, "fix3-short")
    assert "采样模式" in short
    assert "仅覆盖首尾" not in short

    long = run("x" * 5000, "fix3-long")
    assert "仅覆盖首尾" in long


def _candidate():
    from air.models import Candidate

    return Candidate("youtube", "t", "https://example.com/a", "", "author",
                     "2026-11-29T00:00:00Z", {"view_count": 0}, "ok", "ytdlp_search",
                     "2026-11-29T00:00:00Z", "AI agents")


# ---------------------------------------------------------------- 第三条

def test_removed_source_map_symbol_is_gone_from_repo():
    """S4 删除的平台恒等映射表全仓归零（air/ 里不许加回来；排除 .venv）。"""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.py"],
        cwd=REPO_ROOT, capture_output=True, check=True,
    )
    paths = [p for p in listed.stdout.decode("utf-8", errors="replace").split("\0") if p]
    hits = []
    for rel in paths:
        file_path = REPO_ROOT / rel
        if not file_path.is_file():
            continue
        for lineno, line in enumerate(file_path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if REMOVED_SOURCE_MAP in line:
                hits.append(f"{rel}:{lineno}:{line}")
    assert hits == [], "\n".join(hits)
