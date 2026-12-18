"""Watcher: poll SonarQube for unresolved issues and enqueue the safe ones.

Only the Python standard library is used. Persistence goes through
``crew.queue.WorkQueue`` and the safety policy through ``crew.safety.is_safe``.
"""

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.queue import QueueItem, WorkQueue
from crew.safety import is_safe, load_config

#: SonarQube project key -> GitHub repo slug used across the crew.
PROJECT_REPOS = {
    "johnsonjr_click": "johnsonjr/click",
    "johnsonjr_requests": "johnsonjr/requests",
}

_PAGE_SIZE = 500
_DEFAULT_BASE_URL = "https://sonarqube.us"


def fetch_issues(project_key, base_url=_DEFAULT_BASE_URL, token=None, opener=None):
    """Fetch all unresolved issues for ``project_key`` from SonarQube.

    Pages through ``{base_url}/api/issues/search`` with ``componentKeys``,
    ``resolved=false`` and ``ps=500``, advancing ``p`` from 1 until every
    issue is collected. When ``token`` is given it is sent as an
    ``Authorization: Bearer <token>`` header and never logged. ``opener``
    defaults to ``urllib.request.urlopen`` and is injectable for tests.
    Returns the list of issue dicts.
    """
    if opener is None:
        opener = urllib.request.urlopen
    issues = []
    page = 1
    while True:
        query = urllib.parse.urlencode(
            {
                "componentKeys": project_key,
                "resolved": "false",
                "ps": _PAGE_SIZE,
                "p": page,
            }
        )
        request = urllib.request.Request(f"{base_url}/api/issues/search?{query}")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        with opener(request) as response:
            payload = json.loads(response.read().decode("utf-8"))
        batch = payload.get("issues", [])
        issues.extend(batch)
        total = payload.get("paging", {}).get("total")
        if not batch or len(batch) < _PAGE_SIZE:
            break
        if total is not None and len(issues) >= total:
            break
        page += 1
    return issues


def to_queue_item(issue, repo):
    """Convert a raw SonarQube issue dict into a queue-item dict.

    The ``component`` field carries a ``<project_key>:`` prefix which is
    stripped, leaving the repo-relative file path. File-level issues have no
    ``line`` field; a missing or None ``line`` defaults to 0 because the queue
    column is NOT NULL.
    """
    component = issue.get("component", "")
    project_key = issue.get("project", "")
    prefix = f"{project_key}:" if project_key else ""
    if prefix and component.startswith(prefix):
        file = component[len(prefix):]
    elif ":" in component:
        file = component.split(":", 1)[1]
    else:
        file = component
    line = issue.get("line")
    return {
        "issue_key": issue["key"],
        "repo": repo,
        "rule": issue.get("rule", ""),
        "file": file,
        "line": line if line is not None else 0,
        "severity": issue.get("severity", ""),
        "message": issue.get("message", ""),
    }


def poll_once(queue, config, fetch_fn=fetch_issues):
    """One polling pass: fetch issues for every project, filter them through
    the safety policy and enqueue the safe ones.

    Enqueueing stops once ``config['max_issues_per_night']`` (default 12)
    new items have been added. Returns a dict with the ``fetched``,
    ``enqueued``, ``skipped_unsafe`` and ``skipped_duplicate`` counts.
    """
    max_issues = config.get("max_issues_per_night", 12)
    counts = {
        "fetched": 0,
        "enqueued": 0,
        "skipped_unsafe": 0,
        "skipped_duplicate": 0,
    }
    for project_key, repo in PROJECT_REPOS.items():
        issues = fetch_fn(project_key)
        counts["fetched"] += len(issues)
        for issue in issues:
            if counts["enqueued"] >= max_issues:
                break
            item = to_queue_item(issue, repo)
            safe, _reason = is_safe(item, config)
            if not safe:
                counts["skipped_unsafe"] += 1
                continue
            if queue.enqueue(QueueItem(**item)):
                counts["enqueued"] += 1
            else:
                counts["skipped_duplicate"] += 1
        if counts["enqueued"] >= max_issues:
            break
    return counts


def main():
    parser = argparse.ArgumentParser(
        description="Poll SonarQube and enqueue safe issues into the work queue."
    )
    parser.add_argument("--db", required=True, help="path to the queue SQLite file")
    parser.add_argument(
        "--config",
        default=str(Path(__file__).resolve().parent.parent / "config" / "safety.json"),
        help="safety config path (default: config/safety.json)",
    )
    args = parser.parse_args()

    token = os.environ.get("SONAR_TOKEN") or None
    config = load_config(args.config)
    queue = WorkQueue(args.db)
    try:
        fetch = partial(fetch_issues, token=token)
        counts = poll_once(queue, config, fetch_fn=fetch)
    finally:
        queue.close()
    print(json.dumps(counts))


if __name__ == "__main__":
    main()