"""模型与网关口径（D6）+ 可选凭据（D8 余部）。

D6 现在的口径是「仓库里没有内置默认模型」：模型只从 ``AIR_DISTILL_MODEL`` 或
仓库外配置文件（``$AIR_CONFIG`` 的 ``[distill].model``）来，都没有就报
``NEED_CONFIG``。默认网关是公开的 OpenAI 兼容端点，任何本机地址都不做默认。

离线：ed 子进程被换掉，不触网；凭据用内存后端。
"""

import pytest

from air import config, pipeline
from air.credentials import MemoryBackend
from air.errors import ErrorClass
from air.health import HealthStore
from air.registry import AllChannelsFailed, RegistryError, load_registry, run_chain


# ---------------------------------------------------------------- D6 网关与模型


def _fake_ed(monkeypatch, output="# input.md\n\nbody"):
    """Replace the ed subprocess; return the dict the call recorded into."""
    seen = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        seen["env"] = kwargs.get("env") or {}
        from pathlib import Path
        Path(command[command.index("--out") + 1]).write_text(output, encoding="utf-8")

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    return seen


def test_the_repository_ships_no_default_model_or_local_gateway():
    """仓库公开开源：不许有内置模型 id，也不许默认指向本机地址。"""
    assert not hasattr(pipeline, "DEFAULT_DISTILL_MODEL")
    assert pipeline.DEFAULT_DISTILL_BASE_URL == "https://api.openai.com/v1"
    assert "127.0.0.1" not in pipeline.DEFAULT_DISTILL_BASE_URL
    assert "localhost" not in pipeline.DEFAULT_DISTILL_BASE_URL


