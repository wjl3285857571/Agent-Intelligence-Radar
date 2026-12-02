"""桥运行时的纯函数层：JS 模板、``node:fs`` 暂存读取的内联、标记行提取。

浏览器里跑不了 Node 的 ``node:fs``，所以 ``examples/browser_bridge/*.sh`` 里那句
``const fs = await import("node:fs"); fs.readFileSync("<临时目录>/url", "utf8")``
在桥这一层被**改写成字符串字面量**（文件内容由桥进程读，页面拿不到文件系统）。
只认「字面量路径 + utf8」这一种形态；别的用法直接报错，不猜。
"""

import json
import re

from .errors import BridgeError

MARKER = "__AIR_JSON__"

_IMPORT_FS = re.compile(
    r"^[ \t]*const[ \t]+fs[ \t]*=[ \t]*await[ \t]+import\([ \t]*([\"'])node:fs\1[ \t]*\)[ \t]*;?[ \t]*\n?",
    re.MULTILINE,
)
_READ_FILE = re.compile(
    r"""fs\.readFileSync\([ \t]*(?P<q>["'])(?P<path>(?:\\.|(?!(?P=q)).)*)(?P=q)"""
    r"""[ \t]*(?:,[ \t]*["']utf-?8["'][ \t]*)?\)"""
)

# 驱动页里给脚本用的最小运行时。``page`` 的每个方法都回调到 Python 驱动层，
# 操作的是**内容页**（脚本本身活在另一个 about:blank 驱动页里 —— 内容页一导航，
# 跑在它里面的脚本就会被销毁，所以脚本不能住在内容页）。
PRELUDE = r"""
const __airCall = window.__air_bridge;
if (typeof __airCall !== "function") {
  throw new Error("air bridge: __air_bridge binding missing (bridge runtime not installed)");
}
const __airDecodeB64 = (value) => {
  const binary = atob(String(value));
  const bytes = Uint8Array.from(binary, (ch) => ch.charCodeAt(0));
  return new TextDecoder("utf-8").decode(bytes);
};
const __airPage = {
  goto: async (url, options) => {
    const opts = options || {};
    return __airCall({
      op: "goto", url: String(url),
      wait_until: opts.waitUntil || "load",
      timeout: Number(opts.timeout) || 30000,
    });
  },
  waitForTimeout: async (ms) => __airCall({ op: "wait", ms: Number(ms) || 0 }),
  evaluate: async (fn, arg) => {
    const source = typeof fn === "function"
      ? "(" + fn.toString() + ")(" + JSON.stringify(arg === undefined ? null : arg) + ")"
      : String(fn);
    return __airCall({ op: "evaluate", source: source });
  },
  cdp: async (method, params) => __airCall({ op: "cdp", method: String(method), params: params || {} }),
  events: async () => __airCall({ op: "events" }),
};
const taskSpace = async (name) => ({ name: String(name || ""), page: (_id) => __airPage });
const Buffer = {
  from: (value, encoding) => ({
    toString: () => String(encoding || "").toLowerCase() === "base64"
      ? __airDecodeB64(value) : String(value),
  }),
};
"""


def inline_staged_reads(js, read_text):
    """把 ``node:fs`` 的字面量读取内联成字符串字面量；返回改写后的 JS。

    ``read_text(path)`` 由调用方提供（真实实现读磁盘，测试传假函数）。
    """
    if "node:fs" not in js:
        return js

    def replace(match):
        try:
            return json.dumps(read_text(match.group("path")))
        except OSError as exc:
            raise BridgeError(
                "INPUT_ERROR", "bridge_input_read_failed",
                f"读不到脚本暂存的文件 {match.group('path')}：{exc}") from exc

    rewritten = _READ_FILE.sub(replace, js)
    rewritten = _IMPORT_FS.sub("", rewritten)
    if re.search(r"\bfs\s*\.", rewritten):
        raise BridgeError(
            "UPSTREAM_BROKEN", "unsupported_node_fs_usage",
            "桥只支持 fs.readFileSync(\"<字面量路径>\", \"utf8\")；"
            "其它 node:fs 用法（动态路径 / 写入）没法在浏览器里跑。")
    return rewritten


def wrap_script(js):
    """把脚本包成「驱动页里的 async IIFE」，返回值就是 ``page.evaluate`` 的结果。"""
    return "(async () => {\n" + PRELUDE + "\n" + js + "\n})()"


def extract_marked_payload(messages):
    """从控制台消息里取最后一条 ``__AIR_JSON__{...}``；没有返回 ``None``。

    不是合法 JSON 对象就抛 ``UPSTREAM_BROKEN``/``invalid_bridge_output``：桥的契约是
    「一个 JSON 对象」，坏输出不许当成成功。
    """
    payload = None
    for message in messages:
        for line in str(message).splitlines():
            if line.startswith(MARKER):
                payload = line[len(MARKER):].strip()
    if payload is None:
        return None
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise BridgeError(
            "UPSTREAM_BROKEN", "invalid_bridge_output",
            f"桥的标记行不是合法 JSON：{exc}") from exc
    if not isinstance(parsed, dict):
        raise BridgeError(
            "UPSTREAM_BROKEN", "invalid_bridge_output", "桥的标记行必须是 JSON 对象。")
    return parsed


def result_payload(messages, value):
    """一次运行的最终 payload：脚本自己打过标记行就用它，否则包一层 ``ok/result``。"""
    marked = extract_marked_payload(messages)
    if marked is not None:
        return marked
    return {"ok": True, "result": value}


def marked_line(payload):
    """把 payload 变成协议要求的单行输出。"""
    return MARKER + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
