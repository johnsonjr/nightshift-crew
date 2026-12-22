"""Reporter: summarize the overnight work queue into a morning report.

Only the Python standard library is used. The CLI opens the persisted queue
read-only. The Reporter reads the queue and the
Verifier's verdict evidence (``verdict-*.json``) and writes one deterministic
markdown report per UTC day — ``morning-report-<YYYY-MM-DD>.md`` — inside
the evidence directory. It never merges, never pushes, never commits and
never touches the network.
"""

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.fixer import _get, _write_text
from crew.queue import STATUSES
from crew.scorecard import build_scorecard
from crew.scorecard import render_markdown as render_scorecard

#: Statuses whose items still need a human decision or action, in report
#: order (most urgent first).
NEEDS_HUMAN_STATUSES = ("failed", "attempted", "tests_run", "verified", "pr_opened")

_NEXT_ACTION = {
    "failed": "Inspect the cause and preserved evidence. No automatic retry.",
    "attempted": "Investigate interrupted work before any disposition.",
    "tests_run": "Independent verification pending.",
    "verified": "Review local evidence and confirm PR/gate state.",
    "pr_opened": "Inspect the actual PR and its current Sonar analysis.",
    "rejected": "Review the recorded rejection rationale if appropriate.",
}


def _now() -> str:
    """UTC timestamp in a stable, sortable ISO-8601 form."""
    return datetime.now(timezone.utc).isoformat()


def _escape_text(value) -> str:
    """Make ``value`` safe for one markdown line.

    Pipes are escaped (``|`` -> ``\\|``) and CR/LF are collapsed to single
    spaces so no injected text can break the report layout or forge a row.
    """
    text = "" if value is None else str(value)
    text = text.replace("|", "\\|")
    for newline in ("\r\n", "\n", "\r"):
        text = text.replace(newline, " ")
    return text


def _fmt(value) -> str:
    """Render a verdict number for the evidence table (``None`` -> ``n/a``)."""
    if value is None:
        return "n/a"
    return _escape_text(value)


def _location(item) -> str:
    """``file:line`` for an item; bare file when the issue is file-level."""
    file_ = _get(item, "file")
    line = _get(item, "line", 0)
    return f"{file_}:{line}" if line else str(file_)


def load_verdicts(evidence_dir):
    """Load ``verdict-*.json`` evidence files into a dict.

    Files are keyed by the ``issue_key`` stored *inside* each JSON (the
    filename is only a hint). Files outside the resolved evidence directory
    and files without a valid JSON object and non-empty string ``issue_key``
    are skipped. Returns ``(verdicts, skipped)``, with verdicts keyed by issue
    and the count of skipped files. A missing directory yields ``({}, 0)``.
    """
    verdicts = {}
    skipped = 0
    directory = Path(evidence_dir).resolve()
    for path in sorted(directory.glob("verdict-*.json")):
        try:
            resolved = path.resolve()
            if not resolved.is_relative_to(directory):
                skipped += 1
                continue
            data = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, RuntimeError, ValueError):
            skipped += 1
            continue
        if not isinstance(data, dict):
            skipped += 1
            continue
        if not isinstance(data.get("issue_key"), str) or not data["issue_key"]:
            skipped += 1
            continue
        verdicts[data["issue_key"]] = data
    return verdicts, skipped


_ITEM_HEADER = (
    "| Issue | Repo | File:line | Rule | Message |\n"
    "| --- | --- | --- | --- | --- |"
)

_HUMAN_HEADER = (
    "| Status | Issue | Repo | File:line | Rule | Message | Reason | Next action |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- |"
)

_REJECTED_HEADER = (
    "| Issue | Repo | File:line | Rule | Message | Reason | Next action |\n"
    "| --- | --- | --- | --- | --- | --- | --- |"
)

_EVIDENCE_HEADER = (
    "| Issue | Repo | File | Passed | Baseline | Failed checks |\n"
    "| --- | --- | --- | ---: | ---: | --- |"
)


def _item_row(item) -> str:
    """One markdown table row for an item: key, repo, file:line, rule, message."""
    return (
        f"| {_escape_text(_get(item, 'issue_key'))} "
        f"| {_escape_text(_get(item, 'repo'))} "
        f"| {_escape_text(_location(item))} "
        f"| {_escape_text(_get(item, 'rule'))} "
        f"| {_escape_text(_get(item, 'message'))} |"
    )


