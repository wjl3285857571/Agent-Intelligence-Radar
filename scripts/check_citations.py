#!/usr/bin/env python3
"""Validate JSONL response claims against saved source text."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from everything_distill.distill.stage1 import anchor_hit


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--claims", required=True, type=Path,
                        help="JSONL with one object per line: {id, quote}")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    source = args.source.read_text(encoding="utf-8")
    rows = []
    for line_no, line in enumerate(args.claims.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            claim = json.loads(line)
        except json.JSONDecodeError as exc:
            rows.append({"line": line_no, "id": None, "matched": False,
                         "error": f"invalid_json: {exc.msg}"})
            continue
        quote = claim.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            rows.append({"line": line_no, "id": claim.get("id"), "matched": False,
                         "error": "quote must be a non-empty string"})
            continue
        rows.append({"line": line_no, "id": claim.get("id"),
                     "matched": anchor_hit(quote, source), "quote": quote})
    report = {"source": str(args.source), "claims": len(rows),
              "matched": sum(row["matched"] for row in rows),
              "unmatched": [row for row in rows if not row["matched"]],
              "passed": all(row["matched"] for row in rows)}
    if not rows:
        # 空 claims 不是「全部通过」：没有任何一条被校验过。返回 0 会让调用方
        # 以为引用都核对过了，所以这里显式非 0 + 明确警告。
        report["passed"] = False
        report["warning"] = "no claims to check: --claims contained no non-empty lines"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    if not rows:
        print(f"WARNING: {report['warning']}", file=sys.stderr)
        return 2
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
