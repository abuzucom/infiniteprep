# Decision register

This file records the owner's project decisions by number. Each entry is a
record. An entry grants no authorization. Rule sign-offs still happen at the
act, as `AGENTS.md` requires.

Only the planning session assigns new numbers. Other agents record a choice as
text in the task issue. The planning session then adds the entry here.

Entries marked "superseded" stay for reference. The later entry applies.

## Earlier decisions still referenced

Entries before D93 predate this register. Only the ones still cited appear.

| ID | Decision |
| --- | --- |
| D80 | Every PR carries a How to test section. |
| D82 | Signed installers wait until the signing certificates exist. |
| D85 | Per-format limits apply for the XDJ-RX3, CDJ-3000, Serato DJ Pro, and djay Pro. D333 sets the source rule. |
| D86 | With no target device, the safe format is FLAC up to 48 kHz and 24-bit. |
| D88 | Earlier stem separation notes are background only. D217 applies. |

## D93 to D206: USB and DJ export (2026-11-06)

The 2026-11-06 planning handoff numbered these 1 to 114. Decision N is
D(N+92).

| ID | Decision |
| --- | --- |
| D93 | Show all available drive identifiers, including volume serial. |
| D94 | Block export for unknown filesystem or partition layouts. |
| D95 | Store update backups on the computer. |
| D96 | Block export when estimated space is insufficient. |
| D97 | Make extra free-space headroom configurable. |
| D98 | Offer fixed-byte and percentage reserves. |
| D99 | Set the initial reserve to zero. |
| D100 | Show omissions in an in-app per-track report. |
| D101 | Use exported, exported with omissions, skipped, and failed statuses. |
| D102 | Include omitted source values in reports. |
| D103 | Include automatic phrase analysis. |
| D104 | Analyze phrase boundaries, labels, and fill-in markers. |
| D105 | Offer review and automatic-save modes. Default to review. |
| D106 | Support phrase edits and previewed bulk decisions. |
| D107 | Reuse the cue-edit lifecycle for phrase edits. |
| D108 | Preserve imported Hot Cue Auto Load and allow per-track edits. |
| D109 | Save Hot Cue Auto Load edits for later exports. |
| D110 | Allow assignment of verified rekordbox memory-cue colors. |
| D111 | Support per-cue and bulk color assignment. |
| D112 | Save memory-cue color edits for later exports. |
| D113 | Preserve and edit imported My Tags. |
| D114 | Save My Tags vocabulary and track assignments. |
| D115 | Map My Tags to verified equivalent destination fields. |
| D116 | Use a separate completion manifest and verified database fields. |
| D117 | Record in-progress and completed manifest states. |
| D118 | Use UTC timestamps. |
| D119 | Cover My Tags vocabulary and assignments in the digest. |
| D120 | Use SHA-256 over canonicalized tags and assignments. |
| D121 | Record analysis versions for generated exported data. |
| D122 | Require parser and target application or device checks where available. |
| D123 | Allow release with hardware validation marked pending. |
| D124 | Use one reviewed model with per-destination adapters. |
| D125 | Compare a dedicated helper with standard-library XML generation. |
| D126 | Use pinned independent parser readers in CI. |
| D127 | Mark a target unsupported if its application rejects a parser-accepted export. |
| D128 | Offer single-target and multi-target USB exports. |
| D129 | Show one overall track status with target-specific details. |
| D130 | Confirm after showing target identity, profiles, changes, and space estimate. |
| D131 | Refuse system and boot volumes. |
| D132 | Recheck drive identity and safety immediately before writing. Abort on change. |
| D133 | Superseded by D201. |
| D134 | Ask the user to resolve ambiguous track matches. |
| D135 | Match by verified stable ID, then exact normalized path. |
| D136 | Allow broad XDJ and CDJ family profiles. |
| D137 | Stop on read-only media without changing mount state or permissions. |
| D138 | Refuse filesystem errors and show repair guidance. |
| D139 | Remove the in-progress USB manifest during recovery. Keep the journal. |
| D140 | Retain only the latest completed manifest. |
| D141 | Use JSON for the manifest. |
| D142 | Store the manifest in an InfinitePrep metadata folder. |
| D143 | Let the user select the full library, one playlist, or multiple playlists. |
| D144 | Record scope, playlist names, and track count. |
| D145 | Record detailed result counts per target. |
| D146 | Include per-track omissions in the manifest. |
| D147 | Include omitted source values in the manifest. |
| D148 | Identify tracks by relative path, title, and artist. |
| D149 | Superseded by D200. |
| D150 | Run missing phrase analysis during export preflight. |
| D151 | Run phrase analysis and wait before export. |
| D152 | Keep low-confidence phrases tentative and omit them until reviewed. |
| D153 | Allow an optional disclosed network phrase-analysis service. |
| D154 | Decide network payload after provider and privacy review. |
| D155 | Use persistent network opt-in after disclosure. |
| D156 | Offer confirmed local analysis if the network provider fails. |
| D157 | Use local phrase analysis by default. Enable network analysis only after opt-in. |
| D158 | Implement the preflight and safety stage before device writers. |
| D159 | Set device-adapter PR boundaries after format research. |
| D160 | Support Windows, macOS, and Linux release platforms. |
| D161 | Use fixed operating-system tools for drive inspection. |
| D162 | Let each adapter manage format-defined device paths. |
| D163 | Ask Create New or Update on each export. |
| D164 | Replace a conflicting database only after backup, preview, and confirmation. |
| D165 | Delete computer backups after verified success. |
| D166 | Prompt on reconnect with Resume, Restore, or Leave unchanged. |
| D167 | Map rekordbox-specific data to verified equivalents across formats. |
| D168 | Omit approximate mappings until the user approves them. |
| D169 | Save approved mappings for future exports. |
| D170 | Key saved mappings by exporter version and destination profile. |
| D171 | Preserve and edit imported My Tags categories. |
| D172 | Use On, Off, or Inherit for Hot Cue Auto Load. |
| D173 | Default Hot Cue Auto Load to Inherit. |
| D174 | Allow custom phrase labels. |
| D175 | Allow analyzer-proposed custom labels for review. |
| D176 | After analysis, offer review, omission, or cancellation. |
| D177 | Require benchmark and confidence reporting. Review release without a fixed threshold. |
| D178 | Show boundary and label evidence in phrase review. |
| D179 | Record reader names, versions, and results in the manifest. |
| D180 | Use a conservative upper-bound space estimate. |
| D181 | Use PowerShell Storage commands on Windows. |
| D182 | Superseded by D203. |
| D183 | Use lsblk JSON and df on Linux. |
| D184 | Restrict the first USB release to FAT32. |
| D185 | Require MBR with exactly one partition. |
| D186 | Require that partition to be primary. |
| D187 | Refuse active or bootable partitions. |
| D188 | Accept removable-class drives only. D372 refines the class rule. |
| D189 | Refuse targets with unknown database-format support. |
| D190 | Use only family-common verified capabilities in broad profiles. |
| D191 | Match recovery by verified volume ID. Confirm if needed. |
| D192 | Keep a computer journal and a USB in-progress marker. |
| D193 | Offer manual cleanup and configurable expiry for unresolved recovery data. |
| D194 | Enable expiry by default. |
| D195 | Set the default expiry to 30 days. |
| D196 | Warn before expiry, then delete automatically. |
| D197 | Warn one day before expiry. |
| D198 | If the app was closed at expiry, delete at next launch after notice. |
| D199 | When both reserve settings exist, use the larger reserve. |
| D200 | Keep the completed manifest and add a temporary in-progress record. |
| D201 | Apply reviewed InfinitePrep fields on Update after preview. |
| D202 | Block the entire export if any selected file exceeds the FAT32 4 GiB file limit. |
| D203 | Use fixed read-only diskutil commands with plist parsing on macOS. |
| D204 | Compare helper and standard-library rekordbox XML approaches with a focused prototype. |
| D205 | Cover all approved fields and omission cases in the comparison fixture. |
| D206 | Select the Traktor NML CI reader route. Open. D343 sets research first. |

