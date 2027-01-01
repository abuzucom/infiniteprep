"""An open cue strip shows the cues that a library import adds."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QDialog
from pytestqt.qtbot import QtBot

from infiniteprep.domain.models import CuePoint, CueSet
from infiniteprep.ui import main_window as main_window_module
from tests.unit.test_ui2_main_window_shell import build_window

SAVED = CuePoint(id="saved", position_seconds=0.1)
IMPORTED = CuePoint(id="imported", position_seconds=0.3)


def test_import_updates_open_strip(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The player can hold a track that no table row selects."""
    window, repository = build_window(qtbot, tmp_path, ("one.wav",))
    file_id = repository.list_files()[0].id
    repository.replace_cues(file_id, CueSet((SAVED,)))
    window.detail_panel.load_track_paused(file_id)
    window.detail_panel.audio_player.cue_review_button.click()
    assert window.cue_review.cues == CueSet((SAVED,))
    dialog = SimpleNamespace(exec=lambda: QDialog.DialogCode.Accepted, pending_result=object)
    # A search of the real drives would depend on the computer that runs the test.
    monkeypatch.setattr(main_window_module, "find_installed_libraries", lambda *_args: [])
    monkeypatch.setattr(main_window_module, "LibraryImportDialog", lambda *_a, **_k: dialog)
    after_import = CueSet((SAVED,), (IMPORTED,))
    window.library_import_service = SimpleNamespace(
        repo=repository,
        registry=SimpleNamespace(format_ids=lambda: ()),
        commit=lambda _result: repository.replace_cues(file_id, after_import),
    )
    window._trigger_import_library()
    assert window.cue_review.cues == after_import
