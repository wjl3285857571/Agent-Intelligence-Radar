"""Tests for host-first zero-config prepare mode and unified [credentials]."""

import json
import sys
from pathlib import Path

from air import __main__ as air_main
from air.config import need_credential_reason, resolve_credential
from air.distill import prepare_distill
from air.doctor import doctor
from air.health import HealthStore
from everything_distill.config import get_all_env, get_env


def test_prepare_distill_works_with_zero_keys_and_no_config(monkeypatch, tmp_path):
    """宿主模式（--prepare）在完全没有模型配置和任何 API key 时不报 NEED_CONFIG。"""
    for var in ("AIR_DISTILL_MODEL", "AIR_DISTILL_BASE_URL", "OPENAI_API_KEY",
                "SUPADATA_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing-config.toml"))

    doc = tmp_path / "note.md"
    doc.write_text("# 标题\n\n第一段正文内容。\n\n第二段正文内容。\n", encoding="utf-8")
    out_dir = tmp_path / "out"

    report = prepare_distill(str(doc), insights=True, depth="standard",
                             output_dir=str(out_dir), run_id="test-host-run")
    assert report["mode"] == "host_prepare"
    assert report["provenance"]["distill_model"] == "host"
    assert Path(report["source_file"]).is_file()
    assert len(report["chunks"]) == 1
    assert Path(report["chunks"][0]).is_file()
    assert "brief_system.md" in report["templates"]
    assert "stage1_system.md" in report["templates"]
    assert all(Path(p).is_file() for p in report["templates"].values())
    assert report["expected_outputs"]["distill"].endswith("-蒸馏版.md")
    assert report["expected_outputs"]["insights"].endswith("-洞察版.md")

    manifest = json.loads(Path(report["manifest"]).read_text(encoding="utf-8"))
    assert manifest["mode"] == "host_prepare"
    assert manifest["provenance"]["content_chars"] > 0


def test_distill_cli_prepare_exits_zero_without_model_config(monkeypatch, tmp_path, capsys):
    for var in ("AIR_DISTILL_MODEL", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))

    doc = tmp_path / "article.txt"
    doc.write_text("一段给宿主模型蒸馏的短文。", encoding="utf-8")
    out_dir = tmp_path / "cli-out"

    monkeypatch.setattr(sys, "argv", [
        "air", "distill", str(doc), "--prepare", "--output-dir", str(out_dir), "--json",
    ])
    air_main.main()
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "host_prepare"
    assert Path(payload["manifest"]).is_file()


def test_unified_credentials_read_from_air_config_toml(monkeypatch, tmp_path):
    """Groq 与 Supadata 凭据统一从 $AIR_CONFIG 的 [credentials] 段读取。"""
    for var in ("SUPADATA_API_KEY", "GROQ_API_KEY", "ED_ENV_FILE"):
        monkeypatch.delenv(var, raising=False)
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[credentials]\n'
        'supadata_api_key = "sd_test_placeholder"\n'
        'groq_api_key = "gsk_test_placeholder"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_CONFIG", str(cfg))

    assert resolve_credential("SUPADATA_API_KEY") == "sd_test_placeholder"
    assert resolve_credential("GROQ_API_KEY") == "gsk_test_placeholder"
    assert get_env("SUPADATA_API_KEY") == "sd_test_placeholder"
    assert get_env("GROQ_API_KEY") == "gsk_test_placeholder"
    assert "gsk_test_placeholder" in get_all_env("GROQ_API_KEY")

    # 两条通道已挂真探针：凭据在场时 doctor 会真跑探针（这里把上游换掉），
    # 不再落回 no_probe。
    from air import adapters

    monkeypatch.setattr(adapters, "PROBES", {
        "supadata_transcript": lambda timeout, channel: (True, "supadata ok"),
        "groq_models": lambda timeout, channel: (True, "groq ok"),
    })
    rows = doctor(action="transcribe_video", health=HealthStore(tmp_path / "health.json"))
    by_id = {row["channel_id"]: row for row in rows}
    assert by_id["supadata_transcript"]["status"] == "ok"
    assert by_id["groq_asr"]["status"] == "ok"


def test_missing_unified_credentials_report_need_credential_single_entry(monkeypatch, tmp_path):
    for var in ("SUPADATA_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    cfg = tmp_path / "missing.toml"
    monkeypatch.setenv("AIR_CONFIG", str(cfg))

    health = HealthStore(tmp_path / "health.json")
    by_id = {name: doctor(action="transcribe_video", channel=name, health=health)[0]
             for name in ("supadata_transcript", "groq_asr")}
    assert by_id["supadata_transcript"]["error_class"] == "NEED_CREDENTIAL"
    assert str(cfg) in by_id["supadata_transcript"]["detail"]
    assert by_id["groq_asr"]["error_class"] == "NEED_CREDENTIAL"
    assert "NEED_CREDENTIAL" in need_credential_reason("GROQ_API_KEY")
    assert str(cfg) in need_credential_reason("GROQ_API_KEY")
