"""Time-window rules, thread identity, repost merging and evidence checks."""

import re
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit


_BOT_LOGIN = re.compile(
    r"(?:^|[^a-z])(?:bot|github-actions|dependabot|renovate|stale|codecov|automoderator|"
    r"pre-commit-ci|netlify|vercel|sonarcloud|snyk|imgbot|allcontributors)(?:\[bot\])?(?:$|[^a-z])",
    re.IGNORECASE,
)
_MAINTENANCE = re.compile(
    r"(this issue has been automatically|automatically marked as stale|automatically closed|"
    r"marked (?:this|the) (?:issue|conversation) as stale|please open a new issue|"
    r"this is an automated (?:message|comment|response)|daily digest|weekly digest|"
    r"digest \d{4}-\d{2}-\d{2}|lock(?:ed)? (?:this|the) (?:issue|conversation)|bot comment)",
    re.IGNORECASE,
)
_GITHUB_ISSUE_URL = re.compile(r"https?://github\.com/([^/\s]+)/([^/\s]+)/issues/(\d+)", re.I)
_REDDIT_URL = re.compile(r"https?://(?:www\.|old\.|m\.)?reddit\.com/r/([^/\s]+)/comments/([A-Za-z0-9]+)", re.I)
_X_STATUS_URL = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/(\d+)", re.I)


