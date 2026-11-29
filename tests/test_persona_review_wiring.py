#!/usr/bin/env python3
"""Cover the agents-personas adorno, havel, and generay wiring and the label callers."""

import hashlib
import json
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
UI_CALLER = WORKFLOWS / "ui-review-pr.yml"
LABEL_CALLER = WORKFLOWS / "persona-review-labels.yml"
STOP_NOTICE = WORKFLOWS / "stop-requested-notice.yml"
EXEMPTIONS = ROOT / ".compliance-tree-exemptions.json"
LABEL_CALLER_KEY = ".github/workflows/persona-review-labels.yml"
STOP_NOTICE_KEY = ".github/workflows/stop-requested-notice.yml"

PERSONAS_COMMIT = "1649e5c9710fd85d6cca12006e344af27a5404a6"
PERSONAS_WORKFLOWS = "abuzucom/agents-personas/.github/workflows/"
PROVIDER_KEY_NAME = "OLLAMA_API_KEY"
PROVIDER_KEY_BINDING = "${{ secrets.OLLAMA_API_KEY }}"
UI_PATH_FILTER = "src/infiniteprep/ui/**"
HAVEL_REGIMES = "eu, us"
STOP_LABEL = "stop-requested"
ADORNO_CHECK = "adorno / ui"
REVIEW_PERMISSIONS = {"checks": "write", "contents": "read", "pull-requests": "write"}
REVIEW_WRITE_SCOPES = {"checks": "write", "pull-requests": "write"}
# Each label caller job names its wrapper. Only the scan label differs.
LABEL_JOB_WRAPPERS = {
    "foucault": "foucault-security-review.yml",
    "euler": "euler-quality-review.yml",
    "adorno": "adorno-ui-review.yml",
    "generay": "generay-time-review.yml",
    "havel": "havel-privacy-review.yml",
}
# These label jobs start only on the label add and the stop-requested removal.
# A ci caller reviews each push for these personas.
CI_BACKED_JOBS = ("foucault", "euler", "adorno")
LABEL_ONLY_JOBS = ("generay", "havel")
UNTRUSTED_PREFILTER_MARKERS = ("already_reviewed", "checks.listForRef", "checks: read")


def load_workflow(path: Path) -> dict:
    """Parse one workflow file, failing when the file is absent."""
    if not path.is_file():
        raise AssertionError(f"missing workflow: {path.relative_to(ROOT)}")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def compute_blob_digest(path: Path) -> str:
    """Return the SHA-256 of the file bytes with CRLF folded to LF.

    The fold matches the committed LF blob on a Windows checkout.
    """
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def build_wrapper_reference(wrapper: str) -> str:
    """Return the pinned remote reference for one persona wrapper."""
    return f"{PERSONAS_WORKFLOWS}{wrapper}@{PERSONAS_COMMIT}"


def load_reviewed_entry(key: str) -> dict:
    """Return one reviewed pull_request_target entry from the manifest."""
    manifest = json.loads(EXEMPTIONS.read_text(encoding="utf-8"))
    entries = manifest["pull_request_target"]
    if key not in entries:
        raise AssertionError(f"manifest lacks {key}")
    return entries[key]


class UiReviewCallerTest(unittest.TestCase):
    """Keep the adorno ci caller pinned, scoped to UI paths, and complete."""

    def setUp(self) -> None:
        self.workflow = load_workflow(UI_CALLER)
        self.text = UI_CALLER.read_text(encoding="utf-8")

    def test_ui_caller_triggers_after_ci(self) -> None:
        trigger = self.workflow["on"]["workflow_run"]
        self.assertEqual(trigger["workflows"], ["ci"])
        self.assertEqual(trigger["types"], ["completed"])
        self.assertEqual(trigger["branches-ignore"], ["main"])

    def test_ui_review_pins_personas_commit(self) -> None:
        review_job = self.workflow["jobs"]["review"]
        self.assertEqual(review_job["uses"], build_wrapper_reference("adorno-ui-review.yml"))
        self.assertEqual(review_job["with"]["personas_ref"], PERSONAS_COMMIT)
        self.assertIs(review_job["with"]["fail_on_block"], True)
        self.assertIs(review_job["with"]["pr_comment"], True)

    def test_ui_review_filters_ui_paths(self) -> None:
        paths = self.workflow["jobs"]["review"]["with"]["paths"]
        self.assertEqual(paths.split(), [UI_PATH_FILTER])

    def test_ui_review_grants_wrapper_permissions(self) -> None:
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertEqual(self.workflow["jobs"]["review"]["permissions"], REVIEW_PERMISSIONS)

    def test_ui_caller_maps_one_secret(self) -> None:
        self.assertEqual(self.text.count("secrets:"), 1)
        self.assertEqual(
            self.workflow["jobs"]["review"]["secrets"],
            {"MODEL_API_KEY": PROVIDER_KEY_BINDING},
        )

    def test_ui_docs_skip_names_check(self) -> None:
        skip_job = self.workflow["jobs"]["documentation-skipped"]
        script = skip_job["steps"][0]["with"]["script"]
        self.assertIn(f"name: '{ADORNO_CHECK}'", script)

    def test_ui_caller_never_prefilters_checks(self) -> None:
        for marker in UNTRUSTED_PREFILTER_MARKERS:
            with self.subTest(marker=marker):
                self.assertNotIn(marker, self.text)


