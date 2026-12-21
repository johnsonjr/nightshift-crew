"""Tests for the SQLite-backed work queue."""

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.queue import STATUSES, QueueItem, WorkQueue


@pytest.fixture
def queue(tmp_path):
    q = WorkQueue(tmp_path / "queue.db", allowed_root=tmp_path)
    yield q
    q.close()


def make_item(issue_key="CLICK-1", status=None, **overrides):
    fields = dict(
        issue_key=issue_key,
        repo="johnsonjr/click",
        rule="python:S1234",
        file="click/core.py",
        line=42,
        severity="MAJOR",
    )
    fields.update(overrides)
    return QueueItem(**fields)


class TestEnqueue:
    def test_enqueue_new_item_returns_true(self, queue):
        assert queue.enqueue(make_item()) is True

    def test_enqueue_new_item_stored_as_queued(self, queue):
        queue.enqueue(make_item())
        item = queue.get("CLICK-1")
        assert item is not None
        assert item.status == "queued"

    def test_enqueue_sets_timestamps(self, queue):
        queue.enqueue(make_item())
        item = queue.get("CLICK-1")
        assert item.created_at != ""
        assert item.created_at == item.updated_at

    def test_enqueue_is_idempotent(self, queue):
        assert queue.enqueue(make_item()) is True
        assert queue.enqueue(make_item()) is False

    def test_duplicate_enqueue_does_not_overwrite(self, queue):
        queue.enqueue(make_item())
        queue.enqueue(make_item(severity="CRITICAL", repo="other/repo"))
        item = queue.get("CLICK-1")
        assert item.severity == "MAJOR"
        assert item.repo == "johnsonjr/click"

    def test_enqueue_idempotent_even_after_status_change(self, queue):
        queue.enqueue(make_item())
        queue.set_status("CLICK-1", "failed")
        assert queue.enqueue(make_item()) is False
        assert queue.get("CLICK-1").status == "failed"

    def test_distinct_issue_keys_are_independent(self, queue):
        assert queue.enqueue(make_item("CLICK-1")) is True
        assert queue.enqueue(make_item("CLICK-2")) is True
        assert queue.get("CLICK-2").issue_key == "CLICK-2"


class TestStatusTransitions:
    def test_set_status_updates_status_and_timestamp(self, queue):
        queue.enqueue(make_item())
        before = queue.get("CLICK-1").updated_at
        assert queue.set_status("CLICK-1", "attempted") is True
        after = queue.get("CLICK-1")
        assert after.status == "attempted"
        assert after.updated_at >= before

    def test_set_status_through_full_lifecycle(self, queue):
        queue.enqueue(make_item())
        for status in ("attempted", "tests_run", "pr_opened", "verified", "merged"):
            assert queue.set_status("CLICK-1", status) is True
            assert queue.get("CLICK-1").status == status

    def test_set_status_unknown_key_returns_false(self, queue):
        assert queue.set_status("NOPE-1", "queued") is False

    def test_set_status_invalid_status_raises(self, queue):
        queue.enqueue(make_item())
        with pytest.raises(ValueError):
            queue.set_status("CLICK-1", "bogus")

    def test_get_missing_key_returns_none(self, queue):
        assert queue.get("NOPE-1") is None


class TestNextQueued:
    def test_next_queued_returns_none_when_empty(self, queue):
        assert queue.next_queued() is None

    def test_next_queued_returns_none_when_none_are_queued(self, queue):
        queue.enqueue(make_item("CLICK-1"))
        queue.set_status("CLICK-1", "failed")
        assert queue.next_queued() is None

    def test_next_queued_returns_oldest_first(self, queue):
        queue.enqueue(make_item("CLICK-1"))
        queue.enqueue(make_item("CLICK-2"))
        queue.set_status("CLICK-2", "failed")  # CLICK-2 attempted out of order
        queue.set_status("CLICK-2", "queued")
        # Re-enqueue semantics aside, ordering is by creation time; oldest wins.
        result = queue.next_queued()
        assert result is not None
        assert result.issue_key == "CLICK-1"

    def test_next_queued_skips_non_queued_statuses(self, queue):
        queue.enqueue(make_item("CLICK-1"))
        queue.enqueue(make_item("CLICK-2"))
        queue.set_status("CLICK-1", "merged")
        assert queue.next_queued().issue_key == "CLICK-2"


class TestCountsByStatus:
    def test_counts_empty(self, queue):
        counts = queue.counts_by_status()
        assert counts == {status: 0 for status in STATUSES}

    def test_counts_after_enqueue(self, queue):
        queue.enqueue(make_item("CLICK-1"))
        queue.enqueue(make_item("CLICK-2"))
        counts = queue.counts_by_status()
        assert counts["queued"] == 2

    def test_counts_reflect_status_changes(self, queue):
        queue.enqueue(make_item("CLICK-1"))
        queue.enqueue(make_item("CLICK-2"))
        queue.set_status("CLICK-1", "failed")
        counts = queue.counts_by_status()
        assert counts["queued"] == 1
        assert counts["failed"] == 1

    def test_persistence_across_instances(self, tmp_path):
        db_path = tmp_path / "queue.db"
        q1 = WorkQueue(db_path, allowed_root=tmp_path)
        q1.enqueue(make_item("CLICK-1"))
        q1.close()

        q2 = WorkQueue(db_path, allowed_root=tmp_path)
        try:
            assert q2.get("CLICK-1") is not None
            assert q2.counts_by_status()["queued"] == 1
        finally:
            q2.close()


