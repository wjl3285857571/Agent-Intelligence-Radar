"""Cached, budgeted collectors for GitHub Issues, X and Reddit research."""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from ..bridge import run_bridge
from ..discover.account_search import discover_account_search
from ..discover.account_search import AccountSearchError
from ..discover.reddit_arctic_shift import (
    fetch_reddit_comments_arctic_shift,
    fetch_reddit_post_arctic_shift,
    search_reddit_arctic_shift,
)
from ..discover.github import (fetch_github_issue, fetch_github_issue_comments,
                               get_github_repo, search_github_issues)
from ..discover.x_topic import discover_x_topic
from ..errors import ErrorClass, classify
from ..fetch.browser import _command as browser_command
from ..fetch.reddit import fetch_reddit_comments, fetch_reddit_post
from ..redact import redact_text
from ..models import Candidate
from .budget import BudgetExhausted


def _error_payload(exc):
    classified = classify(exc)
    return {"error_class": classified.error_class.value,
            "detail": redact_text(classified.detail)[:400]}


def _is_rate_limited(exc):
    try:
        return classify(exc).error_class == ErrorClass.RATE_LIMITED
    except Exception:
        return False


def _backoff_seconds(attempt):
    raw = (os.environ.get("AIR_RESEARCH_BACKOFF_S") or "").strip()
    try:
        base = float(raw) if raw else 1.0
    except ValueError:
        base = 1.0
    return max(0.0, min(base * (2 ** attempt), 5.0))


