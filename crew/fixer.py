"""Fixer: claim queued SonarQube issues and drive Tirion to fix them.

Only the Python standard library is used. Persistence goes through
``crew.queue.WorkQueue``. For each claimed item the fixer marks it
``attempted`` *before* doing any work (so a crash leaves a visible
attempted item instead of a silent repeat), creates a
``crew/<issue-key>`` branch in the target checkout, runs Tirion
via an injectable runner callable and inspects the resulting ``git diff``.
The fixer never merges, never pushes and never forces anything.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.queue import WorkQueue

#: GitHub repo slug -> checkout directory name under the repos root.
REPO_PATHS = {
    "johnsonjr/click": "click",
    "johnsonjr/requests": "requests",
}

#: Tirion runs are given 900s of internal timeout; the runner wrapper
#: allows a little slack on top before killing the process.
_TIRION_TIMEOUT = 900
_RUNNER_TIMEOUT = 960
_GIT_TIMEOUT = 60


def _get(item, key, default=""):
    """Read ``key`` from a QueueItem dataclass or a plain dict."""
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


#: Characters allowed in evidence filenames and branch name fragments.
_SAFE_KEY_CHARS = re.compile(r"[^A-Za-z0-9_-]")


def _safe_key_fragment(issue_key) -> str:
    """Reduce ``issue_key`` to characters safe for file paths and branches.

    Keeps only ``[A-Za-z0-9_-]`` and replaces everything else with ``-``,
    so a hostile key such as ``../../etc/passwd`` can never escape the
    evidence directory or the ``crew/`` branch namespace. Queue identities
    are left untouched; only path/branch derivations use this.
    """
    return _SAFE_KEY_CHARS.sub("-", issue_key)


def build_prompt(item) -> str:
    """Build the Tirion prompt for one queue item.

    Names the SonarQube rule, file, line and message and constrains the
    agent to this single issue: fix only that issue, modify only that
    file, no suppression comments, do not run tests, do not commit. An
    item with ``line == 0`` is described as a file-level issue.
    """
    repo = _get(item, "repo")
    rule = _get(item, "rule")
    file = _get(item, "file")
    line = _get(item, "line", 0)
    message = _get(item, "message")

    lines = [
        f"Fix the SonarQube issue {item.issue_key if not isinstance(item, dict) else item.get('issue_key', '')} "
        f"in the {repo} repository.",
        f"Rule: {rule}",
        f"File: {file}",
    ]
    if line:
        lines.append(f"Line: {line}")
    else:
        lines.append("This is a file-level issue (it applies to the whole file, no specific line).")
    lines.append(f"Message: {message}")
    lines.extend(
        [
            "",
            "Constraints:",
            "- Fix only this one issue and nothing else.",
            "- Modify only the file listed above.",
            "- Do not add suppression comments (no nosec, no noqa, no equivalent).",
            "- Do not run tests.",
            "- Do not commit.",
            "- Do not use web search or any network tool.",
            "- Read files using shell commands such as cat or sed; do not use the read_slice tool.",
            "- Make the smallest change that resolves the issue.",
            "- Edit the file directly; do not explore unrelated files.",
            "- Use only simple shell commands; no command substitution or inline code.",
        ]
    )
    return "\n".join(lines)


def build_command(item, evidence_path) -> list:
    """Return the argv list for the Tirion fix run.

    ``evidence_path`` is the path under which ``fix_one`` captures the
    runner's stdout/stderr; the argv itself carries the Tirion flags.
    """
    return [
        "tirion",
        "--prompt", build_prompt(item),
        "--format", "result-json",
        "--prompt-permission-mode", "fail-on-ask",
        "--build-provider-profile", "nvidia-free",
        "--build-base-model", "z-ai/glm-5.3-flash",
        "--mode", "build",
        "--timeout", str(_TIRION_TIMEOUT),
    ]


def _default_runner(argv, cwd=None, timeout=None):
    """Default runner: subprocess.run with captured output."""
    return subprocess.run(argv, cwd=cwd, timeout=timeout, capture_output=True, text=True)


def _default_git(argv, cwd=None):
    """Default git callable: runs git with the given argument list."""
    return subprocess.run(
        ["git"] + list(argv), cwd=cwd, timeout=_GIT_TIMEOUT, capture_output=True, text=True
    )


def _write_text(path: Path, content, base_dir: Path) -> None:
    """Write runner output (str or bytes) to an evidence file.

    ``base_dir`` is the containment barrier: the resolved target path must
    be inside ``base_dir.resolve()`` or a :class:`ValueError` is raised and
    nothing is written, so a traversing path can never escape the evidence
    directory.
    """
    if content is None:
        content = ""
    if isinstance(content, bytes):
        content = content.decode("utf-8", errors="replace")
    resolved = path.resolve()
    root = Path(base_dir).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(
            f"refusing to write {path!r} outside {root!r}"
        )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(content, encoding="utf-8")


def fix_one(queue, repos_root, runner=None, git=None):
    """Claim one queued item and drive Tirion to fix it.

    ``queue`` is a :class:`crew.queue.WorkQueue`, ``repos_root`` the root
    directory containing the checkouts named in ``REPO_PATHS``. ``runner``
    and ``git`` are injectable callables (defaulting to subprocess-based
    implementations) so tests can run without real Tirion or git.

    The item is marked ``attempted`` before anything runs, then the
    checkout is moved to ``main`` (so fixes never stack on a previous crew
    branch) and a ``crew/<full sanitized issue_key>`` branch is created in
    it (only ``[A-Za-z0-9_-]`` survive into branch names and evidence
    filenames). If the ``main`` checkout fails the item is marked
    ``failed`` and nothing else runs. On runner exit 0 with a non-empty ``git diff`` the item
    moves to ``tests_run``; on non-zero exit or an empty diff it moves to
    ``failed``. Returns summary counts (plus ``issue_key`` and ``branch``
    when something was claimed); ``{'claimed': 0}`` when the queue is
    empty. Never merges, never pushes, never forces.
    """
    if runner is None:
        runner = _default_runner
    if git is None:
        git = _default_git

    item = queue.next_queued()
    if item is None:
        return {"claimed": 0}

    # Mark attempted BEFORE doing anything else: if we crash here the item
    # stays visibly attempted and is never silently retried.
    queue.set_status(item.issue_key, "attempted")

    result = {
        "claimed": 1,
        "tests_run": 0,
        "failed": 0,
        "issue_key": item.issue_key,
        "branch": None,
    }

    dir_name = REPO_PATHS.get(item.repo)
    if dir_name is None:
        queue.set_status(item.issue_key, "failed")
        result["failed"] = 1
        return result

    checkout = Path(repos_root) / dir_name
    safe_key = _safe_key_fragment(item.issue_key)
    branch = f"crew/{safe_key}"
    result["branch"] = branch

    evidence_dir = Path(repos_root) / "evidence"
    evidence_path = evidence_dir / f"{safe_key}-run.log"
    command = build_command(item, evidence_path)

    # Start from main so fixes never stack on a previous crew branch.
    main_result = git(["checkout", "main"], cwd=str(checkout))
    if getattr(main_result, "returncode", 1) != 0:
        queue.set_status(item.issue_key, "failed")
        result["failed"] = 1
        return result

    # Create the fix branch in the target checkout.
    branch_result = git(["checkout", "-b", branch], cwd=str(checkout))
    if getattr(branch_result, "returncode", 1) != 0:
        queue.set_status(item.issue_key, "failed")
        result["failed"] = 1
        return result

    # Run Tirion against the checkout, capturing stdout/stderr as evidence.
    run_result = runner(command, cwd=str(checkout), timeout=_RUNNER_TIMEOUT)
    _write_text(evidence_dir / f"{safe_key}-stdout.log", getattr(run_result, "stdout", ""), evidence_dir)
    _write_text(evidence_dir / f"{safe_key}-stderr.log", getattr(run_result, "stderr", ""), evidence_dir)

    if getattr(run_result, "returncode", 1) != 0:
        queue.set_status(item.issue_key, "failed")
        result["failed"] = 1
        return result

    # A successful run still has to have changed something.
    diff_result = git(["diff"], cwd=str(checkout))
    diff_output = getattr(diff_result, "stdout", "") or ""
    if getattr(diff_result, "returncode", 1) != 0 or not diff_output.strip():
        queue.set_status(item.issue_key, "failed")
        result["failed"] = 1
        return result

    queue.set_status(item.issue_key, "tests_run")
    result["tests_run"] = 1
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Claim queued SonarQube issues and fix them with Tirion."
    )
    parser.add_argument("--db", required=True, help="path to the queue SQLite file")
    parser.add_argument(
        "--repos-root",
        default=os.path.expanduser("~/nightshift/repos"),
        help="root directory containing the repo checkouts (default: ~/nightshift/repos)",
    )
    parser.add_argument(
        "--max-items", type=int, default=1, help="maximum items to fix in one run (default: 1)"
    )
    args = parser.parse_args()

    queue = WorkQueue(args.db)
    totals = {"claimed": 0, "tests_run": 0, "failed": 0}
    try:
        for _ in range(args.max_items):
            result = fix_one(queue, args.repos_root)
            for key in totals:
                totals[key] += result.get(key, 0)
    finally:
        queue.close()
    print(json.dumps(totals))


if __name__ == "__main__":
    main()
