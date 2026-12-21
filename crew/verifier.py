"""Verifier: check fixed SonarQube issues and mark them verified or failed.

Only the Python standard library is used. Persistence goes through
``crew.queue.WorkQueue`` and checkout resolution through ``crew.fixer.REPO_PATHS``.
For each item already sitting in ``tests_run`` the verifier inspects the git
diff in the checkout (exactly the item's file changed, no suppression
markers, non-empty diff), runs the repo's venv pytest command, parses the
passed count from the pytest summary line, writes a verdict JSON as evidence
and moves the item to ``verified`` or ``failed``. The verifier never merges,
never pushes, never commits and never forces anything.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.fixer import REPO_PATHS, _safe_key_fragment, _write_text
from crew.queue import WorkQueue

#: Minimum passed-test counts per repo; a run below the baseline fails.
BASELINES = {
    "johnsonjr/click": 2681,
    "johnsonjr/requests": 619,
}

#: GitHub repo slug -> venv pytest argv. The ``~`` is expanded at runtime;
#: the argv list is executed without a shell.
TEST_COMMANDS = {
    "johnsonjr/click": [
        "~/nightshift/venvs/click/bin/python", "-m", "pytest", "-q",
    ],
    "johnsonjr/requests": [
        "~/nightshift/venvs/requests/bin/python", "-m", "pytest", "-q",
    ],
}

#: Directory verdict evidence is written to.
EVIDENCE_DIR = Path(os.path.expanduser("~/nightshift/evidence"))

#: Test runs get 1800s before the runner wrapper kills the process.
_TEST_TIMEOUT = 1800
_GIT_TIMEOUT = 60

#: Substrings that mark a suppression comment; any of them in the diff
#: fails the ``no_suppression`` check (matched case-insensitively).
_SUPPRESSION_MARKERS = ("nosonar", "noqa", "type: ignore")



def _as_text(value) -> str:
    """Coerce runner/git output (str or bytes) to text."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


_OUTCOMES = {
    "passed", "failed", "skipped", "xfailed", "xpassed", "error", "errors",
    "warning", "warnings", "deselected", "rerun", "subtests passed",
    "subtests failed", "subtests skipped", "subtests xfailed", "subtests xpassed",
}


def _ascii_digits(token: str, minimum: int, maximum: int) -> bool:
    return minimum <= len(token) <= maximum and token.isascii() and token.isdigit()


def _valid_duration(duration: str) -> bool:
    if duration.endswith(")"):
        duration, separator, clock = duration[:-1].rpartition(" (")
        fields = clock.split(":")
        if not separator or len(fields) != 3:
            return False
        hours, minutes, seconds = fields
        if not (
            _ascii_digits(hours, 1, 4)
            and _ascii_digits(minutes, 2, 2) and minutes <= "59"
            and _ascii_digits(seconds, 2, 2) and seconds <= "59"
        ):
            return False

    if not duration.endswith("s"):
        return False
    whole, dot, fraction = duration[:-1].partition(".")
    return _ascii_digits(whole, 1, 9) and (
        not dot or _ascii_digits(fraction, 1, 9)
    )


def parse_passed_count(output: str):
    """Return the passed count from the last nonblank pytest output line."""
    for raw_line in reversed(output.splitlines()):
        line = raw_line.strip()
        if line:
            break
    else:
        return None

    if line.startswith("=") != line.endswith("="):
        return None
    line = line.strip("=").strip()

    body, separator, duration = line.rpartition(" in ")
    if not separator or not body or not _valid_duration(duration):
        return None

    passed = None
    for part in body.split(","):
        words = part.split()
        if not 2 <= len(words) <= 3 or not _ascii_digits(words[0], 1, 9):
            return None
        outcome = " ".join(words[1:])
        if outcome not in _OUTCOMES:
            return None
        if outcome == "passed":
            if passed is not None:
                return None
            passed = int(words[0])
    return passed


def _default_runner(argv, cwd=None, timeout=None):
    """Default runner: subprocess.run with captured output."""
    return subprocess.run(argv, cwd=cwd, timeout=timeout, capture_output=True, text=True)


def _default_git(argv, cwd=None):
    """Default git callable: runs ``git --no-pager`` with the given args."""
    return subprocess.run(
        ["git", "--no-pager"] + list(argv), cwd=cwd, timeout=_GIT_TIMEOUT,
        capture_output=True, text=True,
    )


