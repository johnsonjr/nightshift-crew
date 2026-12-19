"""Tests for the Fixer (no network, no real tirion, no real git)."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.fixer import REPO_PATHS, _write_text, build_command, build_prompt, fix_one
from crew.queue import QueueItem, WorkQueue


@pytest.fixture
def queue(tmp_path):
    q = WorkQueue(tmp_path / "queue.db")
    yield q
    q.close()


def make_item(key="CLICK-1234567890", repo="johnsonjr/click", rule="python:S1234",
              file="src/app.py", line=42, message="Refactor this function"):
    return QueueItem(
        issue_key=key,
        repo=repo,
        rule=rule,
        file=file,
        line=line,
        severity="MAJOR",
        message=message,
    )


class TestRepoPaths:
    def test_maps_known_repos_to_checkout_dirs(self):
        assert REPO_PATHS == {
            "johnsonjr/click": "click",
            "johnsonjr/requests": "requests",
        }


class TestWriteText:
    def test_refuses_path_escaping_base_dir(self, tmp_path):
        base_dir = tmp_path / "evidence"
        outside = tmp_path / "outside" / "escape.log"
        with pytest.raises(ValueError):
            _write_text(outside, "boom", base_dir)
        assert not outside.exists()

    def test_writes_inside_base_dir(self, tmp_path):
        base_dir = tmp_path / "evidence"
        target = base_dir / "run.log"
        _write_text(target, "ok", base_dir)
        assert target.read_text() == "ok"


class TestBuildPrompt:
    def test_names_rule_file_line_and_message(self):
        prompt = build_prompt(make_item())
        assert "python:S1234" in prompt
        assert "src/app.py" in prompt
        assert "Line: 42" in prompt
        assert "Refactor this function" in prompt

    def test_contains_safety_instructions(self):
        prompt = build_prompt(make_item())
        assert "Do not run tests" in prompt
        assert "Fix only this one issue" in prompt
        assert "Modify only the file listed above" in prompt
        assert "Do not add suppression comments" in prompt
        assert "Do not commit" in prompt
        assert "Do not use web search or any network tool" in prompt

    def test_prompt_directs_shell_file_reads(self):
        prompt = build_prompt(make_item())
        assert (
            "- Read files using shell commands such as cat or sed; "
            "do not use the read_slice tool." in prompt
        )

    def test_prompt_constraints_minimal_direct_shell_edits(self):
        prompt = build_prompt(make_item())
        assert "Make the smallest change that resolves the issue." in prompt
        assert "Edit the file directly; do not explore unrelated files." in prompt
        assert (
            "Use only simple shell commands; "
            "no command substitution or inline code." in prompt
        )

    def test_file_level_issue_is_described_as_such(self):
        prompt = build_prompt(make_item(line=0))
        assert "file-level" in prompt
        assert "Line: 0" not in prompt


class TestBuildCommand:
    def test_argv_contains_required_flags(self):
        argv = build_command(make_item(), "/tmp/evidence.log")
        assert argv[0] == "tirion"
        assert "--prompt-permission-mode" in argv
        assert "fail-on-ask" in argv
        assert "z-ai/glm-5.3-flash" in argv
        assert "--format" in argv
        assert "result-json" in argv
        assert "--build-provider-profile" in argv
        assert "nvidia-free" in argv
        assert "--mode" in argv
        assert "build" in argv
        assert "--timeout" in argv
        assert "900" in argv

    def test_prompt_is_embedded_in_argv(self):
        item = make_item()
        argv = build_command(item, "/tmp/evidence.log")
        assert argv[argv.index("--prompt") + 1] == build_prompt(item)


class FakeGit:
    """Records invocations; returns canned results keyed by first argv word."""

    def __init__(self, branch_rc=0, diff_rc=0, diff_output="diff --git a/x b/x\n",
                 main_rc=0):
        self.calls = []
        self.branch_rc = branch_rc
        self.main_rc = main_rc
        self.diff_rc = diff_rc
        self.diff_output = diff_output

    def __call__(self, argv, cwd=None):
        self.calls.append({"argv": list(argv), "cwd": cwd})
        if argv[0] == "checkout":
            rc = self.main_rc if argv[1:] == ["main"] else self.branch_rc
            return subprocess.CompletedProcess(argv, rc, "", "")
        if argv[0] == "diff":
            return subprocess.CompletedProcess(argv, self.diff_rc, self.diff_output, "")
        return subprocess.CompletedProcess(argv, 1, "", f"unexpected git call: {argv}")


class FakeRunner:
    """Records invocations and optionally observes queue state while running."""

    def __init__(self, returncode=0, stdout="{}", stderr="", on_run=None):
        self.calls = []
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.on_run = on_run

    def __call__(self, argv, cwd=None, timeout=None):
        self.calls.append({"argv": list(argv), "cwd": cwd, "timeout": timeout})
        if self.on_run is not None:
            self.on_run()
        return subprocess.CompletedProcess(
            argv, self.returncode, self.stdout, self.stderr
        )


class TestFixOne:
    def test_empty_queue_claims_zero(self, queue, tmp_path):
        result = fix_one(queue, tmp_path, runner=FakeRunner(), git=FakeGit())
        assert result == {"claimed": 0}

    def test_success_moves_queued_to_attempted_to_tests_run(self, queue, tmp_path):
        queue.enqueue(make_item())
        seen = {}

        def observe():
            # The item must already be attempted while the runner executes.
            seen["status_during_run"] = queue.get("CLICK-1234567890").status

        runner = FakeRunner(on_run=observe)
        git = FakeGit()
        result = fix_one(queue, tmp_path, runner=runner, git=git)

        assert seen["status_during_run"] == "attempted"
        assert result["claimed"] == 1
        assert result["tests_run"] == 1
        assert result["failed"] == 0
        assert result["issue_key"] == "CLICK-1234567890"
        assert result["branch"] == "crew/CLICK-1234567890"
        assert queue.get("CLICK-1234567890").status == "tests_run"

        # Checkout is reset to main first, then the fix branch is created
        # there; runner ran there with a timeout.
        checkout = str(tmp_path / REPO_PATHS["johnsonjr/click"])
        assert git.calls[0]["argv"] == ["checkout", "main"]
        assert git.calls[0]["cwd"] == checkout
        assert git.calls[1]["argv"] == ["checkout", "-b", "crew/CLICK-1234567890"]
        assert git.calls[1]["cwd"] == checkout
        assert runner.calls[0]["argv"][0] == "tirion"
        assert runner.calls[0]["cwd"] == checkout
        assert runner.calls[0]["timeout"] == 960

    def test_checkout_main_failure_moves_to_failed(self, queue, tmp_path):
        queue.enqueue(make_item())
        runner = FakeRunner()
        git = FakeGit(main_rc=1)
        result = fix_one(queue, tmp_path, runner=runner, git=git)

        assert result["claimed"] == 1
        assert result["tests_run"] == 0
        assert result["failed"] == 1
        assert queue.get("CLICK-1234567890").status == "failed"
        # Only the main checkout was attempted; no branch, no runner.
        assert git.calls == [{"argv": ["checkout", "main"], "cwd": str(tmp_path / REPO_PATHS["johnsonjr/click"])}]
        assert runner.calls == []

    def test_runner_failure_moves_to_failed(self, queue, tmp_path):
        queue.enqueue(make_item())
        runner = FakeRunner(returncode=1, stderr="boom")
        result = fix_one(queue, tmp_path, runner=runner, git=FakeGit())
        assert result["claimed"] == 1
        assert result["tests_run"] == 0
        assert result["failed"] == 1
        assert queue.get("CLICK-1234567890").status == "failed"

    def test_empty_diff_moves_to_failed(self, queue, tmp_path):
        queue.enqueue(make_item())
        runner = FakeRunner(returncode=0, stdout="{}")
        git = FakeGit(diff_output="")
        result = fix_one(queue, tmp_path, runner=runner, git=git)
        assert result["claimed"] == 1
        assert result["tests_run"] == 0
        assert result["failed"] == 1
        assert queue.get("CLICK-1234567890").status == "failed"

    def test_evidence_files_captured(self, queue, tmp_path):
        queue.enqueue(make_item())
        runner = FakeRunner(returncode=0, stdout="OUT", stderr="ERR")
        fix_one(queue, tmp_path, runner=runner, git=FakeGit())
        evidence = tmp_path / "evidence"
        assert (evidence / "CLICK-1234567890-stdout.log").read_text() == "OUT"
        assert (evidence / "CLICK-1234567890-stderr.log").read_text() == "ERR"

    def test_malicious_issue_key_is_sanitized(self, queue, tmp_path):
        queue.enqueue(make_item(key="../../etc/passwd"))
        runner = FakeRunner(returncode=0, stdout="OUT", stderr="ERR")
        git = FakeGit()
        result = fix_one(queue, tmp_path, runner=runner, git=git)

        # Each '/' becomes '-', so the branch and filenames can never
        # traverse out of the evidence dir or the crew/ namespace.
        assert result["branch"] == "crew/------etc-passwd"
        assert git.calls[1]["argv"] == ["checkout", "-b", "crew/------etc-passwd"]

        evidence = tmp_path / "evidence"
        assert (evidence / "------etc-passwd-stdout.log").read_text() == "OUT"
        assert (evidence / "------etc-passwd-stderr.log").read_text() == "ERR"
        assert not (tmp_path / "etc").exists()
        assert sorted(p.name for p in evidence.iterdir()) == [
            "------etc-passwd-stderr.log",
            "------etc-passwd-stdout.log",
        ]

        # The queue identity itself is never rewritten.
        assert queue.get("../../etc/passwd").status == "tests_run"
