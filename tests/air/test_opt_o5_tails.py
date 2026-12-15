"""O5 · 微博互动量映射 + 溯源字段的代码断言。

- 微博互动量：桥脚本把列表 JSON 的 reposts_count / comments_count /
  attitudes_count 随行带出，映射进 Candidate.metrics（缺就不给，不补 0）。
- 溯源字段：归档 provenance 共 18 个，含 distill_depth / distill_sampled。
  历史对照（改前 16 个 / 审计文档口径 / S5 冒烟矩阵）依赖历史 commit 与历史
  实测输出的字面量，已移出主套件（T5 搬家）。

全部离线：桥脚本用假桥驱动，不触网。
"""

import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from air.health import HealthStore

REPO = Path(__file__).resolve().parents[2]
BRIDGE = REPO / "examples" / "browser_bridge" / "weibo_guest.sh"


# ---------------------------------------------------------------- 微博互动量


def _driver(tmp_path, results):
    """A fake browser bridge: prints one JSON line, like the real bridges."""
    driver = tmp_path / "weibo_driver.py"
    payload = json.dumps({"results": results, "complete": True}, ensure_ascii=False)
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({payload!r})\n",
        encoding="utf-8",
    )
    return driver


def _disable_visitor(monkeypatch):
    from air.discover import weibo_visitor
    from air.errors import ErrorClass

    def _skip(query, params=None):
        raise weibo_visitor.WeiboVisitorError(ErrorClass.NEED_CONFIG, "visitor disabled in bridge test")

    monkeypatch.setattr(weibo_visitor, "search_weibo_visitor", _skip)


def test_weibo_metrics_map_the_captured_interaction_counts(tmp_path, monkeypatch):
    _disable_visitor(monkeypatch)
    from air.discover.site_search import discover_weibo

    driver = _driver(tmp_path, [{
        "title": "条目", "url": "https://m.weibo.cn/status/1", "author": "作者",
        "published_at": "2026-12-01T00:00:00Z",
        "reposts_count": 12, "comments_count": 3, "attitudes_count": 40,
    }])
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))

    candidates, dropped, channel = discover_weibo(
        "关键词", 5, health=HealthStore(tmp_path / "health.json"))

    assert channel == "weibo_guest"
    assert len(candidates) == 1
    assert candidates[0].metrics == {
        "reposts_count": 12, "comments_count": 3, "attitudes_count": 40,
    }


def test_weibo_metrics_omit_counts_the_upstream_did_not_send(tmp_path, monkeypatch):
    """上游没给的计数不补 0：缺就是缺，别让 0 混进热度口径。"""
    _disable_visitor(monkeypatch)
    from air.discover.site_search import discover_weibo

    driver = _driver(tmp_path, [{
        "title": "条目", "url": "https://m.weibo.cn/status/1", "author": "作者",
        "comments_count": 3,
    }])
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))

    candidates, _dropped, _channel = discover_weibo(
        "关键词", 5, health=HealthStore(tmp_path / "health.json"))

    assert candidates[0].metrics == {"comments_count": 3}


def test_weibo_metrics_are_none_when_no_count_is_captured(tmp_path, monkeypatch):
    _disable_visitor(monkeypatch)
    from air.discover.site_search import discover_weibo

    driver = _driver(tmp_path, [{
        "title": "条目", "url": "https://m.weibo.cn/status/1", "author": "作者",
    }])
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))

    candidates, _dropped, _channel = discover_weibo(
        "关键词", 5, health=HealthStore(tmp_path / "health.json"))

    assert candidates[0].metrics is None


def test_weibo_metrics_ignore_non_numeric_counts(tmp_path, monkeypatch):
    _disable_visitor(monkeypatch)
    from air.discover.site_search import discover_weibo

    driver = _driver(tmp_path, [{
        "title": "条目", "url": "https://m.weibo.cn/status/1", "author": "作者",
        "reposts_count": "12", "comments_count": True, "attitudes_count": 5,
    }])
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))

    candidates, _dropped, _channel = discover_weibo(
        "关键词", 5, health=HealthStore(tmp_path / "health.json"))

    assert candidates[0].metrics == {"attitudes_count": 5}


def test_weibo_metrics_do_not_change_the_current_interaction_sorting():
    """只备数据不改今天的排序口径：上游原名不进 pipeline._interaction 的通用键。"""
    from air.discover.weibo import WEIBO_METRIC_KEYS
    from air.pipeline import _interaction

    common_keys = ("view_count", "play", "likes", "like", "comments", "comment", "favorites")
    assert not set(WEIBO_METRIC_KEYS) & set(common_keys)


def test_bridge_script_carries_the_interaction_counts_and_stays_valid():
    text = BRIDGE.read_text(encoding="utf-8")
    for key in ("reposts_count", "comments_count", "attitudes_count"):
        assert key in text
    result = subprocess.run(["bash", "-n", str(BRIDGE)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


# ---------------------------------------------------------------- 溯源字段（代码断言）
#
# 只钉当前代码的契约。历史对照（改前 16 个字段、审计文档口径、S5 冒烟矩阵）
# 依赖历史 commit 与历史实测输出的字面量，已移出主套件（T5 搬家）。


def test_provenance_fields_include_depth_and_sampling() -> None:
    """归档 provenance：18 个字段，且包含 distill_depth / distill_sampled。"""
    from air.pipeline import REQUIRED_PROVENANCE

    assert len(REQUIRED_PROVENANCE) == 18
    assert "distill_depth" in REQUIRED_PROVENANCE
    assert "distill_sampled" in REQUIRED_PROVENANCE

