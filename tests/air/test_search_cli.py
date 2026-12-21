"""``air search`` 的离线契约：归纳段、前 10 条、两份落盘产物、模型缺失时不报错。

全部离线：发现环节被固定候选集替换，模型调用换成假客户端 —— 0 真实请求。
"""

import json
import sys

import pytest

from air.models import Candidate


class FakeClient:
    """最小模型客户端：记录提示词，返回预置文本（或抛预置异常）。"""

    def __init__(self, text="这批结果整体在讲记忆系统的工程实现。", *, error=None):
        self.text = text
        self.error = error
        self.calls = []
        self.model = "fake/model"
        self.base_url = "https://fake.example/v1"

    def run(self, system, user):
        self.calls.append({"system": system, "user": user})
        if self.error is not None:
            raise self.error
        return self.text


def _candidate(platform, title, url, *, author="", published=None, views=0, query="记忆系统"):
    return Candidate(platform, title, url, "", author, published, {"view_count": views},
                     "unknown", "test_channel", "2026-12-03T00:00:00Z", query)


def _pool(count=12, query="记忆系统"):
    platforms = ["youtube", "bilibili", "rss", "github"]
    return [
        _candidate(platforms[index % len(platforms)], f"记忆系统 话题 {index}",
                   f"https://example.com/item-{index}", author=f"作者{index}",
                   published="2026-12-0%dT00:00:00Z" % (index % 9 + 1), views=100 - index,
                   query=query)
        for index in range(1, count + 1)
    ]


def _fake_discovery(candidates, errors=None):
    """把 air.search 里的多平台发现换成固定候选集。"""
    calls = []

    def fake(*, query=None, top=1, sources=None):
        calls.append({"query": query, "top": top, "sources": sources})
        return {"candidates": list(candidates),
                "platforms": {"youtube": {"discovered_channel": "test_channel",
                                          "discovered": len(candidates),
                                          "kept": len(candidates)}},
                "duplicates": [], "errors": list(errors or []), "quality_dropped": {},
                "counters": {"discover_actions": {}}}

    fake.calls = calls
    return fake


def _install(monkeypatch, candidates, errors=None):
    from air import search

    fake = _fake_discovery(candidates, errors)
    monkeypatch.setattr(search, "discover_all_candidates", fake)
    return fake


# ---------------------------------------------------------------- 归纳 + 落盘

def test_a_search_writes_the_summary_and_the_top_ten(monkeypatch, tmp_path):
    from air import search

    _install(monkeypatch, _pool(12))
    client = FakeClient("这批标题集中在记忆系统的工程侧：多数在讲向量库与检索，少数提到评测分歧。")
    report = search.run_search("记忆系统", top=10, output_dir=tmp_path / "run", client=client)

    # 归纳段生成、状态明确
    assert report["summary"]["status"] == "ok"
    assert "多数在讲向量库与检索" in report["summary"]["text"]
    # 只调 1 次模型
    assert len(client.calls) == 1
    # 提示词只给标题/平台/作者：候选 URL 不进提示词，模型没有引用链接的抓手
    prompt = client.calls[0]["user"]
    assert "记忆系统 话题 3" in prompt and "youtube" in prompt
    assert "https://example.com/item-3" not in prompt
    assert "不许逐条摘要" in prompt and "不要输出任何链接" in prompt
    # 清单前 10 条
    assert len(report["candidates"]) == 12
    assert report["top"] == 10

    markdown = (tmp_path / "run" / "search.md").read_text(encoding="utf-8")
    assert "## 归纳" in markdown and "多数在讲向量库与检索" in markdown
    assert "## 清单（前 10 条）" in markdown
    rows = [line for line in markdown.splitlines() if line[:1].isdigit() and "｜" in line]
    assert len(rows) == 10
    # 每条都带标题 / 平台 / 链接
    assert "记忆系统 话题 1 ｜" in markdown and "https://example.com/item-1" in markdown
    assert "记忆系统 话题 12" not in markdown  # 第 11、12 条只在完整清单里
    assert "## 边界说明" in markdown

    payload = json.loads((tmp_path / "run" / "search.json").read_text(encoding="utf-8"))
    assert payload["query"] == "记忆系统" and payload["total"] == 12
    assert payload["summary"]["text"] == report["summary"]["text"]
    assert len(payload["candidates"]) == 12
    assert payload["boundary"] and payload["artifacts"]["markdown"].endswith("search.md")


