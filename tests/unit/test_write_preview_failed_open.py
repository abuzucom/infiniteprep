"""Review changes opens with a message when its first check fails."""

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


def test_failed_first_check_opens(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The window opens with the failure message, and Refresh recovers the plans."""
    repository = Repository(DatabaseManager(":memory:"))
    tag_adapter = MetadataTagAdapter()
    track = create_wav_fixture(tmp_path / "crate" / "a.wav", tags={"artist": "Old"})
    [asset] = ImportService(repository, tag_adapter).import_paths([track]).imported_files
    ReviewService(repository).set_manual_field_value(asset.id, FieldName.ARTIST.value, "Sasha")
    service = WriteService(repository, tag_adapter, backup_dir=tmp_path / "backups")

    def fail_to_read(**_kwargs: Any) -> FileWritePlan:
        raise PermissionError("The file is locked.")

    with monkeypatch.context() as failing_read:
        failing_read.setattr(tag_adapter, "preview", fail_to_read)
        dialog = WritePlanDialog(service, [asset.id])
    qtbot.addWidget(dialog)

    assert dialog.status_label.text() == FAILED_STATUS
    assert dialog.current_plans == []
    assert "PermissionError: The file is locked." in caplog.text

    dialog.refresh_preview()

    assert len(dialog.current_plans) == 1
    assert dialog.apply_btn.text() == "Save changes to 1 file"
