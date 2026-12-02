"""桥运行时纯函数层：``node:fs`` 内联、JS 模板、标记行契约（离线，不启动浏览器）。"""

import json

import pytest

from air.bridge import runtime
from air.bridge.errors import BridgeError

SCRIPT = '''const fs = await import("node:fs");
const URL = fs.readFileSync("/tmp/air_bridge.abc/url", "utf8");
const task = await taskSpace("air test");
const page = task.page("p1");
const title = await page.evaluate(() => document.title);
console.log("__AIR_JSON__" + JSON.stringify({ title: title, url: URL }));
'''


def test_node_fs_reads_are_inlined_and_the_import_disappears():
    rewritten = runtime.inline_staged_reads(SCRIPT, lambda path: "https://example.com/")

    assert "node:fs" not in rewritten
    assert "readFileSync" not in rewritten
    assert 'const URL = "https://example.com/";' in rewritten
    # 脚本的其余部分原样保留
    assert 'taskSpace("air test")' in rewritten


def test_single_quoted_reads_and_several_files_are_supported():
    source = (
        "const fs = await import('node:fs');\n"
        "const a = fs.readFileSync('/tmp/a', 'utf8');\n"
        "const b = fs.readFileSync(\"/tmp/b\", 'utf8');\n"
    )

    rewritten = runtime.inline_staged_reads(
        source, {"/tmp/a": "A", "/tmp/b": "B"}.__getitem__)

    assert 'const a = "A";' in rewritten
    assert 'const b = "B";' in rewritten
    assert "fs." not in rewritten


def test_inlined_content_is_json_escaped_not_spliced_raw():
    """暂存文件的内容也是数据：引号 / 换行必须被转义，不能逃逸成代码。"""
    payload = 'a"b\nc\\d'
    rewritten = runtime.inline_staged_reads(
        'const fs = await import("node:fs");\n'
        'const u = fs.readFileSync("/tmp/x", "utf8");\n',
        lambda path: payload)

    assert json.dumps(payload) in rewritten


def test_a_missing_staged_file_is_input_error_not_a_crash():
    def boom(path):
        raise FileNotFoundError(path)

    with pytest.raises(BridgeError) as caught:
        runtime.inline_staged_reads(SCRIPT, boom)
    assert caught.value.error_class == "INPUT_ERROR"
    assert caught.value.reason == "bridge_input_read_failed"
    assert "/tmp/air_bridge.abc/url" in caught.value.detail


def test_dynamic_or_write_usage_is_rejected_instead_of_silently_broken():
    source = (
        'const fs = await import("node:fs");\n'
        'const p = "/tmp/x";\n'
        "const u = fs.readFileSync(p, \"utf8\");\n"
    )

    with pytest.raises(BridgeError) as caught:
        runtime.inline_staged_reads(source, lambda path: "x")
    assert caught.value.reason == "unsupported_node_fs_usage"


def test_js_without_node_fs_is_left_untouched():
    source = "const title = await page.evaluate(() => document.title);\n"
    assert runtime.inline_staged_reads(source, lambda path: "x") == source


def test_the_template_wraps_the_script_in_an_async_iife_with_the_runtime():
    wrapped = runtime.wrap_script("return 1;")

    assert wrapped.startswith("(async () => {")
    assert wrapped.rstrip().endswith("})()")
    assert "return 1;" in wrapped
    for needle in ("taskSpace", "evaluate:", "goto:", "cdp:", "events:",
                   "Buffer", "__air_bridge"):
        assert needle in runtime.PRELUDE, needle


def test_the_prelude_decodes_base64_bodies_as_utf8():
    """脚本用 Buffer.from(res.body, "base64").toString("utf8") 读响应体。"""
    assert "atob" in runtime.PRELUDE
    assert "TextDecoder" in runtime.PRELUDE
    assert "base64" in runtime.PRELUDE


# --- 标记行契约 --------------------------------------------------------------


def test_last_marked_line_wins():
    payload = runtime.extract_marked_payload([
        "noise", '__AIR_JSON__{"first":1}', '__AIR_JSON__{"second":2}'])
    assert payload == {"second": 2}


def test_no_marked_line_returns_none():
    assert runtime.extract_marked_payload(["just a log"]) is None


@pytest.mark.parametrize("line", ['__AIR_JSON__{not json}', "__AIR_JSON__[1,2]"])
def test_a_broken_marked_line_is_upstream_broken(line):
    with pytest.raises(BridgeError) as caught:
        runtime.extract_marked_payload([line])
    assert caught.value.error_class == "UPSTREAM_BROKEN"
    assert caught.value.reason == "invalid_bridge_output"


def test_marked_payload_beats_the_ok_envelope():
    payload = runtime.result_payload(['__AIR_JSON__{"complete":true}'], {"ignored": True})
    assert payload == {"complete": True}


def test_without_a_marked_line_the_result_is_wrapped():
    assert runtime.result_payload([], "示例") == {"ok": True, "result": "示例"}
    assert runtime.result_payload([], None) == {"ok": True, "result": None}


def test_marked_line_is_exactly_one_line_and_keeps_chinese_readable():
    line = runtime.marked_line({"ok": True, "text": "第一行\n第二行"})

    assert line.startswith("__AIR_JSON__{")
    assert "\n" not in line
    assert json.loads(line[len("__AIR_JSON__"):])["text"] == "第一行\n第二行"