def test_summaries_are_capped_and_the_boundary_says_so(monkeypatch, tmp_path):
    from air import search

    _install(monkeypatch, _pool(60))
    client = FakeClient("归纳正文")
    report = search.run_search("记忆系统", top=10, output_dir=tmp_path, client=client)

    assert report["summary"]["source_items"] == search.SUMMARY_MAX_ITEMS
    assert any(str(search.SUMMARY_MAX_ITEMS) in note for note in report["boundary"])


# ---------------------------------------------------------------- 退化路径

def test_no_summary_lists_only_and_never_calls_the_model(monkeypatch, tmp_path):
    from air import search

    _install(monkeypatch, _pool(3))
    client = FakeClient()
    report = search.run_search("记忆系统", top=10, with_summary=False,
                               output_dir=tmp_path, client=client)

    assert client.calls == []
    assert report["summary"]["status"] == "skipped"
    assert report["candidates"]
    markdown = (tmp_path / "search.md").read_text(encoding="utf-8")
    assert "按 --no-summary 跳过归纳" in markdown


def test_a_missing_model_degrades_instead_of_raising(monkeypatch, tmp_path):
    from air import search

    _install(monkeypatch, _pool(3))
    monkeypatch.delenv("AIR_DISTILL_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "absent.toml"))

    report = search.run_search("记忆系统", top=10, output_dir=tmp_path)

    assert report["summary"]["status"] == "not_configured"
    assert search.SUMMARY_NOT_CONFIGURED in report["summary"]["note"]
    assert report["candidates"]  # 清单照样出
    assert (tmp_path / "search.json").exists()


def test_an_empty_pool_does_not_call_the_model(monkeypatch, tmp_path):
    from air import search

    _install(monkeypatch, [])
    client = FakeClient()
    report = search.run_search("记忆系统", top=10, output_dir=tmp_path, client=client)

    assert client.calls == []
    assert report["summary"]["status"] == "empty"
    assert report["candidates"] == []


def test_a_model_failure_is_reported_but_the_list_survives(monkeypatch, tmp_path):
    from air import search
    from everything_distill.runner import RunnerError

    _install(monkeypatch, _pool(2))
    report = search.run_search("记忆系统", top=10, output_dir=tmp_path,
                               client=FakeClient(error=RunnerError("模型接口 HTTP 401")))

    assert report["summary"]["status"] == "failed"
    assert "HTTP 401" in report["summary"]["detail"]
    assert len(report["candidates"]) == 2


def test_a_summary_citing_an_unknown_link_is_flagged(monkeypatch, tmp_path):
    from air import search

    _install(monkeypatch, _pool(2))
    report = search.run_search(
        "记忆系统", top=10, output_dir=tmp_path,
        client=FakeClient("详见 https://made-up.example/x 这篇文章。"))

    assert any("候选集之外的链接" in note and "made-up.example" in note
               for note in report["boundary"])


# ---------------------------------------------------------------- 选优与来源

def test_duplicates_are_dropped_and_relevance_wins(monkeypatch, tmp_path):
    from air import search

    pool = [
        _candidate("youtube", "无关内容", "https://example.com/a", views=999),
        _candidate("rss", "记忆系统 实践", "https://example.com/b?utm_source=x", views=1),
        _candidate("github", "记忆系统 实践", "https://example.com/b", views=5),
    ]
    _install(monkeypatch, pool)
    report = search.run_search("记忆系统", top=10, output_dir=tmp_path, client=FakeClient())

    urls = [row["url"] for row in report["candidates"]]
    assert urls[0] == "https://example.com/b?utm_source=x"  # 命中关键词的排前面
    assert len(urls) == 2  # canonical URL 去重掉一条
    assert report["quality_dropped"]["selection"]["duplicate"] == 1


def test_sources_filter_is_passed_through(monkeypatch, tmp_path):
    from air import search

    fake = _install(monkeypatch, _pool(2))
    search.run_search("记忆系统", sources=["youtube"], top=5, output_dir=tmp_path,
                      client=FakeClient())

    assert fake.calls[0]["sources"] == ["youtube"]


def test_unknown_source_is_rejected():
    from air.pipeline import discover_all_candidates

    with pytest.raises(ValueError, match="unsupported source"):
        discover_all_candidates(query="x", sources=["nope"])


def test_a_failed_platform_is_named_in_the_boundary(monkeypatch, tmp_path):
    from air import search

    _install(monkeypatch, _pool(3),
             errors=[{"platform": "weibo", "error_class": "NEED_CONFIG",
                      "detail": "未配置浏览器桥"}])
    report = search.run_search("记忆系统", top=10, output_dir=tmp_path, client=FakeClient("归纳"))

    assert any("本轮没出结果的平台" in note and "weibo（NEED_CONFIG）" in note
               for note in report["boundary"])
    assert "weibo（NEED_CONFIG）" in (tmp_path / "search.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- CLI

def test_cli_search_prints_summary_and_top_ten(monkeypatch, tmp_path, capsys):
    from air import __main__ as air_main

    _install(monkeypatch, _pool(12))
    monkeypatch.setattr("air.search.default_summary_client", lambda: FakeClient("归纳：标题集中在工程侧。"))
    monkeypatch.setattr(sys, "argv", ["air", "search", "记忆系统", "--top", "10",
                                      "--output-dir", str(tmp_path)])

    air_main.main()
    out = capsys.readouterr().out
    assert "归纳：标题集中在工程侧。" in out
    assert "## 前 10 条（共 12 条候选）" in out
    assert out.count("https://example.com/item-") == 10
    assert (tmp_path / "search.md").exists() and (tmp_path / "search.json").exists()


def test_cli_search_no_summary_exits_zero(monkeypatch, tmp_path, capsys):
    from air import __main__ as air_main

    _install(monkeypatch, _pool(4))
    monkeypatch.setattr("air.search.default_summary_client",
                        lambda: pytest.fail("--no-summary must not build a client"))
    monkeypatch.setattr(sys, "argv", ["air", "search", "记忆系统", "--no-summary",
                                      "--output-dir", str(tmp_path)])

    air_main.main()  # 不抛 SystemExit 就是退出码 0
    out = capsys.readouterr().out
    assert "按 --no-summary 跳过归纳" in out


def test_cli_search_without_a_model_exits_zero_with_a_clear_note(monkeypatch, tmp_path, capsys):
    from air import __main__ as air_main

    _install(monkeypatch, _pool(4))
    monkeypatch.delenv("AIR_DISTILL_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "absent.toml"))
    monkeypatch.setattr(sys, "argv", ["air", "search", "记忆系统", "--output-dir", str(tmp_path)])

    air_main.main()
    out = capsys.readouterr().out
    assert "未配置模型，未做归纳" in out
    assert (tmp_path / "search.md").exists()


def test_cli_search_json_reports_the_summary_status(monkeypatch, tmp_path, capsys):
    from air import __main__ as air_main

    _install(monkeypatch, _pool(2))
    monkeypatch.setattr("air.search.default_summary_client", lambda: FakeClient("归纳正文"))
    monkeypatch.setattr(sys, "argv", ["air", "search", "记忆系统", "--json",
                                      "--output-dir", str(tmp_path)])

    air_main.main()
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["status"] == "ok"
    assert payload["query"] == "记忆系统"


def test_cli_search_without_a_query_exits_nonzero(monkeypatch):
    from air import __main__ as air_main

    monkeypatch.setattr(sys, "argv", ["air", "search"])
    with pytest.raises(SystemExit) as caught:
        air_main.main()
    assert caught.value.code != 0


def test_run_search_resolves_relative_run_dir_to_absolute_artifact_paths(monkeypatch, tmp_path):
    from pathlib import Path
    from air import search

    _install(monkeypatch, _pool(2))
    monkeypatch.chdir(tmp_path)

    report = search.run_search("记忆系统", top=2, with_summary=False, run_id="rel-run")
    md_path = Path(report["artifacts"]["markdown"])
    json_path = Path(report["artifacts"]["json"])
    assert md_path.is_absolute()
    assert json_path.is_absolute()
    assert md_path == (tmp_path / "runs" / "rel-run" / "search.md").resolve()
    assert json_path == (tmp_path / "runs" / "rel-run" / "search.json").resolve()
    assert md_path.exists() and json_path.exists()

