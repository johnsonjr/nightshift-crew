"""Tests for the safety policy."""

import sys
import os
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crew.safety import load_config, is_safe

CONFIG = {
    "allowed_repos": ["johnsonjr/click", "johnsonjr/requests"],
    "allowed_rule_prefixes": [],
    "max_issues_per_night": 12,
}

PREFIXED_CONFIG = {
    "allowed_repos": ["johnsonjr/click"],
    "allowed_rule_prefixes": ["python:S1", "python:S3"],
}


def make_issue(**overrides):
    issue = {
        "issue_key": "CLICK-1",
        "repo": "johnsonjr/click",
        "rule": "python:S1234",
        "severity": "MAJOR",
    }
    issue.update(overrides)
    return issue


class TestIsSafeAccept:
    def test_plain_allowed_issue_is_safe(self):
        ok, reason = is_safe(make_issue(), CONFIG)
        assert ok is True
        assert reason == ""

    def test_both_allowed_repos_accepted(self):
        for repo in CONFIG["allowed_repos"]:
            ok, _ = is_safe(make_issue(repo=repo), CONFIG)
            assert ok is True

    def test_severity_case_insensitive_accept(self):
        ok, _ = is_safe(make_issue(severity="critical"), CONFIG)
        assert ok is True

    def test_rule_prefix_matching(self):
        ok, _ = is_safe(make_issue(rule="python:S3776"), PREFIXED_CONFIG)
        assert ok is True


class TestIsSafeReject:
    def test_disallowed_repo_rejected(self):
        ok, reason = is_safe(make_issue(repo="someone/else"), CONFIG)
        assert ok is False
        assert "allowed_repos" in reason

    def test_blocker_severity_rejected(self):
        ok, reason = is_safe(make_issue(severity="BLOCKER"), CONFIG)
        assert ok is False
        assert "BLOCKER" in reason

    def test_blocker_rejected_case_insensitively(self):
        ok, _ = is_safe(make_issue(severity="blocker"), CONFIG)
        assert ok is False

    def test_rule_outside_prefixes_rejected(self):
        ok, reason = is_safe(make_issue(rule="python:S9999"), PREFIXED_CONFIG)
        assert ok is False
        assert "prefix" in reason

    def test_empty_prefix_list_allows_any_rule(self):
        ok, _ = is_safe(make_issue(rule="anything:Goes"), CONFIG)
        assert ok is True

    def test_repo_checked_before_severity(self):
        ok, reason = is_safe(
            make_issue(repo="evil/repo", severity="BLOCKER"), CONFIG
        )
        assert ok is False
        assert "allowed_repos" in reason


class TestLoadConfig:
    def test_loads_explicit_path(self, tmp_path):
        path = tmp_path / "safety.json"
        path.write_text('{"allowed_repos": ["a/b"], "allowed_rule_prefixes": []}')
        config = load_config(path, allowed_root=tmp_path)
        assert config["allowed_repos"] == ["a/b"]

    def test_loads_repo_default_config(self):
        config = load_config()
        assert "johnsonjr/click" in config["allowed_repos"]

    def test_valueerror_dir_traversal(self, tmp_path):
        # Test ValueError when path contains '..' component
        path = tmp_path / ".." / "safety.json"
        path.write_text('{"allowed_repos": ["a/b"]}')
        with pytest.raises(ValueError, match="refusing to load config with '..'"):
            load_config(path)

    def test_valueerror_outside_root(self, tmp_path):
        # Test ValueError when path is absolute and outside allowed_root
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()
        path = outside_dir / "safety.json"
        path.write_text('{"allowed_repos": ["a/b"]}')
        with pytest.raises(ValueError, match="refusing to load config"):
            load_config(path)

    def test_valueerror_inroot_symlink(self, tmp_path):
        # Test ValueError when in-root symlink points outside allowed_root
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()
        target_file = outside_dir / "safety.json"
        target_file.write_text('{"allowed_repos": ["a/b"]}')
        link_path = tmp_path / "inroot_link.json"
        os.symlink(str(target_file), link_path)
        with pytest.raises(ValueError, match="refusing to load config"):
            load_config(link_path)

    def test_loaded_config_works_with_is_safe(self):
        config = load_config()
        ok, _ = is_safe(make_issue(), config)
        assert ok is True