## D207 to D246: scope, licensing, and D78b (2026-11-06, 2026-11-07)

| ID | Decision |
| --- | --- |
| D207 | Breaking changes are allowed until 1.0.0. The CHANGELOG names each one. Rule 6 in `AGENTS.md` stays as written. |
| D208 | No strong copyleft (GPL, AGPL) in anything shipped or downloaded. LGPL parts stay under compliance. Build-only tools stay. D415 sets the reading for model weights. |
| D209 | The copyleft cleanup (C0) came before D78b and D83a. |
| D210 | No CI license gate. Every Rule 9 proposal states the license. The docs claim no enforcement. |
| D211 | qt-material 2.14 approved with Jinja2 3.1.6 and MarkupSafe 3.0.2. A later Dependabot update moved qt-material to 2.17. |
| D212 | D78b scope: playback on notation changes, the import worker, fields and Other tags, the playback prompt, and the FFmpeg logs. |
| D213 | Order: C0, then D78b, then D83a. |
| D214 | The owner closes Dependabot PRs 40 and 44. |
| D215 | Restored from backlog: neural key detection, fake-lossless detection, intensity and arousal, and energy summaries. Each needs permissive code and weights. |
| D216 | Kept in backlog: two-deck preview, metronome audition, and prompt cue templates. |
| D217 | Stem separation comes last. Model, engine, runtime, and backends get decided at stage start. D426 replaces the last position. |
| D218 | STEM.MP4 tag writes return to scope. The writer keeps the NI `stem` atom byte for byte and shifts offsets in every track. |
| D219 | Restored: next-track suggestions, cue names and colors, automatic energy proposals, and the lossy-to-lossless warning. iTunes XML import and offline identification stay removed. |
| D220 | The 2026-11-06 handoff decisions 1 to 114 become D93 to D206. |
| D221 | One shared User-Agent: the version plus the repository URL. No email address. |
| D222 | Each restored item joins the stage it extends. |
| D223 | Remove the Essentia adapter. |
| D224 | Check fpcalc licensing from both the upstream build scripts and the configuration text in the pinned binaries. |
| D225 | Scan every pinned wheel on all three OSes. Licenses come from the wheels' own files. |
| D226 | C0 split: Essentia removal first, then the research record. |
| D227 | Research that needs downloads runs in a CI workflow on a branch that never merges. |
| D228 | No pip install reaches a user machine. The installer and updater use the verified release bundle. |
| D229 | D83b provides a Windows online installer and an in-app updater. No CPython runtime, pip, deb, or rpm packages. |
| D230 | The application wheel leaves the release assets. |
| D231 | The bundle check uses a per-OS allowlist plus a denylist of Qt tools and GPL-3-only Qt modules. |
| D232 | CI publishes a build-provenance attestation for each package. The installer and updater verify it before unpacking. |
| D233 | First launch asks whether to check GitHub for updates. The answer persists. Every download still needs approval. |
| D234 | The online installer is Windows only and installs the NSIS layout. |
| D235 | Updates download and verify into staging. A helper swaps files, keeps a rollback copy, never touches user data, and relaunches. A failed swap restores the rollback. |
| D236 | D83b1 is the online installer. D83b2 is the updater. |
| D237 | D78b1 is the import worker. D78b2 holds the small fixes. |
| D238 | Import scans first, then uses one transaction with a savepoint per file. Cancel or a crash rolls back the batch. |
| D239 | Superseded by D379. |
| D240 | Import ends with a report of counts and expandable per-file warnings, with a Copy button. D380 sets when it opens. |
| D241 | Superseded by D386. |
| D242 | Other tags show in a read-only key and value table. Binary frames show size and SHA-256. |
| D243 | No playback prompt. Import runs while playback continues. |
| D244 | A hung file read gets a 2-minute limit with Quit Now or Keep Waiting. D390 to D392 extend it to queued batches. |
| D245 | Other tags hides keys with a leading underscore. |
| D246 | The detail panel reloads audio only when the file ID changes. Replaced by D407. |

## D247 to D324: release packages (2026-11-07, 2026-11-08)

