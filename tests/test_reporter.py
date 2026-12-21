"""Tests for the Reporter (no network, no subprocesses, no real verdict runs)."""

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import crew.reporter as reporter
from crew.queue import STATUSES, QueueItem, WorkQueue
from crew.reporter import (
    NEEDS_HUMAN_STATUSES,
    load_verdicts,
    render_report,
    write_report,
)

GENERATED_AT = "2026-01-01T00:00:00+00:00"


@pytest.fixture
def queue(tmp_path):
    q = WorkQueue(tmp_path / "queue.db", allowed_root=tmp_path)
    yield q
    q.close()


def make_item(issue_key="CLICK-1", repo="johnsonjr/click", rule="python:S1234",
              file="click/core.py", line=42, message="Refactor this function"):
    return QueueItem(
        issue_key=issue_key,
        repo=repo,
        rule=rule,
        file=file,
        line=line,
        severity="MAJOR",
        message=message,
    )


def enqueue_with_status(queue, item, status):
    queue.enqueue(item)
    if status != "queued":
        queue.set_status(item.issue_key, status)
    return item


def section(report, heading):
    """Return the body text of the ``## <heading>`` section."""
    rest = report.split(f"## {heading}", 1)[1]
    return rest.split("\n## ", 1)[0]


class TestLoadVerdicts:
    def test_missing_directory_yields_empty(self, tmp_path):
        verdicts, skipped = load_verdicts(tmp_path / "nope")
        assert verdicts == {}
        assert skipped == 0

    def test_keys_by_inner_issue_key_not_filename(self, tmp_path):
        (tmp_path / "verdict-anything.json").write_text(
            json.dumps({"issue_key": "CLICK-9", "repo": "johnsonjr/click"})
        )
        verdicts, skipped = load_verdicts(tmp_path)
        assert skipped == 0
        assert list(verdicts) == ["CLICK-9"]
        assert verdicts["CLICK-9"]["repo"] == "johnsonjr/click"

    def test_malformed_files_are_skipped_and_counted(self, tmp_path):
        good = {"issue_key": "CLICK-1", "repo": "johnsonjr/click"}
        (tmp_path / "verdict-a.json").write_text(json.dumps(good))
        (tmp_path / "verdict-b.json").write_text("{not json at all")
        (tmp_path / "verdict-c.json").write_text(json.dumps(["a", "list"]))
        (tmp_path / "verdict-d.json").write_text(json.dumps({"repo": "no key here"}))
        verdicts, skipped = load_verdicts(tmp_path)
        assert verdicts == {"CLICK-1": good}
        assert skipped == 3

    def test_ignores_non_verdict_files(self, tmp_path):
        (tmp_path / "notes.txt").write_text("ignore me")
        (tmp_path / "report.json").write_text(json.dumps({"issue_key": "X"}))
        verdicts, skipped = load_verdicts(tmp_path)
        assert verdicts == {}
        assert skipped == 0


