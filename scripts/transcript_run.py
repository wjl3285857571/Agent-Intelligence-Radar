#!/usr/bin/env python3
"""Run a local transcript command and write a structured postflight ledger."""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from air.health import HealthStore


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--health", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--channel", required=True)
    args, command = parser.parse_known_args(argv)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        parser.error("append the transcript command after --")

    started = time.monotonic()
    started_at = datetime.now(timezone.utc).isoformat()
    now = datetime.now(timezone.utc)
    health = HealthStore(args.health)
    channel_health = health.get(args.channel)
    cooldown_until = channel_health.cooldown_until
    cooling = bool(cooldown_until and cooldown_until > now)
    preflight = {
        "health_path": str(args.health),
        "health_exists": args.health.is_file(),
        "cooldown_until": cooldown_until.isoformat() if cooldown_until else None,
        "cooling": cooling,
    }
    if cooling:
        completed = None
        status = "preflight_blocked"
        error = f"channel cooling until {channel_health.cooldown_until.isoformat()}"
    else:
        try:
            completed = subprocess.run(command, capture_output=True, text=True, check=False)
            status = "ok" if completed.returncode == 0 else "failed"
            error = (completed.stderr or "")[-1000:]
        except OSError as exc:
            completed = None
            status = "failed"
            error = str(exc)
    record = {
        "channel": args.channel,
        "status": status,
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
        "returncode": completed.returncode if completed else None,
        "stdout_chars": len(completed.stdout) if completed else 0,
        "stderr_tail": error,
        "preflight": preflight,
        "env": {"AIR_HEALTH_PATH": os.environ.get("AIR_HEALTH_PATH", "")},
    }
    args.ledger.parent.mkdir(parents=True, exist_ok=True)
    with args.ledger.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(json.dumps(record, ensure_ascii=False))
    return 0 if status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