| ID | Decision |
| --- | --- |
| D247 | D83a splits per platform: Windows, Linux, macOS, then the release job. |
| D248 | Builds run by manual trigger until the release job adds the `v*` tag trigger. |
| D249 | The build workflow merged first. |
| D250 | Build on all three OSes. |
| D251 | Pinned images `windows-2025`, `macos-14`, and `ubuntu-22.04`. D276 replaced `macos-14`. |
| D252 | The Linux baseline is glibc 2.35. RHEL 9 and Rocky 9 are out of scope. |
| D253 | Bundle Python 3.12. |
| D254 | `actions/upload-artifact` approved, pinned by full SHA. |
| D255 | Build artifacts keep for 3 days. |
| D256 | A hidden `--smoke-check <path>` flag writes the version to a new file and exits 0. |
| D257 | Storage shipped before packaging. |
| D258 | An unwritable `Data` folder gets a dialog with a Remember choice. |
| D259 | A remembered entry clears once `Data` is writable. |
| D260 | fpcalc stays per-user in every storage mode. |
| D261 | The `portable.mode` marker counts only in frozen builds, beside the executable. |
| D262 | A portable copy starts with an empty library. |
| D263 | Storage locations are set once at startup. |
| D264 | Windows installs to `%LocalAppData%\Programs\InfinitePrep`. |
| D265 | An unchecked uninstall box deletes the app data. Music and exports are never touched. |
| D266 | A separate unchecked box deletes the saved API keys. |
| D267 | NSIS 3.13 approved, build only, pinned by SHA-256. |
| D268 | CI runs the installer lifecycle end to end. |
| D269 | An existing install leads to an Uninstall and continue or Cancel prompt. |
| D270 | Package file names carry the version and platform. Packages carry LICENSE and NOTICE. |
| D271 | Rule 3 sign-off for the upload test edit. |
| D272 | Beat This! small on ONNX is the primary beat tracker. The classical tracker gives a second opinion. |
| D273 | Per-beat markers and adaptive grids are planned work in the grid stage. |
| D274 | The beat-grid stack and its packaged dependencies must be BSD-3-compatible with no LGPL. Unclear licenses are rejected. |
| D275 | A set-vector license check is the first step of the grid stage. Without a clear compatible license, grid fitting is written fresh. |
| D276 | The build matrix pins `macos-15`. |
| D277 | Superseded by D284. |
| D278 | Linux work splits into storage, then packaging. |
| D279 | The tar.gz uses the `portable.mode` marker. |
| D280 | The AppImage keeps its data beside the .AppImage file, with the D258 prompt. |
| D281 | The Linux data folder holds the database and settings only. |
| D282 | The folder beside the .AppImage is `InfinitePrep-Data`. |
| D283 | Pin linuxdeploy and its AppImage plugin, with digests computed in CI first. |
| D284 | Drop the linuxdeploy Qt plugin. |
| D285 | Pin AppImage type2-runtime 20251108. |
| D286 | linuxdeploy, its AppImage plugin, and the runtime approved after a license check. NOTICE lists the runtime's static libfuse. |
| D287 | Superseded by D393. |
| D288 | Ship two tarballs, plain and portable. |
| D289 | macOS uses per-user storage. A `portable.mode` file next to the app switches to a folder beside it. |
| D290 | macOS work splits into storage, the Settings cleanup action, and the app with its DMG. |
| D291 | The folder beside the .app is `InfinitePrep-Data`. |
| D292 | A translocated copy uses the per-user folders with no prompt. |
| D293 | The Settings cleanup action works on every OS. |
| D294 | The cleanup action offers two unchecked boxes. |
| D295 | The cleanup action deletes, then quits. |
| D296 | The cleanup action asks a second confirm, with No as the default. |
| D297 | The macOS bundle ID is `dev.infiniteprep.app`. |
| D298 | The DMG holds the app, an Applications link, and the notices. Ad-hoc signing only. |
| D299 | The release job splits into bundle checks, the tag release, and attestations. |
| D300 | The bundle check uses a pattern allowlist per OS plus a fixed denylist. |
| D301 | The bundle checks run in build-packages only. |
| D302 | Remove Qt Virtual Keyboard and GNU Readline from the bundles. |
| D303 | Trim unused Linux Qt plugins. NOTICE lists the runner libraries that remain. |
| D304 | Prune orphaned Linux libraries. The Linux job starts the app on X11 under Xvfb. |
| D305 | cyclonedx-py builds the Python SBOM entries. An in-house script adds native and system parts from the NOTICE table. |
| D306 | The SBOM work follows the attestation work. |
| D307 | One combined CycloneDX file tags each component with its platforms. |
| D308 | The SBOM ships as a release asset in SHA256SUMS, with an SBOM attestation against every package. |
| D309 | NOTICE corrections for Qt, ICU, D-Bus, FreeType, libkeyutils, zstd, and bzip2. |
| D310 | CI fetches the ICU 73.2 license at a pinned SHA-256 and ships it as `ICU-LICENSE.txt`. |
| D311 | NOTICE carries a three-year written offer for LGPL-2.1 sources and pinned source links for Qt and PySide6. |
| D312 | Trim proven-orphan files before the bundle check. |
| D313 | Drop the proven orphans. Windows also drops QML and Quick. The smoke check fails without a multimedia backend. |
| D314 | CI creates a draft release. The owner publishes it. |
| D315 | Only the release job holds `contents: write`. |
| D316 | A rerun reuses the draft. A matching SHA-256 skips an asset. A mismatch stops the job. |
| D317 | A `v*` tag must equal the three version files and point to a commit on main. |
| D318 | Release notes hold the CHANGELOG section, a download block, then the generated PR list. |
| D319 | The release job checks the six exact package names. |
| D320 | Each draft asset downloads into a fresh `mktemp -d` folder. |
| D321 | `compute_file_sha256` uses `hashlib.file_digest`. |
| D322 | The `v0.48.0` tags in the README and `release.py` stay as generic examples. |
| D323 | No retry loops around `gh` calls. A rerun of the release job is the retry. |
| D324 | The `notes` command does not create its output folder. |

## D325 to D348: planning calls (2026-11-08)

A dependency choice here does not replace Rule 9 confirmation at the act.

| ID | Decision |
| --- | --- |
| D325 | `actions/attest` v4.2.2 (MIT) at `1e69f48acb82d1966a394da916b4c1698aa569d6` for package and SBOM attestations. |
| D326 | `cyclonedx-bom` 8.0.1 (Apache-2.0), build only, in its own hash-pinned environment, with chardet on 7.x. |
| D327 | `sigstore` 4.5.1 (Apache-2.0) and its dependency tree ship in every bundle for update verification. |
| D328 | Attestation bundles ship as `<package>.sigstore.json` release assets. |
| D329 | The Sigstore trust root refreshes through TUF from `tuf-repo-cdn.sigstore.dev`. The update consent names that host. |
| D330 | Updates swap through the staged app in a hidden `--apply-update` helper mode. |
| D331 | The Windows online installer is a verified one-file bootstrap that runs the verified NSIS installer. |
| D332 | Fake-lossless detection ships first as spectral cutoff plus encoder traces. A trained model follows as a user-selectable second method. |
| D333 | Device capabilities count as verified only from vendor documentation, cited by URL and access date. |
| D334 | MP3 output uses the bundled LAME through soundfile, with 320 CBR and V0 VBR presets. |
| D335 | The app log lives in the per-user cache folder, 5 files of 1 MB, with an Open log folder button and a debug switch. |
| D336 | An agent does the beat-grid stack license check from the license files inside each download. |
| D337 | `python-stretch` 0.3.1 (MIT, Signalsmith Stretch) for pitch shift. |
| D338 | One Energy field per track, 1 to 10. A DSP score proposes. The DJ accepts, edits, or types a value. Only accepted or typed values reach tags. |
| D339 | Next-track suggestions filter by key and tempo, then rank by a DJ-picked energy direction. |
| D340 | Cues use the verified rekordbox palette. It holds two color sets. A hot cue takes one of 62 numbered shades. A memory cue takes one of eight named colors. Other exporters map to their nearest color and report approximations. This entry changed on 2026-12-31. |
| D341 | Research comes before the phrase analyzer choice. |
| D342 | The phrase research also surveys network phrase services. |
| D343 | For D206, research comes first: `abuzucom/traktor-bridge` and other permissive NML parsers. |
| D344 | The rekordbox XML exporter runs its prototype comparison and reader survey inside its own issue. |
| D345 | One shared research issue covers Serato import and export. |
| D346 | The USB database research is ready for an agent. |
| D347 | A separate research issue surveys beat-grid benchmark datasets. |
| D348 | One shared model survey covers neural keys, the fake-lossless model, and intensity and arousal. |

## D349 to D359: plan improvements (2026-11-08)

