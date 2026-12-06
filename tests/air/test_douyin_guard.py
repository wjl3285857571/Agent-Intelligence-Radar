"""抖音链接不得落到通用网页阅读（"Please wait..." 空壳事故的回归闸门）。

这两条断言的是「无可用通道时明确报错」这一条口径，与通道本身无关，所以单列。
"""

from datetime import datetime, timezone

import pytest

from air.errors import ErrorClass
from air.models import Candidate
from air.registry import AllChannelsFailed

SHORT_NOTE = "https://v.douyin.com/Ab7pNTnyT4w/"


def _candidate(url, platform="douyin"):
    return Candidate(platform, url.rsplit("/", 1)[-1], url, url, "", None, None,
                     "ok", "direct", datetime.now(timezone.utc).isoformat(), "",
                     needs_browser=False)


def test_generic_http_never_fetches_a_douyin_url(monkeypatch):
    """抖音链接不得落到 read_web / generic_http（"Please wait..." 空壳事故）。"""
    from air import pipeline

    def boom(url, params):
        raise AssertionError("抖音链接绝不能走 generic_http")

    monkeypatch.setattr(pipeline, "_read_web", boom)

    with pytest.raises(pipeline.PipelineError) as caught:
        pipeline.fetch_candidate(_candidate(SHORT_NOTE, platform="web"))
    assert caught.value.error_class == ErrorClass.INPUT_ERROR.value
    assert "douyin" in str(caught.value)


def test_douyin_unsupported_page_reports_input_error_not_shell_text(monkeypatch):
    """不支持的抖音页面（用户主页）→ 明确 INPUT_ERROR，不是 "Please wait..."。"""
    from air import pipeline

    def boom(url, params):
        raise AssertionError("抖音链接绝不能走 generic_http")

    monkeypatch.setattr(pipeline, "_read_web", boom)

    with pytest.raises(AllChannelsFailed) as caught:
        pipeline.fetch_candidate(_candidate("https://www.douyin.com/user/MS4wLjABAAAA"))
    assert caught.value.error_class == ErrorClass.INPUT_ERROR.value
    assert "Please wait" not in str(caught.value)
