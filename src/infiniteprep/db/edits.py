"""Store edit positions and history steps for the shared edit lifecycle (D351)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from infiniteprep.domain.enums import BeatGridState

if TYPE_CHECKING:
    from infiniteprep.db.repositories import Repository


# The feature name of a draft row in the grid table.
GRID_DRAFT_FEATURE: Final[str] = "beat_grid"


@dataclass(frozen=True)
class OpenDraft:
    """Name one unsaved edit."""

    file_id: str
    feature: str


@dataclass(frozen=True)
class EditPosition:
    """Name the current history step and the step that equals the saved state."""

    current: int
    saved: int | None

    @property
    def has_draft(self) -> bool:
        """Return True when the current step differs from the saved step."""
        return self.current != self.saved


class EditRepository:
    """Read and write one feature's history steps. The caller owns the transaction.

    Each write method runs inside Repository.batch(). No method commits.
    """

    def __init__(self, repository: Repository) -> None:
        self._repository = repository

    def get_position(self, file_id: str, feature: str) -> EditPosition | None:
        """Return the stored position, or None for a track without edits."""
        row = (
            self._repository.db.connect()
            .execute(
                "SELECT position, saved_position FROM edit_states "
                "WHERE file_id = ? AND feature = ?",
                (file_id, feature),
            )
            .fetchone()
        )
        return None if row is None else EditPosition(row["position"], row["saved_position"])

    def set_position(self, file_id: str, feature: str, position: EditPosition) -> None:
        """Insert or replace the stored position."""
        self._repository.db.connect().execute(
            "INSERT INTO edit_states (file_id, feature, position, saved_position, updated_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(file_id, feature) DO UPDATE SET "
            "position = excluded.position, saved_position = excluded.saved_position, "
            "updated_at = excluded.updated_at",
            (file_id, feature, position.current, position.saved, self._repository._now_text()),
        )

    def get_step(self, file_id: str, feature: str, position: int) -> str | None:
        """Return the payload text of one step. None means the step holds no data."""
        row = (
            self._repository.db.connect()
            .execute(
                "SELECT payload FROM edit_history "
                "WHERE file_id = ? AND feature = ? AND position = ?",
                (file_id, feature, position),
            )
            .fetchone()
        )
        if row is None:
            raise LookupError(f"The edit history holds no step {position}. Discard the draft.")
        return row["payload"]

    def add_step(self, file_id: str, feature: str, position: int, payload: str | None) -> None:
        """Store a step and delete the steps that redo held from that position on."""
        conn = self._repository.db.connect()
        conn.execute(
            "DELETE FROM edit_history WHERE file_id = ? AND feature = ? AND position >= ?",
            (file_id, feature, position),
        )
        conn.execute(
            "INSERT INTO edit_history (file_id, feature, position, payload, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (file_id, feature, position, payload, self._repository._now_text()),
        )

    def delete_steps_before(self, file_id: str, feature: str, position: int) -> None:
        """Delete the oldest steps, up to but not including position."""
        self._repository.db.connect().execute(
            "DELETE FROM edit_history WHERE file_id = ? AND feature = ? AND position < ?",
            (file_id, feature, position),
        )

    def step_bounds(self, file_id: str, feature: str) -> tuple[int, int] | None:
        """Return the first and last stored positions, or None without history."""
        row = (
            self._repository.db.connect()
            .execute(
                "SELECT MIN(position) AS first, MAX(position) AS last FROM edit_history "
                "WHERE file_id = ? AND feature = ?",
                (file_id, feature),
            )
            .fetchone()
        )
        return None if row["first"] is None else (row["first"], row["last"])

    def list_draft_file_ids(self, feature: str) -> list[str]:
        """Return the tracks with a current step that differs from the saved step."""
        rows = self._repository.db.connect().execute(
            "SELECT file_id FROM edit_states "
            "WHERE feature = ? AND position IS NOT saved_position ORDER BY file_id",
            (feature,),
        )
        return [row["file_id"] for row in rows]

    def list_open_drafts(self, file_ids: Sequence[str]) -> list[OpenDraft]:
        """Return the unsaved edits of file_ids in every feature.

        The grid table can hold a draft of its own, so the query reads both tables.
        """
        # One bound JSON array keeps the query a fixed string at any number of files.
        chosen = json.dumps(list(file_ids))
        rows = self._repository.db.connect().execute(
            "SELECT file_id, feature FROM edit_states WHERE position IS NOT saved_position "
            "AND file_id IN (SELECT value FROM json_each(?)) "
            "UNION SELECT file_id, ? FROM beat_grids WHERE state = ? "
            "AND file_id IN (SELECT value FROM json_each(?)) ORDER BY 1, 2",
            (chosen, GRID_DRAFT_FEATURE, str(BeatGridState.DRAFT), chosen),
        )
        return [OpenDraft(row["file_id"], row["feature"]) for row in rows]
