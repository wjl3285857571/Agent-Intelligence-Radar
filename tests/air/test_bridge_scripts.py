"""桥脚本安全约束的离线用例。

三条路径：

1. 非白名单 URL → exit 2 + INPUT_ERROR，且**没有启动浏览器**；
2. 合法前缀但带 `"` / `&` / `|` / `$(...)` / 反引号的 URL → 原样穿过暂存文件、
   一个字都不截断，而且**不出现在 JS 源码里**（旧实现直接拼 `"$URL"`，
   这类 URL 会变成可执行代码，不是数据）；
3. `air_guard_url` / `air_clamp_int` / `air_extract_json` / `air_input_write`
   四个守卫函数的直接行为。

桥可执行文件用假驱动顶替（`AIR_BRIDGE_BIN` 指到它）：它把收到的 JS 源码落盘，
并抄走 shell 暂存的输入文件，于是上面第 2 条的两个断言都能对着真实产物做。
全程不触网。
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BRIDGES = REPO / "examples" / "browser_bridge"
COMMON = BRIDGES / "bridge_common.sh"

# 七个桥：脚本名 / 合法 URL / 该桥自己的 "unsupported_*" reason。
BRIDGES_AND_URLS = [
    ("douyin_detail", "https://www.douyin.com/video/7686522193719122929",
     "unsupported_detail_url"),
    ("douyin_session", "https://www.douyin.com/search/%E5%92%96%E5%95%A1",
     "unsupported_session_url"),
    ("keyword_search", "https://www.douyin.com/search/%E5%92%96%E5%95%A1",
     "unsupported_search_url"),
    ("weibo_guest", "https://m.weibo.cn/search?containerid=100103type%3D1%26q%3Dx",
     "unsupported_guest_url"),
    ("x_search_session", "https://x.com/search?q=AI&f=live", "unsupported_search_url"),
    ("x_timeline", "https://x.com/ai_jacksaku", "unsupported_timeline_url"),
    ("zhihu_guest", "https://www.zhihu.com/question/27605636", "unsupported_zhihu_url"),
]

# 同一条 URL 的「带毒」版本：仍落在合法前缀里，但含会打断 JS 字符串的字面量。
INJECTED = {
    "douyin_detail": 'https://www.douyin.com/video/7686522193719122929?a="b&c|d`$(id)`',
    "douyin_session": 'https://www.douyin.com/search/a"b&c|d`$(id)`',
    "keyword_search": 'https://www.xiaohongshu.com/search_result?keyword=a"b&c|d`$(id)`',
    "weibo_guest": 'https://m.weibo.cn/search?containerid=a"b&c|d`$(id)`',
    "x_search_session": 'https://x.com/search?q=a"b&c|d`$(id)`&f=live',
    "x_timeline": 'https://x.com/a"b&c|d`$(id)`',
    "zhihu_guest": 'https://www.zhihu.com/question/27605636?a="b&c|d`$(id)`',
}

_FAKE_DRIVER = r'''
#!__PYTHON__
"""Stand-in for a bridge invoked as `$BIN nodejs`: dumps the JS source and the
staged inputs."""
import json
import os
import pathlib
import shutil
import sys

dump = pathlib.Path(os.environ["FAKE_BRIDGE_DIR"])
source = sys.stdin.read()
(dump / "js.txt").write_text(source, encoding="utf-8")
(dump / "argv.json").write_text(json.dumps(sys.argv), encoding="utf-8")
staged = sorted(pathlib.Path("/tmp").glob("air_bridge.*"),
                key=lambda item: item.stat().st_mtime)
if staged:
    newest = staged[-1]
    (dump / "staged_dir.txt").write_text(str(newest), encoding="utf-8")
    for name in ("url", "max"):
        if (newest / name).is_file():
            shutil.copyfile(newest / name, dump / name)
(dump / "started").write_text("1", encoding="utf-8")
sys.stdout.write("__AIR_JSON__" + json.dumps({
    "complete": True, "truncated": False, "results": [], "tweets": [],
    "pages": [], "text": "", "captured": 0,
}) + "\n")
'''


def _fake_browser(tmp_path):
    """Install a fake bridge binary on PATH; return its dump directory."""
    binary_dir = tmp_path / "bin"
    binary_dir.mkdir()
    binary = binary_dir / "fake-bridge"
    binary.write_text(_FAKE_DRIVER.replace("__PYTHON__", sys.executable).lstrip("\n"),
                      encoding="utf-8")
    binary.chmod(0o755)
    dump = tmp_path / "dump"
    dump.mkdir()
    return binary_dir, dump


def _run_bridge(script, url, *, env_extra=None, path_prefix=None):
    env = dict(os.environ)
    env.pop("AIR_BROWSER_BRIDGE", None)
    # 假可执行文件走显式 AIR_BRIDGE_BIN 这条路；默认桥是仓库自带适配器
    # （那条路径见 test_bridge_entrypoint.py）。
    env["AIR_BRIDGE_BIN"] = "fake-bridge"
    if env_extra:
        env.update(env_extra)
    if path_prefix:
        env["PATH"] = f"{path_prefix}:{env['PATH']}"
    return subprocess.run(
        ["bash", BRIDGES / f"{script}.sh", url], env=env,
        capture_output=True, text=True, timeout=30,
    )


# ---------------------------------------------------------------- 路径 1


@pytest.mark.parametrize(("script", "url", "reason"), BRIDGES_AND_URLS)
def test_non_whitelisted_url_exits_two_without_starting_the_browser(tmp_path, script, url, reason):
    binary_dir, dump = _fake_browser(tmp_path)
    foreign = "https://example.invalid/not-a-real-target?q=" + url.split("/", 3)[-1]

    result = _run_bridge(script, foreign, env_extra={"FAKE_BRIDGE_DIR": str(dump)},
                         path_prefix=binary_dir)

    assert result.returncode == 2, result.stderr
    payload = json.loads(result.stdout)
    assert payload["error_class"] == "INPUT_ERROR"
    assert payload["reason"] == reason
    assert not (dump / "started").exists()


def test_keyword_search_rejects_a_bare_host_even_with_the_right_domain(tmp_path):
    """S2：子串匹配改成固定前缀，`x.douyin.com.evil` 这类躲不进去。"""
    binary_dir, dump = _fake_browser(tmp_path)
    for foreign in ("https://www.douyin.com.evil/search/x",
                    "https://evil.example/?u=https://www.douyin.com/search/x",
                    "http://www.douyin.com/search/x"):
        result = _run_bridge("keyword_search", foreign,
                             env_extra={"FAKE_BRIDGE_DIR": str(dump)},
                             path_prefix=binary_dir)
        assert result.returncode == 2, foreign
        assert json.loads(result.stdout)["reason"] == "unsupported_search_url"
    assert not (dump / "started").exists()


# ---------------------------------------------------------------- 路径 2


@pytest.mark.parametrize("script", [name for name, _url, _reason in BRIDGES_AND_URLS])
def test_url_reaches_the_script_intact_and_never_as_js_source(tmp_path, script):
    binary_dir, dump = _fake_browser(tmp_path)
    url = INJECTED[script]

    result = _run_bridge(script, url, env_extra={"FAKE_BRIDGE_DIR": str(dump)},
                         path_prefix=binary_dir)

    assert (dump / "started").exists(), result.stderr
    js_text = (dump / "js.txt").read_text(encoding="utf-8")
    # 旧实现把 URL 拼进 JS 源码；现在源码里连它一个字都不该有。
    assert url not in js_text
    assert "readFileSync(" in js_text
    staged = (dump / "staged_dir.txt").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"/tmp/air_bridge\.[A-Za-z0-9]+", staged), staged
    # 原样穿过：不截断、不转义、不去掉任何一个字符。
    assert (dump / "url").read_text(encoding="utf-8") == url
    # 暂存目录用完即删，不把 URL 留在 /tmp。
    assert not Path(staged).exists()


def test_zhihu_hands_the_answer_cap_over_as_a_value_not_a_placeholder(tmp_path):
    binary_dir, dump = _fake_browser(tmp_path)

    _run_bridge("zhihu_guest", BRIDGES_AND_URLS[-1][1],
                env_extra={"FAKE_BRIDGE_DIR": str(dump), "AIR_ZHIHU_MAX_ANSWERS": "3"},
                path_prefix=binary_dir)

    js_text = (dump / "js.txt").read_text(encoding="utf-8")
    assert "__ZHIHU_URL__" not in js_text
    assert "__ZHIHU_MAX__" not in js_text
    assert "sed " not in js_text
    assert (dump / "max").read_text(encoding="utf-8") == "3"
    assert re.search(r"page\.evaluate\(\(maxAnswers\) => \{", js_text)
    assert re.search(r"\}, MAX_ANSWERS\);", js_text)


def test_zhihu_guest_bridge_accepts_zhuanlan_article_and_rejects_invalid(tmp_path):
    binary_dir, dump = _fake_browser(tmp_path)
    zhuanlan_url = "https://zhuanlan.zhihu.com/p/94663142"
    ok = _run_bridge("zhihu_guest", zhuanlan_url,
                     env_extra={"FAKE_BRIDGE_DIR": str(dump)},
                     path_prefix=binary_dir)
    assert ok.returncode == 0, ok.stderr
    assert (dump / "started").exists()
    assert (dump / "url").read_text(encoding="utf-8") == zhuanlan_url

    bad_dump = tmp_path / "bad_dump"
    bad_dump.mkdir()
    for bad in ("https://zhuanlan.zhihu.com/p/",
                "https://zhuanlan.zhihu.com.evil/p/94663142"):
        res = _run_bridge("zhihu_guest", bad,
                          env_extra={"FAKE_BRIDGE_DIR": str(bad_dump)},
                          path_prefix=binary_dir)
        assert res.returncode == 2, bad
        assert json.loads(res.stdout)["reason"] == "unsupported_zhihu_url"
    assert not (bad_dump / "started").exists()


def test_no_bridge_splices_the_url_into_the_js_source():
    """静态兜底：七个脚本里都不该再把 URL 拼进 JS 源码（`page.goto("$URL")`）。"""
    for script, _url, _reason in BRIDGES_AND_URLS:
        text = (BRIDGES / f"{script}.sh").read_text(encoding="utf-8")
        assert 'page.goto("$URL"' not in text, script
        assert "air_input_write" in text, script
        assert 'fs.readFileSync("$DIR/url", "utf8")' in text, script


# ---------------------------------------------------------------- 路径 3


def _common(script, *args):
    return subprocess.run(["bash", "-c", script, "bridge-common", str(BRIDGES), *args],
                          capture_output=True, text=True, timeout=15)


def test_air_guard_url_accepts_http_and_rejects_the_rest():
    script = '. "$1/bridge_common.sh"; air_guard_url "$2" MISSING NOT_HTTP; echo rc=$?'
    assert _common(script, "", "A").stdout == "MISSING\nrc=1\n"
    assert _common(script, "ftp://x/y", "A").stdout == "NOT_HTTP\nrc=1\n"
    assert _common(script, "https://ok/x", "A").stdout == "rc=0\n"


def test_air_clamp_int_defaults_and_clamps():
    script = '. "$1/bridge_common.sh"; air_clamp_int "$2" "$3" "$4" "$5"'
    assert _common(script, "", "2", "1", "3").stdout == "2\n"
    assert _common(script, "not-a-number", "5", "1", "10").stdout == "5\n"
    assert _common(script, "9", "2", "1", "3").stdout == "3\n"
    assert _common(script, "0", "2", "1", "3").stdout == "1\n"


def test_air_extract_json_takes_the_last_marked_line_only():
    script = '. "$1/bridge_common.sh"; air_extract_json "$2"'
    noisy = 'noise\n__AIR_JSON__{"a":1}\nmore noise\n__AIR_JSON__{"b":2}'
    assert _common(script, noisy).stdout == '{"b":2}\n'
    assert _common(script, "no marked line here").stdout == ""
    assert _common(script, "").stdout == ""


def _stat_mode_cmd(target):
    return f"stat -f %Lp {target}" if sys.platform == "darwin" else f"stat -c %a {target}"


def test_air_input_write_is_verbatim_private_and_rejects_control_characters(tmp_path):
    stat_file = _stat_mode_cmd('"$d/url"')
    script = (
        '. "$1/bridge_common.sh"; '
        'd=$(air_input_dir) || exit 1; '
        'air_input_write "$d" url "$2" || exit 3; '
        'cat "$d/url"; echo; '
        f'printf %s "$({stat_file})"; echo; '
        'rm -rf "$d"'
    )
    hostile = 'https://x.com/a"b&c|d`$(id)`'
    result = _common(script, hostile)
    content, mode = result.stdout.splitlines()
    assert content == hostile
    assert mode == "600"

    rejected = (
        '. "$1/bridge_common.sh"; d=$(air_input_dir) || exit 1; '
        'air_input_write "$d" url "$2"; echo rc=$?; rm -rf "$d"'
    )
    assert _common(rejected, "https://x.com/a\nb").stdout == "rc=1\n"


def test_air_input_dir_is_private_and_matches_the_spliced_charset():
    stat_dir = _stat_mode_cmd('"$d"')
    script = (
        '. "$1/bridge_common.sh"; d=$(air_input_dir) || exit 1; '
        f'printf %s "$d"; echo; {stat_dir}; rm -rf "$d"'
    )
    path, mode = _common(script).stdout.splitlines()
    assert re.fullmatch(r"/tmp/air_bridge\.[A-Za-z0-9]+", path), path
    assert mode == "700"
