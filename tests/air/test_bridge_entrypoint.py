"""桥入口 ``air_bridge_run``：AIR_BRIDGE_CMD / AIR_BRIDGE_BIN / 默认内置适配器（离线）。

桥协议见 ``examples/browser_bridge/README.md``：stdin 收一段 JS，stdout 吐一行
``__AIR_JSON__{...}``，失败用非零退出码 + stderr。这里全部用假桥驱动，不需要
任何浏览器，也不触网。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BRIDGES = REPO / "examples" / "browser_bridge"
SCRIPTS = sorted(BRIDGES.glob("*.sh"))
SEARCH_URL = "https://www.douyin.com/search/%E5%92%96%E5%95%A1"

_PAYLOAD = {"results": [], "final_url": "", "login_required": False,
            "blocked": False, "truncated": False, "complete": True}

# 假桥：把收到的 JS 与 argv 落盘，再回一行 __AIR_JSON__。
_DRIVER = r'''#!__PYTHON__
import json, os, pathlib, sys
dump = pathlib.Path(os.environ["FAKE_BRIDGE_DIR"])
(dump / "js.txt").write_text(sys.stdin.read(), encoding="utf-8")
(dump / "argv.json").write_text(json.dumps(sys.argv), encoding="utf-8")
(dump / "ran").write_text("1", encoding="utf-8")
print("__AIR_JSON__" + json.dumps(__PAYLOAD__))
'''


def _driver(tmp_path, name="fake_bridge"):
    """Write the fake bridge into tmp_path; return its path and the dump dir."""
    dump = tmp_path / "dump"
    dump.mkdir(exist_ok=True)
    path = tmp_path / name
    path.write_text(
        _DRIVER.replace("__PYTHON__", sys.executable)
                .replace("__PAYLOAD__", repr(_PAYLOAD)),
        encoding="utf-8")
    path.chmod(0o755)
    return path, dump


def _env(**extra):
    env = dict(os.environ)
    for var in ("AIR_BRIDGE_CMD", "AIR_BRIDGE_BIN"):
        env.pop(var, None)
    env.update(extra)
    return env


def _run(script="keyword_search", *, env=None, path_prefix=None):
    env = dict(env or _env())
    if path_prefix is not None:
        env["PATH"] = f"{path_prefix}{os.pathsep}{env['PATH']}"
    return subprocess.run(["bash", str(BRIDGES / f"{script}.sh"), SEARCH_URL],
                          env=env, capture_output=True, text=True, timeout=30)


# ---------------------------------------------------------------- AIR_BRIDGE_CMD


def test_air_bridge_cmd_runs_the_configured_command(tmp_path):
    """AIR_BRIDGE_CMD 最高优先：整条命令自己定，脚本不再追加任何 argv。"""
    driver, dump = _driver(tmp_path)

    result = _run(env=_env(AIR_BRIDGE_CMD=f"{sys.executable} {driver}",
                           FAKE_BRIDGE_DIR=str(dump)))

    assert (dump / "ran").exists(), result.stderr
    assert json.loads(result.stdout)["complete"] is True
    # 桥收到的确实是脚本的 JS（stdin 传过去的），argv 里没有多出来的参数。
    assert "taskSpace" in (dump / "js.txt").read_text(encoding="utf-8")
    assert json.loads((dump / "argv.json").read_text(encoding="utf-8")) == [str(driver)]
    # AIR_BRIDGE_CMD 就是整条命令：不会追加 `nodejs` 之类的位置参数。


def test_air_bridge_cmd_accepts_a_command_with_arguments(tmp_path):
    """整条命令可以自带参数（这里用一个带 sub-command 字样的包装脚本）。"""
    driver, dump = _driver(tmp_path)
    wrapper = tmp_path / "wrapped"
    wrapper.write_text(f'#!/bin/bash\nexec "{sys.executable}" "{driver}" "$@"\n',
                       encoding="utf-8")
    wrapper.chmod(0o755)

    result = _run(env=_env(AIR_BRIDGE_CMD=f'{wrapper} --mode local',
                           FAKE_BRIDGE_DIR=str(dump)))

    assert (dump / "ran").exists(), result.stderr
    assert json.loads(result.stdout)["complete"] is True


# ---------------------------------------------------------------- AIR_BRIDGE_BIN


def test_air_bridge_bin_swaps_only_the_executable_name(tmp_path):
    """AIR_BRIDGE_BIN 只换可执行文件名，调用形如 `$BIN nodejs`。"""
    binary, dump = _driver(tmp_path, name="my-bridge")

    result = _run(env=_env(AIR_BRIDGE_BIN="my-bridge", FAKE_BRIDGE_DIR=str(dump)),
                  path_prefix=tmp_path)

    assert (dump / "ran").exists(), result.stderr
    argv = json.loads((dump / "argv.json").read_text(encoding="utf-8"))
    assert Path(argv[0]).name == "my-bridge"
    assert argv[1:] == ["nodejs"]
    assert json.loads(result.stdout)["complete"] is True


# ---------------------------------------------------------------- 默认：内置适配器

# 假 python3：只认默认桥 `python3 -m air.bridge run`。版本探测（`python3 -c …`）
# 直接成功，所以 air_bridge_python 不会去找带版本号的解释器。
_PY_DRIVER = r'''#!__PYTHON__
import json, os, pathlib, sys
dump = pathlib.Path(os.environ["FAKE_BRIDGE_DIR"])
if "-c" in sys.argv:
    sys.exit(0)
(dump / "argv.json").write_text(json.dumps(sys.argv), encoding="utf-8")
(dump / "js.txt").write_text(sys.stdin.read(), encoding="utf-8")
(dump / "ran").write_text("1", encoding="utf-8")
print("__AIR_JSON__" + json.dumps(__PAYLOAD__))
'''


def _fake_python3(tmp_path):
    """Install a fake ``python3`` on PATH; return its dump directory."""
    dump = tmp_path / "dump"
    dump.mkdir()
    binary = tmp_path / "python3"
    binary.write_text(
        _PY_DRIVER.replace("__PYTHON__", sys.executable)
                  .replace("__PAYLOAD__", repr(_PAYLOAD)),
        encoding="utf-8")
    binary.chmod(0o755)
    return dump


def test_with_neither_variable_it_uses_the_builtin_adapter(tmp_path):
    """两者都没设：默认跑仓库自带的适配器，命令形如 `python3 -m air.bridge run`。"""
    dump = _fake_python3(tmp_path)

    result = _run(env=_env(FAKE_BRIDGE_DIR=str(dump)), path_prefix=tmp_path)

    assert (dump / "ran").exists(), result.stderr
    argv = json.loads((dump / "argv.json").read_text(encoding="utf-8"))
    assert Path(argv[0]).name == "python3"
    assert argv[1:] == ["-m", "air.bridge", "run"]
    # 脚本的 JS 仍走 stdin 喂给默认桥。
    assert "taskSpace" in (dump / "js.txt").read_text(encoding="utf-8")
    assert json.loads(result.stdout)["complete"] is True


def test_the_default_bridge_reports_missing_playwright_from_air_bridge(tmp_path):
    """默认桥就是 air.bridge：没装 Playwright 时是它的 NEED_CONFIG + 安装命令，
    不是 shell 的 command not found。"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # 真的解释器（3.10+）当 python3，再用一个 stub 让 playwright 表现为没装：
    # 这样断言的是 air.bridge 自己的错误路径，而不是本机有没有装 Playwright。
    (bin_dir / "python3").symlink_to(sys.executable)
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "playwright.py").write_text(
        'raise ModuleNotFoundError("No module named \'playwright\'")\n', encoding="utf-8")
    env = _env(PATH=f"{bin_dir}{os.pathsep}/usr/bin:/bin", PYTHONPATH=str(stub))

    result = subprocess.run(["bash", str(BRIDGES / "keyword_search.sh"), SEARCH_URL],
                            env=env, capture_output=True, text=True, timeout=60)

    payload = json.loads(result.stdout)
    assert payload["error_class"] == "NEED_CONFIG"
    assert payload["reason"] == "playwright_not_installed"

    direct = subprocess.run(
        ["bash", "-c", '. "$1/bridge_common.sh"; air_bridge_run', "bridge", str(BRIDGES)],
        input="const x = 1;\n", env=env, capture_output=True, text=True, timeout=60)

    assert direct.returncode != 0
    assert "pip install playwright" in direct.stderr
    assert "command not found" not in direct.stderr


