"""Exercise the delivery workflow CLIs with local files and local commands."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def run_script(tmp_path, name, *args):
    return subprocess.run(
        [sys.executable, "-B", SCRIPTS / f"{name}.py", *args],
        cwd=tmp_path, capture_output=True, text=True, timeout=15,
    )


@pytest.mark.parametrize(("name", "required_arg"), [
    ("archive_delivery", "--card"),
    ("check_citations", "--claims"),
    ("transcript_run", "--ledger"),
    ("update_checklist", "--upstream"),
])
def test_scripts_reject_missing_arguments(tmp_path, name, required_arg):
    result = run_script(tmp_path, name)
    assert result.returncode == 2
    assert required_arg in result.stderr
    assert not list(tmp_path.iterdir())


def test_archive_copies_bundle_and_refuses_to_overwrite_it(tmp_path):
    card = tmp_path / "review.md"
    card.write_text("Reviewed card\n", encoding="utf-8")
    artifact = tmp_path / "transcript.txt"
    artifact.write_text("Reviewed transcript\n", encoding="utf-8")
    index = tmp_path / "INDEX.md"
    index.write_text("# Existing index\n", encoding="utf-8")
    library = tmp_path / "library"
    target = library / "episode"
    args = ("--library", library, "--slug", "episode", "--card", card,
            "--artifact", artifact, "--index", index)

    result = run_script(tmp_path, "archive_delivery", *args)
    assert result.returncode == 0, result.stderr
    entry = json.loads(result.stdout)
    assert entry["path"] == str(target)
    assert entry["files"] == ["CARD.md", "transcript.txt"]
    assert (target / "CARD.md").read_bytes() == card.read_bytes()
    assert (target / artifact.name).read_bytes() == artifact.read_bytes()
    archived_index = index.read_bytes()
    assert archived_index.decode().splitlines() == [
        "# Existing index", "", "- episode: CARD.md, transcript.txt",
    ]

    card.write_text("Replacement card\n", encoding="utf-8")
    artifact.write_text("Replacement transcript\n", encoding="utf-8")
    retry = run_script(tmp_path, "archive_delivery", *args)
    assert retry.returncode == 2
    assert "refusing to overwrite" in retry.stderr
    assert (target / "CARD.md").read_bytes() == b"Reviewed card\n"
    assert (target / artifact.name).read_bytes() == b"Reviewed transcript\n"
    assert index.read_bytes() == archived_index


@pytest.mark.parametrize("with_errors", [False, True], ids=["matched", "mixed"])
def test_check_citations_reports_matches_and_invalid_rows(tmp_path, with_errors):
    source = tmp_path / "source.txt"
    source.write_text("A saved passage from the interview.", encoding="utf-8")
    claims = tmp_path / "claims.jsonl"
    rows = [json.dumps({"id": "hit", "quote": "saved passage"})]
    if with_errors:
        rows.extend([json.dumps({"id": "miss", "quote": "different words"}), "{bad json"])
    claims.write_text("\n".join(rows), encoding="utf-8")
    out = tmp_path / "reports" / "citations.json"

    result = run_script(tmp_path, "check_citations", "--source", source, "--claims", claims, "--out", out)
    assert result.returncode == (2 if with_errors else 0), result.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert json.loads(result.stdout) == report
    assert report["claims"] == len(rows)
    assert report["matched"] == 1
    assert report["passed"] is (not with_errors)
    if with_errors:
        missing, invalid = report["unmatched"]
        assert (missing["id"], missing["line"], missing["matched"]) == ("miss", 2, False)
        assert invalid["line"] == 3
        assert invalid["error"].startswith("invalid_json")
    else:
        assert report["unmatched"] == []


@pytest.mark.parametrize("child_rc", [0, 7], ids=["success", "failure"])
def test_update_checklist_records_child_result(tmp_path, child_rc):
    upstream = tmp_path / "saved.txt"
    adapted = tmp_path / "adapted.txt"
    upstream.write_text("original", encoding="utf-8")
    adapted.write_text("adaptation", encoding="utf-8")
    out = tmp_path / "reports" / "checklist.json"
    argv = [sys.executable, "-c", f"import sys; print(sys.argv[1]); sys.exit({child_rc})", "two words"]

    result = run_script(tmp_path, "update_checklist", "--upstream", upstream, "--adapted", adapted,
                        "--tests", shlex.join(argv), "--out", out)
    assert result.returncode == (0 if child_rc == 0 else 2), result.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert json.loads(result.stdout) == report
    assert report["passed"] is (child_rc == 0)
    check, = report["checks"]
    assert check["argv"] == argv
    assert check["returncode"] == child_rc
    assert check["stdout_tail"] == "two words\n"


@pytest.mark.parametrize("child_rc", [0, 7], ids=["success", "failure"])
def test_transcript_appends_command_outcome(tmp_path, child_rc):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text('{"channel":"previous"}\n', encoding="utf-8")
    code = f"import sys; print('text'); print('diagnostic', file=sys.stderr); sys.exit({child_rc})"
    result = run_script(tmp_path, "transcript_run", "--health", tmp_path / "health.json",
                        "--ledger", ledger, "--channel", "local", "--", sys.executable, "-c", code)
    assert result.returncode == (0 if child_rc == 0 else 1), result.stderr
    previous, record = map(json.loads, ledger.read_text(encoding="utf-8").splitlines())
    assert previous == {"channel": "previous"}
    assert record == json.loads(result.stdout)
    assert record["channel"] == "local"
    assert record["status"] == ("ok" if child_rc == 0 else "failed")
    assert record["returncode"] == child_rc
    assert record["stdout_chars"] == len("text\n")
    assert record["stderr_tail"] == "diagnostic\n"


def test_transcript_cooldown_blocks_child_before_execution(tmp_path):
    health = tmp_path / "health.json"
    health.write_text(json.dumps({"local": {"cooldown_until": "9999-01-01T00:00:00+00:00"}}),
                      encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    result = run_script(tmp_path, "transcript_run", "--health", health, "--ledger", ledger,
                        "--channel", "local", "--", sys.executable, "-c",
                        "from pathlib import Path; Path('child-started').touch()")
    assert result.returncode == 1, result.stderr
    record = json.loads(ledger.read_text(encoding="utf-8"))
    assert record["status"] == "preflight_blocked"
    assert record["preflight"]["cooling"] is True
    assert record["returncode"] is None
    assert not (tmp_path / "child-started").exists()


# ---------------------------------------------------------------- T2 余部：逐脚本补面

def test_check_citations_refuses_an_empty_claims_file(tmp_path):
    """空 claims 不是「全部通过」：非 0 + 明确警告，报告里也不写 passed。"""
    source = tmp_path / "source.txt"
    source.write_text("A saved passage from the interview.", encoding="utf-8")
    claims = tmp_path / "claims.jsonl"
    claims.write_text("\n\n   \n", encoding="utf-8")
    out = tmp_path / "citations.json"

    result = run_script(tmp_path, "check_citations", "--source", source,
                        "--claims", claims, "--out", out)

    assert result.returncode == 2, result.stderr
    assert "WARNING" in result.stderr
    assert "no claims to check" in result.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["claims"] == 0
    assert report["passed"] is False
    assert "no claims to check" in report["warning"]
    assert json.loads(result.stdout) == report


def test_check_citations_overwrites_a_previous_report_deterministically(tmp_path):
    """已有报告是常态产物：重跑直接覆盖，内容以最后一次为准。"""
    source = tmp_path / "source.txt"
    source.write_text("A saved passage from the interview.", encoding="utf-8")
    out = tmp_path / "citations.json"
    out.write_text('{"stale": true}\n', encoding="utf-8")

    claims = tmp_path / "claims.jsonl"
    claims.write_text(json.dumps({"id": "hit", "quote": "saved passage"}), encoding="utf-8")
    first = run_script(tmp_path, "check_citations", "--source", source,
                       "--claims", claims, "--out", out)

    claims.write_text(json.dumps({"id": "miss", "quote": "different words"}), encoding="utf-8")
    second = run_script(tmp_path, "check_citations", "--source", source,
                        "--claims", claims, "--out", out)

    assert first.returncode == 0
    assert second.returncode == 2
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["matched"] == 0
    assert report["claims"] == 1
    assert "stale" not in report


def test_archive_delivery_rejects_a_missing_input_file(tmp_path):
    index = tmp_path / "INDEX.md"
    index.write_text("# Existing index\n", encoding="utf-8")
    result = run_script(tmp_path, "archive_delivery", "--library", tmp_path / "library",
                        "--slug", "episode", "--card", tmp_path / "nope.md",
                        "--index", index)
    assert result.returncode == 2
    assert "input file(s) not found" in result.stderr
    assert not (tmp_path / "library").exists()
    assert index.read_bytes() == b"# Existing index\n"


def test_archive_delivery_rejects_a_slug_that_escapes_the_library(tmp_path):
    card = tmp_path / "review.md"
    card.write_text("Reviewed card\n", encoding="utf-8")
    index = tmp_path / "INDEX.md"
    index.write_text("# Existing index\n", encoding="utf-8")
    for slug in ("../escape", "a/b"):
        result = run_script(tmp_path, "archive_delivery", "--library", tmp_path / "library",
                            "--slug", slug, "--card", card, "--index", index)
        assert result.returncode == 2, slug
        assert "single safe directory name" in result.stderr
    assert not (tmp_path / "library").exists()


def test_update_checklist_rejects_a_missing_upstream_file(tmp_path):
    adapted = tmp_path / "adapted.txt"
    adapted.write_text("adaptation", encoding="utf-8")
    out = tmp_path / "reports" / "checklist.json"
    result = run_script(tmp_path, "update_checklist", "--upstream", tmp_path / "nope.txt",
                        "--adapted", adapted, "--tests", "true", "--out", out)
    assert result.returncode == 2
    assert "saved source file" in result.stderr
    assert not out.exists()


def test_update_checklist_overwrites_a_previous_report(tmp_path):
    upstream = tmp_path / "saved.txt"
    adapted = tmp_path / "adapted.txt"
    upstream.write_text("original", encoding="utf-8")
    adapted.write_text("adaptation", encoding="utf-8")
    out = tmp_path / "checklist.json"
    out.write_text('{"checks": []}\n', encoding="utf-8")

    result = run_script(tmp_path, "update_checklist", "--upstream", upstream,
                        "--adapted", adapted, "--tests", "true", "--out", out)

    assert result.returncode == 0, result.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert len(report["checks"]) == 1
    assert report["passed"] is True


def test_transcript_appends_to_an_existing_ledger_without_dropping_history(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text('{"channel":"first"}\n{"channel":"second"}\n', encoding="utf-8")

    result = run_script(tmp_path, "transcript_run", "--health", tmp_path / "health.json",
                        "--ledger", ledger, "--channel", "local", "--",
                        sys.executable, "-c", "print('text')")

    assert result.returncode == 0, result.stderr
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert [row["channel"] for row in rows] == ["first", "second", "local"]


def test_transcript_run_rejects_a_call_without_a_command(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    result = run_script(tmp_path, "transcript_run", "--health", tmp_path / "health.json",
                        "--ledger", ledger, "--channel", "local", "--")
    assert result.returncode == 2
    assert "append the transcript command after --" in result.stderr
    assert not ledger.exists()
