#!/usr/bin/env python3
"""Cover the fork guard and the event scope of the persona label caller."""

import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
LABEL_CALLER = ROOT / ".github" / "workflows" / "persona-review-labels.yml"
LABEL_JOBS = ("foucault", "euler", "adorno", "generay", "havel")
LABEL_ONLY_JOBS = ("generay", "havel")
SYNCHRONIZE_CLAUSE = "github.event.action == 'synchronize'"
# A broad negation also matches an unrelated label add.
BROAD_ACTION_CLAUSE = "github.event.action != 'unlabeled'"


def load_label_jobs() -> dict:
    """Return the jobs mapping of the label caller."""
    if not LABEL_CALLER.is_file():
        raise AssertionError(f"missing workflow: {LABEL_CALLER.relative_to(ROOT)}")
    return yaml.safe_load(LABEL_CALLER.read_text(encoding="utf-8"))["jobs"]


class LabelCallerForkGuardTest(unittest.TestCase):
    """Fail a fork head before any label job receives the provider key."""

    def test_label_jobs_refuse_forks(self) -> None:
        jobs = load_label_jobs()
        for name in LABEL_JOBS:
            with self.subTest(job=name):
                self.assertIs(jobs[name]["with"]["same_repository_only"], True)


class LabelOnlyEventScopeTest(unittest.TestCase):
    """Start havel and generay only on a push, the persona label, or a resume."""

    def test_label_only_jobs_scope_events(self) -> None:
        jobs = load_label_jobs()
        for name in LABEL_ONLY_JOBS:
            with self.subTest(job=name):
                condition = jobs[name]["if"]
                self.assertIn(SYNCHRONIZE_CLAUSE, condition)
                self.assertIn(
                    "github.event.action == 'labeled' && "
                    f"github.event.label.name == '{name}-scan-requested'",
                    condition,
                )
                self.assertIn(
                    "github.event.action == 'unlabeled' && "
                    "github.event.label.name == 'stop-requested'",
                    condition,
                )
                self.assertNotIn(BROAD_ACTION_CLAUSE, condition)


if __name__ == "__main__":
    unittest.main()
