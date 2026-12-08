import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from air.credentials import CredentialError, KeychainBackend, MemoryBackend, validate_credential
from air.redact import redact


@pytest.fixture
def credential():
    return {"label": "fake", "cookies": {"auth" + "_token": "FAKE-TOKEN-123456", "ct" + "0": "FAKE-CSRF-123456"},
            "captured_at": "2026-11-30T00:00:00+00:00"}


def test_memory_backend_validates_and_lists_without_values(credential):
    store = MemoryBackend()
    store.put("x", credential)
    assert store.status("x") == "present"
    rows = store.list()
    assert rows == [{"name": "air.cred.x.fake", "captured_at": credential["captured_at"]}]
    assert "FAKE-TOKEN" not in json.dumps(rows)
    assert store.delete("x", "fake") is True
    assert store.status("x") == "missing"


def test_credential_rejects_unknown_fields_and_cookie_names(credential):
    with pytest.raises(CredentialError):
        validate_credential({**credential, "secret": "bad"}, "x")
    with pytest.raises(CredentialError):
        validate_credential({**credential, "cookies": {"unknown": "bad"}}, "x")


def test_memory_delete_only_removes_the_requested_label(credential):
    store = MemoryBackend()
    store.put("x", credential)
    store.put("x", {**credential, "label": "default"})

    assert store.delete("x") is True
    assert [row["name"] for row in store.list("x")] == ["air.cred.x.fake"]
    assert store.delete("x", "fake") is True
    assert store.status("x", "fake") == "missing"


def test_memory_purge_does_not_touch_similar_platform_prefix(credential):
    store = MemoryBackend()
    store.put("x", credential)
    store.put("xhs", credential)

    assert [row["name"] for row in store.list("x")] == ["air.cred.x.fake"]
    assert store.purge("x") == 1
    assert store.status("x", "fake") == "missing"
    assert store.status("xhs", "fake") == "present"


def test_keychain_put_error_does_not_expose_json_value(monkeypatch, credential):
    def run(args, **kwargs):
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr("air.credentials.subprocess.run", run)
    with pytest.raises(CredentialError) as caught:
        KeychainBackend().put("x", credential)
    assert "FAKE-TOKEN-123456" not in str(caught.value)
    assert "FAKE-CSRF-123456" not in str(caught.value)


def test_cred_cli_with_memory_backend_never_prints_values(monkeypatch, capsys, credential):
    from air.__main__ import main

    store = MemoryBackend()
    store.put("x", credential)
    monkeypatch.setattr("air.cred.get_credential_store", lambda: store)

    def invoke(*argv):
        monkeypatch.setattr("sys.argv", ["air", *argv])
        main()
        return capsys.readouterr().out

    listed = invoke("--verbose", "cred", "ls")
    assert "air.cred.x.fake" in listed
    assert credential["captured_at"] in listed
    assert json.loads(invoke("cred", "status", "x"))["status"] == "present"
    assert json.loads(invoke("cred", "delete", "x.fake")) == {"status": "missing", "deleted": True}
    assert json.loads(invoke("cred", "status", "x.fake"))["status"] == "missing"

    store.put("x", credential)
    store.put("x", {**credential, "label": "alternate"})
    store.put("xhs", credential)
    assert json.loads(invoke("cred", "purge", "x"))["deleted"] == 2
    assert store.status("xhs", "fake") == "present"
    assert all(secret not in listed for secret in credential["cookies"].values())


def test_keychain_backend_calls_security_with_exact_service(monkeypatch, credential):
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        if "find-generic-password" in args:
            return subprocess.CompletedProcess(args, 0, json.dumps(credential), "")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr("air.credentials.subprocess.run", run)
    store = KeychainBackend()
    assert store.get("x") == credential
    store.delete("x", "fake")
    assert all("-s" in call and any(item.startswith("air.cred.x") for item in call) for call in calls)
    assert all("*" not in " ".join(call) for call in calls)


@pytest.mark.parametrize("key", ["token", "cookie", "session", "ct0", "a1", "webId", "ms" + "Token", "tt" + "wid", "bogus"])
def test_redact_sensitive_key_names(key):
    result = redact({key: "abcdefghijk"})
    assert result[key] == "abc…(11)"