| ID | Decision |
| --- | --- |
| D349 | Numbered schema migrations on `user_version`, a backup before each, refusal of newer libraries, and backup restore on update rollback. |
| D350 | The owner merges one PR at a time. An agent sets the version bump when bringing its branch up to date, and re-bumps after an earlier merge. |
| D351 | Shared groundwork: Settings tabs, one shared edit lifecycle, and reuse of the existing proposal and review path. |
| D352 | A task index issue lists every task by status. D362 adds this register. |
| D353 | Research issues report in an issue comment and open no PR. |
| D354 | Each build reports bundle sizes and fails past a per-OS limit, set at the measured size plus 50 percent. |
| D355 | One Rule 3 rewrite makes the release tests read constants, with no weakened assertion. |
| D356 | The README roadmap points to the stage issues. |
| D357 | No weekly question batch and no cap on active issues. |
| D358 | Hardware checks stay pending under D123, with no protocol issue. |
| D359 | Shared audio fixtures. A threat model comes first for the update swap and device writes. |

## D360 to D371: repository check (2026-11-10)

D364 to D371 restate the policies in the owner's USB-6 research brief on
issue 158. That brief numbers them D1 to D12. The register numbers apply.

| ID | Decision |
| --- | --- |
| D360 | PR 193 stays one PR. It covers WAVE-1, WAVE-2, and WAVE-3. |
| D361 | OneLibrary (`exportLibrary.db`) is in scope beside legacy DeviceSQL (`export.pdb`) before the first USB release. |
| D362 | This register lives in the repository. The planning session keeps it current. |
| D363 | Priority labels are the owner's own notes. They do not change the stage order. |
| D364 | Brief D1: both USB database formats need independent software validation before the first release. Hardware validation may stay pending. |
| D365 | Brief D3: verified device profiles select the database output. No device is assumed to support both formats. |
| D366 | Brief D4: the device scope stays the XDJ-RX3 and CDJ-3000 families. |
| D367 | Brief D6: structural checks and independent readers are required. Reader acceptance does not establish hardware compatibility. |
| D368 | Brief D7: unsupported metadata is omitted and each omission is reported. D168 still governs approximate mappings. |
| D369 | Brief D9: the research compares write transaction strategies and keeps the journaling, recovery, and device safety requirements. |
| D370 | Brief D11: the research delivers separate DeviceSQL and OneLibrary reports in one handoff. |
| D371 | Brief D12: the device writer split comes from research evidence. The owner approves it before any implementation issue exists. |

## D372 to D387: drive class rule and batch queue (2026-11-11, 2026-11-12)

D372 comes from issue 207. D373 to D387 come from the owner decisions in the
comment on issue 109, in the same order. The last two answers in that comment
name the PR count and the branch of PR 202. They carry no register number.

| ID | Decision |
| --- | --- |
| D372 | A drive passes the class rule on a USB, SD, or MMC bus alone. A drive without the removable flag shows a "reports as a fixed disk" note in the confirm dialog and the drive picker. This refines D188. |
| D373 | The Scope paragraph of issue 109 is the batch queue design source. |
| D374 | The queue governs Identify & Analyze, folder import, and Apply Safe Writes. Transcode to XDJ stays outside the queue. |
| D375 | The queue starts one worker thread per batch. Import keeps `ImportWorker`. Analyze and writes each gain a worker. |
| D376 | The queue lives in memory only. Waiting batches vanish at exit. No schema change. |
| D377 | The queue view is a dock panel at the bottom of the main window. |
| D378 | Move Up and Move Down buttons plus drag and drop reorder waiting batches. The running batch never moves. |
| D379 | The dock shows progress for every batch type. The modal import progress dialog goes away. This replaces D239. The D244 stuck-file prompt stays. |
| D380 | A finished batch stays in the dock with counts and a status. View Result opens its report. Import reuses the D240 report dialog. No report opens automatically. Clear Finished empties the list. |
| D381 | Cancel removes a waiting batch. Cancel on a running import keeps D238. Cancel on a running Analyze or write batch finishes the current file, stops, and keeps finished files. |
| D382 | Settings & Providers gains "Stop a batch at its first failed file", off by default. |
| D383 | A new `WriteService` method continues past a failed write. `apply_batch` keeps its contract. |
| D384 | The queued Analyze path treats any exception type as a per-file failure. `process_files` keeps its contract. |
| D385 | A queued write batch applies the previewed plans. The per-file preflight still runs. |
| D386 | Close during a running or waiting batch offers Keep Working, or Cancel and Exit. This replaces D241. |
| D387 | While any batch runs or waits, transcode, journal restore, data deletion, review edits, and Bulk Approve stay disabled. Browsing, playback, filtering, playlist export, and queue controls stay available. |

## D390 to D392: stuck-file prompt for queued batches (2026-11-13)

These come from the owner choices in PR 213. D388 and D389 stay unused.

| ID | Decision |
| --- | --- |
| D390 | A queued Analyze batch raises the D244 Quit Now or Keep Waiting prompt after 5 minutes on one file. |
| D391 | A queued write batch raises the prompt after 2 minutes on one file. The prompt states that files written so far stay written and that Recover Interrupted Writes offers the interrupted file at the next launch. |
| D392 | One shared stuck-file watcher serves imports, Analyze batches, and write batches. Imports keep the 2-minute limit. |

## D393: logo as app icon and favicon (2026-11-13)

This comes from the owner choice of a separate favicon file and packaged icons.

| ID | Decision |
| --- | --- |
| D393 | The README logo is the window icon, the Windows exe icon, the macOS app icon, the AppImage icon, the Windows installer and uninstaller icon, and the website favicon. Pillow 13.0.0 joins the dev dependencies for the PyInstaller icon conversion and `packaging/make_icon.py`. The converter refuses any other Pillow release. This replaces D287. |

## D394 to D401: user stories from another DJ tool (2026-11-14)

The owner compared the roadmap with `jydiw/crater`, a GPL-3.0 tool by an
intended user. Its features count as user stories only. No code from it
enters this repository.

| ID | Decision |
| --- | --- |
| D394 | Research comes before new metadata sources. Issue 222 surveys Deezer, iTunes Search, MusicBrainz genres, and Cover Art Archive, and proposes a per-field source priority with per-value provenance. The owner then picks the adapters. |
| D395 | A Settings list and a per-track lock both protect a field. A protected field with a value gets no proposal. A manual edit still changes it (issue 223). |
| D396 | A setting picks fingerprint first, name first, or both as the identification order. Fingerprint first stays the default (issue 224). |
| D397 | A Possible Duplicates view groups files by matching fingerprint or shared MusicBrainz recording ID. It only flags, and never changes a file (issue 225). |
| D398 | Check Library reports missing, changed, and unreadable files. Relink finds a moved file by hash. Row removal for missing files takes a database backup and a confirmation first, and never deletes audio (issue 226). |
| D399 | Watched folders, off by default, queue an import and then Identify & Analyze for new audio files while the app runs. Proposals still wait for review (issue 227). |
| D400 | Number-key hotkeys set Energy during review and playback. A set-position label from an owner-approved list joins each track (issue 228). |
| D401 | A Settings confidence threshold preselects proposals in review. Nothing writes before Apply. No threshold is set by default (issue 229). |

