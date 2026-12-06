import subprocess
from pathlib import Path


PATTERN = ("auth" + "_token|web" + "_session|tt" + "wid|ms" + "Token|"
           + "s_v" + "_web_id|ct" + "0=")
ROOT = Path(__file__).resolve().parents[2]


def _run(*args):
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True)


def _worktree_files():
    # -z：NUL 分隔且不转义中文/特殊文件名；否则 git ls-files 会把中文名
    # 八进制转义加引号，git grep -- <带引号名> 找不到文件而静默跳过。
    result = _run("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    assert result.returncode == 0, result.stderr
    return [p for p in result.stdout.split("\0") if p]


def test_gitgrep_finds_no_credential_material_in_air_files():
    scoped = [path for path in _worktree_files() if path.startswith("air/")]
    result = _run("git", "grep", "--no-index", "-nE", PATTERN, "--", *scoped)
    assert result.returncode == 1, result.stdout + result.stderr


def test_gitgrep_finds_no_credential_material_in_worktree():
    """全仓代码与文档不许出现敏感凭据字样（测试目录与抖音游客 ttwid 注册工具除外）。"""
    allowed = {"everything_distill/ingest/cn_platforms.py"}
    scoped = [path for path in _worktree_files()
              if not path.startswith("tests/") and path not in allowed]
    result = _run("git", "grep", "--no-index", "-nE", PATTERN, "--", *scoped)
    assert result.returncode == 1, result.stdout + result.stderr


def test_credential_paths_are_gitignored():
    for path in ("credentials/fake.json", "fake.cred.json"):
        result = _run("git", "check-ignore", "-q", "--", path)
        assert result.returncode == 0, path


def test_everything_distill_has_no_dependency_on_air():
    """everything_distill 独立：everything_distill/ 里不许出现任何对 air 的 import。"""
    result = _run("git", "grep", "-nE", r"^[[:space:]]*(from|import)[[:space:]]+air\b|air\.",
                  "--", "everything_distill")
    assert result.returncode == 1, result.stdout
