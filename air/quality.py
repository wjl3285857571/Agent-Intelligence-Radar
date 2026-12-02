"""Candidate URL normalization and deterministic quality filtering."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


TRACKING_KEYS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source"}


def canonicalize_url(url, *, youtube_id=None):
    if youtube_id:
        return f"https://www.youtube.com/watch?v={youtube_id}"
    parsed = urlsplit(url.strip())
    host = parsed.netloc.lower().split(":", 1)[0]
    if host in {"youtu.be", "youtube.com", "www.youtube.com", "m.youtube.com"}:
        video_id = parsed.path.strip("/") if host == "youtu.be" else dict(parse_qsl(parsed.query)).get("v", "")
        if video_id:
            return f"https://www.youtube.com/watch?v={video_id}"
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
             if not key.lower().startswith("utm_") and key.lower() not in TRACKING_KEYS]
    path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path,
                       urlencode(query, doseq=True), ""))


def filter_candidates(cands):
    kept = []
    dropped = {"missing_field": 0, "bad_url": 0, "duplicate": 0}
    seen = set()
    for candidate in cands:
        if not str(candidate.title or "").strip() or not str(candidate.url or "").strip():
            dropped["missing_field"] += 1
            continue
        try:
            parsed = urlsplit(candidate.url)
        except ValueError:
            dropped["bad_url"] += 1
            continue
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            dropped["bad_url"] += 1
            continue
        try:
            canonical = candidate.canonical_url or canonicalize_url(candidate.url)
        except ValueError:
            dropped["bad_url"] += 1
            continue
        candidate.canonical_url = canonical
        if canonical in seen:
            dropped["duplicate"] += 1
            continue
        seen.add(canonical)
        kept.append(candidate)
    return kept, {key: count for key, count in dropped.items() if count}