def test_redact_text_and_safe_error_preserve_format_without_secrets():
    from air.redact import redact_text, safe_error

    auth_name = "auth" + "_token"
    first, second = "FAKE-TOKEN-123456", "FAKE-CSRF-123456"
    cleaned = redact_text(f"{auth_name}={first}; Cookie: {second}")
    assert first not in cleaned
    assert second not in cleaned
    assert safe_error(RuntimeError("mirror failed")) == "UPSTREAM_BROKEN: mirror failed"
    assert first not in safe_error(RuntimeError(f"{auth_name}={first}"))


def test_verbose_doctor_errors_are_redacted(monkeypatch, capsys):
    from air.__main__ import main

    secret = "FAKE-TOKEN-123456"
    auth_name = "auth" + "_token"
    monkeypatch.setattr("air.__main__.doctor", lambda **kwargs: (_ for _ in ()).throw(RuntimeError(f"{auth_name}={secret}")))
    monkeypatch.setattr("sys.argv", ["air", "--verbose", "doctor"])
    with pytest.raises(SystemExit):
        main()
    captured = capsys.readouterr()
    assert secret not in captured.err
    assert "UPSTREAM_BROKEN" in captured.err


def test_redact_recurses_and_masks_short_and_non_string_values():
    assert redact({"nested": [{"cookie": "tiny"}, {"session": 123456789}]}) == {
        "nested": [{"cookie": "***"}, {"session": "***"}]}


def test_registry_needs_keychain_and_missing_credential_is_classified(monkeypatch, tmp_path):
    from air.errors import ErrorClass
    from air.health import HealthStore
    from air.registry import AllChannelsFailed, run_chain

    registry = tmp_path / "registry.yaml"
    registry.write_text("version: 1\ndefaults:\n  failure_window_hours: 24\n  max_consecutive_failures: 2\n  cooldown_hours: 6\nactions:\n  a:\n    platform: x\n    kind: fetch\n    channels:\n      - {id: x, probe: none, needs: air.cred.x}\n", encoding="utf-8")
    monkeypatch.setenv("AIR_REGISTRY_PATH", str(registry))
    monkeypatch.setattr("air.registry.get_credential_store", lambda: MemoryBackend())
    with pytest.raises(AllChannelsFailed) as caught:
        run_chain("a", {"x": lambda params: "unused"}, health=HealthStore(tmp_path / "h.json"))
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert "FAKE" not in str(caught.value)


def test_registry_injects_resolved_keychain_record(monkeypatch, tmp_path, credential):
    from air.health import HealthStore
    from air.registry import run_chain

    registry = tmp_path / "registry.yaml"
    registry.write_text("version: 1\ndefaults:\n  failure_window_hours: 24\n  max_consecutive_failures: 2\n  cooldown_hours: 6\nactions:\n  a:\n    platform: x\n    kind: fetch\n    channels:\n      - {id: x, probe: none, needs: air.cred.x.fake, params: {safe: yes}}\n", encoding="utf-8")
    monkeypatch.setenv("AIR_REGISTRY_PATH", str(registry))
    store = MemoryBackend()
    store.put("x", credential)
    monkeypatch.setattr("air.registry.get_credential_store", lambda: store)
    received = []
    outcome = run_chain("a", {"x": lambda params: received.append(params) or "ok"},
                        health=HealthStore(tmp_path / "h.json"))
    assert outcome.value == "ok"
    assert received == [{"safe": True, "credential": credential}]


def test_doctor_resolves_keychain_needs_without_environment_variable(monkeypatch, tmp_path, credential):
    from air.doctor import doctor
    from air.health import HealthStore

    registry = tmp_path / "registry.yaml"
    registry.write_text("version: 1\ndefaults:\n  failure_window_hours: 24\n  max_consecutive_failures: 2\n  cooldown_hours: 6\nactions:\n  a:\n    platform: x\n    kind: fetch\n    channels:\n      - {id: x, probe: none, needs: air.cred.x.fake}\n", encoding="utf-8")
    monkeypatch.setenv("AIR_REGISTRY_PATH", str(registry))
    monkeypatch.delenv("air.cred.x.fake", raising=False)
    store = MemoryBackend()
    store.put("x", credential)
    monkeypatch.setattr("air.registry.get_credential_store", lambda: store)
    rows = doctor(health=HealthStore(tmp_path / "h.json"))
    assert rows[0]["status"] == "no_probe"
    assert all(secret not in str(rows) for secret in credential["cookies"].values())


