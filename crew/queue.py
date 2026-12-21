"""Persisted work queue backed by SQLite.

Only the Python standard library is used. Items are identified by a unique
``issue_key``, which serves as the idempotency identity: enqueueing an issue
that already exists in any status is a no-op.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

#: Valid statuses an item may move through. Order is informational only.
STATUSES = (
    "queued",
    "attempted",
    "tests_run",
    "pr_opened",
    "verified",
    "merged",
    "failed",
    "rejected",
)

_INITIAL_STATUS = "queued"


def _now() -> str:
    """UTC timestamp in a stable, sortable ISO-8601 form."""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class QueueItem:
    issue_key: str
    repo: str
    rule: str
    file: str
    line: int
    severity: str
    status: str = _INITIAL_STATUS
    created_at: str = ""
    updated_at: str = ""
    message: str = ""


class WorkQueue:
    """A durable work queue stored in a single SQLite file."""

    def __init__(self, db_path, *, allowed_root: Optional[Path] = None):
        # Reject any literal '..' path component before any filesystem
        # access or connection happens.
        if ".." in Path(db_path).parts:
            raise ValueError(
                f"refusing to open db {db_path!r}: '..' path component"
            )

        # Expand ~ on the input path.
        db_path = str(Path(db_path).expanduser())

        # If no explicit allowed_root, default to ~ / nightshift / evidence.
        if allowed_root is None:
            allowed_root = Path.home() / "nightshift" / "evidence"
        root = Path(allowed_root).resolve()

        # Resolve the db_path and validate it stays inside allowed_root.
        # This prevents writing outside the evidence directory (mirrors
        # _write_text containment in fixer.py).
        resolved = Path(db_path).resolve()
        if not resolved.is_relative_to(root):
            raise ValueError(
                f"refusing to open db {db_path!r} outside {root!r}"
            )

        self.db_path = str(resolved)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS queue (
                issue_key  TEXT PRIMARY KEY,
                repo       TEXT NOT NULL,
                rule       TEXT NOT NULL,
                file       TEXT NOT NULL,
                line       INTEGER NOT NULL,
                severity   TEXT NOT NULL,
                message    TEXT NOT NULL DEFAULT '',
                status     TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        # Migration: databases created before the message column existed lack
        # it; add it so old queue files keep working.
        columns = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(queue)")
        }
        if "message" not in columns:
            self._conn.execute(
                "ALTER TABLE queue ADD COLUMN message TEXT NOT NULL DEFAULT ''"
            )
        self._conn.commit()

    def close(self):
        self._conn.close()

    def enqueue(self, item: QueueItem) -> bool:
        """Insert ``item`` as queued. Returns False if issue_key already
        exists in any status, True when a new row was inserted."""
        existing = self._conn.execute(
            "SELECT 1 FROM queue WHERE issue_key = ?", (item.issue_key,)
        ).fetchone()
        if existing is not None:
            return False
        now = _now()
        self._conn.execute(
            """
            INSERT INTO queue (issue_key, repo, rule, file, line, severity,
                               message, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.issue_key,
                item.repo,
                item.rule,
                item.file,
                item.line,
                item.severity,
                item.message,
                _INITIAL_STATUS,
                now,
                now,
            ),
        )
        self._conn.commit()
        return True

    def next_queued(self) -> Optional[QueueItem]:
        """Return the oldest queued item (by creation order), or None."""
        row = self._conn.execute(
            """
            SELECT * FROM queue
            WHERE status = ?
            ORDER BY created_at ASC, rowid ASC
            LIMIT 1
            """,
            (_INITIAL_STATUS,),
        ).fetchone()
        return self._row_to_item(row) if row is not None else None

    def all_items(self) -> list:
        """Return every item in the queue, ordered by creation time."""
        rows = self._conn.execute(
            """
            SELECT * FROM queue
            ORDER BY created_at ASC, rowid ASC
            """
        ).fetchall()
        return [self._row_to_item(row) for row in rows]

    def set_status(self, issue_key: str, status: str) -> bool:
        """Move an item to ``status``, bumping updated_at. Returns True if a
        row was updated. Raises ValueError on an unknown status."""
        if status not in STATUSES:
            raise ValueError(f"unknown status: {status!r}")
        cursor = self._conn.execute(
            "UPDATE queue SET status = ?, updated_at = ? WHERE issue_key = ?",
            (status, _now(), issue_key),
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def get(self, issue_key: str) -> Optional[QueueItem]:
        """Return the item with this issue_key, or None."""
        row = self._conn.execute(
            "SELECT * FROM queue WHERE issue_key = ?", (issue_key,)
        ).fetchone()
        return self._row_to_item(row) if row is not None else None

    def counts_by_status(self) -> Dict[str, int]:
        """Number of items per status; every known status is always present."""
        counts: Dict[str, int] = {status: 0 for status in STATUSES}
        for row in self._conn.execute(
            "SELECT status, COUNT(*) AS n FROM queue GROUP BY status"
        ):
            data = dict(row)
            counts[data["status"]] = data["n"]
        return counts

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> QueueItem:
        data = dict(row)
        return QueueItem(
            issue_key=data["issue_key"],
            repo=data["repo"],
            rule=data["rule"],
            file=data["file"],
            line=data["line"],
            severity=data["severity"],
            status=data["status"],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            message=data.get("message", ""),
        )
