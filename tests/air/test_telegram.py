"""Offline coverage for the anonymous public channel preview."""
import json
import sys
import urllib.error
from unittest.mock import patch

import pytest

from air import __main__, distill, pipeline
from air.doctor import doctor
from air.fetch import telegram
from air.registry import load_registry

CHANNEL = "https://t.me/s/newsroom"
POST = "https://t.me/newsroom/42"


def card(post_id, text, handle="newsroom"):
    return f"""<div class="tgme_widget_message" data-post="{handle}/{post_id}">
        <div class="tgme_widget_message_author">outside</div>
        <div class="tgme_widget_message_text js-message_text">{text}</div>
        <time datetime="2026-12-27T10:00:00+02:00"></time></div>"""


SAMPLE = (card(41, "old") + card(42, "<b>one</b>&amp;two<br>three") +
          card(43, "new") + card(44, "unrelated", "elsewhere") + card(45, "") + card(43, "new"))


class Response:
    def __init__(self, body=SAMPLE):
        self.raw = body.encode()

    def read(self, length):
        return self.raw[:length]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.mark.parametrize("invalid", [
    "https://t.me/+invite", "https://t.me/c/1234/5", "https://t.me/joinchat/abc",
    "https://t.me/user/123/4", "https://t.me/share/url", "https://t.me.evil.test/newsroom",
    "https://other@t.me/newsroom", "https://t.me/newsroom/../foo", "https://t.me:444/newsroom",
])
def test_no_private_or_non_channel_fetches(invalid):
    with patch("urllib.request.urlopen") as get, pytest.raises(telegram.TelegramError) as failure:
        telegram.fetch_telegram(invalid, {})
    assert failure.value.error_class == "INPUT_ERROR"
    get.assert_not_called()


def test_public_latest_and_exact_post_have_separate_scope():
    with patch("urllib.request.urlopen", return_value=Response()) as get:
        report = telegram.fetch_telegram(CHANNEL, {"limit": 2})
        assert [m["id"] for m in report["messages"]] == ["42", "43"]
        assert report["messages"][0]["published_at"] == "2026-12-27T08:00:00Z"
        assert report["messages"][0]["url"] == POST
        assert "one&two\nthree" in report["text"]
        assert "outside" not in report["text"] and "unrelated" not in report["text"]
        one = telegram.fetch_telegram(POST + "?single=true", {})
        assert "new" not in one["messages"][0]["text"]
        assert [m["id"] for m in one["messages"]] == ["42"]
        request = get.call_args.args[0]
        assert request.full_url == CHANNEL + "/42"
        assert not {"cookie", "authorization"} & {k.lower() for k, _ in request.header_items()}


@pytest.mark.parametrize(("body", "kind"), [
    ("<html>no cards</html>", "UPSTREAM_BROKEN"), (card(44, "another post"), "EMPTY_RESULT"),
    (card(42, ""), "EMPTY_RESULT"), (card(42, "<script>noise</script>"), "EMPTY_RESULT"),
])
def test_no_unrelated_content_or_fake_success(body, kind):
    with patch("urllib.request.urlopen", return_value=Response(body)), pytest.raises(telegram.TelegramError) as err:
        telegram.fetch_telegram(POST, {})
    assert err.value.error_class == kind


@pytest.mark.parametrize(("status", "expected"), [(403, "PLATFORM_BLOCKED"), (429, "RATE_LIMITED"),
                                                    (404, "EMPTY_RESULT"), (503, "UPSTREAM_BROKEN")])
def test_http_error_classes(status, expected):
    error = urllib.error.HTTPError(CHANNEL, status, "upstream", {}, None)
    with patch("urllib.request.urlopen", side_effect=error), pytest.raises(telegram.TelegramError) as exc:
        telegram.fetch_telegram(CHANNEL, {})
    assert exc.value.error_class == expected


def test_route_doctor_and_distill_are_all_wired(tmp_path, monkeypatch, capsys):
    assert distill.platform_for_url(CHANNEL) == distill.platform_for_url(POST) == "telegram"
    assert load_registry()["actions"]["fetch_telegram"]["channels"][0]["id"] == "telegram_public"
    with patch("urllib.request.urlopen", return_value=Response(card(1, "text", "telegram"))):
        assert doctor(action="fetch_telegram")[0]["status"] == "ok"
    with patch("urllib.request.urlopen", return_value=Response()):
        monkeypatch.setattr(sys, "argv", ["air", "fetch", CHANNEL, "--limit", "1", "--json"])
        __main__.main()
        assert json.loads(capsys.readouterr().out)["messages"][0]["id"] == "43"
        report = distill.prepare_distill(POST, output_dir=tmp_path)
        assert report["fetch_channel"] == "telegram_public"
        assert report["provenance"]["text_source"] == "telegram_public_post"
        assert "one&two" in (tmp_path / "source.md").read_text()
        assert "/43" not in (tmp_path / "source.md").read_text()
        monkeypatch.setattr(pipeline, "_distill", lambda text, **kw: "# digest\n" + text)
        run = pipeline.run_pipeline(source="telegram", url=CHANNEL, output_dir=tmp_path / "pipeline")
    assert len(run["archived"]) == 1 and not run["errors"]
    assert run["fetches"][0]["channel"] == "telegram_public"
    assert pipeline.discover_all_candidates(query="news", sources=["telegram"])["platforms"] == {
        "telegram": {"skipped": "url_only"}}

def test_telegram_url_is_not_claimed_by_other_direct_routes():
    result = pipeline.discover_all_candidates(url=POST, sources=["x", "xiaoyuzhou", "telegram"])
    assert not result["errors"]
    assert [item.platform for item in result["candidates"]] == ["telegram"]
    assert result["candidates"][0].fetchability == "ok"
