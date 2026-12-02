import subprocess
from pathlib import Path


PATTERN = ("auth" + "_token|web" + "_session|tt" + "wid|ms" + "Token|"
           + "s_v" + "_web_id|ct" + "0=")
ROOT = Path(__file__).resolve().parents[2]


def _run(*args):
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True)


def _worktree_files():
    result = _run("git", "ls-files", "--cached", "--others", "--exclude-standard")
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


def test_gitgrep_finds_no_credential_material_in_air_files():
    scoped = [path for path in _worktree_files() if path.startswith("air/")]
    result = _run("git", "grep", "--no-index", "-nE", PATTERN, "--", *scoped)
    assert result.returncode == 1, result.stdout + result.stderr


GREP_BASELINE = "8c194d1"


def _path_and_text(line):
    """``path:line:content`` → ``(path, content)``：行号不参与比较。

    基线比较的是「有没有新增凭据物料」，不是「同一行是不是还停在第几行」。文档里在命中
    行上方插一段说明就会让整篇行号位移，旧写法（整行比较）会把这种位移误判成新增命中。
    丢行号后仍然抓得住新增物料与新增重复行（按 (path, content) 计数比较，多一处就多一条）。

    ``git grep <tree>`` 的输出多一段树名前缀（``8c194d1:path:line:content``），先剥掉它。
    """
    parts = line.split(":")
    if parts and parts[0] == GREP_BASELINE:
        parts = parts[1:]
    if len(parts) < 3:
        return (line, "")
    return (parts[0], ":".join(parts[2:]))


def test_gitgrep_adds_no_hits_to_the_phase_one_baseline():
    from collections import Counter

    current = _run("git", "grep", "--no-index", "-nE", PATTERN, "--", *_worktree_files())
    assert current.returncode in (0, 1), current.stderr
    baseline = _run("git", "grep", "-nE", PATTERN, "8c194d1", "--", ".")
    assert baseline.returncode in (0, 1), baseline.stderr
    baseline_hits = Counter(_path_and_text(line) for line in baseline.stdout.splitlines())
    current_hits = Counter(_path_and_text(line) for line in current.stdout.splitlines())
    added = current_hits - baseline_hits
    assert not added, "\n".join(f"{path}:{text} (+{count})"
                                for (path, text), count in sorted(added.items()))


def test_credential_paths_are_gitignored():
    for path in ("credentials/fake.json", "fake.cred.json"):
        result = _run("git", "check-ignore", "-q", "--", path)
        assert result.returncode == 0, path


ED_ZERO_DRIFT_BASELINE = "8c194d1"
# D1 拆分批次（t_2ba03052）是唯一一次被允许动 ed/ 行为代码的批次，且只许动
# ed/ingest/base.py 的 X 分支（把 AIR 依赖拆回 ed 自己的三镜像回退）。
# 2026-12-02 决定：生成署名的品牌串由 everything-distill 改为 AIR，
# 落在 ed/render/brief.py 与 ed/render/document.py 的纯文案行（无逻辑改动）。
ALLOWED_ED_DRIFT = {
    "ed/ingest/base.py",
    "ed/render/brief.py",
    "ed/render/document.py",
}


def test_protected_ed_tree_only_drifts_at_the_one_place_the_d1_card_allowed():
    """ed 「零改动」的护栏。

    原断言是 `git diff --exit-code 8c194d1 -- ed`（ed 必须逐字节等于一期基线）。
    D1 拆分批次被明确授权改 ed/ingest/base.py 的 X 分支，所以断言收窄成：ed 除了
    这一处以外仍然逐字节等于基线。再往 ed 里加别的改动，这条会立刻红。
    """
    drift = _run("git", "diff", "--name-only", "--exit-code",
                 ED_ZERO_DRIFT_BASELINE, "--", "ed")
    assert drift.returncode in (0, 1), drift.stderr
    assert set(drift.stdout.splitlines()) <= ALLOWED_ED_DRIFT, drift.stdout
    status = _run("git", "status", "--porcelain", "--", "ed")
    assert status.stdout == "", status.stdout


def test_ed_has_no_dependency_on_air():
    """ed 独立：ed/ 里不许出现任何对 air 的 import（D1 拆分后的硬约束）。"""
    result = _run("git", "grep", "-nE", r"^[[:space:]]*(from|import)[[:space:]]+air\b|air\.",
                  "--", "ed")
    assert result.returncode == 1, result.stdout
