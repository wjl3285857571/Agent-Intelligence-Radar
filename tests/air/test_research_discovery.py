"""Offline hidden-style tests for B1/B2/B3 project and method discovery."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from air.research.plan import decompose
from air.research.projects import (
    LiveProjectBackend,
    _classify_error,
    _canonical_repo,
    _extract_repo_refs,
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
                      "conditions": [
                          {"requirement": "Agent", "evidence_id": "readme:nagi-lab/aurora",
                           "quote": quote, "decision": "supports",
                           "rationale": "README 写明这是 agent runtime"},
                          {"requirement": "自我进化", "evidence_id": "readme:nagi-lab/aurora",
                           "quote": quote, "decision": "supports",
                           "rationale": "README 写明反思失败并改写自身系统提示词"},
                      ],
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


# ---------------------------------------------------------------- retrieval precision

class ChineseWorldBackend(FakeBackend):
    """Annotated candidates for three unfamiliar Chinese questions plus a
    fourth unseen topic; each world has a fitting low-star project and a
    high-star project missing a required capability."""

    def __init__(self, world):
        super().__init__()
        self.world = world
        self.queries_seen = []
        self.repos = {}
        self._load_world()

    def _load_world(self):
        if self.world == "meeting":
            self.repos = {
                "local/meet-scribe": self._repo("local/meet-scribe", "离线会议录音转写与说话人分离，输出文字稿",
                                                "MIT", ["离线", "转写"], [
                    "# meet-scribe\n\n完全离线运行，无需联网。把会议录音转写成文字稿，并区分说话人、输出带发言人的文字记录。",
                    "speaker_diarization.py", "transcribe.py", "README.md"], 4),
                "big/cloud-transcribe": self._repo("big/cloud-transcribe", "在线会议录音转写平台，准确率高",
                                                   "Apache-2.0", ["转录"], [
                    "# cloud-transcribe\n\n上传会议录音到云端，快速转写成文字。需要联网，不支持说话人分离。",
                    "cloud_api.py", "README.md"], 8000),
                "big/voice-diarize": self._repo("big/voice-diarize", "说话人识别与音频分析 API",
                                                "MIT", ["speaker"], [
                    "# voice-diarize\n\n云端 API 提供说话人分离与音频分析，按调用计费。",
                    "api_client.py", "README.md"], 3000),
            }
        elif self.world == "contract":
            self.repos = {
                "lowlab/contract-table-ocr": self._repo("lowlab/contract-table-ocr", "扫描合同表格提取，导出Excel",
                                                        "MIT", ["ocr", "table"], [
                    "# contract-table-ocr\n\n面向扫描合同的 OCR 工具：识别扫描件，提取表格并导出 Excel。",
                    "ocr_pipeline.py", "table_extract.py", "README.md"], 6),
                "big/contract-review": self._repo("big/contract-review", "AI 合同审查与风险条款识别",
                                                  "Proprietary", ["contract"], [
                    "# contract-review\n\n在线审查合同条款，标出风险点并给出修改建议；不做 OCR 表格提取。",
                    "reviewer.py", "README.md"], 5000),
            }
        elif self.world == "plant":
            self.repos = {
                "greenlab/leaf-snap": self._repo("greenlab/leaf-snap", "离线从照片识别植物，本地模型",
                                                 "MIT", ["plant", "offline"], [
                    "# leaf-snap\n\n拍照后从照片识别植物种类，离线本地模型运行，照片不出设备。",
                    "identify.py", "camera.py", "README.md"], 3),
                "big/plant-wiki": self._repo("big/plant-wiki", "植物百科数据库与养护指南",
                                             "CC-BY", ["wiki"], [
                    "# plant-wiki\n\n收录植物词条、养护说明和分类信息，不包含照片识别功能。",
                    "wiki.py", "README.md"], 9000),
            }
        elif self.world == "face":
            self.repos = {
                "pi/face-gate": self._repo("pi/face-gate", "树莓派人脸门禁，离线本地运行",
                                           "MIT", ["raspberry-pi"], [
                    "# face-gate\n\n在树莓派上本地运行的人脸门禁程序，支持离线识别与开门记录。",
                    "gate.py", "face.py", "README.md"], 2),
                "big/face-cloud": self._repo("big/face-cloud", "云端人脸识别 SDK",
                                             "Proprietary", ["face"], [
                    "# face-cloud\n\n云端人脸识别接口，需要联网调用。",
                    "sdk.py", "README.md"], 6000),
            }

    def _repo(self, full_name, description, license_, topics, content, stars):
        tree = [path for path in content if path != content[0]] + ["README.md"]
        return {"full_name": full_name, "description": description, "stars": stars, "forks": 1,
                "pushed_at": "2026-12-20T00:00:00Z", "topics": topics, "owner": full_name.split("/")[0],
                "default_branch": "main", "archived": False, "license": license_,
                "readme": content[0], "tree": sorted(set(tree)), "releases": []}

    def search_repos(self, query, limit=8):
        self.calls.append(("search_repos", query))
        self.queries_seen.append(query)
        return [self._row(name) for name in self.repos][:limit]

    def owner_repos(self, owner, limit=8):
        return []

    def forks(self, full_name, limit=5):
        return []

    def search_social(self, platform, query, limit=5):
        if platform == "github":
            return []
        raise RuntimeError("NEED_CONFIG: isolated test environment has no social bridge")


def _discover_offline(question, backend, tmp_path):
    plan = decompose(question, depth="standard")
    plan.update({"run_id": "zh-regression", "window": {"days": None, "start_utc": "1970-01-01T00:00:00Z",
                                                       "end_utc": "2027-01-01T12:00:00Z", "open_ended": True},
                 "limits": {"max_total_requests": 80, "deadline_seconds": 600.0}})
    return run_project_discovery(plan, backend, tmp_path, now=NOW)


def test_three_unfamiliar_chinese_questions_keep_themes_and_reject_high_star_partial_repos(tmp_path):
    cases = [
        ("帮我找能离线把会议录音转写成文字并区分说话人的开源项目", "meeting", "local/meet-scribe",
         ["会议录音", "说话人", "转写"], ["离线", "说话人", "会议录音", "文字"]),
        ("找能处理扫描合同并提取表格的开源项目", "contract", "lowlab/contract-table-ocr",
         ["扫描合同", "表格", "提取"], ["扫描合同", "表格"]),
        ("有没有从照片识别植物的开源工具", "plant", "greenlab/leaf-snap",
         ["照片", "植物", "识别"], ["照片", "植物"]),
    ]
    for question, world, good_repo, must_contain_query, must_be_constraints in cases:
        backend = ChineseWorldBackend(world)
        result = _discover_offline(question, backend, tmp_path / world)
        rec = {e["repo"] for e in result["recommended"]}
        insuff = {e["repo"]: e for e in result["insufficient"]}
        assert good_repo in rec, (world, rec, [(e["repo"], e["reason"]) for e in result["evaluations"]])
        # High-star partial repos are never recommended and state what is missing.
        for repo in backend.repos:
            if repo != good_repo:
                assert repo not in rec, (world, repo)
                assert insuff[repo]["missing_constraints"], (world, repo, insuff[repo])
        # Real GitHub queries sent to the backend retain the user's theme words
        # rather than degenerating into only "开源项目" / "tools".
        gh_queries = [c[1] for c in backend.calls if c[0] == "search_repos"]
        assert gh_queries, world
        assert any(all(term in q for term in must_contain_query[:2]) for q in gh_queries), (world, gh_queries)
        for q in gh_queries:
            assert q.strip() not in ("开源项目 in:name,description,readme", "tools in:name,description,readme")
        coverage = result["coverage"]
        assert set(must_be_constraints) <= set(coverage["hard_constraints"]), (world, coverage["hard_constraints"])
        assert result["recall"]["missing_constraint_rejections"]


def test_synonym_rewrite_and_removed_hard_condition_change_constraints_not_theme(tmp_path):
    # Synonym rewrite keeps the same task theme with different wording.
    original = "帮我找能离线把会议录音转写成文字并区分说话人的开源项目"
    rewritten = "帮我找能把会议音频转成文字并标注发言人的开源工具"
    p1, p2 = decompose(original), decompose(rewritten)
    q1 = [q["query"] for q in build_discovery_queries(p1)["github"]]
    q2 = [q["query"] for q in build_discovery_queries(p2)["github"]]
    assert any("会议录音" in q and "说话人" in q for q in q1)
    assert any("会议音频" in q and "发言人" in q for q in q2)
    for q in q1 + q2:
        assert "开源项目" not in q and q.strip() != "tools in:name,description,readme"
    # Removing the offline/diarization requirements drops them from hard constraints.
    relaxed = decompose("帮我找能把会议录音转写成文字的开源项目")
    plan = _plan("帮我找能把会议录音转写成文字的开源项目")
    backend = ChineseWorldBackend("meeting")
    plain = run_project_discovery(plan, backend, tmp_path / "relaxed", now=NOW)
    assert "离线" not in plain["coverage"]["hard_constraints"]
    assert "说话人" not in plain["coverage"]["hard_constraints"]
    queries = [c[1] for c in backend.calls if c[0] == "search_repos"]
    assert any("会议录音" in q for q in queries)
    # A cloud-only transcription repo is now acceptable because those hard
    # conditions were removed; missing capability is no longer the blocker.
    big = next(e for e in plain["evaluations"] if e["repo"] == "big/cloud-transcribe")
    assert not big.get("missing_constraints")


def test_direct_repo_lookup_does_not_expand_into_industry_search(tmp_path):
    backend = ChineseWorldBackend("meeting")
    question = "帮我查一下 https://github.com/local/meet-scribe 这个仓库"
    plan = decompose(question, depth="standard")
    plan.update({"run_id": "direct", "window": {"days": None, "start_utc": "1970-01-01T00:00:00Z",
                                                "end_utc": "2027-01-01T12:00:00Z", "open_ended": True},
                 "limits": {"max_total_requests": 80, "deadline_seconds": 600.0}})
    assert plan["intent"]["direct_repo"] == "local/meet-scribe"
    result = run_project_discovery(plan, backend, tmp_path, now=NOW)
    assert [e["repo"] for e in result["evaluations"]] == ["local/meet-scribe"]
    assert result["recommended"][0]["repo"] == "local/meet-scribe"
    kinds = {c[0] for c in backend.calls}
    assert "search_repos" not in kinds and "search_social" not in kinds
    assert "owner_repos" not in kinds and "forks" not in kinds
    assert result["coverage"]["direct_repo"] == "local/meet-scribe"
    assert result["coverage"]["rounds"][0]["queries"][0]["purpose"] == "direct_repo_lookup"


def test_generic_only_question_does_not_send_empty_github_probe(tmp_path):
    backend = ChineseWorldBackend("meeting")
    plan = decompose("帮我找开源项目")
    plan.update({"run_id": "generic", "window": {"days": None, "start_utc": "1970-01-01T00:00:00Z",
                                                 "end_utc": "2027-01-01T12:00:00Z", "open_ended": True},
                 "limits": {"max_total_requests": 80, "deadline_seconds": 600.0}})
    result = run_project_discovery(plan, backend, tmp_path, now=NOW)
    gh_queries = [c[1] for c in backend.calls if c[0] == "search_repos"]
    assert gh_queries == []
    assert any(g["kind"] == "insufficient_query_terms" for g in result["coverage"]["gaps"])
    assert result["recommended"] == []


def test_fourth_unseen_topic_uses_generic_chinese_fragment_planner(tmp_path):
    question = "帮我找能在树莓派上离线运行的人脸门禁开源项目"
    backend = ChineseWorldBackend("face")
    result = _discover_offline(question, backend, tmp_path)
    queries = [c[1] for c in backend.calls if c[0] == "search_repos"]
    assert any("树莓派" in q or "人脸" in q for q in queries), queries
    assert result["recommended"] and result["recommended"][0]["repo"] == "pi/face-gate"
    assert "big/face-cloud" not in {e["repo"] for e in result["recommended"]}
    assert any(e["repo"] == "big/face-cloud" for e in result["insufficient"])


class WebMonitorBackend:
    """Stub for a novel Chinese request: self-hosted web change alerts.

    Contains one repo satisfying all core capabilities, one that only matches
    the monitoring/email part (cloud-only), and an unrelated deployment demo.
    """

    def __init__(self):
        self.calls = []
        self.repos = {
            "selfhost/watchtower": {
                "full_name": "selfhost/watchtower", "owner": "selfhost",
                "description": "Self-hosted website change monitor with email alerts",
                "stars": 7, "forks": 1, "pushed_at": "2026-12-20T00:00:00Z",
                "topics": ["monitoring"], "default_branch": "main",
                "archived": False, "license": "MIT",
                "readme": "# watchtower\n\nSelf-hosted monitoring for website content changes. "
                          "Watches pages and sends email notifications when content changes.",
                "tree": ["watchtower/monitor.py", "watchtower/mailer.py", "README.md"],
                "releases": [],
            },
            "cloud-only/pagewatch": {
                "full_name": "cloud-only/pagewatch", "owner": "cloud-only",
                "description": "Cloud hosted page change detection and email alerts",
                "stars": 900, "forks": 10, "pushed_at": "2026-12-21T00:00:00Z",
                "topics": ["monitoring"], "default_branch": "main",
                "archived": False, "license": "Proprietary",
                "readme": "# pagewatch\n\nCloud hosted page change detection. Monitors website changes "
                          "and sends email alerts, but runs only as a cloud service.",
                "tree": ["pagewatch/monitor.py", "README.md"],
                "releases": [],
            },
            "deployonly/hello-docker": {
                "full_name": "deployonly/hello-docker", "owner": "deployonly",
                "description": "Minimal docker deployment example",
                "stars": 3000, "forks": 50, "pushed_at": "2026-12-22T00:00:00Z",
                "topics": ["docker"], "default_branch": "main",
                "archived": False, "license": "MIT",
                "readme": "# hello-docker\n\nA minimal docker deployment example for a static site. "
                          "No monitoring or change detection here.",
                "tree": ["app.py", "Dockerfile", "README.md"],
                "releases": [],
            },
            "roadmap/delayed-alerts": {
                "full_name": "roadmap/delayed-alerts", "owner": "roadmap",
                "description": "Self-hosted website change monitor, notification alerts planned",
                "stars": 40, "forks": 2, "pushed_at": "2026-12-19T00:00:00Z",
                "topics": ["monitoring"], "default_branch": "main",
                "archived": False, "license": "MIT",
                "readme": "# delayed-alerts\n\nSelf-hosted monitoring for website changes.\n\n"
                          "## Limitations\n\n- The starter app does not provide email alerts.\n\n"
                          "## Future enhancements\n\n- Email notifications for confirmed changes\n",
                "tree": ["monitor.py", "README.md"],
                "releases": [],
            },
        }

    def search_repos(self, query, limit=8):
        self.calls.append(("search_repos", query))
        if "火星" in query or "mars" in query.lower():
            return []
        return [self._row(name) for name in self.repos][:limit]

    def repo_details(self, full_name):
        self.calls.append(("repo_details", full_name))
        return self._row(full_name)

    def repo_readme(self, full_name, branch="main"):
        return {"path": "README.md", "text": self.repos[full_name]["readme"],
                "url": f"https://github.com/{full_name}/blob/{branch}/README.md"}

    def repo_tree(self, full_name, branch="main"):
        return list(self.repos[full_name]["tree"])

    def repo_releases(self, full_name, limit=3):
        return list(self.repos[full_name]["releases"])

    def owner_repos(self, owner, limit=8):
        self.calls.append(("owner_repos", owner))
        return []

    def forks(self, full_name, limit=5):
        self.calls.append(("forks", full_name))
        return []

    def search_social(self, platform, query, limit=5):
        self.calls.append(("search_social", platform, query))
        raise RuntimeError("NEED_CONFIG: isolated test has no social bridge")

    def _row(self, name):
        row = dict(self.repos[name])
        row["url"] = f"https://github.com/{name}"
        for key in ("readme", "tree", "releases"):
            row.pop(key, None)
        return row


def _run_with_background(question, backend, tmp_path, *, background=None, search_terms=None):
    plan = decompose(question, sources=["github"], depth="standard", background=background,
                     search_terms=search_terms)
    plan.update({"run_id": "web-monitor", "window": {"days": None, "start_utc": "1970-01-01T00:00:00Z",
                                                     "end_utc": "2027-01-01T12:00:00Z", "open_ended": True},
                 "limits": {"max_total_requests": 80, "deadline_seconds": 600.0}})
    return plan, run_project_discovery(plan, backend, tmp_path, now=NOW)


def test_novel_chinese_request_keeps_core_functions_and_rejects_single_capability(tmp_path):
    question = "帮我在 GitHub 上找能自己部署、监控网页内容变化并发邮件提醒的开源项目"
    backend = WebMonitorBackend()
    plan, result = _run_with_background(question, backend, tmp_path)

    queries = [c[1] for c in backend.calls if c[0] == "search_repos"]
    assert queries and all(q.strip() != "deployment open source in:name,description,readme" for q in queries)
    assert any(("website change" in q or "网页内容变化" in q) for q in queries), queries
    assert any(("email" in q or "邮件" in q) for q in queries), queries
    assert any("monitor" in q or "监控" in q for q in queries), queries
    assert not any(q.lower().startswith("deployment") for q in queries), queries

    constraints = result["coverage"]["hard_constraints"]
    assert set(constraints) == {"网页内容变化", "发邮件提醒", "自己部署", "监控"}
    assert "GitHub" not in constraints and "找能自己" not in constraints
    assert "GitHub" not in result["coverage"]["query_terms"]["chinese_verbs"]
    assert result["coverage"]["query_expansion"]["mode"] == "glossary_covered"

    recs = {e["repo"]: e for e in result["recommended"]}
    assert set(recs) == {"selfhost/watchtower"}
    good_checks = {c["constraint"]: c for c in recs["selfhost/watchtower"]["constraint_checks"]}
    assert all(item["matched"] for item in good_checks.values())
    assert good_checks["网页内容变化"]["matched_variant"]
    assert good_checks["发邮件提醒"]["matched_variant"]
    assert good_checks["自己部署"]["matched_variant"]
    assert good_checks["监控"]["matched_variant"]

    insuff = {e["repo"]: e for e in result["insufficient"]}
    assert set(insuff) == {"cloud-only/pagewatch", "deployonly/hello-docker", "roadmap/delayed-alerts"}
    assert insuff["cloud-only/pagewatch"]["missing_constraints"] == ["自己部署"]
    assert set(insuff["deployonly/hello-docker"]["missing_constraints"]) == {
        "网页内容变化", "发邮件提醒", "监控"}
    assert insuff["roadmap/delayed-alerts"]["missing_constraints"] == ["发邮件提醒"]

    # The unrelated deployment demo is not core-function related, so owner /
    # fork expansion must not start from it.
    assert "deployonly" not in {c[1] for c in backend.calls if c[0] == "owner_repos"}
    assert "deployonly" not in {c[1].split("/")[0] for c in backend.calls if c[0] == "forks"}
    skipped = result["rounds"][1]["expansion_skipped"]
    assert any(item["repo"] == "deployonly/hello-docker" for item in skipped)
    assert result["recall"]["expansion_skipped"] == skipped


def test_explicit_search_terms_enter_real_queries_but_not_hard_constraints(tmp_path):
    question = "帮我在 GitHub 上找能自己部署、监控网页内容变化并发邮件提醒的开源项目"
    backend = WebMonitorBackend()
    plan, result = _run_with_background(
        question, backend, tmp_path,
        background="我住在杭州，团队内部备注 sample-private-note。",
        search_terms="changedetection, website watcher, email alerts")
    queries = [c[1] for c in backend.calls if c[0] == "search_repos"]
    assert any("changedetection" in q.lower() for q in queries), queries
    expansion = result["coverage"]["query_expansion"]
    assert expansion["mode"] == "explicit_search_terms"
    assert expansion["search_terms_source"] == "explicit_search_terms"
    assert expansion["search_terms_used"] == ["changedetection", "website watcher", "email alerts"]
    assert expansion["private_background_excluded"] is True
    assert not any(term in result["coverage"]["hard_constraints"]
                   for term in expansion["search_terms_used"])
    outbound = _all_outbound_text(backend)
    assert "sample-private-note" not in outbound and "杭州" not in outbound


def test_no_host_keeps_original_phrase_and_records_missing_host_expansion(tmp_path):
    question = "帮我找能监控火星土壤变化的开源项目"
    backend = WebMonitorBackend()
    plan, result = _run_with_background(question, backend, tmp_path)
    assert plan["untranslated_terms"]
    queries = [c[1] for c in backend.calls if c[0] == "search_repos"]
    assert queries and any("火星土壤" in q for q in queries), queries
    expansion = result["coverage"]["query_expansion"]
    assert expansion["mode"] == "original_phrase_only"
    assert expansion["untranslated_terms"] == plan["untranslated_terms"]
    assert expansion["search_terms_used"] == []
    assert "显式公开检索词" in expansion["note"]


class PrivacyProbeBackend:
    """No-network backend recording every outbound query/request argument."""

    def __init__(self, *, rows_for_github=None, social_posts=None):
        self.calls = []
        self.rows_for_github = dict(rows_for_github or {})
        self.social_posts = dict(social_posts or {})

    def search_repos(self, query, limit=8):
        self.calls.append(("search_repos", query))
        for needle, rows in self.rows_for_github.items():
            if needle in query:
                return list(rows)
        return []

    def search_social(self, platform, query, limit=5):
        self.calls.append(("search_social", platform, query))
        return list(self.social_posts.get(platform, []))

    def repo_details(self, full_name):
        self.calls.append(("repo_details", full_name))
        return {}

    def repo_readme(self, full_name, branch="main"):
        self.calls.append(("repo_readme", full_name))
        return {"path": "README.md", "text": "", "url": f"https://github.com/{full_name}"}

    def repo_tree(self, full_name, branch="main"):
        self.calls.append(("repo_tree", full_name))
        return ["README.md"]

    def repo_releases(self, full_name, limit=3):
        self.calls.append(("repo_releases", full_name))
        return []

    def owner_repos(self, owner, limit=8):
        self.calls.append(("owner_repos", owner))
        return []

    def forks(self, full_name, limit=5):
        self.calls.append(("forks", full_name))
        return []


def _all_outbound_text(backend):
    return "\n".join(str(part) for call in backend.calls for part in call[1:])


def test_ordinary_background_never_leaves_in_first_round_alias_or_relaxed_queries(tmp_path):
    private_markers = ("demo-private-context-992", "sample-unrelated-note",
                       "project-orchid-731", "私人日记", "客户名单")
    social_post = [{"platform": "x", "url": "https://x.com/example/status/1",
                    "title": "Try Zephyr for local batch tools", "text": "",
                    "author": "example", "read_fields": ["title"]}]
    cases = [
        ("帮我在 GitHub 上找能批量去除照片背景、支持离线使用的开源项目", ["github", "x", "reddit", "douyin", "hackernews"]),
        ("找菜谱和库存的开源项目", ["github", "x", "reddit"]),
    ]
    for index, (question, sources) in enumerate(cases):
        backend = PrivacyProbeBackend(social_posts={"x": social_post})
        plan = decompose(question, sources=sources, depth="standard",
                         background="我的私人日记 demo-private-context-992，客户名单 project-orchid-731，"
                                    "团队内部项目 sample-unrelated-note")
        plan.update({"run_id": "privacy", "window": {"days": None,
                     "start_utc": "1970-01-01T00:00:00Z", "end_utc": "2027-01-01T12:00:00Z",
                     "open_ended": True},
                     "limits": {"max_total_requests": 80, "deadline_seconds": 600.0}})
        result = run_project_discovery(plan, backend, tmp_path / f"ordinary-{index}", now=NOW)
        outbound = _all_outbound_text(backend)
        assert any(c[0] == "search_repos" for c in backend.calls)
        assert any(c[0] == "search_social" for c in backend.calls)
        for marker in private_markers:
            assert marker not in outbound, (question, marker, outbound)
        expansion = result["coverage"]["query_expansion"]
        assert expansion["search_terms_used"] == []
        assert expansion["search_terms_source"] == "none"
        assert expansion["private_background_excluded"] is True
        assert result["coverage"]["outbound_query_guard"]["private_background_detected"] is True
    # The second case emits an on-demand relaxed query after empty results.
    relaxed_queries = [c[1] for c in backend.calls if c[0] == "search_repos"]
    assert any(q.startswith("菜谱 ") for q in relaxed_queries), relaxed_queries


@pytest.mark.parametrize("background", [
    "仅本地使用，关键词：moss441",
    "检索词：recipe manager, 内部代号松柏",
    "检索词：background removal, batch, offline。我的私人备注 demo-private-context-992",
    "检索词：background removal, batch, 私人备注 sample-unrelated-note",
    "query terms: background removal, batch, offline. My private note secret-foo",
    "我住在杭州，团队内部项目 demo-private-context-992。\n"
    "检索词：background removal, batch, offline\n私人备注 sample-unrelated-note",
])
def test_background_marker_text_is_never_promoted_to_public_search_terms(tmp_path, background):
    question = "帮我在 GitHub 上找能批量去除照片背景、支持离线使用的开源项目"
    backend = PrivacyProbeBackend()
    plan = decompose(question, sources=["github", "x", "reddit", "hackernews"], depth="standard",
                     background=background)
    plan.update({"run_id": "privacy-mixed", "window": {"days": None,
                 "start_utc": "1970-01-01T00:00:00Z", "end_utc": "2027-01-01T12:00:00Z",
                 "open_ended": True},
                 "limits": {"max_total_requests": 80, "deadline_seconds": 600.0}})
    result = run_project_discovery(plan, backend, tmp_path, now=NOW)
    outbound = _all_outbound_text(backend)
    expansion = result["coverage"]["query_expansion"]
    assert expansion["search_terms_used"] == []
    for private in ("demo-private-context-992", "sample-unrelated-note", "secret-foo", "moss441",
                    "松柏", "私人备注", "私人日记", "杭州", "private note"):
        assert private not in outbound, (private, outbound)


def test_explicit_search_terms_are_public_while_mixed_background_stays_local(tmp_path):
    question = "帮我在 GitHub 上找能批量去除照片背景、支持离线使用的开源项目"
    backend = PrivacyProbeBackend()
    background = (
        "私人背景：我住在杭州，内部项目 demo-private-context-992。\n"
        "旧标记说明：检索词：moss441, 内部代号松柏\n"
        "私人备注 sample-unrelated-note"
    )
    plan = decompose(question, sources=["github", "x", "reddit", "hackernews"], depth="standard",
                     background=background, search_terms=["background removal", "batch", "offline"])
    plan.update({"run_id": "privacy-explicit", "window": {"days": None,
                 "start_utc": "1970-01-01T00:00:00Z", "end_utc": "2027-01-01T12:00:00Z",
                 "open_ended": True},
                 "limits": {"max_total_requests": 80, "deadline_seconds": 600.0}})
    result = run_project_discovery(plan, backend, tmp_path, now=NOW)
    outbound = _all_outbound_text(backend).lower()
    expansion = result["coverage"]["query_expansion"]
    assert expansion["mode"] == "explicit_search_terms"
    assert expansion["search_terms_used"] == ["background removal", "batch", "offline"]
    for public_term in ("background removal", "batch", "offline"):
        assert public_term in outbound
    for private in ("demo-private-context-992", "sample-unrelated-note", "moss441",
                    "松柏", "私人背景", "私人备注", "杭州", "内部项目", "旧标记说明"):
        assert private not in outbound, (private, outbound)


def test_legacy_plan_with_marker_background_replays_without_guessing_terms(tmp_path):
    question = "找能管理菜谱的开源项目"
    legacy = decompose(
        question, sources=["github", "x", "reddit"], depth="standard",
        background="私人背景 demo-private-context-992\n检索词：recipe manager, 内部代号松柏")
    # Simulate a plan saved before --search-terms existed: only marker prose
    # under background is present.
    legacy.pop("search_terms", None)
    legacy["intent"]["explicit"].pop("search_terms", None)
    legacy.update({"run_id": "legacy-replay", "window": {"days": None,
                  "start_utc": "1970-01-01T00:00:00Z", "end_utc": "2027-01-01T12:00:00Z",
                  "open_ended": True},
                  "limits": {"max_total_requests": 80, "deadline_seconds": 600.0}})
    backend = PrivacyProbeBackend()
    result = run_project_discovery(legacy, backend, tmp_path, now=NOW)
    outbound = _all_outbound_text(backend)
    assert result["coverage"]["query_expansion"]["search_terms_used"] == []
    assert "recipe manager" not in outbound and "松柏" not in outbound
    assert "demo-private-context-992" not in outbound


def test_search_terms_cli_parser_and_marker_rejection():
    from air.__main__ import build_parser
    from air.research.intent import normalize_search_terms

    args = build_parser().parse_args([
        "research", "找开源项目", "--background", "仅本地备注 moss441",
        "--search-terms", "recipe manager, pantry", "--search-terms", "inventory tracker",
    ])
    assert args.background == ["仅本地备注 moss441"]
    assert args.search_terms == ["recipe manager, pantry", "inventory tracker"]
    assert normalize_search_terms(args.search_terms) == [
        "recipe manager", "pantry", "inventory tracker"]
    with pytest.raises(ValueError, match="bare public terms"):
        normalize_search_terms("检索词：moss441")


def test_markerless_english_background_is_not_appended_even_for_untranslated_question(tmp_path):
    backend = PrivacyProbeBackend()
    plan = decompose("找能管理菜谱和库存的开源项目", sources=["github"], depth="standard",
                     background="my team uses recipe-box-builder in Hangzhou")
    plan.update({"run_id": "privacy-en", "window": {"days": None,
                 "start_utc": "1970-01-01T00:00:00Z", "end_utc": "2027-01-01T12:00:00Z",
                 "open_ended": True},
                 "limits": {"max_total_requests": 80, "deadline_seconds": 600.0}})
    result = run_project_discovery(plan, backend, tmp_path, now=NOW)
    outbound = _all_outbound_text(backend)
    assert "recipe-box-builder" not in outbound and "hangzhou" not in outbound.lower()
    assert result["coverage"]["query_expansion"]["search_terms_used"] == []
    queries = [c[1] for c in backend.calls if c[0] == "search_repos"]
    assert queries and any("菜谱" in q for q in queries)


def test_background_never_enters_pain_point_round1_or_supplement_queries():
    from air.research.plan import plan_supplement, round1_queries
    window_start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    plan = decompose("找能管理菜谱的开源项目", sources=["github", "x", "reddit"],
                     background="我的私人日记 demo-private-context-992")
    queries = round1_queries(plan, window_start, [])
    supplement, _decisions = plan_supplement(plan, {}, queries, window_start, verified_repos=[])
    blob = json.dumps([queries, supplement], ensure_ascii=False)
    assert "demo-private-context-992" not in blob and "私人日记" not in blob
    assert queries and any(q.get("query") for q in queries["github"])


def test_resumed_project_plan_round_trip_and_replan_keep_background_local(tmp_path):
    backend = PrivacyProbeBackend()
    source_dir = tmp_path / "saved"
    out = run_research(
        "找能管理菜谱的开源项目", sources=["github"], output_dir=str(source_dir),
        run_id="privacy-resume", background="我的私人日记 demo-private-context-992",
        discovery_backend=backend, now=NOW)
    assert out["status"] == "needs_host_synthesis"
    # Resume/validate reads the persisted plan without issuing new searches.
    calls_before = len(backend.calls)
    resumed = run_research(resume=str(source_dir))
    assert resumed["status"] == "needs_host_synthesis"
    assert len(backend.calls) == calls_before
    # Old marker prose in background is never parsed during replanning; public
    # terms must use the separate field.
    replanned = run_research(
        replan=str(source_dir),
        background="私人日记 demo-private-context-992\n检索词：recipe manager, pantry tracker",
        search_terms="recipe manager, pantry tracker")
    assert replanned["status"] == "plan_revised"
    persisted = json.loads((source_dir / "plan.json").read_text(encoding="utf-8"))
    assert "private" not in persisted["query_raw"]
    fresh_backend = PrivacyProbeBackend()
    persisted.update({"run_id": "privacy-replanned", "window": {"days": None,
                      "start_utc": "1970-01-01T00:00:00Z", "end_utc": "2027-01-01T12:00:00Z",
                      "open_ended": True},
                      "limits": {"max_total_requests": 80, "deadline_seconds": 600.0}})
    result = run_project_discovery(persisted, fresh_backend, tmp_path / "replayed", now=NOW)
    outbound = _all_outbound_text(fresh_backend)
    assert "recipe manager" in outbound and "pantry tracker" in outbound
    assert "demo-private-context-992" not in outbound and "私人日记" not in outbound
    assert result["coverage"]["query_expansion"]["search_terms_used"] == [
        "recipe manager", "pantry tracker"]


def test_query_rewrites_different_domains_without_deployment_fallback(tmp_path):
    backend = WebMonitorBackend()
    question = "帮我找能监控商品价格变化并发邮件提醒的开源项目"
    plan, result = _run_with_background(question, backend, tmp_path)
    queries = [c[1] for c in backend.calls if c[0] == "search_repos"]
    assert any(("price" in q or "商品价格变化" in q) for q in queries), queries
    assert any("email" in q or "邮件" in q for q in queries), queries
    assert not any("deployment" in q.lower() and "price" not in q.lower() for q in queries)
    assert "监控" in result["coverage"]["hard_constraints"]
    assert "商品价格变化" in result["coverage"]["hard_constraints"]

    # A different unseen domain with a host-supplied term: the host words are
    # consumed by retrieval while the original requirements remain in force.
    flight_backend = WebMonitorBackend()
    flight_plan, flight_result = _run_with_background(
        "帮我找能追踪特价机票变化并发邮件提醒的开源项目", flight_backend,
        tmp_path / "flight",
        search_terms="flight fare tracker, price alert")
    flight_queries = [c[1] for c in flight_backend.calls if c[0] == "search_repos"]
    assert any("flight" in q.lower() and "fare" in q.lower() for q in flight_queries), flight_queries
    assert any("email" in q or "邮件" in q for q in flight_queries), flight_queries
    used = flight_result["coverage"]["query_expansion"]["search_terms_used"]
    assert "flight fare tracker" in used
    assert not any(term in flight_result["coverage"]["hard_constraints"] for term in used)


# ---------------------------------------------------------------- history reuse

class HistoryBackend:
    """Mutable current world for three history conditions."""

    def __init__(self):
        self.calls = []
        self.repos = {
            "demo/alpha": {
                "full_name": "demo/alpha", "description": "Local meeting transcription",
                "owner": "demo", "default_branch": "main", "archived": False,
                "stars": 8, "forks": 1, "pushed_at": "2026-12-20T00:00:00Z", "topics": ["meeting"],
                "readme": "# Alpha\n\nOffline meeting transcription with speaker labels.\nRun locally without uploading recordings.",
                "tree": ["alpha/transcribe.py", "alpha/speakers.py", "README.md"],
                "releases": [{"tag": "v1.0", "name": "stable", "body": "Offline mode available.",
                              "published_at": "2026-12-01T00:00:00Z", "url": "https://github.com/demo/alpha/releases/tag/v1.0"}],
            },
            "demo/beta": {
                "full_name": "demo/beta", "description": "Prompt loop helper",
                "owner": "demo", "default_branch": "main", "archived": False,
                "stars": 3, "forks": 0, "pushed_at": "2026-12-10T00:00:00Z", "topics": ["prompt"],
                "readme": "# Beta\n\nCollects prompt examples and output format tips.",
                "tree": ["beta/prompt.py", "README.md"], "releases": [],
            },
        }

    def search_repos(self, query, limit=8):
        self.calls.append(("search_repos", query))
        return [self._row(k) for k in self.repos][:limit]

    def search_social(self, platform, query, limit=5):
        self.calls.append(("search_social", platform, query))
        return []

    def repo_details(self, full_name):
        self.calls.append(("repo_details", full_name))
        if full_name not in self.repos:
            raise FileNotFoundError("HTTP 404: repo missing")
        return self._row(full_name)

    def repo_readme(self, full_name, branch="main"):
        self.calls.append(("repo_readme", full_name))
        row = self.repos[full_name]
        return {"path": "README.md", "text": row["readme"],
                "url": f"https://github.com/{full_name}/blob/{branch}/README.md"}

    def repo_tree(self, full_name, branch="main"):
        return list(self.repos[full_name]["tree"])

    def repo_releases(self, full_name, limit=3):
        return list(self.repos[full_name]["releases"])

    def _row(self, name):
        row = dict(self.repos[name])
        row["url"] = f"https://github.com/{name}"
        return row


def _write_history_baseline(path, backend, *, omit_tree=False):
    path.mkdir(parents=True)
    alpha = backend.repos["demo/alpha"]
    items = [
        {"evidence_id": "readme:demo/alpha", "kind": "repo_readme", "platform": "github",
         "url": "https://github.com/demo/alpha/blob/main/README.md", "title": "demo/alpha README",
         "body": alpha["readme"]},
        {"evidence_id": "tree:demo/alpha", "kind": "repo_tree", "platform": "github",
         "url": "https://github.com/demo/alpha", "title": "demo/alpha tree",
         "body": "\n".join(alpha["tree"])},
        {"evidence_id": "release:demo/alpha:v1.0", "kind": "repo_release", "platform": "github",
         "url": "https://github.com/demo/alpha/releases/tag/v1.0", "title": "v1.0",
         "body": "v1.0 stable\nOffline mode available."},
    ]
    if omit_tree:
        items = [it for it in items if not it["evidence_id"].startswith("tree:")]
    payloads = {
        "manifest.json": {"finished_at": "2026-12-21T08:00:00Z", "status": "完整通过"},
        "plan.json": {"research_type": "projects", "query_raw": "上次的项目", "run_id": "old-run"},
        "evidence.json": {"research_type": "projects", "items": items},
        "ranking.json": {"recommendations": [
            {"repo": "demo/alpha", "name": "Alpha", "url": "https://github.com/demo/alpha"}]},
        "evaluation.json": {"evaluations": [{
            "repo": "demo/alpha", "url": "https://github.com/demo/alpha", "status": "recommended",
            "score": 0.81, "stars": 8, "pushed_at": alpha["pushed_at"], "archived": False,
            "description": alpha["description"], "reason": "verified_repo_and_implementation",
        }]},
    }
    for name, data in payloads.items():
        (path / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_history_followup_reuses_unchanged_and_rechecks_changed_with_context(tmp_path):
    backend = HistoryBackend()
    baseline = tmp_path / "baseline"
    _write_history_baseline(baseline, backend)
    question = "上次那几个项目更新了什么？"
    follow_plan = decompose(question, depth="standard", sources=["github"])
    follow_plan.update({"run_id": "hist", "window": {"days": None, "start_utc": "1970-01-01T00:00:00Z",
                                                     "end_utc": "2027-01-01T12:00:00Z", "open_ended": True},
                        "limits": {"max_total_requests": 30, "deadline_seconds": 600.0}})
    assert follow_plan["intent"]["history_mode"] == "followup"
    unchanged = run_project_discovery(follow_plan, backend, tmp_path / "u", history_dir=baseline, now=NOW)
    hist = unchanged["history"]
    assert hist["baseline_ok"] is True and hist["previous_time"] == "2026-12-21T08:00:00Z"
    assert hist["summary"]["unchanged"] == 1
    assert hist["reuse"]["reused_unchanged"] == 1
    assert unchanged["recommended"][0]["evaluation_reused_from_history"] is True
    assert unchanged["coverage"]["history"]["mode"] == "followup"
    assert (tmp_path / "u" / "history_diff.json").is_file()

    # Changed README with a deletion/behaviour change: no stale reuse, preserve
    # surrounding context and do not claim full completion before host review.
    backend.repos["demo/alpha"]["readme"] = (
        "# Alpha\n\nOffline meeting transcription with speaker labels.\n"
        "Removed the offline mode; transcription now requires a cloud account and uploads recordings. "
        "The local cache remains only for account settings.")
    backend.calls.clear()
    changed = run_project_discovery(follow_plan, backend, tmp_path / "c", history_dir=baseline, now=NOW)
    entry = changed["history"]["repos"][0]
    assert entry["status"] == "changed" and entry["reused_unchanged"] is False
    assert any("Removed" in c["sentence"] and c.get("context") for c in entry["important_changes"])
    assert changed["evaluations"][0]["evaluation_reused_from_history"] is False
    assert changed["evaluations"][0]["needs_context_review"] is True
    assert any(g["kind"] == "context_review_required" for g in changed["coverage"]["gaps"])
    assert changed["coverage"]["completion"]["status"] == "部分完成"

    # Archived is a conclusion change and cannot be hidden by a README hash match.
    backend.repos["demo/alpha"]["archived"] = True
    archived = run_project_discovery(follow_plan, backend, tmp_path / "a", history_dir=baseline, now=NOW)
    a_entry = archived["history"]["repos"][0]
    assert a_entry["status"] == "changed" and a_entry["conclusion_changed"] is True
    assert archived["evaluations"][0]["status"] == "reference_only"
    assert "demo/alpha" not in {e["repo"] for e in archived["recommended"]}


def test_history_followup_requires_reliable_baseline_and_fresh_full_ignores_old_candidates(tmp_path):
    backend = HistoryBackend()
    baseline = tmp_path / "baseline"
    _write_history_baseline(baseline, backend, omit_tree=True)
    question = "上次那几个项目更新了什么？"
    plan = decompose(question, depth="standard", sources=["github"])
    plan.update({"run_id": "hist", "window": {"days": None, "start_utc": "1970-01-01T00:00:00Z",
                                              "end_utc": "2027-01-01T12:00:00Z", "open_ended": True},
                 "limits": {"max_total_requests": 30, "deadline_seconds": 600.0}})
    bad = run_project_discovery(plan, backend, tmp_path / "bad", history_dir=baseline, now=NOW)
    assert bad["history"]["baseline_ok"] is False
    assert any("材料不完整" in r for r in bad["history"]["reasons"])
    assert bad["coverage"]["completion"]["status"] == "证据不足"
    assert any(g["kind"] == "baseline_insufficient" for g in bad["coverage"]["gaps"])
    assert bad["recommended"] == []

    no_history = run_project_discovery(plan, backend, tmp_path / "none", now=NOW)
    assert no_history["history"]["baseline_ok"] is False
    assert any("没有提供历史运行目录" in r for r in no_history["history"]["reasons"])
    # The answer and report state the missing baseline instead of inventing changes.
    from air.research.projects import validate_discovery_synthesis, render_discovery_report
    from air.research.answer import compose_chat_answer
    validation = validate_discovery_synthesis({"projects": []}, no_history["evidence_pack"],
                                              {"evaluations": [], "history": no_history["history"]})
    report = render_discovery_report(plan=plan, evidence_pack=no_history["evidence_pack"],
                                     validation=validation, evaluation={"history": no_history["history"]})
    answer = compose_chat_answer(query=question, validation=validation,
                                 acceptance=validation["completion"], evidence_pack=no_history["evidence_pack"])
    assert "基线不足" in report or "比较基线不足" in report
    assert "历史对照" in report
    assert "比较基线不足" in answer or "基线不足" in answer

    # "重新全面调研" opens discovery again and does not use old candidates as scope.
    fresh_plan = decompose("重新全面调研 Agent 自我进化的开源项目", depth="standard", sources=["github"])
    fresh_plan.update({"run_id": "fresh", "window": {"days": None, "start_utc": "1970-01-01T00:00:00Z",
                                                     "end_utc": "2027-01-01T12:00:00Z", "open_ended": True},
                       "limits": {"max_total_requests": 30, "deadline_seconds": 600.0}})
    assert fresh_plan["intent"]["history_mode"] == "fresh_full"
    backend.calls.clear()
    fresh = run_project_discovery(fresh_plan, backend, tmp_path / "fresh", history_dir=baseline, now=NOW)
    assert fresh["coverage"]["history"]["mode"] == "fresh_full"
    assert fresh["coverage"]["history"]["previous_run_used_as_seed"] is False
    assert any(c[0] == "search_repos" for c in backend.calls)
    assert not any(c[0] == "repo_details" and c[1] == "demo/alpha" for c in backend.calls)


def test_history_followup_distinguishes_missing_and_check_failure(tmp_path):
    backend = HistoryBackend()
    baseline = tmp_path / "baseline"
    _write_history_baseline(baseline, backend)
    del backend.repos["demo/alpha"]
    plan = decompose("上次那几个项目更新了什么？", depth="standard", sources=["github"])
    plan.update({"run_id": "hist", "window": {"days": None, "start_utc": "1970-01-01T00:00:00Z",
                                              "end_utc": "2027-01-01T12:00:00Z", "open_ended": True},
                 "limits": {"max_total_requests": 30, "deadline_seconds": 600.0}})
    missing = run_project_discovery(plan, backend, tmp_path / "missing", history_dir=baseline, now=NOW)
    assert missing["history"]["repos"][0]["status"] == "missing"
    assert any(g["kind"] == "project_missing" for g in missing["coverage"]["gaps"])

    class Broken(HistoryBackend):
        def repo_details(self, full_name):
            raise RuntimeError("RATE_LIMITED: HTTP 429")
    failed = run_project_discovery(plan, Broken(), tmp_path / "failed", history_dir=baseline, now=NOW)
    assert failed["history"]["repos"][0]["status"] == "check_failed"
    assert failed["needs_verification"] and failed["needs_verification"][0]["repo"] == "demo/alpha"


def test_run_research_wires_history_cli_and_writes_diff(tmp_path):
    backend = HistoryBackend()
    baseline = tmp_path / "baseline"
    _write_history_baseline(baseline, backend)
    out = run_research("上次那几个项目更新了什么？", sources=["github"], output_dir=str(tmp_path / "run"),
                       run_id="hist-cli", discovery_backend=backend, now=NOW, history_dir=str(baseline))
    assert out["status"] == "needs_host_synthesis"
    assert out["history_diff_path"] and (tmp_path / "run" / "history_diff.json").is_file()
    plan = json.loads((tmp_path / "run" / "plan.json").read_text(encoding="utf-8"))
    assert plan["history_dir"] == str(baseline)
    assert "--history" in plan["reproduce_commands"][0]


def test_repo_reference_parser_does_not_treat_truncated_links_as_dot_com_owners():
    text = ("try [github.com/togg53192-cmd/…](https://t.co/x) and "
            "github.com/ai-boost/awesome-prompts; repo: anthropics/prompt-eng-interactive-tutorial")
    refs = _extract_repo_refs(text)
    assert refs == ["ai-boost/awesome-prompts", "anthropics/prompt-eng-interactive-tutorial"]
    assert _canonical_repo(".com/evolinkai") is None
    assert _canonical_repo("github.com/f/prompts.chat") == "f/prompts.chat"


def test_chat_answer_formats_structured_discovery_gaps_for_humans():
    from air.research.answer import compose_chat_answer

    answer = compose_chat_answer(
        query="帮我找开源项目",
        validation={"recommendations": [], "needs_verification": [], "insufficient": []},
        acceptance={"status": "部分完成", "gaps": [{
            "platform": "reddit", "kind": "source_unavailable",
            "error_class": "NEED_CONFIG", "detail": "未配置浏览器桥",
        }]},
        evidence_pack={"plan": {"research_type": "projects", "sources": ["github", "reddit"]},
                       "coverage": {"gaps": []}},
    )
    assert "Reddit：来源不可用（NEED_CONFIG）：未配置浏览器桥" in answer
    assert "{'platform'" not in answer


def test_validation_surfaces_coverage_needs_verification_in_report_and_answer():
    from air.research.answer import compose_chat_answer
    from air.research.projects import render_discovery_report, validate_discovery_synthesis

    plan = {"query_raw": "找相关项目", "run_id": "pending", "depth": "standard",
            "research_type": "projects"}
    coverage = {
        "research_type": "projects",
        "target_platforms": ["github"],
        "platforms": {"github": {"status": "ok", "attempted": 1, "ok": 1,
                                  "empty": 0, "errors": 0, "results": 1}},
        "completion": {"status": "部分完成", "complete": False, "criteria": ["主来源可用"]},
        "gaps": [], "needs_verification": [
            {"name": "demo/unread", "reason": "search_hit_not_deep_read_due_to_budget_priority"},
        ],
    }
    evidence_pack = {
        "research_type": "projects", "plan": plan,
        "window": {"end_utc": "2027-01-01T00:00:00Z", "open_ended": True},
        "coverage": coverage, "items": [],
    }
    validation = validate_discovery_synthesis({"projects": []}, evidence_pack, {"evaluations": []})
    assert validation["needs_verification"][0]["repo"] == "demo/unread"
    report = render_discovery_report(plan=plan, evidence_pack=evidence_pack,
                                     validation=validation, evaluation={"evaluations": []})
    assert "demo/unread" in report and "待核实 1 条" in report
    answer = compose_chat_answer(query=plan["query_raw"], validation=validation,
                                 acceptance=validation["completion"], evidence_pack=evidence_pack)
    assert "demo/unread" in answer and "待核实" in answer


def test_validation_keeps_pre_synthesis_exclusions_visible_in_brief():
    from air.research.projects import render_discovery_report, validate_discovery_synthesis

    plan = {"query_raw": "找自我进化开源项目", "run_id": "excl", "depth": "standard",
            "research_type": "projects"}
    coverage = {
        "research_type": "projects", "target_platforms": ["github"],
        "platforms": {"github": {"status": "ok", "attempted": 1, "ok": 1,
                                  "empty": 0, "errors": 0, "results": 3}},
        "completion": {"status": "完整通过", "complete": True, "criteria": ["主来源可用"]},
        "gaps": [], "needs_verification": [],
    }
    evidence_pack = {
        "research_type": "projects", "plan": plan,
        "window": {"end_utc": "2027-01-01T00:00:00Z", "open_ended": True},
        "coverage": coverage,
        "items": [{"evidence_id": "readme:demo/ok", "kind": "repo_readme", "url": "https://github.com/demo/ok",
                   "title": "demo/ok", "meta": {"repo": "demo/ok"},
                   "body": "Self-evolving agents learn from their own traces."}],
    }
    synthesis = {"projects": [{
        "name": "Demo OK", "repo": "demo/ok", "url": "https://github.com/demo/ok",
        "mechanism": "从自身轨迹学习", "why": "README 有实现说明",
        "evidence": [{"evidence_id": "readme:demo/ok",
                      "quote": "Self-evolving agents learn from their own traces."}],
    }]}
    evaluation = {"evaluations": [
        {"repo": "demo/ok", "repo_key": "demo/ok", "status": "recommended", "reason": "verified"},
        {"repo": "demo/off", "repo_key": "demo/off", "status": "off_topic",
         "reason": "off_topic_branch_pruned"},
        {"repo": "demo/concept", "repo_key": "demo/concept", "status": "concept_only",
         "reason": "no_code_files_in_repo"},
    ]}
    validation = validate_discovery_synthesis(synthesis, evidence_pack, evaluation)
    insuff = {row["repo"]: row["reason"] for row in validation["insufficient"]}
    assert insuff == {"demo/off": "evaluation_off_topic:off_topic_branch_pruned",
                      "demo/concept": "evaluation_concept_only:no_code_files_in_repo"}
    assert validation["status_counts"]["insufficient"] == 2
    report = render_discovery_report(plan=plan, evidence_pack=evidence_pack,
                                     validation=validation, evaluation=evaluation)
    assert "推荐 1 条" in report and "0 条待核实" in report and "2 条证据不足/未推荐" in report
    assert r"demo/off：evaluation\_off\_topic:off\_topic\_branch\_pruned" in report
    assert r"demo/concept：evaluation\_concept\_only:no\_code\_files\_in\_repo" in report

    # A repo already rejected by host validation is not counted twice.
    synth_dup = json.loads(json.dumps(synthesis))
    synth_dup["projects"].append({"name": "Off", "repo": "demo/off", "evidence": []})
    validation_dup = validate_discovery_synthesis(synth_dup, evidence_pack, evaluation)
    off_rows = [r for r in validation_dup["insufficient"] if r["repo"] == "demo/off"]
    assert len(off_rows) == 1 and validation_dup["status_counts"]["insufficient"] == 2


def test_live_backend_douyin_uses_site_search_and_maps_candidate_fields(monkeypatch, tmp_path):
    from air.discover import site_search
    from air.models import Candidate

    calls = []
    candidate = Candidate(
        platform="douyin", title="智能体自我进化项目拆解",
        url="https://www.douyin.com/video/1",
        canonical_url="https://www.douyin.com/video/1", author="作者甲",
        published_at="2026-12-30T08:00:00Z", metrics={"likes": 12},
        fetchability="bridge", source_channel="douyin_ego",
        discovered_at="2026-12-31T08:00:00Z", query="智能体 自我进化",
    )

    def fake_discover_douyin(query, limit=5, **kwargs):
        calls.append((query, limit, kwargs))
        return [candidate], [{"reason": "ignored"}], "douyin_ego"

    monkeypatch.setattr(site_search, "discover_douyin", fake_discover_douyin)
    posts = LiveProjectBackend(tmp_path).search_social("douyin", "智能体 自我进化", limit=3)

    assert calls == [("智能体 自我进化", 3, {})]
    assert posts == [{
        "platform": "douyin", "url": "https://www.douyin.com/video/1",
        "title": "智能体自我进化项目拆解", "text": "", "author": "作者甲",
        "created_at": "2026-12-30T08:00:00Z", "metrics": {"likes": 12},
        "channel": "douyin_ego", "read_fields": ["title"],
    }]


def test_live_backend_douyin_missing_bridge_is_need_config_in_isolated_env(monkeypatch, tmp_path):
    from air.registry import AllChannelsFailed

    for env_name in ("AIR_BROWSER_CMD", "AIR_BROWSER_CMD_DOUYIN",
                     "AIR_BROWSER_CMD_DOUYIN_BROWSER"):
        monkeypatch.delenv(env_name, raising=False)
    monkeypatch.setenv("AIR_KEENABLE_SEARCH", "0")

    with pytest.raises(AllChannelsFailed) as caught:
        LiveProjectBackend(tmp_path).search_social("douyin", "智能体")
    assert caught.value.error_class == "NEED_CONFIG"
    error_class, detail = _classify_error(caught.value)
    assert error_class == "NEED_CONFIG"
    assert "AIR_BROWSER_CMD" in detail
    assert "NEED_CREDENTIAL" not in detail and "INPUT_ERROR" not in detail


def test_live_backend_douyin_input_error_is_not_missing_login(monkeypatch, tmp_path):
    monkeypatch.setenv("AIR_KEENABLE_SEARCH", "0")
    with pytest.raises(ValueError) as caught:
        LiveProjectBackend(tmp_path).search_social("douyin", "")
    error_class, detail = _classify_error(caught.value)
    assert error_class == "INPUT_ERROR"
    assert "query must be non-empty" in detail
    assert "login" not in detail.lower() and "登录" not in detail


@pytest.mark.parametrize("declared", [
    "NEED_CONFIG", "NEED_CREDENTIAL", "RATE_LIMITED", "PLATFORM_BLOCKED", "EMPTY_RESULT",
])
def test_live_backend_douyin_propagates_and_classifies_site_search_errors(
        monkeypatch, tmp_path, declared):
    from air.discover import site_search
    from air.errors import ErrorClass
    from air.models import ChannelAttempt
    from air.registry import AllChannelsFailed

    detail = "未配置抖音浏览器桥" if declared == "NEED_CONFIG" else f"fixture {declared.lower()}"
    original = site_search.SiteSearchError(ErrorClass(declared), detail)
    failure = AllChannelsFailed(
        "search_douyin",
        [ChannelAttempt("douyin_ego", False, declared, detail),
         ChannelAttempt("douyin_browser", False, declared, detail)],
        [original, original],
    )

    def fail_discover_douyin(query, limit=5, **kwargs):
        raise failure

    monkeypatch.setattr(site_search, "discover_douyin", fail_discover_douyin)
    with pytest.raises(AllChannelsFailed) as caught:
        LiveProjectBackend(tmp_path).search_social("douyin", "智能体")
    assert caught.value is failure
    error_class, classified_detail = _classify_error(caught.value)
    assert error_class == declared
    assert detail in classified_detail


def test_error_classifier_prefers_declared_last_failure_over_earlier_attempt_text(tmp_path):
    from air.discover.site_search import SiteSearchError
    from air.errors import ErrorClass
    from air.models import ChannelAttempt
    from air.registry import AllChannelsFailed

    first = SiteSearchError(ErrorClass.PLATFORM_BLOCKED, "platform_challenge")
    last = SiteSearchError(ErrorClass.NEED_CONFIG, "未配置浏览器桥")
    failure = AllChannelsFailed(
        "search_douyin",
        [ChannelAttempt("douyin_ego", False, "PLATFORM_BLOCKED", str(first)),
         ChannelAttempt("douyin_browser", False, "NEED_CONFIG", str(last))],
        [first, last],
    )
    assert "PLATFORM_BLOCKED" in str(failure)
    assert _classify_error(failure)[0] == "NEED_CONFIG"


# ---------------------------------------------------------------- composite requirements

class PhotoCompositeBackend(FakeBackend):
    """Candidates for the unfamiliar batch background-removal request.

    Only one repository states batch background removal from photos and
    offline use in one continuous capability sentence.  The others repeat the
    individual nouns in separate sentences, in a roadmap section, or not at
    all, mirroring the frozen live sample.
    """

    def __init__(self):
        super().__init__()
        self.queries_seen = []
        self.repos = {
            "pixcut/batchoffline": self._photo_repo(
                "pixcut/batchoffline",
                "Offline batch background removal for photos",
                "# PixCut Batch\n\nBatch remove background from photos entirely offline.\n"
                "Runs locally with no internet connection.\n",
                ["pixcut/remove_background.py", "README.md"]),
            "frame/photos": self._photo_repo(
                "frame/photos",
                "DIY offline digital photo frame",
                "# PhotoFrame\n\nA DIY digital photo frame for your desk.\n"
                "**Offline**: Works also if no internet connection is available.\n"
                "It syncs photos with a local server.\n",
                ["framework/ui.py", "README.md"]),
            "flip/flipfile": self._photo_repo(
                "flip/flipfile",
                "Offline file toolbox",
                "# Flipfile\n\n**Remove BG** removes the background from photos in one click.\n"
                "**A whole batch at once** converts many documents together.\n"
                "Runs fully offline.\n",
                ["src/background.rs", "src/batch.rs", "README.md"]),
            "single/offline-bg": self._photo_repo(
                "single/offline-bg",
                "Remove photo background offline",
                "# SingleCut\n\nRemove the background from photos while offline.\n",
                ["singlecut/cut.py", "README.md"]),
            "batch/onlybg": self._photo_repo(
                "batch/onlybg",
                "Batch background removal",
                "# BatchBG\n\nBatch remove the background from photos.\n",
                ["batchbg/remove.py", "README.md"]),
            "future/faker": self._photo_repo(
                "future/faker",
                "Offline photo utilities",
                "# FakeFuture\n\nOffline photo utilities for your desktop.\n\n"
                "## Roadmap\n\nBatch remove background from photos in a future release.\n",
                ["future/ui.py", "README.md"]),
        }

    def _photo_repo(self, full_name, description, readme, tree):
        return {"full_name": full_name, "description": description, "stars": 12, "forks": 1,
                "pushed_at": "2026-12-20T00:00:00Z", "topics": ["photos"],
                "owner": full_name.split("/")[0], "default_branch": "main",
                "archived": False, "license": "MIT", "readme": readme,
                "tree": tree, "releases": []}

    def search_repos(self, query, limit=8):
        self.calls.append(("search_repos", query))
        self.queries_seen.append(query)
        return [self._row(name) for name in self.repos][:limit]

    def repo_details(self, full_name):
        self.calls.append(("repo_details", full_name))
        return self._row(full_name)

    def repo_readme(self, full_name, branch="main"):
        return {"path": "README.md", "text": self.repos[full_name]["readme"],
                "url": f"https://github.com/{full_name}/blob/{branch}/README.md"}

    def repo_tree(self, full_name, branch="main"):
        return list(self.repos[full_name]["tree"])

    def owner_repos(self, owner, limit=8):
        return []

    def forks(self, full_name, limit=5):
        return []


PHOTO_QUESTION = "帮我在 GitHub 上找能批量去除照片背景、支持离线使用的开源项目"
PHOTO_SEARCH_TERMS = ["background removal", "batch", "offline"]


def test_composite_photo_request_keeps_action_phrase_and_never_merges_synonyms():
    from air.research.projects import build_requirement_profiles

    plan = decompose(PHOTO_QUESTION, sources=["github"], depth="standard",
                     search_terms=PHOTO_SEARCH_TERMS)
    queries = [row["query"] for row in build_discovery_queries(plan, depth="standard")["github"]]
    assert any("批量去除照片背景" in q and "离线使用" in q for q in queries), queries
    assert any('"background removal"' in q and "batch" in q.lower()
               and "photos" in q.lower() and "offline" in q.lower() for q in queries), queries
    assert not any('"photos images"' in q for q in queries), queries
    assert not any('"offline local"' in q for q in queries), queries

    profiles = build_requirement_profiles(["批量去除照片背景", "离线使用"],
                                          ["background removal", "batch", "offline"])
    composite = next(p for p in profiles if p["label"] == "批量去除照片背景")
    clusters = [cluster["terms"] for cluster in composite["term_clusters"]]
    assert composite["kind"] == "composite"
    assert ["background removal"] in clusters and ["batch"] in clusters
    # "offline" is covered by the separate simple requirement, not duplicated.
    assert all("offline" not in terms for terms in clusters)


def test_composite_requires_same_sentence_and_accepts_generic_batch_phrasing():
    from air.research.projects import _profile_match_in_quote, build_requirement_profiles

    composite = build_requirement_profiles(
        ["批量去除照片背景", "离线使用"], ["background removal", "batch", "offline"])[0]
    creative_line = (
        "- **Batch editing.** Apply a recipe to a whole folder. For example, use AI "
        "background removal on all your product photos at once. "
        "See [details](https://example.com/tools/background-removal.html)."
    )
    assert _profile_match_in_quote(creative_line, composite)[0] is True
    markdown_link = (
        "For example, use [AI background removal](https://example.com/remove-background.html) "
        "on all your product photos at once."
    )
    assert _profile_match_in_quote(markdown_link, composite)[0] is True
    url_only = "[tool](https://example.com/batch/background-removal/photos)"
    assert _profile_match_in_quote(url_only, composite)[0] is False
    for sentence in (
        "Bulk background removal for product photos.",
        "Support multiple photos background removal in one run.",
        "Remove background from many photos at a time.",
    ):
        assert _profile_match_in_quote(sentence, composite)[0] is True, sentence
    unrelated_sentences_on_one_line = (
        "Batch convert documents. Remove the background from photos."
    )
    assert _profile_match_in_quote(unrelated_sentences_on_one_line, composite)[0] is False
    separate_lines = (
        "- **Remove BG**: remove the background from photos.\n"
        "- **A whole batch at once**: convert many files together."
    )
    assert _profile_match_in_quote(separate_lines, composite)[0] is False
    assert _profile_match_in_quote("Do not support bulk background removal for photos.",
                                   composite)[0] is False
    assert _profile_match_in_quote("This tool cannot bulk remove backgrounds from photos.",
                                   composite)[0] is False


def test_composite_requirement_requires_same_unit_evidence_before_recommendation(tmp_path):
    backend = PhotoCompositeBackend()
    run_dir = tmp_path / "photo-run"
    out = run_research(PHOTO_QUESTION, sources=["github"], depth="deep",
                       search_terms=PHOTO_SEARCH_TERMS, output_dir=str(run_dir),
                       run_id="photo-composite", discovery_backend=backend, now=NOW)
    assert out["status"] == "needs_host_synthesis"
    assert not any('"photos images"' in q for q in backend.queries_seen)
    assert not any('"offline local"' in q for q in backend.queries_seen)
    assert any('"background removal"' in q and "batch" in q.lower() and "photos" in q.lower()
               for q in backend.queries_seen)

    evaluation = json.loads((run_dir / "evaluation.json").read_text(encoding="utf-8"))
    by_repo = {e["repo"]: e for e in evaluation["evaluations"]}
    assert by_repo["pixcut/batchoffline"]["status"] == "recommended"
    for repo in ("frame/photos", "flip/flipfile", "single/offline-bg", "future/faker"):
        assert by_repo[repo]["status"] == "needs_verification", (repo, by_repo[repo]["status"])
        assert by_repo[repo]["reason"].startswith("composite_requirement_requires_evidence:")
    assert by_repo["batch/onlybg"]["status"] == "insufficient_content"
    assert by_repo["batch/onlybg"]["missing_constraints"] == ["离线使用"]

    coverage = json.loads((run_dir / "coverage.json").read_text(encoding="utf-8"))
    kinds = {p["label"]: p["kind"] for p in coverage["requirements"]}
    assert kinds == {"批量去除照片背景": "composite", "离线使用": "simple"}
    assert coverage["completion"]["requirement_evidence_pending"] is True

    # Negative synthetic host synthesis: offline-only quote for a photo frame,
    # a multi-line quote spanning two separate Flipfile sentences, and a
    # roadmap sentence must not be promoted into recommendations.
    negative = {
        "schema": "air.research.discovery_synthesis.v1",
        "projects": [
            {"name": "PhotoFrame", "repo": "frame/photos", "status": "recommended",
             "evidence": [{"evidence_id": "readme:frame/photos",
                           "quote": "Works also if no internet connection is available."}],
             "conditions": [{"requirement": "离线使用", "evidence_id": "readme:frame/photos",
                             "quote": "Works also if no internet connection is available.",
                             "decision": "supports", "rationale": "README 写明无网络也能用"}]},
            {"name": "Flipfile", "repo": "flip/flipfile", "status": "recommended",
             "evidence": [{"evidence_id": "readme:flip/flipfile",
                           "quote": "**Remove BG** removes the background from photos in one click.\n"
                                    "**A whole batch at once** converts many documents together."}],
             "conditions": [
                 {"requirement": "批量去除照片背景", "evidence_id": "readme:flip/flipfile",
                  "quote": "**Remove BG** removes the background from photos in one click.\n"
                           "**A whole batch at once** converts many documents together.",
                  "decision": "needs_verification",
                  "rationale": "去背景只写单张一键，批量那半句说的是转换文档，不是同一操作"},
                 {"requirement": "离线使用", "evidence_id": "readme:flip/flipfile",
                  "quote": "Runs fully offline.", "decision": "supports"}]},
            {"name": "FakeFuture", "repo": "future/faker", "status": "recommended",
             "evidence": [{"evidence_id": "readme:future/faker",
                           "quote": "Batch remove background from photos in a future release."}],
             "conditions": [
                 {"requirement": "批量去除照片背景", "evidence_id": "readme:future/faker",
                  "quote": "Batch remove background from photos in a future release.",
                  "decision": "supports", "rationale": "引文在图里自述未来发布，程序按当前能力章节拒绝"},
                 {"requirement": "离线使用", "evidence_id": "readme:future/faker",
                  "quote": "Offline photo utilities for your desktop.", "decision": "supports"}]},
        ],
    }
    neg_path = tmp_path / "negative.json"
    neg_path.write_text(json.dumps(negative, ensure_ascii=False), encoding="utf-8")
    neg_out = run_research(resume=str(run_dir), synthesis_path=str(neg_path), now=NOW)
    assert neg_out["status"] == "证据不足"
    ranking = json.loads((run_dir / "ranking.json").read_text(encoding="utf-8"))
    assert ranking["recommendations"] == []
    assert ranking["completion"]["has_recommendation"] is False
    need_repos = {n["repo"]: n["reason"] for n in ranking["needs_verification"]}
    for repo in ("frame/photos", "flip/flipfile", "future/faker"):
        assert need_repos[repo].startswith("insufficient_requirement_evidence:"), need_repos
    verification = json.loads((run_dir / "verification.json").read_text(encoding="utf-8"))
    reasons = {(i["repo"], i.get("requirement"), i["reason"])
               for i in verification["requirement_issues"]}
    assert ("future/faker", "批量去除照片背景",
            "condition_quote_outside_current_capability") in reasons
    assert ("frame/photos", "批量去除照片背景", "missing_requirement_evidence") in reasons
    neg_report = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "条件核验问题" in neg_report
    assert "引文来自未来/计划章节" in neg_report

    # Positive host synthesis: one same-sentence quote proves every required
    # condition, so the candidate stays recommended and the run can complete.
    good_quote = "Batch remove background from photos entirely offline."
    positive = {
        "schema": "air.research.discovery_synthesis.v1",
        "projects": [{
            "name": "PixCut Batch", "repo": "pixcut/batchoffline", "status": "recommended",
            "mechanism": "本地批量去背景并离线运行", "why": "同一句明确给出批量、去背景、照片和离线",
            "evidence": [{"evidence_id": "readme:pixcut/batchoffline", "quote": good_quote}],
            "conditions": [
                {"requirement": "批量去除照片背景", "evidence_id": "readme:pixcut/batchoffline",
                 "quote": good_quote, "decision": "supports",
                 "rationale": "同一句里批量修饰去背景，对象是照片"},
                {"requirement": "离线使用", "evidence_id": "readme:pixcut/batchoffline",
                 "quote": good_quote, "decision": "supports",
                 "rationale": "同一句写明 entirely offline"},
            ],
        }],
    }
    pos_path = tmp_path / "positive.json"
    pos_path.write_text(json.dumps(positive, ensure_ascii=False), encoding="utf-8")
    pos_out = run_research(resume=str(run_dir), synthesis_path=str(pos_path), now=NOW)
    assert pos_out["status"] == "完整通过"
    ranking = json.loads((run_dir / "ranking.json").read_text(encoding="utf-8"))
    recs = ranking["recommendations"]
    assert [r["repo"] for r in recs] == ["pixcut/batchoffline"]
    assert recs[0]["requirements_checked"] == ["批量去除照片背景", "离线使用"]
    assert len(recs[0]["requirement_evidence"]) == 2
    checks = {c["constraint"]: c for c in recs[0]["evaluation"]["constraint_checks"]}
    assert checks["批量去除照片背景"]["kind"] == "composite"
    assert checks["批量去除照片背景"]["matched"] is True
    assert checks["批量去除照片背景"]["evidence_id"] == "readme:pixcut/batchoffline"
    assert ranking["completion"]["status"] == "完整通过"
    verification = json.loads((run_dir / "verification.json").read_text(encoding="utf-8"))
    assert verification["requirement_issues"] == []
    pos_report = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "逐项条件依据" in pos_report
    assert "批量去除照片背景」✓（宿主判定 supports；同句原文已核验）" in pos_report
    assert "宿主理由" in pos_report
    pos_answer = (run_dir / "answer.md").read_text(encoding="utf-8")
    assert "逐项条件依据 2 条已核验" in pos_answer

    # Mixing one valid recommendation with one unsupported candidate must not
    # keep the whole run at "完整通过".
    mixed = {
        "schema": "air.research.discovery_synthesis.v1",
        "projects": positive["projects"] + [negative["projects"][0]],
    }
    mixed_path = tmp_path / "mixed.json"
    mixed_path.write_text(json.dumps(mixed, ensure_ascii=False), encoding="utf-8")
    mixed_out = run_research(resume=str(run_dir), synthesis_path=str(mixed_path), now=NOW)
    assert mixed_out["status"] == "部分完成"
    ranking = json.loads((run_dir / "ranking.json").read_text(encoding="utf-8"))
    assert [r["repo"] for r in ranking["recommendations"]] == ["pixcut/batchoffline"]
    assert any(n["repo"] == "frame/photos" for n in ranking["needs_verification"])
    assert ranking["completion"]["complete"] is False


def test_legacy_frozen_evidence_without_requirements_field_still_rejects_offline_only_quote(tmp_path):
    backend = PhotoCompositeBackend()
    plan = decompose(PHOTO_QUESTION, sources=["github"], depth="deep",
                     search_terms=PHOTO_SEARCH_TERMS)
    plan.update({"run_id": "legacy-frozen", "window": {"days": None,
                 "start_utc": "1970-01-01T00:00:00Z", "end_utc": "2027-01-01T12:00:00Z",
                 "open_ended": True},
                 "limits": {"max_total_requests": 80, "deadline_seconds": 600.0}})
    result = run_project_discovery(plan, backend, tmp_path / "legacy", now=NOW)
    pack = result["evidence_pack"]
    # Frozen b1d96c7 evidence has hard_constraints and host terms, but no
    # precomputed coverage.requirements; validation must rebuild profiles.
    pack["coverage"].pop("requirements", None)
    synthesised = {
        "schema": "air.research.discovery_synthesis.v1",
        "projects": [{
            "name": "PhotoFrame", "repo": "frame/photos", "status": "recommended",
            "evidence": [{"evidence_id": "readme:frame/photos",
                          "quote": "Works also if no internet connection is available."}],
        }],
    }
    validation = validate_discovery_synthesis(synthesised, pack, result)
    assert validation["recommendations"] == []
    assert validation["completion"]["status"] == "证据不足"
    assert validation["completion"]["complete"] is False
    needs = {n["repo"]: n["reason"] for n in validation["needs_verification"]}
    assert needs["frame/photos"] == "insufficient_requirement_evidence:批量去除照片背景,离线使用"
    assert any(i["repo"] == "frame/photos" and i["requirement"] == "批量去除照片背景"
               and i["reason"] == "missing_requirement_evidence"
               for i in validation["requirement_issues"])


class ContractScanBackend(FakeBackend):
    """Cross-domain check: a composite built only from known glossary words."""

    def __init__(self):
        super().__init__()
        self.repos = {
            "ocr/contract-table": {
                "full_name": "ocr/contract-table",
                "description": "Recognizes scanned contracts and extracts tables",
                "stars": 9, "forks": 1, "pushed_at": "2026-12-20T00:00:00Z",
                "topics": ["ocr"], "owner": "ocr", "default_branch": "main",
                "archived": False, "license": "MIT",
                "readme": "# Contract Table OCR\n\nRecognizes scanned contracts and extracts tables into spreadsheets.\n",
                "tree": ["ocr/scan.py", "ocr/table.py", "README.md"], "releases": [],
            },
            "template/contract-only": {
                "full_name": "template/contract-only",
                "description": "Recognizes and extracts tables from contract templates",
                "stars": 20, "forks": 2, "pushed_at": "2026-12-21T00:00:00Z",
                "topics": ["contract"], "owner": "template", "default_branch": "main",
                "archived": False, "license": "MIT",
                "readme": "# Contract Templates\n\nRecognizes and extracts tables from contract templates.\n",
                "tree": ["templates/extract.py", "README.md"], "releases": [],
            },
        }

    def search_repos(self, query, limit=8):
        self.calls.append(("search_repos", query))
        return [self._row(name) for name in self.repos][:limit]

    def repo_details(self, full_name):
        return self._row(full_name)

    def repo_readme(self, full_name, branch="main"):
        return {"path": "README.md", "text": self.repos[full_name]["readme"],
                "url": f"https://github.com/{full_name}/blob/{branch}/README.md"}

    def repo_tree(self, full_name, branch="main"):
        return list(self.repos[full_name]["tree"])

    def owner_repos(self, owner, limit=8):
        return []

    def forks(self, full_name, limit=5):
        return []


def test_cross_domain_composite_contract_scan_keeps_all_concepts_and_downgrades_single_noun(tmp_path):
    question = "帮我找能识别合同扫描件并提取表格的工具"
    plan = decompose(question, sources=["github"], depth="standard")
    queries = [row["query"] for row in build_discovery_queries(plan, depth="standard")["github"]]
    assert any("contract" in q and "scan" in q for q in queries), queries

    backend = ContractScanBackend()
    run_dir = tmp_path / "contract-run"
    out = run_research(question, sources=["github"], depth="deep",
                       output_dir=str(run_dir), run_id="contract-composite",
                       discovery_backend=backend, now=NOW)
    assert out["status"] == "needs_host_synthesis"
    evaluation = json.loads((run_dir / "evaluation.json").read_text(encoding="utf-8"))
    by_repo = {e["repo"]: e for e in evaluation["evaluations"]}
    assert by_repo["ocr/contract-table"]["status"] == "recommended"
    assert by_repo["template/contract-only"]["status"] == "needs_verification"
    assert by_repo["template/contract-only"]["reason"] == \
        "composite_requirement_requires_evidence:合同扫描件"

    # Claiming the composite condition with a contract-only sentence must fail
    # the same-unit evidence check instead of letting "contract" satisfy it.
    contract_only_quote = "Recognizes and extracts tables from contract templates."
    bad = {
        "schema": "air.research.discovery_synthesis.v1",
        "projects": [{
            "name": "Contract Templates", "repo": "template/contract-only",
            "status": "recommended",
            "evidence": [{"evidence_id": "readme:template/contract-only",
                          "quote": contract_only_quote}],
            "conditions": [
                {"requirement": "合同扫描件", "evidence_id": "readme:template/contract-only",
                 "quote": contract_only_quote, "decision": "needs_verification",
                 "rationale": "引文只写合同模板，不能证明是扫描件"},
                {"requirement": "表格", "evidence_id": "readme:template/contract-only",
                 "quote": contract_only_quote, "decision": "supports"},
                {"requirement": "识别", "evidence_id": "readme:template/contract-only",
                 "quote": contract_only_quote, "decision": "supports"},
                {"requirement": "提取", "evidence_id": "readme:template/contract-only",
                 "quote": contract_only_quote, "decision": "supports"},
            ],
        }],
    }
    bad_path = tmp_path / "bad-contract.json"
    bad_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    bad_out = run_research(resume=str(run_dir), synthesis_path=str(bad_path), now=NOW)
    assert bad_out["status"] == "证据不足"
    verification = json.loads((run_dir / "verification.json").read_text(encoding="utf-8"))
    assert any(i["repo"] == "template/contract-only" and i["requirement"] == "合同扫描件"
               and i["reason"] == "host_decision_needs_verification"
               for i in verification["requirement_issues"])

    good_quote = "Recognizes scanned contracts and extracts tables into spreadsheets."
    good = {
        "schema": "air.research.discovery_synthesis.v1",
        "projects": [{
            "name": "Contract Table OCR", "repo": "ocr/contract-table",
            "status": "recommended",
            "evidence": [{"evidence_id": "readme:ocr/contract-table", "quote": good_quote}],
            "conditions": [
                {"requirement": "合同扫描件", "evidence_id": "readme:ocr/contract-table",
                 "quote": good_quote, "decision": "supports",
                 "rationale": "同一句写明识别扫描合同"},
                {"requirement": "表格", "evidence_id": "readme:ocr/contract-table",
                 "quote": good_quote, "decision": "supports"},
                {"requirement": "识别", "evidence_id": "readme:ocr/contract-table",
                 "quote": good_quote, "decision": "supports"},
                {"requirement": "提取", "evidence_id": "readme:ocr/contract-table",
                 "quote": good_quote, "decision": "supports"},
            ],
        }],
    }
    good_path = tmp_path / "good-contract.json"
    good_path.write_text(json.dumps(good, ensure_ascii=False), encoding="utf-8")
    good_out = run_research(resume=str(run_dir), synthesis_path=str(good_path), now=NOW)
    assert good_out["status"] == "完整通过"
    ranking = json.loads((run_dir / "ranking.json").read_text(encoding="utf-8"))
    assert [r["repo"] for r in ranking["recommendations"]] == ["ocr/contract-table"]
    assert ranking["recommendations"][0]["requirements_checked"] == ["合同扫描件", "表格", "识别", "提取"]


def test_evidence_ownership_binds_source_repo_for_evidence_conditions_and_fallback():
    def item(eid, repo, body="Runs fully offline."):
        return {"evidence_id": eid, "kind": "repo_readme", "platform": "github",
                "url": f"https://github.com/{eid.split(':', 1)[1]}",
                "title": eid, "meta": {"repo": repo} if repo else {}, "body": body}

    evidence_pack = {
        "research_type": "projects",
        "window": {"end_utc": "2027-01-01T00:00:00Z", "open_ended": True},
        "coverage": {"hard_constraints": ["离线使用"],
                     "completion": {"status": "部分完成", "complete": False}},
        "items": [
            item("readme:alpha/one", "Alpha/One"),
            item("readme:beta/two", "beta/two"),
            item("readme:gamma/three", "gamma/three"),
            item("readme:delta/four", None),
        ],
    }
    quote = "Runs fully offline."

    def entry(repo, evidence_id, condition_id=None, quote_id=None):
        return {"name": repo, "repo": repo, "status": "recommended",
                "evidence": [{"evidence_id": evidence_id, "quote": quote}],
                "conditions": [{"requirement": "离线使用",
                                "evidence_id": condition_id or evidence_id,
                                "quote": quote_id or quote, "decision": "supports"}]}

    # Normal same-repo evidence passes even when collector casing differs.
    normal = validate_discovery_synthesis({"projects": [entry("alpha/one", "readme:alpha/one")]},
                                          evidence_pack, {"evaluations": []})
    assert [r["repo"] for r in normal["recommendations"]] == ["alpha/one"]
    assert normal["ownership_issues"] == [] and normal["cross_repo_clues"] == []
    assert normal["recommendations"][0]["evidence"][0]["source_repo"] == "alpha/one"
    assert normal["recommendations"][0]["requirement_evidence"][0]["source_repo"] == "alpha/one"

    # Swapping the other repo's evidence and conditions is a cross-repo clue only.
    swapped = validate_discovery_synthesis(
        {"projects": [entry("beta/two", "readme:alpha/one")]}, evidence_pack, {"evaluations": []})
    assert swapped["recommendations"] == []
    reasons = {i["reason"] for i in swapped["ownership_issues"]}
    assert "evidence_repo_mismatch" in reasons
    assert {c["source_repo"] for c in swapped["cross_repo_clues"]} == {"alpha/one"}
    assert swapped["completion"]["complete"] is False

    # Swapping only conditions cannot fall back to the repo's own evidence.
    cond_swapped = validate_discovery_synthesis(
        {"projects": [dict(entry("beta/two", "readme:beta/two", "readme:alpha/one"))]},
        evidence_pack, {"evaluations": []})
    assert cond_swapped["recommendations"] == []
    assert any(i["reason"] == "condition_source_repo_mismatch"
               and i["repo"] == "beta/two" for i in cond_swapped["requirement_issues"])

    # Swapping one ordinary evidence entry drops only that quote; a valid
    # attributed quote and conditions can still stand on their own.
    mixed_entry = entry("beta/two", "readme:beta/two", "readme:beta/two")
    mixed_entry["evidence"].append({"evidence_id": "readme:alpha/one", "quote": quote})
    ev_swapped = validate_discovery_synthesis({"projects": [mixed_entry]}, evidence_pack,
                                              {"evaluations": []})
    assert [r["repo"] for r in ev_swapped["recommendations"]] == ["beta/two"]
    rec = ev_swapped["recommendations"][0]
    assert all(e["evidence_id"] == "readme:beta/two" for e in rec["evidence"])
    assert any(i["reason"] == "evidence_repo_mismatch" for i in ev_swapped["ownership_issues"])
    assert any(c["evidence_id"] == "readme:alpha/one" for c in ev_swapped["cross_repo_clues"])
    assert ev_swapped["completion"]["complete"] is False

    # If ordinary evidence consists only of another repo's quote, valid
    # conditions cannot silently substitute for it.
    ev_only_swapped = validate_discovery_synthesis(
        {"projects": [entry("beta/two", "readme:alpha/one", "readme:beta/two")]},
        evidence_pack, {"evaluations": []})
    assert ev_only_swapped["recommendations"] == []
    assert any(i["reason"] == "evidence_repo_mismatch"
               for i in ev_only_swapped["ownership_issues"])

    # Missing collector attribution cannot back a repo.
    missing = validate_discovery_synthesis(
        {"projects": [entry("delta/four", "readme:delta/four")]}, evidence_pack, {"evaluations": []})
    assert missing["recommendations"] == []
    assert any(i["reason"] == "missing_source_repo" for i in missing["ownership_issues"])
    missing_cond = validate_discovery_synthesis(
        {"projects": [entry("beta/two", "readme:beta/two", "readme:delta/four")]},
        evidence_pack, {"evaluations": []})
    assert missing_cond["recommendations"] == []
    assert any(i["reason"] == "condition_source_repo_missing"
               for i in missing_cond["requirement_issues"])

    # Entries without host decisions cannot be auto-promoted from keyword
    # co-occurrence; attribution is still verified on the evidence path.
    legacy_ok = validate_discovery_synthesis(
        {"projects": [{"name": "alpha/one", "repo": "alpha/one",
                       "evidence": [{"evidence_id": "readme:alpha/one", "quote": quote}]}]},
        evidence_pack, {"evaluations": []})
    assert legacy_ok["recommendations"] == []
    assert any(i["reason"] == "missing_requirement_evidence"
               for i in legacy_ok["requirement_issues"])
    assert legacy_ok["ownership_issues"] == []

    legacy_bad = validate_discovery_synthesis(
        {"projects": [{"name": "gamma/three", "repo": "gamma/three",
                       "evidence": [{"evidence_id": "readme:alpha/one", "quote": quote}]}]},
        evidence_pack, {"evaluations": []})
    assert legacy_bad["recommendations"] == []
    assert {r["repo"] for r in legacy_bad["insufficient"]} == {"gamma/three"}
    assert any(i["reason"] == "evidence_repo_mismatch" for i in legacy_bad["ownership_issues"])


def test_ownership_problems_render_readable_report_section():
    from air.research.projects import render_discovery_report

    plan = {"query_raw": "找离线可用项目", "run_id": "own", "depth": "standard",
            "research_type": "projects"}
    evidence_pack = {"research_type": "projects", "plan": plan, "coverage": {
        "hard_constraints": ["离线使用"], "platforms": {}, "target_platforms": ["github"],
        "completion": {"status": "部分完成", "complete": False}}, "items": [
        {"evidence_id": "readme:beta/two", "kind": "repo_readme", "meta": {"repo": "alpha/one"},
         "url": "https://github.com/alpha/one", "title": "alpha/one", "body": "Runs fully offline."}],
        "window": {"end_utc": "2027-01-01T00:00:00Z", "open_ended": True}}
    synthesis = {"projects": [{"name": "beta/two", "repo": "beta/two", "status": "recommended",
                               "evidence": [{"evidence_id": "readme:beta/two",
                                             "quote": "Runs fully offline."}],
                               "conditions": [{"requirement": "离线使用",
                                               "evidence_id": "readme:beta/two",
                                               "quote": "Runs fully offline."}]}]}
    validation = validate_discovery_synthesis(synthesis, evidence_pack, {"evaluations": []})
    report = render_discovery_report(plan=plan, evidence_pack=evidence_pack,
                                     validation=validation, evaluation={"evaluations": []})
    assert "### 证据归属问题" in report
    assert "### 跨仓线索（不计入本仓能力依据）" in report
    assert "来源" in report and "alpha/one" in report


class SingleSentenceContradictionBackend(PhotoCompositeBackend):
    """One sentence mentions batch photo resizing, but background removal is
    explicitly limited to one photo at a time.  Retrieval sees the keywords;
    only the host's semantic judgment can reject the mixed operation."""

    def __init__(self):
        super().__init__()
        self.queries_seen = []
        self.repos = {
            "tricky/onesentence": self._photo_repo(
                "tricky/onesentence",
                "Batch resize photos with background removal",
                "# Tricky One\n\nBatch resize photos, with background removal available for one photo at a time.\n",
                ["tricky/resize.py", "README.md"]),
        }