## D402 to D406: source research decisions (2026-11-15)

Issue 222 surveyed metadata sources under D394. The owner picked the
adapters after the sample runs on the research branch.

| ID | Decision |
| --- | --- |
| D402 | The MusicBrainz adapter takes CC0 core data only. That covers ISRC lookup, release dates, and release-group IDs. Genre associations stay out under CC BY-NC-SA 3.0 (issue 222). |
| D403 | Cover Art Archive supplies artwork by release MBID. Release-group art fills a release without art (issue 222). |
| D404 | iTunes Search supplies a coarse genre and release-date fallback. iTunes artwork stays out under Apple's promotional-use terms (issue 222). |
| D405 | Deezer leaves the roadmap. BPM stays local analysis only (issue 222). |
| D406 | SOURCE-R ends without a tag-based ISRC test. The research branch stays unmerged under D227 (issue 222). |

## D407: playback holds across a selection change (2026-11-17)

Issue 249 asked the owner for three choices. The owner answered on 2026-11-17.
This replaces D246.

| ID | Decision |
| --- | --- |
| D407 | A library selection never touches the player. The player keeps its track, its position, and its play state until an explicit load. Four paths load and play the selected file. A `Play Selected` button in the detail panel header. `Ctrl+Enter` on the library table. A `Play` item in the library row context menu, which selects the row under the pointer first. A double-click on a library row. The player `Play` button loads the selection when the selection differs from the loaded track. A library row dragged onto the waveform loads that track paused at the start. A drop while a track plays asks first, and the warning names the playing track and the dropped track. `Cancel` keeps the playing track and its position. The player shows a `Loaded:` line with the file name it holds. The waveform shows the loaded track only. |

## D408: USB update matching (2026-11-23)

Issue 309 absorbed issue 160 on 2026-11-23. Issue 160 cited D135 for
matching, and issue 309 cited D148. The owner chose the rule Update uses and
asked for this entry ahead of the pending batch. This entry refines how D135
and D148 apply to Update.

| ID | Decision |
| --- | --- |
| D408 | Update matches a track by verified stable ID, then by exact normalized path (D135). Relative path, title, and artist (D148) only propose a match. The DJ confirms each proposed match. Ambiguous and proposed matches go to the DJ (D134). D148 stays the identity the manifest records (issue 309). |

## Library search (issue 262)

| ID | Decision |
| --- | --- |
| D409 | Library search combines ordinary track text with natural-language filters. |
| D410 | Saved searches appear as smart playlists. Each read evaluates current library metadata. |

## D411 to D414: DSP research decisions (2026-11-29)

Issue 263 surveyed the AudioKit DSP packages, `jhartquist/resonators`, and
four resamplers. The decision record on that issue holds these selections.
None adds a dependency.

| ID | Decision |
| --- | --- |
| D411 | `scipy.signal.resample_poly` stays the resampler for FMT-2, FMT-7, and STEM-R. Its Kaiser window `beta` moves to a value from 10.0 to 12.0 for 100 to 120 dB of stopband rejection across rational DJ sample-rate pairs. `samplerate`, `soxr`, and `ionite34/nwave` stay out (issue 263). |
| D412 | WAVE-7 keeps the fourth-order Butterworth SOS three-band envelope peaks. Key and beat-grid work (KEY-1, MODEL-R, GRID-1, GRID-5) uses a NumPy and SciPy hopped `rfft` STFT or a multi-rate CQT. `jhartquist/resonators` stays out (issue 263). |
| D413 | Each INFRA-2 `ProcessPoolExecutor` worker runs single-threaded. No code splits one file into chunks across threads. FMT-2 batch transcodes run in parallel per file only (issue 263). |
| D414 | NumPy and SciPy reimplementations from published equations supply RBJ biquad and LR4 SOS filters, 2 to 5 ms equal-power loop crossfades (LOOP-1), and ITU-R BS.1770-4 LUFS with 4x polyphase dBTP metering (LOUD-R). `python-stretch` 0.3.1 (D337) stays for PITCH-1. D208 and D274 bar the unlicensed `Yin.c` of `ashokfernandez/Yin-Pitch-Tracking` and the Csound and Faust code in `PaulBatchelor/Soundpipe` (issue 263). |

## D415 to D426: stem research decisions (2026-12-04)

STEM-R (issue 261) reported in one findings comment. The choices came on
2026-12-04, one question at a time. Two decision records in the issue hold the
comparison and the corrections.

| ID | Decision |
| --- | --- |
| D415 | D208 reads the license the weights publisher states for a weights file. Training data terms alone do not fail a weights file. The D424 license-file check against the publisher's record stays a precondition for shipping a weights file. This refines D208 (issue 261). |
| D416 | STEM-1 (issue 164) takes the Open-Unmix `umxhq` weights. Zenodo record 3370489 states "MIT License" for the weights (issue 261). |
| D417 | `umxhq` gets an ONNX export and runs on the `onnxruntime` 1.32.0 that GRID-4 (issue 120) introduces. No PyTorch enters the bundle. Separation runs on CPU only, without `onnxruntime-directml` and without `onnxruntime-gpu` (issue 261). |
| D418 | STEM-1 scope covers `.stem.mp4` import and tagging plus `umxhq` separation for in-app preview and practice. The app writes no stem files (issue 261). |
| D419 | Each OS bundle carries the model as a pinned file. The app verifies it by SHA-256 against a digest shipped in the app. This follows the GRID-4 model file rule (issue 261). |
| D420 | A bass fix moves content below a crossover from Other to Bass with a fourth-order Linkwitz-Riley crossover in `scipy.signal`, written fresh per DSP-R (issue 263). The stem sum stays unchanged. The default crossover is 80 Hz. Settings turn the fix on or off and set the frequency (issue 261). |
| D421 | Separation runs on demand when stem preview opens, in the INFRA-2 (issue 110) background pool (issue 261). |
| D422 | A size-capped cache holds the stems of recent tracks. The default cap is 2 GB, adjustable in Settings. The oldest tracks leave first. The existing storage cleanup clears the cache (issue 261). |
| D423 | Stem preview gives Drums, Bass, Other, and Vox each a mute, a solo, and a volume fader (issue 261). |
| D424 | The D227 checks for `umxhq` join the GRID-4 pin research step. The checks cover the license file inside Zenodo record 3370489, the weights file SHA-256 digest, the ONNX export error against the PyTorch reference, the model file size against the D354 limits, CPU time per track on each OS, and stem file sizes for the D422 default. Each downloaded tool and the model file need a Rule 9 sign-off at the act. This entry authorizes no download (issue 261). |
| D425 | The container writer, the stem codec, and loudness normalization of stems leave this stage. All three return only with stem export. The sources that failed in the STEM-R session stay unread until then (issue 261). |
| D426 | STEM-1 moves to right after GRID-4 merges. This replaces the last position in D217. The rest of D217 stays (issue 261). |

## D427 to D438: Serato research decisions (2026-12-04)

