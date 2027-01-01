"""Offline end-to-end tests for ``air research`` with fake channel backends."""

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from air.bridge.protocol import BridgeResult
from air.models import Candidate
from air.research import run_research
from air.research import collect as research_collect
from air.research.budget import limits_for_depth
from tests.air.research_review_helpers import make_review


NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
NOW_ISO = "2026-12-31T12:00:00Z"
QUERY = "用内置全网实时数据工具（无需 API Key），帮我查一下最近 7 天 GitHub、X 和 Reddit 上开发者讨论最多的 AI 编程工作流痛点，给我一份简明洞察。"


class FixtureError(Exception):
    def __init__(self, error_class, detail="fixture_error"):
        self.error_class = error_class
        super().__init__(detail)


def gh_cand(repo, number, title, created, *, updated=None, comments=2, author="dev1",
            excerpt="", is_pr=False, author_type="User"):
    url = f"https://github.com/{repo}/issues/{number}"
    metrics = {"repo": repo, "number": number, "created_at": created,
               "updated_at": updated if updated is not None else created, "comments": comments,
               "state": "open", "labels": [], "author_type": author_type,
               "is_pr": is_pr, "body_excerpt": excerpt}
    return Candidate("github", title, url, url, author, created, metrics, "ok",
                     "github_rest_issues", NOW_ISO, "q")


def x_cand(tweet_id, text, created, *, author="dev1", conversation=None, reply_to="",
           likes=0, replies=0, retweets=0):
    url = f"https://x.com/{author}/status/{tweet_id}"
    metrics = {"tweet_id": str(tweet_id), "has_media": False, "media_count": 0,
               "conversation_id": str(conversation or tweet_id), "like_count": likes,
               "reply_count": replies, "retweet_count": retweets}
    if reply_to:
        metrics["in_reply_to_status_id"] = str(reply_to)
        metrics["is_reply"] = True
    return Candidate("x", text, url, url, author, created, metrics, "ok", "x_topic_ego", NOW_ISO, "q")


def rd_cand(post_id, sub, title, created, *, author="u1", score=10, comments=3):
    url = f"https://www.reddit.com/r/{sub}/comments/{post_id}/slug/"
    metrics = {"score": score, "comments": comments, "subreddit": sub, "post_id": post_id}
    return Candidate("reddit", title, url, url, author, created, metrics, "ok", "reddit_search", NOW_ISO, "q")


class World:
    def __init__(self):
        self.repos = {}
        self.gh_rows = []
        self.gh_issue = {}
        self.gh_comments = {}
        self.x_rows = {}
        self.x_post = {}
        self.rd_rows = {}
        self.rd_post = {}
        self.rd_comments = {}
        self.calls = []
        self.x_fail = None
        self.rd_fail = None
        self.gh_fail = None

    # ---- fake channel functions
    def get_repo(self, repo):
        self.calls.append(("repo", repo))
        if repo not in self.repos:
            raise FixtureError("EMPTY_RESULT", f"github resource not found: {repo}")
        value = self.repos[repo]
        if isinstance(value, Exception):
            raise value
        return value

    def search_gh(self, query, limit, include_body=False):
        self.calls.append(("gh_search", query))
        if self.gh_fail is not None:
            raise self.gh_fail
        repos = [tok.split("repo:", 1)[1] for tok in query.split() if tok.startswith("repo:")]
        rows = [row for row in self.gh_rows if (not repos or row.metrics.get("repo") in repos)]
        if "created:>=" in query:
            date = query.split("created:>=", 1)[1].split()[0]
            rows = [row for row in rows if row.metrics.get("created_at") is None
                    or row.metrics.get("created_at") >= date]
        if "updated:>=" in query:
            date = query.split("updated:>=", 1)[1].split()[0]
            rows = [row for row in rows if (row.metrics.get("updated_at") or "") >= date]
        terms = [tok for tok in query.split() if not tok.startswith(("repo:", "created:", "updated:"))
                 and tok not in ("is:issue", "-is:draft", "is:pr")]
        if terms:
            hay = lambda row: (row.title + " " + str((row.metrics or {}).get("body_excerpt") or "")).lower()
            rows = [row for row in rows if all(term.lower() in hay(row) for term in terms)]
        rows = [row for row in rows if not row.metrics.get("is_pr")]
        return rows[:limit], {}, "github_rest_issues"

    def fetch_issue(self, repo, number):
        self.calls.append(("gh_issue", f"{repo}#{number}"))
        value = self.gh_issue.get((repo, number))
        if value is None:
            raise FixtureError("EMPTY_RESULT", "issue not found")
        if isinstance(value, Exception):
            raise value
        return value

    def fetch_issue_comments(self, repo, number, *, since=None, per_page=20):
        self.calls.append(("gh_comments", f"{repo}#{number}"))
        rows = list(self.gh_comments.get((repo, number), []))
        if since:
            rows = [r for r in rows if (r.get("updated_at") or r.get("created_at") or "") >= since]
        return rows[:per_page]

    def search_x(self, query, limit, *, max_pages=None, diagnostics=None):
        self.calls.append(("x_search", query))
        if self.x_fail is not None:
            raise self.x_fail
        for key, rows in self.x_rows.items():
            if key == query:
                if diagnostics is not None:
                    diagnostics.update({"pages_requested": 1, "pages_captured": 1, "rows": len(rows)})
                return list(rows)[:limit], {}, "x_topic_ego"
        if diagnostics is not None:
            diagnostics.update({"pages_requested": 1, "pages_captured": 1, "rows": 0})
        raise FixtureError("EMPTY_RESULT", f"no results for {query}")

    def search_reddit(self, platform, query, limit=5, *, extra_params=None, **kwargs):
        assert platform == "reddit"
        sub = (extra_params or {}).get("subreddit") or ""
        self.calls.append(("rd_search", f"{sub}:{query}"))
        if self.rd_fail is not None:
            raise self.rd_fail
        rows = self.rd_rows.get((sub, query))
        if rows is None:
            raise FixtureError("EMPTY_RESULT", f"no reddit results for {sub}:{query}")
        return list(rows)[:limit], {}, "reddit_search"

    def post_reddit(self, url, params=None):
        self.calls.append(("rd_post", url))
        value = self.rd_post.get(url)
        if value is None:
            raise FixtureError("EMPTY_RESULT", "reddit post missing")
        return value

    def comments_reddit(self, url, params=None):
        self.calls.append(("rd_comments", url))
        value = self.rd_comments.get(url)
        if value is None:
            raise FixtureError("EMPTY_RESULT", "no comments")
        return value

    def bridge(self, command, url, *, timeout, timeout_reason, error, env=None):
        self.calls.append(("x_post_bridge", url))
        value = self.x_post.get(url)
        if value is None:
            raise RuntimeError("UPSTREAM_BROKEN: bridge_fixture_missing")
        if isinstance(value, Exception):
            raise value
        return BridgeResult(payload=value, elapsed_ms=1.0, returncode=0, stderr="")