def test_the_loopback_gateway_needs_no_api_key(monkeypatch, tmp_path):
    """环回网关匿名可用：没有 OPENAI_API_KEY 也能跑，哨兵走专用变量名。"""
    monkeypatch.setenv(pipeline.DISTILL_MODEL_ENV, "vendor/local-model")
    monkeypatch.setenv(pipeline.DISTILL_BASE_URL_ENV, "http://127.0.0.1:9999/v1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv(pipeline.LOCAL_GATEWAY_KEY_ENV, raising=False)
    seen = _fake_ed(monkeypatch)

    pipeline._distill("正文", run_dir=tmp_path, run_id="run", title="标题")

    command = seen["command"]
    key_env = command[command.index("--api-key-env") + 1]
    assert key_env == pipeline.LOCAL_GATEWAY_KEY_ENV
    assert seen["env"][key_env] == pipeline.LOCAL_GATEWAY_KEY
    # 哨兵不是凭据：不写进 OPENAI_API_KEY，避免被下游误当成真 key。
    assert "OPENAI_API_KEY" not in seen["env"]
    assert command[command.index("--model") + 1] == "vendor/local-model"


def test_a_remote_gateway_still_requires_a_key(monkeypatch, tmp_path):
    """非环回网关缺 OPENAI_API_KEY 时如实 NEED_CREDENTIAL，不静默兜底。"""
    monkeypatch.setenv(pipeline.DISTILL_BASE_URL_ENV, "https://gw.example/v1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(pipeline.PipelineError) as caught:
        pipeline._distill("正文", run_dir=tmp_path, run_id="run", title="标题")

    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert "OPENAI_API_KEY" in str(caught.value)


def test_the_gateway_is_overridable_through_the_environment(monkeypatch):
    monkeypatch.setenv(pipeline.DISTILL_BASE_URL_ENV, "http://127.0.0.1:9999/v1")
    assert pipeline.resolve_distill_base_url() == "http://127.0.0.1:9999/v1"

    monkeypatch.setenv(pipeline.DISTILL_BASE_URL_ENV, "   ")
    assert pipeline.resolve_distill_base_url() == config.DEFAULT_DISTILL_BASE_URL


def test_openai_base_url_never_redirects_the_pipeline(monkeypatch, tmp_path):
    """AIR 不读 OPENAI_BASE_URL：给别的工具设的值不许把蒸馏改道。"""
    monkeypatch.delenv(pipeline.DISTILL_BASE_URL_ENV, raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://someone-elses-gateway.example/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
    seen = _fake_ed(monkeypatch)

    pipeline._distill("正文", run_dir=tmp_path, run_id="run", title="标题")

    command = seen["command"]
    assert command[command.index("--base-url") + 1] == config.DEFAULT_DISTILL_BASE_URL
    assert "someone-elses-gateway" not in " ".join(command)


def test_the_resolved_gateway_and_model_are_what_ed_receives(monkeypatch, tmp_path):
    monkeypatch.setenv(pipeline.DISTILL_BASE_URL_ENV, "https://gw.example/v1")
    monkeypatch.setenv(pipeline.DISTILL_MODEL_ENV, "vendor/model-x")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
    seen = _fake_ed(monkeypatch)

    pipeline._distill("正文", run_dir=tmp_path, run_id="run", title="标题")

    command = seen["command"]
    assert command[command.index("--base-url") + 1] == "https://gw.example/v1"
    assert command[command.index("--model") + 1] == "vendor/model-x"


def test_an_explicit_base_url_argument_wins_over_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(pipeline.DISTILL_BASE_URL_ENV, "https://env.example/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
    seen = _fake_ed(monkeypatch)

    pipeline._distill("正文", run_dir=tmp_path, run_id="run", title="标题",
                      base_url="https://explicit.example/v1")

    assert seen["command"][seen["command"].index("--base-url") + 1] == "https://explicit.example/v1"


# ---------------------------------------------------------------- D8 optional_needs


def _registry(tmp_path, channel):
    path = tmp_path / "registry.yaml"
    path.write_text(
        "version: 1\n"
        "defaults:\n"
        "  failure_window_hours: 24\n"
        "  max_consecutive_failures: 2\n"
        "  cooldown_hours: 6\n"
        "actions:\n"
        "  a:\n"
        "    platform: github\n"
        "    kind: search\n"
        "    channels:\n"
        f"      - {channel}\n",
        encoding="utf-8")
    return path


def _credential():
    return {"label": "fake",
            "cookies": {"auth" + "_token": "FAKE-TOKEN-123456", "ct" + "0": "FAKE-CSRF-123456"},
            "captured_at": "2026-11-30T00:00:00+00:00"}


def test_a_channel_can_declare_an_optional_credential(tmp_path):
    path = _registry(tmp_path, "{id: c, probe: none, optional_needs: air.cred.x.fake}")
    registry = load_registry(path)
    assert registry["actions"]["a"]["channels"][0]["optional_needs"] == "air.cred.x.fake"


def test_a_non_string_optional_need_is_a_schema_error(tmp_path):
    path = _registry(tmp_path, "{id: c, probe: none, optional_needs: [1, 2]}")
    with pytest.raises(RegistryError, match="optional_needs must be a string"):
        load_registry(path)


def test_an_absent_optional_credential_still_runs_the_channel(monkeypatch, tmp_path):
    monkeypatch.setenv("AIR_REGISTRY_PATH", str(_registry(
        tmp_path, "{id: c, probe: none, optional_needs: air.cred.x.fake}")))
    monkeypatch.setattr("air.registry.get_credential_store", lambda: MemoryBackend())
    seen = {}

    outcome = run_chain("a", {"c": lambda params: seen.setdefault("params", params) or "ok"},
                        health=HealthStore(tmp_path / "h.json"))

    assert outcome.value == "ok"
    assert "credential" not in seen["params"]


def test_a_present_optional_credential_is_injected(monkeypatch, tmp_path):
    store = MemoryBackend()
    store.put("x", _credential())
    monkeypatch.setenv("AIR_REGISTRY_PATH", str(_registry(
        tmp_path, "{id: c, probe: none, optional_needs: air.cred.x.fake}")))
    monkeypatch.setattr("air.registry.get_credential_store", lambda: store)
    seen = {}

    run_chain("a", {"c": lambda params: seen.setdefault("params", params) or "ok"},
              health=HealthStore(tmp_path / "h.json"))

    assert seen["params"]["credential"]["label"] == "fake"


def test_a_required_credential_still_fails_closed(monkeypatch, tmp_path):
    """needs 与 optional_needs 的区别：缺必需凭据仍然 NEED_CREDENTIAL。"""
    monkeypatch.setenv("AIR_REGISTRY_PATH", str(_registry(
        tmp_path, "{id: c, probe: none, needs: air.cred.x.fake}")))
    monkeypatch.setattr("air.registry.get_credential_store", lambda: MemoryBackend())

    with pytest.raises(AllChannelsFailed) as caught:
        run_chain("a", {"c": lambda params: "unused"}, health=HealthStore(tmp_path / "h.json"))

    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_github_declares_the_pat_as_optional():
    channel = load_registry()["actions"]["search_github"]["channels"][0]
    assert channel["optional_needs"] == "GITHUB_TOKEN"
    assert "needs" not in channel
