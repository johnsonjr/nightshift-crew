"""Deterministic, keyless tests for runlog, scorecard, timeline, validate_run
and the optional Reporter scorecard section."""

import io
import json
import sqlite3
import sys
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew import reporter, runlog, scorecard, timeline, validate_run

START = datetime(2026, 12, 22, 5, 42, tzinfo=timezone.utc)


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def _event(offset_s, role, event, outcome="", reason=None, key=None, cycle="c1"):
    return {
        "timestamp_utc": _iso(START + timedelta(seconds=offset_s)),
        "run_id": "night-test", "cycle_id": cycle, "role": role, "event": event,
        "issue_key": key, "outcome": outcome, "reason_code": reason,
    }


def _make_run(tmp_path, events, items=(), verdicts=None, report=None, name="run"):
    run = tmp_path / name
    evidence = run / "home" / "nightshift" / "evidence"
    evidence.mkdir(parents=True)
    (run / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    conn = sqlite3.connect(evidence / "queue.sqlite")
    conn.execute("CREATE TABLE queue (issue_key TEXT PRIMARY KEY, repo TEXT NOT NULL, rule TEXT NOT NULL,"
                 " file TEXT NOT NULL, line INTEGER NOT NULL, severity TEXT NOT NULL,"
                 " message TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, created_at TEXT NOT NULL,"
                 " updated_at TEXT NOT NULL)")
    conn.execute("CREATE TABLE receipts (cycle_id TEXT, role TEXT, result TEXT)")
    conn.execute("CREATE TABLE attempts (issue_key TEXT PRIMARY KEY, cycle_id TEXT, base TEXT)")
    for key, repo, status in items:
        conn.execute("INSERT INTO queue VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (key, repo, "python:S1", "src/x.py", 3, "MAJOR", "msg", status, "t", "t"))
    conn.commit()
    conn.close()
    for key, verdict in (verdicts or {}).items():
        (evidence / ("verdict-" + key + ".json")).write_text(json.dumps(verdict), encoding="utf-8")
    if report is not None:
        (evidence / "morning-report-2026-12-22.md").write_text(report, encoding="utf-8")
    return run


def _night(hours=7.0, heartbeat_s=60, extra=()):
    """Events for an unattended run of the given hours with regular heartbeats."""
    events = [_event(0, "runner", "cycle_start", "running")]
    total = int(hours * 3600)
    t = heartbeat_s
    while t < total:
        events.append(_event(t, "runner", "heartbeat", "alive"))
        t += heartbeat_s
    events += list(extra)
    events.append(_event(total, "runner", "cycle_finish", "verified"))
    return events


def _report_for(keys):
    rows = "".join("| verified | " + k + " | johnsonjr/click |\n" for k in keys)
    return ("# Nightshift morning report\n\nGenerated: x\n\n## Counts\n\n## Needs a human\n\n"
            + rows + "\n## Verifier evidence\n\nNone\n")


def _run_cli(module, argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = module.main(argv)
    return code, out.getvalue()


# ---------------------------------------------------------------- runlog

def test_read_events_missing_file(tmp_path):
    assert runlog.read_events(tmp_path / "nope.jsonl") == ([], 0)


def test_read_events_skips_malformed_and_unterminated_tail(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text('{"event":"a"}\nnot json\n[1]\n{"event":"b"}\n{"event":"trunc', encoding="utf-8")
    events, skipped = runlog.read_events(path)
    assert [e["event"] for e in events] == ["a", "b"]
    assert skipped == 2


def test_parse_timestamp_variants():
    assert runlog.parse_timestamp("2026-12-22T05:42:00Z") == START
    assert runlog.parse_timestamp("2026-12-22T05:42:00") == START
    assert runlog.parse_timestamp("garbage") is None
    assert runlog.parse_timestamp(None) is None


def test_readonly_db_cannot_write(tmp_path):
    run = _make_run(tmp_path, [], [("A", "johnsonjr/click", "queued")])
    with runlog.ReadOnlyDb(run / "home/nightshift/evidence/queue.sqlite") as db:
        assert db.available
        assert [r["issue_key"] for r in db.rows("queue")] == ["A"]
        assert db.rows("missing_table") == []
        with pytest.raises(sqlite3.OperationalError):
            db._conn.execute("DELETE FROM queue")
    with runlog.ReadOnlyDb(tmp_path / "absent.sqlite") as db:
        assert not db.available and db.rows("queue") == []


def test_find_paid_ledger_absent_and_present(tmp_path):
    run = _make_run(tmp_path, [])
    assert runlog.find_paid_ledger(run) == (None, None)
    ledger = run / "nightshift-paid-ledger.json"
    ledger.write_text(json.dumps({"spent_usd": 0.25, "cap_usd": 9.0}), encoding="utf-8")
    path, data = runlog.find_paid_ledger(run)
    assert path == ledger and data["spent_usd"] == 0.25


# ------------------------------------------------------------- scorecard

ITEMS = [("A1", "johnsonjr/click", "verified"), ("A2", "johnsonjr/requests", "failed"),
         ("A3", "johnsonjr/click", "queued"), ("A4", "johnsonjr/requests", "rejected")]


def test_scorecard_counts_projects_and_reasons(tmp_path):
    events = [
        _event(1, "fixer", "tool_finish", "failed", "empty_diff", "A2"),
        _event(2, "fixer", "tool_finish", "tests_run", "candidate_persisted", "A1"),
    ]
    verdicts = {
        "A1": {"issue_key": "A1", "passed": 330, "baseline": 327,
               "checks": {"tests_pass": True, "diff_nonempty": True}},
        "A4": {"issue_key": "A4", "passed": 300, "baseline": 327, "checks": {"tests_pass": False}},
    }
    run = _make_run(tmp_path, events, ITEMS, verdicts)
    card = scorecard.build_scorecard(run)
    assert card["counts"]["verified"] == 1 and card["counts"]["failed"] == 1
    assert card["by_project"]["johnsonjr/click"]["verified"] == 1
    assert card["by_project"]["johnsonjr/requests"]["rejected"] == 1
    assert card["verifier"]["accepted"] == 1 and card["verifier"]["not_accepted"] == 1
    assert card["verifier"]["failed_before_verifier"] == 1
    assert card["verifier"]["acceptance_rate"] == 0.5
    reasons = {r["issue_key"]: r["reason"] for r in card["reasons"]}
    assert reasons["A2"] == "fixer: empty_diff"
    assert reasons["A4"] == "failed checks: tests_pass"
    ledger = {e["issue_key"]: e for e in card["ledger"]}
    assert ledger["A1"]["evidence"]["branch"] == "crew/A1"
    assert ledger["A1"]["evidence"]["tests_passed"] == 330
    assert ledger["A1"]["backend"] == "not recorded"


def test_scorecard_backend_from_receipts(tmp_path):
    run = _make_run(tmp_path, [], ITEMS)
    conn = sqlite3.connect(run / "home/nightshift/evidence/queue.sqlite")
    conn.execute("INSERT INTO receipts VALUES (?,?,?)",
                 ("c1", "fixer", json.dumps({"issue_key": "A1", "backend": "opencode"})))
    conn.execute("INSERT INTO receipts VALUES (?,?,?)", ("c2", "fixer", "not json"))
    conn.commit()
    conn.close()
    card = scorecard.build_scorecard(run)
    assert card["by_backend"] == {"not recorded": 2, "opencode": 1}


def test_scorecard_empty_run(tmp_path):
    run = tmp_path / "empty"
    run.mkdir()
    card = scorecard.build_scorecard(run)
    assert card["items"] == 0 and card["db_available"] is False
    assert card["verifier"]["acceptance_rate"] is None
    md = scorecard.render_markdown(card)
    assert "None" in md and "Acceptance rate: n/a" in md


def test_scorecard_escapes_hostile_text(tmp_path):
    run = _make_run(tmp_path, [], [("A|B", "repo|x", "failed")])
    md = scorecard.render_markdown(scorecard.build_scorecard(run))
    assert "A\\|B" in md and "repo\\|x" in md


def test_scorecard_cli_json_and_outputs(tmp_path):
    run = _make_run(tmp_path, [], ITEMS)
    code, out = _run_cli(scorecard, ["--run-dir", str(run), "--json"])
    assert code == 0 and json.loads(out)["items"] == 4
    md_path, json_path = tmp_path / "s.md", tmp_path / "s.json"
    code, out = _run_cli(scorecard, ["--run-dir", str(run), "--output", str(md_path),
                                     "--json-output", str(json_path)])
    assert code == 0 and out.startswith("## Trust ledger")
    assert md_path.read_text() == out and json.loads(json_path.read_text())["items"] == 4


def test_scorecard_cli_requires_input():
    with pytest.raises(SystemExit):
        scorecard.main([])


# -------------------------------------------------------------- timeline

def test_timeline_renders_cycles_backoff_and_missing_ledger(tmp_path):
    extra = [
        _event(10, "fixer", "tool_finish", "failed", "provider_failure", "A2"),
        _event(11, "fixer", "provider_backoff", "scheduled", "provider_failure", "A2"),
        _event(12, "runner", "resume", "running"),
    ]
    run = _make_run(tmp_path, _night(0.5, extra=extra))
    (run / "budget.json").write_text(json.dumps({"admissions": 2, "paidFallback": False}), encoding="utf-8")
    md = timeline.render_timeline(run)
    assert "provider_backoff" in md and "| Backoff / rate-limit events | 1 |" in md
    assert "| Resumes after interruption | 1 |" in md
    assert "spend ledger: not present" in md
    assert "| admissions | 2 |" in md


def test_timeline_with_spend_ledger(tmp_path):
    run = _make_run(tmp_path, _night(0.1))
    ledger = tmp_path / "paid.json"
    ledger.write_text(json.dumps({"spent_usd": 0.5, "cap_usd": 9.0, "reserve_usd": 0.25,
                                  "model": "openrouter/deepseek"}), encoding="utf-8")
    md = timeline.render_timeline(run, ledger)
    assert "| spent_usd | 0.5 |" in md and "| cap_usd | 9.0 |" in md
    assert "Runner budget" in md and "Not present." in md


def test_timeline_empty_run_dir(tmp_path):
    run = tmp_path / "nothing"
    run.mkdir()
    md = timeline.render_timeline(run)
    assert "No timeline events recorded." in md and "Events: 0" in md


def test_timeline_cli_output_file(tmp_path):
    run = _make_run(tmp_path, _night(0.1))
    out = tmp_path / "timeline.md"
    code, stdout = _run_cli(timeline, ["--run-dir", str(run), "--output", str(out)])
    assert code == 0 and stdout == "" and out.read_text().startswith("# Night timeline")


# -------------------------------------------------------------- validator

def _good_run(tmp_path, hours=7.0, extra=()):
    extra = [_event(5, "runner", "resume", "running"),
             _event(20, "verifier", "tool_finish", "verified", None, "A1")] + list(extra)
    return _make_run(tmp_path, _night(hours, extra=extra),
                     [("A1", "johnsonjr/click", "verified"), ("A3", "johnsonjr/click", "queued")],
                     report=_report_for(["A1"]))


def _checks(result):
    return {c["check"]: c for c in result["checks"]}


def test_validator_passes_good_run(tmp_path):
    run = _good_run(tmp_path)
    result = validate_run.validate(run)
    assert result["passed"], validate_run.render_text(result)
    code, out = _run_cli(validate_run, ["--run-dir", str(run)])
    assert code == 0 and "RESULT: PASS" in out


def test_validator_fails_short_run(tmp_path):
    run = _good_run(tmp_path, hours=5.0)
    result = validate_run.validate(run)
    assert not result["passed"] and not _checks(result)["duration"]["passed"]
    code, out = _run_cli(validate_run, ["--run-dir", str(run), "--json"])
    assert code == 1 and json.loads(out)["passed"] is False


def test_validator_empty_log(tmp_path):
    run = tmp_path / "empty"
    run.mkdir()
    checks = _checks(validate_run.validate(run))
    assert not checks["duration"]["passed"] and not checks["heartbeats"]["passed"]
    assert not checks["morning_report"]["passed"]


def test_validator_detects_heartbeat_gap(tmp_path):
    events = [_event(0, "runner", "cycle_start", "running"), _event(60, "runner", "heartbeat", "alive"),
              _event(3600, "runner", "heartbeat", "alive"), _event(7 * 3600, "runner", "cycle_finish", "x")]
    run = _make_run(tmp_path, events)
    assert not _checks(validate_run.validate(run))["heartbeats"]["passed"]


def test_validator_detects_duplicate_verification(tmp_path):
    dup = [_event(30, "verifier", "tool_finish", "verified", None, "A1")]
    run = _good_run(tmp_path, extra=dup)
    checks = _checks(validate_run.validate(run))
    assert not checks["no_duplicate_verified"]["passed"]
    assert "A1" in checks["no_duplicate_verified"]["detail"]


def test_validator_detects_fix_after_verified(tmp_path):
    again = [_event(40, "fixer", "tool_start", "running", "eligible", "A1")]
    run = _good_run(tmp_path, extra=again)
    assert not _checks(validate_run.validate(run))["no_duplicate_verified"]["passed"]


def test_validator_crash_evidence_required_or_supplied(tmp_path):
    events = _night(7.0, extra=[_event(20, "verifier", "tool_finish", "verified", None, "A1")])
    run = _make_run(tmp_path, events, [("A1", "johnsonjr/click", "verified")], report=_report_for(["A1"]))
    assert not _checks(validate_run.validate(run))["crash_recovery"]["passed"]
    drill = tmp_path / "drill"
    drill.mkdir()
    (drill / "drill-result.json").write_text(json.dumps({"pass": True, "case": "fixer-in-flight"}),
                                             encoding="utf-8")
    assert _checks(validate_run.validate(run, crash_evidence=[drill]))["crash_recovery"]["passed"]
    code, _ = _run_cli(validate_run, ["--run-dir", str(run), "--crash-evidence", str(drill)])
    assert code == 0


def test_validator_report_checks(tmp_path):
    run = _good_run(tmp_path)
    evidence = run / "home/nightshift/evidence"
    (evidence / "morning-report-2026-12-22.md").write_text(_report_for([]), encoding="utf-8")
    checks = _checks(validate_run.validate(run))
    assert not checks["morning_report"]["passed"] and "A1" in checks["morning_report"]["detail"]
    other = tmp_path / "explicit.md"
    other.write_text(_report_for(["A1"]), encoding="utf-8")
    assert _checks(validate_run.validate(run, report=other))["morning_report"]["passed"]
    missing = _checks(validate_run.validate(run, report=tmp_path / "nope.md"))["morning_report"]
    assert not missing["passed"]


# -------------------------------------------------------------- reporter

def test_reporter_default_output_unchanged_and_scorecard_optional(tmp_path):
    items = [{"issue_key": "A1", "repo": "johnsonjr/click", "rule": "r", "file": "f", "line": 1,
              "status": "verified", "message": ""}]
    plain = reporter.render_report(items, {}, "now")
    assert "Trust ledger" not in plain
    run = _make_run(tmp_path, [], ITEMS)
    with_card = reporter.render_report(items, {}, "now", scorecard.build_scorecard(run))
    assert with_card.startswith(plain.rstrip("\n"))
    assert "## Trust ledger and Verifier scorecard" in with_card


def test_scorecard_db_only_loads_neighboring_verdict(tmp_path, monkeypatch):
    run = _make_run(tmp_path, [], ITEMS, {"A1": {"issue_key": "A1", "passed": 12}})
    monkeypatch.chdir(tmp_path)
    db_path = run / "home/nightshift/evidence/queue.sqlite"
    code, out = _run_cli(scorecard, ["--db", str(db_path), "--json"])
    assert code == 0
    assert json.loads(out)["ledger"][0]["evidence"]["tests_passed"] == 12


def test_readonly_db_expands_home(tmp_path, monkeypatch):
    run = _make_run(tmp_path, [], ITEMS)
    monkeypatch.setenv("HOME", str(run))
    with runlog.ReadOnlyDb("~/home/nightshift/evidence/queue.sqlite") as db:
        assert db.available
        assert len(db.rows("queue")) == len(ITEMS)


def test_timeline_renders_events_with_non_string_fields(tmp_path):
    events = [_event(0, {}, [], cycle=[]), _event(60, [], "heartbeat", cycle={})]
    events[0]["run_id"] = {}
    events[1]["run_id"] = []
    events[0]["reason_code"] = "provider_backoff"
    run = _make_run(tmp_path, events)
    markdown = timeline.render_timeline(run)
    assert "| Cycles | 0 |" in markdown
    assert "| Heartbeats | 1 |" in markdown
    assert "provider_backoff" in markdown


def test_validator_requires_exact_issue_cell(tmp_path):
    run = _make_run(tmp_path, [], ITEMS[:1], report=_report_for(["A10"]))
    check = _checks(validate_run.validate(run))["morning_report"]
    assert not check["passed"]
    assert "items not listed: A1" in check["detail"]


@pytest.mark.parametrize("invalid_db", [False, True], ids=["missing", "unreadable"])
def test_validator_requires_queue_for_report_coverage(tmp_path, invalid_db):
    run = _good_run(tmp_path)
    db_path = run / "home/nightshift/evidence/queue.sqlite"
    if invalid_db:
        db_path.write_text("invalid database", encoding="utf-8")
    else:
        db_path.unlink()
    check = _checks(validate_run.validate(run))["morning_report"]
    assert not check["passed"]
    assert "item coverage not checked" in check["detail"]


def test_validator_tolerates_non_string_reason_code(tmp_path):
    run = _good_run(tmp_path)
    with (run / "events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"event": "sqlite_disposition", "reason_code": []}) + chr(10))
    code, out = _run_cli(validate_run, ["--run-dir", str(run)])
    assert code in (0, 1) and "RESULT:" in out


def test_scorecard_json_handles_blob_values(tmp_path):
    run = _make_run(tmp_path, [], [("A1", "johnsonjr/click", "failed")])
    conn = sqlite3.connect(run / "home/nightshift/evidence/queue.sqlite")
    conn.execute("UPDATE queue SET rule = ?", (b"blob",))
    conn.commit()
    conn.close()
    code, out = _run_cli(scorecard, ["--run-dir", str(run), "--json"])
    assert code == 0 and json.loads(out)["items"] == 1