def _counts_table(counts) -> str:
    """Counts table with one row per status in ``STATUSES`` (queue order)."""
    lines = ["| Status | Count |", "| --- | ---: |"]
    for status in STATUSES:
        lines.append(f"| {status} | {counts.get(status, 0)} |")
    return "\n".join(lines)


def _failed_checks(verdict) -> list:
    checks = verdict.get("checks")
    if not isinstance(checks, dict):
        return []
    return [name for name, passed in checks.items() if passed is False]


def _recorded_reason(item, status, verdicts) -> str:
    issue_key = _get(item, "issue_key")
    verdict = verdicts.get(issue_key, {})
    if verdict.get("issue_key") == issue_key and verdict.get("status", status) == status:
        reason = verdict.get("reason")
        if isinstance(reason, str) and reason.strip():
            return reason.strip()
        if status == "failed":
            failed = _failed_checks(verdict)
            if failed:
                return f"Failed verifier checks: {', '.join(failed)}"
    return "reason unavailable"


def _action_row(item, status, verdicts) -> str:
    reason = ""
    if status in ("failed", "rejected"):
        reason = _recorded_reason(item, status, verdicts)
    return f"{_item_row(item)} {_escape_text(reason)} | {_NEXT_ACTION[status]} |"


def _needs_human_section(items_by_status, verdicts) -> str:
    """Rows for every needs-human status in ``NEEDS_HUMAN_STATUSES`` order.

    Failed rows include a reason. Each row includes a one-line next action.
    """
    rows = []
    for status in NEEDS_HUMAN_STATUSES:
        for item in items_by_status.get(status, []):
            rows.append(f"| {status} {_action_row(item, status, verdicts)}")
    if not rows:
        return "None"
    return "\n".join([_HUMAN_HEADER] + rows)


def _item_table(items) -> str:
    """Five-column item table, or ``None`` when the list is empty."""
    if not items:
        return "None"
    return "\n".join([_ITEM_HEADER] + [_item_row(item) for item in items])


def _rejected_section(items, verdicts) -> str:
    if not items:
        return "None"
    rows = [_action_row(item, "rejected", verdicts) for item in items]
    return "\n".join([_REJECTED_HEADER] + rows)


def _verifier_evidence_section(verdicts) -> str:
    """One row per verdict (issue keys sorted): passed, baseline, failed checks.

    Returns ``None`` when no verdict evidence exists.
    """
    if not verdicts:
        return "None"
    lines = [_EVIDENCE_HEADER]
    for key in sorted(verdicts):
        verdict = verdicts[key]
        failed = _failed_checks(verdict)
        lines.append(
            f"| {_escape_text(key)} "
            f"| {_escape_text(verdict.get('repo', ''))} "
            f"| {_escape_text(verdict.get('file', ''))} "
            f"| {_fmt(verdict.get('passed'))} "
            f"| {_fmt(verdict.get('baseline'))} "
            f"| {_escape_text(', '.join(failed) or 'none')} |"
        )
    return "\n".join(lines)


