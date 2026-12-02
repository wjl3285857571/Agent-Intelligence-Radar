"""仓库外配置：蒸馏模型 / 网关的解析顺序 + 仓库里不留本机特征（全离线）。

口径（2026-12-02 开源就绪定调）：
- 仓库里**没有内置默认模型**：``AIR_DISTILL_MODEL`` → ``$AIR_CONFIG`` 的
  ``[distill].model`` → 都没有就 ``NEED_CONFIG``；
- 网关 ``AIR_DISTILL_BASE_URL`` → ``[distill].base_url`` → 公开的
  ``https://api.openai.com/v1``，任何本机地址都不做默认；
- 钥匙只认 ``OPENAI_API_KEY``，不落盘、不进仓库。
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from air import config, pipeline

REPO = Path(__file__).resolve().parents[2]


def _unconfigured(monkeypatch, tmp_path):
    """清掉所有模型来源，并把配置文件指到一个不存在的路径。"""
    monkeypatch.delenv(config.DISTILL_MODEL_ENV, raising=False)
    monkeypatch.delenv(config.DISTILL_BASE_URL_ENV, raising=False)
    monkeypatch.setenv(config.CONFIG_PATH_ENV, str(tmp_path / "absent.toml"))


def _write_config(tmp_path, monkeypatch, body):
    path = tmp_path / "config.toml"
    path.write_text(body, encoding="utf-8")
    monkeypatch.setenv(config.CONFIG_PATH_ENV, str(path))
    return path


# ---------------------------------------------------------------- 解析顺序


def test_nothing_configured_raises_need_config_with_the_three_variables(monkeypatch, tmp_path):
    """什么都没配：抛 NEED_CONFIG，文案含三个变量名与 README 指引。"""
    _unconfigured(monkeypatch, tmp_path)

    with pytest.raises(config.NeedConfigError) as caught:
        config.resolve_distill_model()

    message = str(caught.value)
    assert caught.value.error_class == "NEED_CONFIG"
    for name in ("AIR_DISTILL_MODEL", "AIR_DISTILL_BASE_URL", "OPENAI_API_KEY"):
        assert name in message
    assert "README" in message
    assert "配置蒸馏" in message
    assert str(config.config_path()) in message
    # 不许退回到任何本机地址。
    assert "127.0.0.1" not in message
    assert "localhost" not in message


def test_only_the_environment_variables_are_used(monkeypatch, tmp_path):
    """只设环境变量：模型与网关都用它。"""
    monkeypatch.setenv(config.CONFIG_PATH_ENV, str(tmp_path / "absent.toml"))
    monkeypatch.setenv(config.DISTILL_MODEL_ENV, "vendor/env-model")
    monkeypatch.setenv(config.DISTILL_BASE_URL_ENV, "https://env.example/v1")

    assert config.resolve_distill_model() == "vendor/env-model"
    assert config.resolve_distill_base_url() == "https://env.example/v1"


def test_only_the_config_file_is_used(monkeypatch, tmp_path):
    """只写配置文件：模型与网关都从 [distill] 读。"""
    _unconfigured(monkeypatch, tmp_path)
    path = _write_config(tmp_path, monkeypatch,
                         '[distill]\nmodel = "vendor/file-model"\n'
                         'base_url = "https://file.example/v1"\n')

    assert config.resolve_distill_model() == "vendor/file-model"
    assert config.resolve_distill_base_url() == "https://file.example/v1"
    assert config.config_path() == path


def test_the_environment_beats_the_config_file(monkeypatch, tmp_path):
    """两者都有：环境变量优先（模型和网关都是）。"""
    _unconfigured(monkeypatch, tmp_path)
    _write_config(tmp_path, monkeypatch,
                  '[distill]\nmodel = "vendor/file-model"\n'
                  'base_url = "https://file.example/v1"\n')
    monkeypatch.setenv(config.DISTILL_MODEL_ENV, "vendor/env-model")
    monkeypatch.setenv(config.DISTILL_BASE_URL_ENV, "https://env.example/v1")

    assert config.resolve_distill_model() == "vendor/env-model"
    assert config.resolve_distill_base_url() == "https://env.example/v1"


def test_the_default_gateway_is_the_public_openai_endpoint(monkeypatch, tmp_path):
    """网关没配时用公开端点：不是任何本机地址。"""
    _unconfigured(monkeypatch, tmp_path)

    assert config.resolve_distill_base_url() == "https://api.openai.com/v1"
    assert pipeline.resolve_distill_base_url() == config.DEFAULT_DISTILL_BASE_URL


def test_the_default_config_path_lives_outside_the_repository(monkeypatch):
    """默认配置路径必须在仓库外：$AIR_CONFIG 未设时是 ~/.config/air/config.toml。"""
    monkeypatch.delenv(config.CONFIG_PATH_ENV, raising=False)

    path = config.config_path()
    assert path == Path("~/.config/air/config.toml").expanduser()
    assert not str(path).startswith(str(REPO))


def test_a_broken_config_file_is_reported_not_ignored(monkeypatch, tmp_path):
    _unconfigured(monkeypatch, tmp_path)
    path = _write_config(tmp_path, monkeypatch, "[distill\nmodel = \n")

    with pytest.raises(config.NeedConfigError) as caught:
        config.resolve_distill_model()

    assert str(path) in str(caught.value)


def test_a_non_string_model_is_reported(monkeypatch, tmp_path):
    _unconfigured(monkeypatch, tmp_path)
    _write_config(tmp_path, monkeypatch, "[distill]\nmodel = 3\n")

    with pytest.raises(config.NeedConfigError) as caught:
        config.resolve_distill_model()

    assert "[distill].model" in str(caught.value)


def test_the_cli_reports_need_config_instead_of_dialling_a_local_gateway(tmp_path):
    """干净环境（近 env -i）跑一次 CLI：报 NEED_CONFIG，不连任何本机网关。"""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path),
        config.CONFIG_PATH_ENV: str(tmp_path / "absent.toml"),
    }
    completed = subprocess.run(
        [sys.executable, "-m", "air", "pipeline", "--source", "youtube", "--query", "q"],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=120)

    assert completed.returncode == 1
    assert "NEED_CONFIG" in completed.stderr
    assert "AIR_DISTILL_MODEL" in completed.stderr
    assert "127.0.0.1" not in completed.stderr + completed.stdout


# ---------------------------------------------------------------- 仓库卫生

# 本机特征字面量：拼出来写，免得这个测试文件自己成为命中项。
FORBIDDEN_NEEDLES = ("127.0.0.1" + ":3425", "gemini" + "-web/")
SCANNED = ("air", "examples", "scripts", "README.md", "SKILL.md")
SUFFIXES = {".py", ".sh", ".md", ".toml", ".yaml", ".mjs"}


def _scanned_files():
    for entry in SCANNED:
        target = REPO / entry
        candidates = [target] if target.is_file() else sorted(target.rglob("*"))
        for path in candidates:
            if path.is_file() and path.suffix in SUFFIXES and "__pycache__" not in path.parts:
                yield path


def test_code_and_docs_carry_no_machine_specific_route():
    """代码与文档里 grep 不到本机网关和本机模型 id（开发期记录不在扫描范围）。"""
    offenders = []
    for path in _scanned_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for needle in FORBIDDEN_NEEDLES:
            if needle in text:
                offenders.append(f"{path.relative_to(REPO)}: {needle}")
    assert offenders == []


def test_the_example_template_has_only_placeholders():
    """.example 模板只放公开占位，不含真实 key、不含我们的网关。"""
    text = (REPO / "examples" / "config.toml.example").read_text(encoding="utf-8")
    for needle in FORBIDDEN_NEEDLES + ("sk-", "Bearer "):
        assert needle not in text
    assert "https://api.openai.com/v1" in text
