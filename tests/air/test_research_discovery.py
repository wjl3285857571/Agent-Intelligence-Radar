"""Offline hidden-style tests for B1/B2/B3 project and method discovery."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from air.research.plan import decompose
from air.research.projects import (
    LiveProjectBackend,
    build_discovery_queries,
    derive_search_terms,
    run_project_discovery,
    validate_discovery_synthesis,
    write_discovery_outputs,
)
from air.research import run_research


NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
PROJECT_QUERY = "帮我找关于 Agent 自我进化的开源项目"


class FakeBackend:
    """Deterministic project world: keyword-free names, low-star side branches,
    high-star same-name misleaders, concept-only repos, social aliases, forks
    and circular README references."""

    def __init__(self, *, fail_social=None, empty_social=None):
        self.fail_social = dict(fail_social or {})
        self.empty_social = set(empty_social or [])
        self.calls = []
        self.repos = {
            "nagi-lab/aurora": {
                "full_name": "nagi-lab/aurora", "description": "A tiny runtime that lets assistants critique and rewrite their own playbooks",
                "stars": 3, "forks": 0, "pushed_at": "2026-12-20T00:00:00Z", "topics": ["runtime"],
                "owner": "nagi-lab", "default_branch": "main", "archived": False, "license": "MIT",
                "readme": "# Aurora\n\nAurora is an experimental self-improving agent runtime. "
                          "After each task the agent reflects on failures and stores the lesson in memory. "
                          "The reflection step then rewrites its own system prompt for the next attempt. "
                          "See also [Mira](https://github.com/lowstar-dev/mira) for a smaller sibling.",
                "tree": ["aurora/__init__.py", "aurora/reflect.py", "aurora/memory.py", "aurora/rewrite_prompt.py", "README.md"],
                "releases": [{"tag": "v0.2", "name": "reflection loop", "body": "Adds agent self-improvement via trajectory feedback.",
                              "published_at": "2026-12-19T00:00:00Z", "url": "https://github.com/nagi-lab/aurora/releases/tag/v0.2"}],
            },
            "nagi-lab/skill-reflect": {
                "full_name": "nagi-lab/skill-reflect", "description": "Self-improvement toolkit for agents: reflection notes and reusable skills",
                "stars": 1, "forks": 0, "pushed_at": "2026-12-10T00:00:00Z", "topics": ["agent", "reflection"],
                "owner": "nagi-lab", "default_branch": "main", "archived": False, "license": "MIT",
                "readme": "# skill-reflect\n\nCollect failed trajectories and turn them into reusable agent skills. "
                          "Each lesson is stored as a small markdown skill and injected on the next run.",
                "tree": ["skill_reflect/extract.py", "skill_reflect/store.py", "README.md"],
                "releases": [],
            },
            "star-big/agent-evolve": {
                "full_name": "star-big/agent-evolve", "description": "The revolutionary self-evolving agent platform for everyone",
                "stars": 50000, "forks": 900, "pushed_at": "2026-12-30T00:00:00Z", "topics": ["agent", "self-evolving"],
                "owner": "star-big", "default_branch": "main", "archived": False, "license": "Apache-2.0",
                "readme": "# agent-evolve\n\nThe revolutionary self-evolving agent platform. Join our community today!",
                "tree": ["README.md", "docs/vision.md", "docs/roadmap.md"],
                "releases": [],
            },
            "idea-only/self-evolving-agents": {
                "full_name": "idea-only/self-evolving-agents", "description": "A concept note about self-evolving agents",
                "stars": 12, "forks": 1, "pushed_at": "2026-11-01T00:00:00Z", "topics": ["agent"],
                "owner": "idea-only", "default_branch": "main", "archived": False, "license": None,
                "readme": "# Idea\n\nWe describe what a self-improving agent could look like. No implementation is provided yet.",
                "tree": ["README.md", "notes/concept.md"],
                "releases": [],
            },
            "lowstar-dev/mira": {
                "full_name": "lowstar-dev/mira", "description": "Small prompt-rewriting helper for assistants",
                "stars": 2, "forks": 0, "pushed_at": "2026-12-28T00:00:00Z", "topics": ["prompts"],
                "owner": "lowstar-dev", "default_branch": "main", "archived": False, "license": "MIT",
                "readme": "# Mira\n\nMira watches failed tasks and rewrites its own prompts from the failure notes. "
                          "It keeps a memory of what worked and what did not, so the self-improving agent loop stays small. "
                          "Back to [Aurora](https://github.com/nagi-lab/aurora).",
                "tree": ["mira/rewrite.py", "mira/memory.py", "README.md"],
                "releases": [],
            },
            "forks/agent-evolve-lab": {
                "full_name": "forks/agent-evolve-lab", "description": "Self-evolving agent lab with reflection memory experiments",
                "stars": 4, "forks": 0, "pushed_at": "2026-12-25T00:00:00Z", "topics": ["reflection", "memory"],
                "owner": "forks", "default_branch": "main", "archived": False, "license": "MIT",
                "readme": "# agent-evolve-lab\n\nFork of agent-evolve that adds a working reflection loop and memory store for self-improvement.",
                "tree": ["lab/reflect.py", "lab/memory.py", "README.md"],
                "releases": [],
            },
            "forks/agent-evolve": {
                "full_name": "forks/agent-evolve", "description": "The revolutionary self-evolving agent platform for everyone",
                "stars": 20, "forks": 0, "pushed_at": "2026-12-29T00:00:00Z", "topics": ["agent", "self-evolving"],
                "owner": "forks", "default_branch": "main", "archived": False, "license": "Apache-2.0",
                "readme": "# agent-evolve fork\n\nNo changes, just an identical copy.",
                "tree": ["README.md", "docs/vision.md"],
                "releases": [],
            },
        }

    def search_repos(self, query, limit=8):
        self.calls.append(("search_repos", query))
        q = query.lower()
        if "mira" in q:
            return [self._row("lowstar-dev/mira")]
        out = []
        if "self-evolving" in q or "self-improving" in q or "self-evolution" in q or "agent" in q:
            out = [self._row("star-big/agent-evolve"), self._row("idea-only/self-evolving-agents"),
                   self._row("nagi-lab/aurora")]
        return out[:limit]

    def repo_details(self, full_name):
        self.calls.append(("repo_details", full_name))
        return self._row(full_name)

    def repo_readme(self, full_name, branch="main"):
        self.calls.append(("repo_readme", full_name))
        return {"path": "README.md", "text": self.repos[full_name]["readme"],
                "url": f"https://github.com/{full_name}/blob/{branch}/README.md"}

    def repo_tree(self, full_name, branch="main"):
        self.calls.append(("repo_tree", full_name))
        return list(self.repos[full_name]["tree"])

    def repo_releases(self, full_name, limit=3):
        return list(self.repos[full_name].get("releases") or [])

    def owner_repos(self, owner, limit=8):
        self.calls.append(("owner_repos", owner))
        return [self._row(name) for name, row in self.repos.items()
                if row["owner"] == owner and name != "nagi-lab/aurora"][:limit]

    def forks(self, full_name, limit=5):
        self.calls.append(("forks", full_name))
        if full_name == "star-big/agent-evolve":
            return [self._row("forks/agent-evolve"), self._row("forks/agent-evolve-lab")]
        return []

    def search_social(self, platform, query, limit=5):
        self.calls.append(("search_social", platform, query))
        if platform in self.fail_social:
            raise RuntimeError(self.fail_social[platform])
        if platform in self.empty_social:
            raise RuntimeError("EMPTY_RESULT: no posts")
        if platform == "x":
            return [
                {"platform": "x", "url": "https://x.com/dev/status/101",
                 "title": "Try Mira - it rewrites its own prompts after failed tasks",
                 "text": "Try Mira - it rewrites its own prompts after failed tasks. ",
                 "author": "dev", "read_fields": ["title", "text"]},
                {"platform": "x", "url": "https://x.com/dev/status/102",
                 "title": "Aurora: small self-improving agent runtime",
                 "text": "Aurora is a small self-improving runtime https://github.com/nagi-lab/aurora",
                 "author": "dev2", "read_fields": ["title", "text"]},
                # Duplicate repost of 101 (same URL) must not count twice.
                {"platform": "x", "url": "https://x.com/dev/status/101",
                 "title": "Try Mira - it rewrites its own prompts after failed tasks",
                 "text": "Try Mira - it rewrites its own prompts after failed tasks. ", "author": "bot"},
            ]
        if platform == "reddit":
            return [{"platform": "reddit", "url": "https://reddit.com/r/agents/comments/abc/evolve",
                     "title": "Anyone tried agent-evolve? Looking for real implementation",
                     "text": "agent-evolve has big stars but is mostly docs", "author": "u1",
                     "read_fields": ["title"]}]
        if platform == "douyin":
            return [{"platform": "douyin", "url": "https://douyin.com/video/1",
                     "title": "开源智能体自我进化项目拆解", "text": "介绍自 evolv 智能体", "author": "d",
                     "read_fields": ["title"]}]
        if platform == "hackernews":
            return [{"platform": "hackernews", "url": "https://news.ycombinator.com/item?id=1",
                     "title": "Show HN: self-evolving agent experiments", "text": "", "author": "h",
                     "read_fields": ["title"]}]
        if platform == "arxiv":
            return [{"platform": "arxiv", "url": "https://arxiv.org/abs/2601.00001",
                     "title": "Self-evolving LLM agents: a survey", "text": "Survey of self-improvement methods.",
                     "author": "a", "read_fields": ["title"]}]
        return []

    def _row(self, name):
        row = dict(self.repos[name])
        row["url"] = f"https://github.com/{name}"
        row.pop("readme", None)
        row.pop("tree", None)
        row.pop("releases", None)
        return row


def _plan(query=PROJECT_QUERY, sources=None, max_requests=None):
    plan = decompose(query, sources=sources, depth="deep")
    plan.update({"run_id": "discovery-fixture", "window": {"days": None, "start_utc": "1970-01-01T00:00:00Z",
                                                          "end_utc": "2027-01-01T12:00:00Z", "open_ended": True},
                 "limits": {"max_total_requests": max_requests or 80, "deadline_seconds": 600.0}})
    return plan


def test_b1_b2_b3_hidden_style_recall_and_false_recommendation_guards(tmp_path):
    backend = FakeBackend()
    plan = _plan()
    result = run_project_discovery(plan, backend, tmp_path, now=NOW)
    rec = {e["repo"] for e in result["recommended"]}
    insuff = {e["repo"]: e for e in result["insufficient"]}
    # Keyword-free name (Aurora) and alias-only project (Mira) are found via
    # implementation/social evidence; low-star author side branch is found via
    # owner expansion; a substantive fork is included.
    assert "nagi-lab/aurora" in rec
    assert "lowstar-dev/mira" in rec
    assert "nagi-lab/skill-reflect" in rec
    assert "forks/agent-evolve-lab" in rec
    # High-star same-name misleader and concept-only repo are never recommended.
    assert "star-big/agent-evolve" not in rec
    assert "idea-only/self-evolving-agents" not in rec
    assert insuff["star-big/agent-evolve"]["status"] == "concept_only"
    assert insuff["idea-only/self-evolving-agents"]["status"] == "concept_only"
    # Identical fork is skipped, duplicate repost deduped, cycles stopped.
    recall = result["recall"]
    assert "forks/agent-evolve" not in rec
    assert "returns" not in rec
    assert recall["social_reposts_deduplicated"] >= 1
    assert "forks/agent-evolve-lab" in recall["discovery_paths"] or recall["discovery_paths"].get("fork", 0) >= 1
    assert recall["discovery_paths"].get("owner", 0) >= 1
    assert recall["discovery_paths"].get("social", 0) >= 1
    assert "lowstar-dev/mira" in recall["recommended_by_social"]
    assert set(recall["recommended_low_star"]) >= {"nagi-lab/aurora", "lowstar-dev/mira"}
    assert any(x["repo"] == "star-big/agent-evolve" for x in recall["rejected_high_star_mismatch"])
    # Coverage: all necessary sources attempted; GitHub covers repo search.
    platforms = result["coverage"]["platforms"]
    assert platforms["github"]["status"] == "ok"
    assert platforms["x"]["status"] == "ok" and platforms["reddit"]["status"] == "ok"
    assert platforms["douyin"]["status"] == "ok" and platforms["hackernews"]["status"] in ("ok", "empty")
    assert result["coverage"]["completion"]["status"] in ("完整通过", "部分完成")
    # Every recommendation carries concrete implementation evidence pointers.
    for entry in result["recommended"]:
        assert entry["evidence_quotes"]
        assert entry["code_file_count"] >= 1
    # Cycles: README back-links must not cause duplicate candidate entries.
    keys = [e["repo_key"] for e in result["evaluations"]]
    assert len(keys) == len(set(keys))


def test_b3_platform_order_and_duplicate_reposts_do_not_change_counts(tmp_path):
    forward = _plan()
    reverse_sources = list(reversed(["github", "x", "reddit", "douyin", "hackernews", "arxiv"]))
    reverse = _plan(sources=reverse_sources)
    r1 = run_project_discovery(forward, FakeBackend(), tmp_path / "f", now=NOW)
    r2 = run_project_discovery(reverse, FakeBackend(), tmp_path / "r", now=NOW)
    assert {e["repo"] for e in r1["recommended"]} == {e["repo"] for e in r2["recommended"]}
    assert r1["recall"]["candidate_pool"] == r2["recall"]["candidate_pool"]
    assert r1["coverage"]["completion"]["status"] == r2["coverage"]["completion"]["status"]
    # Feeding the same social posts twice does not inflate counts.
    class Noisy(FakeBackend):
        def search_social(self, platform, query, limit=5):
            rows = super().search_social(platform, query, limit=limit)
            return rows + list(rows)
    noisy = run_project_discovery(_plan(), Noisy(), tmp_path / "n", now=NOW)
    assert {e["repo"] for e in noisy["recommended"]} == {e["repo"] for e in r1["recommended"]}
    assert noisy["recall"]["candidate_pool"] == r1["recall"]["candidate_pool"]


def test_b2_b3_degraded_sources_are_classified_and_partial_keeps_resume_entry(tmp_path):
    backend = FakeBackend(fail_social={"douyin": "NEED_CONFIG: 未配置浏览器桥"},
                          empty_social={"hackernews"})
    result = run_project_discovery(_plan(), backend, tmp_path, now=NOW)
    gaps = {g["platform"]: g for g in result["coverage"]["gaps"]}
    assert gaps["douyin"]["kind"] == "source_unavailable" and gaps["douyin"]["error_class"] == "NEED_CONFIG"
    assert gaps["hackernews"]["kind"] == "no_results"
    assert "github" not in gaps and "x" not in gaps
    assert result["recommended"]  # other sources still deliver
    assert result["coverage"]["completion"]["status"] == "部分完成"
    assert result["coverage"]["completion"]["complete"] is False
    # Necessary source still attempted even when X returned results first.
    assert any(c[0] == "search_social" and c[1] == "douyin" for c in backend.calls)
    assert any(c[0] == "search_repos" for c in backend.calls)


def test_b2_all_sources_failed_is_explicit_failure(tmp_path):
    class Dead(FakeBackend):
        def search_repos(self, query, limit=8):
            raise RuntimeError("RATE_LIMITED: HTTP 403")
        def search_social(self, platform, query, limit=5):
            raise RuntimeError("NEED_CONFIG: no bridge")
    result = run_project_discovery(_plan(), Dead(), tmp_path, now=NOW)
    assert result["coverage"]["completion"]["status"] == "failed"
    assert result["recommended"] == []
    assert result["coverage"]["gaps"]


def test_b1_b3_budget_exhaustion_interrupts_cleanly_and_records_limit_gap(tmp_path):
    backend = FakeBackend()
    result = run_project_discovery(_plan(max_requests=4), backend, tmp_path, now=NOW)
    assert result["budget"]["used_total"] <= 4
    assert result["budget_exhausted"] is True
    assert result["coverage"]["completion"]["status"] in ("部分完成", "证据不足", "failed")
    # Still kept whatever evidence was read; nothing crashes.
    assert result["evidence_pack"]["items"] is not None


def test_b1_typed_validation_rejects_fabricated_and_concept_only_recommendations(tmp_path):
    backend = FakeBackend()
    plan = _plan()
    result = run_project_discovery(plan, backend, tmp_path, now=NOW)
    pack = result["evidence_pack"]
    evidence_items = {it["evidence_id"]: it for it in pack["items"]}
    aurora_readme = evidence_items["readme:nagi-lab/aurora"]["body"]
    quote = next(line.strip() for line in aurora_readme.splitlines() if "reflects on failures" in line)
    synthesis = {"schema": "air.research.discovery_synthesis.v1", "research_type": "projects",
                 "projects": [
                     {"name": "Aurora", "repo": "nagi-lab/aurora", "url": "https://github.com/nagi-lab/aurora",
                      "mechanism": "反思失败并重写自身提示词", "why": "README 与代码目录均有实现依据",
                      "evidence": [{"evidence_id": "readme:nagi-lab/aurora", "quote": quote},
                                   {"evidence_id": "tree:nagi-lab/aurora", "quote": "aurora/reflect.py"}],
                      "limitations": "星标很少，属于早期实验", "alternatives": "Mira"},
                     {"name": "Agent Evolve", "repo": "star-big/agent-evolve",
                      "mechanism": "自称自我进化平台",
                      "evidence": [{"evidence_id": "readme:star-big/agent-evolve", "quote": "revolutionary"}]},
                     {"name": "Fabricated", "repo": "nagi-lab/aurora", "evidence": []},
                     {"name": "Idea only", "repo": "idea-only/self-evolving-agents",
                      "evidence": [{"evidence_id": "repo:idea-only/self-evolving-agents", "quote": "A concept note"}]},
                     {"name": "Bad quote", "repo": "lowstar-dev/mira",
                      "evidence": [{"evidence_id": "readme:lowstar-dev/mira", "quote": "这句话原文里根本没有"}]},
                     {"name": "Meta only", "repo": "forks/agent-evolve-lab",
                      "evidence": [{"evidence_id": "repo:forks/agent-evolve-lab", "quote": "Self-evolving agent lab"}]},
                 ]}
    validation = validate_discovery_synthesis(synthesis, pack, result)
    recs = [r["repo"] for r in validation["recommendations"]]
    assert recs == ["nagi-lab/aurora"]
    assert any(c["repo"] == "lowstar-dev/mira" for c in validation["citation_issues"])
    insuff_repos = {i.get("repo") for i in validation["insufficient"]}
    assert "star-big/agent-evolve" in insuff_repos and "idea-only/self-evolving-agents" in insuff_repos
    assert "forks/agent-evolve-lab" in insuff_repos  # metadata-only quote is not implementation evidence
    assert len(validation["duplicates_removed"]) == 1  # duplicate repo entry merged


def test_b1_methods_flow_marks_self_authored_examples(tmp_path):
    class GuideBackend(FakeBackend):
        def search_repos(self, query, limit=8):
            return [{"full_name": "guides/prompt-handbook",
                     "url": "https://github.com/guides/prompt-handbook",
                     "description": "Prompt writing guide with examples and best practices",
                     "stars": 300, "pushed_at": "2026-12-01T00:00:00Z", "topics": ["prompt"], "owner": "guides",
                     "default_branch": "main", "archived": False}]
        def repo_details(self, full_name):
            return self.search_repos("x")[0]
        def repo_readme(self, full_name, branch="main"):
            return {"path": "README.md", "text": (
                "# Prompt handbook\n\n"
                "Step 1: state the role and the goal. Step 2: give context and constraints.\n"
                "Example before: write something about our product. Example after: You are a product marketer; "
                "write a 120-word launch email for developers, with one concrete benefit and a clear call to action.\n"
                "Avoid vague adjectives. A common mistake is mixing several tasks into one prompt. "
                "Tips: put the checklist and output format at the end."), "url": "https://github.com/guides/prompt-handbook"}
        def repo_tree(self, full_name, branch="main"):
            return ["README.md", "examples/prompts.md"]
        def search_social(self, platform, query, limit=5):
            if platform == "x":
                return [{"platform": "x", "url": "https://x.com/g/status/1",
                         "title": "Prompt writing tips with before/after examples", "text": "",
                         "author": "g", "read_fields": ["title"]}]
            raise RuntimeError("EMPTY_RESULT: none")

    plan = _plan("怎么更好地写 Prompt？", sources=["github", "x"])
    result = run_project_discovery(plan, GuideBackend(), tmp_path, now=NOW)
    assert any(e["repo"] == "guides/prompt-handbook" for e in result["recommended"])
    pack = result["evidence_pack"]
    readme = next(it for it in pack["items"] if it["evidence_id"] == "readme:guides/prompt-handbook")["body"]
    quote = [ln for ln in readme.splitlines() if ln.startswith("Step 1:")][0]
    synthesis = {"schema": "air.research.discovery_synthesis.v1", "research_type": "methods",
                 "methods": [{"name": "角色+目标+约束+示例", "repo": "guides/prompt-handbook",
                              "summary": "按步骤写清角色、目标、约束与输出格式",
                              "steps": ["说明角色与目标", "补充上下文与约束", "给出改写示例"],
                              "example_before": "写点产品介绍", "example_after": "你是产品经理；为开发者写 120 字发布邮件…",
                              "authored_example": True,
                              "evidence": [{"evidence_id": "readme:guides/prompt-handbook", "quote": quote}],
                              "applicability": "日常写作与营销文案", "counterexample": "多个任务混在一个提示词里"}]}
    validation = validate_discovery_synthesis(synthesis, pack, result)
    rec = validation["recommendations"][0]
    assert rec["authored_example"] is True and "自拟示例" in rec["authored_example_note"]
    assert rec["applicability"] and rec["counterexample"]
    assert validation["research_type"] == "methods"


def test_b1_live_backend_injection_and_offline_end_to_end(tmp_path):
    backend = FakeBackend()
    out = run_research(PROJECT_QUERY, output_dir=str(tmp_path / "run"), run_id="disc-e2e",
                       discovery_backend=backend, now=NOW)
    assert out["status"] == "needs_host_synthesis" and out["research_type"] == "projects"
    assert (tmp_path / "run" / "synthesis_request.json").is_file()
    assert (tmp_path / "run" / "coverage.json").is_file()
    # Resume without synthesis stays pending, not a crash.
    pending = run_research(resume=str(tmp_path / "run"))
    assert pending["status"] == "needs_host_synthesis"
