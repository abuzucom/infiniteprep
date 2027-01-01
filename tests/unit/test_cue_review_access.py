"""A keyboard moves cues on the waveform, and a screen reader hears each change."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget
from pytestqt.qtbot import QtBot

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cue_review import plan_bulk_accept
from infiniteprep.domain.enums import FieldName
from infiniteprep.domain.models import CuePoint, CueSet
from infiniteprep.ui import cue_review as cue_review_module
from infiniteprep.ui.audio_player import AudioPreviewWidget
from infiniteprep.ui.cue_review import BulkAcceptDialog, CueReviewStrip
from tests.fixtures.cue_strip import (
    CUES,
    INTRO,
    LATE_A,
    NEW_A,
    NEW_MEMORY,
    SAVED_A,
    TRACK_SECONDS,
    build_cue_strip,
    select_cue,
)
from tests.fixtures.fake_edit_feature import FILE_ID

Parts = tuple[CueReviewStrip, AudioPreviewWidget, Repository]


@pytest.fixture
def parts(qtbot: QtBot, tmp_path: Path) -> Parts:
    """Return an open strip, its player, and its library."""
    return build_cue_strip(qtbot, tmp_path)


def position_of(strip: CueReviewStrip, cue: CuePoint) -> float:
    """Return the present position of a cue."""
    cues = (*strip.cues.saved, *strip.cues.candidates)
    return next(found.position_seconds for found in cues if found.id == cue.id)


def test_arrows_move_selected_cue(qtbot: QtBot, parts: Parts) -> None:
    """Arrow keys move the selected cue in small steps, also on a track without a BPM."""
    strip, player, _repository = parts
    bar = player.waveform_bar
    select_cue(strip, SAVED_A.id)
    qtbot.keyClick(bar, Qt.Key.Key_Right)
    assert position_of(strip, SAVED_A) == pytest.approx(6.01)
    qtbot.keyClick(bar, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
    assert position_of(strip, SAVED_A) == pytest.approx(5.91)
    assert player.current_position_sec == 0.0


def test_held_arrow_is_one_step(qtbot: QtBot, parts: Parts) -> None:
    """A held key moves the cue on, and one undo returns it."""
    strip, player, _repository = parts
    bar = player.waveform_bar
    select_cue(strip, SAVED_A.id)
    for _press in range(5):
        qtbot.keyPress(bar, Qt.Key.Key_Right)
    qtbot.keyRelease(bar, Qt.Key.Key_Right)
    assert position_of(strip, SAVED_A) == pytest.approx(6.05)
    strip.undo_button.click()
    assert strip.cues == CUES


def test_vertical_arrows_select_cue(qtbot: QtBot, parts: Parts) -> None:
    """Down picks the next cue in time, and Up picks the earlier one."""
    strip, player, _repository = parts
    select_cue(strip, INTRO.id)
    qtbot.keyClick(player.waveform_bar, Qt.Key.Key_Down)
    qtbot.keyClick(player.waveform_bar, Qt.Key.Key_Down)
    assert strip.cue_list.currentData() == NEW_A.id
    qtbot.keyClick(player.waveform_bar, Qt.Key.Key_Up)
    assert strip.cue_list.currentData() == SAVED_A.id


def test_waveform_takes_tab_focus(parts: Parts) -> None:
    """Tab reaches the waveform only while the cue controls are open."""
    _strip, player, _repository = parts
    bar = player.waveform_bar
    assert bar.focusPolicy() == Qt.FocusPolicy.StrongFocus
    assert bar.accessibleName() == "Waveform with cues"
    assert "Arrow keys" in bar.accessibleDescription()
    player.cue_review_button.click()
    assert bar.focusPolicy() == Qt.FocusPolicy.NoFocus


def test_locked_strip_ignores_arrows(qtbot: QtBot, parts: Parts) -> None:
    """A running batch turns the arrow keys off."""
    strip, player, _repository = parts
    select_cue(strip, SAVED_A.id)
    strip.set_edits_locked(True)
    qtbot.keyClick(player.waveform_bar, Qt.Key.Key_Right)
    assert strip.cues == CUES


def test_each_edit_is_announced(parts: Parts, monkeypatch: pytest.MonkeyPatch) -> None:
    """A screen reader hears the new counts after an edit."""
    strip, _player, _repository = parts
    spoken: list[str] = []

    def record(_widget: QWidget, text: str) -> None:
        spoken.append(text)

    monkeypatch.setattr(cue_review_module, "announce", record)
    select_cue(strip, NEW_A.id)
    strip.reject_button.click()
    assert spoken == ["2 saved, 2 suggested. Unsaved changes."]


def test_controls_describe_themselves(parts: Parts) -> None:
    """The strip, each list entry, and an unusable beat button state their meaning in words."""
    strip, _player, _repository = parts
    assert strip.accessibleName() == "Cue controls"
    spoken = strip.cue_list.itemData(2, Qt.ItemDataRole.AccessibleTextRole)
    assert spoken == "Suggested hot cue A, 0:10.000"
    assert strip.later_button.accessibleDescription() == "This track has no BPM yet."


def test_preview_summarizes_outcome(qtbot: QtBot) -> None:
    """The preview states the counts above the list, with the removed saved cues."""
    dialog = BulkAcceptDialog(plan_bulk_accept(CUES))
    qtbot.addWidget(dialog)
    summary = "Adds 2 cues. Removes 1 saved cue. Keeps 1 cue for review."
    assert dialog.summary_label.text() == summary
    assert dialog.accessibleDescription() == summary


def test_empty_track_names_next_step(qtbot: QtBot, tmp_path: Path) -> None:
    """A track without cues says how to place the first one."""
    strip, _player, _repository = build_cue_strip(qtbot, tmp_path, CueSet())
    assert strip.status_label.text() == "No cues yet. Add cue places one at the playhead."


def test_flag_answers_before_repaint(qtbot: QtBot, parts: Parts) -> None:
    """A click right after an edit finds the flag at its new place."""
    strip, player, _repository = parts
    bar = player.waveform_bar
    select_cue(strip, INTRO.id)
    strip.delete_button.click()
    x = round(SAVED_A.position_seconds * bar.width() / TRACK_SECONDS)
    select_cue(strip, NEW_A.id)
    qtbot.mouseClick(bar, Qt.MouseButton.LeftButton, pos=QPoint(x + 5, 5))
    assert strip.cue_list.currentData() == SAVED_A.id
    assert player.current_position_sec == 0.0


def test_bulk_accept_continues_draft(parts: Parts) -> None:
    """Accept all works on top of an unsaved accept, and the library gets one cue per pad."""
    strip, _player, repository = parts
    select_cue(strip, NEW_A.id)
    strip.accept_button.click()

    def confirm() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, BulkAcceptDialog)
        dialog.accept_button.click()

    QTimer.singleShot(0, confirm)
    strip.accept_all_button.click()
    strip.save_button.click()
    assert repository.get_cues(FILE_ID) == CueSet((INTRO, NEW_MEMORY, LATE_A))


def test_file_tag_enables_nudge(parts: Parts) -> None:
    """A BPM that only the file tag holds turns the beat buttons on."""
    strip, _player, repository = parts
    asset = repository.get_file_by_id(FILE_ID)
    assert asset is not None
    asset.original_tags = {"standard_tags": {FieldName.BPM.value: "120"}}
    repository.upsert_file_asset(asset)
    strip.refresh()
    assert strip.later_button.isEnabled()
