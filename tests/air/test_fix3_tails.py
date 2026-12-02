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
    """S4 删除的平台恒等映射表全仓归零（air/ 里不许加回来）。"""
    hits = subprocess.run(
        ["grep", "-rn", REMOVED_SOURCE_MAP, "--include=*.py", "."],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert hits.stdout.strip() == "", hits.stdout


def test_phase2_script_source_has_no_stale_import():
    """静态检查：脚本不再 import 那张已删除的映射表。"""
    source = (REPO_ROOT / "runs" / "air-20261130-topicA" / "phase2.py").read_text(
        encoding="utf-8")
    assert REMOVED_SOURCE_MAP not in source
    assert "candidate.platform" in source


def test_phase2_script_imports_and_runs(tmp_path):
    """phase2.py 能跑：不再 ImportError，且能产出归档与 manifest。

    用仓库里的 discovery/*.json 作输入，把 fetch_candidate / _distill 换成
    桩函数（不联网、不调模型），跑完检查归档与 manifest 都落地。
    """
    run_dir = REPO_ROOT / "runs" / "air-20261130-topicA"
    work = tmp_path / "run"
    work.mkdir()
    target = work / "discovery"
    target.mkdir()
    for item in (run_dir / "discovery").iterdir():
        (target / item.name).write_text(item.read_text(encoding="utf-8"),
                                        encoding="utf-8")
    script = work / "phase2.py"
    script.write_text((run_dir / "phase2.py").read_text(encoding="utf-8"),
                      encoding="utf-8")

    # 桩掉两个外部依赖：抓取与蒸馏都不发生，只验证脚本自身的装配逻辑。
    stub = work / "stub.py"
    stub.write_text(
        "import runpy, sys\n"
        "sys.path.insert(0, %r)\n"
        "import air.pipeline as pipeline\n"
        "def fake_fetch(candidate, **kwargs):\n"
        "    return {'text': 'body text', 'complete': True,\n"
        "            'channel': 'ytdlp_subtitle', 'text_len': 9}\n"
        "def fake_distill(text, **kwargs):\n"
        "    kwargs['on_title_patched'](False)\n"
        "    return '# distilled body'\n"
        "pipeline.fetch_candidate = fake_fetch\n"
        "pipeline._distill = fake_distill\n"
        "runpy.run_path(%r, run_name='__main__')\n" % (str(REPO_ROOT), str(script)),
        encoding="utf-8")

    result = subprocess.run([sys.executable, str(stub)], cwd=REPO_ROOT,
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert "ImportError" not in result.stderr

    manifest = work / "manifest.json"
    assert manifest.exists()
    report = json.loads(manifest.read_text(encoding="utf-8"))
    assert report["archived"], report
    archive = work / report["archived"][0]
    assert archive.exists()
    body = archive.read_text(encoding="utf-8")
    assert "distill_depth: quick" in body
    assert "distill_sampled: true" in body
