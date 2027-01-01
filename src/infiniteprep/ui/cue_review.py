"""The cue strip under the waveform: review, edit, and save the cues of the loaded track."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cue_review import (
    BulkAcceptPlan,
    add_cue,
    change_cue_kind,
    delete_cue,
    find_nudge_position,
    move_cue,
    plan_bulk_accept,
    reject_candidate,
)
from infiniteprep.domain.enums import BeatGridState, CueKind, FieldName
from infiniteprep.domain.metadata_values import resolve_effective_value, top_proposal_values
from infiniteprep.domain.models import CuePoint, CueSet
from infiniteprep.services.cue_edits import CueFeature, decode_cues, encode_cues
from infiniteprep.services.edit_lifecycle import EditLifecycle, EditState
from infiniteprep.ui.accessible_names import announce, name_combo_box
from infiniteprep.ui.audio_player import AudioPreviewWidget, format_clock
from infiniteprep.ui.cue_markers import build_cue_markers, format_cue_label
from infiniteprep.ui.table_sort import parse_bpm_value

logger = logging.getLogger(__name__)

STRIP_SPACING_PX: Final[int] = 4
CUE_LIST_MIN_CHARACTERS: Final[int] = 24
CUE_LIST_NAME: Final[str] = "Cues"
STRIP_NAME: Final[str] = "Cue controls"
NO_CUES_TEXT: Final[str] = "No cues yet"
FIRST_CUE_TEXT: Final[str] = "No cues yet. Add cue places one at the playhead."
CUE_PART_SEPARATOR: Final[str] = "  "
SUGGESTED_TEXT: Final[str] = "suggested"
UNSAVED_TEXT: Final[str] = "Unsaved changes."
UNREAD_CUES_TEXT: Final[str] = "Cues not read"
NO_TEMPO_TOOLTIP: Final[str] = "This track has no BPM yet."
NUDGE_KEPT_TEXT: Final[str] = "The cue stayed in place. The next beat is outside the track."
MAKE_HOT_TEXT: Final[str] = "Make hot cue"
MAKE_MEMORY_TEXT: Final[str] = "Make memory cue"
BULK_TITLE: Final[str] = "Accept all suggested cues"
BULK_LIST_NAME: Final[str] = "Changes to your cues"
BULK_CANCEL_TEXT: Final[str] = "Cancel"
CHANGED_DURING_PREVIEW_TEXT: Final[str] = (
    "The cues changed while the preview was open. Open the preview again."
)
STORE_FAILURE_TEXT: Final[str] = "The library didn't answer. Try again, or restart InfinitePrep."
HALF_MILLISECOND_SECONDS: Final[float] = 0.0005
EDIT_ERRORS: Final = (LookupError, ValueError, sqlite3.Error)


def _format_cue_time(cue: CuePoint) -> str:
    """Return the time to the closest millisecond. The player clock cuts, and 2.01 reads 2.009."""
    return format_clock(cue.position_seconds + HALF_MILLISECOND_SECONDS)


def describe_cue(cue: CuePoint) -> str:
    """Return the letter, the time, and the name of a cue on one line."""
    parts = [format_cue_label(cue), _format_cue_time(cue)]
    if cue.name:
        parts.append(cue.name)
    return CUE_PART_SEPARATOR.join(parts)


def describe_bulk_plan(plan: BulkAcceptPlan) -> list[str]:
    """Return one line for each cue that a bulk accept adds, replaces, or leaves."""
    return [
        *(f"Add: {describe_cue(cue)}" for cue in plan.accepted),
        *(f"Remove saved: {describe_cue(cue)}" for cue in plan.replaced),
        *(f"Keep for review: {describe_cue(cue)}" for cue in plan.waiting),
    ]


def speak_cue(cue: CuePoint, *, candidate: bool) -> str:
    """Return the state, the type, the time, and the name of a cue for a screen reader."""
    state = "Suggested" if candidate else "Saved"
    kind = f"hot cue {format_cue_label(cue)}" if cue.kind is CueKind.HOT else "memory cue"
    spoken = f"{state} {kind}, {_format_cue_time(cue)}"
    return f"{spoken}, {cue.name}" if cue.name else spoken


def _count_cues(count: int, adjective: str = "") -> str:
    return f"{count} {adjective}{'cue' if count == 1 else 'cues'}"


def summarize_bulk_plan(plan: BulkAcceptPlan) -> str:
    """Return the counts of a bulk accept. A count of zero stays out."""
    parts = [f"Adds {_count_cues(len(plan.accepted))}."]
    if plan.replaced:
        parts.append(f"Removes {_count_cues(len(plan.replaced), 'saved ')}.")
    if plan.waiting:
        parts.append(f"Keeps {_count_cues(len(plan.waiting))} for review.")
    return " ".join(parts)


class BulkAcceptDialog(QDialog):
    """Show every change of a bulk accept before it happens."""

    def __init__(self, plan: BulkAcceptPlan, parent: QWidget | None = None) -> None:
        """List the changes. Cancel is the default, so a stray Enter changes nothing."""
        super().__init__(parent)
        self.setWindowTitle(BULK_TITLE)
        layout = QVBoxLayout(self)
        self.summary_label = QLabel(summarize_bulk_plan(plan), self)
        self.setAccessibleDescription(self.summary_label.text())
        layout.addWidget(self.summary_label)
        self.change_list = QListWidget(self)
        self.change_list.setAccessibleName(BULK_LIST_NAME)
        self.change_list.addItems(describe_bulk_plan(plan))
        layout.addWidget(self.change_list)
        buttons = QDialogButtonBox(self)
        self.accept_button = buttons.addButton(
            f"Accept {_count_cues(len(plan.accepted))}", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.cancel_button = buttons.addButton(
            BULK_CANCEL_TEXT, QDialogButtonBox.ButtonRole.RejectRole
        )
        self.accept_button.setAutoDefault(False)
        self.cancel_button.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.cancel_button.setFocus()


class CueReviewStrip(QWidget):
    """Review and edit the cues of the track in the player.

    Each action becomes one step of the shared edit lifecycle (D351). The edits stay a draft
    until Save cues, and the draft survives a restart.
    """

    def __init__(self, repository: Repository, player: AudioPreviewWidget) -> None:
        """Build the strip for one player. It stays hidden until the Cues button opens it."""
        super().__init__(player)
        self.setAccessibleName(STRIP_NAME)
        self._repository = repository
        self._player = player
        self._layer = player.waveform_bar.cue_layer
        self._edits = EditLifecycle(repository, CueFeature(repository))
        self._file_id: str | None = None
        self._state = EditState(payload=None)
        self._cues = CueSet()
        self._selected_id: str | None = None
        self._beats: tuple[float, ...] = ()
        self._bpm: float | None = None
        self._locked = False
        self._readable = True
        self._build_controls()
        self._build_layout()
        self._connect_signals()
        self.setVisible(False)
        self._show_state()

    def _build_controls(self) -> None:
        """Create the cue list, the buttons, and the status line."""
        self.cue_list = QComboBox(self)
        name_combo_box(self.cue_list, CUE_LIST_NAME)
        self.cue_list.setMinimumContentsLength(CUE_LIST_MIN_CHARACTERS)
        self.cue_list.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.play_button = QPushButton("Play cue", self)
        self.earlier_button = QPushButton("-1 beat", self)
        self.later_button = QPushButton("+1 beat", self)
        self.earlier_button.setAccessibleName("-1 beat, move cue back")
        self.later_button.setAccessibleName("+1 beat, move cue forward")
        self.kind_button = QPushButton(MAKE_HOT_TEXT, self)
        self.accept_button = QPushButton("Accept", self)
        self.reject_button = QPushButton("Reject", self)
        self.delete_button = QPushButton("Delete", self)
        self.add_button = QPushButton("Add cue", self)
        self.accept_all_button = QPushButton("Accept all...", self)
        self.undo_button = QPushButton("Undo", self)
        self.redo_button = QPushButton("Redo", self)
        self.save_button = QPushButton("Save cues", self)
        self.discard_button = QPushButton("Discard changes", self)
        self.status_label = QLabel("", self)
        # Cue names and error texts can come from imported files.
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def _build_layout(self) -> None:
        """Put the actions on one cue above the actions on the whole track."""
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(STRIP_SPACING_PX)
        cue_row = (
            self.play_button,
            self.earlier_button,
            self.later_button,
            self.kind_button,
            self.accept_button,
            self.reject_button,
            self.delete_button,
        )
        track_row = (
            self.add_button,
            self.accept_all_button,
            self.undo_button,
            self.redo_button,
            self.save_button,
            self.discard_button,
        )
        for index, buttons in enumerate((cue_row, track_row)):
            row = QHBoxLayout()
            row.setSpacing(STRIP_SPACING_PX)
            if index == 0:
                row.addWidget(self.cue_list)
            for button in buttons:
                row.addWidget(button)
            if index == 0:
                row.addStretch()
            else:
                row.addWidget(self.status_label, 1)
            root.addLayout(row)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def _connect_signals(self) -> None:
        """Connect the controls and the markers on the waveform."""
        self.cue_list.currentIndexChanged.connect(self._on_list_index_changed)
        self._layer.cue_selected.connect(self._select_from_waveform)
        self._layer.cue_moved.connect(self._move_cue)
        self.play_button.clicked.connect(self._play_selected)
        self.earlier_button.clicked.connect(lambda: self._nudge_selected(-1))
        self.later_button.clicked.connect(lambda: self._nudge_selected(1))
        self.kind_button.clicked.connect(self._change_selected_kind)
        self.accept_button.clicked.connect(self._accept_selected)
        self.reject_button.clicked.connect(self._reject_selected)
        self.delete_button.clicked.connect(self._delete_selected)
        self.add_button.clicked.connect(self._add_at_playhead)
        self.accept_all_button.clicked.connect(self._accept_all)
        self.undo_button.clicked.connect(lambda: self._run_history(self._edits.undo))
        self.redo_button.clicked.connect(lambda: self._run_history(self._edits.redo))
        self.save_button.clicked.connect(lambda: self._run_history(self._edits.save))
        self.discard_button.clicked.connect(lambda: self._run_history(self._edits.discard))

    @property
    def cues(self) -> CueSet:
        """Return the cues that the strip shows, with the unsaved edits."""
        return self._cues

    def show_track(self, file_id: str | None) -> None:
        """Show the cues of the track in the player. The same track keeps its selected cue."""
        if file_id != self._file_id:
            self._selected_id = None
        self._file_id = file_id
        self.refresh()

    def refresh(self) -> None:
        """Read the cues again. Another part of the app can change them or the BPM."""
        if self._file_id is None:
            self._readable = True
            self._state = EditState(payload=None)
            self._cues = CueSet()
            self._show_state()
            return
        state = EditState(payload=None)
        try:
            state = self._edits.read(self._file_id)
            cues = decode_cues(state.payload)
            self._read_tempo(self._file_id)
        except EDIT_ERRORS as error:
            self._readable = False
            # A damaged draft keeps its history, so undo and discard can remove it.
            self._state = state
            self._cues = CueSet()
            self._show_state()
            self._report_failure("Couldn't read the cues of this track", error)
            return
        self._readable = True
        self._take_state(state, cues)

    def set_open(self, is_open: bool) -> None:
        """Show or hide the strip. Only an open strip lets the mouse move a cue.

        Opening reads the cues again. A failed read then gets a retry from the strip itself.
        """
        self.setVisible(is_open)
        if is_open:
            self.refresh()
        else:
            self._update_layer_lock()

    def set_edits_locked(self, locked: bool) -> None:
        """Turn every edit off while a batch runs (D387). Playback from a cue stays on.

        A cue in the hand keeps its new place. The move is stored before the lock.
        """
        if locked and self._layer.dragging:
            self._layer.release()
        self._locked = locked
        self._show_state()

    def _update_layer_lock(self) -> None:
        self._layer.set_editable(not self.isHidden() and self._can_edit())

    def _can_edit(self) -> bool:
        return self._can_step() and self._readable

    def _can_step(self) -> bool:
        """Allow undo, redo, and discard. They also lead out of a draft that no one can read."""
        return self._file_id is not None and not self._locked

    def _selected_cue(self) -> CuePoint | None:
        cues = (*self._cues.saved, *self._cues.candidates)
        return next((cue for cue in cues if cue.id == self._selected_id), None)

    def _is_candidate(self, cue: CuePoint) -> bool:
        return cue in self._cues.candidates

    def _take_state(self, state: EditState, cues: CueSet) -> None:
        """Show a new state and keep the selection, or the cue that took its place."""
        earlier_ids = [self.cue_list.itemData(row) for row in range(self.cue_list.count())]
        self._state = state
        self._cues = cues
        cue_ids = [cue.id for cue in self._listed_cues()]
        if self._selected_id not in cue_ids:
            row = earlier_ids.index(self._selected_id) if self._selected_id in earlier_ids else 0
            self._selected_id = cue_ids[min(row, len(cue_ids) - 1)] if cue_ids else None
        self._show_state()

    def _listed_cues(self) -> list[CuePoint]:
        """Return the saved cues and the candidates together in time order."""
        cues = (*self._cues.saved, *self._cues.candidates)
        return sorted(cues, key=lambda cue: (cue.position_seconds, cue.id))

    def _show_state(self) -> None:
        """Fill the list, the markers, the buttons, and the status line."""
        blocker = QSignalBlocker(self.cue_list)
        self.cue_list.clear()
        for cue in self._listed_cues():
            candidate = self._is_candidate(cue)
            suffix = f"  ({SUGGESTED_TEXT})" if candidate else ""
            self.cue_list.addItem(f"{describe_cue(cue)}{suffix}", cue.id)
            row = self.cue_list.count() - 1
            spoken = speak_cue(cue, candidate=candidate)
            self.cue_list.setItemData(row, spoken, Qt.ItemDataRole.AccessibleTextRole)
        self.cue_list.setCurrentIndex(self.cue_list.findData(self._selected_id))
        blocker.unblock()
        self.cue_list.setEnabled(self.cue_list.count() > 0)
        self.cue_list.setPlaceholderText(NO_CUES_TEXT if self._readable else UNREAD_CUES_TEXT)
        self._layer.set_markers(build_cue_markers(self._cues), self._selected_id)
        self._update_layer_lock()
        self._update_buttons()
        self._show_status(self._summarize())

    def _update_buttons(self) -> None:
        """Turn on the actions that the selected cue and the history allow."""
        cue = self._selected_cue()
        can_edit = self._can_edit()
        can_step = self._can_step()
        can_edit_cue = can_edit and cue is not None
        candidate = cue is not None and self._is_candidate(cue)
        self.play_button.setEnabled(cue is not None)
        has_tempo = cue is not None and self._nudge_target(cue, 1) is not None
        for button in (self.earlier_button, self.later_button):
            button.setEnabled(can_edit_cue and has_tempo)
            reason = NO_TEMPO_TOOLTIP if cue is not None and not has_tempo else ""
            button.setToolTip(reason)
            button.setAccessibleDescription(reason)
        hot = cue is not None and cue.kind is CueKind.HOT
        self.kind_button.setText(MAKE_MEMORY_TEXT if hot else MAKE_HOT_TEXT)
        self.kind_button.setEnabled(can_edit_cue)
        self.accept_button.setEnabled(can_edit_cue and candidate)
        self.reject_button.setEnabled(can_edit_cue and candidate)
        self.delete_button.setEnabled(can_edit_cue and not candidate)
        self.add_button.setEnabled(can_edit)
        self.accept_all_button.setEnabled(can_edit and bool(self._cues.candidates))
        self.undo_button.setEnabled(can_step and self._state.can_undo)
        self.redo_button.setEnabled(can_step and self._state.can_redo)
        self.save_button.setEnabled(can_edit and self._state.has_draft)
        self.discard_button.setEnabled(can_step and self._state.has_draft)

    def _summarize(self) -> str:
        """Return the counts of the track, and whether a save is due."""
        if self._file_id is None:
            return ""
        if not self._readable:
            return UNREAD_CUES_TEXT
        if not self._cues.saved and not self._cues.candidates and not self._state.has_draft:
            return FIRST_CUE_TEXT
        counts = f"{len(self._cues.saved)} saved, {len(self._cues.candidates)} {SUGGESTED_TEXT}."
        return f"{counts} {UNSAVED_TEXT}" if self._state.has_draft else counts

    def _show_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)
        # A screen reader reaches the list first. The focus never visits the status line.
        self.cue_list.setAccessibleDescription(text)

    def _report_failure(self, action: str, error: Exception) -> None:
        """Show and announce a failed action. The last stored cues stay in place."""
        logger.warning("%s.", action, exc_info=error)
        # Database messages name tables. The other errors carry a message for the user.
        reason = STORE_FAILURE_TEXT if isinstance(error, sqlite3.Error) else str(error)
        text = f"{action}. {reason}"
        self._show_status(text)
        announce(self.status_label, text)

    def _on_list_index_changed(self, row: int) -> None:
        cue_id = self.cue_list.itemData(row)
        if cue_id is not None:
            self._select_cue(cue_id)

    def _select_cue(self, cue_id: str) -> None:
        """Mark one cue in the list and on the waveform."""
        self._selected_id = cue_id
        blocker = QSignalBlocker(self.cue_list)
        self.cue_list.setCurrentIndex(self.cue_list.findData(cue_id))
        blocker.unblock()
        self._layer.select(cue_id)
        self._update_buttons()

    def _select_from_waveform(self, cue_id: str) -> None:
        """Select and speak a cue. The focus is not on the list, so the list stays silent."""
        self._select_cue(cue_id)
        cue = self._selected_cue()
        if cue is None:
            return
        spoken = f"{speak_cue(cue, candidate=self._is_candidate(cue))}."
        reason = self.later_button.accessibleDescription()
        announce(self.cue_list, f"{spoken} {reason}".strip())

    def _apply(
        self, action: str, edit: Callable[[CueSet], CueSet], moved_id: str | None = None
    ) -> bool:
        """Store one edit as the next draft step. Return whether it worked.

        A screen reader hears the status line, after the new time of a moved cue.
        """
        if self._file_id is None or not self._can_edit():
            return False
        try:
            # Another writer can change the cues after the last refresh.
            current = decode_cues(self._edits.read(self._file_id).payload)
            edited = edit(current)
            state = self._edits.apply(self._file_id, encode_cues(edited))
        except EDIT_ERRORS as error:
            self.refresh()
            self._report_failure(action, error)
            return False
        self._take_state(state, edited)
        moved = next((cue for cue in self._listed_cues() if cue.id == moved_id), None)
        prefix = f"{speak_cue(moved, candidate=self._is_candidate(moved))}. " if moved else ""
        announce(self.status_label, f"{prefix}{self.status_label.text()}")
        return True

    def _run_history(self, step: Callable[[str], EditState]) -> None:
        """Run undo, redo, save, or discard for the loaded track."""
        if self._file_id is None or not self._can_step():
            return
        try:
            state = step(self._file_id)
            cues = decode_cues(state.payload)
        except EDIT_ERRORS as error:
            self.refresh()
            self._report_failure("Couldn't change the cues", error)
            return
        if self._readable:
            self._take_state(state, cues)
        else:
            # The failed read also left the BPM and the beat grid unread.
            self.refresh()
        announce(self.status_label, self.status_label.text())

    def _play_selected(self) -> None:
        """Play the track from the selected cue."""
        cue = self._selected_cue()
        if cue is not None:
            self._player.play_from_seconds(cue.position_seconds)

    def _move_cue(self, cue_id: str, position_seconds: float) -> None:
        duration = self._player.duration_sec
        self._apply(
            "Couldn't move the cue",
            lambda cues: move_cue(cues, cue_id, position_seconds, duration),
            moved_id=cue_id,
        )

    def _nudge_target(self, cue: CuePoint, direction: int) -> float | None:
        """Return the position one beat away. A beat outside the track returns the same place."""
        duration = self._player.duration_sec
        position = cue.position_seconds
        return find_nudge_position(position, direction, self._beats, self._bpm, duration)

    def _read_tempo(self, file_id: str) -> None:
        """Read the saved beat grid and the BPM that the library row shows."""
        self._beats, self._bpm = (), None
        grid = self._repository.get_beat_grid(file_id, BeatGridState.SAVED)
        if grid is not None:
            self._beats = tuple(beat.position_seconds for beat in grid.beats)
        asset = self._repository.get_file_by_id(file_id)
        if asset is None:
            return
        text = resolve_effective_value(
            asset.original_tags.get("standard_tags", {}),
            self._repository.get_approved_fields_map(asset.id),
            top_proposal_values(self._repository.list_field_proposals(asset.id)),
            FieldName.BPM.value,
        )
        self._bpm = parse_bpm_value(text)

    def _nudge_selected(self, direction: int) -> None:
        cue = self._selected_cue()
        target = None if cue is None else self._nudge_target(cue, direction)
        if cue is None or target is None or not self._can_edit():
            return
        if target == cue.position_seconds:
            self._show_status(NUDGE_KEPT_TEXT)
            announce(self.status_label, NUDGE_KEPT_TEXT)
            return
        self._move_cue(cue.id, target)

    def _change_selected_kind(self) -> None:
        cue = self._selected_cue()
        if cue is None:
            return
        kind = CueKind.MEMORY if cue.kind is CueKind.HOT else CueKind.HOT
        self._apply(
            "Couldn't change the cue type", lambda cues: change_cue_kind(cues, cue.id, kind)
        )

    def _accept_selected(self) -> None:
        cue = self._selected_cue()
        if cue is not None:
            self._apply("Couldn't accept the cue", lambda cues: cues.accept_candidate(cue.id))

    def _reject_selected(self) -> None:
        cue = self._selected_cue()
        if cue is not None:
            self._apply("Couldn't reject the cue", lambda cues: reject_candidate(cues, cue.id))

    def _delete_selected(self) -> None:
        cue = self._selected_cue()
        if cue is not None:
            self._apply("Couldn't delete the cue", lambda cues: delete_cue(cues, cue.id))

    def _add_at_playhead(self) -> None:
        """Add a memory cue at the playhead and select it."""
        earlier_ids = {cue.id for cue in self._cues.saved}
        position = self._player.current_position_sec
        if self._apply("Couldn't add a cue", lambda cues: add_cue(cues, position)):
            added = next(cue.id for cue in self._cues.saved if cue.id not in earlier_ids)
            self._select_cue(added)

    def _accept_all(self) -> None:
        """Preview a bulk accept and run it only after a confirmation."""
        plan = plan_bulk_accept(self._cues)
        file_id = self._file_id
        if not plan.accepted:
            return
        dialog = BulkAcceptDialog(plan, self)
        confirmed = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if not confirmed:
            return

        def accept_previewed(cues: CueSet) -> CueSet:
            if self._file_id != file_id or plan_bulk_accept(cues) != plan:
                raise ValueError(CHANGED_DURING_PREVIEW_TEXT)
            return plan.result

        self._apply("Couldn't accept the cues", accept_previewed)
