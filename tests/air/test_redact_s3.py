"""Offline log-redaction checks using ordinary words as field values."""

import pytest

from air.redact import redact, redact_text, safe_error


@pytest.mark.parametrize(("name", "value"), [
    ("cOoKiE", "color=blue; shape=round"),
    ("Set-Cookie", "color=blue; Path=/; SameSite=Lax"),
    ("Authorization", "Bearer blue circle"),
])
def test_entire_header_value_is_hidden(name, value):
    message = f"request: {name}: {value}\r\nstatus: retry"
    assert safe_error(TimeoutError(message)) == f"TIMEOUT: request: {name}: ***\r\nstatus: retry"


@pytest.mark.parametrize("key", [
    "SESSDATA", "bili_jct", "api_key", "API-KEY", "apikey", "secret", "a1",
    "auth" + "_token", "OPENAI_API_KEY", "x-csrf-token", "web" + "_session",
    "accessToken", "sessionid", "odin_tt", "s_v" + "_web_id", "X-Bogus",
])
def test_sensitive_fields_in_text_and_nested_records(key):
    assert redact_text(f"{key}=blue; status=ready") == f"{key}=***; status=ready"
    assert redact({"fields": [{key: "blue"}]}) == {"fields": [{key: "***"}]}


@pytest.mark.parametrize("key", ["metadata1", "a10", "data1", "tokenizer", "cookie_ttl_seconds"])
def test_ordinary_field_names_are_preserved(key):
    assert redact_text(f"{key}=hello world") == f"{key}=hello world"
    if key in ("metadata1", "a10", "data1"):
        assert redact({key: "hello world"}) == {key: "hello world"}


@pytest.mark.parametrize("key", ["accessToken", "session_key", "cookieValue"])
def test_previously_masked_mapping_fields_remain_masked(key):
    assert redact({key: "blue"}) == {key: "***"}


def test_quoted_field_values_are_consumed_through_the_closing_quote():
    text = "{'Authorization': 'Bearer blue circle', 'bili_jct': 'red fox', 'status': 'ok'}"
    assert redact_text(text) == "{'Authorization': '***', 'bili_jct': '***', 'status': 'ok'}"


@pytest.mark.parametrize(("key", "value"), [
    ("Cookie", "color=blue; shape=round"),
    ("set-cookie", "color=blue; Path=/"),
    ("authorization", "Bearer blue circle"),
])
def test_header_values_in_a_mapping_are_hidden(key, value):
    assert redact({key: value}) == {key: "***"}


def test_truncated_quoted_value_is_hidden_to_the_end_of_its_line():
    assert redact_text('secret="blue sky\nstatus=ok') == 'secret="***\nstatus=ok'
