"""A preview refresh that fails leaves no outdated plan to save."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName
from infiniteprep.domain.ports import FileWritePlan
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.services.write_service import WriteService
from infiniteprep.ui.write_plan_dialog import WritePlanDialog
from tests.fixtures.audio_factory import create_wav_fixture

FAILED_STATUS = "Couldn't check the files. Choose Refresh to try again."


def test_failed_refresh_clears_plans(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A read error during Refresh drops the earlier plans, and Save writes nothing."""
    repository = Repository(DatabaseManager(":memory:"))
    tag_adapter = MetadataTagAdapter()
    track = create_wav_fixture(tmp_path / "crate" / "a.wav", tags={"artist": "Old"})
    [asset] = ImportService(repository, tag_adapter).import_paths([track]).imported_files
    ReviewService(repository).set_manual_field_value(asset.id, FieldName.ARTIST.value, "Sasha")
    service = WriteService(repository, tag_adapter, backup_dir=tmp_path / "backups")
    submitted: list[list[FileWritePlan]] = []
    dialog = WritePlanDialog(service, [asset.id], submit_plans=submitted.append)
    qtbot.addWidget(dialog)
    assert dialog.apply_btn.text() == "Save changes to 1 file"

    def fail_to_read(**_kwargs: Any) -> FileWritePlan:
        raise PermissionError("The file is locked.")

    monkeypatch.setattr(tag_adapter, "preview", fail_to_read)
    dialog.refresh_preview()

    assert "PermissionError: The file is locked." in caplog.text
    assert dialog.current_plans == []
    assert dialog.plan_tree.topLevelItemCount() == 0
    assert dialog.apply_btn.text() == "Save changes"
    assert dialog.status_label.text() == FAILED_STATUS
    dialog.execute_safe_writes()
    assert submitted == []
