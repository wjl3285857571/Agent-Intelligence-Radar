"""transcribe_video 两条凭据通道（supadata / groq）的探针离线契约。

全部离线：``urllib.request.urlopen`` 被换掉，无上游请求、无真实 key。
真实可用性证据见 handover / ``air doctor`` 实跑输出。
"""

import json
import urllib.error

import pytest

from air import adapters
from air.doctor import doctor
from air.health import HealthStore
from air.registry import load_registry


class _Response:
    status = 200

    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def _wire_urlopen(monkeypatch, *, body=b"", error=None):
    """Replace urlopen; return the list of Request objects it receives."""
    requests = []

    def fake_urlopen(request, timeout=None):
        requests.append(request)
        if error is not None:
            raise error
        return _Response(body)

    monkeypatch.setattr(adapters.urllib.request, "urlopen", fake_urlopen)
    return requests


def _channel(action, channel_id):
    for channel in load_registry()["actions"][action]["channels"]:
        if channel["id"] == channel_id:
            return channel
    raise AssertionError(f"{action}/{channel_id} is not registered")


def _http_error(status):
    return urllib.error.HTTPError("https://probe.invalid", status, "failure", None, None)


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_placeholder")
    monkeypatch.setenv("SUPADATA_API_KEY", "sd_test_placeholder")


def test_registry_wires_real_probes_for_both_credential_channels():
    assert _channel("transcribe_video", "supadata_transcript")["probe"] == "supadata_transcript"
    assert _channel("transcribe_video", "groq_asr")["probe"] == "groq_models"
    assert adapters.PROBES["supadata_transcript"] is adapters.supadata_transcript
    assert adapters.PROBES["groq_models"] is adapters.groq_models


def test_groq_probe_sends_user_agent_and_counts_models(monkeypatch, keys):
    payload = {"data": [{"id": f"model-{index}"} for index in range(11)]}
    requests = _wire_urlopen(monkeypatch, body=json.dumps(payload).encode())

    ok, detail = adapters.groq_models(5, _channel("transcribe_video", "groq_asr"))

    assert ok is True
    assert "11 models" in detail
    request = requests[0]
    assert request.full_url == "https://api.groq.com/openai/v1/models"
    # Cloudflare 对无 UA 的请求直接 403 (error code: 1010)。
    assert request.headers["User-agent"] == "hermes-agent/1.0"
    assert request.headers["Authorization"] == "Bearer gsk_test_placeholder"


def test_groq_probe_maps_a_rejected_key_to_need_credential(monkeypatch, keys):
    for status in (401, 403):
        _wire_urlopen(monkeypatch, error=_http_error(status))
        with pytest.raises(adapters.ProbeError) as excinfo:
            adapters.groq_models(5, _channel("transcribe_video", "groq_asr"))
        assert excinfo.value.error_class == "NEED_CREDENTIAL"


def test_groq_probe_maps_rate_limit_to_rate_limited(monkeypatch, keys):
    _wire_urlopen(monkeypatch, error=_http_error(429))
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.groq_models(5, _channel("transcribe_video", "groq_asr"))
    assert excinfo.value.error_class == "RATE_LIMITED"


def test_groq_probe_rejects_a_payload_without_models(monkeypatch, keys):
    _wire_urlopen(monkeypatch, body=b'{"object": "list"}')
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.groq_models(5, _channel("transcribe_video", "groq_asr"))
    assert excinfo.value.error_class == "UPSTREAM_BROKEN"


def test_supadata_probe_reports_language_and_segments_without_transcript_text(monkeypatch, keys):
    payload = {"lang": "en", "availableLangs": ["en"],
               "content": [{"text": "TRANSCRIPT-BODY-MUST-NOT-LEAK", "offset": 0}]}
    requests = _wire_urlopen(monkeypatch, body=json.dumps(payload).encode())

    ok, detail = adapters.supadata_transcript(
        5, _channel("transcribe_video", "supadata_transcript"))

    assert ok is True
    assert "lang=en" in detail
    assert "1 segments" in detail
    assert "TRANSCRIPT-BODY-MUST-NOT-LEAK" not in detail
    request = requests[0]
    assert request.full_url.startswith("https://api.supadata.ai/v1/transcript?")
    assert "%3D" in request.full_url or "dQw4w9WgXcQ" in request.full_url
    assert request.headers["X-api-key"] == "sd_test_placeholder"
    assert request.headers["User-agent"] == "hermes-agent/1.0"


def test_supadata_probe_maps_a_rejected_key_to_need_credential(monkeypatch, keys):
    for status in (401, 403):
        _wire_urlopen(monkeypatch, error=_http_error(status))
        with pytest.raises(adapters.ProbeError) as excinfo:
            adapters.supadata_transcript(
                5, _channel("transcribe_video", "supadata_transcript"))
        assert excinfo.value.error_class == "NEED_CREDENTIAL"


def test_supadata_probe_maps_quota_to_rate_limited(monkeypatch, keys):
    _wire_urlopen(monkeypatch, error=_http_error(402))
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.supadata_transcript(5, _channel("transcribe_video", "supadata_transcript"))
    assert excinfo.value.error_class == "RATE_LIMITED"


def test_supadata_probe_reports_an_empty_transcript(monkeypatch, keys):
    _wire_urlopen(monkeypatch, body=b'{"lang": "en", "content": []}')
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.supadata_transcript(5, _channel("transcribe_video", "supadata_transcript"))
    assert excinfo.value.error_class == "EMPTY_RESULT"


def test_probes_without_a_key_report_need_credential(monkeypatch, tmp_path):
    for var in ("GROQ_API_KEY", "SUPADATA_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "absent-config.toml"))
    _wire_urlopen(monkeypatch, body=b"{}")

    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.groq_models(5, _channel("transcribe_video", "groq_asr"))
    assert excinfo.value.error_class == "NEED_CREDENTIAL"
    with pytest.raises(adapters.ProbeError) as excinfo:
        adapters.supadata_transcript(5, _channel("transcribe_video", "supadata_transcript"))
    assert excinfo.value.error_class == "NEED_CREDENTIAL"


def test_doctor_reports_ok_instead_of_no_probe_for_both_channels(monkeypatch, keys, tmp_path):
    def fake_urlopen(request, timeout=None):
        if request.full_url.endswith("/models"):
            return _Response(b'{"data": [{"id": "m1"}]}')
        return _Response(b'{"lang": "en", "content": [{"text": "x"}]}')

    monkeypatch.setattr(adapters.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(adapters, "PROBES", {
        "supadata_transcript": adapters.supadata_transcript,
        "groq_models": adapters.groq_models,
    })

    rows = doctor(action="transcribe_video", health=HealthStore(tmp_path / "health.json"))
    by_id = {row["channel_id"]: row for row in rows}

    assert by_id["supadata_transcript"]["status"] == "ok"
    assert by_id["supadata_transcript"]["probe"] == "supadata_transcript"
    assert by_id["groq_asr"]["status"] == "ok"
    assert by_id["groq_asr"]["probe"] == "groq_models"
    assert all(row["status"] != "no_probe"
               for row in (by_id["supadata_transcript"], by_id["groq_asr"]))
    assert all("gsk_test_placeholder" not in str(row) and "sd_test_placeholder" not in str(row)
               for row in rows)
