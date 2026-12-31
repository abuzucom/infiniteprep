"""Tests for the safe format, the players, and the warning answers in Settings."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGroupBox

from infiniteprep.adapters.transcoder.safe_transcoder import TranscodePreset
from infiniteprep.config.settings import SAFE_FORMAT_CHOICE, AppSettings, SettingsManager
from infiniteprep.domain.device_profiles import DeviceTarget
from infiniteprep.ui import accessible_names
from infiniteprep.ui.settings.transcode import TranscodeTab


@pytest.fixture
def open_tab(qtbot: Any) -> Any:
    """Return a function that builds the tab from settings."""

    def build(**values: Any) -> TranscodeTab:
        tab = TranscodeTab(AppSettings(**values))
        qtbot.addWidget(tab)
        return tab

    return build


def test_default_preset_stays_automatic(open_tab: Any) -> None:
    """A new library keeps the automatic XDJ format and ticks no player."""
    tab = open_tab()
    assert tab.transcode_preset_combo.currentData() == TranscodePreset.XDJ_LOSSLESS_AUTO.value
    assert not any(box.isChecked() for box in tab.target_checkboxes.values())
    settings = AppSettings()
    tab.apply_to(settings)
    assert settings == AppSettings()


def test_tab_round_trips_choices(open_tab: Any, tmp_path: Path) -> None:
    """The safe format, two players, and one warning answer survive a restart."""
    tab = open_tab()
    combo = tab.transcode_preset_combo
    combo.setCurrentIndex(combo.findData(SAFE_FORMAT_CHOICE))
    tab.target_checkboxes[DeviceTarget.CDJ_3000].setChecked(True)
    tab.target_checkboxes[DeviceTarget.XDJ_RX3].setChecked(True)
    answer = tab.answer_combos["lossy_to_lossy_answer"]
    answer.setCurrentIndex(answer.findData("leave_out"))
    settings = AppSettings()
    tab.apply_to(settings)
    SettingsManager(tmp_path / "settings.json").save(settings)

    stored = SettingsManager(tmp_path / "settings.json").load()
    assert stored.transcode_preset == SAFE_FORMAT_CHOICE
    assert stored.transcode_targets == "xdj_rx3,cdj_3000"
    assert stored.lossy_to_lossy_answer == "leave_out"
    reopened = open_tab(
        transcode_preset=stored.transcode_preset,
        transcode_targets=stored.transcode_targets,
        lossy_to_lossy_answer=stored.lossy_to_lossy_answer,
    )
    assert reopened.transcode_preset_combo.currentData() == SAFE_FORMAT_CHOICE
    ticked = [target for target, box in reopened.target_checkboxes.items() if box.isChecked()]
    assert ticked == [DeviceTarget.XDJ_RX3, DeviceTarget.CDJ_3000]
    assert reopened.answer_combos["lossy_to_lossy_answer"].currentData() == "leave_out"
    assert reopened.answer_combos["lossless_to_lossy_answer"].currentData() == "ask"


def test_note_follows_ticked_players(open_tab: Any) -> None:
    """The note names the safe format, and names the player that blocks it."""
    tab = open_tab()
    assert "FLAC, up to 48 kHz and 24-bit" in tab.safe_format_note.text()
    tab.target_checkboxes[DeviceTarget.CDJ_3000].setChecked(True)
    assert "FLAC, up to 96 kHz and 24-bit" in tab.safe_format_note.text()
    tab.target_checkboxes[DeviceTarget.TRAKTOR_PRO_4].setChecked(True)
    assert "Traktor Pro 4" in tab.safe_format_note.text()
    assert "up to" not in tab.safe_format_note.text()


def test_note_names_ignored_list(open_tab: Any) -> None:
    """The note says that a fixed format ignores the ticked players."""
    tab = open_tab(transcode_preset=SAFE_FORMAT_CHOICE)
    assert "ignores this list" not in tab.safe_format_note.text()
    combo = tab.transcode_preset_combo
    combo.setCurrentIndex(combo.findData("MP3_320_CBR"))
    assert "ignores this list" in tab.safe_format_note.text()


def test_new_controls_have_names(open_tab: Any) -> None:
    """A screen reader names each new control, and the keyboard reaches it."""
    tab = open_tab()
    boxes = list(tab.target_checkboxes.values())
    combos = list(tab.answer_combos.values())
    labels = [tab.form.labelForField(combo) for combo in combos]
    assert [box.text() for box in boxes] == [
        "Traktor Pro 4",
        "XDJ-RX3",
        "CDJ-3000",
        "Serato DJ Pro",
        "djay Pro",
        "CDJ-3000X",
    ]
    assert [label.text() for label in labels] == [
        "Lossless to MP3:",
        "MP3, M4A, or Ogg to MP3:",
        "MP3, M4A, or Ogg to lossless:",
    ]
    # The open list of a combo box is a window of its own, so it needs the name too.
    names = [label.text().removesuffix(":") for label in labels]
    assert [combo.view().accessibleName() for combo in combos] == names
    assert {box.parentWidget().accessibleName() for box in boxes} == {"Players and apps"}
    # Qt reads the buddy label of a list to a screen reader.
    assert [label.buddy() for label in labels] == combos
    assert all(control.focusPolicy() & Qt.FocusPolicy.TabFocus for control in [*boxes, *combos])


def test_tick_announces_safe_format(open_tab: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A screen reader hears the new note after a tick, and nothing while the tab opens."""
    spoken: list[str] = []
    monkeypatch.setattr(
        accessible_names.QAccessible,
        "updateAccessibility",
        lambda event: spoken.append(event.message()),
    )
    tab = open_tab(transcode_targets="xdj_rx3")
    assert spoken == []
    tab.target_checkboxes[DeviceTarget.TRAKTOR_PRO_4].setChecked(True)
    assert spoken == [tab.safe_format_note.text()]
    assert "Traktor Pro 4" in spoken[0]
    # A screen reader reads the group name and the note once on entry to the list.
    [group] = {box.parentWidget() for box in tab.target_checkboxes.values()}
    assert isinstance(group, QGroupBox)
    assert group.title() == "Players and apps"
    assert group.accessibleDescription() == tab.safe_format_note.text()
    assert {box.accessibleDescription() for box in tab.target_checkboxes.values()} == {""}


def test_format_change_announces_note(open_tab: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A new transcode format speaks the note that it changes."""
    tab = open_tab(transcode_targets="xdj_rx3")
    spoken: list[str] = []
    monkeypatch.setattr(
        accessible_names.QAccessible,
        "updateAccessibility",
        lambda event: spoken.append(event.message()),
    )
    combo = tab.transcode_preset_combo
    combo.setCurrentIndex(combo.findData(SAFE_FORMAT_CHOICE))
    assert spoken == [tab.safe_format_note.text()]
    assert "ignores this list" not in spoken[0]


def test_unknown_answer_falls_back(tmp_path: Path) -> None:
    """A damaged stored answer asks again."""
    path = tmp_path / "settings.json"
    path.write_text('{"lossy_to_lossy_answer": "always"}', encoding="utf-8")
    assert SettingsManager(path).load().lossy_to_lossy_answer == "ask"
