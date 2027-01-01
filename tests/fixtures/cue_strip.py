"""A cue strip over a player and an in-memory library, for the cue review tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cue_colors import CueColor, HotCueColor
from infiniteprep.domain.enums import CueKind
from infiniteprep.domain.models import CuePoint, CueSet
from infiniteprep.ui.audio_player import AudioPreviewWidget
from infiniteprep.ui.cue_review import CueReviewStrip
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.fake_edit_feature import FILE_ID, add_track
from tests.fixtures.memory_repository import build_memory_repository
from tests.fixtures.memory_settings import MemorySettingsManager

TRACK_SECONDS = 20.0
PLAYER_WIDTH = 1000
PLAYER_HEIGHT = 300
INTRO = CuePoint(id="intro", position_seconds=2, name="Intro", color=CueColor.GREEN)
SAVED_A = CuePoint(
    id="saved-a", position_seconds=6, kind=CueKind.HOT, slot=0, color=HotCueColor(42)
)
NEW_A = CuePoint(id="new-a", position_seconds=10, kind=CueKind.HOT, slot=0)
NEW_MEMORY = CuePoint(id="new-memory", position_seconds=14)
LATE_A = CuePoint(id="late-a", position_seconds=18, kind=CueKind.HOT, slot=0)
CUES = CueSet(saved=(INTRO, SAVED_A), candidates=(NEW_A, NEW_MEMORY, LATE_A))


def build_cue_strip(
    qtbot: Any, tmp_path: Path, cues: CueSet = CUES, **player_options: Any
) -> tuple[CueReviewStrip, AudioPreviewWidget, Repository]:
    """Show an open strip for one track with stored cues."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    repository.replace_cues(FILE_ID, cues)
    player = AudioPreviewWidget(settings_manager=MemorySettingsManager(), **player_options)
    qtbot.addWidget(player)
    strip = CueReviewStrip(repository, player)
    player.cue_review_toggled.connect(strip.set_open)
    player.attach_cue_review(strip)
    player.load_file(create_wav_fixture(tmp_path / "track.wav", duration_sec=TRACK_SECONDS))
    strip.show_track(FILE_ID)
    player.resize(PLAYER_WIDTH, PLAYER_HEIGHT)
    player.show()
    qtbot.waitExposed(player)
    player.cue_review_button.click()
    return strip, player, repository


def select_cue(strip: CueReviewStrip, cue_id: str) -> None:
    """Pick a cue in the list, as a user does."""
    row = strip.cue_list.findData(cue_id)
    assert row >= 0, cue_id
    strip.cue_list.setCurrentIndex(row)
