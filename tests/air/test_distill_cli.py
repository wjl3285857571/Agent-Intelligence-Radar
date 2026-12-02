"""``air distill`` 的离线契约：蒸馏版 + 洞察版两个产物，pipeline 别名仍可跑。

全部离线：ed 子进程被假实现换掉（只写 ``--out`` 指向的文件），不启动 ed、不触网。
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from air import pipeline
from air.models import Candidate

ED_INSIGHTS_BODY = (
    "# 记忆系统\n\n"
    "## 三、内容本身\n\n"
    "### 关键洞察\n\n"
    "- 向量库只是记忆系统的一层 [#1](#ed-1)\n\n"
    "## 依据\n\n"
    "<a id=\"ed-1\"></a>### [1] 第 1 块 · 位置：第 1 块 · 引文「记忆系统的第一层是检索」\n"
)


def _install_fake_ed(monkeypatch, *, with_insights=True, commands=None):
    """假 ed：写 ``--out`` 的蒸馏版；``--deep`` 时再写洞察版。"""
    commands = commands if commands is not None else []

    def fake_run(command, **kwargs):
        commands.append(command)
        out = Path(command[command.index("--out") + 1])
        out.write_text("# input.md\n\n蒸馏正文：先讲检索层，再讲写入层。\n", encoding="utf-8")
        if "--deep" in command and with_insights:
            out.with_name(f"{out.stem}-洞察版.md").write_text(ED_INSIGHTS_BODY,
                                                              encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
    return commands


def _book(tmp_path, text=None, name="记忆系统笔记.md"):
    path = tmp_path / name
    path.write_text(text or "记忆系统的第一层是检索。\n\n第二层是写入与遗忘。\n",
                    encoding="utf-8")
    return path


# ---------------------------------------------------------------- 本地文件

def test_a_local_file_becomes_one_distill_artifact(monkeypatch, tmp_path):
    from air import distill

    commands = _install_fake_ed(monkeypatch, with_insights=False)
    target = _book(tmp_path)

    report = distill.run_distill(str(target), output_dir=tmp_path / "run")

    artifact = Path(report["artifacts"]["distill"])
    assert artifact.exists() and artifact.name == "记忆系统笔记-蒸馏版.md"
    assert "洞见" not in artifact.name
    assert "insights" not in report["artifacts"]
    text = artifact.read_text(encoding="utf-8")
    assert text.startswith("---\n") and "source: distill" in text
    assert "蒸馏正文：先讲检索层" in text
    front = text.split("---", 2)[1]
    assert "fetch_channel: ed_ingest" in front and "distill_depth: standard" in front
    # standard 深度不走 ed 的 fast 采样
    assert "--fast" not in commands[0]
    assert len(commands) == 1
    assert Path(report["manifest"]).exists()


def test_quick_depth_uses_the_fast_path(monkeypatch, tmp_path):
    from air import distill

    commands = _install_fake_ed(monkeypatch, with_insights=False)
    distill.run_distill(str(_book(tmp_path)), depth="quick", output_dir=tmp_path / "run")

    assert "--fast" in commands[0]
    assert commands[0][commands[0].index("--depth") + 1] == "quick"


def test_an_unknown_depth_is_rejected(monkeypatch, tmp_path):
    from air import distill

    _install_fake_ed(monkeypatch, with_insights=False)
    with pytest.raises(ValueError, match="unsupported depth"):
        distill.run_distill(str(_book(tmp_path)), depth="turbo", output_dir=tmp_path)


def test_a_missing_file_is_an_input_error(monkeypatch, tmp_path):
    from air import distill

    _install_fake_ed(monkeypatch, with_insights=False)
    with pytest.raises(ValueError, match="file not found"):
        distill.run_distill(str(tmp_path / "nope.md"), output_dir=tmp_path / "run")


# ---------------------------------------------------------------- 洞察版

def test_insights_produce_a_second_artifact_with_evidence(monkeypatch, tmp_path):
    from air import distill

    commands = _install_fake_ed(monkeypatch)
    report = distill.run_distill(str(_book(tmp_path)), insights=True,
                                 output_dir=tmp_path / "run")

    distilled = Path(report["artifacts"]["distill"])
    insights = Path(report["artifacts"]["insights"])
    assert distilled.name == "记忆系统笔记-蒸馏版.md"
    assert insights.name == "记忆系统笔记-洞察版.md"
    assert distilled.exists() and insights.exists()
    insights_text = insights.read_text(encoding="utf-8")
    # 洞察版要挂原文依据 / 位置 / 编号
    assert "## 依据" in insights_text
    assert "位置：第 1 块" in insights_text
    assert "[#1]" in insights_text
    # 两次 ed 子进程：蒸馏版 + 洞察版；洞察那次带 --deep
    assert len(commands) == 2
    assert sum("--deep" in command for command in commands) == 1
    assert report["counters"]["ed_subprocesses"] == 2


def test_a_missing_insights_artifact_is_not_reported_as_success(monkeypatch, tmp_path):
    from air import distill

    _install_fake_ed(monkeypatch, with_insights=False)  # 只写蒸馏版
    with pytest.raises(pipeline.PipelineError) as caught:
        distill.run_distill(str(_book(tmp_path)), insights=True, output_dir=tmp_path / "run")

    assert caught.value.error_class == "EMPTY_RESULT"
    assert "insights_missing" in str(caught.value)


# ---------------------------------------------------------------- 链接

def test_url_platforms_pick_the_right_fetch_channel():
    from air.distill import platform_for_url

    assert platform_for_url("https://x.com/user/status/1") == "x"
    assert platform_for_url("https://twitter.com/user/status/1") == "x"
    assert platform_for_url("https://www.zhihu.com/question/1") == "zhihu"
    assert platform_for_url("https://www.xiaoyuzhoufm.com/episode/abc") == "xiaoyuzhou"
    assert platform_for_url("https://example.com/blog/post") == "web"


def test_a_url_target_goes_through_the_fetch_surface(monkeypatch, tmp_path):
    from air import distill

    _install_fake_ed(monkeypatch, with_insights=False)
    seen = {}

    def fake_fetch(candidate, **kwargs):
        seen["platform"] = candidate.platform
        seen["url"] = candidate.url
        return {"text": "网页正文：记忆系统的三层结构。", "complete": True,
                "channel": "generic_http", "title": "记忆系统的三层结构"}

    monkeypatch.setattr(distill, "fetch_candidate", fake_fetch)
    report = distill.run_distill("https://example.com/blog/post", output_dir=tmp_path / "run")

    assert seen == {"platform": "web", "url": "https://example.com/blog/post"}
    assert Path(report["artifacts"]["distill"]).name == "记忆系统的三层结构-蒸馏版.md"
    assert report["provenance"]["fetch_channel"] == "generic_http"
    assert report["kind"] == "url"


# ---------------------------------------------------------------- CLI

def test_cli_distill_prints_both_paths(monkeypatch, tmp_path, capsys):
    from air import __main__ as air_main

    _install_fake_ed(monkeypatch)
    target = _book(tmp_path)
    monkeypatch.setattr(sys, "argv", ["air", "distill", str(target), "--insights",
                                      "--output-dir", str(tmp_path / "run")])

    air_main.main()
    out = capsys.readouterr().out
    assert "蒸馏版：" in out and "洞察版：" in out
    assert (tmp_path / "run" / "记忆系统笔记-蒸馏版.md").exists()
    assert (tmp_path / "run" / "记忆系统笔记-洞察版.md").exists()


def test_cli_distill_json_reports_the_artifacts(monkeypatch, tmp_path, capsys):
    from air import __main__ as air_main

    _install_fake_ed(monkeypatch, with_insights=False)
    monkeypatch.setattr(sys, "argv", ["air", "distill", str(_book(tmp_path)), "--json",
                                      "--output-dir", str(tmp_path / "run")])

    air_main.main()
    payload = json.loads(capsys.readouterr().out)
    assert payload["artifacts"]["distill"].endswith("-蒸馏版.md")
    assert payload["depth"] == "standard"


def test_cli_distill_without_a_model_reports_need_config(monkeypatch, tmp_path, capsys):
    from air import __main__ as air_main

    _install_fake_ed(monkeypatch, with_insights=False)
    monkeypatch.delenv("AIR_DISTILL_MODEL", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "absent.toml"))
    monkeypatch.setattr(sys, "argv", ["air", "distill", str(_book(tmp_path)),
                                      "--output-dir", str(tmp_path / "run")])

    with pytest.raises(SystemExit) as caught:
        air_main.main()
    assert caught.value.code == 1
    assert "NEED_CONFIG" in capsys.readouterr().err


# ---------------------------------------------------------------- pipeline 别名

def test_the_pipeline_alias_still_runs(monkeypatch, tmp_path, capsys):
    """``air pipeline`` 保留原行为，只多一行改写提示（冒烟级）。"""
    from air import __main__ as air_main

    candidate = Candidate("rss", "记忆系统", "https://example.com/a", "https://example.com/a",
                          "作者", None, None, "ok", "rss_http", "now", "记忆系统")
    monkeypatch.setattr(pipeline, "_discover", lambda **kwargs: ([candidate], {}, "rss_http"))
    monkeypatch.setattr(pipeline, "fetch_candidate", lambda item, **kwargs: {
        "text": "记忆系统正文", "complete": True, "channel": "generic_http",
        "fetched_at": "now", "text_len": 6})
    monkeypatch.setattr(pipeline, "_distill", lambda *args, **kwargs: "# 记忆系统\n\n蒸馏正文")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
    monkeypatch.setattr(sys, "argv", ["air", "pipeline", "--source", "rss",
                                      "--query", "记忆系统",
                                      "--output-dir", str(tmp_path / "run")])

    air_main.main()
    captured = capsys.readouterr()
    assert "air pipeline 已按产品形态拆成三处" in captured.err
    assert "archived=1" in captured.out
    assert (tmp_path / "run" / "manifest.json").exists()


def test_the_pipeline_deprecation_note_names_the_three_new_forms():
    from air.distill import DEPRECATED_PIPELINE_NOTE

    assert "air search" in DEPRECATED_PIPELINE_NOTE
    assert "air distill" in DEPRECATED_PIPELINE_NOTE
    assert "--insights" in DEPRECATED_PIPELINE_NOTE
