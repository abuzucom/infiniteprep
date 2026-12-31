"""Read and store the approved export mappings of each exporter version (D169, D170)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import astuple
from typing import TYPE_CHECKING

from infiniteprep.domain.export_mappings import ExporterKey, ValueMapping

if TYPE_CHECKING:
    from infiniteprep.db.repositories import Repository


class ExportMappingRepository:
    """Keep approvals apart per exporter, exporter version, and destination profile."""

    def __init__(self, repository: Repository) -> None:
        self._repository = repository

    def list_approved(self, key: ExporterKey) -> frozenset[ValueMapping]:
        """Return every mapping the DJ approved for this exporter version and profile."""
        rows = self._repository.db.connect().execute(
            "SELECT field_name, source_value, target_value FROM export_mappings "
            "WHERE exporter = ? AND exporter_version = ? AND destination_profile = ?",
            astuple(key),
        )
        return frozenset(
            ValueMapping(row["field_name"], row["source_value"], row["target_value"])
            for row in rows
        )

    def approve(self, key: ExporterKey, mappings: Iterable[ValueMapping]) -> None:
        """Store the approvals in one transaction. A new target replaces the earlier one.

        The method opens its own Repository.batch(). Call it outside any open batch.
        """
        with self._repository.batch(immediate=True):
            now = self._repository._now_text()
            self._repository.db.connect().executemany(
                "INSERT INTO export_mappings (exporter, exporter_version, destination_profile, "
                "field_name, source_value, target_value, approved_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(exporter, exporter_version, destination_profile, field_name, "
                "source_value) DO UPDATE SET target_value = excluded.target_value, "
                "approved_at = excluded.approved_at",
                ((*astuple(key), *astuple(mapping), now) for mapping in mappings),
            )