def test_environment_needs_still_work(monkeypatch, tmp_path):
    from air.doctor import doctor
    from air.health import HealthStore
    from air.registry import run_chain

    registry = tmp_path / "registry.yaml"
    registry.write_text("version: 1\ndefaults:\n  failure_window_hours: 24\n  max_consecutive_failures: 2\n  cooldown_hours: 6\nactions:\n  a:\n    platform: x\n    kind: fetch\n    channels:\n      - {id: x, probe: none, needs: TEST_AIR_KEY}\n", encoding="utf-8")
    monkeypatch.setenv("AIR_REGISTRY_PATH", str(registry))
    monkeypatch.delenv("TEST_AIR_KEY", raising=False)
    rows = doctor(health=HealthStore(tmp_path / "doctor.json"))
    assert rows[0]["status"] == "missing_credential"
    monkeypatch.setenv("TEST_AIR_KEY", "test-value")
    outcome = run_chain("a", {"x": lambda params: "ok"},
                        health=HealthStore(tmp_path / "chain.json"))
    assert outcome.value == "ok"


def test_x_auth_probe_maps_statuses_and_writes_only_health_state(tmp_path):
    from air.x_auth_probe import x_auth_probe
    from air.health import HealthStore
    from air.errors import ErrorClass

    class Response:
        def __init__(self, status, body=b""):
            self.status, self.body = status, body

    store = MemoryBackend()
    store.put("x", {"label": "fake", "cookies": {"auth" + "_token": "FAKE-TOKEN-123456", "ct" + "0": "FAKE-CSRF-123456"},
                     "captured_at": "2026-11-30T00:00:00+00:00"})
    path = tmp_path / "health.json"
    for index, (status, body, expected) in enumerate([(200, b'{"screen_name":"fake"}', None), (401, b"", ErrorClass.NEED_CREDENTIAL),
                                   (403, b"", ErrorClass.NEED_CREDENTIAL), (429, b"", ErrorClass.RATE_LIMITED),
                                   (200, b"verify captcha", ErrorClass.PLATFORM_BLOCKED)]):
        path = tmp_path / f"health-{index}.json"
        health = HealthStore(path)
        getter = lambda url, headers, timeout, s=status, b=body: Response(s, b)
        try:
            result = x_auth_probe(store, getter, health=health, now=datetime(2026, 11, 30, tzinfo=timezone.utc))
            assert expected is None and result is True
        except Exception as exc:
            assert expected is not None and exc.error_class == expected.value
    dumped = path.read_text()
    assert set(json.loads(dumped)["x_auth_probe"]) == {"status", "consecutive_failures", "cooldown_until", "last_ok_at", "cred_label"}
    for secret in store.get("x", "fake")["cookies"].values():
        assert all(secret[index:index + 4] not in dumped for index in range(len(secret) - 3))


def test_x_probe_uses_readonly_settings_request(tmp_path, credential):
    from air.health import HealthStore
    from air.x_auth_probe import X_SETTINGS_URL, x_auth_probe

    store = MemoryBackend()
    store.put("x", credential)
    calls = []

    def getter(url, headers, timeout):
        calls.append((url, headers, timeout))
        return type("R", (), {"status": 200, "body": b'{"screen_name":"fake"}'})()

    assert x_auth_probe(store, getter, health=HealthStore(tmp_path / "health.json")) is True
    assert len(calls) == 1
    url, headers, timeout = calls[0]
    auth_key, csrf_key = "auth" + "_token", "ct" + "0"
    assert url == X_SETTINGS_URL
    assert timeout == 10
    assert headers["Cookie"] == f"{auth_key}={credential['cookies'][auth_key]}; {csrf_key}={credential['cookies'][csrf_key]}"
    assert headers["x-csrf-token"] == credential["cookies"][csrf_key]