@pytest.fixture
def install_world(monkeypatch):
    def _install(world):
        monkeypatch.setenv("AIR_BROWSER_CMD_X_POST", "fixture-x-post")
        monkeypatch.setenv("AIR_RESEARCH_BACKOFF_S", "0")
        monkeypatch.setattr(research_collect, "get_github_repo", world.get_repo)
        monkeypatch.setattr(research_collect, "search_github_issues", world.search_gh)
        monkeypatch.setattr(research_collect, "fetch_github_issue", world.fetch_issue)
        monkeypatch.setattr(research_collect, "fetch_github_issue_comments", world.fetch_issue_comments)
        monkeypatch.setattr(research_collect, "discover_x_topic", world.search_x)
        monkeypatch.setattr(research_collect, "discover_account_search", world.search_reddit)
        monkeypatch.setattr(research_collect, "fetch_reddit_post", world.post_reddit)
        monkeypatch.setattr(research_collect, "fetch_reddit_comments", world.comments_reddit)
        monkeypatch.setattr(research_collect, "run_bridge", world.bridge)
        monkeypatch.setattr(research_collect.Collector, "_x_mirror",
                            lambda self, url: {"text": f"mirror body for {url}", "channel": "x_fxtwitter",
                                               "diagnostics": {}, "attempts": 1})
        return world
    return _install


def _issue(repo, number, title, created, updated, body, comments_total=2):
    return {"repo": repo, "number": number, "title": title, "body": body,
            "author": "dev1", "author_type": "User", "is_bot": False,
            "created_at": created, "updated_at": updated, "state": "open",
            "comments_total": comments_total, "labels": [],
            "html_url": f"https://github.com/{repo}/issues/{number}", "body_chars": len(body)}


def _comment(cid, author, created, body, *, is_bot=False, author_type="User", repo="acme", number=1):
    return {"id": cid, "author": author, "author_type": author_type, "is_bot": is_bot,
            "body": body, "created_at": created, "updated_at": created,
            "html_url": f"https://github.com/{repo}/issues/{number}#issuecomment-{cid}"}


def _reddit_comments(rows, *, declared=None, login_limited=True):
    return {"comments": rows, "visible_comment_count": len(rows),
            "comment_count": declared if declared is not None else len(rows),
            "sub_comment_count": 0, "sub_comments_available": False,
            "more_available": bool(declared and declared > len(rows)),
            "login_limited": login_limited, "complete": True}