SERATO-R (issue 172) ran two rounds. Owner choices came on 2026-11-14,
2026-11-15, and 2026-12-04. The issue comments hold the evidence. These
entries replace the 2026-11-14 backlog choice and the 2026-11-14 CI
reader choice.

| ID | Decision |
| --- | --- |
| D427 | Serato returns to the MVP under the bidirectional rule of EXPORT-7 (issue 259). This replaces the 2026-11-14 backlog choice (issue 172). |
| D428 | The first IMPORT-4 and EXPORT-4 plan covers 3.x `database V2`, crates, and Serato tags in ID3, FLAC, MP4, and Ogg files. Later work covers the 4.x SQLite library and 5.0 Lucid Beatgrids. 5.0 Cue Loop storage stays open until the D436 study (issue 172). |
| D429 | D208 governs Serato work. It allows MPL-2.0. It excludes CC BY-SA 4.0, including the docs and data in `Holzhaus/serato-tags`. It excludes `mutagen` (GPL-2.0) (issue 172). |
| D430 | Serato format facts come only from approved sources. `bvandrc/serato-tools` and `SpinTools/seratoparser` (MIT) cover `database V2` and crates. The `scripts/` directory of `Holzhaus/serato-tags` (MIT) covers tag payload layouts. `seratolib.py` in `SM4RTENHEIMER/rb2serato` (MIT) covers crates and `neworder.pref`. Project-owned synthetic fixtures complete the set. A port keeps each MIT notice (issue 172). |
| D431 | `Holzhaus/triseratops` stays out of Serato work until a review after an MPL-2.0 crates.io release. `seratotags.py` in `SM4RTENHEIMER/rb2serato` stays out. `scanmydata/Dj-Library-migration-tool` stays out. Mixxx code stays out (issue 172). |
| D432 | `BytePhoenixCoding/serato2rekordbox` has no license file. Nobody working on this repository reads, copies, or adapts its code. Its README feature list serves only as a checklist for IMPORT-4 and the rekordbox export. No check enforces this entry (issue 172). |
| D433 | Serato tag container reads and writes reuse the in-house adapters under `src/infiniteprep/adapters/metadata_io/`. Those adapters use the standard library only. Serato work extends those adapters for Serato GEOB frames and `com.serato.dj` freeform atoms. No new dependency joins the project (issue 172). |
| D434 | The Serato exporter writes identical cues to `Serato Markers_` and `Serato Markers2` (issue 172). |
| D435 | D126 for Serato tags uses a second test-only decoder. A separate session writes it from the D430 tag sources without access to the exporter code. CI runs every Serato export through it. This replaces the 2026-11-14 CI reader choice (issue 172). |
| D436 | A paid Serato DJ Pro license or subscription checks Serato output by hand on a local machine. Files that Serato writes stay out of the repository. CI fixtures stay synthetic. The paid license is an owner choice. This entry grants no purchase or install authorization (issue 172). |
| D437 | `CurePortal/Cueit` (MIT) serves only as a local byte comparison against the Serato encoder output. It is no format source. A run needs a Rule 9 sign-off (issue 172). |
| D438 | SERATO-R ends with three choice comments in issue 172. The research pushed no branch under D227 (issue 172). |

## D439 to D464: owner choices of 2026-11-15

The task index (issue 182) listed these choices as pending register entries.
The KEY-1, IMPORT-7, LIST-1, and LIST-1b cards (issues 125, 260, 139, and 272)
carry several of these choices. Each choice appears once with every issue it affects.

| ID | Decision |
| --- | --- |
| D439 | Every supported format works in both directions and converts to any other supported format. EXPORT-7 (issue 259) carries this rule. IMPORT-7 adds an M3U and M3U8 importer under it (issues 182 and 260). |
| D440 | No choice from the 2026-11-14 research threads stays fixed. A better source may replace, change, adapt, or improve each choice (issue 182). |
| D441 | Downloading audio from streaming or video sites stays out of scope. That covers `yt-dlp` and TIDAL rips. InfinitePrep prepares files the DJ already owns (issue 182). |
| D442 | VirtualDJ library support stays out for now (issue 182). |
| D443 | Playlists and crates live in a tree of named folders. This replaces the flat-only rule of the 2026-11-06 handoff. Folders nest to a bounded depth. PR 271 sets the limit at eight levels. Moving or renaming a folder keeps its playlists and the playlist order. The design follows `ivanz/TraktorPlaylistExporter` (MIT). Its code stays out (issues 139 and 272). |
| D444 | Importers keep the source folder tree for Traktor, rekordbox, Serato, and Mixxx. IMPORT-7 imports a chosen folder of playlist files as a folder tree. EXPORT-7 carries folders across formats and reports each target without folder support (issues 139, 259, and 260). |
| D445 | A batch export writes one folder, or the whole tree, as folders of `.m3u8` files that mirror the tree. The export sanitizes folder and file names for every OS. Every output path stays inside the chosen destination (issues 139 and 272). |
| D446 | A one-click action orders a playlist. The default order is key from Camelot 1A to 12B, then ascending BPM. BPM then key is the second choice. Energy ordering (D338) joins once the Energy field exists. One undo restores the previous order. Ordering leaves crates unchanged. Tracks with no key or BPM go last in the prior relative order. The design follows the `rbsort` command of `M-Igashi/baken` (MIT). No code from it enters this repository. The order choices go to the project owner before the order UI work starts (issues 139 and 272). |
| D447 | IMPORT-1 (issue 143) holds a shared step that finds installed libraries and per-library path prefix mappings. Every importer, every exporter, and EXPORT-7 use the step and the mappings. Nothing opens before the DJ picks a library. Mapped paths stay inside chosen roots (issue 182). |
| D448 | PLAY-R (issue 265) compares Qt Multimedia with a `sounddevice` engine. WAVE-6, PREV-1, LOOP-1, and PITCH-1 change no playback backend before PLAY-R reports (issue 182). |
| D449 | EXPORT-7 applies the per-format timing offsets that DELAY-R (issue 253) confirms. The first is the 26 ms Traktor and rekordbox MP3 grid offset (issues 182 and 259). |
| D450 | The app loads only pinned model files. A SHA-256 check against a digest shipped in the app runs before parsing. No model file loads from an arbitrary path or URL. GRID-4 (issue 120), MODEL-R (issue 174), and STEM-R (issue 261) follow this rule. D419 applies it to the stem model (issue 182). |
| D451 | MODEL-R adds audio similarity embeddings for a possible similar tracks feature and an ENERGY-2 (issue 135) signal. No feature issue opens until MODEL-R reports (issue 182). |
| D452 | `GiantSteps/giantsteps-key-dataset` is the EDM key benchmark for MODEL-R and KEY-1. It is the acceptance benchmark for both KEY-1 DSP modes once MODEL-R confirms its annotation terms. The audio stays out of this repository. It downloads only inside a CI research run (D227). KEY-1 reports the MIREX weighted score and accuracy of each mode beside the MODEL-R candidates. Unit tests keep the shared generated fixtures of INFRA-12 (issue 178) (issues 125, 174, and 182). |
| D453 | GRID-R (issue 173) reopens to assess GiantSteps tempo beside option 2. MODEL-R gains a tempo octave check task for GRID-1 (issue 117) with DeepRhythm as a candidate. MODEL-R records KeyMyna as an ideas-only reference. Benchmark terms need confirmation before any use (issue 182). |
| D454 | KEY-1 measures `izag8216/key-detect` (MIT) on GiantSteps key as a candidate for the windowed mode, beside the current DSP mode. The candidate uses harmonic and percussive separation, CQT chroma, and Pearson correlation against the 24 Krumhansl-Kessler profiles, with a confidence and alternatives. A port keeps the MIT notice. A port starts with a read of its `THIRD_PARTY_LICENSES` file (issues 125 and 182). |
| D455 | KEY-1 estimates the tuning offset of each track from A440 and shows it with the key. KEY-3 (issue 127) and PREV-1 (issue 100) receive the offset. `4esv/pianito` (MIT) is a reference for YIN pitch tracking with an octave check (issues 125 and 182). |
| D456 | The KEY-1 benchmark run compares binary, Krumhansl-Schmuckler, and harmonic templates with STFT, CQT, and CENS chroma. It reports the combination the DSP modes use. `WWW0828/MIR-HW1` has no license. It supplies ideas only, and no code from it enters this repository (issues 125 and 182). |
| D457 | GRID-3 (issue 119) stores meter. GRID-10 (issue 268) detects it (issue 182). |
| D458 | FMT-3, FMT-5, and FMT-6 port the `Borewit/music-metadata` M4A, Ogg, and ADTS writers to Python with a `NOTICE` credit. FMT-4 extends the M4A port for stems with its own stem fixture test (issues 104 to 107 and 182). |
| D459 | TAG-1 (issue 128) ports only the `beetbox/mediafile` key and BPM tables. `mutagen` stays out. TAG-4 (issue 131) and INFRA-11 (issue 177) adopt the audio-unchanged tests, atomic replace, backup, and dry run. Fixtures stay generated. TagLib stays ideas only (issue 182). |
| D460 | INFRA-22 (issue 269) normalizes genres with the ported `whatlastgenre` whitelist, aliases, and scoring. INFRA-23 (issue 270) proposes tags from file and folder names. Picard, puddletag, and kid3 ideas go into INFRA-4, INFRA-14, INFRA-15, INFRA-18, INFRA-20, TAG-3, and TAG-5 (issue 182). |
| D461 | WAVE-7 (issue 250) draws one min and max column per pixel, written fresh after `andrewrk/waveform`. WAVE-6 (issue 246) and DELAY-R check header duration against a full decode. INFRA-7 (issue 115) adds V2 and V8 presets. FMT-2, FMT-7, INFRA-2, and LOUD-R take ideas from whatmp3 (issue 182). |
| D462 | REL-10 (issue 267) brings `NOTICE` in line with every shipped package and adds a drift check. REL-9 (issue 266) moves to the backlog. FOSSA leaves the workflow (issue 182). |
| D463 | LOUD-R (issue 252) researches first. It compares in-place gain, a separate normalized copy, tags only, and ReplayGain tags written on output (issue 182). |
| D464 | The GCC runtime that numpy bundles (GPL-3.0-or-later WITH GCC-exception-3.1) and libquadmath (LGPL-2.1-or-later) comply under D208. `NOTICE` lines 28 to 32 and the D311 source offer cover both. Both stay outside D274. The GRID-2 planning item closes (issues 118 and 182). |

