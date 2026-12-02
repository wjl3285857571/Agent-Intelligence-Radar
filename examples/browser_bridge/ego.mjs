#!/usr/bin/env node
import process from "node:process";

const url = process.argv.at(-1);
const bridge = process.env.AIR_BROWSER_BRIDGE;

if (!url || !bridge) {
  process.stdout.write(JSON.stringify({
    error_class: "UPSTREAM_BROKEN",
    reason: "set AIR_BROWSER_BRIDGE to your browser extraction command",
  }));
  process.exit(2);
}

const { spawnSync } = await import("node:child_process");
const result = spawnSync(bridge, [url], { encoding: "utf8" });
if (result.error || result.status !== 0) {
  process.stdout.write(JSON.stringify({
    error_class: "UPSTREAM_BROKEN",
    reason: "configured browser bridge failed",
  }));
  process.exit(2);
}

try {
  const payload = JSON.parse(result.stdout);
  process.stdout.write(JSON.stringify(payload));
} catch {
  process.stdout.write(JSON.stringify({
    error_class: "UPSTREAM_BROKEN",
    reason: "configured browser bridge returned invalid JSON",
  }));
  process.exit(2);
}
