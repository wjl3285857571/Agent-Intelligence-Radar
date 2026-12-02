#!/usr/bin/env python3
"""Run a saved-source update checklist without network access."""

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", required=True, type=Path,
                        help="Saved upstream source file; no network fetch is performed")
    parser.add_argument("--adapted", required=True, type=Path)
    parser.add_argument("--tests", nargs="+", required=True,
                        help="commands encoded as one shell-free argv string each")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    if not args.upstream.is_file():
        parser.error("--upstream must point to a saved source file")
    if not args.adapted.is_file():
        parser.error("--adapted must point to the adapted file")
    missing = [command for command in args.tests if not command.strip()]
    if missing:
        parser.error("test commands cannot be empty")

    checks = []
    for command in args.tests:
        argv = shlex.split(command)
        completed = subprocess.run(argv, capture_output=True, text=True, check=False)
        checks.append({"command": command, "argv": argv, "returncode": completed.returncode,
                       "stdout_tail": completed.stdout[-500:],
                       "stderr_tail": completed.stderr[-500:]})
    report = {
        "upstream_saved": str(args.upstream),
        "adapted": str(args.adapted),
        "network": "not used",
        "checks": checks,
        "passed": all(item["returncode"] == 0 for item in checks),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
