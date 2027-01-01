# Template drift

This file records local differences from the `abuzucom/agents` template.
The template revision is `122dbc77eb2f087285ae5fbed471e8c2a13a8ca0` (v2.92.0).

## Taken

Everything that the sections below do not list. That includes the policy with
its copies, `scripts/`, `hooks/`, `skills/`, `tests/`, `broker/`,
`integrations/pi/`, the client settings, and five policy workflows.

## Declined

- `release.yml`, `scripts/release.py`, and
  `hooks/workflow-scripts.local.txt`. These files serve the source repository.
- `docs/agent-policy/source-orientation.md`, `docs/gate-threat-model.md`,
  `docs/review-read-check-coverage.md`, `docs/codeql-triage.md`,
  `policy-digests.json`, `DRIFT.md`, and `adopters/`.
- `LICENSE`, `SECURITY.md`, `CHANGELOG.md`, `README.md`, and the `.github`
  templates as copies. A license needs its own decision.
- The test modules that read a declined file: `test_release_*`,
  `test_policy_size_report_*`,
  `test_policy_marker_names`, and `test_source_publishing_scripts`.

## Current drift

- `os-tests.yml` sets a 180 second shard limit for the Windows job.
- `Makefile`, `sync-check.yml`, and `scripts/check_agent_prose_gate.py` name
  the prose files of this repository.
- `.gitattributes`, `.claudeignore`, `.editorconfig`, and `.gitignore` hold
  the local entries after the template entries.
- `hook-coverage-baseline.json` is the template file. The tool refuses to
  write a baseline as root.
- The review callers, the manifest, and the matching tests stay local. The callers pin
  `abuzucom/agents-personas` 1.20.8.
- `hooks/workflow-scripts.local.txt` holds the eight InfinitePrep script entries.
- `docs/repository-guide.md` holds the project sections that earlier
  versions of `AGENTS.md` or the orientation carried.

## Records from earlier updates

These records predate v2.92.0. Git history holds the full earlier file.
The release replaced every template file that these records call changed.

- `Makefile` and `sync-check.yml` list InfinitePrep prose files. The
  `check_anti_delegation.py` step in `sync-check.yml` reads the same list.
- Every workflow keeps the InfinitePrep action pins. Dependabot moved those
  pins past the template pins.
- `tests/test_gate_pr_integrity_timeline.py` asserts the InfinitePrep
  `actions/github-script` pin.
- The application tests follow the template five-word test name rule.
- The `sync-check.yml` suite steps run in a shell that drops
  `GITHUB_EVENT_PATH`. A push payload otherwise fails the compliance scanner
  tests.
- `sync-check.yml` holds no `tests-windows` or `tests-macos` job. Both jobs
  run from `os-tests.yml`. That workflow omits the `edited` event.
  `sync-check.yml` probes the hook launchers in `check-sync` and skips
  AgentLint for a light change.
- `tests/test_push_event_workflow_wiring.py` and
  `tests/test_parallel_test_runner.py` read the suite steps from both
  workflows.
- `agents-md-compliance.yml` triggers on pull requests to `main` instead of
  pushes to `main`. The `check-sync` job of `sync-check.yml` runs on pull
  requests only. A push to `main` runs neither check.
- `.gitattributes` keeps `* text=auto eol=lf` and adds the policy entries.
- `pyproject.toml` excludes the copied gate files from Ruff. The agents lint
  in `ci.yml` covers those files.
- `docs/project-orientation.md` holds InfinitePrep facts.
- `hooks/workflow-scripts.txt` ends with eight InfinitePrep entries for
  `scripts/` and `packaging/` commands. It omits the four template
  `scripts/release.py` forms. InfinitePrep holds no `scripts/release.py`.
