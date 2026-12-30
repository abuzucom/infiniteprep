# Pull request review wiring

Five model reviewers from `abuzucom/agents-personas` cover infiniteprep pull
requests:

| Persona | Policy | Check | Runs |
|---|---|---|---|
| foucault | security | `foucault / security` | after every `ci` run, and on its label |
| euler | code quality | `euler / quality` | after every `ci` run, and on its label |
| adorno | UI | `adorno / ui` | after every `ci` run for UI changes, and on its label |
| havel | privacy | `havel / privacy` | on its label only |
| generay | date and time | `generay / time` | on its label only |

Each reviewer posts a pull request comment and a check run.

## Pins

| Repository | Release | Commit |
|---|---|---|
| `abuzucom/agents-personas` | 1.20.8 | `4b2624956d78c5bdbc9c3c9671e514bb90273bb6` |

Each caller job pins the wrapper `uses:` reference and the `personas_ref`
input to the same full commit SHA. Upgrade every value together.

## Event flow

1. `.github/workflows/ci.yml` runs the wiring tests on the pull request.
2. `security-review-pr.yml`, `quality-review-pr.yml`, and `ui-review-pr.yml`
   trigger on completion of `ci`.
3. Each of those callers resolves the pull request from the workflow run head.
4. A pull request that changes only documentation gets a skipped check and
   no model call.
5. Each caller calls its pinned wrapper.

Every completed `ci` run gets a review. No existing check run skips it. Any
workflow with `checks: write` can publish a check with any name and title.

`workflow_run` runs only from the default branch. Renaming the `ci` workflow
stops the three automatic reviews.

## UI path filter

`ui-review-pr.yml` passes `paths: src/infiniteprep/ui/**` to the adorno
wrapper. A pull request without a matching file gets a skipped
`adorno / ui` check titled "No matching files". A pull request with the
`adorno-scan-requested` label passes that filter.

## Labels

`persona-review-labels.yml` runs on `pull_request_target` label and push
events. GitHub runs that file from the base branch. A pull request cannot
edit it. The engine reads the head as Git objects and never executes it.
Each job sets `same_repository_only: true`. A label job on a fork pull
request fails before any job receives the provider key.

| Label | Effect |
|---|---|
| `foucault-scan-requested` | Starts a foucault review at once. |
| `euler-scan-requested` | Starts a euler review at once. |
| `adorno-scan-requested` | Starts an adorno review at once and passes the UI path filter. |
| `havel-scan-requested` | Starts a havel review. Each later push reviews again. Another label add starts nothing. |
| `generay-scan-requested` | Starts a generay review. Each later push reviews again. Another label add starts nothing. |
| `stop-requested` | Pauses every persona. Each paused review posts a skipped check titled "Scans stopped". |

Removing `stop-requested` reviews the current head with foucault, euler,
and adorno. It also reviews with each label-only persona that carries its
label. `stop-requested-notice.yml` posts a comment when a person adds
`stop-requested`. The comment says to remove the label before merge.

Anyone with triage access or higher can add or remove a label. Repository
access is the only control on who requests a scan.

havel declares the `eu, us` regime scope. The scope covers GDPR, ePrivacy,
eIDAS, and the United States state privacy laws in havel's scope profiles.

## Reviewed pull_request_target workflows

The trusted `Immutable Compliance` scan refuses a `pull_request_target`
workflow that `.compliance-tree-exemptions.json` does not review. The scan
reads that manifest from the base branch only. The manifest pins the SHA-256
of `persona-review-labels.yml` and `stop-requested-notice.yml`. It lists the
allowed secret, write scopes, and remote wrappers.

A change to either workflow needs two pull requests:

1. Update the manifest digest and merge it to `main`.
2. Change the workflow bytes to match.

`tests/test_persona_review_wiring.py` computes each digest and reports the
expected value.

## Files

- `.github/workflows/security-review-pr.yml` calls
  `foucault-security-review.yml`.
- `.github/workflows/quality-review-pr.yml` calls
  `euler-quality-review.yml`. `exclude_paths` stays empty.
- `.github/workflows/ui-review-pr.yml` calls `adorno-ui-review.yml`.
- `.github/workflows/persona-review-labels.yml` calls all five wrappers.
- `.github/workflows/stop-requested-notice.yml` posts the stop notice.
- The wrappers load the engine, the persona policy, and the model adapter
  from the pinned commit. This repository holds no adapter copies.
- `tests/test_review_wiring.py` checks the foucault and euler callers.
  `tests/test_persona_review_wiring.py` checks the adorno caller, the label
  caller, the stop notice, and the manifest pins.

## Large diffs

The engine splits a large diff into chunks under the mode caps. A file past
the caps counts as unreviewed and forces a `NEEDS-HUMAN` verdict.
`NEEDS-HUMAN` warns and concludes neutral. A human reviewer must assess the
complete diff.

A reply that stays invalid after one retry also records `NEEDS-HUMAN`. A run
that fails before a verdict warns and concludes neutral. Neither result blocks
a merge. A `BLOCK` verdict still fails the check.

A neutral review check is inconclusive. It is not evidence of a clean review.
A person must read the review comment and assess the change before merge.

## Forks

The engine publishes a skipped check for a fork pull request. It withholds
the provider key from the fork. The callers set no `fork_review` input.

## Repository settings

Configure these settings in the GitHub repository:

- An `OLLAMA_API_KEY` repository secret. Every caller maps it to
  `MODEL_API_KEY`.
- The six labels from the label table.
- Branch protection that requires a human approval. Never configure a model
  review check as the only required status. Prompt injection in the pull
  request can steer a model verdict.
- Keep `adorno / ui`, `havel / privacy`, and `generay / time` optional. A
  required label check stops each pull request without the label from
  merging.

## Upgrade procedure

1. Pick the new `abuzucom/agents-personas` commit on its `main` branch.
2. Update every `uses:` pin, every `personas_ref` value, and every release
   comment together.
3. Update `PERSONAS_COMMIT` in `tests/test_review_wiring.py` and
   `tests/test_persona_review_wiring.py`.
4. Update the label caller digest in `.compliance-tree-exemptions.json`
   first. Merge that change before the workflow change.
5. Update the pin table above and `CHANGELOG.md`.
