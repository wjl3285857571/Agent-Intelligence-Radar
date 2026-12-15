"""v0.4.0 A3：知乎官方开放平台骨架与 NEED_CREDENTIAL 降级离线测试。"""

import io
import json
import urllib.error

import pytest

from air.discover import account_search, zhihu_open as zo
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


def test_missing_secret_raises_need_credential(monkeypatch, tmp_path):
    monkeypatch.delenv("ZHIHU_OPEN_SECRET", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))

    with pytest.raises(zo.ZhihuOpenError) as exc_info:
        zo.search_zhihu_open("AI Agent")
    assert exc_info.value.error_class == "NEED_CREDENTIAL"
    assert "developer.zhihu.com" in str(exc_info.value)
    assert "zhihu_open_secret" in str(exc_info.value)


def test_doctor_reports_missing_credential_without_secret(monkeypatch, tmp_path):
    monkeypatch.delenv("ZHIHU_OPEN_SECRET", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))

    rows = doctor(action="search_zhihu", channel="zhihu_open_api",
                  health=HealthStore(tmp_path / "health.json"))
    assert len(rows) == 1
    assert rows[0]["status"] == "missing_credential"
    assert rows[0]["error_class"] == "NEED_CREDENTIAL"


def test_open_api_parses_results_and_caps_at_10(monkeypatch, tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[credentials]\nzhihu_open_secret = "dummy-test-secret"\n', encoding="utf-8")
    monkeypatch.delenv("ZHIHU_OPEN_SECRET", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(cfg))

    seen = {}

    def fake_urlopen(req, timeout=15):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        items = [
            {
                "title": f"知乎回答 {i}",
                "url": f"https://www.zhihu.com/question/100/answer/{i}",
                "author": {"name": f"作者{i}"},
                "excerpt": "摘要内容",
            }
            for i in range(1, 15)
        ]
        return _FakeResponse({"data": items})

    monkeypatch.setattr(zo.urllib.request, "urlopen", fake_urlopen)
    rows = zo.search_zhihu_open("Orca", {"limit": 50})

    assert "count=10" in seen["url"]
    assert seen["auth"] == "Bearer dummy-test-secret"
    assert len(rows) == 10
    assert rows[0]["paginated"] is False
    assert rows[0]["max_results"] == 10
    assert rows[0]["content_scope"] == "summary"


def test_open_api_401_and_429_error_mapping(monkeypatch, tmp_path):
    monkeypatch.setenv("ZHIHU_OPEN_SECRET", "dummy-test-secret")
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))

    def err_401(req, timeout=15):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

    monkeypatch.setattr(zo.urllib.request, "urlopen", err_401)
    with pytest.raises(zo.ZhihuOpenError) as exc1:
        zo.search_zhihu_open("Orca")
    assert exc1.value.error_class == "NEED_CREDENTIAL"

    def err_429(req, timeout=15):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))

    monkeypatch.setattr(zo.urllib.request, "urlopen", err_429)
    with pytest.raises(zo.ZhihuOpenError) as exc2:
        zo.search_zhihu_open("Orca")
    assert exc2.value.error_class == "RATE_LIMITED"


def test_discover_zhihu_uses_open_api_when_secret_configured(monkeypatch, tmp_path):
    monkeypatch.setenv("ZHIHU_OPEN_SECRET", "dummy-test-secret")
    monkeypatch.delenv("AIR_BROWSER_CMD_ZHIHU_SEARCH", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))

    def fake_urlopen(req, timeout=15):
        return _FakeResponse({
            "data": [{
                "title": "Orca 入门指南",
                "url": "https://www.zhihu.com/question/999/answer/888",
                "author": "知乎答主",
                "excerpt": "官方摘要",
            }]
        })

    monkeypatch.setattr(zo.urllib.request, "urlopen", fake_urlopen)
    candidates, _, channel = account_search.discover_account_search(
        "zhihu", "Orca", limit=5, health=HealthStore(tmp_path / "h.json")
    )
    assert channel == "zhihu_open_api"
    assert len(candidates) == 1
    assert candidates[0].source_channel == "zhihu_open_api"
