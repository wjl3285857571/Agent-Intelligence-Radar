import os
import socket

import pytest


@pytest.fixture(autouse=True)
def isolate_air_runtime(monkeypatch, tmp_path):
    """Use only per-test configuration, including channel-specific bridge overrides."""
    providers = {
        "OPENAI_API_KEY", "OPENAI_BASE_URL", "GROQ_API_KEY", "SUPADATA_API_KEY",
        "ZHIHU_OPEN_SECRET", "TAVILY_API_KEY", "TAVILY_API_KEY_2", "KEENABLE_API_KEY",
        "KEENABLE_API_KEY_2", "EXA_API_KEY", "GITHUB_TOKEN",
    }
    for name in tuple(os.environ):
        if name.startswith(("AIR_", "ED_")) or name in providers:
            monkeypatch.delenv(name)
    monkeypatch.setenv("AIR_HEALTH_PATH", str(tmp_path / "air-health.json"))
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "air-config-absent.toml"))
    monkeypatch.setenv("AIR_DISTILL_MODEL", "test/fixture-model")
    monkeypatch.setenv("AIR_KEENABLE_SEARCH", "0")


@pytest.fixture(autouse=True)
def offline_by_default(monkeypatch):
    """Fail even if a channel would normally swallow a socket error and fall back."""
    def unexpected_network(*args, **kwargs):
        pytest.fail("unexpected network access in an offline test; stub the channel")

    monkeypatch.setattr(socket, "getaddrinfo", unexpected_network)
    monkeypatch.setattr(socket.socket, "connect", unexpected_network)


@pytest.fixture
def stub_other_discovery(monkeypatch):
    """Keep the full registry and its order. Only run the adapters under test."""
    from air import pipeline

    def stub(*tested):
        for source in pipeline._DISCOVERY_REGISTRY:
            if source not in tested:
                monkeypatch.setitem(pipeline._DISCOVERY_REGISTRY, source, lambda **kw: ([], {}, "fixture"))
    return stub
