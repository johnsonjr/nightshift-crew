"""Deterministic Python CLI effects for Omega integration and crash tests."""
import argparse
import json
import os
import sqlite3
import subprocess
import time
from collections import Counter
from pathlib import Path

from sys import argv

role, mode, effects = argv[1:4]
parser = argparse.ArgumentParser()
parser.add_argument("--config")
parser.add_argument("--db")
parser.add_argument("--repos-root")
parser.add_argument("--max-items")
parser.add_argument("--issue-key")
parser.add_argument("--evidence-dir")
args = parser.parse_args(argv[4:])
db = sqlite3.connect(args.db, timeout=5)
db.row_factory = sqlite3.Row


def log(event, key=None):
    with open(effects, "a", encoding="utf8") as stream:
        stream.write(json.dumps({"event": event, "role": role, "key": key, "pid": os.getpid()}) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def status(key, value):
    db.execute("UPDATE queue SET status=? WHERE issue_key=?", (value, key))
    db.commit()


if role == "watcher":
    if mode == "slow":
        time.sleep(0.14)
    log("finished")
    print(json.dumps({"enqueued": 0}))
elif role == "fixer":
    assert args.max_items == "1"
    row = db.execute("SELECT * FROM queue WHERE status='queued' ORDER BY created_at,rowid LIMIT 1").fetchone()
    key = row["issue_key"]
    log("invoked", key)
    checkout = Path(args.repos_root) / "click"
    assert (checkout / "fixture.txt").read_text() == "baseline\n"
    status(key, "attempted")
    branch = "crew/" + key
    subprocess.run(["git", "checkout", "-b", branch], cwd=checkout, capture_output=True, check=True)
    if mode == "hang" and key == "crash":
        log("in_flight", key)
        time.sleep(120)
    failed = key == "bad"
    if not failed:
        (checkout / "fixture.txt").write_text("candidate " + key + "\n")
    disposition = "failed" if failed else "tests_run"
    status(key, disposition)
    log("finished", key)
    print(json.dumps({"claimed": 1, "tests_run": int(not failed), "failed": int(failed),
                      "items": [{"issue_key": key, "branch": branch, "status": disposition,
                                 "rescued": key == "rescued",
                                 "reason": ("provider_failure" if mode == "provider" else "empty_diff")
                                 if failed else "success"}]}))
elif role == "verifier":
    key = args.issue_key
    log("invoked", key)
    assert (Path(args.repos_root) / "click" / "fixture.txt").read_text() == "candidate " + key + "\n"
    assert db.execute("SELECT status FROM queue WHERE issue_key=?", (key,)).fetchone()[0] == "tests_run"
    status(key, "verified")
    log("finished", key)
    print(json.dumps({"found": 1, "verified": 1, "issue_key": key}))
elif role == "reporter":
    rows = db.execute("SELECT issue_key,status FROM queue").fetchall()
    counts = Counter(row["status"] for row in rows)
    log("finished")
    report = Path(args.evidence_dir) / "morning-report-2000-01-01.md"
    report.write_text("\n".join("| " + row["status"] + " | " + row["issue_key"] + " |" for row in rows))
    print(json.dumps({"counts": counts, "report_name": report.name}))
