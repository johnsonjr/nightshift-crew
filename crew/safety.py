"""Safety policy for which SonarQube issues the crew may act on.

The policy lives in ``config/safety.json`` at the repository root. Only the
Python standard library is used.
"""

import json
from pathlib import Path
from typing import Dict, Tuple

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "safety.json"

_BLOCKER_SEVERITY = "BLOCKER"


def load_config(path=None, *, allowed_root=None) -> Dict:
    """Load the safety config. Defaults to config/safety.json at the repo root."""
    if allowed_root is None:
        allowed_root = Path(__file__).resolve().parent.parent / "config"
    allowed_root = Path(allowed_root).resolve()
    # Expand ~ on the path input
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    config_path = config_path.expanduser()
    # Reject literal '..' path components
    parts = list(config_path.parts)
    if ".." in parts:
        raise ValueError(
            f"refusing to load config with '..' path component: {config_path!r}"
        )
    # Resolve the path and validate it is within allowed_root
    resolved = config_path.resolve()
    if not resolved.is_relative_to(allowed_root):
        raise ValueError(
            f"refusing to load config {config_path!r} outside allowed root {allowed_root!r}"
        )
    with open(resolved, "r", encoding="utf-8") as fh:
        return json.load(fh)


def is_safe(issue: Dict, config: Dict) -> Tuple[bool, str]:
    """Decide whether an issue may be worked on.

    ``issue`` is a mapping with ``repo``, ``rule`` and ``severity`` keys.
    Returns ``(True, "")`` when allowed, otherwise ``(False, reason)`` with a
    human-readable rejection reason.

    Rules:
    - ``repo`` must be listed in ``allowed_repos``.
    - If ``allowed_rule_prefixes`` is non-empty, ``rule`` must start with one
      of those prefixes.
    - ``severity`` must not be BLOCKER.
    """
    repo = issue.get("repo", "")
    rule = issue.get("rule", "")
    severity = str(issue.get("severity", "")).strip().upper()

    allowed_repos = config.get("allowed_repos") or []
    if repo not in allowed_repos:
        return (False, f"repo {repo!r} is not in allowed_repos")

    prefixes = config.get("allowed_rule_prefixes") or []
    if prefixes and not any(rule.startswith(prefix) for prefix in prefixes):
        return (False, f"rule {rule!r} does not match any allowed_rule_prefixes")

    if severity == _BLOCKER_SEVERITY:
        return (False, "severity BLOCKER is never safe to auto-fix")

    return (True, "")
