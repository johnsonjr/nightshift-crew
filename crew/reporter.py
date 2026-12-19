"""Reporter: summarize the overnight work queue into a morning report.

Only the Python standard library is used. Persistence goes through
``crew.queue.WorkQueue``; the containment barrier for writing goes through
``crew.fixer._write_text``. The Reporter reads the persisted queue and the
Verifier's verdict evidence (``verdict-*.json``) and writes one deterministic
markdown report per UTC day — ``morning-report-<YYYY-MM-DD>.md`` — inside
the evidence directory. It never merges, never pushes, never commits and
never touches the network.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.fixer import _get, _write_text
from crew.queue import STATUSES, WorkQueue

#: Statuses whose items still need a human decision or action, in report
#: order (most urgent first).
NEEDS_HUMAN_STATUSES = ("failed", "attempted", "tests_run", "verified", "pr_opened")

#: One-line next action per needs-human status.
_NEXT_ACTION = {
    "failed": "inspect the failed checks and rerun the fixer or fix the issue by hand",
    "attempted": "inspect the fixer run logs and requeue the item",
    "tests_run": "run the Verifier on this item",
    "pr_opened": "wait for the SonarQube PR quality gate, then run the Verifier",
    "verified": "review the fix and merge the PR",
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
    filename is only a hint). A file is skipped and counted when it cannot
    be parsed as JSON, is not a JSON object, or has no non-empty string
    ``issue_key``. Returns ``(verdicts, skipped)`` where ``verdicts`` maps
    issue_key -> parsed verdict dict and ``skipped`` counts the malformed
    files. A missing directory yields ``({}, 0)``.
    """
    verdicts = {}
    skipped = 0
    directory = Path(evidence_dir)
    for path in sorted(directory.glob("verdict-*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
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
    "| Status | Issue | Repo | File:line | Rule | Message | Next action |\n"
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


def _needs_human_section(items_by_status) -> str:
    """Rows for every needs-human status in ``NEEDS_HUMAN_STATUSES`` order.

    Each row carries the item's repo, file:line, rule, message and a
    one-line next action. Returns ``None`` when nothing needs a human.
    """
    rows = []
    for status in NEEDS_HUMAN_STATUSES:
        for item in items_by_status.get(status, []):
            rows.append(
                f"| {status} "
                f"| {_escape_text(_get(item, 'issue_key'))} "
                f"| {_escape_text(_get(item, 'repo'))} "
                f"| {_escape_text(_location(item))} "
                f"| {_escape_text(_get(item, 'rule'))} "
                f"| {_escape_text(_get(item, 'message'))} "
                f"| {_escape_text(_NEXT_ACTION.get(status, 'review manually'))} |"
            )
    if not rows:
        return "None"
    return "\n".join([_HUMAN_HEADER] + rows)


def _item_table(items) -> str:
    """Five-column item table, or ``None`` when the list is empty."""
    if not items:
        return "None"
    return "\n".join([_ITEM_HEADER] + [_item_row(item) for item in items])


def _verifier_evidence_section(verdicts) -> str:
    """One row per verdict (issue keys sorted): passed, baseline, failed checks.

    Returns ``None`` when no verdict evidence exists.
    """
    if not verdicts:
        return "None"
    lines = [_EVIDENCE_HEADER]
    for key in sorted(verdicts):
        verdict = verdicts[key]
        checks = verdict.get("checks") or {}
        failed = [name for name, ok in checks.items() if not ok]
        lines.append(
            f"| {_escape_text(key)} "
            f"| {_escape_text(verdict.get('repo', ''))} "
            f"| {_escape_text(verdict.get('file', ''))} "
            f"| {_fmt(verdict.get('passed'))} "
            f"| {_fmt(verdict.get('baseline'))} "
            f"| {_escape_text(', '.join(failed) or 'none')} |"
        )
    return "\n".join(lines)


def render_report(items, verdicts, generated_at) -> str:
    """Render the morning report as a deterministic markdown string.

    ``items`` is an iterable of queue items (``crew.queue.QueueItem`` or
    plain dicts; fields are read through the same accessor the fixer uses),
    ``verdicts`` the issue_key-keyed mapping returned by :func:`load_verdicts`
    and ``generated_at`` the timestamp string printed under the title.

    The report has a title, a counts table covering every status in
    ``queue.STATUSES``, a ``Needs a human`` section (failed, attempted,
    tests_run, verified, pr_opened — each row with repo, file:line, rule,
    message and a one-line next action), ``Done`` for merged items,
    ``Still queued``, ``Rejected`` with messages and ``Verifier evidence``
    (passed / baseline / failed checks per verdict). Empty sections render
    ``None``. All item text is escaped so pipes and newlines can never
    forge report rows; identical inputs always produce identical output.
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
        _needs_human_section(items_by_status),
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
        _item_table(items_by_status["rejected"]),
        "",
        "## Verifier evidence",
        "",
        _verifier_evidence_section(verdicts),
        "",
    ]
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
    where ``counts`` is :meth:`WorkQueue.counts_by_status` (every known
    status always present).
    """
    directory = Path(evidence_dir)
    verdicts, skipped = load_verdicts(directory)

    items = queue.all_items()
    generated_at = _now()
    report_date = datetime.now(timezone.utc).date().isoformat()
    report_path = directory / f"morning-report-{report_date}.md"
    content = render_report(items, verdicts, generated_at)

    root = directory.resolve()
    resolved = report_path.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"refusing to write {report_path!r} outside {root!r}")
    _write_text(report_path, content, directory)

    return {
        "report_path": str(resolved),
        "report_name": resolved.name,
        "generated_at": generated_at,
        "verdicts_loaded": len(verdicts),
        "verdicts_skipped": skipped,
        "counts": queue.counts_by_status(),
    }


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
    args = parser.parse_args()

    queue = WorkQueue(args.db)
    try:
        summary = write_report(queue, args.evidence_dir)
    finally:
        queue.close()
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
