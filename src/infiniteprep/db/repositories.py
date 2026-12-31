"""SQLite repository layer for all InfinitePrep domain entities."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from infiniteprep.db.collections import CollectionRepository
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.edits import EditRepository
from infiniteprep.db.export_mappings import ExportMappingRepository
from infiniteprep.domain.cue_colors import read_cue_color
from infiniteprep.domain.enums import (
    ApprovalOrigin,
    AudioFormat,
    BeatGridSource,
    BeatGridState,
    CueKind,
    CueSource,
    CueState,
    EntityType,
    GroupingBasis,
    KeyMode,
    OperationStatus,
    PitchClass,
    ProposalReviewStatus,
    ReviewStatus,
    SourceType,
    TaskStatus,
)
from infiniteprep.domain.models import (
    AnalysisResult,
    ApprovedField,
    BeatGrid,
    BeatMarker,
    CandidateMatch,
    ChangeRecord,
    CuePoint,
    CueSet,
    FieldProposal,
    FileAsset,
    ImportedLibrary,
    LibraryPathMapping,
    ReleaseDetails,
    SourceGroup,
    utc_now_iso,
)

logger = logging.getLogger(__name__)

# A provider response stays valid for one day unless the caller names another lifetime.
DEFAULT_CACHE_TTL_SEC: Final[int] = 86400


def _format_utc_instant(moment: datetime) -> str:
    """Return the stored text form of an instant, which matches utc_now_iso().

    SQLite compares these columns as text. One fixed-width UTC form keeps that order correct.
    """
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _normalize_instant_text(instant_text: str, field_name: str) -> str:
    """Convert caller ISO-8601 text with any UTC offset into the stored text form."""
    parsed = datetime.fromisoformat(instant_text)
    if parsed.utcoffset() is None:
        raise ValueError(
            f"{field_name} must include a UTC offset. Pass a value such as "
            "2026-01-01T00:00:00+00:00."
        )
    return _format_utc_instant(parsed)


class BatchIntegrityError(RuntimeError):
    """A failed item could not roll back to its savepoint, so the whole batch must roll back."""


class RepositoryBatch:
    """An open batch transaction. Each savepoint scope succeeds or rolls back on its own."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        """Wrap the connection that holds the batch transaction."""
        self._conn = conn
        self._savepoint_count = 0

    @contextmanager
    def savepoint(self) -> Iterator[str]:
        """Keep the writes inside the scope, or roll back to the scope start on an error.

        Yields the savepoint name. Each scope gets its own name, so no other savepoint can
        collide with it. A savepoint that cannot roll back raises BatchIntegrityError, so
        no partial item survives into the batch commit.
        """
        self._savepoint_count += 1
        # The name comes only from this counter, never from outside input.
        name = f"batch_item_{self._savepoint_count}"
        self._conn.execute(f"SAVEPOINT {name}")
        try:
            yield name
        except Exception as item_error:
            self._undo_savepoint(name, item_error)
            raise
        self._conn.execute(f"RELEASE {name}")

    def _undo_savepoint(self, name: str, item_error: Exception) -> None:
        """Roll back to the named savepoint and release it, or raise BatchIntegrityError."""
        try:
            self._conn.execute(f"ROLLBACK TO {name}")
            self._conn.execute(f"RELEASE {name}")
        except sqlite3.Error as rollback_error:
            raise BatchIntegrityError(
                "An item failed and could not roll back on its own "
                f"({type(item_error).__name__}: {item_error}). The whole batch rolls back."
            ) from rollback_error


class Repository:
    """Data access layer wrapping SQLite queries and domain object mapping."""

    def __init__(
        self,
        database: DatabaseManager,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Initialize Repository with a DatabaseManager and an optional timezone-aware clock.

        Without a clock the repository reads the system clock at each call.
        """
        self.db = database
        self._clock = clock
        # Each thread has its own connection, so batch state is per thread too.
        self._batch_state = threading.local()
        self.collections = CollectionRepository(self)
        self.edits = EditRepository(self)
        self.export_mappings = ExportMappingRepository(self)

    def _now(self) -> datetime:
        """Return the current instant from the injected clock or the system clock."""
        if self._clock is None:
            return datetime.now(UTC)
        moment = self._clock()
        if moment.utcoffset() is None:
            raise ValueError("The repository clock must return a timezone-aware datetime.")
        return moment

    def _now_text(self) -> str:
        """Return the current instant in the stored fixed-width UTC text form."""
        if self._clock is None:
            return utc_now_iso()
        return _format_utc_instant(self._now())

    def _stamp(self, supplied: str, field_name: str) -> str:
        """Return supplied in the stored form, or the current instant when supplied is empty."""
        if supplied:
            return _normalize_instant_text(supplied, field_name)
        return self._now_text()

    @contextmanager
    def batch(self, *, immediate: bool = False) -> Iterator[RepositoryBatch]:
        """Hold every write on this thread in one transaction until the block ends.

        A clean exit commits. Any exception rolls the whole batch back and propagates.
        Use immediate when writes depend on data read earlier in the same transaction.
        """
        if getattr(self._batch_state, "active", False):
            raise RuntimeError(
                "A repository batch is already open on this thread; finish it before "
                "opening another."
            )
        conn = self.db.connect()
        # Every write outside a batch commits at once, so an open transaction here means
        # uncommitted work from elsewhere. The batch refuses to absorb or discard it.
        if conn.in_transaction:
            raise RuntimeError(
                "This thread's connection has an uncommitted transaction; commit or roll "
                "it back before opening a batch."
            )
        conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        self._batch_state.active = True
        try:
            yield RepositoryBatch(conn)
            conn.commit()
        except BaseException:
            self._rollback_batch(conn)
            raise
        finally:
            self._batch_state.active = False

    @staticmethod
    def _rollback_batch(conn: sqlite3.Connection) -> None:
        """Roll back an open batch. A failed rollback logs and leaves the original error."""
        try:
            conn.rollback()
        except sqlite3.Error as exc:
            # SQLite discards an uncommitted transaction when its connection closes.
            logger.warning(
                "Batch rollback failed (%s); the uncommitted batch ends when the "
                "connection closes.",
                exc,
            )

    def _commit(self, conn: sqlite3.Connection) -> None:
        """Commit a write at once, unless a batch on this thread owns the transaction."""
        if not getattr(self._batch_state, "active", False):
            conn.commit()

    # ------------------------------------------------------------------
    # Source Groups
    # ------------------------------------------------------------------
    def upsert_source_group(self, group: SourceGroup) -> SourceGroup:
        """Insert or update a SourceGroup row."""
        conn = self.db.connect()
        conn.execute(
            """
            INSERT INTO source_groups (
                id, user_label, grouping_basis, original_folder, source_type, notes
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                user_label = excluded.user_label,
                grouping_basis = excluded.grouping_basis,
                original_folder = excluded.original_folder,
                source_type = excluded.source_type,
                notes = excluded.notes
            """,
            (
                group.id,
                group.user_label,
                str(group.grouping_basis),
                group.original_folder,
                str(group.source_type),
                group.notes,
            ),
        )
        self._commit(conn)
        return group

    def get_source_group_by_folder(self, folder_path: str) -> SourceGroup | None:
        conn = self.db.connect()
        row = conn.execute(
            "SELECT * FROM source_groups WHERE original_folder = ? LIMIT 1",
            (folder_path,),
        ).fetchone()
        if not row:
            return None
        return self._row_to_source_group(row)

    def get_source_group(self, group_id: str) -> SourceGroup | None:
        conn = self.db.connect()
        row = conn.execute("SELECT * FROM source_groups WHERE id = ?", (group_id,)).fetchone()
        return self._row_to_source_group(row) if row else None

    def list_source_groups(self) -> list[SourceGroup]:
        conn = self.db.connect()
        rows = conn.execute("SELECT * FROM source_groups ORDER BY user_label").fetchall()
        return [self._row_to_source_group(row) for row in rows]

    # ------------------------------------------------------------------
    # File Assets
    # ------------------------------------------------------------------
    def upsert_file_asset(self, asset: FileAsset) -> FileAsset:
        asset.imported_at = self._stamp(asset.imported_at, "imported_at")
        conn = self.db.connect()
        conn.execute(
            """
            INSERT INTO file_assets (
                id, current_path, original_path, file_size, content_hash,
                format, duration, original_tags, import_batch_id, source_group_id,
                suspected_multitrack, task_status, review_status, error_message, imported_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                current_path = excluded.current_path,
                file_size = excluded.file_size,
                content_hash = excluded.content_hash,
                format = excluded.format,
                duration = excluded.duration,
                original_tags = excluded.original_tags,
                suspected_multitrack = excluded.suspected_multitrack,
                task_status = excluded.task_status,
                review_status = excluded.review_status,
                error_message = excluded.error_message
            """,
            (
                asset.id,
                asset.current_path,
                asset.original_path,
                asset.file_size,
                asset.content_hash,
                str(asset.format),
                asset.duration,
                json.dumps(asset.original_tags, ensure_ascii=False),
                asset.import_batch_id,
                asset.source_group_id,
                1 if asset.suspected_multitrack else 0,
                str(asset.task_status),
                str(asset.review_status),
                asset.error_message,
                asset.imported_at,
            ),
        )
        self._commit(conn)
        return asset

    def get_file_by_id(self, file_id: str) -> FileAsset | None:
        """Fetch a FileAsset by its primary key ID."""
        conn = self.db.connect()
        row = conn.execute("SELECT * FROM file_assets WHERE id = ?", (file_id,)).fetchone()
        return self._row_to_file_asset(row) if row else None

    def get_file_asset(self, file_id: str) -> FileAsset | None:
        """Alias for get_file_by_id."""
        return self.get_file_by_id(file_id)

    def get_file_by_path(self, current_path: str) -> FileAsset | None:
        conn = self.db.connect()
        row = conn.execute(
            "SELECT * FROM file_assets WHERE current_path = ?", (current_path,)
        ).fetchone()
        return self._row_to_file_asset(row) if row else None

    def find_files_by_hash(self, content_hash: str) -> list[FileAsset]:
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT * FROM file_assets WHERE content_hash = ?", (content_hash,)
        ).fetchall()
        return [self._row_to_file_asset(row) for row in rows]

    def list_files(self, source_group_id: str | None = None) -> list[FileAsset]:
        conn = self.db.connect()
        if source_group_id:
            rows = conn.execute(
                "SELECT * FROM file_assets WHERE source_group_id = ? ORDER BY current_path",
                (source_group_id,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM file_assets ORDER BY current_path").fetchall()
        return [self._row_to_file_asset(row) for row in rows]

    def update_file_status(
        self,
        file_id: str,
        task_status: TaskStatus | None = None,
        review_status: ReviewStatus | None = None,
        error_message: str | None = None,
        clear_error: bool = False,
    ) -> None:
        """Update the named status columns of one file in a single statement.

        A None argument keeps the stored value. clear_error removes the stored error
        message, because a None error_message already means "keep". One statement leaves
        no gap between a read and a write for another thread to change the row.
        """
        conn = self.db.connect()
        conn.execute(
            """
            UPDATE file_assets
            SET task_status = COALESCE(?, task_status),
                review_status = COALESCE(?, review_status),
                error_message = CASE WHEN ? THEN NULL ELSE COALESCE(?, error_message) END
            WHERE id = ?
            """,
            (
                str(task_status) if task_status is not None else None,
                str(review_status) if review_status is not None else None,
                1 if clear_error else 0,
                error_message,
                file_id,
            ),
        )
        self._commit(conn)

    # ------------------------------------------------------------------
    # Candidate Matches
    # ------------------------------------------------------------------
    def upsert_candidate_match(self, match: CandidateMatch) -> CandidateMatch:
        match.retrieved_at = self._stamp(match.retrieved_at, "retrieved_at")
        conn = self.db.connect()
        conn.execute(
            """
            INSERT INTO candidate_matches (
                id, file_id, provider, provider_entity_id, entity_type,
                artist, title, mix_name, remixer, duration,
                release_details, match_evidence, match_score, retrieved_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(file_id, provider, provider_entity_id, entity_type) DO UPDATE SET
                artist = excluded.artist,
                title = excluded.title,
                mix_name = excluded.mix_name,
                remixer = excluded.remixer,
                duration = excluded.duration,
                release_details = excluded.release_details,
                match_evidence = excluded.match_evidence,
                match_score = excluded.match_score,
                retrieved_at = excluded.retrieved_at
            """,
            (
                match.id,
                match.file_id,
                match.provider,
                match.provider_entity_id,
                str(match.entity_type),
                match.artist,
                match.title,
                match.mix_name,
                match.remixer,
                match.duration,
                json.dumps(match.release_details.to_dict(), ensure_ascii=False),
                json.dumps(match.match_evidence, ensure_ascii=False),
                match.match_score,
                match.retrieved_at,
            ),
        )
        self._commit(conn)
        return match

    def list_candidate_matches(
        self, file_id: str, entity_type: EntityType | None = None
    ) -> list[CandidateMatch]:
        conn = self.db.connect()
        if entity_type:
            rows = conn.execute(
                """
                SELECT * FROM candidate_matches
                WHERE file_id = ? AND entity_type = ?
                ORDER BY match_score DESC, retrieved_at DESC
                """,
                (file_id, str(entity_type)),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM candidate_matches
                WHERE file_id = ?
                ORDER BY match_score DESC, retrieved_at DESC
                """,
                (file_id,),
            ).fetchall()
        return [self._row_to_candidate_match(row) for row in rows]

    # ------------------------------------------------------------------
    # Field Proposals
    # ------------------------------------------------------------------
    def upsert_field_proposal(self, proposal: FieldProposal) -> FieldProposal:
        proposal.retrieved_at = self._stamp(proposal.retrieved_at, "retrieved_at")
        conn = self.db.connect()
        conn.execute(
            """
            INSERT INTO field_proposals (
                id, file_id, field_name, proposed_value, provider,
                provider_entity_id, evidence, provider_confidence,
                application_match_score, review_status, retrieved_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(
                file_id, field_name, proposed_value, provider, provider_entity_id
            ) DO UPDATE SET
                evidence = excluded.evidence,
                provider_confidence = excluded.provider_confidence,
                application_match_score = excluded.application_match_score,
                retrieved_at = excluded.retrieved_at
            """,
            (
                proposal.id,
                proposal.file_id,
                proposal.field_name,
                proposal.proposed_value,
                proposal.provider,
                proposal.provider_entity_id,
                json.dumps(proposal.evidence, ensure_ascii=False),
                proposal.provider_confidence,
                proposal.application_match_score,
                str(proposal.review_status),
                proposal.retrieved_at,
            ),
        )
        self._commit(conn)
        return proposal

    def list_field_proposals(
        self, file_id: str, field_name: str | None = None
    ) -> list[FieldProposal]:
        """List field proposals for a file, optionally filtered by field_name."""
        conn = self.db.connect()
        if field_name:
            rows = conn.execute(
                """
                SELECT * FROM field_proposals
                WHERE file_id = ? AND field_name = ?
                ORDER BY
                    COALESCE(application_match_score, provider_confidence, 0) DESC,
                    retrieved_at DESC
                """,
                (file_id, field_name),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM field_proposals
                WHERE file_id = ?
                ORDER BY field_name, COALESCE(application_match_score, provider_confidence, 0) DESC
                """,
                (file_id,),
            ).fetchall()
        return [self._row_to_field_proposal(row) for row in rows]

    def get_field_proposal_by_id(self, proposal_id: str) -> FieldProposal | None:
        """Fetch a single FieldProposal by its ID."""
        conn = self.db.connect()
        row = conn.execute("SELECT * FROM field_proposals WHERE id = ?", (proposal_id,)).fetchone()
        return self._row_to_field_proposal(row) if row else None

    def update_proposal_status(self, proposal_id: str, status: ProposalReviewStatus) -> None:
        conn = self.db.connect()
        conn.execute(
            "UPDATE field_proposals SET review_status = ? WHERE id = ?",
            (str(status), proposal_id),
        )
        self._commit(conn)

    # ------------------------------------------------------------------
    # Analysis Results
    # ------------------------------------------------------------------
    def upsert_analysis_result(self, result: AnalysisResult) -> AnalysisResult:
        result.analyzed_at = self._stamp(result.analyzed_at, "analyzed_at")
        conn = self.db.connect()
        conn.execute(
            """
            INSERT INTO analysis_results (
                id, file_id, analyzer_name, analyzer_version, configuration,
                bpm, key_tonic, key_mode, analysis_strength,
                beat_positions_optional, warnings, analyzed_at, stale
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(file_id, analyzer_name, analyzer_version) DO UPDATE SET
                configuration = excluded.configuration,
                bpm = excluded.bpm,
                key_tonic = excluded.key_tonic,
                key_mode = excluded.key_mode,
                analysis_strength = excluded.analysis_strength,
                beat_positions_optional = excluded.beat_positions_optional,
                warnings = excluded.warnings,
                analyzed_at = excluded.analyzed_at,
                stale = excluded.stale
            """,
            (
                result.id,
                result.file_id,
                result.analyzer_name,
                result.analyzer_version,
                json.dumps(result.configuration, ensure_ascii=False),
                result.bpm,
                str(result.key_tonic) if result.key_tonic else None,
                str(result.key_mode) if result.key_mode else None,
                result.analysis_strength,
                json.dumps(result.beat_positions_optional)
                if result.beat_positions_optional is not None
                else None,
                json.dumps(result.warnings, ensure_ascii=False),
                result.analyzed_at,
                1 if result.stale else 0,
            ),
        )
        self._mark_other_versions_stale(conn, result)
        self._commit(conn)
        return result

    @staticmethod
    def _mark_other_versions_stale(conn: sqlite3.Connection, result: AnalysisResult) -> None:
        """Flag the results of the same analyzer that carry another version.

        A version change writes a second row for the file. The older row stays for
        reference, and the stale flag keeps it out of the current values.
        """
        conn.execute(
            "UPDATE analysis_results SET stale = 1 "
            "WHERE file_id = ? AND analyzer_name = ? AND analyzer_version != ? AND stale = 0",
            (result.file_id, result.analyzer_name, result.analyzer_version),
        )

    def mark_analysis_results_stale(self, analyzer_name: str, current_version: str) -> int:
        """Flag the stored results of one analyzer whose version differs from the current one.

        The results of the current version stay current. A rollback to an earlier version
        clears the flag of that version again.

        Returns the number of rows that the flag changed.
        """
        conn = self.db.connect()
        conn.execute(
            "UPDATE analysis_results SET stale = 0 "
            "WHERE analyzer_name = ? AND analyzer_version = ? AND stale = 1",
            (analyzer_name, current_version),
        )
        cursor = conn.execute(
            "UPDATE analysis_results SET stale = 1 "
            "WHERE analyzer_name = ? AND analyzer_version != ? AND stale = 0",
            (analyzer_name, current_version),
        )
        changed = cursor.rowcount
        self._commit(conn)
        return changed

    def list_analysis_results(self, file_id: str) -> list[AnalysisResult]:
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT * FROM analysis_results WHERE file_id = ? ORDER BY analyzed_at DESC",
            (file_id,),
        ).fetchall()
        return [self._row_to_analysis_result(row) for row in rows]

    def list_current_analysis_results(self, file_id: str) -> list[AnalysisResult]:
        """Return the results of one file that the running analyzer version wrote."""
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT * FROM analysis_results WHERE file_id = ? AND stale = 0 "
            "ORDER BY analyzed_at DESC",
            (file_id,),
        ).fetchall()
        return [self._row_to_analysis_result(row) for row in rows]

    # ------------------------------------------------------------------
    # Beat Grids
    # ------------------------------------------------------------------
    def upsert_beat_grid(self, grid: BeatGrid) -> BeatGrid:
        """Store a grid in place of the one with the same file and state.

        Returns the grid as stored, with its write time. The other state keeps its grid.
        """
        stored = replace(grid, updated_at=self._now_text())
        beats = [[beat.position_seconds, int(beat.is_downbeat)] for beat in stored.beats]
        conn = self.db.connect()
        conn.execute(
            """
            INSERT INTO beat_grids (
                file_id, state, source, beats_per_bar, meter_confidence, confidence,
                unsure, analyzer_name, analyzer_version, updated_at, beats
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(file_id, state) DO UPDATE SET
                source = excluded.source,
                beats_per_bar = excluded.beats_per_bar,
                meter_confidence = excluded.meter_confidence,
                confidence = excluded.confidence,
                unsure = excluded.unsure,
                analyzer_name = excluded.analyzer_name,
                analyzer_version = excluded.analyzer_version,
                updated_at = excluded.updated_at,
                beats = excluded.beats
            """,
            (
                stored.file_id,
                str(stored.state),
                str(stored.source),
                stored.beats_per_bar,
                stored.meter_confidence,
                stored.confidence,
                1 if stored.unsure else 0,
                stored.analyzer_name,
                stored.analyzer_version,
                stored.updated_at,
                json.dumps(beats),
            ),
        )
        self._commit(conn)
        return stored

    def get_beat_grid(
        self, file_id: str, state: BeatGridState = BeatGridState.SAVED
    ) -> BeatGrid | None:
        """Return the saved grid of a file, or its draft, or None when absent."""
        conn = self.db.connect()
        row = conn.execute(
            "SELECT * FROM beat_grids WHERE file_id = ? AND state = ?", (file_id, str(state))
        ).fetchone()
        return self._row_to_beat_grid(row) if row else None

    def delete_beat_grid(self, file_id: str, state: BeatGridState) -> bool:
        """Remove one grid of a file. Returns whether a grid existed."""
        conn = self.db.connect()
        cursor = conn.execute(
            "DELETE FROM beat_grids WHERE file_id = ? AND state = ?", (file_id, str(state))
        )
        self._commit(conn)
        return cursor.rowcount > 0

    def unsure_grid_sources(self) -> dict[str, BeatGridSource]:
        """Return the source of each saved unsure grid, keyed by file ID, without its beats."""
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT file_id, source FROM beat_grids WHERE state = ? AND unsure = 1",
            (str(BeatGridState.SAVED),),
        ).fetchall()
        return {row["file_id"]: BeatGridSource(row["source"]) for row in rows}

    # ------------------------------------------------------------------
    # Cues
    # ------------------------------------------------------------------
    def get_cues(self, file_id: str) -> CueSet:
        """Return the saved cues and the candidates of a file. Both are empty when absent."""
        conn = self.db.connect()
        rows = conn.execute("SELECT * FROM cues WHERE file_id = ?", (file_id,)).fetchall()
        return self._rows_to_cue_set(rows)

    def _rows_to_cue_set(self, rows: Sequence[sqlite3.Row]) -> CueSet:
        """Split the cue rows of one file by state."""
        cues: dict[CueState, list[CuePoint]] = {state: [] for state in CueState}
        for row in rows:
            cues[CueState(row["state"])].append(self._row_to_cue(row))
        return CueSet(tuple(cues[CueState.SAVED]), tuple(cues[CueState.CANDIDATE]))

    def replace_cues(self, file_id: str, cues: CueSet) -> None:
        """Store a cue set in place of every cue of a file, in one transaction.

        This write adds no undo step. An editor goes through the edit lifecycle.
        """
        if getattr(self._batch_state, "active", False):
            # A caller can catch the error and commit its batch. The savepoint returns the
            # deleted rows first.
            with RepositoryBatch(self.db.connect()).savepoint():
                self._write_cues(file_id, cues)
            return
        with self.batch(immediate=True):
            self._write_cues(file_id, cues)

    def _write_cues(self, file_id: str, cues: CueSet) -> None:
        """Swap the cue rows of a file inside the caller's transaction."""
        rows = [
            (
                file_id,
                cue.id,
                str(state),
                cue.position_seconds,
                str(cue.kind),
                cue.slot,
                cue.name,
                None if cue.color is None else cue.color.rekordbox_id,
                str(cue.source),
            )
            for state, members in (
                (CueState.SAVED, cues.saved),
                (CueState.CANDIDATE, cues.candidates),
            )
            for cue in members
        ]
        conn = self.db.connect()
        conn.execute("DELETE FROM cues WHERE file_id = ?", (file_id,))
        conn.executemany(
            """
            INSERT INTO cues (
                file_id, id, state, position_seconds, kind, slot, name, color, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    # ------------------------------------------------------------------
    # Approved Fields & Locks
    # ------------------------------------------------------------------
    def upsert_approved_field(
        self, approved: ApprovedField, respect_existing_lock: bool = True
    ) -> ApprovedField:
        # Validation runs before the lock check. A locked row never hides an invalid input.
        approved_at = self._stamp(approved.approved_at, "approved_at")
        conn = self.db.connect()
        existing = self.get_approved_field(approved.file_id, approved.field_name)
        if existing and existing.locked and respect_existing_lock:
            return existing

        approved.approved_at = approved_at

        conn.execute(
            """
            INSERT INTO approved_fields (
                file_id, field_name, approved_value, approval_origin,
                approved_at, locked, provider_attribution
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(file_id, field_name) DO UPDATE SET
                approved_value = excluded.approved_value,
                approval_origin = excluded.approval_origin,
                approved_at = excluded.approved_at,
                locked = excluded.locked,
                provider_attribution = excluded.provider_attribution
            """,
            (
                approved.file_id,
                approved.field_name,
                approved.approved_value,
                str(approved.approval_origin),
                approved.approved_at,
                1 if approved.locked else 0,
                json.dumps(approved.provider_attribution, ensure_ascii=False),
            ),
        )
        self._commit(conn)
        return approved

    def get_approved_field(self, file_id: str, field_name: str) -> ApprovedField | None:
        conn = self.db.connect()
        row = conn.execute(
            "SELECT * FROM approved_fields WHERE file_id = ? AND field_name = ?",
            (file_id, field_name),
        ).fetchone()
        return self._row_to_approved_field(row) if row else None

    def get_approved_fields_map(self, file_id: str) -> dict[str, ApprovedField]:
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT * FROM approved_fields WHERE file_id = ? ORDER BY field_name",
            (file_id,),
        ).fetchall()
        return {row["field_name"]: self._row_to_approved_field(row) for row in rows}

    def set_field_lock(self, file_id: str, field_name: str, locked: bool) -> None:
        conn = self.db.connect()
        conn.execute(
            "UPDATE approved_fields SET locked = ? WHERE file_id = ? AND field_name = ?",
            (1 if locked else 0, file_id, field_name),
        )
        self._commit(conn)

    def remove_approved_field(
        self, file_id: str, field_name: str, force_unlock: bool = False
    ) -> bool:
        existing = self.get_approved_field(file_id, field_name)
        if not existing:
            return False
        if existing.locked and not force_unlock:
            return False
        conn = self.db.connect()
        conn.execute(
            "DELETE FROM approved_fields WHERE file_id = ? AND field_name = ?",
            (file_id, field_name),
        )
        self._commit(conn)
        return True

    # ------------------------------------------------------------------
    # Change Journal Records
    # ------------------------------------------------------------------
    def upsert_change_record(self, record: ChangeRecord) -> ChangeRecord:
        """Insert a journal record, or update the outcome fields of an existing one.

        The stored timestamp marks the first write of the operation. An update keeps it.
        updated_at takes the current time on every write. A caller timestamp must carry a
        UTC offset. Any offset form normalizes to the stored form.
        """
        # Validation runs before any assignment. A rejected call leaves the record unchanged.
        if record.timestamp:
            record.timestamp = _normalize_instant_text(record.timestamp, "timestamp")
        record.updated_at = self._now_text()
        if not record.timestamp:
            record.timestamp = record.updated_at
        conn = self.db.connect()
        conn.execute(
            """
            INSERT INTO change_records (
                operation_id, batch_operation_id, file_id, previous_path, new_path,
                pre_write_hash, post_write_hash, previous_tags, written_tags,
                backup_reference, operation_status, error_message, timestamp, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(operation_id) DO UPDATE SET
                new_path = excluded.new_path,
                post_write_hash = excluded.post_write_hash,
                written_tags = excluded.written_tags,
                backup_reference = excluded.backup_reference,
                operation_status = excluded.operation_status,
                error_message = excluded.error_message,
                updated_at = excluded.updated_at
            """,
            (
                record.operation_id,
                record.batch_operation_id,
                record.file_id,
                record.previous_path,
                record.new_path,
                record.pre_write_hash,
                record.post_write_hash,
                json.dumps(record.previous_tags, ensure_ascii=False),
                json.dumps(record.written_tags, ensure_ascii=False),
                record.backup_reference,
                str(record.operation_status),
                record.error_message,
                record.timestamp,
                record.updated_at,
            ),
        )
        self._commit(conn)
        return record

    def get_change_record(self, operation_id: str) -> ChangeRecord | None:
        conn = self.db.connect()
        row = conn.execute(
            "SELECT * FROM change_records WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        return self._row_to_change_record(row) if row else None

    def list_change_records(self, file_id: str | None = None) -> list[ChangeRecord]:
        """Return journal records, newest first.

        rowid gives insertion order. A wall-clock step cannot reorder the journal.
        """
        conn = self.db.connect()
        if file_id:
            rows = conn.execute(
                "SELECT * FROM change_records WHERE file_id = ? ORDER BY rowid DESC",
                (file_id,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM change_records ORDER BY rowid DESC").fetchall()
        return [self._row_to_change_record(row) for row in rows]

    def list_change_records_with_status(self, status: OperationStatus) -> list[ChangeRecord]:
        """Return the journal records in one status, newest first.

        The journal only grows. A status filter in SQL reads the few matching rows and
        never deserializes the rest.
        """
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT * FROM change_records WHERE operation_status = ? ORDER BY rowid DESC",
            (str(status),),
        ).fetchall()
        return [self._row_to_change_record(row) for row in rows]

    # ------------------------------------------------------------------
    # Bulk readers for many files in one query
    # ------------------------------------------------------------------
    def _rows_for_files(
        self, sql_all: str, sql_for_files: str, file_ids: Sequence[str] | None
    ) -> list[sqlite3.Row]:
        """Run sql_all, or sql_for_files with the file IDs bound as one JSON array.

        One bound JSON array keeps the query a fixed string at any number of files.
        """
        conn = self.db.connect()
        if file_ids is None:
            return conn.execute(sql_all).fetchall()
        return conn.execute(sql_for_files, (json.dumps(list(file_ids)),)).fetchall()

    def approved_fields_by_file(
        self, file_ids: Sequence[str] | None = None
    ) -> dict[str, dict[str, ApprovedField]]:
        """Return the approved fields of every file, or of file_ids, keyed by file ID."""
        rows = self._rows_for_files(
            "SELECT * FROM approved_fields ORDER BY file_id, field_name",
            "SELECT * FROM approved_fields WHERE file_id IN (SELECT value FROM json_each(?)) "
            "ORDER BY file_id, field_name",
            file_ids,
        )
        grouped: dict[str, dict[str, ApprovedField]] = {}
        for row in rows:
            grouped.setdefault(row["file_id"], {})[row["field_name"]] = self._row_to_approved_field(
                row
            )
        return grouped

    def field_proposals_by_file(
        self, file_ids: Sequence[str] | None = None
    ) -> dict[str, list[FieldProposal]]:
        """Return the field proposals of every file, or of file_ids, keyed by file ID.

        Each list keeps the order of list_field_proposals: field name, then best score first.
        """
        rows = self._rows_for_files(
            "SELECT * FROM field_proposals ORDER BY file_id, field_name, "
            "COALESCE(application_match_score, provider_confidence, 0) DESC",
            "SELECT * FROM field_proposals WHERE file_id IN (SELECT value FROM json_each(?)) "
            "ORDER BY file_id, field_name, "
            "COALESCE(application_match_score, provider_confidence, 0) DESC",
            file_ids,
        )
        grouped: dict[str, list[FieldProposal]] = {}
        for row in rows:
            grouped.setdefault(row["file_id"], []).append(self._row_to_field_proposal(row))
        return grouped

    def analysis_results_by_file(
        self, file_ids: Sequence[str] | None = None
    ) -> dict[str, list[AnalysisResult]]:
        """Return the analysis results of every file, or of file_ids, newest first per file."""
        rows = self._rows_for_files(
            "SELECT * FROM analysis_results ORDER BY file_id, analyzed_at DESC",
            "SELECT * FROM analysis_results WHERE file_id IN (SELECT value FROM json_each(?)) "
            "ORDER BY file_id, analyzed_at DESC",
            file_ids,
        )
        grouped: dict[str, list[AnalysisResult]] = {}
        for row in rows:
            grouped.setdefault(row["file_id"], []).append(self._row_to_analysis_result(row))
        return grouped

    def cues_by_file(self, file_ids: Sequence[str] | None = None) -> dict[str, CueSet]:
        """Return the cues of every file, or of file_ids. A file without cues has no key."""
        rows = self._rows_for_files(
            "SELECT * FROM cues",
            "SELECT * FROM cues WHERE file_id IN (SELECT value FROM json_each(?))",
            file_ids,
        )
        grouped: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            grouped.setdefault(row["file_id"], []).append(row)
        return {file_id: self._rows_to_cue_set(members) for file_id, members in grouped.items()}

    def saved_beat_grids_by_file(
        self, file_ids: Sequence[str] | None = None
    ) -> dict[str, BeatGrid]:
        """Return the saved grid of every file, or of file_ids. No draft appears."""
        rows = self._rows_for_files(
            "SELECT * FROM beat_grids WHERE state = 'saved'",
            "SELECT * FROM beat_grids WHERE state = 'saved' "
            "AND file_id IN (SELECT value FROM json_each(?))",
            file_ids,
        )
        return {row["file_id"]: self._row_to_beat_grid(row) for row in rows}

    def files_by_id(self, file_ids: Sequence[str]) -> dict[str, FileAsset]:
        """Return the stored assets among file_ids, keyed by file ID."""
        rows = self._rows_for_files(
            "SELECT * FROM file_assets",
            "SELECT * FROM file_assets WHERE id IN (SELECT value FROM json_each(?))",
            file_ids,
        )
        return {row["id"]: self._row_to_file_asset(row) for row in rows}

    # ------------------------------------------------------------------
    # Persistent Jobs & Provider Cache
    # ------------------------------------------------------------------
    def enqueue_job(
        self, job_id: str, file_id: str, job_type: str, payload: dict[str, Any] | None = None
    ) -> None:
        now = self._now_text()
        conn = self.db.connect()
        conn.execute(
            """
            INSERT INTO jobs (
                id, file_id, job_type, status, attempts, payload, created_at, updated_at
            )
            VALUES (?, ?, ?, 'queued', 0, ?, ?, ?)
            ON CONFLICT(file_id, job_type) DO UPDATE SET
                status = 'queued',
                updated_at = excluded.updated_at
            """,
            (job_id, file_id, job_type, json.dumps(payload or {}), now, now),
        )
        self._commit(conn)

    def update_job_state(
        self, file_id: str, job_type: str, status: str, error: str | None = None
    ) -> None:
        now = self._now_text()
        conn = self.db.connect()
        conn.execute(
            """
            UPDATE jobs
            SET status = ?,
                attempts = CASE WHEN ? IN ('processing') THEN attempts + 1 ELSE attempts END,
                last_error = ?,
                updated_at = ?
            WHERE file_id = ? AND job_type = ?
            """,
            (status, status, error, now, file_id, job_type),
        )
        self._commit(conn)

    def list_pending_jobs(self) -> list[dict[str, Any]]:
        """Return queued and processing jobs in insertion order, which rowid records."""
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status IN ('queued', 'processing') ORDER BY rowid"
        ).fetchall()
        return [dict(row) for row in rows]

    def get_cached_response(self, cache_key: str) -> dict[str, Any] | None:
        """Return the cached response for cache_key, or None when absent or expired.

        The comparison runs on text. A row from an older version may lack the microsecond
        fraction. That form means fraction zero and sorts before every fraction of the same
        second, since "+" sorts before ".". Text order therefore still equals time order.

        A row created after now came from a clock that ran ahead. Its expiry is not
        trustworthy, so the lookup treats it as absent and the next write replaces it.
        """
        now = self._now_text()
        conn = self.db.connect()
        row = conn.execute(
            "SELECT response_json FROM provider_cache "
            "WHERE cache_key = ? AND expires_at > ? AND created_at <= ?",
            (cache_key, now, now),
        ).fetchone()
        if not row:
            return None
        return json.loads(row["response_json"])

    def set_cached_response(
        self,
        cache_key: str,
        provider: str,
        response_data: dict[str, Any],
        expires_at_iso: str | None = None,
        ttl_seconds: int = DEFAULT_CACHE_TTL_SEC,
    ) -> None:
        """Persist a provider HTTP response in SQLite cache with TTL expiration.

        expires_at_iso must carry a UTC offset. Any offset form normalizes to the stored form.
        """
        current_time = self._now()
        now = _format_utc_instant(current_time)
        if expires_at_iso:
            expires_at = _normalize_instant_text(expires_at_iso, "expires_at_iso")
        else:
            expires_at = _format_utc_instant(current_time + timedelta(seconds=ttl_seconds))
        conn = self.db.connect()
        conn.execute(
            """
            INSERT INTO provider_cache (cache_key, provider, response_json, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                response_json = excluded.response_json,
                created_at = excluded.created_at,
                expires_at = excluded.expires_at
            """,
            (
                cache_key,
                provider,
                json.dumps(response_data, ensure_ascii=False),
                now,
                expires_at,
            ),
        )
        self._commit(conn)

    # ------------------------------------------------------------------
    # Row Mappers
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_source_group(row: Any) -> SourceGroup:
        return SourceGroup(
            id=row["id"],
            user_label=row["user_label"],
            grouping_basis=GroupingBasis(row["grouping_basis"]),
            original_folder=row["original_folder"],
            source_type=SourceType(row["source_type"]),
            notes=row["notes"] or "",
        )

    @staticmethod
    def _row_to_file_asset(row: Any) -> FileAsset:
        return FileAsset(
            id=row["id"],
            current_path=row["current_path"],
            original_path=row["original_path"],
            file_size=int(row["file_size"]),
            content_hash=row["content_hash"],
            format=AudioFormat(row["format"]),
            duration=float(row["duration"]) if row["duration"] is not None else None,
            original_tags=json.loads(row["original_tags"] or "{}"),
            import_batch_id=row["import_batch_id"],
            source_group_id=row["source_group_id"],
            suspected_multitrack=bool(row["suspected_multitrack"]),
            task_status=TaskStatus(row["task_status"]),
            review_status=ReviewStatus(row["review_status"]),
            error_message=row["error_message"],
            imported_at=row["imported_at"],
        )

    @staticmethod
    def _row_to_candidate_match(row: Any) -> CandidateMatch:
        return CandidateMatch(
            id=row["id"],
            file_id=row["file_id"],
            provider=row["provider"],
            provider_entity_id=row["provider_entity_id"],
            entity_type=EntityType(row["entity_type"]),
            artist=row["artist"],
            title=row["title"],
            mix_name=row["mix_name"],
            remixer=row["remixer"],
            duration=float(row["duration"]) if row["duration"] is not None else None,
            release_details=ReleaseDetails.from_dict(json.loads(row["release_details"] or "{}")),
            match_evidence=json.loads(row["match_evidence"] or "{}"),
            match_score=float(row["match_score"]),
            retrieved_at=row["retrieved_at"],
        )

    @staticmethod
    def _row_to_field_proposal(row: Any) -> FieldProposal:
        return FieldProposal(
            id=row["id"],
            file_id=row["file_id"],
            field_name=row["field_name"],
            proposed_value=row["proposed_value"],
            provider=row["provider"],
            provider_entity_id=row["provider_entity_id"],
            evidence=json.loads(row["evidence"] or "{}"),
            provider_confidence=float(row["provider_confidence"])
            if row["provider_confidence"] is not None
            else None,
            application_match_score=float(row["application_match_score"])
            if row["application_match_score"] is not None
            else None,
            review_status=ProposalReviewStatus(row["review_status"]),
            retrieved_at=row["retrieved_at"],
        )

    @staticmethod
    def _row_to_analysis_result(row: Any) -> AnalysisResult:
        return AnalysisResult(
            id=row["id"],
            file_id=row["file_id"],
            analyzer_name=row["analyzer_name"],
            analyzer_version=row["analyzer_version"],
            configuration=json.loads(row["configuration"] or "{}"),
            bpm=float(row["bpm"]) if row["bpm"] is not None else None,
            key_tonic=PitchClass(row["key_tonic"]) if row["key_tonic"] else None,
            key_mode=KeyMode(row["key_mode"]) if row["key_mode"] else None,
            analysis_strength=float(row["analysis_strength"])
            if row["analysis_strength"] is not None
            else None,
            beat_positions_optional=json.loads(row["beat_positions_optional"])
            if row["beat_positions_optional"]
            else None,
            warnings=json.loads(row["warnings"] or "[]"),
            analyzed_at=row["analyzed_at"],
            stale=bool(row["stale"]),
        )

    @staticmethod
    def _row_to_beat_grid(row: Any) -> BeatGrid:
        return BeatGrid(
            file_id=row["file_id"],
            state=BeatGridState(row["state"]),
            source=BeatGridSource(row["source"]),
            beats=tuple(
                BeatMarker(float(position), bool(downbeat))
                for position, downbeat in json.loads(row["beats"])
            ),
            beats_per_bar=int(row["beats_per_bar"]),
            meter_confidence=row["meter_confidence"],
            confidence=row["confidence"],
            unsure=bool(row["unsure"]),
            analyzer_name=row["analyzer_name"],
            analyzer_version=row["analyzer_version"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _row_to_cue(row: Any) -> CuePoint:
        kind = CueKind(row["kind"])
        return CuePoint(
            id=row["id"],
            position_seconds=row["position_seconds"],
            kind=kind,
            slot=row["slot"],
            name=row["name"],
            color=read_cue_color(kind, row["color"]),
            source=CueSource(row["source"]),
        )

    @staticmethod
    def _row_to_approved_field(row: Any) -> ApprovedField:
        return ApprovedField(
            file_id=row["file_id"],
            field_name=row["field_name"],
            approved_value=row["approved_value"],
            approval_origin=ApprovalOrigin(row["approval_origin"]),
            approved_at=row["approved_at"],
            locked=bool(row["locked"]),
            provider_attribution=json.loads(row["provider_attribution"] or "{}"),
        )

    # ------------------------------------------------------------------
    # Imported Libraries & Path Mappings
    # ------------------------------------------------------------------
    def upsert_imported_library(self, library: ImportedLibrary) -> ImportedLibrary:
        """Insert or update an ImportedLibrary row. Returns the row as stored."""
        library = replace(library, imported_at=self._stamp(library.imported_at, "imported_at"))
        conn = self.db.connect()
        conn.execute(
            """
            INSERT INTO imported_libraries (
                id, format_id, source_path, detected_version, imported_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                format_id = excluded.format_id,
                source_path = excluded.source_path,
                detected_version = excluded.detected_version,
                imported_at = excluded.imported_at
            """,
            (
                library.id,
                library.format_id,
                library.source_path,
                library.detected_version,
                library.imported_at,
            ),
        )
        self._commit(conn)
        return library

    def get_imported_library(self, library_id: str) -> ImportedLibrary | None:
        """Return one imported library, or None when it does not exist."""
        row = (
            self.db.connect()
            .execute("SELECT * FROM imported_libraries WHERE id = ?", (library_id,))
            .fetchone()
        )
        return self._row_to_imported_library(row) if row else None

    def list_imported_libraries(self) -> list[ImportedLibrary]:
        """Return the imported libraries, newest import first."""
        rows = (
            self.db.connect()
            .execute("SELECT * FROM imported_libraries ORDER BY imported_at DESC, id")
            .fetchall()
        )
        return [self._row_to_imported_library(row) for row in rows]

    def upsert_path_mapping(self, mapping: LibraryPathMapping) -> LibraryPathMapping:
        """Insert or update a LibraryPathMapping row."""
        conn = self.db.connect()
        conn.execute(
            """
            INSERT INTO library_path_mappings (
                id, library_id, source_prefix, target_prefix, root_path
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                library_id = excluded.library_id,
                source_prefix = excluded.source_prefix,
                target_prefix = excluded.target_prefix,
                root_path = excluded.root_path
            """,
            (
                mapping.id,
                mapping.library_id,
                mapping.source_prefix,
                mapping.target_prefix,
                mapping.root_path,
            ),
        )
        self._commit(conn)
        return mapping

    def list_path_mappings(self, library_id: str) -> list[LibraryPathMapping]:
        """Return the path mappings of one imported library."""
        rows = (
            self.db.connect()
            .execute(
                "SELECT * FROM library_path_mappings WHERE library_id = ? ORDER BY source_prefix",
                (library_id,),
            )
            .fetchall()
        )
        return [self._row_to_path_mapping(row) for row in rows]

    def delete_path_mapping(self, mapping_id: str) -> None:
        """Delete one path mapping."""
        conn = self.db.connect()
        conn.execute("DELETE FROM library_path_mappings WHERE id = ?", (mapping_id,))
        self._commit(conn)

    @staticmethod
    def _row_to_imported_library(row: Any) -> ImportedLibrary:
        return ImportedLibrary(
            id=row["id"],
            format_id=row["format_id"],
            source_path=row["source_path"],
            detected_version=row["detected_version"],
            imported_at=row["imported_at"],
        )

    @staticmethod
    def _row_to_path_mapping(row: Any) -> LibraryPathMapping:
        return LibraryPathMapping(
            id=row["id"],
            library_id=row["library_id"],
            source_prefix=row["source_prefix"],
            target_prefix=row["target_prefix"],
            root_path=row["root_path"],
        )

    @staticmethod
    def _row_to_change_record(row: Any) -> ChangeRecord:
        return ChangeRecord(
            operation_id=row["operation_id"],
            batch_operation_id=row["batch_operation_id"],
            file_id=row["file_id"],
            previous_path=row["previous_path"],
            new_path=row["new_path"],
            pre_write_hash=row["pre_write_hash"],
            post_write_hash=row["post_write_hash"],
            previous_tags=json.loads(row["previous_tags"] or "{}"),
            written_tags=json.loads(row["written_tags"] or "{}"),
            backup_reference=row["backup_reference"],
            operation_status=OperationStatus(row["operation_status"]),
            error_message=row["error_message"],
            timestamp=row["timestamp"],
            updated_at=row["updated_at"] or row["timestamp"],
        )
