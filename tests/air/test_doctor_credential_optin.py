"""doctor 凭据探针（D3 余部）：默认一条凭据都不发，必须显式 opt-in。

全部离线：探针函数被换掉，不触上游、不读钥匙串真值。
"""

import pytest

from air.credentials import MemoryBackend


@pytest.fixture
def credential():
    return {"label": "fake",
            "cookies": {"auth" + "_token": "FAKE-TOKEN-123456", "ct" + "0": "FAKE-CSRF-123456"},
            "captured_at": "2026-11-30T00:00:00+00:00"}


def _registry(tmp_path, probe="x_auth_probe", needs="air.cred.x.fake"):
    path = tmp_path / "registry.yaml"
    path.write_text(
        "version: 1\n"
        "defaults:\n"
        "  failure_window_hours: 24\n"
        "  max_consecutive_failures: 2\n"
        "  cooldown_hours: 6\n"
        "actions:\n"
        "  a:\n"
        "    platform: x\n"
        "    kind: fetch\n"
        "    channels:\n"
        f"      - {{id: x, probe: {probe}, needs: {needs}}}\n",
        encoding="utf-8")
    return path


def _doctor_with_credential(monkeypatch, tmp_path, credential, probe):
    from air import adapters
    from air.doctor import doctor
    from air.health import HealthStore

    monkeypatch.setenv("AIR_REGISTRY_PATH", str(_registry(tmp_path)))
    store = MemoryBackend()
    store.put("x", credential)
    monkeypatch.setattr("air.registry.get_credential_store", lambda: store)
    monkeypatch.setattr(adapters, "PROBES", {"x_auth_probe": probe})
    return doctor(health=HealthStore(tmp_path / "health.json"))


def test_default_doctor_never_calls_the_credential_probe(monkeypatch, tmp_path, credential):
    def fail_if_called(timeout, channel):
        raise AssertionError("the credential probe must not run without an explicit opt-in")

    rows = _doctor_with_credential(monkeypatch, tmp_path, credential, fail_if_called)

    assert rows[0]["status"] == "skipped"
    assert "--probe-credentials" in rows[0]["detail"]
    assert all(secret not in str(rows) for secret in credential["cookies"].values())


def test_explicit_opt_in_runs_the_credential_probe(monkeypatch, tmp_path, credential):
    from air import adapters
    from air.doctor import doctor
    from air.health import HealthStore

    calls = []

    def probe(timeout, channel):
        calls.append(channel["id"])
        return True, "probe ok"

    monkeypatch.setenv("AIR_REGISTRY_PATH", str(_registry(tmp_path)))
    store = MemoryBackend()
    store.put("x", credential)
    monkeypatch.setattr("air.registry.get_credential_store", lambda: store)
    monkeypatch.setattr(adapters, "PROBES", {"x_auth_probe": probe})

    rows = doctor(health=HealthStore(tmp_path / "health.json"), probe_credentials=True)

    assert calls == ["x"]
    assert rows[0]["status"] == "ok"


def test_a_missing_credential_is_still_reported_as_missing_not_skipped(monkeypatch, tmp_path):
    from air import adapters
    from air.doctor import doctor
    from air.health import HealthStore

    monkeypatch.setenv("AIR_REGISTRY_PATH", str(_registry(tmp_path)))
    monkeypatch.setattr("air.registry.get_credential_store", lambda: MemoryBackend())
    monkeypatch.setattr(adapters, "PROBES", {"x_auth_probe": lambda timeout, channel: (True, "x")})

    rows = doctor(health=HealthStore(tmp_path / "health.json"))

    assert rows[0]["status"] == "missing_credential"


def test_environment_needs_are_unaffected_by_the_credential_opt_in(monkeypatch, tmp_path):
    """环境变量型 needs 不是凭据探针，不该被 opt-in 关掉。"""
    from air import adapters
    from air.doctor import doctor
    from air.health import HealthStore

    monkeypatch.setenv("AIR_REGISTRY_PATH", str(_registry(tmp_path, needs="TEST_AIR_KEY")))
    monkeypatch.setenv("TEST_AIR_KEY", "test-value")
    calls = []
    monkeypatch.setattr(adapters, "PROBES",
                        {"x_auth_probe": lambda timeout, channel: calls.append(1) or (True, "ok")})

    rows = doctor(health=HealthStore(tmp_path / "health.json"))

    assert calls == [1]
    assert rows[0]["status"] == "ok"


def test_the_cli_flag_defaults_to_off():
    from air.__main__ import build_parser

    parser = build_parser()
    assert parser.parse_args(["doctor"]).probe_credentials is False
    assert parser.parse_args(["doctor", "--probe-credentials"]).probe_credentials is True