def test_host_semantic_decision_blocks_same_sentence_different_operation(tmp_path):
    question = "帮我在 GitHub 上找能批量去除照片背景的开源项目"
    run_dir = tmp_path / "tricky-semantics"
    backend = SingleSentenceContradictionBackend()
    out = run_research(question, sources=["github"], depth="deep",
                       search_terms=["background removal", "batch", "photos"],
                       output_dir=str(run_dir), run_id="tricky-semantics",
                       discovery_backend=backend, now=NOW)
    assert out["status"] == "needs_host_synthesis"
    evaluation = json.loads((run_dir / "evaluation.json").read_text(encoding="utf-8"))
    by_repo = {e["repo"]: e for e in evaluation["evaluations"]}
    # Keyword-level pre-screening alone sees all words in one sentence.
    assert by_repo["tricky/onesentence"]["status"] == "recommended"
    quote = ("Batch resize photos, with background removal available for one photo at a time.")

    def synthesize(decision=None):
        condition = {"requirement": "批量去除照片背景",
                     "evidence_id": "readme:tricky/onesentence", "quote": quote}
        if decision:
            condition["decision"] = decision
            condition["rationale"] = "批量修饰的是 resize photos，去背景限定 one photo at a time，不是同一操作"
        return {"schema": "air.research.discovery_synthesis.v1", "projects": [{
            "name": "Tricky One", "repo": "tricky/onesentence", "status": "recommended",
            "mechanism": "批量缩放照片并支持单张去背景",
            "why": "同一句提到批量缩放与单张去背景",
            "evidence": [{"evidence_id": "readme:tricky/onesentence", "quote": quote}],
            "conditions": [condition],
        }]}

    # Word co-occurrence with no host decision must not auto-confirm.
    missing_path = tmp_path / "tricky-missing.json"
    missing_path.write_text(json.dumps(synthesize(), ensure_ascii=False), encoding="utf-8")
    missing_out = run_research(resume=str(run_dir), synthesis_path=str(missing_path), now=NOW)
    assert missing_out["status"] == "证据不足"
    ranking = json.loads((run_dir / "ranking.json").read_text(encoding="utf-8"))
    assert ranking["recommendations"] == []
    verification = json.loads((run_dir / "verification.json").read_text(encoding="utf-8"))
    assert any(i["repo"] == "tricky/onesentence" and i["reason"] == "missing_host_decision"
               for i in verification["requirement_issues"])

    # Host explicitly judges the sentence as contradicting the requested
    # operation; the program binds that judgment and keeps it out of ranking.
    contradicted_path = tmp_path / "tricky-contradicts.json"
    contradicted_path.write_text(json.dumps(synthesize("contradicts"), ensure_ascii=False),
                                 encoding="utf-8")
    contradicted_out = run_research(resume=str(run_dir), synthesis_path=str(contradicted_path), now=NOW)
    assert contradicted_out["status"] == "证据不足"
    ranking = json.loads((run_dir / "ranking.json").read_text(encoding="utf-8"))
    assert ranking["recommendations"] == []
    needs = {n["repo"]: n["reason"] for n in ranking["needs_verification"]}
    assert needs["tricky/onesentence"] == "host_requirement_contradicted:批量去除照片背景"
    verification = json.loads((run_dir / "verification.json").read_text(encoding="utf-8"))
    assert any(i["requirement"] == "批量去除照片背景" and i["reason"] == "host_decision_contradicts"
               for i in verification["requirement_issues"])
    report = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "宿主判定该引文与条件矛盾" in report
    answer = (run_dir / "answer.md").read_text(encoding="utf-8")
    assert "宿主判定必要条件与证据矛盾" in answer

    # The same sentence with an explicit host support judgment can recommend,
    # proving the decision (not word co-occurrence) is the binding judgment.
    supported_path = tmp_path / "tricky-supports.json"
    supported_path.write_text(json.dumps(synthesize("supports"), ensure_ascii=False), encoding="utf-8")
    supported_out = run_research(resume=str(run_dir), synthesis_path=str(supported_path), now=NOW)
    assert supported_out["status"] == "完整通过"
    ranking = json.loads((run_dir / "ranking.json").read_text(encoding="utf-8"))
    assert [r["repo"] for r in ranking["recommendations"]] == ["tricky/onesentence"]
    rec = ranking["recommendations"][0]
    assert rec["requirement_evidence"][0]["decision"] == "supports"
    assert rec["requirement_evidence"][0]["rationale"].startswith("批量修饰的是 resize photos")