def build_full_world():
    w = World()
    w.repos = {
        "anthropics/claude-code": {"full_name": "anthropics/claude-code", "has_issues": True,
                                    "open_issues_count": 100, "archived": False},
        "openai/codex": {"full_name": "openai/codex", "has_issues": True,
                         "open_issues_count": 200, "archived": False},
        "google-gemini/gemini-cli": {"full_name": "google-gemini/gemini-cli", "has_issues": True,
                                     "open_issues_count": 50, "archived": False},
        "cursor/cursor": {"full_name": "cursor/cursor", "has_issues": False,
                          "open_issues_count": 4, "archived": False},
        # github/copilot intentionally absent -> repo_unverified gap
    }
    w.gh_rows = [
        gh_cand("anthropics/claude-code", 101, "Agent forgets rules after every reset",
                "2026-12-28T10:00:00Z", comments=3,
                excerpt="After a context reset the agent forgets my project rules and approval prompts pile up."),
        gh_cand("google-gemini/gemini-cli", 304, "Context window too small for large repo",
                "2026-12-29T15:00:00Z", comments=2,
                excerpt="The context window is too small for my repo and the agent truncates files."),
        gh_cand("anthropics/claude-code", 105, "Approval step stuck in review",
                "2026-12-27T12:00:00Z", comments=1,
                excerpt="Every edit requires manual approval and the workflow gets stuck in review."),
        gh_cand("anthropics/claude-code", 106, "Approval prompts slow down workflow",
                "2026-12-28T12:00:00Z", comments=1,
                excerpt="Approval prompts interrupt my workflow constantly."),
        gh_cand("openai/codex", 202, "Old issue: tests loop forever after failure",
                "2026-12-20T08:00:00Z", updated="2026-12-30T08:00:00Z", comments=5,
                excerpt="Older report: when tests fail the agent loops forever and burns tokens waiting for approval."),
        gh_cand("google-gemini/gemini-cli", 303, "Old thread edited only",
                "2026-12-18T08:00:00Z", updated="2026-12-29T08:00:00Z", comments=2,
                excerpt="Old thread that was only edited; no new human reply."),
        gh_cand("openai/codex", 206, "Undated report", None, comments=0, excerpt="date missing"),
        gh_cand("acme/radar", 999, "Daily Digest 2026-12-31", "2026-12-31T01:00:00Z",
                author="agents-radar[bot]", author_type="Bot", comments=0,
                excerpt="ai coding workflow automated digest"),
    ]
    w.gh_issue = {
        ("anthropics/claude-code", 101): _issue(
            "anthropics/claude-code", 101, "Agent forgets rules after every reset",
            "2026-12-28T10:00:00Z", "2026-12-29T10:00:00Z",
            "After a context reset the agent forgets my project rules and I have to paste them again every session.", 3),
        ("google-gemini/gemini-cli", 304): _issue(
            "google-gemini/gemini-cli", 304, "Context window too small for large repo",
            "2026-12-29T15:00:00Z", "2026-12-30T12:00:00Z",
            "The context window is too small for my repo and the agent truncates files and misses errors.", 2),
        ("anthropics/claude-code", 105): _issue(
            "anthropics/claude-code", 105, "Approval step stuck in review",
            "2026-12-27T12:00:00Z", "2026-12-27T12:00:00Z",
            "Every edit requires manual approval and the workflow gets stuck in review.", 1),
        ("anthropics/claude-code", 106): _issue(
            "anthropics/claude-code", 106, "Approval prompts slow down workflow",
            "2026-12-28T12:00:00Z", "2026-12-28T12:00:00Z",
            "Approval prompts interrupt my workflow constantly.", 1),
        ("openai/codex", 202): _issue(
            "openai/codex", 202, "Old issue: tests loop forever after failure",
            "2026-12-20T08:00:00Z", "2026-12-30T08:00:00Z",
            "Older report from before the window about tests failing and waiting for approval.", 5),
        ("google-gemini/gemini-cli", 303): _issue(
            "google-gemini/gemini-cli", 303, "Old thread edited only",
            "2026-12-18T08:00:00Z", "2026-12-29T08:00:00Z",
            "Old thread with only an edit and a bot note.", 2),
    }
    w.gh_comments = {
        ("anthropics/claude-code", 101): [
            _comment("c1", "alice", "2026-12-29T10:00:00Z", "Same here: every reset loses the rules and I waste time re-explaining.", repo="anthropics/claude-code", number=101),
            _comment("c2", "bob", "2026-12-30T09:00:00Z", "The context window fills up and rules get dropped silently.", repo="anthropics/claude-code", number=101),
            _comment("c3", "github-actions[bot]", "2026-12-30T10:00:00Z", "This issue has been automatically marked as stale.", is_bot=True, author_type="Bot", repo="anthropics/claude-code", number=101),
        ],
        ("google-gemini/gemini-cli", 304): [
            _comment("d1", "carol", "2026-12-30T12:00:00Z", "Truncation silently drops my files and misses obvious errors.", repo="google-gemini/gemini-cli", number=304),
            _comment("d2", "dave", "2026-12-30T13:00:00Z", "Same here, context window too small for a monorepo.", repo="google-gemini/gemini-cli", number=304),
        ],
        ("anthropics/claude-code", 105): [_comment("e1", "erin", "2026-12-27T13:00:00Z", "Approval prompts interrupt my flow too.", repo="anthropics/claude-code", number=105)],
        ("anthropics/claude-code", 106): [_comment("f1", "frank", "2026-12-28T13:00:00Z", "Manual approval makes the workflow slow.", repo="anthropics/claude-code", number=106)],
        ("openai/codex", 202): [
            _comment("g1", "grace", "2026-12-21T08:00:00Z", "Old comment from before the window.", repo="openai/codex", number=202),
            _comment("g2", "github-actions[bot]", "2026-12-29T08:00:00Z", "This issue has been automatically marked as stale.", is_bot=True, author_type="Bot", repo="openai/codex", number=202),
            _comment("g3", "heidi", "2026-12-30T07:00:00Z", "Still happens today: when tests fail the agent loops forever and burns tokens.", repo="openai/codex", number=202),
            _comment("g4", "ivan", "2026-12-31T08:00:00Z", "Confirmed on the latest version: infinite retry loop after test failure.", repo="openai/codex", number=202),
        ],
        ("google-gemini/gemini-cli", 303): [
            _comment("h1", "judy", "2026-12-18T09:00:00Z", "Old human comment before the window.", repo="google-gemini/gemini-cli", number=303),
            _comment("h2", "github-actions[bot]", "2026-12-29T09:00:00Z", "This issue has been automatically marked as stale.", is_bot=True, author_type="Bot", repo="google-gemini/gemini-cli", number=303),
        ],
    }
    # ---- X
    x1 = x_cand(9001, "My AI coding workflow gets stuck when the agent forgets rules after every reset. Every session I re-paste context and burn tokens.", "2026-12-28T11:00:00Z", likes=80, replies=12)
    x3 = x_cand(9003, "Context window too small for big repos, the agent truncates files and misses errors. Annoying workflow.", "2026-12-29T12:00:00Z", likes=30, replies=4)
    x5 = x_cand(9005, "Honestly Claude Code works great for my workflow, love it, no issues after switching.", "2026-12-27T09:00:00Z", likes=5)
    x6 = x_cand(9006, "Review approval prompts interrupt my workflow, frustrating.", "2026-12-30T09:00:00Z", likes=10)
    x7 = x_cand(9007, "Agent loops forever after tests fail, broken!", "2026-12-30T10:00:00Z", likes=2)
    x9 = x_cand(9009, "claude code context resets every chat, so frustrating", "2026-12-29T14:00:00Z", author="dev2", likes=40, replies=2)
    x10 = x_cand(9010, "claude code approval prompts are annoying", "2026-12-30T11:00:00Z", author="dev3", likes=3)
    x4 = x_cand(9004, "Reply complaining about broken workflow in an old thread", "2026-12-30T12:00:00Z", author="dev4", conversation="8999", reply_to="8999")
    x11 = x_cand(9011, "Context resets wipe my rules and burn tokens, frustrating.", "2026-12-30T14:00:00Z", author="dev5", likes=20)
    w.x_rows = {
        "ai coding workflow (frustrating OR broken OR annoying OR stuck)": [x1, x3, x5, x6, x7, x4],
        "claude code workflow frustrating": [x9, x10, x1],
        "context workflow frustrating": [x11, x3],
    }
    def x_payload(text, replies=None):
        return {"text": text, "title": text[:80], "author": "dev", "published_at": "2026-12-28T11:00:00Z",
                "final_url": "https://x.com/dev/status/1", "login_required": False, "blocked": False,
                "truncated": False, "complete": True, "articles_seen": 1, "replies": replies or []}
    w.x_post = {
        x1.url: x_payload(x1.title, [{"handle": "other", "author": "Other Dev", "text": "Same here, context reset loses all my rules.", "created_at": "2026-12-29T11:00:00Z", "url": "https://x.com/other/status/9002"}]),
        x3.url: x_payload(x3.title, [{"handle": "carol", "author": "Carol", "text": "Truncation silently drops files for me too.", "created_at": "2026-12-30T08:00:00Z", "url": "https://x.com/carol/status/9008"}]),
        x5.url: x_payload(x5.title, []),
        x6.url: x_payload(x6.title, []),
        x7.url: x_payload(x7.title, []),
        x9.url: x_payload(x9.title, [{"handle": "dev2", "author": "Dev Two", "text": "Context resets are the worst, wastes my whole morning.", "created_at": "2026-12-30T10:00:00Z", "url": "https://x.com/dev2/status/9012"}]),
        x10.url: x_payload(x10.title, []),
        x11.url: x_payload(x11.title, []),
    }
    # ---- Reddit
    rd1 = rd_cand("p100", "ClaudeAI", "Agent forgets rules after every reset — so frustrating", "2026-12-28T09:00:00Z", score=300, comments=45)
    rd2 = rd_cand("p101", "ClaudeAI", "Context window too small for my monorepo", "2026-12-29T09:00:00Z", score=120, comments=20)
    rd4 = rd_cand("p102", "ClaudeAI", "Honestly workflow works great for me now, solved my issues", "2026-12-27T09:00:00Z", score=5, comments=2)
    rd5 = rd_cand("p103", "ClaudeAI", "Approval prompts interrupt my workflow", "2026-12-30T09:00:00Z", score=35, comments=3)
    rd6 = rd_cand("p104", "ClaudeCode", "Codex CLI review loop stuck, frustrating workflow", "2026-12-30T10:00:00Z", score=50, comments=8)
    rd7 = rd_cand("p105", "ClaudeCode", "Claude Code keeps re-explaining context after reset", "2026-12-30T11:00:00Z", score=25, comments=6)
    rd8 = rd_cand("p106", "claude", "Approval prompts are broken and annoying", "2026-12-29T18:00:00Z", score=40, comments=4)
    w.rd_rows = {
        ("ClaudeCode", "workflow frustrating"): [rd6, rd7],
        ("ClaudeAI", "workflow frustrating"): [rd1, rd2, rd4, rd5],
        ("codex", "context"): [rd8],
    }
    def rd_post_obj(post, body):
        return {"title": post.title, "text": body, "text_source": "dom_selftext",
                "author": post.author, "score": post.metrics["score"],
                "comment_count": post.metrics["comments"], "created_at": post.published_at,
                "id": post.metrics["post_id"], "complete": True}
    w.rd_post = {
        rd1.url: rd_post_obj(rd1, "After every reset the agent forgets rules and I waste an hour re-explaining. Same workflow issue every day."),
        rd2.url: rd_post_obj(rd2, "Context window too small for my monorepo; it truncates files and misses errors."),
        rd4.url: rd_post_obj(rd4, "Switched model and it works great now, solved my issues."),
        rd5.url: rd_post_obj(rd5, "Approval prompts interrupt my workflow every time I edit a file."),
        rd6.url: rd_post_obj(rd6, "Codex CLI review loop gets stuck and frustrating."),
        rd7.url: rd_post_obj(rd7, "Claude Code keeps re-explaining context after reset, wastes tokens."),
        rd8.url: rd_post_obj(rd8, "Approval prompts are broken and annoying."),
    }
    def rc(cid, author, created, content):
        return {"comment_id": cid, "author": author, "created_at": created, "content": content,
                "score": 3, "depth": 0, "parent_id": "",
                "permalink": f"/r/ClaudeAI/comments/p100/comment/{cid}/", "sub_comments": []}
    w.rd_comments = {
        rd1.url: _reddit_comments([
            rc("rc1", "AutoModerator", "2026-12-28T09:01:00Z", "Thank you for your submission, please check the wiki."),
            rc("rc2", "u2", "2026-12-29T09:00:00Z", "Same issue: after reset my rules vanish and I waste an hour every day."),
            rc("rc3", "u3", "2026-12-30T09:00:00Z", "Context window fills and rules get dropped."),
        ], declared=45),
        rd2.url: _reddit_comments([rc("rc4", "u4", "2026-12-30T09:00:00Z", "Same here, context window too small for large repos.")], declared=20),
        rd4.url: _reddit_comments([rc("rc5", "u5", "2026-12-28T09:00:00Z", "Works great for me too, no issues now.")], declared=2),
        rd5.url: _reddit_comments([rc("rc6", "u6", "2026-12-30T10:00:00Z", "Approval prompts really slow things down.")], declared=3),
        rd6.url: _reddit_comments([rc("rc7", "u7", "2026-12-30T12:00:00Z", "Review loop stuck for me too.")], declared=8),
        rd7.url: _reddit_comments([rc("rc8", "u8", "2026-12-30T13:00:00Z", "After reset it re-explains context and burns tokens.")], declared=6),
        rd8.url: _reddit_comments([rc("rc9", "u9", "2026-12-30T12:00:00Z", "Approval prompts are annoying and broken.")], declared=4),
    }
    return w


