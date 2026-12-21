"""Tests for the Fixer (no network, no real tirion, no real git)."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import crew.fixer as fixer
from crew.fixer import REPO_PATHS, _write_text, build_command, build_prompt, fix_one
from crew.queue import QueueItem, WorkQueue


@pytest.fixture
def queue(tmp_path):
    q = WorkQueue(tmp_path / "queue.db", allowed_root=tmp_path)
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
    """Record Git calls and return results for each preflight and scope check."""

    def __init__(self, *, main_rc=0, branch_rc=0, preflight=(0, ""), results=None):
        self.calls = []
        self.preflight = preflight
        self.results = {
            ("diff",): (0, "diff --git a/src/app.py b/src/app.py\n"),
            ("diff", "--name-only"): (0, "src/app.py\n"),
            ("diff", "--cached", "--name-only"): (0, ""),
            ("status", "--porcelain"): (0, " M src/app.py\n"),
        }
        self.results.update(results or {})
        self.main_rc = main_rc
        self.branch_rc = branch_rc

    def __call__(self, argv, cwd=None):
        self.calls.append({"argv": list(argv), "cwd": cwd})
        if len(self.calls) == 1:
            assert argv == ["status", "--porcelain"]
            rc, stdout = self.preflight
        elif argv[0] == "checkout":
            rc = self.main_rc if argv[1:] == ["main"] else self.branch_rc
            stdout = ""
        else:
            rc, stdout = self.results[tuple(argv)]
        return subprocess.CompletedProcess(argv, rc, stdout, "")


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
        assert git.calls[0]["argv"] == ["status", "--porcelain"]
        assert git.calls[1]["argv"] == ["checkout", "main"]
        assert git.calls[0]["cwd"] == checkout
        assert git.calls[2]["argv"] == ["checkout", "-b", "crew/CLICK-1234567890"]
        assert all(call["cwd"] == checkout for call in git.calls)
        assert runner.calls[0]["argv"][0] == "tirion"
        assert runner.calls[0]["cwd"] == checkout
        assert runner.calls[0]["timeout"] == 960

    @pytest.mark.parametrize(("preflight", "reason"), [
        ((0, " M src/app.py\n"), "dirty_checkout"),
        ((0, "M  src/app.py\n"), "dirty_checkout"),
        ((0, "?? extra.py\n"), "dirty_checkout"),
        ((1, ""), "git_preflight_error"),
    ])
    def test_preflight_blocks_before_claim(self, queue, tmp_path, preflight, reason):
        item = make_item()
        queue.enqueue(item)
        runner, git = FakeRunner(), FakeGit(preflight=preflight)
        assert fix_one(queue, tmp_path, runner=runner, git=git) == {
            "claimed": 0, "tests_run": 0, "failed": 0, "blocked": 1,
            "issue_key": item.issue_key, "reason": reason,
        }
        assert queue.get(item.issue_key).status == "queued"
        assert [call["argv"] for call in git.calls] == [["status", "--porcelain"]]
        assert runner.calls == []

    @pytest.mark.parametrize(("git_options", "reason", "checkout_calls"), [
        ({"main_rc": 1}, "checkout_main_error", [["checkout", "main"]]),
        ({"branch_rc": 1}, "checkout_branch_error",
         [["checkout", "main"], ["checkout", "-b", "crew/CLICK-1234567890"]]),
    ])
    def test_checkout_failure_moves_to_failed(
        self, queue, tmp_path, git_options, reason, checkout_calls
    ):
        item = make_item()
        queue.enqueue(item)
        runner, git = FakeRunner(), FakeGit(**git_options)
        result = fix_one(queue, tmp_path, runner=runner, git=git)

        assert result["claimed"] == result["failed"] == 1
        assert result["tests_run"] == 0
        assert result["status"] == queue.get(item.issue_key).status == "failed"
        assert result["reason"] == reason
        assert result["rescued"] is False
        assert [call["argv"] for call in git.calls] == [
            ["status", "--porcelain"], *checkout_calls,
        ]
        assert runner.calls == []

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
        assert git.calls[2]["argv"] == ["checkout", "-b", "crew/------etc-passwd"]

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

    @pytest.mark.parametrize(("returncode", "rescued", "reason"), [
        (0, False, "success"),
        (1, True, "runner_exit_nonzero"),
    ])
    def test_single_file_diff_advances(self, queue, tmp_path, returncode, rescued, reason):
        item = make_item()
        queue.enqueue(item)
        git = FakeGit()
        result = fix_one(queue, tmp_path, runner=FakeRunner(returncode=returncode), git=git)
        assert result == {
            "claimed": 1,
            "tests_run": 1,
            "failed": 0,
            "issue_key": item.issue_key,
            "branch": "crew/CLICK-1234567890",
            "status": "tests_run",
            "rescued": rescued,
            "reason": reason,
        }
        assert queue.get(item.issue_key).status == "tests_run"
        assert [call["argv"] for call in git.calls[3:]] == [
            ["diff"], ["diff", "--name-only"], ["diff", "--cached", "--name-only"],
            ["status", "--porcelain"],
        ]

    @pytest.mark.parametrize("returncode", [0, 1])
    @pytest.mark.parametrize(("command", "response", "reason"), [
        (("diff",), (0, ""), "empty_diff"),
        (("diff", "--name-only"), (0, "src/app.py\nsrc/other.py\n"), "out_of_scope"),
        (("diff", "--name-only"), (0, "src/other.py\n"), "out_of_scope"),
        (("diff", "--name-only"), (0, ""), "out_of_scope"),
        (("diff", "--cached", "--name-only"), (0, "src/app.py\n"), "out_of_scope"),
        (("status", "--porcelain"), (0, "MM src/app.py\n"), "out_of_scope"),
        (("status", "--porcelain"), (0, " M src/app.py\n?? extra.py\n"), "out_of_scope"),
        (("diff",), (1, "diff --git a/src/app.py b/src/app.py\n"), "git_scope_error"),
        (("diff", "--name-only"), (1, "src/app.py\n"), "git_scope_error"),
        (("diff", "--cached", "--name-only"), (1, ""), "git_scope_error"),
        (("status", "--porcelain"), (1, ""), "git_scope_error"),
    ])
    def test_scope_failure(self, queue, tmp_path, returncode, command, response, reason):
        item = make_item()
        queue.enqueue(item)
        result = fix_one(
            queue, tmp_path, runner=FakeRunner(returncode=returncode),
            git=FakeGit(results={command: response}),
        )
        assert result["claimed"] == result["failed"] == 1
        assert result["tests_run"] == 0
        assert result["status"] == queue.get(item.issue_key).status == "failed"
        assert result["rescued"] is False
        assert result["reason"] == reason

    @pytest.mark.parametrize(("status", "reason", "rescued"), [
        ("tests_run", "runner_timeout", True),
        ("failed", "empty_diff", False),
    ])
    def test_timeout_preserves_partial_output_and_checks_scope(
        self, queue, tmp_path, status, reason, rescued
    ):
        item = make_item()
        queue.enqueue(item)

        def timeout():
            raise subprocess.TimeoutExpired(
                ["tirion"], 960, output=b"partial stdout", stderr=b"partial stderr"
            )

        results = None if rescued else {("diff",): (0, "")}
        result = fix_one(
            queue, tmp_path, runner=FakeRunner(on_run=timeout), git=FakeGit(results=results),
        )
        assert result["status"] == queue.get(item.issue_key).status == status
        assert result["reason"] == reason
        assert result["rescued"] is rescued
        assert (tmp_path / "evidence" / f"{item.issue_key}-stdout.log").read_text() == "partial stdout"
        assert (tmp_path / "evidence" / f"{item.issue_key}-stderr.log").read_text() == "partial stderr"


@pytest.mark.parametrize(("scenario", "returncode", "status", "rescued", "reason"), [
    ("success", 0, "tests_run", False, "success"),
    ("rescued", 1, "tests_run", True, "runner_exit_nonzero"),
    ("failed", 0, "failed", False, "empty_diff"),
    ("empty", 0, None, False, None),
    ("blocked", 0, None, False, None),
])
def test_main_reports_claimed_items(
    queue, tmp_path, monkeypatch, capsys, scenario, returncode, status, rescued, reason
):
    item = make_item()
    if scenario != "empty":
        queue.enqueue(item)
    db = tmp_path / "queue.db"
    monkeypatch.setattr(sys, "argv", [
        "fixer.py", "--db", str(db), "--repos-root", str(tmp_path), "--max-items", "2",
    ])
    monkeypatch.setattr(fixer, "WorkQueue", lambda path: WorkQueue(path, allowed_root=tmp_path))
    runner = FakeRunner(returncode=returncode)
    git = FakeGit(
        preflight=(0, "?? extra.py\n") if scenario == "blocked" else (0, ""),
        results={("diff",): (0, "")} if scenario == "failed" else None,
    )
    monkeypatch.setattr(fixer, "_default_runner", runner)
    monkeypatch.setattr(fixer, "_default_git", git)

    fixer.main()

    items = [] if status is None else [{
        "issue_key": item.issue_key,
        "branch": f"crew/{item.issue_key}",
        "status": status,
        "rescued": rescued,
        "reason": reason,
    }]
    assert json.loads(capsys.readouterr().out) == {
        "claimed": len(items),
        "tests_run": int(status == "tests_run"),
        "failed": int(status == "failed"),
        "items": items,
    }
    if scenario == "blocked":
        assert queue.get(item.issue_key).status == "queued"
        assert runner.calls == []
        assert [call["argv"] for call in git.calls] == [["status", "--porcelain"]]
