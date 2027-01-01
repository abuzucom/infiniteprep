"""One edit lifecycle for grid, cue, and phrase edits (D351).

A feature describes its data as a JSON object and stores its own saved state. The lifecycle
stores drafts and the undo history, and it runs each save as one transaction. A crash or an
error inside a save leaves the last saved state and the draft.

The history keeps full payloads, so a feature needs no reverse operation for undo.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from infiniteprep.db.edits import EditPosition
from infiniteprep.db.repositories import Repository

# Each step holds a full payload. The limit bounds the library size of a long edit session.
MAX_HISTORY_STEPS: Final[int] = 200

Payload = dict[str, Any]


class NothingToUndoError(LookupError):
    """The history holds no earlier step."""


class NothingToRedoError(LookupError):
    """The history holds no later step."""


class EditMode(StrEnum):
    """Choose when an edit reaches the feature's saved state."""

    DRAFT = "draft"
    IMMEDIATE = "immediate"


class EditFeature(ABC):
    """Connect one feature's data to the lifecycle.

    The lifecycle calls both write methods inside an open Repository.batch(). They must write
    through that repository's connection, and they must not commit. An exception from either
    rolls back the whole edit.
    """

    # A stable identifier. Stored drafts and history belong to this name.
    name: str

    @abstractmethod
    def read_saved(self, file_id: str) -> Mapping[str, Any] | None:
        """Return the saved state as a JSON object, or None without data."""

    @abstractmethod
    def write_saved(self, file_id: str, payload: Mapping[str, Any] | None) -> None:
        """Replace the saved state. None removes it."""

    def write_draft(self, file_id: str, payload: Mapping[str, Any] | None) -> None:
        """Mirror the draft into the feature's own storage. None means the draft ended.

        The lifecycle keeps the draft by itself. Only a feature that shows drafts from its own
        table overrides this method.
        """
        _ = (file_id, payload)


@dataclass(frozen=True)
class EditState:
    """Describe what an editor shows for one track."""

    payload: Payload | None
    has_draft: bool = False
    can_undo: bool = False
    can_redo: bool = False


@dataclass(frozen=True)
class EditChange:
    """Report what a save would replace."""

    before: Payload | None
    after: Payload | None

    @property
    def changed(self) -> bool:
        """Return True when a save would alter the saved state."""
        return self.before != self.after


