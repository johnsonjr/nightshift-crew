"""Tests for the Fixer (no network, no real agent CLI, no real git)."""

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
        assert runner.calls[0]["argv"][0] == fixer._OPENCODE_BIN
        assert runner.calls[0]["cwd"] == checkout
        assert runner.calls[0]["timeout"] == fixer._AGENT_TIMEOUT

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
        assert {k: v for k, v in result.items() if k not in _PROVENANCE_KEYS} == {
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
        assert "partial stdout" in (tmp_path / "evidence" / f"{item.issue_key}-stdout.log").read_text()
        assert "partial stderr" in (tmp_path / "evidence" / f"{item.issue_key}-stderr.log").read_text()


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
    out = json.loads(capsys.readouterr().out)
    out["items"] = [{k: v for k, v in i.items() if k not in _PROVENANCE_KEYS} for i in out["items"]]
    assert out == {
        "claimed": len(items),
        "tests_run": int(status == "tests_run"),
        "failed": int(status == "failed"),
        "items": items,
    }
    if scenario == "blocked":
        assert queue.get(item.issue_key).status == "queued"
        assert runner.calls == []
        assert [call["argv"] for call in git.calls] == [["status", "--porcelain"]]


_PROVENANCE_KEYS = ("backend", "model", "fallback_used", "paid_cap_usd", "exit_code", "attempts")




class ChainGit(FakeGit):
    """FakeGit whose diff stays empty until a backend records a change."""

    def __init__(self, ready_after=None, **kwargs):
        super().__init__(**kwargs)
        self.ready_after = ready_after
        self.seen = []

    def __call__(self, argv, cwd=None):
        result = super().__call__(argv, cwd=cwd)
        if argv == ["diff"] and self.ready_after not in self.seen:
            return subprocess.CompletedProcess(argv, 0, "", "")
        return result


def _backend_of(argv):
    if argv[0] == fixer._CODEX_BIN:
        return "codex"
    if argv[argv.index("-m") + 1].startswith("openrouter/"):
        return "openrouter"
    return "opencode"


class ChainRunner:
    """Runner whose outcome depends on which backend argv it receives."""

    def __init__(self, git, outcomes):
        self.git = git
        self.outcomes = outcomes
        self.calls = []

    def __call__(self, argv, cwd=None, timeout=None):
        backend = _backend_of(argv)
        self.calls.append({"backend": backend, "argv": list(argv), "cwd": cwd, "timeout": timeout})
        outcome = self.outcomes[backend]
        if outcome == "diff":
            self.git.seen.append(backend)
            return subprocess.CompletedProcess(argv, 0, backend + " out", "")
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(argv, timeout, output=b"partial", stderr=b"")
        return subprocess.CompletedProcess(argv, outcome, backend + " out", "")


@pytest.fixture(autouse=True)
def _chain_env(monkeypatch, tmp_path):
    monkeypatch.delenv("NIGHTSHIFT_FIXER_BACKEND", raising=False)
    monkeypatch.delenv("NIGHTSHIFT_OPENROUTER_MODEL", raising=False)
    monkeypatch.delenv("NIGHTSHIFT_PAID_CAP_USD", raising=False)
    monkeypatch.delenv("NIGHTSHIFT_PAID_RESERVE_USD", raising=False)
    monkeypatch.setenv("NIGHTSHIFT_PAID_LEDGER", str(tmp_path / "paid-ledger.json"))


def _ledger_spent(tmp_path):
    ledger = tmp_path / "paid-ledger.json"
    return json.loads(ledger.read_text())["spent_usd"] if ledger.exists() else 0.0


def _run_chain_case(queue, tmp_path, outcomes, ready_after):
    item = make_item()
    queue.enqueue(item)
    git = ChainGit(ready_after=ready_after)
    runner = ChainRunner(git, outcomes)
    result = fix_one(queue, tmp_path, runner=runner, git=git)
    return item, runner, result


class TestBackendChain:
    def test_default_backend_is_chain(self):
        assert fixer.selected_backend({}) == "opencode-codex"
        assert fixer.selected_backend({"NIGHTSHIFT_FIXER_BACKEND": "tirion"}) == "tirion"

    def test_opencode_success_skips_fallbacks(self, queue, tmp_path):
        item, runner, result = _run_chain_case(
            queue, tmp_path, {"opencode": "diff", "codex": "diff"}, "opencode"
        )
        assert item.issue_key == "CLICK-1234567890"
        assert [call["backend"] for call in runner.calls] == ["opencode"]
        assert runner.calls[0]["argv"][:6] == [
            fixer._OPENCODE_BIN, "run", "--standalone", "--auto", "-m",
            "opencode/deepseek-v4.1-flash-free",
        ]
        assert "--dir" not in runner.calls[0]["argv"]
        assert result["status"] == "tests_run"
        assert result["reason"] == "success"
        assert result["backend"] == "opencode"
        assert result["model"] == "opencode/deepseek-v4.1-flash-free"
        assert result["fallback_used"] is False
        assert result["exit_code"] == 0
        assert [a["backend"] for a in result["attempts"]] == ["opencode"]
        assert result["paid_cap_usd"] == 9.0
        assert _ledger_spent(tmp_path) == 0.0
        assert queue.get(item.issue_key).status == "tests_run"

    @pytest.mark.parametrize("opencode_outcome", [1, "timeout", 0])
    def test_codex_fallback_succeeds(self, queue, tmp_path, opencode_outcome):
        item, runner, result = _run_chain_case(
            queue, tmp_path, {"opencode": opencode_outcome, "codex": "diff"}, "codex"
        )
        assert item.issue_key == "CLICK-1234567890"
        assert [call["backend"] for call in runner.calls] == ["opencode", "codex"]
        codex_argv = runner.calls[1]["argv"]
        assert codex_argv[:3] == [fixer._CODEX_BIN, "exec", "-m"]
        assert "gpt-6.2-sol" in codex_argv
        assert "workspace-write" in codex_argv
        assert all(call["cwd"] == str(tmp_path / "click") for call in runner.calls)
        assert all(call["timeout"] == 180 for call in runner.calls)
        assert result["status"] == "tests_run"
        assert result["backend"] == "codex"
        assert result["model"] == "gpt-6.2-sol"
        assert result["fallback_used"] is True
        assert result["attempts"][0]["scope"] == "empty_diff"
        assert result["attempts"][1]["scope"] == "ok"
        assert queue.get(item.issue_key).status == "tests_run"

    def test_openrouter_paid_fallback_succeeds_and_reserves(self, queue, tmp_path):
        item, runner, result = _run_chain_case(
            queue, tmp_path,
            {"opencode": 1, "codex": 1, "openrouter": "diff"},
            "openrouter",
        )
        assert item.issue_key == "CLICK-1234567890"
        assert [call["backend"] for call in runner.calls] == ["opencode", "codex", "openrouter"]
        assert runner.calls[2]["argv"][5] == "openrouter/deepseek/deepseek-v4-flash"
        assert result["status"] == "tests_run"
        assert result["backend"] == "openrouter"
        assert result["model"] == "openrouter/deepseek/deepseek-v4-flash"
        assert result["attempts"][2]["paid"] is True
        assert result["attempts"][2]["paid_reserved_usd"] == 0.25
        assert _ledger_spent(tmp_path) == 0.25
        assert result["fallback_used"] is True
        assert [a["backend"] for a in result["attempts"]] == ["opencode", "codex", "openrouter"]

    def test_openrouter_default_model_is_paid_deepseek(self):
        assert fixer.openrouter_model({}) == "openrouter/deepseek/deepseek-v4-flash"

    @pytest.mark.parametrize("model", ["z-ai/glm-5.3", "openai/gpt", "deepseek/x;rm -rf"])
    def test_openrouter_refuses_non_deepseek_or_unsafe(self, model):
        assert fixer.openrouter_model({"NIGHTSHIFT_OPENROUTER_MODEL": model}) is None

    def test_paid_cap_refuses_fallback_once_reached(self, queue, tmp_path, monkeypatch):
        monkeypatch.setenv("NIGHTSHIFT_PAID_CAP_USD", "0.5")
        (tmp_path / "paid-ledger.json").write_text(json.dumps({"spent_usd": 0.5}))
        item, runner, result = _run_chain_case(
            queue, tmp_path, {"opencode": 1, "codex": 1, "openrouter": "diff"}, None
        )
        assert item.issue_key == "CLICK-1234567890"
        assert [call["backend"] for call in runner.calls] == ["opencode", "codex"]
        assert result["status"] == "failed"
        assert result["reason"] == "empty_diff"
        assert result["backend"] == "codex"
        assert result["paid_cap_usd"] == 0.5
        assert result["attempts"][-1]["skipped"] == "paid_cap_reached"
        assert _ledger_spent(tmp_path) == 0.5

    def test_paid_cap_allows_call_that_exactly_reaches_cap(self, queue, tmp_path, monkeypatch):
        monkeypatch.setenv("NIGHTSHIFT_PAID_CAP_USD", "0.5")
        (tmp_path / "paid-ledger.json").write_text(json.dumps({"spent_usd": 0.25}))
        item, runner, result = _run_chain_case(
            queue, tmp_path, {"opencode": 1, "codex": 1, "openrouter": "diff"}, "openrouter"
        )
        assert item.issue_key == "CLICK-1234567890"
        assert [call["backend"] for call in runner.calls] == ["opencode", "codex", "openrouter"]
        assert result["status"] == "tests_run"
        assert _ledger_spent(tmp_path) == 0.5

    def test_corrupt_ledger_fails_closed(self, tmp_path):
        ledger = tmp_path / "paid-ledger.json"
        ledger.write_text("not json")
        assert fixer.reserve_paid_call(ledger, 5.0, 0.25, "m")[0] is False

    def test_ledger_path_uses_state_dir_above_workspace(self, tmp_path):
        root = tmp_path / "state" / "workspaces" / "abc"
        assert fixer.paid_ledger_path({}, repos_root=root) == tmp_path / "state" / fixer._PAID_LEDGER_NAME
        env = {"NIGHTSHIFT_PAID_LEDGER": str(tmp_path / "custom.json")}
        assert fixer.paid_ledger_path(env, repos_root=root) == tmp_path / "custom.json"

    def test_all_backends_fail_reports_empty_diff(self, queue, tmp_path, monkeypatch):
        monkeypatch.setenv("NIGHTSHIFT_OPENROUTER_MODEL", "openrouter/deepseek/deepseek-v4-flash")
        item, runner, result = _run_chain_case(
            queue, tmp_path, {"opencode": 1, "codex": "timeout", "openrouter": 0}, None
        )
        assert item.issue_key == "CLICK-1234567890"
        assert [call["backend"] for call in runner.calls] == ["opencode", "codex", "openrouter"]
        assert result["status"] == queue.get(item.issue_key).status == "failed"
        assert result["reason"] == "empty_diff"
        assert result["failed"] == 1
        assert result["backend"] == "openrouter"
        assert result["attempts"][1]["timed_out"] is True

    def test_out_of_scope_change_stops_chain(self, queue, tmp_path):
        item = make_item()
        queue.enqueue(item)
        git = FakeGit(results={("diff", "--name-only"): (0, "src/other.py\n")})
        runner = ChainRunner(git, {"opencode": 0, "codex": 0})
        result = fix_one(queue, tmp_path, runner=runner, git=git)
        assert [call["backend"] for call in runner.calls] == ["opencode"]
        assert result["reason"] == "out_of_scope"
        assert result["status"] == "failed"

    def test_child_env_uses_host_home_only_when_absolute(self):
        assert fixer.child_env({"HOME": "/iso", "NIGHTSHIFT_HOST_HOME": "/Users/jj"})["HOME"] == "/Users/jj"
        assert fixer.child_env({"HOME": "/iso", "NIGHTSHIFT_HOST_HOME": "rel"})["HOME"] == "/iso"
        assert fixer.child_env({"HOME": "/iso"})["HOME"] == "/iso"

    def test_tirion_backend_when_requested(self, queue, tmp_path, monkeypatch):
        monkeypatch.setenv("NIGHTSHIFT_FIXER_BACKEND", "tirion")
        queue.enqueue(make_item())
        runner = FakeRunner()
        result = fix_one(queue, tmp_path, runner=runner, git=FakeGit())
        assert runner.calls[0]["argv"][0] == "tirion"
        assert runner.calls[0]["timeout"] == 960
        assert result["backend"] == "tirion"

    @pytest.mark.parametrize("content", ['{"spent_usd": NaN}', '{"spent_usd": -100}', '{"spent_usd": -Infinity}'])
    def test_non_finite_or_negative_ledger_fails_closed(self, tmp_path, content):
        ledger = tmp_path / "paid-ledger.json"
        ledger.write_text(content)
        assert fixer.reserve_paid_call(ledger, 9.0, 0.25, "m")[0] is False

    def test_zero_cap_disables_paid_calls(self, tmp_path):
        assert fixer.paid_cap_usd({"NIGHTSHIFT_PAID_CAP_USD": "0"}) == 0.0
        assert fixer.reserve_paid_call(tmp_path / "paid-ledger.json", 0.0, 0.25, "m")[0] is False
