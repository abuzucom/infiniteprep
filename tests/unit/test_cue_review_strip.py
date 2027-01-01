"""Each button of the cue strip changes the cues of the loaded track."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cue_colors import CueColor
from infiniteprep.domain.enums import (
    ApprovalOrigin,
    BeatGridSource,
    BeatGridState,
    CueKind,
    CueSource,
    FieldName,
)
from infiniteprep.domain.models import ApprovedField, BeatGrid, BeatMarker, CuePoint, CueSet
from infiniteprep.ui.audio_player import AudioPreviewWidget
from infiniteprep.ui.cue_review import BulkAcceptDialog, CueReviewStrip
from tests.fixtures.cue_strip import (
    CUES,
    INTRO,
    LATE_A,
    NEW_A,
    NEW_MEMORY,
    SAVED_A,
    build_cue_strip,
    select_cue,
)
from tests.fixtures.fake_edit_feature import FILE_ID

Parts = tuple[CueReviewStrip, AudioPreviewWidget, Repository]


@pytest.fixture
def parts(qtbot: QtBot, tmp_path: Path) -> Parts:
    """Return an open strip, its player, and its library."""
    return build_cue_strip(qtbot, tmp_path)


def approve_bpm(repository: Repository, text: str) -> None:
    """Store an approved BPM for the track."""
    repository.upsert_approved_field(
        ApprovedField(
            FILE_ID,
            FieldName.BPM.value,
            text,
            ApprovalOrigin.USER_EDITED,
            "2026-12-31T00:00:00+00:00",
        )
    )


def answer_preview(answer: Callable[[BulkAcceptDialog], None]) -> list[list[str]]:
    """Answer the next bulk preview and return the lines it showed."""
    shown: list[list[str]] = []

    def respond() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, BulkAcceptDialog)
        changes = dialog.change_list
        shown.append([changes.item(row).text() for row in range(changes.count())])
        answer(dialog)

    QTimer.singleShot(0, respond)
    return shown


def test_strip_lists_every_cue(parts: Parts) -> None:
    """The list names each cue in time order and marks the suggested ones."""
    strip, _player, _repository = parts
    texts = [strip.cue_list.itemText(row) for row in range(strip.cue_list.count())]
    assert texts == [
        "M  0:02.000  Intro",
        "A  0:06.000",
        "A  0:10.000  (suggested)",
        "M  0:14.000  (suggested)",
        "A  0:18.000  (suggested)",
    ]
    assert strip.status_label.text() == "2 saved, 3 suggested."


def test_accept_waits_for_save(parts: Parts) -> None:
    """An accepted hot cue takes its slot in the draft. The library changes on a save."""
    strip, _player, repository = parts
    select_cue(strip, NEW_A.id)
    strip.accept_button.click()

    accepted = CueSet((INTRO, NEW_A), (NEW_MEMORY, LATE_A))
    assert strip.cues == accepted
    assert repository.get_cues(FILE_ID) == CUES
    assert "Unsaved changes." in strip.status_label.text()

    strip.save_button.click()
    assert repository.get_cues(FILE_ID) == accepted
    assert not strip.save_button.isEnabled()


def test_reject_keeps_saved_cues(parts: Parts) -> None:
    """A rejected cue leaves the list. The next cue takes the selection."""
    strip, _player, _repository = parts
    select_cue(strip, NEW_A.id)
    strip.reject_button.click()
    assert strip.cues == CueSet((INTRO, SAVED_A), (NEW_MEMORY, LATE_A))
    assert strip.cue_list.currentData() == NEW_MEMORY.id


def test_delete_returns_with_undo(parts: Parts) -> None:
    """A deleted cue comes back with one undo and leaves again with one redo."""
    strip, _player, _repository = parts
    select_cue(strip, INTRO.id)
    strip.delete_button.click()
    assert strip.cues.saved == (SAVED_A,)
    strip.undo_button.click()
    assert strip.cues == CUES
    strip.redo_button.click()
    assert strip.cues.saved == (SAVED_A,)


def test_discard_returns_saved_cues(parts: Parts) -> None:
    """A discard drops every unsaved edit."""
    strip, _player, repository = parts
    select_cue(strip, INTRO.id)
    strip.delete_button.click()
    strip.discard_button.click()
    assert strip.cues == CUES == repository.get_cues(FILE_ID)
    assert not strip.discard_button.isEnabled()


def test_buttons_follow_selection(parts: Parts) -> None:
    """Only a suggested cue has Accept and Reject. Only a saved cue has Delete."""
    strip, _player, _repository = parts
    buttons = (strip.accept_button, strip.reject_button, strip.delete_button)
    select_cue(strip, INTRO.id)
    assert [button.isEnabled() for button in buttons] == [False, False, True]
    select_cue(strip, NEW_A.id)
    assert [button.isEnabled() for button in buttons] == [True, True, False]


def test_add_cue_at_playhead(parts: Parts) -> None:
    """A new memory cue sits at the playhead and takes the selection."""
    strip, player, _repository = parts
    player.seek_to_seconds(7.25)
    strip.add_button.click()
    added = [cue for cue in strip.cues.saved if cue not in CUES.saved]
    assert [(cue.position_seconds, cue.kind, cue.source) for cue in added] == [
        (7.25, CueKind.MEMORY, CueSource.MANUAL)
    ]
    assert strip.cue_list.currentData() == added[0].id


def test_kind_change_undoes_color(parts: Parts) -> None:
    """A type change takes the closest color. One undo returns the first color."""
    strip, _player, _repository = parts
    select_cue(strip, SAVED_A.id)
    assert strip.kind_button.text() == "Make memory cue"
    strip.kind_button.click()
    changed = next(cue for cue in strip.cues.saved if cue.id == SAVED_A.id)
    assert (changed.kind, changed.color) == (CueKind.MEMORY, CueColor.RED)
    assert strip.kind_button.text() == "Make hot cue"
    strip.undo_button.click()
    assert strip.cues == CUES


def test_nudge_needs_track_bpm(parts: Parts) -> None:
    """The nudge buttons turn on with a BPM. One beat at 120 BPM is half a second."""
    strip, _player, repository = parts
    select_cue(strip, INTRO.id)
    assert not strip.later_button.isEnabled()
    assert strip.later_button.toolTip() == "This track has no BPM yet."

    approve_bpm(repository, "120")
    strip.refresh()
    strip.later_button.click()
    strip.later_button.click()
    strip.earlier_button.click()
    assert strip.cues.saved[0].position_seconds == pytest.approx(2.5)


def test_nudge_prefers_saved_grid(parts: Parts) -> None:
    """A saved beat grid beats the BPM."""
    strip, _player, repository = parts
    approve_bpm(repository, "120")
    beats = tuple(BeatMarker(position) for position in (1.0, 2.0, 3.3))
    repository.upsert_beat_grid(
        BeatGrid(FILE_ID, BeatGridState.SAVED, BeatGridSource.MANUAL, beats)
    )
    strip.refresh()
    select_cue(strip, INTRO.id)
    strip.later_button.click()
    assert strip.cues.saved[0].position_seconds == pytest.approx(3.3)


def test_bulk_accept_shows_preview(parts: Parts) -> None:
    """The preview names each change. A confirmation accepts the shown cues."""
    strip, _player, _repository = parts
    shown = answer_preview(lambda dialog: dialog.accept_button.click())
    strip.accept_all_button.click()

    assert shown == [
        [
            "Add: A  0:10.000",
            "Add: M  0:14.000",
            "Remove saved: A  0:06.000",
            "Keep for review: A  0:18.000",
        ]
    ]
    assert strip.cues == CueSet((INTRO, NEW_A, NEW_MEMORY), (LATE_A,))
    strip.undo_button.click()
    assert strip.cues == CUES


@pytest.mark.parametrize("key", [None, Qt.Key.Key_Escape, Qt.Key.Key_Return])
def test_cancelled_bulk_changes_nothing(qtbot: QtBot, parts: Parts, key: Qt.Key | None) -> None:
    """Cancel, Escape, and a stray Enter all leave the cues and the history alone."""
    strip, _player, repository = parts

    def cancel(dialog: BulkAcceptDialog) -> None:
        if key is None:
            dialog.cancel_button.click()
        else:
            qtbot.keyClick(dialog, key)

    assert answer_preview(cancel) == []
    strip.accept_all_button.click()
    assert strip.cues == CUES == repository.get_cues(FILE_ID)
    assert not strip.undo_button.isEnabled()


def test_bulk_accept_refuses_changed_cues(parts: Parts) -> None:
    """A confirmation never accepts cues that the preview did not show."""
    strip, _player, repository = parts
    other = CueSet((INTRO,), (CuePoint(id="other", position_seconds=1),))

    def change_then_accept(dialog: BulkAcceptDialog) -> None:
        repository.replace_cues(FILE_ID, other)
        dialog.accept_button.click()

    answer_preview(change_then_accept)
    strip.accept_all_button.click()
    assert repository.get_cues(FILE_ID) == strip.cues == other
    assert "Open the preview again" in strip.status_label.text()


def test_batch_locks_cue_edits(parts: Parts) -> None:
    """A running batch turns each edit off. Play from cue stays on."""
    strip, _player, _repository = parts
    select_cue(strip, NEW_A.id)
    strip.set_edits_locked(True)
    edits = (
        strip.accept_button,
        strip.reject_button,
        strip.kind_button,
        strip.add_button,
        strip.accept_all_button,
    )
    assert not any(button.isEnabled() for button in edits)
    assert strip.play_button.isEnabled()
    strip.set_edits_locked(False)
    assert all(button.isEnabled() for button in edits)


def test_removed_track_reports_failure(parts: Parts) -> None:
    """An edit on a track that left the library shows a message in place of a crash."""
    strip, _player, repository = parts
    connection = repository.db.connect()
    connection.execute("DELETE FROM file_assets WHERE id = ?", (FILE_ID,))
    connection.commit()
    strip.add_button.click()
    assert strip.status_label.text().startswith("Couldn't add a cue.")
    assert strip.cues == CueSet()


def test_unknown_color_keeps_cues(parts: Parts) -> None:
    """Cues that the app cannot read turn the edits off, so no edit replaces them."""
    strip, _player, repository = parts
    connection = repository.db.connect()
    connection.execute("PRAGMA ignore_check_constraints = ON")
    connection.execute("UPDATE cues SET color = 99 WHERE id = ?", (INTRO.id,))
    connection.commit()
    strip.refresh()
    assert "Couldn't read the cues" in strip.status_label.text()
    assert not strip.add_button.isEnabled()
