"""[B28] Markdown night timeline and fallback/spend telemetry for one run.

Read-only. Builds a chronological markdown timeline from a run's
``events.jsonl``: cycle starts, resumes and finishes, Fixer/Verifier
outcomes, provider backoff and rate-limit events, and a heartbeat summary.
It then adds telemetry: event counts by type, provider backoff totals,
the runner's ``budget.json`` counters and the paid-fallback spend ledger
(``nightshift-paid-ledger.json``) when present. Missing artifacts are
reported as absent, never invented.

CLI::

    python3 -m crew.timeline --run-dir <dir> [--output <path>] [--spend-ledger <path>]
"""

import argparse
import sys
from collections import Counter, OrderedDict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.runlog import (
    escape_cell,
    find_paid_ledger,
    parse_timestamp,
    read_events,
    read_json,
    write_output,
)

TICK = chr(96)

#: Known runner budget fields; anything else in budget.json is not printed.
_BUDGET_FIELDS = (
    "night", "admissions", "attempts", "providerFailures", "backoffUntil",
    "maxAdmissions", "maxAttempts", "paidFallback",
)

#: Events that get their own timeline row. Heartbeats are summarised instead.
_TIMELINE_EVENTS = frozenset({
    "cycle_start", "resume", "cycle_finish", "poll_wait", "tool_finish", "disposition",
    "provider_backoff", "queue_exhaustion", "workspace_blocked", "admission",
    "sqlite_disposition", "candidate_reconciled", "checkpoint_disagreement",
    "receipt_reused", "candidate",
})

_BACKOFF_WORDS = ("backoff", "rate_limit", "ratelimit", "429", "quota")


def _code(text) -> str:
    return TICK + escape_cell(text) + TICK


def _is_backoff(entry) -> bool:
    text = " ".join(str(entry.get(k) or "") for k in ("event", "outcome", "reason_code")).lower()
    return any(word in text for word in _BACKOFF_WORDS)


def _fmt_duration(seconds) -> str:
    seconds = round(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}h {minutes:02d}m {secs:02d}s"


def _cycle_labels(events) -> OrderedDict:
    labels = OrderedDict()
    for entry in events:
        cycle = entry.get("cycle_id")
        if isinstance(cycle, str) and cycle not in labels:
            labels[cycle] = len(labels) + 1
    return labels


def summarize(events) -> dict:
    """Compute timeline telemetry from parsed events."""
    stamps = [parse_timestamp(e.get("timestamp_utc")) for e in events]
    stamps = [s for s in stamps if s is not None]
    heartbeats = [parse_timestamp(e.get("timestamp_utc")) for e in events if e.get("event") == "heartbeat"]
    heartbeats = sorted(h for h in heartbeats if h is not None)
    gaps = [(b - a).total_seconds() for a, b in zip(heartbeats, heartbeats[1:])]
    by_event = Counter(str(e.get("event")) for e in events)
    cycles = _cycle_labels(events)
    finished = Counter(str(e.get("outcome")) for e in events
                       if e.get("role") == "runner" and e.get("event") == "cycle_finish")
    return {
        "events": len(events),
        "first_event_utc": min(stamps).isoformat() if stamps else None,
        "last_event_utc": max(stamps).isoformat() if stamps else None,
        "elapsed_seconds": (max(stamps) - min(stamps)).total_seconds() if stamps else 0.0,
        "cycles": len(cycles),
        "resumes": by_event.get("resume", 0),
        "heartbeats": len(heartbeats),
        "max_heartbeat_gap_seconds": max(gaps) if gaps else None,
        "backoff_events": sum(1 for e in events if _is_backoff(e)),
        "cycle_outcomes": dict(sorted(finished.items())),
        "events_by_type": dict(sorted(by_event.items())),
        "run_ids": sorted({str(e.get("run_id")) for e in events if e.get("run_id")}),
    }


def _row(entry, labels) -> str:
    stamp = parse_timestamp(entry.get("timestamp_utc"))
    when = stamp.strftime("%Y-%m-%d %H:%M:%S") if stamp else escape_cell(entry.get("timestamp_utc"))
    cycle = entry.get("cycle_id")
    label = labels.get(cycle, "") if isinstance(cycle, str) else ""
    cells = [when, label, entry.get("role"), entry.get("event"),
             entry.get("issue_key") or "", entry.get("outcome") or "", entry.get("reason_code") or ""]
    return "| " + " | ".join(escape_cell(c) for c in cells) + " |"