## D465 to D477: owner choices of 2026-11-17

The USB-6 answers (issue 158) settle four brief questions from the open
questions table. Those rows leave the table.

| ID | Decision |
| --- | --- |
| D465 | Brief D2: the USB database writer ports baken with a `NOTICE` credit (option 2) (issues 158 and 182). |
| D466 | Brief D5: each device gets a verified feature set (option 4) (issues 158 and 182). |
| D467 | Brief D8: Create comes first. Update follows in USB-8 (issue 309) (option 1) (issues 158 and 182). |
| D468 | Brief D10: CI uses synthetic fixtures. Real-export checks run locally only (option 3) (issues 158 and 182). |
| D469 | Per-model device profiles select the output, plus a "write both formats" option. This sits beside D365 (issues 158 and 182). |
| D470 | The GPL-3.0 Kaitai compiler runs in CI only, under D208 (issues 158 and 182). |
| D471 | OneLibrary writer work may start. The USB-7f agent proposes the Brief D9 write strategy (D369) (issues 158 and 182). |
| D472 | USB-7 (issue 159) splits into USB-7b (issue 303) for the model, profiles, and threat model, USB-7c (issue 304) for ANLZ and artwork, USB-7d (issue 305) for DeviceSQL, USB-7e (issue 306) for OneLibrary, USB-7f (issue 307) for assembly and safe write, USB-7g (issue 308) for CI readers, and USB-8 (issue 309) for Update. Issues 158 and 159 close (issue 182). |
| D473 | The GRID-4 pin research step and planning run now. GRID-4 code waits for GRID-3 (issue 119) and INFRA-2 (issue 110) (issues 120 and 182). |
| D474 | NML-R (issue 170) waits for a second round on the eight added candidates and the candidate fixture sources before a route choice. IMPORT-3 (issue 145) and EXPORT-3 (issue 150) wait on it (issue 182). |
| D475 | INFRA-16 (issue 226) stores an audio-only digest and a modified time per file. It runs a quick launch check plus Check Library. It separates outside tag edits from audio damage. FMT-3 to FMT-6 (issues 104 to 107) each add the format it covers to the audio payload check (issue 182). |
| D476 | INFRA-11 adds a transcode output audio check. It covers decode, channels, rate, duration, clipping, peak and RMS, and tag read-back. FMT-2 (issue 103), FMT-7 (issue 108), and INFRA-7 use it (issue 182). |
| D477 | IMPORT-5 (issue 147) builds shared stick readers that USB-7d, USB-7e, and USB-8 reuse. It ports the baken and pyrekordbox readers with a `NOTICE` credit. It reads both formats on one stick and puts disagreements in review. It uses an in-house synthetic fixture builder. It copies OneLibrary and its WAL files off the stick before reading (issue 182). |

## D478 to D483: owner choices of 2026-11-19

| ID | Decision |
| --- | --- |
| D478 | IMPORT-8 (issue 334) reads the rekordbox desktop `master.db` from a private copy, read-only. No `master.db` exporter exists. This is a recorded exception to D439. No documented safe way exists to write into a library that rekordbox keeps open. Data reaches rekordbox through EXPORT-2 (issue 149) (issue 182). |
| D479 | IMPORT-7 and LIST-1b add PLS and XSPF import and export beside M3U and M3U8, with the same path mapping and folder handling. `Zeugma440/atldotnet` (MIT) is the reference. Fresh code implements both formats. Other playlist formats stay out (issues 182, 260, 272, and 418). |
| D480 | LIST-2 (issue 255) adds a CUE sheet as one more tracklist export, with start times from a recorded set. No CUE import and no virtual tracks (issue 182). |
| D481 | TAG-7 (issue 337) proves that WAV and AIFF chunks survive tag writes. It keeps LIST-INFO in place (issue 182). |
| D482 | WAVE-9 (issue 335) adds fake 24-bit, fake stereo, rip defect, scaled clipping, and MQA flags. INFRA-11 adds 4x true peak and lossless correlation to the transcode output check of D476 (issue 182). |
| D483 | The release job waits for approval through the `release` environment (PR 331). The environment exists since 2026-11-20 (issue 182). |

