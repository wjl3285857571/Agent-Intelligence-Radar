"""doctor 的熔断记账：缺配置（NEED_CONFIG）不算「通道坏了」。

全部离线：探针被换成抛指定异常的函数，不触上游。
"""

import pytest

from air.adapters import ProbeError


def _registry(tmp_path):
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
        "      - {id: x, probe: fake_probe}\n",
        encoding="utf-8")
    return path


def _run(monkeypatch, tmp_path, probe):
    from air import adapters
    from air.doctor import doctor
    from air.health import HealthStore

    monkeypatch.setenv("AIR_REGISTRY_PATH", str(_registry(tmp_path)))
    monkeypatch.setattr(adapters, "PROBES", {"fake_probe": probe})
    health = HealthStore(tmp_path / "health.json")
    rows = doctor(health=health)
    return rows, health


def test_need_config_does_not_advance_the_circuit_breaker(monkeypatch, tmp_path):
    def probe(timeout, channel):
        raise ProbeError("未配置浏览器桥", "NEED_CONFIG")

    rows, health = _run(monkeypatch, tmp_path, probe)

    assert rows[0]["status"] == "failed"
    assert rows[0]["error_class"] == "NEED_CONFIG"
    # 缺配置不是通道坏了：不记失败，配好配置后还能立刻跑。
    assert health.get("x").consecutive_failures == 0
    assert health.is_available("x") is True


def test_upstream_failures_still_count_towards_the_cooldown(monkeypatch, tmp_path):
    def probe(timeout, channel):
        raise ProbeError("upstream 500", "UPSTREAM_BROKEN")

    _rows, health = _run(monkeypatch, tmp_path, probe)

    assert health.get("x").consecutive_failures == 1
    assert health.is_available("x") is True