def _spend_section(run_dir, spend_ledger) -> list:
    path, ledger = find_paid_ledger(run_dir, spend_ledger)
    lines = ["## Spend telemetry", ""]
    if path is None:
        lines.append("Paid-fallback spend ledger: not present (no paid fallback recorded).")
    elif spend_ledger is not None and not path.exists():
        lines.append("Paid-fallback spend ledger: " + _code(path) + " does not exist.")
    elif ledger is None:
        lines.append("Paid-fallback spend ledger: " + _code(path) + " is present but unreadable.")
    else:
        lines += ["Paid-fallback spend ledger: " + _code(path), "", "| Field | Value |", "| --- | --- |"]
        lines += [f"| {key} | {escape_cell(ledger[key])} |"
                  for key in ("spent_usd", "cap_usd", "reserve_usd", "model") if key in ledger]
    budget_path = Path(run_dir) / "budget.json"
    budget = read_json(budget_path)
    lines += ["", "Runner budget (" + _code("budget.json") + "):", ""]
    if budget is None:
        lines.append("Budget file is present but unreadable." if budget_path.exists() else "Not present.")
    else:
        lines += ["| Field | Value |", "| --- | --- |"]
        lines += [f"| {k} | {escape_cell(budget[k])} |" for k in _BUDGET_FIELDS if k in budget]
    lines.append("")
    return lines


def render_timeline(run_dir, spend_ledger=None) -> str:
    """Render the markdown timeline for ``run_dir``."""
    run_dir = Path(run_dir)
    events, skipped = read_events(run_dir / "events.jsonl")
    stats = summarize(events)
    labels = _cycle_labels(events)
    gap = stats["max_heartbeat_gap_seconds"]
    lines = [
        f"# Night timeline: {escape_cell(run_dir.name)}",
        "",
        (f"Run ids: {escape_cell(', '.join(stats['run_ids']) or 'none')}. "
         f"Events: {stats['events']} (skipped malformed lines: {skipped})."),
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| First event (UTC) | {escape_cell(stats['first_event_utc'] or 'n/a')} |",
        f"| Last event (UTC) | {escape_cell(stats['last_event_utc'] or 'n/a')} |",
        f"| Elapsed | {_fmt_duration(stats['elapsed_seconds'])} ({stats['elapsed_seconds'] / 3600:.2f} h) |",
        f"| Cycles | {stats['cycles']} |",
        f"| Resumes after interruption | {stats['resumes']} |",
        f"| Heartbeats | {stats['heartbeats']} |",
        "| Max heartbeat gap | {} |".format("n/a" if gap is None else f"{gap:.0f} s"),
        f"| Backoff / rate-limit events | {stats['backoff_events']} |",
        "| Cycle outcomes | {} |".format(
            escape_cell(", ".join(f"{k} {v}" for k, v in stats["cycle_outcomes"].items()) or "none")),
        "",
        "## Timeline",
        "",
    ]
    rows = [_row(e, labels) for e in events if str(e.get("event")) in _TIMELINE_EVENTS or _is_backoff(e)]
    if rows:
        lines += ["| Time (UTC) | Cycle | Role | Event | Issue | Outcome | Reason |",
                  "| --- | --- | --- | --- | --- | --- | --- |"] + rows
    else:
        lines.append("No timeline events recorded.")
    lines += ["", "## Event counts", ""]
    if stats["events_by_type"]:
        lines += ["| Event | Count |", "| --- | --- |"]
        lines += [f"| {escape_cell(k)} | {v} |" for k, v in stats["events_by_type"].items()]
    else:
        lines.append("None")
    lines.append("")
    lines += _spend_section(run_dir, spend_ledger)
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Markdown night timeline and telemetry (read-only).")
    parser.add_argument("--run-dir", required=True, help="Omega run/state directory")
    parser.add_argument("--output", help="write markdown here (default: stdout)")
    parser.add_argument("--spend-ledger", help="paid spend ledger path (default: auto-detect)")
    args = parser.parse_args(argv)
    markdown = render_timeline(args.run_dir, args.spend_ledger)
    if args.output:
        write_output(args.output, markdown)
    else:
        sys.stdout.write(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
