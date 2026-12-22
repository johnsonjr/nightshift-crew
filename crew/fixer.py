"""Fixer: claim queued SonarQube issues and drive a coding agent to fix them.

Only the Python standard library is used. Persistence goes through
``crew.queue.WorkQueue``. After a clean-checkout preflight, the fixer
marks the item ``attempted`` so a crash leaves a visible attempt, creates a
``crew/<issue-key>`` branch in the target checkout, runs the configured
Fixer backend via an injectable runner callable and inspects the resulting
``git diff``.

Default backend ``opencode-codex`` is a free-first chain:

1. OpenCode with ``opencode/deepseek-v4.1-flash-free``.
2. Codex ``codex exec`` with ``gpt-6.2-sol``, only if step 1 left no usable diff.
3. OpenCode with a paid OpenRouter DeepSeek model
   (``openrouter/deepseek/deepseek-v4-flash`` unless
   ``NIGHTSHIFT_OPENROUTER_MODEL`` names another DeepSeek model), only if
   steps 1 and 2 left no usable diff. Paid calls are guarded by a hard cap
   (``NIGHTSHIFT_PAID_CAP_USD``, default 9.00): each paid call reserves
   ``NIGHTSHIFT_PAID_RESERVE_USD`` (default 0.25) in the paid ledger before
   it starts and is refused once the ledger plus one reservation would pass
   the cap. The reservation bounds one 180 s agent run at list prices with a
   wide margin, so recorded spend is an upper bound on real spend.

The legacy ``tirion`` backend stays available via
``NIGHTSHIFT_FIXER_BACKEND=tirion``.
The fixer never merges, never pushes and never forces anything.
"""

import argparse
import fcntl
import math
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

#: Each chain backend gets this long before it counts as a timeout.
_AGENT_TIMEOUT = 180

_BACKEND_ENV = "NIGHTSHIFT_FIXER_BACKEND"
_OPENROUTER_MODEL_ENV = "NIGHTSHIFT_OPENROUTER_MODEL"
_HOST_HOME_ENV = "NIGHTSHIFT_HOST_HOME"
_PAID_CAP_ENV = "NIGHTSHIFT_PAID_CAP_USD"
_PAID_RESERVE_ENV = "NIGHTSHIFT_PAID_RESERVE_USD"
_PAID_LEDGER_ENV = "NIGHTSHIFT_PAID_LEDGER"
_PAID_LEDGER_NAME = "nightshift-paid-ledger.json"
_OPENROUTER_BACKEND = "openrouter"
_CHAIN_BACKEND = "opencode-codex"
_TIRION_BACKEND = "tirion"
_TIRION_MODEL = "z-ai/glm-5.3-flash"

_OPENCODE_BIN = "/opt/homebrew/bin/opencode"
_CODEX_BIN = "/opt/homebrew/bin/codex"
_OPENCODE_MODEL = "opencode/deepseek-v4.1-flash-free"
_CODEX_MODEL = "gpt-6.2-sol"
_OPENROUTER_PREFIX = "openrouter/"
_FREE_SUFFIX = ":free"
_DEEPSEEK = "deepseek"
_DEFAULT_OPENROUTER_MODEL = "deepseek/deepseek-v4-flash"
_DEFAULT_PAID_CAP_USD = 9.0
_DEFAULT_PAID_RESERVE_USD = 0.25
#: A smaller configured reservation would let rounding stall the ledger.
_MIN_PAID_RESERVE_USD = 0.01
_MODEL_CHARS = re.compile(r"[A-Za-z0-9._:/-]+")