def _encode_payload(payload: Mapping[str, Any] | None) -> str | None:
    """Return the canonical JSON text of a payload, or raise ValueError when JSON alters it."""
    if payload is None:
        return None
    plain = dict(payload)
    try:
        text = json.dumps(plain, sort_keys=True, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError(
            f"JSON cannot store this edit payload ({error}). Pass finite numbers, text, lists, "
            "and objects."
        ) from error
    if json.loads(text) != plain:
        raise ValueError(
            "JSON alters this edit payload. Pass lists in place of tuples and text for each key."
        )
    return text


def _decode_payload(text: str | None) -> Payload | None:
    """Return the payload of one stored step."""
    return None if text is None else json.loads(text)


class EditLifecycle:
    """Edit one feature's data with drafts, undo, redo, save, and discard.

    Each public method opens its own Repository.batch(). Call it outside any open batch. Only
    change_draft() joins the batch of its caller.
    """

    def __init__(
        self, repository: Repository, feature: EditFeature, *, mode: EditMode = EditMode.DRAFT
    ) -> None:
        """Bind a feature to the library. DRAFT keeps edits unsaved until save()."""
        self._repository = repository
        self._edits = repository.edits
        self._feature = feature
        self._mode = EditMode(mode)

    def read(self, file_id: str) -> EditState:
        """Return the draft of a track, or its saved state without a draft."""
        # One read transaction gives the feature table and the history the same moment.
        with self._repository.batch():
            return self._read_state(file_id)

    def list_draft_file_ids(self) -> list[str]:
        """Return every track that holds an unsaved draft of this feature."""
        return self._edits.list_draft_file_ids(self._feature.name)

    def preview_save(self, file_id: str) -> EditChange:
        """Report what save() would replace, without a write."""
        with self._repository.batch():
            before = _decode_payload(self._read_saved_text(file_id))
            return EditChange(before=before, after=self._read_state(file_id).payload)

    def apply(self, file_id: str, payload: Mapping[str, Any] | None) -> EditState:
        """Add an edit as the next history step. The steps that redo held disappear."""
        text = _encode_payload(payload)
        with self._repository.batch(immediate=True):
            if self._repository.get_file_by_id(file_id) is None:
                raise ValueError("The library does not hold this track. Import it, then edit it.")
            position = self._sync(file_id)
            had_draft = position.has_draft
            if text != self._step(file_id, position.current):
                position = self._append(file_id, position, text)
            return self._settle(file_id, position, had_draft=had_draft)

    def change_draft(
        self, file_id: str, change: Callable[[Payload | None], Mapping[str, Any] | None]
    ) -> bool:
        """Add a change from another writer to an unsaved draft. Return whether a draft exists.

        The change becomes one history step, so one undo removes it. It joins the open batch of
        the caller, and a rollback there removes it too. An unchanged payload adds no step.
        """
        if not self._repository.db.connect().in_transaction:
            raise RuntimeError("change_draft needs an open batch. Call it in Repository.batch().")
        position = self._stored_position(file_id)
        if position is None or not position.has_draft:
            return False
        current = self._step(file_id, position.current)
        text = _encode_payload(change(_decode_payload(current)))
        if text != current:
            position = self._append(file_id, self._sync(file_id), text)
            self._settle(file_id, position, had_draft=True)
        return True

    def undo(self, file_id: str) -> EditState:
        """Step back once. In draft mode the result stays a draft."""
        return self._move(file_id, -1, NothingToUndoError("No earlier edit exists to undo."))

    def redo(self, file_id: str) -> EditState:
        """Step forward once. In draft mode the result stays a draft."""
        return self._move(file_id, 1, NothingToRedoError("No later edit exists to redo."))

    def save(self, file_id: str) -> EditState:
        """Write the draft to the feature and end the draft in one transaction."""
        with self._repository.batch(immediate=True):
            position = self._stored_position(file_id)
            # Without a draft, the history stays as it is. The next edit adds an outside change.
            if position is not None and position.has_draft:
                self._store_saved(file_id, position, had_draft=True)
            return self._read_state(file_id)

    def discard(self, file_id: str) -> EditState:
        """Return to the saved state in one transaction.

        The saved state becomes a new history step. One undo then recovers the draft.
        """
        with self._repository.batch(immediate=True):
            position = self._stored_position(file_id)
            if position is not None and position.has_draft:
                position = self._append(file_id, position, self._read_saved_text(file_id))
                self._set_position(file_id, EditPosition(position.current, position.current))
                self._feature.write_draft(file_id, None)
            return self._read_state(file_id)

    def _read_saved_text(self, file_id: str) -> str | None:
        return _encode_payload(self._feature.read_saved(file_id))

    def _stored_position(self, file_id: str) -> EditPosition | None:
        return self._edits.get_position(file_id, self._feature.name)

    def _set_position(self, file_id: str, position: EditPosition) -> None:
        self._edits.set_position(file_id, self._feature.name, position)

    def _step(self, file_id: str, position: int) -> str | None:
        return self._edits.get_step(file_id, self._feature.name, position)

    def _read_state(self, file_id: str) -> EditState:
        """Build the editor state from the stored rows without a write."""
        saved_text = self._read_saved_text(file_id)
        position = self._stored_position(file_id)
        if position is None:
            return EditState(payload=_decode_payload(saved_text))
        current_text = self._step(file_id, position.current)
        if not position.has_draft and current_text != saved_text:
            # Another writer replaced the saved state. The next edit adds it as a step.
            return EditState(payload=_decode_payload(saved_text), can_undo=True)
        first, last = self._bounds(file_id, position)
        return EditState(
            payload=_decode_payload(current_text),
            has_draft=position.has_draft,
            can_undo=position.current > first,
            can_redo=position.current < last,
        )

    def _bounds(self, file_id: str, position: EditPosition) -> tuple[int, int]:
        bounds = self._edits.step_bounds(file_id, self._feature.name)
        return (position.current, position.current) if bounds is None else bounds

    def _sync(self, file_id: str) -> EditPosition:
        """Start the history, or bring it in line with a saved state another writer replaced."""
        saved_text = self._read_saved_text(file_id)
        position = self._stored_position(file_id)
        if position is None:
            position = EditPosition(0, 0)
            # The history rows reference this row, so it comes first.
            self._set_position(file_id, position)
            self._edits.add_step(file_id, self._feature.name, position.current, saved_text)
            return position
        if position.saved is None or self._step(file_id, position.saved) == saved_text:
            return position
        if position.has_draft:
            return EditPosition(position.current, None)
        position = self._append(file_id, position, saved_text)
        return EditPosition(position.current, position.current)

    def _append(self, file_id: str, position: EditPosition, text: str | None) -> EditPosition:
        """Add a step after the current one and drop the steps past the history limit."""
        current = position.current + 1
        self._edits.add_step(file_id, self._feature.name, current, text)
        oldest = current - MAX_HISTORY_STEPS + 1
        self._edits.delete_steps_before(file_id, self._feature.name, oldest)
        saved = position.saved
        if saved is not None and not oldest <= saved < current:
            saved = None
        return EditPosition(current, saved)

    def _move(self, file_id: str, offset: int, end_error: LookupError) -> EditState:
        with self._repository.batch(immediate=True):
            if self._stored_position(file_id) is None:
                raise end_error
            position = self._sync(file_id)
            target = position.current + offset
            first, last = self._bounds(file_id, position)
            if not first <= target <= last:
                raise end_error
            moved = EditPosition(target, position.saved)
            return self._settle(file_id, moved, had_draft=position.has_draft)

    def _settle(self, file_id: str, position: EditPosition, *, had_draft: bool) -> EditState:
        """Store the new position, then save it or keep it as a draft, as the mode says."""
        text = self._step(file_id, position.current)
        if text == self._read_saved_text(file_id):
            # An edit back to the saved state leaves nothing to save.
            position = EditPosition(position.current, position.current)
        if position.has_draft and self._mode is EditMode.IMMEDIATE:
            self._store_saved(file_id, position, had_draft=had_draft)
            return self._read_state(file_id)
        self._set_position(file_id, position)
        if position.has_draft:
            self._feature.write_draft(file_id, _decode_payload(text))
        elif had_draft:
            self._feature.write_draft(file_id, None)
        return self._read_state(file_id)

    def _store_saved(self, file_id: str, position: EditPosition, *, had_draft: bool) -> None:
        """Hand the current step to the feature and mark it as the saved state."""
        text = self._step(file_id, position.current)
        self._feature.write_saved(file_id, _decode_payload(text))
        if not self._repository.db.connect().in_transaction:
            # The commit ended the transaction early. A later failure could not roll back.
            raise RuntimeError(
                f"The {self._feature.name} feature committed inside a save. Remove the commit "
                "from its write_saved method."
            )
        if self._read_saved_text(file_id) != text:
            # A feature that drops data would lose the edit and show a false outside change.
            raise ValueError(
                f"The {self._feature.name} feature did not store the edit unchanged. The last "
                "saved state stays in place."
            )
        self._set_position(file_id, EditPosition(position.current, position.current))
        if had_draft:
            self._feature.write_draft(file_id, None)