def verify_one(queue, issue_key, repos_root, runner=None, git=None):
    """Verify one queue item that has finished its test run.

    ``queue`` is a :class:`crew.queue.WorkQueue`, ``issue_key`` the item to
    verify and ``repos_root`` the root directory containing the checkouts
    named in ``fixer.REPO_PATHS``. ``runner`` and ``git`` are injectable
    callables (defaulting to subprocess-based implementations) so tests
    can run without real pytest or git.

    Missing items return ``{'found': 0}``. Items not in ``tests_run`` are
    returned untouched with ``{'found': 1, 'verified': 0, 'reason':
    'status'}``. Otherwise the diff checks and the repo test run are
    evaluated, a verdict JSON is written to
    ``~/nightshift/evidence/verdict-<sanitized issue_key>.json`` and the
    item moves to ``verified`` (every check passed) or ``failed``. Returns
    a counts dict with ``found``, ``verified``, ``issue_key`` and the
    failed check names. Never merges, never pushes, never commits, never
    forces anything.
    """
    if runner is None:
        runner = _default_runner
    if git is None:
        git = _default_git

    item = queue.get(issue_key)
    if item is None:
        return {"found": 0}
    if item.status != "tests_run":
        # Not ready for verification: do not touch anything.
        return {"found": 1, "verified": 0, "reason": "status"}

    repo = item.repo
    result = {"found": 1, "verified": 0, "issue_key": issue_key, "failed_checks": []}

    dir_name = REPO_PATHS.get(repo)
    if dir_name is None or repo not in BASELINES or repo not in TEST_COMMANDS:
        queue.set_status(issue_key, "failed")
        result["failed_checks"].append("repo")
        return result

    checkout = Path(repos_root) / dir_name

    # Inspect the working-tree diff produced by the fixer's run.
    diff_result = git(["diff"], cwd=str(checkout))
    names_result = git(["diff", "--name-only"], cwd=str(checkout))
    diff_ok = getattr(diff_result, "returncode", 1) == 0
    names_ok = getattr(names_result, "returncode", 1) == 0
    diff_output = _as_text(getattr(diff_result, "stdout", "")) if diff_ok else ""
    changed_files = (
        [line.strip() for line in _as_text(getattr(names_result, "stdout", "")).splitlines() if line.strip()]
        if names_ok else []
    )

    checks = {
        "single_file_changed": diff_ok and names_ok and set(changed_files) == {item.file},
        "no_suppression": not any(
            marker in diff_output.lower() for marker in _SUPPRESSION_MARKERS
        ),
        "diff_nonempty": bool(diff_output.strip()),
    }

    # Run the repo's venv pytest command in the checkout.
    argv = [os.path.expanduser(part) for part in TEST_COMMANDS[repo]]
    run_result = runner(argv, cwd=str(checkout), timeout=_TEST_TIMEOUT)
    exit_code = getattr(run_result, "returncode", 1)
    stdout = _as_text(getattr(run_result, "stdout", ""))
    stderr = _as_text(getattr(run_result, "stderr", ""))
    passed = parse_passed_count(stdout)
    if passed is None:
        passed = parse_passed_count(stderr)
    baseline = BASELINES[repo]
    checks["tests_pass"] = (
        exit_code == 0 and passed is not None and passed >= baseline
    )

    failed = [name for name, ok in checks.items() if not ok]
    result["failed_checks"] = failed

    verdict = {
        "issue_key": issue_key,
        "repo": repo,
        "file": item.file,
        "checks": checks,
        "passed": passed,
        "baseline": baseline,
        "last_output_lines": (stdout + stderr).splitlines()[-3:],
    }
    safe_key = _safe_key_fragment(issue_key)
    verdict_path = EVIDENCE_DIR / f"verdict-{safe_key}.json"
    _write_text(verdict_path, json.dumps(verdict, indent=2) + "\n", EVIDENCE_DIR)

    if not failed:
        queue.set_status(issue_key, "verified")
        result["verified"] = 1
    else:
        queue.set_status(issue_key, "failed")
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Verify one fixed SonarQube issue against diff and test checks."
    )
    parser.add_argument("--db", required=True, help="path to the queue SQLite file")
    parser.add_argument("--issue-key", required=True, help="issue_key to verify")
    parser.add_argument(
        "--repos-root",
        default=os.path.expanduser("~/nightshift/repos"),
        help="root directory containing the repo checkouts (default: ~/nightshift/repos)",
    )
    args = parser.parse_args()

    queue = WorkQueue(args.db)
    try:
        counts = verify_one(queue, args.issue_key, args.repos_root)
    finally:
        queue.close()
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