def _write_synthesis(run_dir, evidence, *, include_invalid=True):
    items = {item["evidence_id"]: item for item in evidence["items"]}
    def find_quote(eid, needle):
        item = items[eid]
        hay = [("body", item.get("body") or "")] + [("comment", c.get("content") or "") for c in item.get("comments") or []]
        for _kind, text in hay:
            idx = text.find(needle)
            if idx >= 0:
                return text[idx:idx + len(needle)]
        raise AssertionError(f"needle not found for {eid}: {needle}")
    synthesis = {"schema": "air.research.synthesis.v2", "pain_points": [], "unclustered": [],
                 "method_notes": "离线夹具验收", "coverage_gaps": "无"}
    p1 = {"name": "规则与上下文在会话重置后丢失", "blocked_at": "会话重置/新开会话", "impact": "开发者重复粘贴规则，浪费上下文与时间",
          "evidence": [], "counterexamples": [], "limitations": "多为自述体验，缺少统一量化指标。"}
    for eid, needle in [("gh:anthropics/claude-code#101", "After a context reset the agent forgets my project rules"),
                        ("x:9001", "the agent forgets rules after every reset"),
                        ("rd:p100", "after reset my rules vanish"),
                        ("x:9009", "claude code context resets every chat"),
                        ("rd:p105", "keeps re-explaining context after reset"),
                        ("x:9011", "Context resets wipe my rules")]:
        if eid in items:
            p1["evidence"].append({"evidence_id": eid, "quote": find_quote(eid, needle)})
    p1["counterexamples"].append({"evidence_id": "x:9005", "quote": find_quote("x:9005", "works great for my workflow")})
    synthesis["pain_points"].append(p1)
    p2 = {"name": "测试失败后死循环/无限重试", "blocked_at": "测试失败后的重试", "impact": "无人值守时持续烧 token",
          "evidence": [], "counterexamples": [], "limitations": "样本较少。"}
    for eid, needle in [("gh:openai/codex#202", "when tests fail the agent loops forever and burns tokens"),
                        ("x:9007", "Agent loops forever after tests fail")]:
        if eid in items:
            p2["evidence"].append({"evidence_id": eid, "quote": find_quote(eid, needle)})
    synthesis["pain_points"].append(p2)
    p3 = {"name": "上下文窗口不足导致截断", "blocked_at": "长文件/大仓库阅读", "impact": "遗漏错误、重复解释",
          "evidence": [], "counterexamples": [], "limitations": "不同工具窗口大小不同。"}
    for eid, needle in [("gh:google-gemini/gemini-cli#304", "The context window is too small for my repo"),
                        ("x:9003", "Context window too small for big repos"),
                        ("rd:p101", "Context window too small for my monorepo")]:
        if eid in items:
            p3["evidence"].append({"evidence_id": eid, "quote": find_quote(eid, needle)})
    synthesis["pain_points"].append(p3)
    # Single-platform single-thread clue (must be listed separately, not in main ranking)
    if "x:9010" in items:
        synthesis["pain_points"].append({"name": "审批提示打断工作流", "blocked_at": "编辑审批", "impact": "频繁中断",
            "evidence": [{"evidence_id": "x:9010", "quote": find_quote("x:9010", "approval prompts are annoying")}],
            "counterexamples": [], "limitations": "仅单一线索"})
    elif "rd:p103" in items:
        synthesis["pain_points"].append({"name": "审批提示打断工作流", "blocked_at": "编辑审批", "impact": "频繁中断",
            "evidence": [{"evidence_id": "rd:p103", "quote": find_quote("rd:p103", "Approval prompts interrupt my workflow")}],
            "counterexamples": [], "limitations": "仅单一线索"})
    if include_invalid:
        # Deliberately invalid entries to prove they are rejected, not counted
        synthesis["pain_points"].append({"name": "伪造证据的痛点", "evidence": [
            {"evidence_id": "gh:fake/repo#999", "quote": "invented quote"},
            {"evidence_id": "x:9001", "quote": "not in the source text at all"},
            {"evidence_id": "x:9001", "quote": ""}]})
    return synthesis


