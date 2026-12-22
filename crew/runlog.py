"""Shared read-only helpers for run-artifact tools (scorecard, timeline, validator).

Only the Python standard library is used. Every reader here opens files
read-only and tolerates missing or partially written artifacts: a missing
file yields an empty result, malformed JSON lines are skipped and counted,
and an unterminated final line in ``events.jsonl`` (a write interrupted by
a crash) is ignored, matching ``readEvents`` in ``omega/src/runner.mjs``.

An Omega run directory has this layout::

    <run-dir>/events.jsonl
    <run-dir>/budget.json
    <run-dir>/home/nightshift/evidence/queue.sqlite
    <run-dir>/home/nightshift/evidence/verdict-<issue>.json
    <run-dir>/home/nightshift/evidence/morning-report-<YYYY-MM-DD>.md
"""

import json
import tempfile
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

#: Evidence directory inside an Omega state directory.
EVIDENCE_SUBPATH = Path("home") / "nightshift" / "evidence"

#: Paid-fallback spend ledger written by ``crew.fixer``.
PAID_LEDGER_NAME = "nightshift-paid-ledger.json"

_SAFE_KEY_CHARS = re.compile(r"[^A-Za-z0-9_-]")


def safe_key_fragment(issue_key) -> str:
    """Same reduction the Fixer applies to evidence filenames and branches."""
    return _SAFE_KEY_CHARS.sub("-", str(issue_key))


def escape_cell(value) -> str:
    """Make ``value`` safe inside one markdown table cell or line."""
    text = "" if value is None else str(value)
    text = text.replace("|", "\\|")
    for newline in ("\r\n", "\n", "\r"):
        text = text.replace(newline, " ")
    return text


def parse_timestamp(value):
    """Parse an ISO-8601 timestamp (``Z`` suffix allowed) into aware UTC.

    Returns ``None`` when the value is not a parseable timestamp.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)



def allowed_roots() -> list:
    """Trusted roots for operator-supplied paths: the working directory, the
    user's home directory and the system temporary directory."""
    roots = [Path.cwd(), Path.home()]
    try:
        roots.append(Path(tempfile.gettempdir()))
    except (FileNotFoundError, OSError):
        pass  # no usable temp directory: keep cwd and home
    resolved = []
    for root in roots:
        try:
            resolved.append(root.resolve())
        except (OSError, RuntimeError):
            continue
    return resolved


def checked_path(path) -> Path:
    """Resolve a caller-supplied path and require it inside a trusted root.

    Every file these tools read or write is named on the command line by the
    operator (run directory, database, report, output). A literal '..'
    component is refused, and the resolved path must stay inside the working
    directory, the home directory or the temporary directory, mirroring the
    trusted-root containment in crew/queue.py and crew/safety.py.
    """
    # '..' components are fine as long as the resolved path stays in a root.
    resolved = Path(path).expanduser().resolve()
    if not any(resolved.is_relative_to(root) for root in allowed_roots()):
        raise ValueError("refusing path outside the working, home or temp directory: {!r}".format(str(path)))
    return resolved


def read_events(path):
    """Read ``events.jsonl``.

    Returns ``(events, skipped)`` where ``events`` is a list of dicts in
    file order and ``skipped`` counts malformed or non-object lines. A
    missing file yields ``([], 0)``.
    """
    try:
        path = checked_path(path)
    except (OSError, RuntimeError, ValueError):
        return [], 0
    if not path.is_file():
        return [], 0
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return [], 0
    lines = text.split("\n")
    lines.pop()  # trailing "" after final newline, or an unterminated tail
    events, skipped = [], 0
    for line in lines:
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            skipped += 1
            continue
        if isinstance(entry, dict):
            events.append(entry)
        else:
            skipped += 1
    return events, skipped


def read_json(path):
    """Return the parsed JSON object at ``path`` or ``None``."""
    try:
        data = json.loads(checked_path(path).read_text(encoding="utf-8"))
    except (OSError, RuntimeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def evidence_dir_for(run_dir) -> Path:
    """Evidence directory of an Omega run, falling back to the run dir itself."""
    run_dir = Path(run_dir).expanduser()
    nested = run_dir / EVIDENCE_SUBPATH
    return nested if nested.is_dir() else run_dir


_TABLE_QUERIES = {
    "queue": "SELECT * FROM queue ORDER BY rowid",
    "receipts": "SELECT * FROM receipts ORDER BY rowid",
    "attempts": "SELECT * FROM attempts ORDER BY rowid",
}


class ReadOnlyDb:
    """Read-only SQLite access to a run's queue database.

    The connection uses ``mode=ro`` so the tool can never modify a live
    run's state. Tables that do not exist read as empty.
    """

    def __init__(self, db_path):
        self.path = Path(db_path).expanduser()
        self._conn = None
        try:
            self.path = checked_path(db_path)
        except (OSError, RuntimeError, ValueError):
            return
        if self.path.is_file():
            try:
                conn = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
                conn.row_factory = sqlite3.Row
                self._conn = conn
            except sqlite3.Error:
                self._conn = None

    @property
    def available(self) -> bool:
        return self._conn is not None

    def tables(self) -> set:
        if self._conn is None:
            return set()
        try:
            rows = self._conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        except sqlite3.Error:
            self.close()  # unreadable database: report it as unavailable
            return set()
        return {row["name"] for row in rows}

    def rows(self, table: str) -> list:
        """All rows of a supported table; empty if absent."""
        query = _TABLE_QUERIES.get(table)
        if query is None or table not in self.tables():
            return []
        try:
            return [dict(row) for row in self._conn.execute(query)]
        except sqlite3.Error:
            return []

    def close(self):
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def load_verdicts(evidence_dir) -> dict:
    """Load ``verdict-*.json`` files keyed by their inner ``issue_key``."""
    verdicts = {}
    directory = Path(evidence_dir).resolve()
    if not directory.is_dir():
        return verdicts
    for path in sorted(directory.glob("verdict-*.json")):
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError):
            continue
        if not resolved.is_relative_to(directory):
            continue
        data = read_json(resolved)
        if data and isinstance(data.get("issue_key"), str) and data["issue_key"]:
            verdicts[data["issue_key"]] = data
    return verdicts


def find_paid_ledger(run_dir, explicit=None):
    """Locate the paid spend ledger; returns ``(path or None, data or None)``.

    Without an explicit path, search ``<run-dir>``, then the run's evidence
    directory. Parent directories are not searched, so another run's ledger
    can never be attributed to this run.
    """
    if explicit is not None:
        path = Path(explicit).expanduser()
        return path, read_json(path)
    run_dir = Path(run_dir)
    candidates = [
        run_dir / PAID_LEDGER_NAME,
        evidence_dir_for(run_dir) / PAID_LEDGER_NAME,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate, read_json(candidate)
    return None, None


def write_output(path, content: str) -> None:
    """Write ``content`` to ``path``."""
    checked_path(path).write_text(content, encoding="utf-8")
