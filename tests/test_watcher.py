"""Tests for the SonarQube watcher."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.queue import WorkQueue
from crew.watcher import poll_once, to_queue_item

CONFIG = {
    "allowed_repos": ["johnsonjr/click", "johnsonjr/requests"],
    "allowed_rule_prefixes": [],
    "max_issues_per_night": 12,
}


@pytest.fixture
def queue(tmp_path):
    q = WorkQueue(tmp_path / "queue.db", allowed_root=tmp_path)
    yield q
    q.close()


def make_issue(key="CLICK-1", project="johnsonjr_click", rule="python:S1234",
                severity="MAJOR", line=42, message=""):
    return {
        "key": key,
        "project": project,
        "component": f"{project}:src/app.py",
        "rule": rule,
        "line": line,
        "severity": severity,
        "message": message,
    }


def make_fetch(issues_by_project):
    """Build a fake fetch_fn serving canned issue lists per project key."""

    def fetch(project_key):
        return list(issues_by_project.get(project_key, []))

    return fetch


class TestToQueueItem:
    def test_strips_project_prefix_from_component(self):
        item = to_queue_item(make_issue(), "johnsonjr/click")
        assert item["file"] == "src/app.py"

    def test_maps_all_fields(self):
        issue = make_issue(key="REQ-9", project="johnsonjr_requests")
        item = to_queue_item(issue, "johnsonjr/requests")
        assert item == {
            "issue_key": "REQ-9",
            "repo": "johnsonjr/requests",
            "rule": "python:S1234",
            "file": "src/app.py",
            "line": 42,
            "severity": "MAJOR",
            "message": "",
        }

    def test_missing_optional_fields_default(self):
        issue = {"key": "CLICK-2", "project": "johnsonjr_click",
                 "component": "johnsonjr_click:a.py"}
        item = to_queue_item(issue, "johnsonjr/click")
        assert item["rule"] == ""
        assert item["line"] == 0
        assert item["severity"] == ""

    def test_file_level_issue_without_line_defaults_to_zero(self):
        issue = make_issue(key="CLICK-3")
        del issue["line"]
        item = to_queue_item(issue, "johnsonjr/click")
        assert item["line"] == 0

    def test_none_line_defaults_to_zero(self):
        issue = make_issue(key="CLICK-4", line=None)
        item = to_queue_item(issue, "johnsonjr/click")
        assert item["line"] == 0

    def test_message_is_passed_through(self):
        issue = make_issue(key="CLICK-5", message="Refactor this function")
        item = to_queue_item(issue, "johnsonjr/click")
        assert item["message"] == "Refactor this function"

    def test_missing_message_defaults_to_empty_string(self):
        issue = {"key": "CLICK-6", "project": "johnsonjr_click",
                 "component": "johnsonjr_click:a.py"}
        item = to_queue_item(issue, "johnsonjr/click")
        assert item["message"] == ""


class TestPollOnceSafe:
    def test_enqueues_safe_issues(self, queue):
        issues = {
            "johnsonjr_click": [make_issue("CLICK-1"), make_issue("CLICK-2")],
            "johnsonjr_requests": [make_issue("REQ-1", project="johnsonjr_requests")],
        }
        counts = poll_once(queue, CONFIG, fetch_fn=make_fetch(issues))
        assert counts["fetched"] == 3
        assert counts["enqueued"] == 3
        assert counts["skipped_unsafe"] == 0
        assert counts["skipped_duplicate"] == 0
        assert queue.get("CLICK-1").repo == "johnsonjr/click"
        assert queue.get("REQ-1").repo == "johnsonjr/requests"


class TestPollOnceUnsafe:
    def test_skips_unsafe_issues(self, queue):
        issues = {
            "johnsonjr_click": [
                make_issue("CLICK-1", severity="BLOCKER"),
                make_issue("CLICK-2"),
            ],
        }
        counts = poll_once(queue, CONFIG, fetch_fn=make_fetch(issues))
        assert counts["fetched"] == 2
        assert counts["enqueued"] == 1
        assert counts["skipped_unsafe"] == 1
        assert queue.get("CLICK-1") is None
        assert queue.get("CLICK-2") is not None


class TestPollOnceDuplicates:
    def test_second_poll_counts_duplicates(self, queue):
        issues = {"johnsonjr_click": [make_issue("CLICK-1"), make_issue("CLICK-2")]}
        first = poll_once(queue, CONFIG, fetch_fn=make_fetch(issues))
        assert first["enqueued"] == 2
        assert first["skipped_duplicate"] == 0

        second = poll_once(queue, CONFIG, fetch_fn=make_fetch(issues))
        assert second["fetched"] == 2
        assert second["enqueued"] == 0
        assert second["skipped_duplicate"] == 2


class TestPollOnceMaxIssues:
    def test_respects_max_issues_per_night(self, queue):
        config = dict(CONFIG, max_issues_per_night=3)
        issues = {
            "johnsonjr_click": [make_issue(f"CLICK-{n}") for n in range(1, 6)],
            "johnsonjr_requests": [
                make_issue(f"REQ-{n}", project="johnsonjr_requests")
                for n in range(1, 4)
            ],
        }
        counts = poll_once(queue, config, fetch_fn=make_fetch(issues))
        assert counts["enqueued"] == 3
        assert queue.counts_by_status()["queued"] == 3

    def test_default_max_when_missing_from_config(self, queue):
        issues = {
            "johnsonjr_click": [make_issue(f"CLICK-{n}") for n in range(1, 15)],
        }
        counts = poll_once(queue, CONFIG, fetch_fn=make_fetch(issues))
        assert counts["enqueued"] == 12
        assert queue.counts_by_status()["queued"] == 12