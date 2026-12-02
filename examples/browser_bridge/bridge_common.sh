#!/bin/bash
# AIR browser-bridge shell prelude, shared by the browser bridge scripts.
#
# Only the outer shell prelude is shared (audit §2.9): the URL guard, the
# __AIR_JSON__ extraction, and the integer clamp. Each script keeps its own
# platform-specific wait strategy, login/risk judgement, DOM selectors,
# response schema and error payloads verbatim.
#
# macOS ships bash 3.2: keep to the 3.2 feature set (no associative arrays,
# no lowercase expansions, no read-into-array builtins).

# Extract the last __AIR_JSON__-prefixed line from $1 and strip the prefix.
# The bridge's merged stdout/stderr may carry noise; the JS prints exactly one
# marked JSON line. Prints nothing when no marked line exists — callers keep
# their own empty-output fallbacks.
air_extract_json() {
  printf '%s\n' "$1" | grep '^__AIR_JSON__' | tail -1 | sed 's/^__AIR_JSON__//'
}

# Validate the argv[1] URL: non-empty and http(s). On failure print the
# matching error JSON ($2 for missing/empty, $3 for non-http(s)) and return 1
# so the caller exits non-zero. Domain whitelists stay in each script.
air_guard_url() {
  if [ -z "$1" ]; then
    echo "$2"
    return 1
  fi
  case "$1" in
    http://*|https://*) return 0 ;;
    *) echo "$3"; return 1 ;;
  esac
}

# Clamp $1 to [$3, $4]; empty or non-numeric falls back to $2 (default).
# Echo the clamped integer. Bounds and env knobs stay with each script.
air_clamp_int() {
  local V="$1"
  case "$V" in ''|*[!0-9]*) V="$2" ;; esac
  if [ "$V" -lt "$3" ]; then V="$3"; fi
  if [ "$V" -gt "$4" ]; then V="$4"; fi
  echo "$V"
}

# --- Bridge entry point ------------------------------------------------------
# 这个仓库不绑定任何具体浏览器实现：桥只是一个「stdin 收一段 JS、stdout 吐
# 单行 JSON」的可执行程序（协议见同目录 README.md）。解析顺序：
#
#   AIR_BRIDGE_CMD    整条命令，最高优先，允许任意实现（自带参数、管道都行；
#                     不会再追加任何 argv）
#     → AIR_BRIDGE_BIN  只换可执行文件名，调用形如 `$BIN nodejs`（老用法兼容）
#       → 默认 python3 -m air.bridge run（仓库自带的 Playwright / CDP 适配器：
#         不需要外部桥，也不需要先把 air 装进 site-packages）
#
# 参考实现（可选，不是依赖）：Ego Lite 的 `ego-browser` —— 设 AIR_BRIDGE_BIN
# 指到它即可接回来。
#
# 用法：JS 从 stdin 喂进来，输出照旧接在 stdout 上，例如
#   RAW=$(air_bridge_run <<EOF 2>&1
#   ...
#   EOF
#   )
air_bridge_run() {
  if [ -n "${AIR_BRIDGE_CMD:-}" ]; then
    # 使用者自己给的整条命令：按 shell 语义展开，责任在使用者。
    eval "$AIR_BRIDGE_CMD"
    return $?
  fi
  if [ -n "${AIR_BRIDGE_BIN:-}" ]; then
    if ! command -v "$AIR_BRIDGE_BIN" >/dev/null 2>&1; then
      air_bridge_unavailable "AIR_BRIDGE_BIN=${AIR_BRIDGE_BIN}"
      return 127
    fi
    "$AIR_BRIDGE_BIN" nodejs "$@"
    return $?
  fi
  air_bridge_run_builtin "$@"
}

