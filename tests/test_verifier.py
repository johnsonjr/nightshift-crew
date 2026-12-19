"""Tests for the Verifier (no network, no real pytest run, no real git)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import crew.verifier as verifier
from crew.fixer import REPO_PATHS
from crew.queue import QueueItem, WorkQueue
from crew.verifier import (
    BASELINES,
    TEST_COMMANDS,
    _safe_key_fragment,
    parse_passed_count,
    verify_one,
)


@pytest.fixture
def queue(tmp_path):
    q = WorkQueue(tmp_path / "queue.db")
    yield q
    q.close()


@pytest.fixture
def evidence_dir(tmp_path, monkeypatch):
    """Redirect the evidence directory into tmp_path for every test."""
    d = tmp_path / "evidence"
    monkeypatch.setattr(verifier, "EVIDENCE_DIR", d)
    return d


def make_item(key="CLICK-1234567890", repo="johnsonjr/click", file="src/app.py",
              line=42, message="Refactor this function"):
    return QueueItem(
        issue_key=key,
        repo=repo,
        rule="python:S1234",
        file=file,
        line=line,
        severity="MAJOR",
        message=message,
    )


def enqueue_with_status(queue, item, status):
    queue.enqueue(item)
    if status != "queued":
        queue.set_status(item.issue_key, status)
    return item


def verdict_for(evidence_dir, key):
    path = evidence_dir / f"verdict-{_safe_key_fragment(key)}.json"
    assert path.exists(), f"verdict file {path} was not written"
    return json.loads(path.read_text())


class FakeGit:
    """Records invocations; returns canned diff/name-only results."""

    def __init__(self, changed_files=("src/app.py",), diff_output=None, rc=0):
        self.calls = []
        self.changed_files = list(changed_files)
        self.rc = rc
        if diff_output is None:
            if self.changed_files:
                f = self.changed_files[0]
                self.diff_output = (
                    f"diff --git a/{f} b/{f}\n"
                    f"--- a/{f}\n+++ b/{f}\n@@ -1 +1 @@\n-old\n+new\n"
                )
            else:
                self.diff_output = ""
        else:
            self.diff_output = diff_output

    def __call__(self, argv, cwd=None):
        self.calls.append({"argv": list(argv), "cwd": cwd})
        if list(argv) == ["diff", "--name-only"]:
            out = "\n".join(self.changed_files) + ("\n" if self.changed_files else "")
            return subprocess.CompletedProcess(argv, self.rc, out, "")
        if list(argv) == ["diff"]:
            return subprocess.CompletedProcess(argv, self.rc, self.diff_output, "")
        return subprocess.CompletedProcess(argv, 1, "", f"unexpected git call: {argv}")


class FakeRunner:
    """Records invocations and returns a canned pytest summary."""

    def __init__(self, returncode=0, passed=None, stdout=None):
        self.calls = []
        self.returncode = returncode
        if stdout is None and passed is not None:
            stdout = f"===== {passed} passed in 42.0s =====\n"
        self.stdout = stdout if stdout is not None else ""

    def __call__(self, argv, cwd=None, timeout=None):
        self.calls.append({"argv": list(argv), "cwd": cwd, "timeout": timeout})
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, "")


class TestConstants:
    def test_baselines(self):
        assert BASELINES == {"johnsonjr/click": 2681, "johnsonjr/requests": 619}

    def test_test_commands_are_argv_lists_with_tilde_venv(self):
        assert TEST_COMMANDS["johnsonjr/click"] == [
            "~/nightshift/venvs/click/bin/python", "-m", "pytest", "-q",
        ]
        assert TEST_COMMANDS["johnsonjr/requests"] == [
            "~/nightshift/venvs/requests/bin/python", "-m", "pytest", "-q",
        ]

    def test_repo_paths_cover_test_commands_and_baselines(self):
        assert set(REPO_PATHS) == set(TEST_COMMANDS) == set(BASELINES)


class TestParsePassedCount:
    def test_parses_summary_line(self):
        assert parse_passed_count("===== 2681 passed in 42.0s =====\n") == 2681

    def test_returns_none_without_summary(self):
        assert parse_passed_count("no tests ran in 0.01s\n") is None


class TestVerifyOne:
    def test_missing_item_returns_found_zero(self, queue, tmp_path, evidence_dir):
        result = verify_one(queue, "NOPE", tmp_path, runner=FakeRunner(), git=FakeGit())
        assert result == {"found": 0}

    def test_wrong_status_changes_nothing(self, queue, tmp_path, evidence_dir):
        enqueue_with_status(queue, make_item(), status="attempted")
        runner, git = FakeRunner(), FakeGit()
        result = verify_one(queue, "CLICK-1234567890", tmp_path,
                            runner=runner, git=git)
        assert result == {"found": 1, "verified": 0, "reason": "status"}
        assert queue.get("CLICK-1234567890").status == "attempted"
        assert runner.calls == []
        assert git.calls == []
        assert not evidence_dir.exists()

    def test_happy_path_tests_run_to_verified(self, queue, tmp_path, evidence_dir):
        enqueue_with_status(queue, make_item(), status="tests_run")
        runner = FakeRunner(returncode=0, passed=2681)
        git = FakeGit(changed_files=["src/app.py"])
        result = verify_one(queue, "CLICK-1234567890", tmp_path,
                            runner=runner, git=git)

        assert result["found"] == 1
        assert result["verified"] == 1
        assert result["issue_key"] == "CLICK-1234567890"
        assert result["failed_checks"] == []
        assert queue.get("CLICK-1234567890").status == "verified"

        # git ran in the checkout; the venv argv was expanded, cwd=checkout,
        # and the 1800s timeout was passed.
        checkout = str(tmp_path / REPO_PATHS["johnsonjr/click"])
        assert [c["argv"] for c in git.calls] == [["diff"], ["diff", "--name-only"]]
        assert all(c["cwd"] == checkout for c in git.calls)
        assert runner.calls[0]["argv"] == [
            os.path.expanduser("~/nightshift/venvs/click/bin/python"),
            "-m", "pytest", "-q",
        ]
        assert runner.calls[0]["cwd"] == checkout
        assert runner.calls[0]["timeout"] == 1800

        verdict = verdict_for(evidence_dir, "CLICK-1234567890")
        assert verdict["issue_key"] == "CLICK-1234567890"
        assert verdict["repo"] == "johnsonjr/click"
        assert verdict["file"] == "src/app.py"
        assert verdict["passed"] == 2681
        assert verdict["baseline"] == 2681
        assert all(ok is True for ok in verdict["checks"].values())
        assert verdict["last_output_lines"]

    def test_extra_changed_file_fails(self, queue, tmp_path, evidence_dir):
        enqueue_with_status(queue, make_item(), status="tests_run")
        git = FakeGit(changed_files=["src/app.py", "src/other.py"])
        result = verify_one(queue, "CLICK-1234567890", tmp_path,
                            runner=FakeRunner(returncode=0, passed=2681), git=git)
        assert result["verified"] == 0
        assert "single_file_changed" in result["failed_checks"]
        assert queue.get("CLICK-1234567890").status == "failed"
        verdict = verdict_for(evidence_dir, "CLICK-1234567890")
        assert verdict["checks"]["single_file_changed"] is False

    def test_suppression_marker_in_diff_fails(self, queue, tmp_path, evidence_dir):
        enqueue_with_status(queue, make_item(), status="tests_run")
        git = FakeGit(
            changed_files=["src/app.py"],
            diff_output=(
                "diff --git a/src/app.py b/src/app.py\n"
                "--- a/src/app.py\n+++ b/src/app.py\n"
                "@@ -1 +1 @@\n-old\n+value  # noqa: E501\n"
            ),
        )
        result = verify_one(queue, "CLICK-1234567890", tmp_path,
                            runner=FakeRunner(returncode=0, passed=2681), git=git)
        assert result["verified"] == 0
        assert "no_suppression" in result["failed_checks"]
        assert queue.get("CLICK-1234567890").status == "failed"

    def test_empty_diff_fails(self, queue, tmp_path, evidence_dir):
        enqueue_with_status(queue, make_item(), status="tests_run")
        git = FakeGit(changed_files=[], diff_output="")
        result = verify_one(queue, "CLICK-1234567890", tmp_path,
                            runner=FakeRunner(returncode=0, passed=2681), git=git)
        assert result["verified"] == 0
        assert "diff_nonempty" in result["failed_checks"]
        assert queue.get("CLICK-1234567890").status == "failed"

    def test_test_exit_nonzero_fails(self, queue, tmp_path, evidence_dir):
        enqueue_with_status(queue, make_item(), status="tests_run")
        runner = FakeRunner(returncode=1, passed=2681)
        result = verify_one(queue, "CLICK-1234567890", tmp_path,
                            runner=runner, git=FakeGit())
        assert result["verified"] == 0
        assert "tests_pass" in result["failed_checks"]
        assert queue.get("CLICK-1234567890").status == "failed"

    def test_passed_below_baseline_fails_even_on_exit_zero(self, queue, tmp_path, evidence_dir):
        enqueue_with_status(queue, make_item(), status="tests_run")
        runner = FakeRunner(returncode=0, passed=2680)
        result = verify_one(queue, "CLICK-1234567890", tmp_path,
                            runner=runner, git=FakeGit())
        assert result["verified"] == 0
        assert "tests_pass" in result["failed_checks"]
        assert queue.get("CLICK-1234567890").status == "failed"
        verdict = verdict_for(evidence_dir, "CLICK-1234567890")
        assert verdict["passed"] == 2680
        assert verdict["baseline"] == 2681
        assert verdict["checks"]["tests_pass"] is False

    def test_malicious_issue_key_gets_safe_verdict_filename(self, queue, tmp_path, evidence_dir):
        enqueue_with_status(queue, make_item(key="../../etc/passwd"), status="tests_run")
        result = verify_one(queue, "../../etc/passwd", tmp_path,
                            runner=FakeRunner(returncode=0, passed=2681),
                            git=FakeGit())
        assert result["verified"] == 1
        assert result["issue_key"] == "../../etc/passwd"  # queue identity untouched

        names = sorted(p.name for p in evidence_dir.iterdir())
        assert names == ["verdict-------etc-passwd.json"]
        assert "/" not in names[0]
        assert ".." not in names[0]
        assert not (tmp_path / "etc").exists()
        verdict = verdict_for(evidence_dir, "../../etc/passwd")
        assert verdict["issue_key"] == "../../etc/passwd"