class LabelCallerTest(unittest.TestCase):
    """Keep the label caller pinned, bound to reviewed wrappers, and checkout free."""

    def setUp(self) -> None:
        self.workflow = load_workflow(LABEL_CALLER)
        self.jobs = self.workflow["jobs"]

    def test_label_caller_trigger_types(self) -> None:
        self.assertEqual(
            self.workflow["on"],
            {"pull_request_target": {"types": ["labeled", "synchronize", "unlabeled"]}},
        )
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})

    def test_label_jobs_pin_wrappers(self) -> None:
        self.assertEqual(set(self.jobs), set(LABEL_JOB_WRAPPERS))
        for name, wrapper in LABEL_JOB_WRAPPERS.items():
            with self.subTest(job=name):
                job = self.jobs[name]
                self.assertEqual(job["uses"], build_wrapper_reference(wrapper))
                self.assertEqual(job["with"]["personas_ref"], PERSONAS_COMMIT)
                self.assertEqual(job["permissions"], REVIEW_PERMISSIONS)
                self.assertEqual(job["secrets"], {"MODEL_API_KEY": PROVIDER_KEY_BINDING})
                self.assertNotIn("steps", job)

    def test_ci_backed_jobs_start_once(self) -> None:
        for name in CI_BACKED_JOBS:
            with self.subTest(job=name):
                condition = self.jobs[name]["if"]
                self.assertIn(f"github.event.label.name == '{name}-scan-requested'", condition)
                self.assertIn(f"github.event.label.name == '{STOP_LABEL}'", condition)
                self.assertNotIn("contains(", condition)

    def test_label_only_jobs_follow_label(self) -> None:
        for name in LABEL_ONLY_JOBS:
            with self.subTest(job=name):
                condition = self.jobs[name]["if"]
                self.assertIn(
                    f"contains(github.event.pull_request.labels.*.name, '{name}-scan-requested')",
                    condition,
                )
                self.assertIn(f"github.event.label.name == '{STOP_LABEL}'", condition)

    def test_label_adorno_filters_paths(self) -> None:
        self.assertEqual(self.jobs["adorno"]["with"]["paths"].split(), [UI_PATH_FILTER])

    def test_label_havel_declares_regimes(self) -> None:
        self.assertEqual(self.jobs["havel"]["with"]["regimes"], HAVEL_REGIMES)


class StopNoticeTest(unittest.TestCase):
    """Keep the stop-requested notice secret free and checkout free."""

    def setUp(self) -> None:
        self.workflow = load_workflow(STOP_NOTICE)
        self.text = STOP_NOTICE.read_text(encoding="utf-8")

    def test_stop_notice_trigger_scope(self) -> None:
        self.assertEqual(self.workflow["on"], {"pull_request_target": {"types": ["labeled"]}})
        self.assertEqual(self.workflow["permissions"], {})
        notice = self.workflow["jobs"]["notice"]
        self.assertEqual(notice["if"], f"github.event.label.name == '{STOP_LABEL}'")
        self.assertEqual(notice["permissions"], {"pull-requests": "write"})

    def test_stop_notice_holds_no_secret(self) -> None:
        self.assertNotIn("secrets", self.text)
        self.assertNotIn("actions/checkout", self.text)


class ReviewedManifestTest(unittest.TestCase):
    """Pin each pull_request_target caller in the reviewed exemption manifest."""

    def test_manifest_pins_label_caller(self) -> None:
        entry = load_reviewed_entry(LABEL_CALLER_KEY)
        self.assertEqual(entry["sha256"], compute_blob_digest(LABEL_CALLER))
        self.assertEqual(entry["secrets"], [PROVIDER_KEY_NAME])
        self.assertEqual(entry["permissions"], REVIEW_WRITE_SCOPES)
        self.assertEqual(
            entry["reusable_workflows"],
            {
                build_wrapper_reference(wrapper): None
                for wrapper in sorted(LABEL_JOB_WRAPPERS.values())
            },
        )

    def test_manifest_pins_stop_notice(self) -> None:
        entry = load_reviewed_entry(STOP_NOTICE_KEY)
        self.assertEqual(entry["sha256"], compute_blob_digest(STOP_NOTICE))
        self.assertEqual(entry["secrets"], [])
        self.assertEqual(entry["permissions"], {"pull-requests": "write"})

    def test_manifest_lists_full_shas(self) -> None:
        entry = load_reviewed_entry(LABEL_CALLER_KEY)
        for reference in entry["reusable_workflows"]:
            with self.subTest(reference=reference):
                self.assertRegex(reference, re.compile(r"@[0-9a-f]{40}\Z"))


if __name__ == "__main__":
    unittest.main()
