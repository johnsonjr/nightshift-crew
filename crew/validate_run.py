"""[W1] Read-only post-run validator for the unattended qualifying run.

Checks, against a finished Omega run directory:

1. duration: last minus first event timestamp is at least --min-hours.
2. heartbeats: at least one heartbeat, and no heartbeat gap (including
   the run start and end) above --max-heartbeat-gap seconds.
3. no_duplicate_verified: no issue key has more than one Verifier
   tool_finish with outcome verified, and no issue is fixed again after
   it was verified.
4. crash_recovery: the run log shows a resume (runner resume), a recovered
   disposition (verdict_recovered, verification_interrupted,
   evaluate_preserved), or a passing drill result (drill-result.json with
   pass true) in the run dir or given via --crash-evidence.
5. morning_report: a morning report exists (--report or the newest
   morning-report-*.md in the evidence dir), has the expected title and
   sections, and lists every non-queued queue item.

Exit status is 0 only when every check passes. Nothing is modified.

CLI::

    python3 -m crew.validate_run --run-dir <dir> [--min-hours 6.0] [--report <path>] [--json]
"""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.queue import STATUSES
from crew.runlog import (
    checked_path,
    ReadOnlyDb,
    escape_cell,
    evidence_dir_for,
    parse_timestamp,
    read_events,
    read_json,
)

DEFAULT_MIN_HOURS = 6.0
DEFAULT_MAX_HEARTBEAT_GAP = 180.0

_RECOVERY_REASONS = frozenset({"verdict_recovered", "verification_interrupted", "evaluate_preserved"})
_REPORT_ANCHORS = ("# Nightshift morning report", "## Counts", "## Needs a human", "## Verifier evidence")


def _check(name, passed, detail) -> dict:
    return {"check": name, "passed": bool(passed), "detail": detail}


def _stamps(events, heartbeats_only=False) -> list:
    out = [parse_timestamp(e.get("timestamp_utc")) for e in events
           if not heartbeats_only or e.get("event") == "heartbeat"]
    return sorted(s for s in out if s is not None)


def check_duration(events, min_hours) -> dict:
    stamps = _stamps(events)
    if len(stamps) < 2:
        return _check("duration", False, "fewer than two timestamped events")
    hours = (stamps[-1] - stamps[0]).total_seconds() / 3600
    return _check("duration", hours >= min_hours,
                  "elapsed {:.2f} h (required >= {:.2f} h), {} to {}".format(
                      hours, min_hours, stamps[0].isoformat(), stamps[-1].isoformat()))


def check_heartbeats(events, max_gap) -> dict:
    beats = _stamps(events, heartbeats_only=True)
    if not beats:
        return _check("heartbeats", False, "no heartbeats recorded")
    edges = _stamps(events)
    points = [edges[0]] + beats + [edges[-1]]
    worst = max((b - a).total_seconds() for a, b in zip(points, points[1:]))
    return _check("heartbeats", worst <= max_gap,
                  "{} heartbeats, max gap {:.0f} s (allowed <= {:.0f} s)".format(len(beats), worst, max_gap))


def _is_verified_event(e) -> bool:
    return (e.get("role") == "verifier" and e.get("event") == "tool_finish"
            and e.get("outcome") == "verified" and isinstance(e.get("issue_key"), str))


def _fixed_after_verified(events, key) -> bool:
    seen_verified = False
    for e in events:
        if e.get("issue_key") != key:
            continue
        if _is_verified_event(e):
            seen_verified = True
        elif seen_verified and e.get("role") == "fixer" and e.get("event") == "tool_start":
            return True
    return False


def check_duplicates(events, queue_items) -> dict:
    verified = Counter(e.get("issue_key") for e in events if _is_verified_event(e))
    problems = {key for key, n in verified.items() if n > 1}
    problems |= {key for key in verified if _fixed_after_verified(events, key)}
    detail = "{} verified outcomes for {} issue keys".format(sum(verified.values()), len(verified))
    if queue_items is not None:
        problems |= {k for k, n in Counter(i.get("issue_key") for i in queue_items).items() if n > 1}
    if problems:
        detail += "; repeated: " + ", ".join(sorted(map(str, problems)))
    return _check("no_duplicate_verified", not problems, detail)


def _drill_passed(paths) -> list:
    found = []
    for path in paths:
        path = Path(path)
        if path.is_file():
            candidates = [path]
        elif path.is_dir():
            candidates = sorted(path.rglob("drill-result.json"))
        else:
            candidates = []
        found += [str(c) for c in candidates if (read_json(c) or {}).get("pass") is True]
    return found