def test_a_missing_bridge_says_what_is_missing(tmp_path):
    """显式指定的桥不在 PATH 上：错误信息写明缺什么、两种替代怎么设。"""
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    # 只留系统目录（那里没有那个桥），脚本自己的 mktemp/grep 还能用。
    env = {**_env(AIR_BRIDGE_BIN="no-such-bridge"),
           "PATH": f"{empty}{os.pathsep}/usr/bin:/bin"}

    direct = subprocess.run(
        ["bash", "-c", '. "$1/bridge_common.sh"; air_bridge_run', "bridge", str(BRIDGES)],
        input="const x = 1;\n", env=env, capture_output=True, text=True, timeout=30)

    assert direct.returncode == 127
    assert "AIR_BRIDGE_ERROR" in direct.stderr
    assert "no-such-bridge" in direct.stderr
    assert "AIR_BRIDGE_BIN" in direct.stderr
    assert "AIR_BRIDGE_CMD" in direct.stderr
    assert "README.md" in direct.stderr
    # 同时吐一条带标记的结构化失败，调用方不会只拿到空输出。
    marked = [line for line in direct.stdout.splitlines() if line.startswith("__AIR_JSON__")]
    assert json.loads(marked[-1][len("__AIR_JSON__"):])["reason"] == "bridge_unavailable"


def test_a_missing_bridge_is_reported_by_the_scripts_not_silently_empty(tmp_path):
    """脚本会把 stderr 并进捕获，所以缺桥时它们自己吐出结构化失败。"""
    empty = tmp_path / "empty-bin"
    empty.mkdir()

    result = subprocess.run(
        ["bash", str(BRIDGES / "keyword_search.sh"), SEARCH_URL],
        env={**_env(AIR_BRIDGE_BIN="no-such-bridge"),
             "PATH": f"{empty}{os.pathsep}/usr/bin:/bin"},
        capture_output=True, text=True, timeout=30)

    payload = json.loads(result.stdout)
    assert payload["error_class"] == "UPSTREAM_BROKEN"
    assert payload["reason"] == "bridge_unavailable"


# ---------------------------------------------------------------- 语法


def test_every_bridge_script_parses_under_the_system_bash():
    """所有脚本全部 `bash -n` 通过（macOS 自带 bash 3.2 兼容）。"""
    assert len(SCRIPTS) == 23, [path.name for path in SCRIPTS]
    for script in SCRIPTS:
        completed = subprocess.run(["bash", "-n", str(script)],
                                   capture_output=True, text=True, timeout=30)
        assert completed.returncode == 0, f"{script.name}: {completed.stderr}"