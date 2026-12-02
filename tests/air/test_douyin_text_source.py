"""抖音 text_source 的归档口径（D4 余部）：有值才写、无值省略、蒸馏输入 = ASR 全文。

离线：发现 / 抓取 / 蒸馏都被换掉，不触网。真跑清账见归档的实测输出。
"""

from unittest import mock

import yaml

from air import pipeline
from air.models import Candidate

VIDEO_URL = "https://www.douyin.com/video/7686522193719122929"


def _candidate():
    return Candidate("douyin", "抖音标题", VIDEO_URL, VIDEO_URL, "作者", None, None,
                     "ok", "douyin_ego", "now", "咖啡")


def _run(tmp_path, fetched):
    def fake_discover(**kwargs):
        return [_candidate()], {}, "douyin_ego"

    with mock.patch.object(pipeline, "_discover", fake_discover), \
         mock.patch.object(pipeline, "select_candidates", lambda c, q, top=1: (c, {})), \
         mock.patch.object(pipeline, "fetch_candidate", lambda candidate, health=None: dict(fetched)), \
         mock.patch.object(pipeline, "_distill", lambda text, **kwargs: "# 蒸馏标题\n\n正文"):
        report = pipeline.run_pipeline(source="douyin", query="咖啡",
                                       output_dir=str(tmp_path), run_id="text-source")
    archive = (tmp_path / report["archived"][0]).read_text(encoding="utf-8")
    return report, yaml.safe_load(archive.split("---", 2)[1])


def _fetched(**overrides):
    payload = {"url": VIDEO_URL, "text": "ASR 全文" * 100, "complete": True,
               "channel": "douyin_detail", "text_len": 600,
               "text_source": "audio_transcript", "attempts": ["douyin_detail"],
               "title": "抖音标题"}
    payload.update(overrides)
    payload["text_len"] = len(payload["text"])
    return payload


def test_audio_transcript_source_lands_in_both_the_front_matter_and_the_manifest(tmp_path):
    report, metadata = _run(tmp_path, _fetched())

    assert metadata["text_source"] == "audio_transcript"
    assert report["fetches"][0]["text_source"] == "audio_transcript"


def test_without_a_source_value_the_field_is_omitted_not_faked(tmp_path):
    report, metadata = _run(tmp_path, _fetched(text_source=""))

    assert "text_source" not in metadata
    assert "text_source" not in report["fetches"][0]


def test_the_distill_input_is_the_whole_transcript(tmp_path):
    """正文就是蒸馏稿；ASR 全文全长进模型，不被额外截断。"""
    transcript = "转写正文" * 500
    _report, metadata = _run(tmp_path, _fetched(text=transcript))

    assert metadata["content_chars"] == len(transcript)
    assert metadata["distill_input_chars"] == len(transcript)
    assert metadata["truncated_for_distill"] is False
