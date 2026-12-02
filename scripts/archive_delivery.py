#!/usr/bin/env python3
"""Copy a reviewed delivery bundle into a library and append its index entry."""

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", required=True, type=Path)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--card", required=True, type=Path, help="Reviewed CARD.md text")
    parser.add_argument("--index", required=True, type=Path, help="INDEX.md to append")
    parser.add_argument("--artifact", action="append", default=[], type=Path,
                        help="Reviewed final artifact; repeat for transcript/memory card")
    args = parser.parse_args(argv)

    if not args.slug or any(c in args.slug for c in "/\\") or args.slug in {".", ".."}:
        parser.error("--slug must be a single safe directory name")
    sources = args.artifact
    missing = [str(p) for p in [args.card, *sources] if not p.is_file()]
    if missing:
        parser.error("input file(s) not found: " + ", ".join(missing))
    if not args.index.is_file():
        parser.error("INDEX.md must exist; refusing to invent its structure")

    target = args.library / args.slug
    if target.exists():
        parser.error(f"target already exists; refusing to overwrite: {target}")
    names = ["CARD.md", *(p.name for p in sources)]
    if len(set(names)) != len(names):
        parser.error("artifact basenames must be unique and must not be CARD.md")

    target.mkdir(parents=True)
    try:
        shutil.copy2(args.card, target / "CARD.md")
        for source in sources:
            shutil.copy2(source, target / source.name)
        entry = {
            "slug": args.slug,
            "path": str(target),
            "files": names,
            "archived_at": datetime.now(timezone.utc).isoformat(),
        }
        line = f"\n- {args.slug}: {', '.join(names)}\n"
        with args.index.open("a", encoding="utf-8") as stream:
            stream.write(line)
    except Exception:
        shutil.rmtree(target)
        raise
    print(json.dumps(entry, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
