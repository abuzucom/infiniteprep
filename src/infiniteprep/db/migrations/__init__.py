"""Numbered schema migrations tracked by SQLite user_version (D349)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final

from infiniteprep.db.migrations import (
    m0001_initial,
    m0002_collections,
    m0003_change_record_updated_at,
    m0004_library_import,
    m0005_saved_search,
    m0006_analysis_result_stale,
    m0007_change_record_status_index,
    m0008_beat_grids,
    m0009_edit_lifecycle,
    m0010_cues,
    m0011_export_mappings,
)


@dataclass(frozen=True)
class Migration:
    """One schema step.

    apply runs inside the runner's open transaction. It must not commit, and it must not call
    executescript(), since that commits the transaction. row_count_queries maps each table the
    step creates to a literal COUNT query that backup verification runs.
    """

    version: int
    apply: Callable[[sqlite3.Connection], None]
    row_count_queries: Mapping[str, str] = field(default_factory=dict)


# Append each new step with the next version number. The runner rejects gaps and reordering.
MIGRATIONS: Final[tuple[Migration, ...]] = (
    Migration(m0001_initial.VERSION, m0001_initial.apply, m0001_initial.ROW_COUNT_QUERIES),
    Migration(
        m0002_collections.VERSION, m0002_collections.apply, m0002_collections.ROW_COUNT_QUERIES
    ),
    Migration(
        m0003_change_record_updated_at.VERSION,
        m0003_change_record_updated_at.apply,
        m0003_change_record_updated_at.ROW_COUNT_QUERIES,
    ),
    Migration(
        m0004_library_import.VERSION,
        m0004_library_import.apply,
        m0004_library_import.ROW_COUNT_QUERIES,
    ),
    Migration(
        m0005_saved_search.VERSION, m0005_saved_search.apply, m0005_saved_search.ROW_COUNT_QUERIES
    ),
    Migration(
        m0006_analysis_result_stale.VERSION,
        m0006_analysis_result_stale.apply,
        m0006_analysis_result_stale.ROW_COUNT_QUERIES,
    ),
    Migration(
        m0007_change_record_status_index.VERSION,
        m0007_change_record_status_index.apply,
        m0007_change_record_status_index.ROW_COUNT_QUERIES,
    ),
    Migration(m0008_beat_grids.VERSION, m0008_beat_grids.apply, m0008_beat_grids.ROW_COUNT_QUERIES),
    Migration(
        m0009_edit_lifecycle.VERSION,
        m0009_edit_lifecycle.apply,
        m0009_edit_lifecycle.ROW_COUNT_QUERIES,
    ),
    Migration(m0010_cues.VERSION, m0010_cues.apply, m0010_cues.ROW_COUNT_QUERIES),
    Migration(
        m0011_export_mappings.VERSION,
        m0011_export_mappings.apply,
        m0011_export_mappings.ROW_COUNT_QUERIES,
    ),
)
LATEST_VERSION: Final[int] = MIGRATIONS[-1].version
ROW_COUNT_QUERIES: Final[Mapping[str, str]] = MappingProxyType(
    {
        table: query
        for migration in MIGRATIONS
        for table, query in migration.row_count_queries.items()
    }
)

__all__ = ["LATEST_VERSION", "MIGRATIONS", "ROW_COUNT_QUERIES", "Migration"]
