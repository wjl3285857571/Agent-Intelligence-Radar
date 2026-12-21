"""知乎官方开放平台适配器离线契约测试（对齐 developer.zhihu.com/docs 官方接口形状）。"""

import io
import json
import urllib.error

import pytest

from air.discover import account_search, zhihu_open as zo
from air.doctor import doctor
from air.health import HealthStore
from air.registry import load_registry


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


def test_registry_params_point_to_official_developer_endpoint():
    reg = load_registry()
    ch = next(c for c in reg["actions"]["search_zhihu"]["channels"] if c["id"] == "zhihu_open_api")
    assert ch["params"]["base_url"] == "https://developer.zhihu.com"
    assert ch["params"]["search_path"] == "/api/v1/content/zhihu_search"
    assert ch["params"]["limit"] == 10


def test_open_api_uses_official_request_shape_and_parses_uppercase_items(monkeypatch, tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[credentials]\nzhihu_open_secret = "dummy-test-secret"\n', encoding="utf-8")
    monkeypatch.delenv("ZHIHU_OPEN_SECRET", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(cfg))

    seen = {}

    def fake_urlopen(req, timeout=15):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        seen["ts"] = req.get_header("X-request-timestamp")
        items = [
            {
                "Title": f"知乎回答 {i}",
                "ContentType": "Answer",
                "ContentID": str(1000 + i),
                "ContentText": f"官方摘要内容 {i}",
                "AuthorName": f"作者{i}",
                "VoteUpCount": 100 + i,
                "CommentCount": 10 + i,
                "PublishTime": 1765800000 + i,
                "Url": f"https://www.zhihu.com/question/100/answer/{1000 + i}?utm_source=openapi&keep=1",
            }
            for i in range(1, 15)
        ]
        return _FakeResponse({"Code": 0, "Message": "ok", "Data": {"Items": items}})

    monkeypatch.setattr(zo.urllib.request, "urlopen", fake_urlopen)
    rows = zo.search_zhihu_open("Orca", {"limit": 50})

    assert seen["url"].startswith("https://developer.zhihu.com/api/v1/content/zhihu_search?")
    assert "Query=Orca" in seen["url"]
    assert "Count=10" in seen["url"]
    assert seen["auth"] == "Bearer dummy-test-secret"
    assert seen["ts"] and seen["ts"].isdigit() and len(seen["ts"]) == 10
    assert len(rows) == 10
    assert rows[0]["url"] == "https://www.zhihu.com/question/100/answer/1001?keep=1"
    assert rows[0]["author"] == "作者1"
    assert rows[0]["summary"] == "官方摘要内容 1"
    assert rows[0]["metrics"] == {"vote_up_count": 101, "comment_count": 11}
    assert rows[0]["paginated"] is False
    assert rows[0]["max_results"] == 10
    assert rows[0]["content_scope"] == "summary"


def test_open_api_url_fallback_for_article_and_honest_missing_for_answer():
    payload = {
        "Code": 0,
        "Message": "ok",
        "Data": {
            "Items": [
                {
                    "Title": "知乎专栏文章",
                    "ContentType": "Article",
                    "ContentID": "67890123",
                    "ContentText": "专栏摘要",
                    "AuthorName": "专栏作者",
                    "VoteUpCount": 55,
                },
                {
                    "Title": "缺少问题 ID 的回答",
                    "ContentType": "Answer",
                    "ContentID": "999888777",
                    "ContentText": "回答摘要",
                    "AuthorName": "答主",
                },
            ]
        },
    }
    rows = zo.parse_open_results(payload)
    assert len(rows) == 2
    assert rows[0]["url"] == "https://zhuanlan.zhihu.com/p/67890123"
    assert "url_missing" not in rows[0]
    assert rows[1]["url"] == ""
    assert rows[1]["url_missing"] is True
    assert "QuestionID" in rows[1]["url_note"]


@pytest.mark.parametrize(
    "code,message,expected_class",
    [
        (20001, "authentication failed: invalid secret", "NEED_CREDENTIAL"),
        (20002, "daily quota limit exceeded", "RATE_LIMITED"),
        (50001, "internal backend unavailable", "UPSTREAM_BROKEN"),
    ],
)
def test_open_api_business_code_error_mapping(monkeypatch, tmp_path, code, message, expected_class):
    monkeypatch.setenv("ZHIHU_OPEN_SECRET", "dummy-test-secret")
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))
    monkeypatch.setattr(
        zo.urllib.request,
        "urlopen",
        lambda req, timeout=15: _FakeResponse({"Code": code, "Message": message, "Data": None}),
    )

    with pytest.raises(zo.ZhihuOpenError) as exc_info:
        zo.search_zhihu_open("Orca")
    assert exc_info.value.error_class == expected_class
    assert message in str(exc_info.value)