def parse_ts(value):
    """Parse an ISO / RFC2822 / epoch timestamp into an aware UTC datetime."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    candidate = text.replace("Z", "+00:00")
    # GitHub bridge timestamps look like 2026-12-31T06:53:52.943000+0000
    candidate = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", candidate)
    try:
        parsed = datetime.fromisoformat(candidate)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%a %b %d %H:%M:%S %z %Y"):
        try:
            parsed = datetime.strptime(text, fmt)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def iso_utc(value):
    parsed = parse_ts(value)
    if parsed is None:
        return None
    return parsed.isoformat().replace("+00:00", "Z")


def is_bot(author, author_type=""):
    name = str(author or "").strip()
    if str(author_type or "").lower() == "bot":
        return True
    if not name:
        return False
    return bool(_BOT_LOGIN.search(name.lower()) or name.lower().endswith("[bot]"))


def is_maintenance(text):
    return bool(_MAINTENANCE.search(str(text or "")))


def _within(stamp, start, end):
    return stamp is not None and start <= stamp <= end


def substantive_comment(comment):
    content = str(comment.get("content") or "").strip()
    if len(content) < 8:
        return False
    if is_bot(comment.get("author"), comment.get("author_type") or ""):
        return False
    if is_maintenance(content):
        return False
    return True


def evaluate_window(item, start, end):
    """Classify one item against the fixed UTC window.

    New posts count by creation time.  Older posts count only when a
    substantive human reply was created inside the window; that reply must be
    cited later.  Edits, bot maintenance, indexing and collection time never
    count as new discussion.  Missing dates are returned separately.
    """
    created = parse_ts(item.get("created_at"))
    updated = parse_ts(item.get("updated_at"))
    comments = item.get("comments")
    if created is None:
        return {"window_status": "undated", "qualifies": False, "basis": None,
                "cited_comments": [], "reason": "missing_or_unparseable_created_at"}
    if _within(created, start, end):
        return {"window_status": "created_in_window", "qualifies": True, "basis": "created",
                "cited_comments": [], "reason": "created_inside_window"}
    if created > end:
        return {"window_status": "future", "qualifies": False, "basis": None,
                "cited_comments": [], "reason": "created_after_window_end"}
    # Older than the window.
    if not isinstance(comments, list):
        if updated is not None and _within(updated, start, end):
            return {"window_status": "pending_old_activity", "qualifies": None, "basis": None,
                    "cited_comments": [], "reason": "updated_inside_window_needs_comment_check"}
        return {"window_status": "old_no_new_reply", "qualifies": False, "basis": None,
                "cited_comments": [], "reason": "created_before_window_without_window_activity"}
    cited = []
    for comment in comments:
        stamp = parse_ts(comment.get("created_at"))
        if _within(stamp, start, end) and substantive_comment(comment):
            cited.append({
                "comment_id": str(comment.get("comment_id") or comment.get("id") or ""),
                "url": str(comment.get("url") or comment.get("html_url") or ""),
                "created_at": iso_utc(comment.get("created_at")),
                "author": str(comment.get("author") or ""),
            })
    if cited:
        return {"window_status": "new_reply", "qualifies": True, "basis": "new_reply",
                "cited_comments": cited, "reason": "old_post_with_in_window_substantive_reply"}
    reason = ("updated_in_window_but_only_bot_or_maintenance_or_edit"
              if updated is not None and _within(updated, start, end)
              else "created_before_window_without_substantive_new_reply")
    return {"window_status": "old_no_new_reply", "qualifies": False, "basis": None,
            "cited_comments": [], "reason": reason}


def extract_urls(text):
    return re.findall(r"https?://[^\s<>\"'\)\]]+", str(text or ""))


def canonical_thread_url(url):
    try:
        parts = urlsplit(str(url or "").strip())
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/")
    return urlunsplit(("https", host, path, "", ""))


def github_issue_id(repo, number):
    return f"gh:{repo}#{int(number)}"


def reddit_post_id(post_id):
    return f"rd:{str(post_id).strip()}"


def x_root_id(conversation_id, tweet_id):
    return f"x:{str(conversation_id or tweet_id).strip()}"


def _normalized_text(text):
    text = re.sub(r"https?://\S+", " ", str(text or "").lower())
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", text).strip()


def _shingles(text, size=5):
    words = _normalized_text(text).split()
    if len(words) < size:
        return set()
    return {" ".join(words[i:i + size]) for i in range(len(words) - size + 1)}


def assign_discussion_groups(items):
    """Union items that are the same discussion (cross-platform reposts).

    Conservative rules: (a) an item's text/body explicitly links to another
    item's original thread URL; (b) near-identical long text across different
    platforms (5-word shingle Jaccard >= 0.85).  Within the same platform,
    thread ids already deduplicate.  Returns ``{evidence_id: group_id}`` and a
    list of merge records.
    """
    by_id = {item["evidence_id"]: item for item in items}
    parent = {eid: eid for eid in by_id}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    url_to_id = {}
    for item in items:
        url = canonical_thread_url(item.get("url"))
        if url:
            url_to_id[url] = item["evidence_id"]
    merge_records = []
    for item in items:
        text = " ".join(str(item.get(k) or "") for k in ("body", "title", "text"))
        for url in extract_urls(text):
            target = url_to_id.get(canonical_thread_url(url))
            if target and target != item["evidence_id"]:
                union(item["evidence_id"], target)
                merge_records.append({"kind": "link_reference", "from": item["evidence_id"],
                                      "to": target, "url": url})
    # Cross-platform near-duplicate text (reposts / mirrors).
    ids = list(by_id)
    shingle_cache = {eid: _shingles(by_id[eid].get("body") or by_id[eid].get("title")) for eid in ids}
    for i, left in enumerate(ids):
        for right in ids[i + 1:]:
            if by_id[left].get("platform") == by_id[right].get("platform"):
                continue
            a, b = shingle_cache[left], shingle_cache[right]
            if not a or not b:
                continue
            overlap = len(a & b) / max(1, min(len(a), len(b)))
            if overlap >= 0.85:
                union(left, right)
                merge_records.append({"kind": "text_similarity", "from": left, "to": right,
                                      "overlap": round(overlap, 3)})
    roots = {}
    groups = {}
    for eid in ids:
        root = find(eid)
        if root not in roots:
            roots[root] = f"g{len(roots) + 1}"
        groups[eid] = roots[root]
    return groups, merge_records


def select_representatives(candidates, limit, *, positive_words=None):
    """Pick up to ``limit`` representatives per platform.

    Balance: high engagement, low-heat (low engagement but substantive),
    counterexample / positive voice, then diversity by community/product.
    Engagement is platform-local and only guides sampling.
    """
    positive_words = positive_words or ("works", "working", "love", "loved", "great", "helpful",
                                        "solved", "fixed", "recommend", "best", "amazing",
                                        "好用", "解决", "推荐", "不错")
    pool = [c for c in candidates if c.get("qualifies") is not False]
    if not pool:
        return []

    def engagement(item):
        metrics = item.get("engagement") or {}
        values = [v for v in metrics.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        return max(values) if values else 0

    def text_of(item):
        return str(item.get("title") or item.get("text") or "").lower()

    selected = []
    chosen = set()

    def take(item, reason):
        if item["evidence_id"] in chosen or len(selected) >= limit:
            return False
        chosen.add(item["evidence_id"])
        selected.append({**item, "selection_reason": reason})
        return True

    ranked = sorted(pool, key=lambda it: (-engagement(it), str(it.get("evidence_id") or "")))
    # High engagement: top two.
    for item in ranked[:2]:
        take(item, "high_engagement")
    # Old threads that showed in-window activity must be checked for a real
    # new reply; reserve one slot for the busiest such thread.
    pending = [it for it in pool if it.get("window_status") == "pending_old_activity"
               and it["evidence_id"] not in chosen]
    if pending and len(selected) < limit:
        take(sorted(pending, key=lambda it: (-engagement(it), str(it.get("evidence_id") or "")))[0],
             "old_thread_new_activity")
    # Low heat: lowest engagement among the rest with a real title/text.
    rest = [it for it in pool if it["evidence_id"] not in chosen]
    low = sorted(rest, key=lambda it: (engagement(it), -len(text_of(it)), str(it.get("evidence_id") or "")))
    if low and len(selected) < limit:
        take(low[0], "low_heat")
    # Counterexample / positive voice.
    rest = [it for it in pool if it["evidence_id"] not in chosen]
    positive = [it for it in rest if any(w in text_of(it) for w in positive_words)]
    if positive and len(selected) < limit:
        take(sorted(positive, key=lambda it: (-engagement(it), str(it.get("evidence_id") or "")))[0],
             "counterexample_or_positive")
    # Diversity by community/product tag.
    seen_tags = set()
    for item in selected:
        tag = item.get("community") or item.get("repo") or ""
        if tag:
            seen_tags.add(tag)
    for item in sorted(rest, key=lambda it: (-engagement(it), str(it.get("evidence_id") or ""))):
        if len(selected) >= limit:
            break
        tag = item.get("community") or item.get("repo") or ""
        if tag and tag in seen_tags:
            continue
        if take(item, "diversity"):
            if tag:
                seen_tags.add(tag)
    for item in sorted(rest, key=lambda it: (-engagement(it), str(it.get("evidence_id") or ""))):
        if len(selected) >= limit:
            break
        take(item, "fill")
    return selected


def normalize_quote_text(text):
    return " ".join(str(text or "").split())


def locate_quote(quote, text):
    """Return the character offset of a normalized quote inside text, or -1."""
    needle = normalize_quote_text(quote)
    haystack = normalize_quote_text(text)
    if not needle:
        return -1
    return haystack.find(needle)
