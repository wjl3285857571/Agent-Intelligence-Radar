"""v0.4.1 第 2 项：everything_distill.ingest.video 工具解析（PATH 优先 + sys.executable 同目录）。"""

import os
import shutil
import subprocess
import sys

from everything_distill.ingest import video


def test_tool_resolves_sibling_beside_sys_executable_when_not_in_path(monkeypatch, tmp_path):
    fake_py = tmp_path / "python"
    fake_py.write_text("", encoding="utf-8")
    fake_ytdlp = tmp_path / "yt-dlp"
    fake_ytdlp.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_ffmpeg = tmp_path / "ffmpeg"
    fake_ffmpeg.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(sys, "executable", str(fake_py))

    assert video._tool("yt-dlp") == str(fake_ytdlp)
    assert video._tool("ffmpeg") == str(fake_ffmpeg)
    assert video._tool("nonexistent-tool") is None


def test_ytdlp_and_ffmpeg_subprocess_calls_use_resolved_absolute_paths(monkeypatch, tmp_path):
    fake_py = tmp_path / "python"
    fake_py.write_text("", encoding="utf-8")
    fake_ytdlp = tmp_path / "yt-dlp"
    fake_ytdlp.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_ffmpeg = tmp_path / "ffmpeg"
    fake_ffmpeg.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(sys, "executable", str(fake_py))

    seen_cmds = []

    class _FakeCompleted:
        def __init__(self, stdout="", returncode=0):
            self.stdout = stdout
            self.stderr = ""
            self.returncode = returncode

    def fake_run(cmd, **kwargs):
        seen_cmds.append(list(cmd))
        if "--version" in cmd:
            return _FakeCompleted(stdout="2026.12.12\n")
        if "--list-subs" in cmd:
            return _FakeCompleted(stdout="Available subtitles for x:\nzh vtt\n")
        if "-x" in cmd:
            # 模拟写出 mp3 文件
            out_idx = cmd.index("-o") + 1
            out_dir = os.path.dirname(cmd[out_idx])
            with open(os.path.join(out_dir, "a.mp3"), "wb") as fh:
                fh.write(b"fake")
            return _FakeCompleted()
        return _FakeCompleted()

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert video.ytdlp_version() == "2026.12.12"
    sub = video.list_subtitles("https://www.bilibili.com/video/BV1xx411c7mD")
    assert sub["ok"] is True
    dl = video.download_audio("https://www.bilibili.com/video/BV1xx411c7mD", str(tmp_path))
    assert dl["ok"] is True

    assert len(seen_cmds) == 3
    for cmd in seen_cmds:
        assert cmd[0] == str(fake_ytdlp)
    assert "--ffmpeg-location" in seen_cmds[2]
    loc_idx = seen_cmds[2].index("--ffmpeg-location") + 1
    assert seen_cmds[2][loc_idx] == str(tmp_path)