class TestAllItems:
    def test_all_items_empty_queue_returns_empty_list(self, queue):
        assert queue.all_items() == []

    def test_all_items_preserves_creation_order_across_statuses(self, queue):
        queue.enqueue(make_item("CLICK-1"))
        queue.enqueue(make_item("CLICK-2"))
        queue.enqueue(make_item("CLICK-3"))
        queue.set_status("CLICK-2", "failed")
        queue.set_status("CLICK-3", "merged")
        items = queue.all_items()
        assert [item.issue_key for item in items] == ["CLICK-1", "CLICK-2", "CLICK-3"]
        assert [item.status for item in items] == ["queued", "failed", "merged"]


class TestMessage:
    def test_message_round_trips_through_enqueue_and_get(self, queue):
        queue.enqueue(make_item(message="Fix the nested if statement"))
        item = queue.get("CLICK-1")
        assert item is not None
        assert item.message == "Fix the nested if statement"

    def test_message_round_trips_through_next_queued(self, queue):
        queue.enqueue(make_item("CLICK-1", message="Remove unused import"))
        item = queue.next_queued()
        assert item is not None
        assert item.message == "Remove unused import"

    def test_message_defaults_to_empty_string(self, queue):
        queue.enqueue(make_item())
        assert queue.get("CLICK-1").message == ""

    def test_message_persists_across_instances(self, tmp_path):
        db_path = tmp_path / "queue.db"
        q1 = WorkQueue(db_path, allowed_root=tmp_path)
        q1.enqueue(make_item("CLICK-1", message="Persist me"))
        q1.close()

        q2 = WorkQueue(db_path, allowed_root=tmp_path)
        try:
            assert q2.get("CLICK-1").message == "Persist me"
        finally:
            q2.close()


class TestLegacyMigration:
    """Opening a queue file written before the message column existed."""

    @staticmethod
    def _make_legacy_db(db_path):
        conn = sqlite3.connect(db_path)
        conn.execute(
            """
            CREATE TABLE queue (
                issue_key  TEXT PRIMARY KEY,
                repo       TEXT NOT NULL,
                rule       TEXT NOT NULL,
                file       TEXT NOT NULL,
                line       INTEGER NOT NULL,
                severity   TEXT NOT NULL,
                status     TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO queue (issue_key, repo, rule, file, line, severity,"
            " status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("CLICK-1", "johnsonjr/click", "python:S1234", "click/core.py",
             42, "MAJOR", "queued", "2024-01-01T00:00:00+00:00",
             "2024-01-01T00:00:00+00:00"),
        )
        conn.commit()
        conn.close()

    def test_opening_pre_existing_db_without_message_column_works(self, tmp_path):
        db_path = tmp_path / "legacy.db"
        self._make_legacy_db(db_path)

        queue = WorkQueue(db_path, allowed_root=tmp_path)
        try:
            # The column was added; old rows read back with the default.
            assert queue.get("CLICK-1").message == ""
            # New items still round-trip their message.
            assert queue.enqueue(make_item("CLICK-2", message="New issue")) is True
            assert queue.get("CLICK-2").message == "New issue"
        finally:
            queue.close()

    def test_next_queued_works_after_migration(self, tmp_path):
        db_path = tmp_path / "legacy.db"
        self._make_legacy_db(db_path)

        queue = WorkQueue(db_path, allowed_root=tmp_path)
        try:
            item = queue.next_queued()
            assert item is not None
            assert item.issue_key == "CLICK-1"
            assert item.message == ""
        finally:
            queue.close()

    def test_reopening_migrated_db_does_not_realter(self, tmp_path):
        db_path = tmp_path / "queue.db"
        q1 = WorkQueue(db_path, allowed_root=tmp_path)
        q1.close()
        q2 = WorkQueue(db_path, allowed_root=tmp_path)  # must not raise; column already present
        q2.close()


class TestAllowedRoot:
    """Tests that WorkQueue validates paths are within allowed_root."""

    def test_disallows_dotdot_path(self, tmp_path):
        """A '..' path component should raise ValueError."""
        bad_db = tmp_path / ".." / "queue.db"
        with pytest.raises(ValueError, match="refusing to open db"):
            WorkQueue(str(bad_db), allowed_root=tmp_path)

    def test_disallows_absolute_out_of_root_path(self, tmp_path):
        """An absolute path outside allowed_root should raise ValueError."""
        # Create a path that resolves outside tmp_path
        out_of_root = Path("/tmp") / "queue.db"
        with pytest.raises(ValueError, match="refusing to open db"):
            WorkQueue(str(out_of_root), allowed_root=tmp_path)

    def test_disallows_symlink_to_out_of_root(self, tmp_path, monkeypatch):
        """An in-root symlink to an out-of-root path should raise ValueError."""
        # Create a symlink inside tmp_path pointing outside
        out_of_root = Path("/tmp") / "queue.db"
        symlink_path = tmp_path / "queuedb.db"

        # Create the target outside tmp_path if it doesn't exist
        out_of_root.parent.mkdir(parents=True, exist_ok=True)

        # Create symlink
        if symlink_path.exists() or symlink_path.is_symlink():
            symlink_path.unlink()
        symlink_path.symlink_to(out_of_root)

        with pytest.raises(ValueError, match="refusing to open db"):
            WorkQueue(str(symlink_path), allowed_root=tmp_path)

    def test_allows_contained_path(self, tmp_path):
        """A path within allowed_root should work fine."""
        good_db = tmp_path / "queue.db"
        q = WorkQueue(str(good_db), allowed_root=tmp_path)
        q.close()
        assert good_db.exists()
