"""Saved and candidate cues keep their names and colors in the library database (D340, D349)."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.migrations import MIGRATIONS, m0009_edit_lifecycle
from infiniteprep.db.migrations.backup import read_backup_version
from infiniteprep.db.migrations.runner import migrate_database
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cue_colors import HOT_CUE_COLOR_COUNT, CueColor, HotCueColor
from infiniteprep.domain.enums import CueKind, CueSource
from infiniteprep.domain.models import CuePoint, CueSet
from tests.fixtures.fake_edit_feature import FILE_ID, OTHER_FILE_ID, add_track
from tests.fixtures.memory_repository import build_memory_repository

PRIOR_VERSION = m0009_edit_lifecycle.VERSION
HOT_CUE = CuePoint(
    id="hot-a",
    position_seconds=12.345678901234567,
    kind=CueKind.HOT,
    slot=0,
    name="Drop \u266b",
    color=HotCueColor(9),
    source=CueSource.IMPORTED,
)
MEMORY_CUE = CuePoint(id="memory-1", position_seconds=0.0, name="Intro", color=CueColor.PINK)
PLAIN_CUE = CuePoint(id="memory-2", position_seconds=90.5)
CANDIDATE = CuePoint(
    id="candidate-1",
    position_seconds=64.25,
    kind=CueKind.HOT,
    slot=0,
    name="Breakdown",
    color=HotCueColor(62),
    source=CueSource.TEMPLATE,
)
FULL_SET = CueSet(saved=(MEMORY_CUE, HOT_CUE, PLAIN_CUE), candidates=(CANDIDATE,))
INSERT_CUE_SQL = (
    "INSERT INTO cues (file_id, id, state, position_seconds, kind, slot, color, source) "
    "VALUES (?, ?, 'saved', 1.0, ?, ?, ?, 'manual')"
)


@pytest.fixture
def repo() -> Repository:
    """Return a repository that holds two tracks and no cue."""
    repository = build_memory_repository()
    for file_id in (FILE_ID, OTHER_FILE_ID):
        add_track(repository, file_id)
    return repository


def test_cues_survive_restart(tmp_path: Path) -> None:
    """A reopened library returns each saved and candidate cue with its name and color."""
    library = tmp_path / "library.sqlite3"
    with DatabaseManager(library) as db:
        writer = Repository(db)
        add_track(writer, FILE_ID)
        writer.replace_cues(FILE_ID, FULL_SET)

    with DatabaseManager(library) as db:
        assert Repository(db).get_cues(FILE_ID) == FULL_SET


def test_every_color_reads_back(repo: Repository) -> None:
    """Each hot cue shade and each memory cue color returns exactly as stored."""
    hot_cues = [
        replace(HOT_CUE, id=f"hot-{code}", slot=code, color=HotCueColor(code))
        for code in range(1, HOT_CUE_COLOR_COUNT + 1)
    ]
    memory_cues = [replace(PLAIN_CUE, id=color.value, color=color) for color in CueColor]
    cues = CueSet(saved=(*hot_cues, *memory_cues))

    repo.replace_cues(FILE_ID, cues)

    assert repo.get_cues(FILE_ID) == cues


def test_model_rejects_unknown_color() -> None:
    """A color outside the palette never forms a cue."""
    with pytest.raises(ValueError, match="chartreuse"):
        replace(PLAIN_CUE, color="chartreuse")


@pytest.mark.parametrize(("cue", "color"), [(PLAIN_CUE, HotCueColor(1)), (HOT_CUE, CueColor.RED)])
def test_color_must_fit_kind(cue: CuePoint, color: CueColor | HotCueColor) -> None:
    """Neither cue kind takes a color from the set of the other kind."""
    with pytest.raises(ValueError, match=r"CueColor|hot cue color"):
        replace(cue, color=color)


@pytest.mark.parametrize(
    ("kind", "slot", "color"),
    [
        ("memory", None, "red"),
        ("memory", None, 0),
        ("memory", None, 9),
        ("memory", None, 2.5),
        ("hot", 0, 63),
        ("hot", None, 1),
        ("memory", 1, 1),
        ("hot", -1, None),
    ],
)
def test_database_rejects_bad_rows(
    repo: Repository, kind: str, slot: int | None, color: str | float | None
) -> None:
    """The table refuses a value that the app cannot read back."""
    conn = repo.db.connect()
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"), conn:
        conn.execute(INSERT_CUE_SQL, (FILE_ID, "bad", kind, slot, color))

    assert repo.get_cues(FILE_ID) == CueSet()


def test_replace_leaves_other_tracks(repo: Repository) -> None:
    """A write replaces the cues of one track. An empty set removes them."""
    repo.replace_cues(FILE_ID, FULL_SET)
    repo.replace_cues(OTHER_FILE_ID, FULL_SET)

    repo.replace_cues(FILE_ID, CueSet())

    assert repo.get_cues(FILE_ID) == CueSet()
    assert repo.get_cues(OTHER_FILE_ID) == FULL_SET


def test_failed_replace_keeps_cues(repo: Repository) -> None:
    """A write that fails halfway restores the cues and leaves no open transaction."""
    repo.replace_cues(FILE_ID, FULL_SET)
    conn = repo.db.connect()
    conn.execute(
        "CREATE TEMP TRIGGER stop_cue BEFORE INSERT ON cues WHEN NEW.id = 'memory-2' "
        "BEGIN SELECT RAISE(ABORT, 'stop'); END"
    )
    conn.commit()

    with pytest.raises(sqlite3.IntegrityError, match="stop"):
        repo.replace_cues(FILE_ID, CueSet(saved=(MEMORY_CUE, PLAIN_CUE)))

    assert not conn.in_transaction
    assert repo.get_cues(FILE_ID) == FULL_SET


def test_deleted_track_drops_cues(repo: Repository) -> None:
    """A removed library row takes its cues along."""
    repo.replace_cues(FILE_ID, FULL_SET)
    conn = repo.db.connect()
    with conn:
        conn.execute("DELETE FROM file_assets WHERE id = ?", (FILE_ID,))

    assert repo.get_cues(FILE_ID) == CueSet()


def test_new_candidates_keep_saved() -> None:
    """New candidates replace the earlier candidates and no saved cue."""
    fresh = replace(CANDIDATE, id="candidate-2")

    assert FULL_SET.with_candidates([fresh]) == CueSet(FULL_SET.saved, (fresh,))


def test_accept_replaces_same_slot() -> None:
    """An accepted hot cue takes its slot. Every other saved cue stays."""
    accepted = FULL_SET.accept_candidate(CANDIDATE.id)

    assert accepted == CueSet(saved=(MEMORY_CUE, CANDIDATE, PLAIN_CUE))


def test_accept_keeps_memory_cues() -> None:
    """An accepted memory cue joins the saved cues and replaces none."""
    candidate = CuePoint(id="candidate-3", position_seconds=MEMORY_CUE.position_seconds)

    accepted = CueSet(FULL_SET.saved, (candidate,)).accept_candidate(candidate.id)

    assert set(accepted.saved) == {*FULL_SET.saved, candidate}
    assert accepted.candidates == ()


def test_accept_needs_known_candidate() -> None:
    """A saved cue or an unknown ID is no candidate."""
    with pytest.raises(LookupError, match="candidate"):
        FULL_SET.accept_candidate(HOT_CUE.id)


@pytest.mark.parametrize(
    "build",
    [
        lambda: replace(PLAIN_CUE, id=""),
        lambda: replace(PLAIN_CUE, position_seconds=-0.1),
        lambda: replace(PLAIN_CUE, position_seconds=math.nan),
        lambda: replace(PLAIN_CUE, position_seconds=math.inf),
        lambda: replace(PLAIN_CUE, name=" "),
        lambda: replace(PLAIN_CUE, slot=0),
        lambda: replace(HOT_CUE, slot=None),
        lambda: replace(HOT_CUE, slot=-1),
        lambda: CueSet(saved=(PLAIN_CUE, PLAIN_CUE)),
        lambda: CueSet(saved=(PLAIN_CUE,), candidates=(PLAIN_CUE,)),
        lambda: CueSet(saved=(HOT_CUE, replace(HOT_CUE, id="hot-b"))),
    ],
)
def test_invalid_cue_values_raise(build: Callable[[], object]) -> None:
    """Positions, names, slots, and IDs outside their rules never form a cue."""
    with pytest.raises(ValueError, match="cue"):
        build()


def test_prior_library_gains_cue_storage(tmp_path: Path) -> None:
    """A version 9 library keeps its track, gets a backup, and accepts cues."""
    library = tmp_path / "library.sqlite3"
    with closing(sqlite3.connect(library)) as conn:
        migrate_database(conn, None, migrations=MIGRATIONS[:PRIOR_VERSION])
        with conn:
            conn.execute(
                "INSERT INTO file_assets (id, current_path, original_path, file_size, "
                "content_hash, format, import_batch_id, imported_at) "
                "VALUES (?, '/music/a.wav', '/music/a.wav', 1, 'hash', 'wav', 'batch', "
                "'2026-12-30T10:00:00.000000+00:00')",
                (FILE_ID,),
            )

    with DatabaseManager(library) as db:
        repository = Repository(db)
        repository.replace_cues(FILE_ID, FULL_SET)
        assert repository.get_cues(FILE_ID) == FULL_SET
        assert repository.get_file_by_id(FILE_ID) is not None

    assert read_backup_version(library) == PRIOR_VERSION