def test_full_offline_end_to_end_prepare_then_validate(tmp_path, install_world, monkeypatch):
    world = install_world(build_full_world())
    run_dir = tmp_path / "acceptance"
    result = run_research(QUERY, sources=["github", "x", "reddit"], days=7, depth="deep",
                          output_dir=str(run_dir), run_id="research-fixture", now=NOW)
    assert result["status"] == "needs_host_synthesis"
    for name in ("manifest.json", "plan.json", "evidence.json", "coverage.json", "budget.json",
                 "synthesis_request.json", "reproduce.md", "rounds/round_1.json", "rounds/round_2.json"):
        assert (run_dir / name).is_file(), name
    plan = json.loads((run_dir / "plan.json").read_text())
    evidence = json.loads((run_dir / "evidence.json").read_text())
    coverage = json.loads((run_dir / "coverage.json").read_text())
    budget = json.loads((run_dir / "budget.json").read_text())
    round1 = json.loads((run_dir / "rounds" / "round_1.json").read_text())
    round2 = json.loads((run_dir / "rounds" / "round_2.json").read_text())

    # Repo verification gaps: Cursor has no public issue tracker; Copilot unverified.
    gaps = {g["product"]: g["gap"] for g in plan["product_gaps"]}
    assert gaps["Cursor"] == "no_public_issue_tracker" and gaps["GitHub Copilot"] == "repo_unverified"
    # Round 2 actually executed a different query triggered by round-1 evidence.
    executed = [q for q in round2["queries"] if q["executed"] and q["trigger_evidence_ids"]]
    assert executed, round2
    r1_queries = {(q["platform"], q["query"]) for q in round1["queries"]}
    for q in executed:
        assert (q["platform"], q["query"]) not in r1_queries
        assert q["trigger"] and q["query_change"]
    # Every platform contributed in-window deep-read discussions and comments.
    for platform in ("github", "x", "reddit"):
        assert coverage["platforms"][platform]["deep_read_in_window"] >= 1, platform
        assert coverage["platforms"][platform]["comments_ok"] >= 1, platform
    ids = {it["evidence_id"] for it in evidence["items"]}
    # old post with in-window human reply counts; edited-only/bot-only old post does not
    assert "gh:openai/codex#202" in ids and "gh:google-gemini/gemini-cli#303" not in ids
    # bot-authored digest issue and reply-only unverified X root never count
    assert all("acme/radar" not in i for i in ids)
    assert evidence["uncertain"] and any(u["evidence_id"] == "x:9004" for u in evidence["uncertain"])
    assert evidence["undated"] and any(u["evidence_id"] == "gh:openai/codex#206" for u in evidence["undated"])
    item_202 = next(it for it in evidence["items"] if it["evidence_id"] == "gh:openai/codex#202")
    assert item_202["basis"] == "new_reply" and item_202["cited_comments"][0]["comment_id"] == "g3"
    assert item_202["cited_comments"][0]["comment_id"] != "g1"  # old comment not cited
    # cross-round duplicate recorded, not double-counted
    assert any(q.get("duplicates_across_rounds", 0) >= 1 for q in round2["queries"])
    # budget ledger bounded
    assert budget["used_total"] <= budget["limits"]["max_total_requests"] == 80
    assert budget["ledger"] and budget["remaining_total"] >= 0

    # Host synthesis → validate + render.
    synthesis = _write_synthesis(run_dir, evidence, include_invalid=False)
    (run_dir / "synthesis.json").write_text(json.dumps(synthesis, ensure_ascii=False), encoding="utf-8")
    review = make_review(synthesis, evidence, verdicts={(0, "x:9005"): "counterexample"})
    (run_dir / "claim_review.json").write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")
    final = run_research(resume=str(run_dir), synthesis_path=str(run_dir / "synthesis.json"),
                         claim_review_path=str(run_dir / "claim_review.json"))
    assert final["status"] == "完整通过", final
    assert Path(final["report_path"]).is_file()
    ranking = json.loads((run_dir / "ranking.json").read_text())
    verification = json.loads((run_dir / "verification.json").read_text())
    assert [p["name"] for p in ranking["ranking"]]
    names = [p["name"] for p in ranking["ranking"]]
    assert "伪造证据的痛点" not in names
    assert "审批提示打断工作流" in [c["name"] for c in ranking["single_clues"]]
    top = ranking["ranking"][0]
    assert top["name"] == "规则与上下文在会话重置后丢失"
    assert top["independent_discussions"] >= 4 and set(top["platforms"]) == {"github", "x", "reddit"}
    assert top["multi_source"] is True
    assert top["counterexamples"] and top["counterexamples"][0]["verdict"] == "counterexample"
    assert verification["acceptance"]["status"] == "完整通过"
    assert verification["links_checked"]["total"] == len(evidence["items"])
    assert verification["rows"] and all(row.get("status") for row in verification["rows"])
    report = Path(final["report_path"]).read_text(encoding="utf-8")
    assert "验收状态：完整通过" in report and "本次样本中" in report
    assert "规则与上下文在会话重置后丢失" in report and "https://github.com/anthropics/claude-code/issues/101" in report
    assert "gh:fake/repo#999" not in report.split("## 九、证据索引")[1]
    # 报告开头是一屏摘要，排名与 ranking.json 同源同序，并给出原文入口。
    assert report.index("## 一屏摘要") < report.index("## 一、本次样本中讨论最集中的工作流痛点") < report.index("### 1. ")
    summary = report.split("## 一屏摘要", 1)[1].split("## 一、本次样本中讨论最集中的工作流痛点", 1)[0]
    for point in ranking["ranking"]:
        assert f"{point['rank']}. {point['name']}：{point['independent_discussions']} 个独立讨论串" in summary
    assert top["evidence"][0]["url"] in summary and "原文入口" in summary
    assert "只代表本次样本" in summary and "本次已深读且入窗" in summary

    # CLI --validate --json emits parseable JSON on stdout (no network needed).
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run([sys.executable, "-B", "-m", "air", "research", "--validate", str(run_dir), "--json"],
                          cwd=str(repo_root), capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["status"] == "完整通过" and payload["report_path"].endswith("report.md")
    # Progress messages never pollute stdout.
    assert "[research]" not in proc.stdout


def test_partial_sources_failure_delivers_partial_brief(tmp_path, install_world):
    world = build_full_world()
    world.x_fail = FixtureError("PLATFORM_BLOCKED", "http_403_blocked")
    world.rd_fail = FixtureError("NEED_CONFIG", "bridge_not_configured")
    install_world(world)
    run_dir = tmp_path / "partial"
    result = run_research(QUERY, sources=["github", "x", "reddit"], days=7, depth="deep",
                          output_dir=str(run_dir), run_id="research-partial", now=NOW)
    assert result["status"] == "needs_host_synthesis"
    coverage = json.loads((run_dir / "coverage.json").read_text())
    assert coverage["platforms"]["github"]["deep_read_in_window"] >= 1
    assert coverage["platforms"]["x"]["failure"] and coverage["platforms"]["reddit"]["failure"]
    evidence = json.loads((run_dir / "evidence.json").read_text())
    synthesis = {"schema": "air.research.synthesis.v2", "pain_points": [
        {"claim_id": "c1", "name": "规则与上下文在长任务中丢失或被截断", "blocked_at": "会话重置/大仓库阅读", "impact": "信息丢失与重复解释",
         "evidence": [
             {"evidence_id": "gh:anthropics/claude-code#101",
              "quote": "After a context reset the agent forgets my project rules"},
             {"evidence_id": "gh:google-gemini/gemini-cli#304",
              "quote": "The context window is too small for my repo and the agent truncates files and misses errors."}]}],
        "method_notes": "部分来源失败", "coverage_gaps": "x/reddit 不可用"}
    (run_dir / "synthesis.json").write_text(json.dumps(synthesis, ensure_ascii=False), encoding="utf-8")
    (run_dir / "claim_review.json").write_text(
        json.dumps(make_review(synthesis, evidence), ensure_ascii=False), encoding="utf-8")
    final = run_research(validate=str(run_dir))
    assert final["status"] == "部分通过", final
    assert any("x" in gap for gap in final["gaps"]) and any("reddit" in gap for gap in final["gaps"])
    report = Path(final["report_path"]).read_text()
    assert "验收状态：部分通过" in report and "验收缺口" in report
    ranking = json.loads((run_dir / "ranking.json").read_text())
    assert ranking["ranking"] and ranking["ranking"][0]["name"] == "规则与上下文在长任务中丢失或被截断"
    assert ranking["ranking"][0]["independent_discussions"] == 2
    assert ranking["ranking"][0]["single_source"] is True
    answer = (run_dir / "answer.md").read_text()
    assert "范围与缺口：" in answer
    assert "{'platform'" not in answer


def test_prepare_review_then_claim_review_completes(tmp_path, install_world):
    install_world(build_full_world())
    run_dir = tmp_path / "reviewflow"
    first = run_research(QUERY, sources=["github", "x", "reddit"], days=7, depth="deep",
                         output_dir=str(run_dir), run_id="research-reviewflow", now=NOW)
    assert first["status"] == "needs_host_synthesis"
    evidence = json.loads((run_dir / "evidence.json").read_text())
    synthesis = _write_synthesis(run_dir, evidence, include_invalid=False)
    (run_dir / "synthesis.json").write_text(json.dumps(synthesis, ensure_ascii=False), encoding="utf-8")

    pending = run_research(resume=str(run_dir), synthesis_path=str(run_dir / "synthesis.json"))
    assert pending["status"] == "待复核" and pending["pending_review"] is True
    assert pending["ranking"] == [] and pending["single_clues"] == []
    request_path = run_dir / "claim_review_request.json"
    assert request_path.is_file()
    request = json.loads(request_path.read_text())
    assert request["schema"] == "air.research.claim_review_request.v2"
    for claim in request["claims"]:
        for candidate in claim["candidates"]:
            assert "verdict" not in candidate and "note" not in candidate
            assert "context" in candidate
    report = (run_dir / "report.md").read_text()
    assert "验收状态：待复核" in report and "待复核提示" in report

    review = make_review(synthesis, evidence, verdicts={(0, "x:9005"): "counterexample"})
    (run_dir / "claim_review.json").write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")
    final = run_research(resume=str(run_dir), claim_review_path=str(run_dir / "claim_review.json"))
    assert final["status"] == "完整通过", final
    verification = json.loads((run_dir / "verification.json").read_text())
    assert verification["semantic_judgment_source"].startswith("reviewer")
    assert verification["acceptance"]["pending_review"] is False


def test_all_sources_failure_is_explicit_failure_not_empty_success(tmp_path, install_world):
    world = build_full_world()
    world.gh_fail = FixtureError("RATE_LIMITED", "github_rate_limited")
    world.x_fail = FixtureError("PLATFORM_BLOCKED", "http_403_blocked")
    world.rd_fail = FixtureError("UPSTREAM_BROKEN", "http_500")
    install_world(world)
    run_dir = tmp_path / "failed"
    result = run_research(QUERY, sources=["github", "x", "reddit"], days=7, depth="standard",
                          output_dir=str(run_dir), run_id="research-failed", now=NOW)
    assert result["status"] == "failed"
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["status"] == "failed"
    assert manifest["counts"]["verified_deep_read_items"] == 0
    assert manifest["errors"]
    assert not (run_dir / "report.md").exists()
    # CLI exits non-zero on retrieval failure.
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run([sys.executable, "-B", "-m", "air", "research", "--validate", str(run_dir), "--json"],
                          cwd=str(repo_root), capture_output=True, text=True, timeout=30)
    assert proc.returncode != 0  # no synthesis exists -> explicit error


def test_budget_exhaustion_stops_queries_and_deep_reads(tmp_path, install_world):
    world = install_world(build_full_world())
    run_dir = tmp_path / "budget"
    result = run_research(QUERY, sources=["github", "x", "reddit"], days=7, depth="deep",
                          output_dir=str(run_dir), run_id="research-budget", now=NOW,
                          limits={"max_total_requests": 9})
    budget = json.loads((run_dir / "budget.json").read_text())
    assert budget["used_total"] <= 9 and budget["remaining_total"] == 0
    assert len(budget["ledger"]) == budget["used_total"] <= 9
    assert budget["stopped_reason"]
    round1 = json.loads((run_dir / "rounds" / "round_1.json").read_text())
    assert any(q["status"] == "budget_skipped" for q in round1["queries"])
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["budget"]["remaining_total"] == 0
    assert result["status"] in ("failed", "needs_host_synthesis")
    assert not result.get("report_path")


def test_resume_uses_cache_without_new_requests(tmp_path, install_world):
    world = install_world(build_full_world())
    run_dir = tmp_path / "resume"
    first = run_research(QUERY, sources=["github", "x", "reddit"], days=7, depth="standard",
                         output_dir=str(run_dir), run_id="research-resume", now=NOW)
    assert first["status"] == "needs_host_synthesis"
    calls_after_first = len(world.calls)
    used_first = json.loads((run_dir / "budget.json").read_text())["used_total"]
    second = run_research(resume=str(run_dir))
    assert second["status"] == "needs_host_synthesis"
    assert len(world.calls) == calls_after_first  # everything came from cache
    used_second = json.loads((run_dir / "budget.json").read_text())["used_total"]
    assert used_second == used_first


def test_usage_and_expand_cli_record_host_payload_and_on_demand_source(tmp_path, install_world):
    install_world(build_full_world())
    run_dir = tmp_path / "usageflow"
    out = run_research(QUERY, sources=["github", "x", "reddit"], days=7, depth="deep",
                       output_dir=str(run_dir), run_id="research-usageflow", now=NOW)
    assert out["status"] == "needs_host_synthesis"
    usage = json.loads((run_dir / "usage.json").read_text())
    assert usage["host_payload"]["synthesis_request.json"]["chars"] > 0
    assert usage["model_usage"]["observed"] is False
    assert usage["retrieval"]["requests_total"] >= 1 and usage["retrieval"]["by_platform"]["github"] >= 1
    assert usage["stages"]["retrieve"]["elapsed_s"] >= 0

    # CLI --usage reads and refreshes the same measurement.
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run([sys.executable, "-B", "-m", "air", "research", "--usage", str(run_dir), "--json"],
                          cwd=str(repo_root), capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["host_input_chars"] == usage["host_input_chars"]

    # CLI --expand returns the full stored source (not just the ±180 context).
    evidence = json.loads((run_dir / "evidence.json").read_text())
    first = next(it for it in evidence["items"] if it.get("deep_read"))
    proc = subprocess.run([sys.executable, "-B", "-m", "air", "research", "--expand", str(run_dir),
                           "--evidence", first["evidence_id"], "--json"],
                          cwd=str(repo_root), capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    expanded = json.loads(proc.stdout)
    assert expanded["evidence_id"] == first["evidence_id"]
    assert expanded["source"]["body"]
    lines = [ln for ln in (run_dir / "expansions.jsonl").read_text().splitlines() if ln.strip()]
    assert len(lines) == 1 and json.loads(lines[0])["evidence_id"] == first["evidence_id"]
    assert json.loads((run_dir / "usage.json").read_text())["retrieval"]["expansions"] == 1


def test_a2_synthesis_request_points_to_digest_and_answer_matches_report(tmp_path, install_world):
    install_world(build_full_world())
    run_dir = tmp_path / "answerflow"
    first = run_research(QUERY, sources=["github", "x", "reddit"], days=7, depth="deep",
                         output_dir=str(run_dir), run_id="research-answerflow", now=NOW)
    assert first["status"] == "needs_host_synthesis"
    evidence = json.loads((run_dir / "evidence.json").read_text())
    request = json.loads((run_dir / "synthesis_request.json").read_text())
    digest = json.loads((run_dir / "digest.json").read_text())
    assert digest["schema"] == "air.research.digest.v1"
    assert all("digest" in entry for entry in request["evidence"])
    assert all(entry["digest"]["mode"] in ("inline", "chunk_files") for entry in request["evidence"])
    assert digest["totals"]["items"] == len(evidence["items"])
    synthesis = _write_synthesis(run_dir, evidence, include_invalid=False)
    (run_dir / "synthesis.json").write_text(json.dumps(synthesis, ensure_ascii=False), encoding="utf-8")
    pending = run_research(resume=str(run_dir), synthesis_path=str(run_dir / "synthesis.json"))
    pending_answer = (run_dir / "answer.md").read_text()
    assert pending["status"] == "待复核" and "还没完成" in pending_answer
    assert "详见调研报告" in pending_answer

    review = make_review(synthesis, evidence, verdicts={(0, "x:9005"): "counterexample"})
    (run_dir / "claim_review.json").write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")
    final = run_research(resume=str(run_dir), claim_review_path=str(run_dir / "claim_review.json"))
    assert final["status"] == "完整通过"
    answer = (run_dir / "answer.md").read_text()
    ranking = json.loads((run_dir / "ranking.json").read_text())
    assert ranking["ranking"][0]["name"] in answer
    assert str(ranking["ranking"][0]["independent_discussions"]) in answer
    assert "详见调研报告" in answer and "完整通过" in answer
    assert answer.strip() == final["answer"].strip()

    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run([sys.executable, "-B", "-m", "air", "research", "--answer", str(run_dir), "--json"],
                          cwd=str(repo_root), capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["answer"].strip() == answer.strip()
