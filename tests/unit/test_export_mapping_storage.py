"""Approved value mappings persist per exporter version and destination profile (D168 to D170)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.migrations import MIGRATIONS, ROW_COUNT_QUERIES, m0011_export_mappings
from infiniteprep.db.migrations.backup import read_backup_version
from infiniteprep.db.migrations.runner import migrate_database
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.export_mappings import ExporterKey, ValueMapping

PRIOR_VERSION = m0011_export_mappings.VERSION - 1
KEY = ExporterKey("fake-exporter", "1.0", "fake-profile")
MAPPING = ValueMapping("hot_cue_color", "Color 9", "Red")


def test_approval_survives_restart(tmp_path: Path) -> None:
    """A library from the prior version stores an approval that a new start reads."""
    db_path = tmp_path / "library.sqlite3"
    with closing(sqlite3.connect(db_path)) as conn:
        migrate_database(conn, None, migrations=MIGRATIONS[:PRIOR_VERSION])
    with DatabaseManager(db_path) as database:
        Repository(database).export_mappings.approve(KEY, [MAPPING])
    # The next successful start removes the backup.
    assert read_backup_version(db_path) == PRIOR_VERSION

    with DatabaseManager(db_path) as database:
        assert Repository(database).export_mappings.list_approved(KEY) == {MAPPING}

    assert "export_mappings" in ROW_COUNT_QUERIES


@pytest.mark.parametrize(
    "other",
    [
        replace(KEY, exporter="other-exporter"),
        replace(KEY, exporter_version="1.1"),
        replace(KEY, destination_profile="other-profile"),
    ],
)
def test_approval_stays_with_key(tmp_path: Path, other: ExporterKey) -> None:
    """Another exporter, version, or profile needs its own approval."""
    with DatabaseManager(tmp_path / "library.sqlite3") as database:
        mappings = Repository(database).export_mappings
        mappings.approve(KEY, [MAPPING])

        assert mappings.list_approved(other) == frozenset()


def test_new_target_replaces_old(tmp_path: Path) -> None:
    """One source value has one approved target."""
    changed = replace(MAPPING, target_value="Orange")
    with DatabaseManager(tmp_path / "library.sqlite3") as database:
        mappings = Repository(database).export_mappings
        mappings.approve(KEY, [MAPPING])
        mappings.approve(KEY, [changed, changed])

        assert mappings.list_approved(KEY) == {changed}


def test_failed_approval_stores_nothing(tmp_path: Path) -> None:
    """An error partway leaves none of the mappings of that call."""

    def broken_mappings() -> object:
        yield MAPPING
        raise OSError("The list ended early.")

    with DatabaseManager(tmp_path / "library.sqlite3") as database:
        mappings = Repository(database).export_mappings
        with pytest.raises(OSError, match="ended early"):
            mappings.approve(KEY, broken_mappings())

        assert mappings.list_approved(KEY) == frozenset()


@pytest.mark.parametrize("blank", ["", " \t"])
def test_blank_text_is_refused(blank: str) -> None:
    """A blank part cannot name a value or an exporter."""
    with pytest.raises(ValueError, match="blank"):
        ValueMapping("hot_cue_color", blank, "Red")
    with pytest.raises(ValueError, match="blank"):
        ExporterKey("fake-exporter", blank, "fake-profile")
