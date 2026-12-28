"""Multi-source candidate merging, explainable quality ranking, and auto-pick fetching.

Two cohesive stages:
1. ``merge_and_rank(candidates, query)``:
   - Canonicalizes URLs across mirror/mobile variants, merges duplicates into one
     record while keeping the full ``sources`` channel list and the longest
     snippet/summary across sources.
   - Scores every merged candidate on five transparent signals (0..100 total):
     relevance (0..30), snippet/info density (0..20), freshness (0..20),
     source credibility + multi-source corroboration (0..20), and engagement (0..10).
   - Populates ``candidate.score`` and ``candidate.score_reasons`` (explainable).
2. ``pick_and_fetch(ranked_candidates, top=3, strategy="diversity", max_per_platform=2)``:
   - Automatically selects top-N candidates (default ``diversity``: at most 1–2
     per platform before relaxing, or pure ``score`` order) and hands each to
     AIR's fetch chain.
   - On fetch failure, automatically advances to the next candidate while
     preserving the failed item's snippet with ``excerpt_only=True`` (never
     silently discarded).
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlsplit

from .errors import classify
from .models import Candidate
from .quality import canonicalize_url

_FETCHABILITY_RANK = {"ok": 2, "partial": 1, "unknown": 0, "blocked": -1, "none": -2}

# Source channel credibility tiers (official/native API > native browser/guest > index leg).
_OFFICIAL_NATIVE_CHANNELS = {
    "zhihu_open_api",
    "zhihu_global_search",
    "github_rest",
    "hn_algolia",
    "hn_firebase_item",
    "arxiv_search",
    "arxiv_paper",
    "s2_search",
    "s2_paper",
    "bsky_search",
    "bsky_post",
    "bilibili_search",
    "v2ex_direct",
    "v2ex_proxy",
    "xiaoyuzhou_http",
    "ytdlp_search",
    "invidious_search",
    "reddit_arctic_shift",
    "reddit_post_arctic_shift",
    "tieba_search",
    "rss_http",
    "linkedin_jobs_http",
}
_INDEX_FALLBACK_CHANNELS = {
    "gdelt_doc",
    "google_news_rss",
    "keenable_search",
    "x_public_search",
}

_ENGAGEMENT_KEYS = (
    "likes", "like", "like_count", "vote_up_count", "votes", "points", "stars",
    "play", "view_count", "views", "comments", "comment_count", "reply_count",
    "reposts", "retweets", "favorites", "bookmarks",
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+|[\u4e00-\u9fff]+")


def _normalized_dedupe_key(url: str) -> str:
    """Normalize URL for cross-source deduplication (scheme/www/m/twitter→x agnostic)."""
    canon = canonicalize_url(url)
    parsed = urlsplit(canon)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    elif host.startswith("mobile."):
        host = host[7:]
    if host == "twitter.com":
        host = "x.com"
    if host == "m.weibo.cn":
        host = "weibo.com"
    if host == "static.tieba.baidu.com":
        host = "tieba.baidu.com"
    path = parsed.path.rstrip("/")
    query = parsed.query
    return f"{host}{path}" + (f"?{query}" if query else "")


def _extract_snippet(candidate: Candidate) -> str:
    metrics = candidate.metrics if isinstance(candidate.metrics, dict) else {}
    best = ""
    for key in ("snippet", "summary", "description", "content_preview", "excerpt"):
        val = metrics.get(key)
        if isinstance(val, str) and len(val.strip()) > len(best):
            best = val.strip()
    return best


def _source_credibility_tier(channel: str) -> tuple[float, str]:
    ch = (channel or "").strip().lower()
    if ch in _OFFICIAL_NATIVE_CHANNELS:
        return 17.0, "official/native"
    if ch in _INDEX_FALLBACK_CHANNELS:
        return 10.0, "index"
    return 14.0, "browser/guest"


def _query_tokens(query: str) -> list[str]:
    tokens: list[str] = []
    seen: set[str] = set()
    for chunk in _TOKEN_RE.findall(query or ""):
        if chunk[0].isascii():
            tok = chunk.lower()
            if len(tok) >= 2 and tok not in seen:
                seen.add(tok)
                tokens.append(tok)
        else:
            if len(chunk) == 1:
                if chunk not in seen:
                    seen.add(chunk)
                    tokens.append(chunk)
            else:
                for i in range(len(chunk) - 1):
                    bg = chunk[i:i + 2]
                    if bg not in seen:
                        seen.add(bg)
                        tokens.append(bg)
    return tokens


def _max_engagement(metrics: dict[str, Any] | None) -> float:
    if not isinstance(metrics, dict):
        return 0.0
    best = 0.0
    for key in _ENGAGEMENT_KEYS:
        val = metrics.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > best:
            best = float(val)
    return best


def merge_and_dedupe(candidates: list[Candidate]) -> tuple[list[Candidate], list[dict[str, Any]]]:
    """Merge cross-source duplicate candidates by normalized URL.

    Keeps one representative per URL, accumulates ``metrics['sources']`` (ordered
    unique source channels), retains the longest snippet across sources, and
    prefers higher-credibility native channels over index fallbacks.
    """
    merged: list[Candidate] = []
    by_key: dict[str, Candidate] = {}
    duplicates: list[dict[str, Any]] = []

    for cand in candidates:
        key = _normalized_dedupe_key(cand.canonical_url or cand.url)
        existing = by_key.get(key)
        cand_snippet = _extract_snippet(cand)

        if existing is None:
            metrics = dict(cand.metrics) if isinstance(cand.metrics, dict) else {}
            sources = list(metrics.get("sources") or [])
            if cand.source_channel and cand.source_channel not in sources:
                sources.append(cand.source_channel)
            metrics["sources"] = sources
            metrics["source_count"] = len(sources)
            if cand_snippet:
                metrics["snippet"] = cand_snippet
            cand.metrics = metrics
            by_key[key] = cand
            merged.append(cand)
            continue

        # Duplicate hit: merge metadata into existing representative.
        ex_metrics = dict(existing.metrics) if isinstance(existing.metrics, dict) else {}
        in_metrics = dict(cand.metrics) if isinstance(cand.metrics, dict) else {}

        sources = list(ex_metrics.get("sources") or [])
        for src in [existing.source_channel, cand.source_channel, *(in_metrics.get("sources") or [])]:
            if src and src not in sources:
                sources.append(src)
        ex_metrics["sources"] = sources
        ex_metrics["source_count"] = len(sources)

        ex_snippet = _extract_snippet(existing)
        if len(cand_snippet) > len(ex_snippet):
            ex_metrics["snippet"] = cand_snippet

        # Preserve engagement / numeric metrics if missing or higher.
        for k in _ENGAGEMENT_KEYS:
            in_val = in_metrics.get(k)
            ex_val = ex_metrics.get(k)
            if isinstance(in_val, (int, float)) and not isinstance(in_val, bool):
                if not isinstance(ex_val, (int, float)) or in_val > ex_val:
                    ex_metrics[k] = in_val

        # Fill missing author / published_at / longer title.
        if not existing.author and cand.author:
            existing.author = cand.author
        if not existing.published_at and cand.published_at:
            existing.published_at = cand.published_at
        if len((cand.title or "").strip()) > len((existing.title or "").strip()) and len(existing.title or "") < 12:
            existing.title = cand.title

        # Prefer higher-credibility channel as primary source_channel.
        ex_tier, _ = _source_credibility_tier(existing.source_channel)
        in_tier, _ = _source_credibility_tier(cand.source_channel)
        if in_tier > ex_tier:
            existing.source_channel = cand.source_channel
            if in_metrics.get("index_only") is not True:
                ex_metrics.pop("index_only", None)

        existing.metrics = ex_metrics
        duplicates.append({
            "platform": cand.platform,
            "url": cand.url,
            "canonical_url": cand.canonical_url or canonicalize_url(cand.url),
            "source_channel": cand.source_channel,
            "merged_into": existing.url,
            "sources_now": list(sources),
        })

    return merged, duplicates


def score_candidate(
    candidate: Candidate,
    query: str,
    *,
    now: datetime | None = None,
    weights: dict[str, int] | None = None,
) -> tuple[float, list[str]]:
    """Compute an explainable 0..100 quality score and human-readable reasons."""
    now_dt = now or datetime.now(timezone.utc)
    metrics = candidate.metrics if isinstance(candidate.metrics, dict) else {}
    reasons: list[str] = []

    def scaled(signal, raw, maximum):
        return raw if weights is None else round(raw * weights[signal] / maximum, 2)

    # 1. Relevance (0..30): title + snippet token match against query.
    tokens = _query_tokens(query)
    snippet = _extract_snippet(candidate)
    title_low = (candidate.title or "").lower()
    haystack = f"{title_low} {snippet.lower()}"
    if tokens:
        title_hits = sum(1 for t in tokens if t in title_low)
        all_hits = sum(1 for t in tokens if t in haystack)
        # Weight title hits higher than snippet-only hits.
        weighted = (title_hits * 1.0 + max(0, all_hits - title_hits) * 0.6) / len(tokens)
        rel_score = round(min(30.0, weighted * 30.0), 2)
        rel_score = scaled("relevance", rel_score, 30)
        reasons.append(f"relevance:+{rel_score:.1f} (title {title_hits}/{len(tokens)}, total {all_hits}/{len(tokens)})")
    else:
        rel_score = scaled("relevance", 15.0, 30)
        reasons.append(f"relevance:+{rel_score:.1f} (no query tokens)")

    # 2. Snippet / information density (0..20).
    info_len = len(snippet)
    if info_len >= 300:
        snip_score = 20.0
    elif info_len >= 120:
        snip_score = 15.0
    elif info_len >= 40:
        snip_score = 10.0
    elif info_len > 0:
        snip_score = 6.0
    else:
        snip_score = 3.0 if len((candidate.title or "").strip()) >= 15 else 1.0
    snip_score = scaled("snippet", snip_score, 20)
    reasons.append(f"snippet:+{snip_score:.1f} ({info_len} chars)")

    # 3. Freshness (0..20).
    fresh_score = 5.0
    fresh_label = "unknown"
    if candidate.published_at:
        try:
            pub_dt = datetime.fromisoformat(str(candidate.published_at).replace("Z", "+00:00"))
            if pub_dt.tzinfo is None:
                pub_dt = pub_dt.replace(tzinfo=timezone.utc)
            age_days = max(0.0, (now_dt - pub_dt).total_seconds() / 86400.0)
            if age_days <= 3:
                fresh_score = 20.0
            elif age_days <= 14:
                fresh_score = 16.0
            elif age_days <= 60:
                fresh_score = 11.0
            elif age_days <= 365:
                fresh_score = 6.0
            else:
                fresh_score = 2.0
            fresh_label = f"{int(round(age_days))}d ago"
        except (ValueError, TypeError, OverflowError):
            pass
    fresh_score = scaled("freshness", fresh_score, 20)
    reasons.append(f"freshness:+{fresh_score:.1f} ({fresh_label})")

    # 4. Source credibility + multi-source corroboration (0..20).
    sources = metrics.get("sources") if isinstance(metrics.get("sources"), list) else []
    source_count = max(len(sources), 1)
    best_tier_score, best_tier_label = _source_credibility_tier(candidate.source_channel)
    for src in sources:
        t_score, t_label = _source_credibility_tier(str(src))
        if t_score > best_tier_score:
            best_tier_score, best_tier_label = t_score, t_label
    corroboration_bonus = min(3.0, float(source_count - 1) * 3.0)
    src_score = min(20.0, best_tier_score + corroboration_bonus)
    src_score = scaled("source", src_score, 20)
    reasons.append(f"source:+{src_score:.1f} ({best_tier_label}, {source_count} src)")

    # 5. Engagement (0..10): log10 scaled if present.
    eng_val = _max_engagement(metrics)
    if eng_val > 0:
        eng_score = round(min(10.0, math.log10(eng_val + 1.0) * 2.5), 2)
        eng_score = scaled("engagement", eng_score, 10)
        reasons.append(f"engagement:+{eng_score:.1f} (max={int(eng_val)})")
    else:
        eng_score = 0.0
        reasons.append("engagement:+0.0 (none)")

    total = round(min(100.0, rel_score + snip_score + fresh_score + src_score + eng_score), 2)
    return total, reasons


def merge_and_rank(
    candidates: list[Candidate],
    query: str,
    *,
    now: datetime | None = None,
    weights: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Validate, merge cross-source duplicates, and sort candidates by explainable score."""
    raw_list = list(candidates)
    # Use a permissive pre-filter for bad URLs/missing fields without dropping cross-source
    # duplicates before merge_and_dedupe can fuse their snippets and source lists.
    valid: list[Candidate] = []
    dropped: dict[str, int] = {}
    for cand in raw_list:
        if not str(cand.title or "").strip() or not str(cand.url or "").strip():
            dropped["missing_field"] = dropped.get("missing_field", 0) + 1
            continue
        try:
            parsed = urlsplit(cand.url)
            if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
                dropped["bad_url"] = dropped.get("bad_url", 0) + 1
                continue
            cand.canonical_url = cand.canonical_url or canonicalize_url(cand.url)
        except ValueError:
            dropped["bad_url"] = dropped.get("bad_url", 0) + 1
            continue
        valid.append(cand)

    merged, duplicates = merge_and_dedupe(valid)
    if duplicates:
        dropped["duplicate"] = len(duplicates)

    indexed: list[tuple[int, Candidate]] = []
    for idx, cand in enumerate(merged):
        score, reasons = score_candidate(cand, query, now=now, weights=weights)
        cand.score = score
        cand.score_reasons = reasons
        indexed.append((idx, cand))

    indexed.sort(
        key=lambda pair: (
            -(pair[1].score or 0.0),
            -_FETCHABILITY_RANK.get(pair[1].fetchability, 0),
            pair[0],
        )
    )
    ranked = [pair[1] for pair in indexed]
    return {
        "candidates": ranked,
        "duplicates": duplicates,
        "dropped": dropped,
        "raw_count": len(raw_list),
        "merged_count": len(ranked),
    }


