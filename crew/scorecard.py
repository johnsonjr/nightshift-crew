"""[B27] Trust ledger and Verifier scorecard for one overnight run.

Read-only. Given an Omega run directory (or an explicit queue database and
evidence directory), this builds a factual scorecard from what the run
actually persisted:

* the queue SQLite database (item status per issue, per project/repo),
* the Verifier's ``verdict-*.json`` evidence (checks, passed/baseline),
* ``events.jsonl`` (Fixer and Verifier outcomes and their reason codes),
* Fixer receipts, when a receipt records backend provenance.

The Fixer backend that produced a candidate is only reported when the run
recorded it; otherwise the ledger says ``not recorded`` rather than
guessing. Nothing is written unless ``--output``/``--json-output`` is given.

CLI::

    python3 -m crew.scorecard --run-dir <dir> [--json] [--output md] [--json-output json]
"""

import argparse
import json
import sys
from collections import Counter, OrderedDict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.queue import STATUSES
from crew.runlog import (
    ReadOnlyDb,
    escape_cell,
    evidence_dir_for,
    load_verdicts,
    read_events,
    safe_key_fragment,
    write_output,
)

NOT_RECORDED = "not recorded"

#: Statuses that count as a Verifier rejection or failure for the scorecard.
_FAILED_STATUSES = ("failed", "rejected")


def _receipt_backends(db_rows) -> dict:
    """Map issue_key -> backend from Fixer receipts that recorded one."""
    backends = {}
    for row in db_rows:
        if row.get("role") != "fixer":
            continue
        try:
            result = json.loads(row.get("result") or "")
        except (TypeError, ValueError):
            continue
        if not isinstance(result, dict):
            continue
        key, backend = result.get("issue_key"), result.get("backend")
        if isinstance(key, str) and isinstance(backend, str) and backend:
            backends[key] = backend
    return backends


def _event_outcomes(events) -> dict:
    """Per issue: last Fixer/Verifier outcome and reason code seen in events."""
    outcomes = {}
    for entry in events:
        key = entry.get("issue_key")
        if not isinstance(key, str) or entry.get("event") != "tool_finish":
            continue
        role = entry.get("role")
        if role not in ("fixer", "verifier"):
            continue
        slot = outcomes.setdefault(key, {})
        slot[role] = {"outcome": entry.get("outcome"), "reason": entry.get("reason_code")}
        backend = entry.get("backend")
        if isinstance(backend, str) and backend:
            slot["backend"] = backend
    return outcomes


def _failed_checks(verdict) -> list:
    checks = verdict.get("checks") if isinstance(verdict, dict) else None
    if not isinstance(checks, dict):
        return []
    return sorted(name for name, ok in checks.items() if ok is False)


def _reason_for(item, verdict, outcome) -> str:
    """Best recorded explanation for a failed or rejected item."""
    status = item.get("status")
    reason = (verdict or {}).get("reason")
    if isinstance(reason, str) and reason.strip() and verdict.get("status", status) == status:
        return reason
    failed = _failed_checks(verdict)
    if failed and status in _FAILED_STATUSES:
        return "failed checks: " + ", ".join(failed)
    verifier = (outcome or {}).get("verifier") or {}
    if status in _FAILED_STATUSES and verifier.get("outcome") == "failed":
        if verifier.get("reason"):
            return "verifier: " + str(verifier["reason"])
        return "verifier: failed" + (" (no verdict file)" if not verdict else "")
    fixer = (outcome or {}).get("fixer") or {}
    if status in _FAILED_STATUSES and fixer.get("reason"):
        return "fixer: " + str(fixer["reason"])
    return ""


def _anchor(item, verdict, evidence_dir: Path) -> dict:
    """Evidence anchors for one item: branch, verdict file, test counts."""
    key = item.get("issue_key")
    if key is None:
        return {"branch": "n/a"}
    anchor = {"branch": "crew/" + safe_key_fragment(key)}
    if verdict:
        anchor["verdict_file"] = "verdict-" + safe_key_fragment(key) + ".json"
        anchor["verdict_present"] = (evidence_dir / anchor["verdict_file"]).is_file()
        anchor["tests_passed"] = verdict.get("passed")
        anchor["tests_baseline"] = verdict.get("baseline")
        anchor["failed_checks"] = _failed_checks(verdict)
    return anchor


def _ledger_row(item, verdict, evidence_dir, backend, base, outcome) -> dict:
    entry = {
        "issue_key": str(item.get("issue_key")),
        "repo": str(item.get("repo") or ""),
        "rule": item.get("rule"),
        "file": item.get("file"),
        "status": item.get("status"),
        "backend": backend,
        "evidence": _anchor(item, verdict, evidence_dir),
    }
    if base:
        entry["evidence"]["base_commit"] = base
    reason = _reason_for(item, verdict, outcome)
    if reason:
        entry["reason"] = reason
    return entry



def _reached_verifier(status, verdict, outcome) -> bool:
    """True when a failed/rejected item was actually judged by the Verifier."""
    if status == "rejected" or verdict:
        return True
    return ((outcome or {}).get("verifier") or {}).get("outcome") in ("failed", "rejected")