def render_report(items, verdicts, generated_at, scorecard=None) -> str:
    """Render the morning report as a deterministic markdown string.

    ``items`` is an iterable of queue items (``crew.queue.QueueItem`` or
    plain dicts; fields are read through the same accessor the fixer uses),
    ``verdicts`` the issue_key-keyed mapping returned by :func:`load_verdicts`
    and ``generated_at`` the timestamp string printed under the title.

    The report has a title, a counts table covering every status in
    ``queue.STATUSES``, a ``Needs a human`` section (failed, attempted,
    tests_run, verified, pr_opened — each row with repo, file:line, rule,
    message and a one-line next action), ``Done`` for merged items,
    ``Still queued``, ``Rejected`` with next actions, and ``Verifier evidence``
    (passed / baseline / failed checks per verdict). Empty sections render
    ``None``. Failed and rejected rows include reasons from matching verdicts
    when available. All item text is escaped so pipes and newlines can never
    forge report rows; identical inputs always produce identical output.
    When scorecard (a crew.scorecard.build_scorecard dict) is given, a
    trust ledger and Verifier scorecard section is appended; otherwise the
    report is unchanged.
    """
    items_by_status = {status: [] for status in STATUSES}
    for item in items:
        status = _get(item, "status")
        if status in items_by_status:
            items_by_status[status].append(item)
    counts = {status: len(items_by_status[status]) for status in STATUSES}

    sections = [
        "# Nightshift morning report",
        "",
        f"Generated: {_escape_text(generated_at)}",
        "",
        "## Counts",
        "",
        _counts_table(counts),
        "",
        "## Needs a human",
        "",
        _needs_human_section(items_by_status, verdicts),
        "",
        "## Done",
        "",
        _item_table(items_by_status["merged"]),
        "",
        "## Still queued",
        "",
        _item_table(items_by_status["queued"]),
        "",
        "## Rejected",
        "",
        _rejected_section(items_by_status["rejected"], verdicts),
        "",
        "## Verifier evidence",
        "",
        _verifier_evidence_section(verdicts),
        "",
    ]
    if scorecard is not None:
        sections += [render_scorecard(scorecard), ""]
    return "\n".join(sections)


def write_report(queue, evidence_dir) -> dict:
    """Write today's morning report and return a summary counts dict.

    Reads every item from ``queue`` (a :class:`crew.queue.WorkQueue`), loads
    the Verifier evidence from ``evidence_dir``, renders the report and
    writes it to ``morning-report-<YYYY-MM-DD>.md`` (UTC date) inside
    ``evidence_dir``. The resolved target path must be inside
    ``evidence_dir.resolve()`` or a :class:`ValueError` is raised and
    nothing is written — the same containment barrier the fixer's evidence
    writer enforces. Returns ``{'report_path', 'report_name',
    'generated_at', 'verdicts_loaded', 'verdicts_skipped', 'counts'}``
    with counts for every known status from the items used in the report.
    """
    return _write_report(queue.all_items(), evidence_dir)


def _write_report(items, evidence_dir, scorecard=None) -> dict:
    directory = Path(evidence_dir).resolve()
    verdicts, skipped = load_verdicts(directory)

    generated_at = _now()
    report_date = generated_at[:10]
    report_path = directory / f"morning-report-{report_date}.md"
    content = render_report(items, verdicts, generated_at, scorecard)

    _write_text(report_path, content, directory)
    resolved = report_path.resolve()

    counts = dict.fromkeys(STATUSES, 0)
    for item in items:
        status = _get(item, "status")
        if status in counts:
            counts[status] += 1

    return {
        "report_path": str(resolved),
        "report_name": resolved.name,
        "generated_at": generated_at,
        "verdicts_loaded": len(verdicts),
        "verdicts_skipped": skipped,
        "counts": counts,
    }


def _read_queue(db_path) -> list:
    path = Path(db_path).expanduser()
    if ".." in path.parts:
        raise ValueError(f"refusing to open db {db_path!r}: '..' path component")
    root = (Path.home() / "nightshift" / "evidence").resolve()
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"refusing to open db {db_path!r} outside {root!r}")

    with closing(sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM queue ORDER BY created_at ASC, rowid ASC")
        return [dict(row) for row in rows]


def main():
    parser = argparse.ArgumentParser(
        description="Write the morning report from the queue and Verifier evidence."
    )
    parser.add_argument("--db", required=True, help="path to the queue SQLite file")
    parser.add_argument(
        "--evidence-dir",
        default=os.path.expanduser("~/nightshift/evidence"),
        help="directory holding verdict evidence and reports (default: ~/nightshift/evidence)",
    )
    parser.add_argument(
        "--scorecard",
        action="store_true",
        help="append the trust ledger and Verifier scorecard (read-only)",
    )
    parser.add_argument(
        "--run-dir",
        help="Omega run directory whose events.jsonl adds Fixer reason codes to the scorecard",
    )
    args = parser.parse_args()

    scorecard = None
    if args.scorecard:
        scorecard = build_scorecard(args.run_dir, args.db, args.evidence_dir)
    summary = _write_report(_read_queue(args.db), args.evidence_dir, scorecard)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
