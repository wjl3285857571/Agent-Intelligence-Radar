"""A2: reuse AIR's distill chunking for long research sources.

Research already holds the full text (body + read comments) in
``evidence.json``.  Instead of re-fetching or distilling every long post into
its own report before synthesis, long bodies are split with the same
``air.pipeline.split_for_distill`` logic used by ``air distill`` and written
once under ``<run_dir>/chunks/``.  Short bodies stay inline in
``synthesis_request.json``.  Re-running the same run directory reuses chunk
files whose ``source_hash`` is unchanged.
"""

import hashlib
import json
import re
from pathlib import Path

from ..pipeline import DISTILL_CHUNK_CHARS, DISTILL_MAX_CHUNKS, split_for_distill


DIGEST_SCHEMA = "air.research.digest.v1"
DIGEST_THRESHOLD_CHARS = DISTILL_CHUNK_CHARS


def _sha256(text):
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _safe_id(evidence_id):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(evidence_id or "item")).strip("_") or "item"


def _sentences(text):
    parts = re.split(r"(?<=[。！？!?\.\n])\s*", str(text or ""))
    out = []
    for part in parts:
        normalized = re.sub(r"\s+", " ", part).strip().lower()
        if normalized:
            out.append(normalized)
    return out


def _load_digest(path):
    if not Path(path).is_file():
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    items = data.get("items") if isinstance(data, dict) else None
    return items if isinstance(items, dict) else {}


def digest_evidence(evidence_pack, run_dir, *, force=False):
    """Chunk long bodies under ``<run_dir>/chunks`` and return the digest record."""
    run_dir = Path(run_dir)
    digest_path = run_dir / "digest.json"
    previous = {} if force else _load_digest(digest_path)
    chunks_dir = run_dir / "chunks"
    records = {}
    previous_sentences = {}
    for eid, record in previous.items():
        if isinstance(record, dict) and isinstance(record.get("sentence_hashes"), list):
            previous_sentences[eid] = set(record["sentence_hashes"])

    for item in evidence_pack.get("items") or []:
        eid = str(item.get("evidence_id") or "")
        if not eid:
            continue
        body = str(item.get("body") or "")
        chars = len(body)
        sha = _sha256(body)
        is_long = chars > DIGEST_THRESHOLD_CHARS
        chunks, dropped = ([], 0)
        if is_long:
            chunks, dropped = split_for_distill(body, chunk_chars=DISTILL_CHUNK_CHARS,
                                                max_chunks=DISTILL_MAX_CHUNKS)
        prev = previous.get(eid) if isinstance(previous.get(eid), dict) else {}
        files = []
        reused = False
        if is_long:
            prior_files = prev.get("chunk_files") if isinstance(prev.get("chunk_files"), list) else []
            reusable = (prev.get("source_hash") == sha and len(prior_files) == len(chunks)
                        and all((run_dir / rel).is_file() for rel in prior_files))
            if reusable:
                reused = True
                files = list(prior_files)
            else:
                chunks_dir.mkdir(parents=True, exist_ok=True)
                for index, chunk in enumerate(chunks, 1):
                    rel = f"chunks/{_safe_id(eid)}_{sha[:10]}_{index:02d}.md"
                    target = run_dir / rel
                    if force or not target.is_file() or target.read_text(encoding="utf-8") != chunk:
                        target.write_text(chunk, encoding="utf-8")
                    files.append(rel)
        sentences = _sentences(body)
        hashes = [_sha256(sentence)[:16] for sentence in sentences]
        prior = previous_sentences.get(eid)
        if prior is None:
            new_sentences, repeated_sentences = len(hashes), 0
        elif prev.get("source_hash") == sha:
            new_sentences, repeated_sentences = 0, len(hashes)
        else:
            new_hashes = [h for h in hashes if h not in prior]
            new_sentences = len(new_hashes)
            repeated_sentences = len(hashes) - new_sentences
        records[eid] = {
            "evidence_id": eid,
            "source_hash": sha,
            "chars": chars,
            "sentences": len(hashes),
            "new_sentences": new_sentences,
            "repeated_sentences": repeated_sentences,
            "inline": not is_long,
            "chunks": len(chunks) if is_long else 0,
            "chunk_files": files,
            "chunk_chars": [len(chunk) for chunk in chunks] if is_long else ([chars] if chars else []),
            "truncated_for_distill": bool(dropped),
            "dropped_chars": int(dropped),
            "reused": reused,
            "sentence_hashes": hashes,
        }

    payload = {
        "schema": DIGEST_SCHEMA,
        "run_id": evidence_pack.get("run_id"),
        "threshold_chars": DIGEST_THRESHOLD_CHARS,
        "chunk_chars": DISTILL_CHUNK_CHARS,
        "max_chunks": DISTILL_MAX_CHUNKS,
        "reuse_rule": "同一 evidence_id 的 body sha256 未变且分块文件齐全时复用，不重写分块文件",
        "totals": {
            "items": len(records),
            "long_items": sum(1 for r in records.values() if not r["inline"]),
            "inline_items": sum(1 for r in records.values() if r["inline"]),
            "chunks": sum(r["chunks"] for r in records.values()),
            "reused_items": sum(1 for r in records.values() if r["reused"]),
            "new_sentences": sum(r["new_sentences"] for r in records.values()),
            "repeated_sentences": sum(r["repeated_sentences"] for r in records.values()),
            "truncated_items": sum(1 for r in records.values() if r["truncated_for_distill"]),
        },
        "items": records,
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    digest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def digest_pointer(record):
    """The compact pointer embedded in ``synthesis_request.json`` for one item."""
    if not isinstance(record, dict):
        return {"mode": "inline"}
    if record.get("inline"):
        return {"mode": "inline", "chars": record.get("chars", 0),
                "digest_chunks": 0, "reused": bool(record.get("reused"))}
    return {
        "mode": "chunk_files",
        "chars": record.get("chars", 0),
        "chunks": record.get("chunks", 0),
        "files": record.get("chunk_files") or [],
        "truncated_for_distill": bool(record.get("truncated_for_distill")),
        "reused": bool(record.get("reused")),
        "note": "长正文已按 distill 同规则分块，按文件顺序阅读；原文完整保存在 evidence.json，引用须与原文逐字一致。",
    }