def build_scorecard(run_dir=None, db_path=None, evidence_dir=None) -> dict:
    """Compute the scorecard dict for a run. All inputs are read-only."""
    run_dir = Path(run_dir) if run_dir else None
    if evidence_dir is None:
        evidence_dir = Path(db_path).expanduser().parent if db_path is not None else Path(".")
        if run_dir is not None:
            evidence_dir = evidence_dir_for(run_dir)
    evidence_dir = Path(evidence_dir)
    if db_path is None:
        db_path = evidence_dir / "queue.sqlite"
    events, skipped = read_events(run_dir / "events.jsonl") if run_dir else ([], 0)

    with ReadOnlyDb(db_path) as db:
        items = db.rows("queue")
        receipts = db.rows("receipts")
        attempts = {row.get("issue_key"): row for row in db.rows("attempts")}
        db_available = db.available

    verdicts = load_verdicts(evidence_dir)
    receipt_backends = _receipt_backends(receipts)
    outcomes = _event_outcomes(events)

    counts = OrderedDict((status, 0) for status in STATUSES)
    by_project = {}
    by_backend = Counter()
    ledger = []
    reasons = []
    verifier_failed = 0
    for item in sorted(items, key=lambda row: str(row.get("issue_key"))):
        key = str(item.get("issue_key"))
        status = item.get("status")
        repo = str(item.get("repo") or "")
        project = by_project.setdefault(repo, OrderedDict((s, 0) for s in STATUSES))
        if status in counts:
            counts[status] += 1
            project[status] += 1
        outcome = outcomes.get(key, {})
        backend = receipt_backends.get(key) or outcome.get("backend") or NOT_RECORDED
        if status != "queued":
            by_backend[backend] += 1
        verdict = verdicts.get(key)
        base = attempts.get(key, {}).get("base")
        entry = _ledger_row(item, verdict, evidence_dir, backend, base, outcome)
        if status in _FAILED_STATUSES:
            if _reached_verifier(status, verdict, outcome):
                verifier_failed += 1
            reasons.append({"issue_key": key, "status": status, "reason": entry.get("reason", NOT_RECORDED)})
        ledger.append(entry)

    verified = counts.get("verified", 0) + counts.get("merged", 0) + counts.get("pr_opened", 0)
    judged = verified + verifier_failed
    return {
        "run_dir": str(run_dir) if run_dir else None,
        "db": str(db_path),
        "db_available": db_available,
        "events_read": len(events),
        "events_skipped": skipped,
        "items": len(items),
        "counts": dict(counts),
        "verifier": {
            "accepted": verified,
            "not_accepted": verifier_failed,
            "failed_before_verifier": sum(counts.get(s, 0) for s in _FAILED_STATUSES) - verifier_failed,
            "acceptance_rate": round(verified / judged, 4) if judged else None,
            "verdict_files": len(verdicts),
        },
        "by_project": {repo: dict(c) for repo, c in sorted(by_project.items())},
        "by_backend": dict(sorted(by_backend.items())),
        "reasons": reasons,
        "ledger": ledger,
    }


def _table(header, rows) -> str:
    if not rows:
        return "None"
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(escape_cell(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def _nonzero(counts) -> str:
    parts = [f"{status} {n}" for status, n in counts.items() if n]
    return ", ".join(parts) or "none"


def _tests_cell(evidence) -> str:
    if "verdict_file" not in evidence:
        return "n/a"
    passed = evidence.get("tests_passed")
    baseline = evidence.get("tests_baseline")
    return "{} / {}".format("n/a" if passed is None else passed, "n/a" if baseline is None else baseline)


def render_markdown(card: dict, heading: str = "## Trust ledger and Verifier scorecard") -> str:
    """Render a scorecard dict as deterministic markdown."""
    verifier = card["verifier"]
    rate = verifier["acceptance_rate"]
    rate_text = "n/a" if rate is None else "{:.0%}".format(rate)
    lines = [
        heading,
        "",
        "Items: {}. Verifier accepted: {}. Not accepted (failed/rejected): {}. "
        "Acceptance rate: {}. Verdict files: {}.".format(
            card["items"], verifier["accepted"], verifier["not_accepted"], rate_text,
            verifier["verdict_files"],
        ),
        "",
        "### Status counts",
        "",
        _table(["Status", "Count"], list(card["counts"].items())),
        "",
        "### By project",
        "",
        _table(["Project", "Statuses"], [(repo, _nonzero(c)) for repo, c in card["by_project"].items()]),
        "",
        "### By Fixer backend",
        "",
        _table(["Backend", "Items"], list(card["by_backend"].items())),
        "",
        "### Failure and rejection reasons",
        "",
        _table(["Issue", "Status", "Reason"],
               [(r["issue_key"], r["status"], r["reason"]) for r in card["reasons"]]),
        "",
        "### Trust ledger",
        "",
        _table(
            ["Issue", "Project", "Status", "Backend", "Branch", "Tests passed/baseline", "Failed checks"],
            [
                (
                    e["issue_key"], e["repo"], e["status"], e["backend"], e["evidence"]["branch"],
                    _tests_cell(e["evidence"]),
                    ", ".join(e["evidence"].get("failed_checks") or []) or "none",
                )
                for e in card["ledger"]
            ],
        ),
        "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Trust ledger and Verifier scorecard for a run (read-only).")
    parser.add_argument("--run-dir", help="Omega run/state directory")
    parser.add_argument("--db", help="queue SQLite path (default: <run-dir>/home/nightshift/evidence/queue.sqlite)")
    parser.add_argument("--evidence-dir", help="directory with verdict-*.json (default: derived from --run-dir)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of markdown")
    parser.add_argument("--output", help="write markdown to this file")
    parser.add_argument("--json-output", help="write JSON to this file")
    args = parser.parse_args(argv)
    if not (args.run_dir or args.db):
        parser.error("one of --run-dir or --db is required")
    card = build_scorecard(args.run_dir, args.db, args.evidence_dir)
    markdown = render_markdown(card)
    as_json = json.dumps(card, indent=2, sort_keys=True, default=str) + "\n"
    if args.output:
        write_output(args.output, markdown)
    if args.json_output:
        write_output(args.json_output, as_json)
    sys.stdout.write(as_json if args.json else markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