def test_x_probe_maps_network_error_without_leaking(tmp_path, credential):
    from air.errors import ErrorClass
    from air.health import HealthStore
    from air.x_auth_probe import ProbeError, x_auth_probe

    store = MemoryBackend()
    store.put("x", credential)

    def getter(url, headers, timeout):
        raise OSError("FAKE-TOKEN-123456")

    with pytest.raises(ProbeError) as caught:
        x_auth_probe(store, getter, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert "FAKE-TOKEN-123456" not in str(caught.value)


@pytest.mark.parametrize("status, expected_class", [(401, "NEED_CREDENTIAL"), (429, "RATE_LIMITED")])
def test_x_probe_cooldown_blocks_http(tmp_path, credential, status, expected_class):
    from air.health import HealthStore
    from air.x_auth_probe import ProbeError, x_auth_probe

    base = datetime(2026, 11, 30, tzinfo=timezone.utc)
    store = MemoryBackend()
    store.put("x", credential)
    health = HealthStore(tmp_path / "health.json")
    calls = []

    def getter(url, headers, timeout):
        calls.append(url)
        return type("R", (), {"status": status, "body": b""})()

    for attempt in (0, 1):
        with pytest.raises(ProbeError):
            x_auth_probe(store, getter, health=health, now=base + timedelta(minutes=attempt))
    with pytest.raises(ProbeError) as caught:
        x_auth_probe(store, getter, health=health, now=base + timedelta(minutes=2))
    assert caught.value.error_class == expected_class
    assert len(calls) == 2


def test_x_probe_cooldowns_for_repeated_invalid_and_rate_limit(tmp_path):
    from air.x_auth_probe import x_auth_probe
    from air.health import HealthStore
    from air.errors import ErrorClass

    base = datetime(2026, 11, 30, tzinfo=timezone.utc)
    store = MemoryBackend()
    store.put("x", {"label": "fake", "cookies": {"auth" + "_token": "FAKE-TOKEN-123456", "ct" + "0": "FAKE-CSRF-123456"},
                     "captured_at": "2026-11-30T00:00:00+00:00"})
    for status, delta, state, cooldown in [(401, timedelta(minutes=1), "invalid", timedelta(hours=6)),
                                           (429, timedelta(minutes=1), "cooling", timedelta(minutes=15))]:
        path = tmp_path / f"health-{status}.json"
        health = HealthStore(path)
        for attempt in (0, 1):
            getter = lambda url, headers, timeout, s=status: type("R", (), {"status": s, "body": b""})()
            try:
                x_auth_probe(store, getter, health=health, now=base + attempt * delta)
            except Exception as exc:
                assert exc.error_class == (ErrorClass.NEED_CREDENTIAL if status == 401 else ErrorClass.RATE_LIMITED).value
        record = json.loads(path.read_text())["x_auth_probe"]
        assert record["status"] == state
        assert datetime.fromisoformat(record["cooldown_until"]) == base + delta + cooldown


def test_keychain_backend_handles_missing_security_cli(monkeypatch):
    def missing_security(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory", "security")

    monkeypatch.setattr("air.credentials.subprocess.run", missing_security)
    store = KeychainBackend()
    assert store.get("x") is None
    assert store.list() == []
    assert store.list("x") == []
    assert store.delete("x") is False


def test_doctor_reports_missing_credential_when_security_cli_is_absent(monkeypatch, tmp_path):
    from air import adapters
    from air.doctor import doctor
    from air.health import HealthStore

    registry_path = tmp_path / "registry.yaml"
    registry_path.write_text(
        "version: 1\n"
        "defaults:\n"
        "  failure_window_hours: 24\n"
        "  max_consecutive_failures: 2\n"
        "  cooldown_hours: 6\n"
        "actions:\n"
        "  check_x_credential:\n"
        "    platform: x\n"
        "    kind: fetch\n"
        "    channels:\n"
        "      - {id: x_auth, probe: x_auth_probe, needs: air.cred.x}\n"
        "  public_action:\n"
        "    platform: hn\n"
        "    kind: discover\n"
        "    channels:\n"
        "      - {id: hn_api, probe: hn_probe}\n",
        encoding="utf-8",
    )

    def missing_security(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory", "security")

    monkeypatch.setenv("AIR_REGISTRY_PATH", str(registry_path))
    monkeypatch.setattr("air.credentials.subprocess.run", missing_security)
    monkeypatch.setattr("air.registry.get_credential_store", lambda: KeychainBackend())
    monkeypatch.setattr(adapters, "PROBES", {
        "x_auth_probe": lambda timeout, channel: (True, "ok"),
        "hn_probe": lambda timeout, channel: (True, "hn ok"),
    })

    rows = doctor(health=HealthStore(tmp_path / "health.json"))
    by_action = {row["action"]: row for row in rows}
    assert by_action["check_x_credential"]["status"] == "missing_credential"
    assert by_action["check_x_credential"]["error_class"] == "NEED_CREDENTIAL"
    assert by_action["public_action"]["status"] == "ok"