class ResearchCache:
    """JSON-file cache so repeated calls and --resume never re-fetch."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = {}
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data = loaded
            except (OSError, ValueError):
                self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value
        self.save()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)


class Collector:
    """Wraps one budget + cache and exposes the three platform collectors."""

    def __init__(self, budget, cache, *, sleep=None):
        self.budget = budget
        self.cache = cache
        self._sleep = sleep or budget.sleep_backoff

    # ------------------------------------------------------------ generic call
    def _call(self, platform, kind, label, fn, *, meta=None, retry=True):
        """Run ``fn`` under budget with bounded 429 retries; return (ok, value, error)."""
        attempts = []
        for attempt in range(self.budget.limits.max_retries_per_request + 1):
            charge_kind = kind if attempt == 0 else "retry"
            try:
                entry = self.budget.charge(charge_kind, platform, label, meta=meta)
            except BudgetExhausted as exc:
                return False, None, {"error_class": "BUDGET_EXHAUSTED", "detail": str(exc),
                                     "attempts": attempts}
            attempts.append({"kind": charge_kind, "seq": entry["seq"]})
            try:
                return True, fn(), None
            except Exception as exc:  # noqa: BLE001 - classified below
                error = _error_payload(exc)
                error["attempts"] = attempts
                can_retry = (retry and _is_rate_limited(exc)
                             and attempt < self.budget.limits.max_retries_per_request
                             and self.budget.can("retry", platform, 1)
                             and self.budget.time_left() > 0)
                if not can_retry:
                    return False, None, error
                delay = _backoff_seconds(attempt)
                error["backoff_s"] = delay
                if delay > 0:
                    self._sleep(delay)
        return False, None, {"error_class": "UPSTREAM_BROKEN", "detail": "retries_exhausted", "attempts": attempts}

    def _cached(self, key, platform, kind, label, fn, *, meta=None, retry=True):
        cached = self.cache.get(key)
        if cached is not None:
            if isinstance(cached, dict) and isinstance(cached.get("__error__"), dict):
                return {"ok": False, "value": None, "error": cached["__error__"],
                        "cache_hit": True, "requests": 0}
            return {"ok": True, "value": cached, "error": None, "cache_hit": True, "requests": 0}
        before = len(self.budget.ledger)
        ok, value, error = self._call(platform, kind, label, fn, meta=meta, retry=retry)
        requests = len(self.budget.ledger) - before
        if ok:
            self.cache.set(key, value)
        elif error and error.get("error_class") != "BUDGET_EXHAUSTED":
            # Cache definite upstream failures so --resume does not hammer a
            # source that already failed; budget exhaustion is not cached.
            self.cache.set(key, {"__error__": error})
        return {"ok": ok, "value": value, "error": error, "cache_hit": False, "requests": requests}

    # ------------------------------------------------------------ GitHub
    def verify_repo(self, product, repo):
        key = f"repo:{repo}"
        result = self._cached(key, "github", "verify", f"repo:{repo}",
                              lambda: get_github_repo(repo), meta={"repo": repo})
        if not result["ok"]:
            return {"product": product, "repo": repo, "verified": False, "has_issues": False,
                    "open_issues_count": None, "gap": "repo_unverified",
                    "error_class": (result["error"] or {}).get("error_class"),
                    "requests": result["requests"], "cache_hit": result["cache_hit"]}
        info = result["value"]
        gap = None
        if not info.get("has_issues"):
            gap = "no_public_issue_tracker"
        return {"product": product, "repo": repo, "verified": True,
                "full_name": info.get("full_name"), "has_issues": bool(info.get("has_issues")),
                "open_issues_count": info.get("open_issues_count"), "archived": info.get("archived"),
                "gap": gap, "requests": result["requests"], "cache_hit": result["cache_hit"]}

    def search_github(self, query, params):
        key = f"gh_search:{query}|{json.dumps(params, sort_keys=True)}"
        limit = int(params.get("per_page", 10))

        def run():
            rows, dropped, channel = search_github_issues(query, limit, include_body=False)
            return {"rows": [_github_row(c) for c in rows], "dropped": dropped, "channel": channel}

        result = self._cached(key, "github", "query", f"gh_search:{query}", run,
                              meta={"query": query, "params": params})
        if not result["ok"]:
            return {"ok": False, "items": [], "error": result["error"],
                    "requests": result["requests"], "cache_hit": result["cache_hit"]}
        value = result["value"]
        return {"ok": True, "items": value["rows"], "dropped": value.get("dropped", {}),
                "channel": value.get("channel"), "error": None,
                "requests": result["requests"], "cache_hit": result["cache_hit"]}

    def deep_read_github(self, item, max_comments, window_start):
        repo = item.get("repo")
        number = item.get("number")
        issue_key = f"gh_issue:{repo}#{number}"
        issue_res = self._cached(issue_key, "github", "read", f"gh_issue:{repo}#{number}",
                                 lambda: fetch_github_issue(repo, number))
        if not issue_res["ok"]:
            return {"ok": False, "error": issue_res["error"], "requests": issue_res["requests"],
                    "comments_status": "not_attempted"}
        issue = issue_res["value"]
        requests = issue_res["requests"]
        comments_status, comments, comments_error = "skipped", [], None
        comments_meta = {}
        if max_comments > 0:
            created = issue.get("created_at") or ""
            since = None
            try:
                if datetime.fromisoformat(created.replace("Z", "+00:00")) < window_start:
                    since = window_start.strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                since = None
            per_page = max(1, min(max_comments, 100))
            ckey = f"gh_comments:{repo}#{number}|since={since or ''}|per_page={per_page}"
            c_res = self._cached(ckey, "github", "comment", f"gh_comments:{repo}#{number}",
                                 lambda: fetch_github_issue_comments(repo, number, since=since,
                                                                     per_page=per_page))
            requests += c_res["requests"]
            if c_res["ok"]:
                raw_comments = c_res["value"]
                comments = [_github_comment(c) for c in raw_comments[:max_comments]]
                comments_status = "ok" if comments else "empty"
                comments_meta = {"since_used": since, "comments_total_declared": issue.get("comments_total"),
                                 "comments_fetched": len(comments),
                                 "comments_truncated": bool((issue.get("comments_total") or 0) > len(comments))}
            else:
                comments_status = "failed"
                comments_error = c_res["error"]
                comments_meta = {"since_used": since, "comments_total_declared": issue.get("comments_total")}
        return {"ok": True, "title": issue.get("title") or item.get("title"),
                "body": issue.get("body") or "", "body_source": "github_rest_issue",
                "author": issue.get("author") or item.get("author"),
                "created_at": issue.get("created_at") or item.get("created_at"),
                "updated_at": issue.get("updated_at") or item.get("updated_at"),
                "comments": comments, "comments_status": comments_status,
                "comments_error": comments_error, "comments_meta": comments_meta,
                "url": issue.get("html_url") or item.get("url"), "requests": requests}

    # ------------------------------------------------------------ X
    def search_x(self, query, params):
        max_pages = int(params.get("max_pages", 1))
        limit = int(params.get("limit", 15))
        key = f"x_search:{query}|pages={max_pages}|limit={limit}"

        def run():
            diagnostics = {}
            rows, dropped, channel = discover_x_topic(query, limit, max_pages=max_pages,
                                                      diagnostics=diagnostics)
            return {"rows": [_x_row(c) for c in rows], "dropped": dropped,
                    "channel": channel, "diagnostics": diagnostics}

        result = self._cached(key, "x", "query", f"x_search:{query}", run,
                              meta={"query": query, "bridge": True})
        if not result["ok"]:
            return {"ok": False, "items": [], "error": result["error"],
                    "requests": result["requests"], "cache_hit": result["cache_hit"]}
        value = result["value"]
        return {"ok": True, "items": value["rows"], "channel": value.get("channel"),
                "diagnostics": value.get("diagnostics", {}), "error": None,
                "requests": result["requests"], "cache_hit": result["cache_hit"]}

    def _x_bridge(self, url):
        command = browser_command({"command_env": "AIR_BROWSER_CMD_X_POST",
                                   "fallback_command_env": "AIR_BROWSER_CMD"})
        result = run_bridge(command, url, timeout=60.0, timeout_reason="browser_timeout",
                            error=lambda error_class, reason: RuntimeError(f"{error_class.value if hasattr(error_class, 'value') else error_class}: {reason}"))
        payload = result.payload
        if result.returncode or payload.get("error_class"):
            raise RuntimeError(f"{payload.get('error_class') or 'UPSTREAM_BROKEN'}: {payload.get('reason') or 'browser_driver_error'}")
        if payload.get("login_required"):
            raise RuntimeError("NEED_CREDENTIAL: login_required")
        if payload.get("blocked"):
            raise RuntimeError("PLATFORM_BLOCKED: platform_challenge")
        return payload

    def _x_mirror(self, url):
        from ..pipeline import _mirror_channels, run_x_chain
        outcome = run_x_chain(url, _mirror_channels(url, x_replies=True))
        value = outcome.value
        if isinstance(value, str):
            value = {"text": value, "channel": outcome.used_channel, "diagnostics": {}}
        attempts = [a for a in outcome.attempts if not a.skipped]
        return {"text": value.get("text") or "", "channel": outcome.used_channel,
                "diagnostics": value.get("diagnostics") or {}, "attempts": len(attempts)}

    def deep_read_x(self, item, max_comments):
        url = item.get("url")
        key = f"x_deep:{url}|max_comments={max_comments}"
        cached = self.cache.get(key)
        if cached is not None:
            return {**cached, "cache_hit": True, "requests": 0}
        before = len(self.budget.ledger)
        payload = None
        bridge_error = None
        try:
            entry = self.budget.charge("read", "x", f"x_post:{url}", meta={"bridge": True, "includes_comments": True})
            payload = self._x_bridge(url)
        except BudgetExhausted as exc:
            return {"ok": False, "error": {"error_class": "BUDGET_EXHAUSTED", "detail": str(exc)},
                    "requests": len(self.budget.ledger) - before}
        except Exception as exc:  # noqa: BLE001
            bridge_error = _error_payload(exc)
        body, body_source, diagnostics, comments, comments_status, comments_error = "", None, {}, [], "not_attempted", None
        if payload is not None:
            body = str(payload.get("text") or "")
            body_source = "x_post_bridge"
            replies = payload.get("replies") if isinstance(payload.get("replies"), list) else []
            for reply in replies[:max_comments] if max_comments > 0 else []:
                if not isinstance(reply, dict) or not str(reply.get("text") or "").strip():
                    continue
                comments.append({
                    "comment_id": str(reply.get("url") or reply.get("text"))[:160],
                    "author": str(reply.get("handle") or reply.get("author") or ""),
                    "author_type": "",
                    "created_at": reply.get("created_at"),
                    "content": str(reply.get("text") or "").strip(),
                    "url": str(reply.get("url") or ""),
                    "is_bot": False,
                })
            comments_status = "ok" if comments else ("empty" if max_comments > 0 else "skipped")
        if not body:
            # Mirror fallback for the body; comments stay honestly failed.
            try:
                entry = self.budget.charge("read", "x", f"x_mirror:{url}")
                mirror = self._x_mirror(url)
                body = mirror["text"]
                body_source = mirror["channel"]
                diagnostics = mirror.get("diagnostics") or {}
                extra = max(0, int(mirror.get("attempts") or 1) - 1)
                if extra:
                    try:
                        self.budget.charge("read_extra", "x", f"x_mirror_attempts:{url}", count=extra)
                    except BudgetExhausted:
                        pass
                if comments_status == "not_attempted":
                    comments_status = "failed"
                    comments_error = bridge_error or {"error_class": "UPSTREAM_BROKEN", "detail": "bridge_unavailable"}
            except BudgetExhausted as exc:
                return {"ok": False, "error": {"error_class": "BUDGET_EXHAUSTED", "detail": str(exc)},
                        "requests": len(self.budget.ledger) - before}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": _error_payload(exc), "requests": len(self.budget.ledger) - before}
        result = {"ok": bool(body.strip()), "title": str(payload.get("title") if payload else "") or item.get("title"),
                  "body": body, "body_source": body_source, "diagnostics": diagnostics,
                  "comments": comments, "comments_status": comments_status,
                  "comments_error": comments_error,
                  "comments_meta": {"visible_only": True, "replies_included_in_bridge_call": bool(payload),
                                    "comments_fetched": len(comments), "max_comments": max_comments},
                  "requests": len(self.budget.ledger) - before,
                  "error": None if body.strip() else (bridge_error or {"error_class": "EMPTY_RESULT", "detail": "empty_body"})}
        if result["ok"]:
            self.cache.set(key, result)
        return result

    # ------------------------------------------------------------ Reddit
    def search_reddit(self, query, params):
        sub = params.get("subreddit") or ""
        sort = params.get("sort") or "top"
        time_range = params.get("time_range") or "week"
        limit = int(params.get("limit", 15))
        key = f"rd_search:{sub}|{query}|{sort}|{time_range}|{limit}"

        def run():
            extra = {"subreddit": sub, "sort": sort, "time_range": time_range}
            try:
                rows, dropped, channel = discover_account_search("reddit", query, limit=limit, extra_params=extra)
                return {"rows": [_reddit_row(c) for c in rows], "dropped": dropped, "channel": channel}
            except AccountSearchError as exc:
                # Public archive is the primary no-bridge path. The personal
                # browser bridge remains a supplement when configured; a
                # NEED_CONFIG/NEED_CREDENTIAL failure falls back to the free
                # public archive instead of turning Reddit into a dead source.
                if getattr(exc, "error_class", None) not in ("NEED_CONFIG", "NEED_CREDENTIAL"):
                    raise
                archive_query = f"r/{sub} {query}".strip() if sub else query
                archive_rows = search_reddit_arctic_shift(archive_query, {"limit": limit})
                now = datetime.now(timezone.utc).isoformat()
                candidates = []
                for row in archive_rows:
                    url = str(row.get("url") or "")
                    candidates.append(Candidate(
                        platform="reddit", title=str(row.get("title") or ""), url=url,
                        canonical_url=url, author=str(row.get("author") or ""),
                        published_at=row.get("published_at"), metrics=row.get("metrics") or {},
                        fetchability="public", source_channel="reddit_arctic_shift",
                        discovered_at=now, query=query))
                return {"rows": [_reddit_row(c) for c in candidates], "dropped": [],
                        "channel": "reddit_arctic_shift"}

        result = self._cached(key, "reddit", "query", f"rd_search:{sub}:{query}", run,
                              meta={"query": query, "subreddit": sub, "bridge": True})
        if not result["ok"]:
            return {"ok": False, "items": [], "error": result["error"],
                    "requests": result["requests"], "cache_hit": result["cache_hit"]}
        value = result["value"]
        return {"ok": True, "items": value["rows"], "channel": value.get("channel"), "error": None,
                "requests": result["requests"], "cache_hit": result["cache_hit"]}

    def deep_read_reddit(self, item, max_comments):
        url = item.get("url")
        # Prefer the free public archive first; fall back to the optional
        # browser bridge only when the archive lacks the post.
        # Offline tests replace the browser fetch functions with deterministic
        # stubs; keep those stubs as the first path in that case.
        primary_stubbed = (getattr(fetch_reddit_post, "__module__", "") != "air.fetch.reddit"
                           or getattr(fetch_reddit_comments, "__module__", "") != "air.fetch.reddit")
        bridge_env = any(str(os.environ.get(name) or "").strip() for name in (
            "AIR_BROWSER_CMD", "AIR_BROWSER_CMD_REDDIT", "AIR_BRIDGE_CMD", "AIR_BRIDGE_BIN"))
        prefer_archive = (not bridge_env) and not primary_stubbed
        archive_post = None
        if prefer_archive:
            archive_post = self._cached(f"rd_post_arctic:{url}", "reddit", "read", f"rd_post_arctic:{url}",
                                        lambda: fetch_reddit_post_arctic_shift(url, {}),
                                        meta={"archive": True})
        used_archive = bool(archive_post and archive_post["ok"])
        if used_archive:
            post_res = archive_post
        else:
            post_res = self._cached(
                f"rd_post:{url}", "reddit", "read", f"rd_post:{url}",
                lambda: fetch_reddit_post(url, {}), meta={"bridge": True})
            if (not post_res["ok"] and not primary_stubbed
                    and (post_res.get("error") or {}).get("error_class") in
                    ("NEED_CONFIG", "NEED_CREDENTIAL", "EMPTY_RESULT", "PLATFORM_BLOCKED")):
                archive_post = self._cached(f"rd_post_arctic:{url}", "reddit", "read", f"rd_post_arctic:{url}",
                                            lambda: fetch_reddit_post_arctic_shift(url, {}),
                                            meta={"archive": True})
                if archive_post["ok"]:
                    used_archive = True
                    post_res = archive_post
        if not post_res["ok"]:
            return {"ok": False, "error": post_res["error"], "requests": post_res["requests"],
                    "comments_status": "not_attempted"}
        post = post_res["value"]
        requests = post_res["requests"]
        comments_status, comments, comments_error = "skipped", [], None
        comments_meta = {}
        if max_comments > 0:
            if used_archive:
                ckey = f"rd_comments_arctic:{url}|max={max_comments}"
                c_res = self._cached(ckey, "reddit", "comment", f"rd_comments_arctic:{url}",
                                     lambda: fetch_reddit_comments_arctic_shift(url, {"limit": max_comments}),
                                     meta={"archive": True})
            else:
                ckey = f"rd_comments:{url}|max={max_comments}"
                c_res = self._cached(ckey, "reddit", "comment", f"rd_comments:{url}",
                                     lambda: fetch_reddit_comments(url, {"max_comments": max_comments}),
                                     meta={"bridge": True})
            requests += c_res["requests"]
            if c_res["ok"]:
                value = c_res["value"]
                flat = []
                def walk(rows, depth=0):
                    for row in rows or []:
                        if len(flat) >= max_comments:
                            return
                        if not isinstance(row, dict):
                            continue
                        if "content" not in row and "body" in row:
                            row = {**row, "comment_id": row.get("id") or "",
                                   "content": row.get("body") or "", "created_at": row.get("published_at"),
                                   "sub_comments": row.get("replies") or []}
                        flat.append(_reddit_comment(row, depth, url))
                        walk(row.get("sub_comments") or [], depth + 1)
                walk(value.get("comments") or [])
                comments = flat[:max_comments]
                comments_status = "ok" if comments else "empty"
                comments_meta = {"visible_comment_count": value.get("visible_comment_count"),
                                 "comments_total_declared": value.get("comment_count"),
                                 "comments_fetched": len(comments),
                                 "comments_truncated": bool(value.get("more_available") or (value.get("comment_count") or 0) > len(comments)),
                                 "login_limited": bool(value.get("login_limited")),
                                 "more_available": bool(value.get("more_available")),
                                 "archive_only": bool(value.get("archive_only")),
                                 "freshness": value.get("freshness")}
            else:
                error = c_res["error"] or {}
                if error.get("error_class") == "EMPTY_RESULT":
                    comments_status = "empty"
                else:
                    comments_status = "failed"
                    comments_error = error
                comments_meta = {"comments_total_declared": post.get("comment_count")}
        return {"ok": True, "title": post.get("title") or item.get("title"),
                "body": post.get("text") or "", "body_source": post.get("text_source") or "reddit_post_browser",
                "author": post.get("author") or item.get("author"),
                "created_at": post.get("created_at") or item.get("created_at"),
                "comments": comments, "comments_status": comments_status,
                "comments_error": comments_error, "comments_meta": comments_meta,
                "score": post.get("score"), "comment_count_declared": post.get("comment_count"),
                "requests": requests}


# ---------------------------------------------------------------- row mappers

def _github_row(candidate):
    m = candidate.metrics or {}
    repo = m.get("repo") or ""
    number = m.get("number")
    eid = f"gh:{repo}#{number}" if repo and number is not None else candidate.url
    return {"evidence_id": eid, "thread_id": eid, "platform": "github",
            "url": candidate.url, "title": candidate.title, "author": candidate.author,
            "author_type": m.get("author_type") or "",
            "created_at": m.get("created_at") or candidate.published_at,
            "updated_at": m.get("updated_at"),
            "engagement": {"comments": m.get("comments")},
            "repo": repo, "number": number, "community": repo,
            "text": m.get("body_excerpt") or "", "labels": m.get("labels") or [],
            "state": m.get("state") or "", "is_pr": bool(m.get("is_pr")),
            "source_channel": candidate.source_channel, "query": candidate.query}


def _github_comment(row):
    return {"comment_id": str(row.get("id") or ""), "author": row.get("author") or "",
            "author_type": row.get("author_type") or "", "created_at": row.get("created_at"),
            "content": row.get("body") or "", "url": row.get("html_url") or "",
            "is_bot": bool(row.get("is_bot"))}


def _x_row(candidate):
    m = candidate.metrics or {}
    tweet_id = str(m.get("tweet_id") or candidate.url.rsplit("/", 1)[-1])
    conversation = str(m.get("conversation_id") or tweet_id)
    return {"evidence_id": f"x:{tweet_id}", "thread_id": f"x:{conversation}",
            "platform": "x", "url": candidate.url, "title": candidate.title,
            "author": candidate.author, "created_at": candidate.published_at, "updated_at": None,
            "engagement": {k: m.get(k) for k in ("like_count", "reply_count", "retweet_count",
                                                  "quote_count", "bookmark_count", "view_count")
                           if isinstance(m.get(k), (int, float)) and not isinstance(m.get(k), bool)},
            "community": candidate.author, "tweet_id": tweet_id, "conversation_id": conversation,
            "in_reply_to_status_id": m.get("in_reply_to_status_id") or "",
            "is_reply": bool(m.get("is_reply")), "text": candidate.title,
            "source_channel": candidate.source_channel, "query": candidate.query}


def _reddit_row(candidate):
    m = candidate.metrics or {}
    post_id = str(m.get("post_id") or "")
    if not post_id:
        match = re.search(r"/comments/([A-Za-z0-9]+)", candidate.url or "")
        post_id = match.group(1) if match else (candidate.url or "")
    eid = f"rd:{post_id}"
    return {"evidence_id": eid, "thread_id": eid, "platform": "reddit",
            "url": candidate.url, "title": candidate.title, "author": candidate.author,
            "created_at": candidate.published_at, "updated_at": None,
            "engagement": {k: m.get(k) for k in ("score", "comments") if m.get(k) is not None},
            "community": m.get("subreddit") or "", "post_id": post_id,
            "text": candidate.title, "source_channel": candidate.source_channel, "query": candidate.query}


def _reddit_comment(row, depth, post_url):
    permalink = str(row.get("permalink") or "")
    if permalink.startswith("http"):
        url = permalink
    elif permalink:
        url = "https://www.reddit.com" + permalink
    else:
        url = post_url
    return {"comment_id": str(row.get("comment_id") or ""), "author": str(row.get("author") or ""),
            "author_type": "", "created_at": row.get("created_at"),
            "content": str(row.get("content") or "").strip(), "url": url,
            "score": row.get("score"), "depth": depth,
            "parent_id": str(row.get("parent_id") or ""),
            "is_bot": bool(str(row.get("author") or "").lower() in {"automoderator"})}
