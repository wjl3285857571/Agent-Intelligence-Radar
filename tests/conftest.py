import pytest


@pytest.fixture(autouse=True)
def isolate_air_health_path(monkeypatch, tmp_path):
    monkeypatch.setenv("AIR_HEALTH_PATH", str(tmp_path / "air-health.json"))


@pytest.fixture(autouse=True)
def isolate_air_browser_bridges(monkeypatch):
    """Keep offline tests hermetic: a leaked real bridge env in the parent
    shell once made the whole suite drive a real browser.
    Tests that need a bridge set one explicitly via monkeypatch.setenv."""
    for var in ("AIR_BROWSER_CMD", "AIR_BROWSER_CMD_X_SESSION", "AIR_BROWSER_BRIDGE",
                "AIR_BRIDGE_CMD", "AIR_BRIDGE_BIN"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(autouse=True)
def isolate_air_distill_config(monkeypatch, tmp_path):
    """Suite-local distill route: never read the developer's real
    ``~/.config/air/config.toml`` and never depend on the model exported in the
    parent shell.

    Code and README carry no machine-specific model, so a hermetic model has to
    come from somewhere: tests see a non-existent config path plus a fake
    ``AIR_DISTILL_MODEL``. Tests about the *missing* configuration delete both
    themselves (``monkeypatch.delenv`` / their own ``AIR_CONFIG``).
    """
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "air-config-absent.toml"))
    monkeypatch.setenv("AIR_DISTILL_MODEL", "test/fixture-model")


@pytest.fixture(autouse=True)
def isolate_keenable_and_tavily(monkeypatch):
    """Keep offline tests hermetic: disable live Keenable fallback and strip
    parent-shell Keenable/Tavily keys unless a test explicitly enables them."""
    monkeypatch.setenv("AIR_KEENABLE_SEARCH", "0")
    for var in ("KEENABLE_API_KEY", "KEENABLE_API_KEY_2",
                "TAVILY_API_KEY", "TAVILY_API_KEY_2"):
        monkeypatch.delenv(var, raising=False)