class TestRenderReport:
    def test_empty_queue_renders_zero_counts_and_none_sections(self):
        report = render_report([], {}, GENERATED_AT)
        assert report.startswith("# Nightshift morning report")
        assert f"Generated: {GENERATED_AT}" in report
        counts = section(report, "Counts")
        for status in STATUSES:
            assert f"| {status} | 0 |" in counts
        for heading in ("Needs a human", "Done", "Still queued", "Rejected",
                        "Verifier evidence"):
            assert section(report, heading).strip() == "None"

    def test_mixed_statuses_land_in_the_right_sections(self, queue):
        specs = [
            ("CLICK-QUEUED", "queued"),
            ("CLICK-ATT", "attempted"),
            ("CLICK-RUN", "tests_run"),
            ("CLICK-PR", "pr_opened"),
            ("CLICK-VER", "verified"),
            ("CLICK-MRG", "merged"),
            ("CLICK-FAI", "failed"),
            ("CLICK-REJ", "rejected"),
        ]
        for key, status in specs:
            enqueue_with_status(queue, make_item(key), status)
        report = render_report(queue.all_items(), {}, GENERATED_AT)

        needs_human = section(report, "Needs a human")
        for key in ("CLICK-FAI", "CLICK-ATT", "CLICK-RUN", "CLICK-VER", "CLICK-PR"):
            assert key in needs_human
        for key in ("CLICK-QUEUED", "CLICK-MRG", "CLICK-REJ"):
            assert key not in needs_human

        assert "CLICK-MRG" in section(report, "Done")
        assert "CLICK-FAI" not in section(report, "Done")
        assert "CLICK-QUEUED" in section(report, "Still queued")
        assert "CLICK-REJ" in section(report, "Rejected")
        assert "Refactor this function" in section(report, "Rejected")

        counts = section(report, "Counts")
        for _, status in specs:
            assert f"| {status} | 1 |" in counts

    def test_needs_human_rows_follow_the_status_order(self, queue):
        for key, status in zip(
            ("CLICK-A", "CLICK-B", "CLICK-C", "CLICK-D", "CLICK-E"),
            NEEDS_HUMAN_STATUSES,
        ):
            enqueue_with_status(queue, make_item(key), status)
        report = render_report(queue.all_items(), {}, GENERATED_AT)
        body = section(report, "Needs a human")
        positions = [body.index(f"CLICK-{letter}") for letter in "ABCDE"]
        assert positions == sorted(positions)

    def test_needs_human_rows_carry_repo_location_rule_message_and_action(self):
        item = QueueItem(
            issue_key="CLICK-1", repo="johnsonjr/requests", rule="python:S2245",
            file="requests/sessions.py", line=7, severity="MAJOR",
            message="Use a secure random generator", status="failed",
        )
        report = render_report([item], {}, GENERATED_AT)
        body = section(report, "Needs a human")
        assert "| failed | CLICK-1 | johnsonjr/requests | requests/sessions.py:7 " \
               "| python:S2245 | Use a secure random generator |" in body

    def test_verifier_evidence_lists_passed_baseline_and_failed_checks(self):
        verdicts = {
            "CLICK-1": {
                "issue_key": "CLICK-1",
                "repo": "johnsonjr/click",
                "file": "click/core.py",
                "checks": {
                    "single_file_changed": True,
                    "no_suppression": True,
                    "diff_nonempty": True,
                    "tests_pass": False,
                },
                "passed": 2600,
                "baseline": 2681,
            }
        }
        report = render_report([], verdicts, GENERATED_AT)
        body = section(report, "Verifier evidence")
        assert "CLICK-1" in body
        assert "2600" in body
        assert "2681" in body
        assert "tests_pass" in body

    def test_pipe_and_newline_text_is_escaped(self):
        item = QueueItem(
            issue_key="CLICK-1", repo="johnsonjr/click", rule="python:S1234",
            file="click/core.py", line=42, severity="MAJOR",
            message="Bad | news\nsecond line", status="rejected",
        )
        report = render_report([item], {}, GENERATED_AT)
        # Pipe escaped, newline collapsed: both hold only if the message
        # stayed on a single escaped line.
        assert "Bad \\| news second line" in report
        row = next(
            line for line in report.splitlines()
            if line.startswith("| CLICK-1")
        )
        assert len(re.findall(r"(?<!\\)\|", row)) == 6

    def test_plain_dicts_are_accepted(self):
        items = [{"issue_key": "DICT-1", "repo": "johnsonjr/click",
                  "rule": "python:S1", "file": "a.py", "line": 1,
                  "message": "m", "status": "merged"}]
        report = render_report(items, {}, GENERATED_AT)
        assert "DICT-1" in section(report, "Done")

    def test_report_contains_timestamp_counts_and_queued_item(self):
        items = [QueueItem(issue_key="CLICK-1", repo="johnsonjr/click",
                           rule="python:S1234", file="a.py", line=1,
                           severity="MAJOR", message="m", status="queued")]
        report = render_report(items, {}, GENERATED_AT)
        assert f"Generated: {GENERATED_AT}" in report
        assert "| queued | 1 |" in section(report, "Counts")
        assert "a.py" in section(report, "Still queued")


class TestWriteReport:
    def test_creates_dated_report_file_and_returns_counts(self, queue, tmp_path):
        evidence = tmp_path / "evidence"
        evidence.mkdir()
        (evidence / "verdict-CLICK-1.json").write_text(json.dumps({
            "issue_key": "CLICK-1",
            "repo": "johnsonjr/click",
            "file": "click/core.py",
            "checks": {"tests_pass": True},
            "passed": 2681,
            "baseline": 2681,
        }))
        (evidence / "verdict-bad.json").write_text("{oops")
        enqueue_with_status(queue, make_item("CLICK-1"), "merged")

        before = datetime.now(timezone.utc).date().isoformat()
        summary = write_report(queue, evidence)
        after = datetime.now(timezone.utc).date().isoformat()

        expected_names = {
            f"morning-report-{before}.md", f"morning-report-{after}.md",
        }
        assert summary["report_name"] in expected_names
        path = evidence / summary["report_name"]
        assert path.exists()
        assert summary["report_path"] == str(path.resolve())
        assert summary["verdicts_loaded"] == 1
        assert summary["verdicts_skipped"] == 1
        assert summary["counts"] == {status: int(status == "merged")
                                     for status in STATUSES}
        text = path.read_text(encoding="utf-8")
        assert "# Nightshift morning report" in text
        assert "| merged | 1 |" in text

    def test_empty_queue_writes_all_zero_counts(self, queue, tmp_path):
        evidence = tmp_path / "evidence"
        before = datetime.now(timezone.utc).date().isoformat()
        summary = write_report(queue, evidence)
        after = datetime.now(timezone.utc).date().isoformat()

        assert summary["report_name"] in {
            f"morning-report-{before}.md", f"morning-report-{after}.md",
        }
        assert (evidence / summary["report_name"]).exists()
        assert summary["verdicts_loaded"] == 0
        assert summary["verdicts_skipped"] == 0
        assert summary["counts"] == {status: 0 for status in STATUSES}

    def test_report_stays_inside_the_evidence_directory(self, queue, tmp_path):
        evidence = tmp_path / "evidence"
        summary = write_report(queue, evidence)
        root = evidence.resolve()
        assert Path(summary["report_path"]).resolve().is_relative_to(root)