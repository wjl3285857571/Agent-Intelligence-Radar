"""B6：所有通道的 published_at 统一成 UTC ISO（Z 收尾）。

离线用例，不触网。覆盖主要通道的「源头时区」差异：
epoch（bilibili / yt-dlp）、ISO 带偏移 / 无时区（github / 微博桥）、
RFC-2822 带偏移（RSS / X）、以及不可解析的日期（一律 None，不原样透传）。
"""

from air.common import normalize_datetime


def test_auto_parses_epoch_iso_and_rfc2822_into_utc_z():
    assert normalize_datetime(1700000000, "auto") == "2023-11-14T22:13:20Z"
    assert normalize_datetime("2024-01-02T03:04:05Z", "auto") == "2024-01-02T03:04:05Z"
    assert normalize_datetime("Tue, 02 Jan 2024 03:04:05 GMT", "auto") == "2024-01-02T03:04:05Z"


def test_a_non_utc_offset_is_converted_to_utc():
    # 北京时间 11:04:05 == UTC 03:04:05
    assert normalize_datetime("2024-01-02T11:04:05+08:00", "auto") == "2024-01-02T03:04:05Z"
    assert normalize_datetime("Tue, 02 Jan 2024 11:04:05 +0800", "auto") == "2024-01-02T03:04:05Z"


def test_a_naive_timestamp_is_interpreted_as_utc_not_local_time():
    # B6 口径：源头无时区按平台时区解释。GitHub / yt-dlp / 小宇宙 / 微博桥都给 UTC，
    # 因此默认按 UTC —— 按本机时区（Asia/Shanghai）会整体偏 8 小时。
    assert normalize_datetime("2024-01-02T03:04:05", "auto") == "2024-01-02T03:04:05Z"
    assert normalize_datetime("2024-01-02T03:04:05", "iso") == "2024-01-02T03:04:05Z"


def test_microseconds_are_trimmed_not_dropped_or_padded():
    assert normalize_datetime("2021-04-06T13:00:00.525Z", "auto") == "2021-04-06T13:00:00.525Z"
    assert normalize_datetime("2021-04-06T13:00:00.525000Z", "auto") == "2021-04-06T13:00:00.525Z"
    assert normalize_datetime("2021-04-06T13:00:00.000Z", "auto") == "2021-04-06T13:00:00Z"


def test_unparseable_dates_become_none_not_raw_strings():
    assert normalize_datetime("昨天下午", "auto") is None
    assert normalize_datetime("", "auto") is None
    assert normalize_datetime(None, "auto") is None


# ------------------------------------------------------------------ 各通道


def test_rss_pub_date_with_offset_is_converted_to_utc():
    from air.discover.rss import parse_feed

    payload = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<item><title>条目</title><link>https://example.com/1</link>"
        "<pubDate>Tue, 02 Jan 2024 11:04:05 +0800</pubDate></item>"
        "</channel></rss>"
    ).encode("utf-8")
    rows, _dropped = parse_feed(payload, "https://example.com/feed", "rss_http", "")
    assert rows[0].published_at == "2024-01-02T03:04:05Z"


def test_rss_unparseable_date_is_none_not_a_raw_string():
    from air.discover.rss import parse_feed

    payload = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<item><title>条目</title><link>https://example.com/1</link>"
        "<pubDate>昨天</pubDate></item>"
        "</channel></rss>"
    ).encode("utf-8")
    rows, _dropped = parse_feed(payload, "https://example.com/feed", "rss_http", "")
    assert rows[0].published_at is None


def test_site_search_bridge_payload_is_utc_iso_or_none():
    from air.discover.site_search import _candidate

    weibo = _candidate({"title": "微博条目", "url": "https://m.weibo.cn/status/1",
                        "published_at": "2026-11-29T10:00:00.000Z"}, "weibo", "weibo_guest", "q")
    assert weibo.published_at == "2026-11-29T10:00:00Z"

    douyin = _candidate({"title": "抖音条目", "url": "https://www.douyin.com/video/1",
                         "published_at": None}, "douyin", "douyin_ego", "q")
    assert douyin.published_at is None


def test_youtube_upload_date_keeps_utc_midnight():
    from air.discover.youtube import _date_from_ytdlp

    assert _date_from_ytdlp("20261013") == "2026-10-13T00:00:00Z"
    assert _date_from_ytdlp(1700000000) == "2023-11-14T22:13:20Z"
    # 字符串形态的 ISO 也归一成 Z 收尾
    assert _date_from_ytdlp("2024-01-02T03:04:05+00:00") == "2024-01-02T03:04:05Z"
    assert _date_from_ytdlp("not a date") is None


def test_github_naive_iso_is_read_as_utc():
    from air.discover import github

    assert github._published_at("2024-01-02T03:04:05") == "2024-01-02T03:04:05Z"
    assert github._published_at("2024-01-02T03:04:05Z") == "2024-01-02T03:04:05Z"


def test_bilibili_epoch_is_utc_iso():
    from air.discover import bilibili

    assert bilibili._published_at(1700000000) == "2023-11-14T22:13:20Z"
    assert bilibili._published_at(None) is None


def test_x_rfc2822_created_at_is_utc_iso():
    from air.discover import x_timeline

    assert x_timeline._published_at("Wed Nov 29 13:00:00 +0000 2026") == "2026-11-29T13:00:00Z"


def test_xiaoyuzhou_pub_date_is_utc_iso():
    from air.fetch.xiaoyuzhou import _episode_row

    row = _episode_row({"eid": "e0", "title": "第0集",
                        "pubDate": "2021-04-06T13:00:00.525Z"})
    assert row["published_at"] == "2021-04-06T13:00:00.525Z"