def _candidate_summary_dict(cand: Candidate) -> dict[str, Any]:
    metrics = cand.metrics if isinstance(cand.metrics, dict) else {}
    return {
        "platform": cand.platform,
        "url": cand.url,
        "canonical_url": cand.canonical_url,
        "title": cand.title,
        "author": cand.author,
        "published_at": cand.published_at,
        "source_channel": cand.source_channel,
        "sources": list(metrics.get("sources") or ([cand.source_channel] if cand.source_channel else [])),
        "score": cand.score,
        "score_reasons": list(cand.score_reasons or []),
        "fetchability": cand.fetchability,
        "snippet": _extract_snippet(cand),
    }


def pick_and_fetch(
    ranked_candidates: list[Candidate],
    *,
    top: int = 3,
    strategy: str = "diversity",
    max_per_platform: int = 2,
    max_attempts: int | None = None,
    fetcher: Callable[[Candidate], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Auto-pick top-N candidates and fetch full text, advancing on failure.

    - ``strategy="diversity"`` (default): caps picks per platform at ``max_per_platform``
      on the first pass, relaxing on a second pass only if fewer than ``top`` full texts
      were obtained.
    - ``strategy="score"``: tries candidates strictly in descending score order.
    - ``max_attempts``: hard ceiling on total fetch attempts (default ``max(top * 3, 8)``);
      stops immediately when reached and records ``hit_max_attempts`` in ``stats``.
    - Candidates whose full-text fetch fails (or that are known excerpt-only) are
      preserved in ``excerpt_fallbacks`` with ``excerpt_only=True`` instead of discarded.
    """
    if top <= 0:
        raise ValueError("top must be positive")
    if strategy not in {"diversity", "score"}:
        raise ValueError(f"unsupported pick strategy: {strategy}")
    cap = max(1, min(int(max_per_platform), 10))
    attempt_cap = max(top * 3, 8) if max_attempts is None else int(max_attempts)
    if attempt_cap <= 0:
        raise ValueError("max_attempts must be positive")

    if fetcher is None:
        from .pipeline import fetch_candidate
        fetcher = fetch_candidate

    picked: list[dict[str, Any]] = []
    excerpt_fallbacks: list[dict[str, Any]] = []
    deferred: list[Candidate] = []
    platform_counts: dict[str, int] = {}
    attempted = 0
    failed_count = 0

    def _try_candidate(cand: Candidate, *, enforce_cap: bool) -> bool:
        nonlocal attempted, failed_count
        plat = cand.platform or "web"
        if enforce_cap and platform_counts.get(plat, 0) >= cap:
            deferred.append(cand)
            return False

        attempted += 1
        base = _candidate_summary_dict(cand)
        metrics = cand.metrics if isinstance(cand.metrics, dict) else {}

        # Known excerpt-only platform/candidate (e.g., Xiaohongshu from Keenable without bridge).
        if metrics.get("excerpt_only") and plat in {"xiaohongshu", "google_news"}:
            failed_count += 1
            excerpt_fallbacks.append({
                **base,
                "status": "excerpt_only",
                "excerpt_only": True,
                "text": base["snippet"] or cand.title,
                "text_chars": len(base["snippet"] or cand.title),
                "fetch_error_class": "EMPTY_RESULT" if plat == "google_news" else "NEED_CREDENTIAL",
                "fetch_error_detail": metrics.get("note") or "小红书全文需登录态浏览器桥，保留发现层摘录",
            })
            return False

        try:
            fetched = fetcher(cand)
            text = str(fetched.get("text") or "").strip()
            if not text:
                raise RuntimeError("EMPTY_RESULT: fetched empty text")
            platform_counts[plat] = platform_counts.get(plat, 0) + 1
            picked.append({
                **base,
                "status": "fetched",
                "excerpt_only": False,
                "title": fetched.get("title") or cand.title,
                "fetch_channel": fetched.get("channel") or "",
                "text_source": fetched.get("text_source") or "",
                "complete": bool(fetched.get("complete", True)),
                "text": text,
                "text_chars": len(text),
                "fetched_at": fetched.get("fetched_at") or "",
            })
            return True
        except Exception as exc:
            failed_count += 1
            classified = classify(exc)
            excerpt_text = base["snippet"] or cand.title
            excerpt_fallbacks.append({
                **base,
                "status": "excerpt_only",
                "excerpt_only": True,
                "text": excerpt_text,
                "text_chars": len(excerpt_text),
                "fetch_error_class": classified.error_class.value,
                "fetch_error_detail": classified.detail[:240],
            })
            return False

    enforce = strategy == "diversity"
    hit_max_attempts = False
    for cand in ranked_candidates:
        if len(picked) >= top:
            break
        if attempted >= attempt_cap:
            hit_max_attempts = True
            break
        _try_candidate(cand, enforce_cap=enforce)

    # Second pass: if diversity cap prevented reaching top N full texts, relax cap.
    if enforce and len(picked) < top and deferred and not hit_max_attempts:
        for cand in deferred:
            if len(picked) >= top:
                break
            if attempted >= attempt_cap:
                hit_max_attempts = True
                break
            _try_candidate(cand, enforce_cap=False)

    if len(picked) < top and attempted >= attempt_cap and len(ranked_candidates) > attempted:
        hit_max_attempts = True

    success_rate = round(len(picked) / attempted, 4) if attempted else 0.0
    return {
        "picked": picked,
        "excerpt_fallbacks": excerpt_fallbacks,
        "stats": {
            "requested_top": top,
            "strategy": strategy,
            "max_per_platform": cap if enforce else None,
            "max_attempts": attempt_cap,
            "hit_max_attempts": hit_max_attempts,
            "attempted": attempted,
            "fetched_ok": len(picked),
            "excerpt_fallback_count": len(excerpt_fallbacks),
            "failed_count": failed_count,
            "success_rate": success_rate,
        },
    }