_EMPTY_DIFF = "empty_diff"
_STATUS_TESTS_RUN = "tests_run"
_STATUS_FAILED = "failed"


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
    """Build the agent prompt for one queue item.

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
    """Return the argv list for the legacy Tirion fix run.

    ``evidence_path`` is the path under which ``fix_one`` captures the
    runner's stdout/stderr; the argv itself carries the Tirion flags.
    """
    return [
        "tirion",
        "--prompt", build_prompt(item),
        "--format", "result-json",
        "--prompt-permission-mode", "fail-on-ask",
        "--build-provider-profile", "nvidia-free",
        "--build-base-model", _TIRION_MODEL,
        "--mode", "build",
        "--timeout", str(_TIRION_TIMEOUT),
    ]


def opencode_command(model, prompt) -> list:
    """Argv for a headless OpenCode run in the current working directory."""
    return [_OPENCODE_BIN, "run", "--standalone", "--auto", "-m", model, prompt]


def codex_command(prompt) -> list:
    """Argv for a headless Codex run sandboxed to the workspace."""
    return [
        _CODEX_BIN, "exec", "-m", _CODEX_MODEL,
        "-c", 'model_reasoning_effort="low"',
        "-s", "workspace-write", "--ephemeral", prompt,
    ]


def _env(environ):
    return os.environ if environ is None else environ


def openrouter_model(environ=None):
    """Return the OpenRouter DeepSeek fallback model id.

    ``NIGHTSHIFT_OPENROUTER_MODEL`` overrides the default paid DeepSeek
    model. Only ids naming DeepSeek are accepted (a ``:free`` suffix is
    allowed). ``None`` means the fallback is disabled.
    """
    model = _env(environ).get(_OPENROUTER_MODEL_ENV, "").strip() or _DEFAULT_OPENROUTER_MODEL
    if model.startswith(_OPENROUTER_PREFIX):
        model = model[len(_OPENROUTER_PREFIX):]
    if _DEEPSEEK in model.lower() and _MODEL_CHARS.fullmatch(model):
        return _OPENROUTER_PREFIX + model
    return None


def _non_negative_float(value, default):
    """Parse a finite amount >= 0; anything else yields ``default``.

    Zero is valid: a cap of 0 disables paid calls.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) and number >= 0 else default


def paid_cap_usd(environ=None) -> float:
    """Hard cap on cumulative paid fallback spend (default 9.00 USD)."""
    return _non_negative_float(_env(environ).get(_PAID_CAP_ENV), _DEFAULT_PAID_CAP_USD)


def paid_reserve_usd(environ=None) -> float:
    """Upper-bound amount reserved in the ledger for one paid call."""
    reserve = _non_negative_float(
        _env(environ).get(_PAID_RESERVE_ENV), _DEFAULT_PAID_RESERVE_USD
    )
    return reserve if reserve >= _MIN_PAID_RESERVE_USD else _DEFAULT_PAID_RESERVE_USD


def paid_ledger_path(environ=None, repos_root=None) -> Path:
    """Ledger file shared by every Fixer invocation of a run.

    ``NIGHTSHIFT_PAID_LEDGER`` wins when absolute. Otherwise the ledger sits
    in the Omega state directory two levels above the per-issue workspace
    passed as ``--repos-root`` (``<state>/workspaces/<id>``), so spend
    accumulates across issues. Without either, the host evidence folder.
    """
    environ = _env(environ)
    configured = environ.get(_PAID_LEDGER_ENV, "")
    if configured and os.path.isabs(configured):
        return Path(configured)
    repos_root = str(Path(repos_root).resolve()) if repos_root else ""
    root = Path(repos_root) if repos_root else None
    if root is not None and root.parent.name == "workspaces":
        return root.parent.parent / _PAID_LEDGER_NAME
    host_home = environ.get(_HOST_HOME_ENV, "")
    base = Path(host_home) if host_home and os.path.isabs(host_home) else Path.home()
    return base / "nightshift" / "evidence" / _PAID_LEDGER_NAME


def paid_spent_usd(path: Path) -> float:
    """Spend recorded in the ledger.

    An unreadable, non-finite or negative ledger counts as infinite, so the
    paid fallback fails closed.
    """
    if not path.exists():
        return 0.0
    try:
        spent = float(json.loads(path.read_text(encoding="utf-8"))["spent_usd"])
    except (OSError, ValueError, KeyError, TypeError):
        return float("inf")
    return spent if math.isfinite(spent) and spent >= 0 else float("inf")