# 缺桥时的人话 + 结构化失败。脚本调用时会把 stderr 并进捕获（`2>&1`），所以
# 人话之外再吐一条带标记的失败：调用方拿到的是 reason，而不是一条空输出。
air_bridge_unavailable() {
  printf '%s\n' "AIR_BRIDGE_ERROR: 找不到浏览器桥（${1}）。按 examples/browser_bridge/README.md 装好它，或在 ~/.config/air/config.toml 的 [browser] 段配置，或设置 AIR_BRIDGE_CMD=<整条命令> / AIR_BRIDGE_BIN=<可执行文件名>。" >&2
  printf '%s\n' '__AIR_JSON__{"error_class":"UPSTREAM_BROKEN","reason":"bridge_unavailable"}'
}

# 默认桥：仓库自带的适配器（air/bridge）。把仓库根挂到 PYTHONPATH，于是既不要求
# 安装、也不依赖当前工作目录。air 用到 3.10 的语法，所以先挑一个够新的解释器：
# 先试 `python3`，太旧再试带版本号的名字（macOS 自带的 python3 还停在 3.9）。
# 没装 Playwright 时错误由 air.bridge 自己给出（NEED_CONFIG + 能照做的安装命令），
# 不会是 shell 的 command not found，也不会是一屏 traceback。
air_bridge_python_old_enough() {
  "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}

# 打印一个够新的解释器名；一个都没有就返回 1。
air_bridge_python() {
  local CAND
  for CAND in python3 python3.10 python3.11 python3.12 python3.13 python3.14; do
    command -v "$CAND" >/dev/null 2>&1 || continue
    if air_bridge_python_old_enough "$CAND"; then
      printf '%s\n' "$CAND"
      return 0
    fi
  done
  return 1
}

air_bridge_run_builtin() {
  local ROOT PY
  if ! PY=$(air_bridge_python); then
    printf '%s\n' "AIR_BRIDGE_ERROR: 默认浏览器桥是仓库自带的 Python 适配器（python3 -m air.bridge run），需要 Python 3.10+，但这台机器上没找到能用的 python3。装一个 Python 3.10+ 再来，或设置 AIR_BRIDGE_CMD=<整条命令> 换别的实现；协议见 examples/browser_bridge/README.md。" >&2
    printf '%s\n' '__AIR_JSON__{"error_class":"UPSTREAM_BROKEN","reason":"bridge_unavailable"}'
    return 127
  fi
  ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd) || return 1
  PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m air.bridge run "$@"
}

# --- Dynamic input handoff (S1) ----------------------------------------------
# The URL must never be spliced into the JS source: a value containing `"` or
# a backtick becomes code, not data. Three handoff channels were probed on
# 2026-12-02 against Ego Lite's embedded Node and only the third one works:
#   * environment — the embedded Node runtime does not inherit the shell env
#     (`process.env.AIR_TEST_FOO` is undefined inside the script);
#   * stdin       — `nodejs` reads the script from stdin, and `nodejs -e`
#     leaves stdin already drained (`readFileSync(0)` returns "");
#   * a temp file — readable with `await import("node:fs")` (absolute path).
# So the shell stages the value in a private 0700 directory and the script
# reads it back. Only the staged directory path is spliced into the JS, and
# `air_input_dir` pins its charset so that splice cannot carry anything but
# `/tmp/air_bridge.<alnum>`.

# Print the path of a fresh private staging directory, or return 1.
air_input_dir() {
  local DIR
  DIR=$(mktemp -d /tmp/air_bridge.XXXXXXXX) || return 1
  case "$DIR" in
    /tmp/air_bridge.*) ;;
    *) rm -rf -- "$DIR"; return 1 ;;
  esac
  case "$DIR" in
    *[!A-Za-z0-9/._-]*) rm -rf -- "$DIR"; return 1 ;;
  esac
  printf '%s\n' "$DIR"
}

# air_input_write DIR NAME VALUE — stage VALUE at DIR/NAME (mode 600, no
# trailing newline). Control characters are rejected: every staged value is a
# URL or an integer, and a newline inside one is never legitimate.
air_input_write() {
  case "$3" in
    *[[:cntrl:]]*) return 1 ;;
  esac
  printf '%s' "$3" > "$1/$2" || return 1
  chmod 600 "$1/$2" 2>/dev/null
  return 0
}

