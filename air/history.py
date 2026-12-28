"""Local distillation history. Old Markdown is never sent to a model."""
import hashlib
import html
import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import yaml

from .quality import canonicalize_url
from .redact import redact_text

MAX_SEGMENTS = 128
MAX_REFERENCES = 3
MAX_HEADER = 32768


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _topic_key(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def _related(a, b):
    a, b = _topic_key(a), _topic_key(b)
    if not a or not b:
        return False
    if a == b:
        return True

    def terms(s):
        tokens = set(re.findall(r"[a-z][a-z0-9]{1,}", s))
        for group in re.findall(r"[\u4e00-\u9fff]+", s):
            tokens.update(group[i:i + 2] for i in range(len(group) - 1))
        return tokens

    left, right = terms(a), terms(b)
    common = len(left & right)
    return common >= 2 and common / len(left | right) >= 0.5


def _segments(text):
    seen = {}
    for part in re.split(r"\n+|(?<=[。！？])|(?<=[.!?])\s+", text):
        sentence = " ".join(part.split())
        if len(sentence) < 8:
            continue
        seen[_digest(sentence)[:20]] = sentence
        if len(seen) > MAX_SEGMENTS:
            break
    return dict(list(seen.items())[:MAX_SEGMENTS]), len(seen) > MAX_SEGMENTS


def _documents(root, current):
    """AIR outputs at the library root and in its immediate run/bundle directories."""
    dirs = [root] + [p for p in root.iterdir() if not p.name.startswith(".")
                     and not p.is_symlink() and p.is_dir()]
    for folder in dirs:
        if folder == current:
            continue
        for path in folder.glob("*.md"):
            if (path.name.endswith("-蒸馏版.md") or re.match(r"^\d{2,}-[\w]+-", path.name)):
                if not path.is_symlink() and path.is_file():
                    yield path


def _metadata(path):
    with path.open(encoding="utf-8") as f:
        raw = f.read(MAX_HEADER)
    header, sep, body = raw.removeprefix("---\n").partition("\n---\n")
    if raw.startswith("---\n") and sep and body.strip():
        meta = yaml.safe_load(header)
        if isinstance(meta, dict) and meta.get("pipeline_version") and meta.get("distilled_at"):
            heading = re.search(r"^# (.+)$", body, re.M)
            fallback = meta.get("query") if meta.get("source") != "distill" else None
            return meta, str(fallback or (heading.group(1) if heading else ""))
    # A host can write ordinary Markdown without front matter. A prepare-only
    # manifest is insufficient: the expected output must actually exist.
    manifest = path.parent / "manifest.json"
    if not raw.strip() or manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 1_000_000:
        return None
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if (isinstance(data, dict) and data.get("mode") == "host_prepare"
            and isinstance(data.get("expected_outputs"), dict)
            and Path(str(data["expected_outputs"].get("distill"))).name == path.name
            and isinstance(data.get("provenance"), dict)):
        meta = data["provenance"]
        meta["distilled_at"] = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
        return meta, str(data.get("title") or "")
    return None


def _source_key(value):
    return canonicalize_url(value) if value.startswith(("http://", "https://")) else value


def validate_history_options(library, topic):
    if library is not None:
        root = Path(library).expanduser()
        if root.is_symlink() or not root.is_dir():
            raise ValueError("library must be an existing local directory, not a symlink")
    if topic is not None and not topic.strip():
        raise ValueError("topic cannot be blank")


def lookup_history(*, run_dir, text, title, url, model, depth, profile=None, query=None,
                   library=None, topic=None, complete=True):
    """Find recent, distinct prior sources and compare only normalized input text."""
    current = Path(run_dir).resolve()
    root = current.parent if current.parent.name == "runs" else None
    if library is not None:
        root = Path(library).expanduser().resolve()
    topic = (topic or (query if query and query != url else title) or "").strip()[:240]
    segments, limited = _segments(text)
    signatures = list(segments)
    result = {
        "topic": topic, "source_id": _digest(text.replace("\r\n", "\n").strip()),
        "recipe_id": _digest(json.dumps([model, depth, profile.markdown if profile else None])),
        "segments": signatures, "limited": limited, "references": [], "reused": False,
    }
    if root is None:
        return result

    now = datetime.now(timezone.utc)
    current_key = _source_key(url)
    matches = []
    for path in _documents(root, current):
        try:
            record = _metadata(path)
            if not record:
                continue
            meta, fallback = record
            old = meta.get("history", {})
            if not isinstance(old, dict) or old.get("reused") or not meta.get("url"):
                continue
            when = datetime.fromisoformat(str(meta["distilled_at"]).replace("Z", "+00:00"))
            if when.tzinfo is None or when >= now:
                continue
            key = _source_key(str(meta["url"]))
            same_source = key == current_key
            if not same_source and not _related(topic, str(old.get("topic") or fallback)):
                continue
            matches.append((same_source, when, path, key, old, meta))
        except (OSError, ValueError, TypeError, OverflowError, RecursionError, yaml.YAMLError):
            continue

    seen = set()
    known = set()
    for _, when, path, key, old, meta in sorted(matches, key=lambda m: m[:3], reverse=True):
        if key in seen:
            continue
        seen.add(key)
        same = old.get("source_id") == result["source_id"]
        ref = {"date": when.date().isoformat(), "path": quote(os.path.relpath(path, current)),
               "same_text": same}
        result["references"].append(ref)
        if (same and complete and meta.get("complete") is True and not meta.get("truncated_for_distill")
                and old.get("recipe_id") == result["recipe_id"]):
            result["reused"] = True
            result["reuse_path"] = ref["path"]
        if isinstance(old.get("segments"), list):
            known.update(x for x in old["segments"] if isinstance(x, str))
        if len(seen) == MAX_REFERENCES:
            break
    if signatures and known:
        unseen = [i for i, sig in enumerate(signatures, 1) if sig not in known]
        result["delta"] = {"unseen": len(unseen), "repeated": len(signatures) - len(unseen),
                           "first_unseen": unseen[:5]}
    return result


def history_note(history, source_text=None):
    if not history.get("references"):
        return ""
    lines = ["## 同话题往期与文字增量", ""]
    if history["reused"]:
        lines.append("原文相同，蒸馏设置一致。本次直接引用往期，未重复生成蒸馏版。")
    elif any(ref["same_text"] for ref in history["references"]):
        lines.append("原文相同。本次重新成文，未将改写计作新材料。")
    elif "delta" in history:
        delta = history["delta"]
        positions = "、".join(map(str, delta["first_unseen"]))
        lines.append(f"对照往期可比句，未见 {delta['unseen']} 句，重复 {delta['repeated']} 句。"
                     f"每篇只比对前 {MAX_SEGMENTS} 个不重复的长句，文字变化不等同于新事实。")
        if positions:
            lines.append(f"优先核对本期的第 {positions} 个可比句。")
            # Only the local Markdown gets short excerpts from the current input.
            # No prior body or untrusted archive text is copied into the prompt.
            if source_text:
                segments, _ = _segments(source_text)
                snippets = []
                for i in delta["first_unseen"]:
                    text = segments[history["segments"][i - 1]]
                    if (text.startswith(("http://", "https://")) or redact_text(text) != text
                            or len(re.findall(r"[a-zA-Z\u4e00-\u9fff]", text)) < 8):
                        continue
                    snippet = text[:80] + ("…" if len(text) > 80 else "")
                    snippets.append(html.escape(snippet, quote=False).replace(chr(96), "&#96;"))
                    if len(snippets) == 2:
                        break
                for snippet in snippets:
                    lines.extend(["", "> 本期原文 " + re.sub(r"([\\\[\]*_])", r"\\\1", snippet)])
    else:
        lines.append("缺少可比原文，增量待核。")
    lines.append("")
    for i, ref in enumerate(history["references"], 1):
        reused = "（沿用）" if ref["path"] == history.get("reuse_path") else ""
        lines.append(f"- [{ref['date']} · 往期 {i}]({ref['path']}){reused}")
    return "\n".join(lines)