def test_open_api_http_401_and_429_error_mapping(monkeypatch, tmp_path):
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
            "Code": 0,
            "Message": "ok",
            "Data": {
                "Items": [{
                    "Title": "Orca 入门指南",
                    "ContentType": "Answer",
                    "ContentID": "888",
                    "Url": "https://www.zhihu.com/question/999/answer/888",
                    "AuthorName": "知乎答主",
                    "ContentText": "官方摘要",
                    "VoteUpCount": 12,
                }]
            },
        })

    monkeypatch.setattr(zo.urllib.request, "urlopen", fake_urlopen)
    candidates, _, channel = account_search.discover_account_search(
        "zhihu", "Orca", limit=5, health=HealthStore(tmp_path / "h.json")
    )
    assert channel == "zhihu_open_api"
    assert len(candidates) == 1
    assert candidates[0].source_channel == "zhihu_open_api"


def test_global_search_uses_official_endpoint_caps_at_20_and_wires_discover(monkeypatch, tmp_path):
    monkeypatch.setenv("ZHIHU_OPEN_SECRET", "dummy-test-secret")
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))

    seen = {}

    def fake_urlopen(req, timeout=15):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        seen["ts"] = req.get_header("X-request-timestamp")
        items = [
            {
                "Title": f"全网结果 {i}",
                "ContentType": "WebPage",
                "ContentID": str(2000 + i),
                "ContentText": f"全网摘要 {i}",
                "AuthorName": f"站点{i}",
                "Url": f"https://example.org/post/{i}?utm_medium=social",
            }
            for i in range(1, 25)
        ]
        return _FakeResponse({"Code": 0, "Message": "ok", "Data": {"Items": items}})

    monkeypatch.setattr(zo.urllib.request, "urlopen", fake_urlopen)
    candidates, _, channel = zo.discover_zhihu_global(
        "开源记忆", limit=25, health=HealthStore(tmp_path / "h.json")
    )
    assert channel == "zhihu_global_search"
    assert seen["url"].startswith("https://developer.zhihu.com/api/v1/content/global_search?")
    assert "Count=20" in seen["url"] and "Query=" in seen["url"]
    assert seen["auth"] == "Bearer dummy-test-secret"
    assert seen["ts"] and seen["ts"].isdigit()
    assert len(candidates) == 20
    assert candidates[0].url == "https://example.org/post/1"
    assert candidates[0].source_channel == "zhihu_global_search"


def test_global_search_doctor_and_biz_error_mapping(monkeypatch, tmp_path):
    monkeypatch.delenv("ZHIHU_OPEN_SECRET", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))
    rows = doctor(action="search_zhihu_global", channel="zhihu_global_search",
                  health=HealthStore(tmp_path / "h1.json"))
    assert len(rows) == 1
    assert rows[0]["status"] == "missing_credential"
    assert rows[0]["error_class"] == "NEED_CREDENTIAL"

    monkeypatch.setenv("ZHIHU_OPEN_SECRET", "dummy-test-secret")
    monkeypatch.setattr(
        zo.urllib.request,
        "urlopen",
        lambda req, timeout=15: _FakeResponse({"Code": 20002, "Message": "global quota exceeded"}),
    )
    with pytest.raises(zo.ZhihuOpenError) as exc_info:
        zo.search_zhihu_global("AI")
    assert exc_info.value.error_class == "RATE_LIMITED"
    assert "global quota exceeded" in str(exc_info.value)