def reserve_paid_call(path: Path, cap: float, reserve: float, model: str):
    """Reserve ``reserve`` USD before a paid call.

    Returns ``(allowed, spent_after)``. The reservation is written before
    the call starts, so a crash mid-call can only over-count spend.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        spent = paid_spent_usd(path)
        if spent + reserve > cap + 1e-9:
            return False, spent
        spent_after = round(spent + reserve, 6)
        ledger = {"spent_usd": spent_after, "cap_usd": cap, "reserve_usd": reserve, "model": model}
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(ledger, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
        return True, spent_after


def backend_chain(item, environ=None) -> list:
    """Return the ordered ``(backend, model, argv)`` chain for one item."""
    prompt = build_prompt(item)
    chain = [
        ("opencode", _OPENCODE_MODEL, opencode_command(_OPENCODE_MODEL, prompt)),
        ("codex", _CODEX_MODEL, codex_command(prompt)),
    ]
    model = openrouter_model(environ)
    if model is not None:
        chain.append((_OPENROUTER_BACKEND, model, opencode_command(model, prompt)))
    return chain


def guarded_chain(item, guard) -> list:
    """Return :func:`backend_chain` with ``guard`` attached to the paid fallback."""
    return [
        (*entry, guard) if entry[0] == _OPENROUTER_BACKEND else entry
        for entry in backend_chain(item)
    ]


def selected_backend(environ=None) -> str:
    """Return ``tirion`` only when explicitly requested, else the chain."""
    environ = os.environ if environ is None else environ
    if environ.get(_BACKEND_ENV, "").strip().lower() == _TIRION_BACKEND:
        return _TIRION_BACKEND
    return _CHAIN_BACKEND


def child_env(environ=None) -> dict:
    """Environment for agent subprocesses.

    The Omega runner isolates ``HOME`` for its own state. Agents need the
    host home only to locate their own config and stored login, passed in
    via ``NIGHTSHIFT_HOST_HOME``. No secret is read or copied.
    """
    environ = os.environ if environ is None else environ
    env = dict(environ)
    host_home = env.get(_HOST_HOME_ENV, "")
    if host_home and os.path.isabs(host_home):
        env["HOME"] = host_home
    return env


def _default_runner(argv, cwd=None, timeout=None):
    """Default runner: subprocess.run with captured output, no shell."""
    try:
        return subprocess.run(
            argv, cwd=cwd, timeout=timeout, capture_output=True, text=True, env=child_env()
        )
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(argv, 127, "", str(exc))


def _default_git(argv, cwd=None):
    """Default git callable: runs git with the given argument list."""
    command = [
        "git", "-c", "status.showUntrackedFiles=all", "-c", "diff.renames=false",
        *argv,
    ]
    try:
        return subprocess.run(
            command, cwd=cwd, timeout=_GIT_TIMEOUT, capture_output=True, text=True
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(command, 1, "", str(exc))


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


def _scope_failure(git, checkout, expected_file):
    """Return the reason a working-tree change cannot proceed to verification."""
    diff, names, staged, status = (
        git(args, cwd=checkout)
        for args in (
            ["diff"],
            ["diff", "--name-only"],
            ["diff", "--cached", "--name-only"],
            ["status", "--porcelain"],
        )
    )
    if any(result.returncode != 0 for result in (diff, names, staged, status)):
        return "git_scope_error"
    if not diff.stdout.strip():
        return _EMPTY_DIFF
    # Porcelain's first column reports index changes and is '?' for untracked paths.
    if staged.stdout or any(
        line and line[0] != " " for line in status.stdout.splitlines()
    ):
        return "out_of_scope"
    if set(names.stdout.splitlines()) != {expected_file}:
        return "out_of_scope"
    return None


def _run_agent(runner, argv, checkout, timeout):
    """Run one agent; return ``(exit_code, timed_out, stdout, stderr)``."""
    try:
        result = runner(argv, cwd=checkout, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return None, True, exc.stdout, exc.stderr
    except OSError as exc:
        return 127, False, "", str(exc)
    return (
        getattr(result, "returncode", 1), False,
        getattr(result, "stdout", ""), getattr(result, "stderr", ""),
    )


def _attempt_reason(exit_code, timed_out):
    """Map the final agent exit to the recorded reason."""
    if timed_out:
        return "runner_timeout"
    return "success" if exit_code == 0 else "runner_exit_nonzero"


def _decode(content) -> str:
    if content is None:
        return ""
    if isinstance(content, bytes):
        return content.decode("utf-8", errors="replace")
    return str(content)


def _join_logs(parts) -> str:
    """Return raw output for a single attempt, labelled sections for several."""
    if len(parts) == 1:
        return parts[0][1]
    return "\n".join(f"=== {backend} ===\n{text}" for backend, text in parts)


def _run_chain(runner, git, checkout, expected_file, chain):
    """Run backends in order until one leaves a usable single-file diff.

    ``chain`` entries are ``(backend, model, argv)`` or
    ``(backend, model, argv, guard)``; a guard for the paid fallback returns
    provenance and may mark the call ``skipped`` before it starts.

    Returns ``(attempts, failure, exit_code, timed_out, stdout, stderr)``.
    The chain moves on only when the working tree is still unchanged
    (``empty_diff``); any other scope failure stops it and is reported.
    """
    attempts, outs, errs = [], [], []
    failure, exit_code, timed_out = _EMPTY_DIFF, None, False
    for order, (backend, model, argv, *guards) in enumerate(chain):
        guard = guards[0](model) if guards else {}
        if guard.get("skipped"):
            attempts.append({"backend": backend, "model": model, "order": order, **guard})
            break
        exit_code, timed_out, stdout, stderr = _run_agent(runner, argv, checkout, _AGENT_TIMEOUT)
        outs.append((backend, _decode(stdout)))
        errs.append((backend, _decode(stderr)))
        failure = _scope_failure(git, checkout, expected_file)
        attempts.append({
            "backend": backend,
            "model": model,
            "exit_code": exit_code,
            "timed_out": timed_out,
            "scope": failure or "ok",
            "order": order,
            **guard,
        })
        if failure != _EMPTY_DIFF:
            break
    return attempts, failure, exit_code, timed_out, _join_logs(outs), _join_logs(errs)


def _execute_fix(runner, git, item, checkout, expected_file, evidence_dir, safe_key,
                repos_root, paid, provenance):
    """Run the selected backend and fill ``provenance``.

    Returns ``(failure, exit_code, timed_out, stdout, stderr)``.
    """
    if selected_backend() == _TIRION_BACKEND:
        command = build_command(item, evidence_dir / f"{safe_key}-run.log")
        exit_code, timed_out, stdout, stderr = _run_agent(runner, command, checkout, _RUNNER_TIMEOUT)
        provenance.update({
            "backend": _TIRION_BACKEND, "model": _TIRION_MODEL,
            "fallback_used": False, "paid_cap_usd": paid["cap"], "exit_code": exit_code,
            "attempts": [{"backend": _TIRION_BACKEND, "exit_code": exit_code, "timed_out": timed_out}],
        })
        return _scope_failure(git, checkout, expected_file), exit_code, timed_out, stdout, stderr
    attempts, failure, exit_code, timed_out, stdout, stderr = _run_chain(
        runner, git, checkout, expected_file, guarded_chain(item, _paid_guard(paid, repos_root))
    )
    last = next(a for a in reversed(attempts) if "skipped" not in a)
    if openrouter_model() is None:
        attempts.append({
            "backend": _OPENROUTER_BACKEND, "model": None,
            "skipped": "no_deepseek_model_configured",
        })
    provenance.update({
        "backend": last["backend"], "model": last["model"],
        "fallback_used": last["order"] > 0, "paid_cap_usd": paid["cap"],
        "exit_code": exit_code, "attempts": attempts,
    })
    return failure, exit_code, timed_out, stdout, stderr


def _paid_guard(paid, repos_root):
    """Return a callable deciding whether a paid fallback call may run."""
    def guard(model):
        if model.endswith(_FREE_SUFFIX):
            return {"paid": False}
        ledger = paid_ledger_path(repos_root=repos_root)
        reserve = paid_reserve_usd()
        allowed, spent = reserve_paid_call(ledger, paid["cap"], reserve, model)
        info = {
            "paid": True, "paid_cap_usd": paid["cap"], "paid_reserved_usd": reserve,
            "paid_spent_usd": spent if spent != float("inf") else None,
        }
        if not allowed:
            info["skipped"] = "paid_cap_reached"
        return info
    return guard


def fix_one(queue, repos_root, runner=None, git=None):
    """Check the checkout, claim one item and run the Fixer on its fix branch.

    A nonempty, single-file working-tree diff can advance to verification
    after a successful run, a nonzero exit or a timeout.
    """
    if runner is None:
        runner = _default_runner
    if git is None:
        git = _default_git

    item = queue.next_queued()
    if item is None:
        return {"claimed": 0}

    dir_name = REPO_PATHS.get(item.repo)
    checkout = str(Path(repos_root) / dir_name) if dir_name is not None else None
    if checkout is not None:
        preflight = git(["status", "--porcelain"], cwd=checkout)
        if preflight.returncode != 0 or preflight.stdout.strip():
            return {
                "claimed": 0,
                "tests_run": 0,
                "failed": 0,
                "blocked": 1,
                "issue_key": item.issue_key,
                "reason": "git_preflight_error" if preflight.returncode else "dirty_checkout",
            }

    queue.set_status(item.issue_key, "attempted")
    branch = None
    provenance = {}
    paid = {"cap": paid_cap_usd()}

    def finish(status, reason, rescued=False):
        queue.set_status(item.issue_key, status)
        return {
            "claimed": 1,
            "tests_run": int(status == _STATUS_TESTS_RUN),
            "failed": int(status == _STATUS_FAILED),
            "issue_key": item.issue_key,
            "branch": branch,
            "status": status,
            "rescued": rescued,
            "reason": reason,
            **provenance,
        }

    if checkout is None:
        return finish(_STATUS_FAILED, "unknown_repo")

    safe_key = _safe_key_fragment(item.issue_key)
    branch = f"crew/{safe_key}"

    if git(["checkout", "main"], cwd=checkout).returncode != 0:
        return finish(_STATUS_FAILED, "checkout_main_error")
    if git(["checkout", "-b", branch], cwd=checkout).returncode != 0:
        return finish(_STATUS_FAILED, "checkout_branch_error")

    evidence_dir = Path(repos_root) / "evidence"
    expected_file = _get(item, "file")
    failure, exit_code, timed_out, stdout, stderr = _execute_fix(
        runner, git, item, checkout, expected_file, evidence_dir, safe_key,
        repos_root, paid, provenance,
    )
    run_ok = not timed_out and exit_code == 0

    _write_text(evidence_dir / f"{safe_key}-stdout.log", stdout, evidence_dir)
    _write_text(evidence_dir / f"{safe_key}-stderr.log", stderr, evidence_dir)

    if failure is not None:
        return finish(_STATUS_FAILED, failure)
    if run_ok:
        return finish(_STATUS_TESTS_RUN, "success")
    return finish(_STATUS_TESTS_RUN, _attempt_reason(exit_code, timed_out), rescued=True)


_RESULT_KEYS = (
    "issue_key", "branch", "status", "rescued", "reason",
    "backend", "model", "fallback_used", "paid_cap_usd", "exit_code", "attempts",
)


def main():
    parser = argparse.ArgumentParser(
        description="Claim queued SonarQube issues and fix them with the configured Fixer backend."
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
    items = []
    try:
        for _ in range(args.max_items):
            result = fix_one(queue, args.repos_root)
            if not result["claimed"]:
                break
            for key in totals:
                totals[key] += result[key]
            items.append({key: result[key] for key in _RESULT_KEYS if key in result})
    finally:
        queue.close()
    print(json.dumps({**totals, "items": items}))


if __name__ == "__main__":
    main()
