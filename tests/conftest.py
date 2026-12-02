import pytest


@pytest.fixture(autouse=True)
def isolate_air_health_path(monkeypatch, tmp_path):
    monkeypatch.setenv("AIR_HEALTH_PATH", str(tmp_path / "air-health.json"))


@pytest.fixture(autouse=True)
def isolate_air_browser_bridges(monkeypatch):
    """Keep offline tests hermetic: a leaked real bridge env in the parent
    shell once made the whole suite drive a real browser (2026-11-30, P2-4).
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