## D484 to D493: owner choices of 2026-11-20 to 2026-11-25

| ID | Decision |
| --- | --- |
| D484 | AI-R (issue 336) closes as not planned on 2026-11-20. No feature card follows (issue 182). |
| D485 | INFRA-14 (issue 224) ports the beets string distance, weighted penalties, recommendation levels, track pairing, and candidate merge with a `NOTICE` credit. `unidecode` stays out of every bundle. The INFRA-14 agent proposes the Levenshtein, accent folding, and pairing helpers before code. Any new package needs a Rule 9 sign-off. INFRA-18 (issue 229) builds its preselect on the ported levels. Owner, 2026-11-20 (issue 182). |
| D486 | INFRA-5 (issue 113) follows the Discogs Terms of Use last updated May 27, 2025. It adds the non-affiliation notice and "Data provided by Discogs." with a link next to each Discogs value. It handles rate headers and waits on 429. It refetches proposals older than six hours. Owner, 2026-11-21 (issue 182). |
| D487 | Tag writes of approved Discogs release fields rely on CC0. Discogs genre and style stay. No Discogs images. The CC0 monthly dumps go to DISCOGS-R (issue 343). DISCOGS-R measures a local index before any change to D219. Owner, 2026-11-21 (issue 182). |
| D488 | The rekordbox 7 screenshots are counterexamples only. PHRASE-1 (issue 140) carries the phrase band legibility rules. UI-6 (issue 342) carries the five-failure counterexample with its screenshot check. Owner, 2026-11-23 and 2026-11-24 (issue 182). |
| D489 | The waveform stays visible across the entire window width in a player deck that does not scroll. Owner, 2026-11-25 (issues 182 and 362). |
| D490 | Settings gains an Apply button that keeps the window open. Settings options show readable labels in place of stored values. Owner, 2026-11-25 (issues 182 and 362). |
| D491 | The Changes table edits in place in a Current tag column, with a one-click Use suggestion control. Owner, 2026-11-25 (issues 182 and 362). |
| D492 | The layout targets 2560 x 1440 and larger monitors first. The 960 x 600 minimum keeps working. Owner, 2026-11-25 (issues 182 and 362). |
| D493 | A silence finding offers a previewed trim. The trim writes a copy beside the original and leaves the original unchanged. Owner, 2026-11-25 (issues 182 and 363). |

## D494 to D496: LIST-1c playlist export choices (2026-12-17)

LIST-1c (issue 418) asked three questions before building the PLS and XSPF
export. The answers came in one comment.

| ID | Decision |
| --- | --- |
| D494 | PLS export uses UTF-8 always, the same as the M3U8 export (issue 418). |
| D495 | The pane offers one export entry per target, for a playlist, a folder, or the tree. The save dialog file-type list picks M3U8, PLS, or XSPF and remembers the last choice (issue 418). |
| D496 | One export run writes one format. A second format needs a second run (issue 418). |

## D497 to D499: WAVE-7 overview choices (2026-12-23)

WAVE-7 (issue 250) asked three questions before drawing the per-pixel
overview.

| ID | Decision |
| --- | --- |
| D497 | The played part of the overview keeps its full colors. Only the thin red playhead shows the position (issue 250). |
| D498 | The overview draws one thin line per minute of track time now. Phrase markers join the minute lines once the GRID stage (issue 72) and the PHRASE stage (issue 79) supply beat grids (issue 250). |
| D499 | Zoom adopts the blended band colors of the overview, with one color per column (issue 250). |

## D500: WAVE-7 band lightness (2026-12-24)

The review of pull request 422 found Mid and High almost equal in lightness.
`tests/unit/test_waveform_color_vision.py` checks the steps with simulated
protanopia and deuteranopia.

| ID | Decision |
| --- | --- |
| D500 | The band colors rise in lightness from Low to Mid to High. The lightness steps keep the bands apart with red-green color blindness (issue 250). |

## D501: WAVE-7 waveform palette (2026-12-24)

Okabe-Ito sky blue, orange, and yellow marked the bands before issue 250. That
palette keeps its hues apart with red-green color blindness. The reference in
issue 250 shades from red through orange and yellow to green.

| ID | Decision |
| --- | --- |
| D501 | Red, orange, and pale green replace the Okabe-Ito colors in the overview, Zoom, and the legend. Red-green color blindness removes most of the hue cue. Lightness then separates the bands (D500) and their blends (issue 250). |

`tests/unit/test_waveform_blend_color_vision.py` checks the blends with
simulated protanopia and deuteranopia. No person with color blindness has
checked the colors.

## D502: WAVE-7 treble gain (2026-12-24)

Treble peaks sit well below bass peaks in finished music. Without a gain, few
columns reach the green end of the blend.

| ID | Decision |
| --- | --- |
| D502 | The column color counts treble at 1.6 times its measured peak. The color shows a weighted band balance. Equal bass and treble peaks land 62 percent of the way from Low to High. The gain changes no column height (issue 250). |

## D503 to D512: contradictory state fixes (2026-12-28)

An audit of `src/infiniteprep/` found checks and states that contradicted each
other. The decisions below settle the behavior.

| ID | Decision |
| --- | --- |
| D503 | The `MP3_320_CBR` preset writes a real 320 kbps MP3. |
| D504 | The status sort places No match, Conflicting matches, Needs review, and Approved after the earlier statuses. |
| D505 | The write preview warns about ID3v2.4 frames that an ID3v2.3 write leaves out. |
| D506 | Remove in the collection pane removes only the selected rows. Other copies of a repeated track stay. |
| D507 | Crates and saved-search playlists offer no track moves. |
| D508 | Mark as finished keeps Restore in History while the backup exists. History names a missing backup and turns Restore off. |
| D509 | A new analysis keeps the review status of a file with approved values. |
| D510 | An edit that changes a value on a saved file returns the file to ready to save or partly approved. |
| D511 | A search or filter that hides the selected file clears the highlight. The detail panel keeps the file and its unsaved edits. The highlight returns with the file. |
| D512 | The macOS `diskutil` keys stay unchanged until a check on a Mac confirms them. |

## Open questions

| Source | Question |
| --- | --- |
| D431 | Whether the triseratops exclusion covers `chrisle/serato-connect` and `chrisle/serato-connect-rs`. |
| D428 | The study of Serato 4.x SQLite storage and 5.0 Lucid Beatgrid and Cue Loop storage with the D436 install. |
| D425 | The NI specification and its terms, the AAC encoder and patent terms, and the Traktor and hardware codec support. All three wait until stem export returns to scope. |
| D206 | The Traktor NML CI reader route. Research first (D343). |