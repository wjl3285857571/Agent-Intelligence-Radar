"""v0.4.0 C 节：doctor 校验配置的蒸馏/归纳模型在网关上真实存在。"""

import io
import json
import urllib.error

import pytest

from air import adapters
from air.doctor import doctor
from air.health import HealthStore


class _FakeResponse:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_doctor_distill_model_host_mode_unconfigured_is_ok(monkeypatch, tmp_path):
    monkeypatch.delenv("AIR_DISTILL_MODEL", raising=False)
    monkeypatch.delenv("AIR_DISTILL_BASE_URL", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))

    rows = doctor(action="check_distill_model", health=HealthStore(tmp_path / "health.json"))
    assert len(rows) == 1
    assert rows[0]["status"] == "ok"
    assert "host mode" in rows[0]["detail"]


def test_doctor_distill_model_exists_on_loopback_gateway(monkeypatch, tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[distill]\nmodel = "gpt-4o-mini"\nbase_url = "http://127.0.0.1:4000/v1"\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("AIR_DISTILL_MODEL", raising=False)
    monkeypatch.delenv("AIR_DISTILL_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(cfg))

    seen = {}

    def fake_urlopen(req, timeout=10):
        seen["url"] = req.full_url
        return _FakeResponse({"data": [{"id": "gpt-4o-mini"}, {"id": "claude-sonnet"}]})

    monkeypatch.setattr(adapters.urllib.request, "urlopen", fake_urlopen)
    rows = doctor(action="check_distill_model", health=HealthStore(tmp_path / "health.json"))

    assert seen["url"] == "http://127.0.0.1:4000/v1/models"
    assert rows[0]["status"] == "ok"
    assert "gpt-4o-mini" in rows[0]["detail"]


def test_doctor_distill_model_missing_on_gateway_reports_need_config(monkeypatch, tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[distill]\nmodel = "nonexistent-model-xyz"\nbase_url = "http://127.0.0.1:4000/v1"\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("AIR_DISTILL_MODEL", raising=False)
    monkeypatch.delenv("AIR_DISTILL_BASE_URL", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(cfg))

    def fake_urlopen(req, timeout=10):
        return _FakeResponse({"data": [{"id": "gpt-4o-mini"}, {"id": "gemini-2.5-flash"}]})

    monkeypatch.setattr(adapters.urllib.request, "urlopen", fake_urlopen)
    health = HealthStore(tmp_path / "health.json")
    rows = doctor(action="check_distill_model", health=health)

    assert rows[0]["status"] == "failed"
    assert rows[0]["error_class"] == "NEED_CONFIG"
    assert str(cfg) in rows[0]["detail"]
    assert "nonexistent-model-xyz" in rows[0]["detail"]
    # NEED_CONFIG 不应计入熔断
    assert health.is_available("distill_model_probe") is True


def test_doctor_distill_model_remote_gateway_without_api_key_reports_need_credential(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("AIR_DISTILL_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("AIR_DISTILL_BASE_URL", "https://api.example.com/v1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))

    rows = doctor(action="check_distill_model", health=HealthStore(tmp_path / "health.json"))
    assert rows[0]["status"] == "failed"
    assert rows[0]["error_class"] == "NEED_CREDENTIAL"


def test_doctor_distill_model_gateway_401_reports_need_credential(monkeypatch, tmp_path):
    monkeypatch.setenv("AIR_DISTILL_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("AIR_DISTILL_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-dummy")
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))

    def fake_urlopen(req, timeout=10):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

    monkeypatch.setattr(adapters.urllib.request, "urlopen", fake_urlopen)
    rows = doctor(action="check_distill_model", health=HealthStore(tmp_path / "health.json"))
    assert rows[0]["status"] == "failed"
    assert rows[0]["error_class"] == "NEED_CREDENTIAL"


def test_doctor_distill_model_corrupt_config_reports_need_config(monkeypatch, tmp_path):
    cfg = tmp_path / "bad.toml"
    cfg.write_text("[distill\nmodel = ", encoding="utf-8")
    monkeypatch.delenv("AIR_DISTILL_MODEL", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(cfg))

    rows = doctor(action="check_distill_model", health=HealthStore(tmp_path / "health.json"))
    assert rows[0]["status"] == "failed"
    assert rows[0]["error_class"] == "NEED_CONFIG"