def check_crash_recovery(events, run_dir, crash_evidence) -> dict:
    signals = []
    resumes = sum(1 for e in events if e.get("role") == "runner" and e.get("event") == "resume")
    if resumes:
        signals.append("{} runner resume event(s)".format(resumes))
    recovered = Counter(str(e.get("reason_code")) for e in events
                        if e.get("event") == "sqlite_disposition" and isinstance(e.get("reason_code"), str)
                        and e.get("reason_code") in _RECOVERY_REASONS)
    signals += ["{} {}".format(n, reason) for reason, n in sorted(recovered.items())]
    signals += ["passing drill " + d for d in _drill_passed([run_dir] + list(crash_evidence or []))]
    return _check("crash_recovery", bool(signals), "; ".join(signals) or "no crash-recovery evidence found")


def _find_report(evidence_dir: Path, explicit):
    if explicit:
        path = Path(explicit).expanduser()
        return path if path.is_file() else None
    reports = sorted(evidence_dir.glob("morning-report-*.md"))
    return reports[-1] if reports else None



def _issue_cells(text) -> set:
    """Issue keys listed in the issue column of the report's tables.

    Tables that start with a Status column carry the issue in the second
    column; tables that start with Issue carry it in the first. Other
    columns (reasons, messages) are ignored.
    """
    cells = set()
    issue_column = None
    for line in text.splitlines():
        row = line.strip()
        if not (row.startswith("| ") and row.endswith(" |")):
            issue_column = None
            continue
        parts = [c.strip() for c in row[2:-2].split(" | ")]
        if parts[0] in ("Status", "Issue"):
            issue_column = 1 if parts[0] == "Status" else 0
            continue
        if issue_column is None and parts[0] in STATUSES:
            issue_column = 1  # status-first row in a table without a header
        if issue_column is not None and len(parts) > issue_column:
            cells.add(parts[issue_column])
    return cells

def check_morning_report(evidence_dir, queue_items, explicit) -> dict:
    report = _find_report(Path(evidence_dir), explicit)
    if report is None:
        return _check("morning_report", False, "no morning report found")
    try:
        text = checked_path(report).read_text(encoding="utf-8", errors="replace")
    except (OSError, RuntimeError, ValueError):
        return _check("morning_report", False, "cannot read {}".format(report))
    if queue_items is None:
        return _check("morning_report", False, report.name + ": queue unreadable, item coverage not checked")
    missing = [a for a in _REPORT_ANCHORS if a not in text]
    cells = _issue_cells(text)
    absent = sorted(str(i.get("issue_key")) for i in queue_items
                    if i.get("status") != "queued" and escape_cell(i.get("issue_key")).strip() not in cells)
    detail = report.name + ": " + ("missing sections " + ", ".join(missing) if missing else "all sections present")
    if absent:
        detail += "; items not listed: " + ", ".join(absent)
    return _check("morning_report", not missing and not absent, detail)


def validate(run_dir, min_hours=DEFAULT_MIN_HOURS, report=None, crash_evidence=None,
             max_heartbeat_gap=DEFAULT_MAX_HEARTBEAT_GAP) -> dict:
    """Run every check and return a dict with passed and checks."""
    run_dir = Path(run_dir)
    events, skipped = read_events(run_dir / "events.jsonl")
    evidence_dir = evidence_dir_for(run_dir)
    try:
        with ReadOnlyDb(evidence_dir / "queue.sqlite") as db:
            queue_items = db.rows("queue") if "queue" in db.tables() else None
    except sqlite3.Error:
        queue_items = None
    checks = [
        check_duration(events, min_hours),
        check_heartbeats(events, max_heartbeat_gap),
        check_duplicates(events, queue_items),
        check_crash_recovery(events, run_dir, crash_evidence),
        check_morning_report(evidence_dir, queue_items, report),
    ]
    return {
        "run_dir": str(run_dir),
        "events_read": len(events),
        "events_skipped": skipped,
        "passed": all(c["passed"] for c in checks),
        "checks": checks,
    }


def render_text(result) -> str:
    lines = ["Run: {} ({} events, {} malformed lines skipped)".format(
        result["run_dir"], result["events_read"], result["events_skipped"])]
    for c in result["checks"]:
        lines.append("[{}] {}: {}".format("PASS" if c["passed"] else "FAIL", c["check"], c["detail"]))
    lines.append("RESULT: " + ("PASS" if result["passed"] else "FAIL"))
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Validate an unattended run's evidence (read-only).")
    parser.add_argument("--run-dir", required=True, help="Omega run/state directory")
    parser.add_argument("--min-hours", type=float, default=DEFAULT_MIN_HOURS)
    parser.add_argument("--max-heartbeat-gap", type=float, default=DEFAULT_MAX_HEARTBEAT_GAP,
                        help="seconds (default: 180)")
    parser.add_argument("--report", help="morning report path (default: newest in the evidence dir)")
    parser.add_argument("--crash-evidence", action="append", default=[],
                        help="drill-result.json or directory containing one (repeatable)")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    result = validate(args.run_dir, args.min_hours, args.report, args.crash_evidence, args.max_heartbeat_gap)
    sys.stdout.write(json.dumps(result, indent=2) + "\n" if args.json else render_text(result))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
