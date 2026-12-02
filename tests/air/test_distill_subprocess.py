"""蒸馏子进程（C4）：有限超时 + stderr 尾部脱敏进 detail。

全部离线：``subprocess.run`` 被换掉，不启动 ed，不触网。
"""

import subprocess

import pytest

from air import pipeline
from air.errors import classify


class _FakeRun:
    """Records the call and raises the prepared exception."""

    def __init__(self, exception):
        self.exception = exception
        self.command = None
        self.kwargs: dict = {}

    def __call__(self, command, **kwargs):
        self.command = command
        self.kwargs = kwargs
        raise self.exception


def _fake_run(exception):
    return _FakeRun(exception)


def _prepare(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")


def test_timeout_is_bounded_and_reported_as_timeout(monkeypatch, tmp_path):
    _prepare(monkeypatch)
    fake = _fake_run(subprocess.TimeoutExpired(cmd=["everything_distill"], timeout=600))
    monkeypatch.setattr(pipeline.subprocess, "run", fake)

    with pytest.raises(pipeline.PipelineError) as caught:
        pipeline._distill("正文", run_dir=tmp_path, run_id="run", title="标题")

    error = caught.value
    assert error.error_class == "TIMEOUT"
    assert "600" in str(error)
    assert fake.kwargs["timeout"] == 600


def test_timeout_is_configurable_through_the_environment(monkeypatch, tmp_path):
    _prepare(monkeypatch)
    monkeypatch.setenv("AIR_DISTILL_TIMEOUT_S", "42")
    fake = _fake_run(subprocess.TimeoutExpired(cmd=["everything_distill"], timeout=42))
    monkeypatch.setattr(pipeline.subprocess, "run", fake)

    with pytest.raises(pipeline.PipelineError) as caught:
        pipeline._distill("正文", run_dir=tmp_path, run_id="run", title="标题")

    assert caught.value.error_class == "TIMEOUT"
    assert "42" in str(caught.value)
    assert fake.kwargs["timeout"] == 42


@pytest.mark.parametrize("raw", ["", "not-a-number", "0", "-5"])
def test_illegal_timeout_values_fall_back_to_the_default(monkeypatch, raw):
    monkeypatch.setenv("AIR_DISTILL_TIMEOUT_S", raw)
    assert pipeline.resolve_distill_timeout() == pipeline.DEFAULT_DISTILL_TIMEOUT_S


def test_failure_detail_carries_the_redacted_stderr_tail(monkeypatch, tmp_path):
    _prepare(monkeypatch)
    stderr = "\n".join(
        [f"noise line {index}" for index in range(50)]
        + ["HTTP 402 insufficient_balance: account is empty"]
    )
    fake = _fake_run(subprocess.CalledProcessError(3, ["everything_distill"], output="", stderr=stderr))
    monkeypatch.setattr(pipeline.subprocess, "run", fake)

    with pytest.raises(pipeline.PipelineError) as caught:
        pipeline._distill("正文", run_dir=tmp_path, run_id="run", title="标题")

    error = caught.value
    detail = str(error)
    assert error.error_class == "UPSTREAM_BROKEN"
    assert "HTTP 402 insufficient_balance" in detail
    # 只取尾部有限行：最早的 noise line 0 不该出现。
    assert "noise line 0" not in detail
    assert len(detail) <= pipeline.DISTILL_STDERR_TAIL_CHARS + 80


def test_failure_detail_masks_credentials_echoed_by_the_subprocess(monkeypatch, tmp_path):
    _prepare(monkeypatch)
    fake = _fail_with(
        "request failed: Authorization: Bearer sk-live-abcdef1234567890 "
        "api_key=sk-live-abcdef1234567890"
    )
    monkeypatch.setattr(pipeline.subprocess, "run", fake)

    with pytest.raises(pipeline.PipelineError) as caught:
        pipeline._distill("正文", run_dir=tmp_path, run_id="run", title="标题")

    detail = str(caught.value)
    assert "sk-live-abcdef1234567890" not in detail
    assert "Authorization: ***" in detail


def test_the_error_class_maps_back_to_upstream_broken(monkeypatch, tmp_path):
    _prepare(monkeypatch)
    monkeypatch.setattr(pipeline.subprocess, "run",
                        _fail_with("connection reset by peer"))
    with pytest.raises(pipeline.PipelineError) as caught:
        pipeline._distill("正文", run_dir=tmp_path, run_id="run", title="标题")
    assert classify(caught.value).error_class.value == "UPSTREAM_BROKEN"


def _fail_with(stderr):
    def fake(command, **kwargs):
        raise subprocess.CalledProcessError(1, ["everything_distill"], output="", stderr=stderr)

    return fake
