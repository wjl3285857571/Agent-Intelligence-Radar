"""水位文件损坏（C5）：报错停下、原件不覆盖不删除、写入走 mkstemp。"""

import json
import tempfile

import pytest

from air.discover.watermarks import WatermarkCorrupted, WatermarkStore
from air.errors import classify


class _Candidate:
    def __init__(self, url, published_at=None):
        self.url = url
        self.canonical_url = url
        self.published_at = published_at


def _corrupt(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"hn": {"last_seen_id": "https://example.com/1"', encoding="utf-8")
    return path.read_bytes()


def test_corrupt_watermark_raises_and_keeps_the_file_byte_identical(tmp_path):
    path = tmp_path / "watermarks.json"
    original = _corrupt(path)
    store = WatermarkStore(path)

    with pytest.raises(WatermarkCorrupted) as caught:
        store.read()

    message = str(caught.value)
    assert str(path) in message
    assert "left untouched" in message
    assert "repair the JSON by hand" in message
    assert classify(caught.value).error_class.value == "INPUT_ERROR"
    assert path.read_bytes() == original


def test_filter_new_and_update_never_rewrite_a_corrupt_file(tmp_path):
    path = tmp_path / "watermarks.json"
    original = _corrupt(path)
    store = WatermarkStore(path)

    with pytest.raises(WatermarkCorrupted):
        store.filter_new("hn", [_Candidate("https://example.com/2")])
    with pytest.raises(WatermarkCorrupted):
        store.update("hn", _Candidate("https://example.com/2"))

    assert path.read_bytes() == original
    assert [item.name for item in tmp_path.iterdir()] == ["watermarks.json"]


def test_a_missing_file_is_an_empty_watermark_not_a_corruption(tmp_path):
    store = WatermarkStore(tmp_path / "watermarks.json")
    assert store.read() == {}
    assert store.filter_new("hn", [_Candidate("https://example.com/1")]) != []


def test_update_writes_through_mkstemp_and_leaves_no_temp_file(tmp_path, monkeypatch):
    path = tmp_path / "watermarks.json"
    store = WatermarkStore(path)
    calls = []
    real = tempfile.mkstemp

    def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return real(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkstemp", spy)

    store.update("hn", _Candidate("https://example.com/1", "2026-12-02T00:00:00Z"))

    assert len(calls) == 1
    assert json.loads(path.read_text(encoding="utf-8"))["hn"]["last_seen_id"] == "https://example.com/1"
    assert sorted(item.name for item in tmp_path.iterdir()) == ["watermarks.json"]


def test_two_consecutive_updates_both_land_intact(tmp_path):
    path = tmp_path / "watermarks.json"
    store = WatermarkStore(path)

    store.update("hn", _Candidate("https://example.com/1"))
    store.update("rss", _Candidate("https://example.com/2"))

    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == {"hn", "rss"}
    assert data["hn"]["last_seen_id"] == "https://example.com/1"
