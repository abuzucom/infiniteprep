"""Tests for the format choice and the quality warnings ahead of a transcode batch."""

from __future__ import annotations

import errno
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QInputDialog, QLabel, QMessageBox

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.adapters.transcoder.safe_transcoder import SafeTranscoderAdapter
from infiniteprep.config.settings import SAFE_FORMAT_CHOICE, AppSettings, SettingsManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.device_profiles import DeviceCodec, SafeFilePolicy, SafeFormat
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.transcode_batch import TranscodeBatchSummary
from infiniteprep.ui import conversion_dialogs
from infiniteprep.ui.action_handlers import run_transcode_with_confirmation
from tests.fixtures.memory_repository import build_memory_repository

RATE = 44_100
CONVERT = "Convert anyway"
LEAVE_OUT = "Leave these files out"


class DialogDriver:
    """Answers each real message box by button label and records its text."""

    def __init__(self, *answers: tuple[str, bool]) -> None:
        """Store one (button label, tick the checkbox) answer per expected box."""
        self.answers = list(answers)
        self.texts: list[str] = []

    def run_box(self, box: QMessageBox) -> int:
        """Record the text, then click the next answer. A plain OK box needs no answer."""
        self.texts.append(box.text())
        if box.standardButtons() == QMessageBox.StandardButton.Ok:
            return int(QMessageBox.StandardButton.Ok)
        label, tick = self.answers.pop(0)
        if box.checkBox() is not None:
            box.checkBox().setChecked(tick)
        [button] = [item for item in box.buttons() if item.text().replace("&", "") == label]
        button.click()
        return int(box.standardButton(button).value)


@pytest.fixture
def drive(monkeypatch: pytest.MonkeyPatch, qtbot: Any) -> Callable[..., DialogDriver]:
    """Return a function that answers the next message boxes."""

    def install(*answers: tuple[str, bool]) -> DialogDriver:
        driver = DialogDriver(*answers)

        def run_box(box: QMessageBox) -> int:
            """Hand the box over. A plain function binds to QMessageBox as a method."""
            return driver.run_box(box)

        monkeypatch.setattr(QMessageBox, "exec", run_box)
        return driver

    return install


@pytest.fixture
def crate(tmp_path: Path) -> tuple[Repository, list[str]]:
    """Import one WAV and one MP3, and return their identifiers in that order."""
    folder = tmp_path / "crate"
    folder.mkdir()
    tone = 0.5 * np.sin(2 * np.pi * 220 * np.arange(RATE) / RATE)
    paths = [folder / "lossless.wav", folder / "lossy.mp3"]
    sf.write(str(paths[0]), tone, RATE, subtype="PCM_24")
    sf.write(str(paths[1]), tone, RATE, format="MP3")
    repo = build_memory_repository()
    report = ImportService(repo, MetadataTagAdapter()).import_paths(paths)
    by_name = {Path(asset.current_path).name: asset.id for asset in report.imported_files}
    return repo, [by_name[path.name] for path in paths]


def run_batch(
    tmp_path: Path, crate: tuple[Repository, list[str]], manager: SettingsManager
) -> TranscodeBatchSummary | None:
    """Run the transcode action on both files on the calling thread."""
    repo, file_ids = crate
    transcoder = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups")
    summary = run_transcode_with_confirmation(None, repo, transcoder, file_ids, manager)
    assert summary is None or isinstance(summary, TranscodeBatchSummary)
    return summary


def store_settings(tmp_path: Path, **values: Any) -> SettingsManager:
    """Save settings to a new file and return their manager."""
    manager = SettingsManager(tmp_path / "settings.json")
    manager.save(AppSettings(**values))
    return manager


def output_names(summary: TranscodeBatchSummary | None) -> list[str]:
    """Return the name of each output file."""
    assert summary is not None
    assert summary.failures == {}
    return [result.output_path.name for result in summary.results]


def test_safe_choice_writes_flac(tmp_path: Path, crate: Any, drive: Any) -> None:
    """With no player ticked, both files become FLAC after one warning."""
    manager = store_settings(tmp_path, transcode_preset=SAFE_FORMAT_CHOICE)
    driver = drive((CONVERT, False), ("Yes", False))

    assert output_names(run_batch(tmp_path, crate, manager)) == [
        "lossless_XDJ.flac",
        "lossy_XDJ.flac",
    ]
    assert "lossy.mp3" in driver.texts[0]
    assert "lossless.wav" not in driver.texts[0]
    assert "to FLAC, up to 48 kHz and 24-bit" in driver.texts[1]


def test_leave_out_skips_warned_files(tmp_path: Path, crate: Any, drive: Any) -> None:
    """Leaving the warned files out converts the rest."""
    manager = store_settings(tmp_path, transcode_preset=SAFE_FORMAT_CHOICE)
    driver = drive((LEAVE_OUT, False), ("Yes", False))

    assert output_names(run_batch(tmp_path, crate, manager)) == ["lossless_XDJ.flac"]
    assert "1 file(s) stay as they are" in driver.texts[1]


def test_cancel_warning_writes_nothing(tmp_path: Path, crate: Any, drive: Any) -> None:
    """Cancel on a warning ends the action and stores no answer."""
    manager = store_settings(tmp_path, transcode_preset="MP3_320_CBR")
    drive(("Cancel", True))

    assert run_batch(tmp_path, crate, manager) is None
    assert len(list((tmp_path / "crate").iterdir())) == 2
    assert manager.load() == AppSettings(transcode_preset="MP3_320_CBR")


@pytest.mark.parametrize(
    "case",
    [
        ("MP3_320_CBR", 0, "lossless_to_lossy_answer"),
        ("MP3_320_CBR", 1, "lossy_to_lossy_answer"),
        ("XDJ_LOSSLESS_AUTO", 0, "lossy_to_lossless_answer"),
    ],
)
def test_each_warning_remembers_alone(
    tmp_path: Path, crate: Any, drive: Any, case: tuple[str, int, str]
) -> None:
    """A remembered answer covers its own warning, after a restart too."""
    preset, position, name = case
    warning_count = 2 if preset == "MP3_320_CBR" else 1
    manager = store_settings(tmp_path, transcode_preset=preset)
    answers = [(CONVERT, index == position) for index in range(warning_count)]
    drive(*answers, ("Yes", False))
    first_outputs = output_names(run_batch(tmp_path, crate, manager))
    assert len(first_outputs) == 2
    # A second batch refuses to overwrite the outputs of the first one.
    for output_name in first_outputs:
        (tmp_path / "crate" / output_name).unlink()

    restarted = SettingsManager(tmp_path / "settings.json")
    assert restarted.load() == AppSettings(transcode_preset=preset, **{name: "convert"})
    second = drive(*[(CONVERT, False)] * (warning_count - 1), ("Yes", False))
    assert len(output_names(run_batch(tmp_path, crate, restarted))) == 2
    assert second.answers == []


def test_refused_batch_stores_nothing(tmp_path: Path, crate: Any, drive: Any) -> None:
    """No on the final confirmation drops a ticked answer."""
    manager = store_settings(tmp_path)
    drive((CONVERT, True), ("No", False))

    assert run_batch(tmp_path, crate, manager) is None
    assert manager.load() == AppSettings()


@pytest.mark.parametrize("saved", [False, True])
def test_confirmation_names_saved_answer(
    tmp_path: Path, crate: Any, drive: Any, saved: bool
) -> None:
    """The confirmation blames a saved answer only for the files that it left out."""
    answers = [("No", False)] if saved else [(LEAVE_OUT, False), ("No", False)]
    driver = drive(*answers)
    manager = store_settings(tmp_path, lossy_to_lossless_answer="leave_out" if saved else "ask")

    assert run_batch(tmp_path, crate, manager) is None
    assert "stay as they are" in driver.texts[-1]
    assert ("A saved answer left files out" in driver.texts[-1]) is saved


def test_remembered_leave_out_applies(tmp_path: Path, crate: Any, drive: Any) -> None:
    """A stored leave-out answer skips its files without a question."""
    manager = store_settings(tmp_path, lossy_to_lossless_answer="leave_out")
    driver = drive(("Yes", False))

    assert output_names(run_batch(tmp_path, crate, manager)) == ["lossless_XDJ.wav"]
    assert "1 file(s) stay as they are:\n- lossy.mp3" in driver.texts[0]


def test_nothing_left_shows_message(tmp_path: Path, crate: Any, drive: Any) -> None:
    """Stored answers that leave out every file end with an explanation."""
    manager = store_settings(
        tmp_path,
        transcode_preset="MP3_320_CBR",
        lossless_to_lossy_answer="leave_out",
        lossy_to_lossy_answer="leave_out",
    )
    driver = drive()

    assert run_batch(tmp_path, crate, manager) is None
    assert len(driver.texts) == 1
    assert "Settings" in driver.texts[0]


@pytest.mark.parametrize("remember", [False, True])
def test_leaving_everything_out_explains(
    tmp_path: Path, crate: Any, drive: Any, remember: bool
) -> None:
    """Answers that leave out every file never end the action in silence."""
    manager = store_settings(tmp_path, transcode_preset="MP3_320_CBR")
    driver = drive((LEAVE_OUT, remember), (LEAVE_OUT, remember))

    assert run_batch(tmp_path, crate, manager) is None
    assert "left out every file" in driver.texts[-1]
    assert len(driver.texts) == 3


@pytest.mark.parametrize("remember", [False, True])
def test_empty_batch_stores_nothing(tmp_path: Path, crate: Any, drive: Any, remember: bool) -> None:
    """A batch without files stores no ticked answer, and its message says so."""
    manager = store_settings(tmp_path, transcode_preset="MP3_320_CBR")
    driver = drive((LEAVE_OUT, remember), (LEAVE_OUT, False))

    assert run_batch(tmp_path, crate, manager) is None
    assert manager.load() == AppSettings(transcode_preset="MP3_320_CBR")
    assert ("will ask again" in driver.texts[-1]) is remember


def test_late_cancel_stores_nothing(tmp_path: Path, crate: Any, drive: Any) -> None:
    """Cancel on the second warning drops the remembered answer of the first."""
    manager = store_settings(tmp_path, transcode_preset="MP3_320_CBR")
    drive((CONVERT, True), ("Cancel", False))

    assert run_batch(tmp_path, crate, manager) is None
    assert manager.load() == AppSettings(transcode_preset="MP3_320_CBR")


def test_unsaved_answer_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, crate: Any, drive: Any
) -> None:
    """A full disk keeps the answer for this batch and says that the app asks again."""
    manager = store_settings(tmp_path)

    def refuse_write(_settings: AppSettings) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(manager, "_write_unlocked", refuse_write)
    driver = drive((CONVERT, True), ("Yes", False))

    assert len(output_names(run_batch(tmp_path, crate, manager))) == 2
    assert "couldn't be saved" in driver.texts[2]
    assert manager.load().lossy_to_lossless_answer == "ask"


def test_queue_label_names_safe_format(tmp_path: Path, crate: Any, drive: Any) -> None:
    """The queue and the confirmation name the safe format, not a preset."""
    manager = store_settings(
        tmp_path, transcode_preset=SAFE_FORMAT_CHOICE, lossy_to_lossless_answer="convert"
    )
    driver = drive(("Yes", False))
    labels: list[str] = []
    repo, file_ids = crate

    run_transcode_with_confirmation(
        None,
        repo,
        SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups"),
        file_ids,
        manager,
        queue_batch=lambda _kind, label, _body: labels.append(label),
    )

    assert labels == ["Transcode 2 file(s) to FLAC, up to 48 kHz and 24-bit"]
    assert "preset" not in driver.texts[0]


def test_blocked_players_explain_why(tmp_path: Path, crate: Any, drive: Any) -> None:
    """Traktor states no limits, so the action stops and names it."""
    manager = store_settings(
        tmp_path, transcode_preset=SAFE_FORMAT_CHOICE, transcode_targets="traktor_pro_4"
    )
    driver = drive()

    assert run_batch(tmp_path, crate, manager) is None
    assert len(driver.texts) == 1
    assert "Traktor Pro 4" in driver.texts[0]


@pytest.mark.parametrize(
    "case",
    [("AIFF", True, ".aiff"), ("WAV", True, ".wav"), ("AIFF", False, None)],
)
def test_rejected_flac_asks_for_format(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    crate: Any,
    drive: Any,
    case: tuple[str, bool, str | None],
) -> None:
    """Players without FLAC lead to a question that lists AIFF, then WAV, then MP3."""
    picked, accepted, expected = case
    rates, depths = frozenset({44_100, 48_000}), frozenset({16, 24})
    codecs = (DeviceCodec.MP3, DeviceCodec.WAV, DeviceCodec.AIFF)
    policy = SafeFilePolicy(tuple(SafeFormat(codec, rates, depths) for codec in codecs), ())
    monkeypatch.setattr(conversion_dialogs, "resolve_safe_file_policy", lambda _targets: policy)
    offered: list[list[str]] = []

    def answer_choice(dialog: QInputDialog) -> int:
        offered.append(dialog.comboBoxItems())
        dialog.setTextValue(next(item for item in offered[-1] if item.startswith(picked)))
        return int(accepted)

    monkeypatch.setattr(QInputDialog, "exec", answer_choice)
    manager = store_settings(
        tmp_path, transcode_preset=SAFE_FORMAT_CHOICE, lossy_to_lossless_answer="convert"
    )
    drive(("Yes", False))

    summary = run_batch(tmp_path, crate, manager)

    assert [[label.split(",")[0] for label in labels] for labels in offered] == [
        ["AIFF", "WAV", "MP3"]
    ]
    if expected is None:
        assert summary is None
    else:
        assert output_names(summary) == [f"lossless_XDJ{expected}", f"lossy_XDJ{expected}"]


def test_remember_box_has_name(tmp_path: Path, crate: Any, monkeypatch: Any, qtbot: Any) -> None:
    """The keyboard reaches the named checkbox of a warning, and Cancel is the default."""
    seen: list[tuple[str, bool, str]] = []

    def inspect_box(box: QMessageBox) -> int:
        remember = box.checkBox()
        reachable = bool(remember.focusPolicy() & Qt.FocusPolicy.TabFocus)
        default = box.standardButton(box.defaultButton()).name
        seen.append((remember.text(), reachable and remember.isEnabled(), default))
        return 0

    monkeypatch.setattr(QMessageBox, "exec", inspect_box)
    assert run_batch(tmp_path, crate, store_settings(tmp_path)) is None
    assert seen == [(conversion_dialogs.REMEMBER_LABEL, True, "Cancel")]


def test_format_question_has_label(
    tmp_path: Path, crate: Any, monkeypatch: Any, drive: Any
) -> None:
    """The real format list takes the keyboard focus and carries the question as its label."""
    rates, depths = frozenset({44_100, 48_000}), frozenset({16, 24})
    policy = SafeFilePolicy((SafeFormat(DeviceCodec.WAV, rates, depths),), ())
    monkeypatch.setattr(conversion_dialogs, "resolve_safe_file_policy", lambda _targets: policy)
    manager = store_settings(
        tmp_path, transcode_preset=SAFE_FORMAT_CHOICE, lossy_to_lossless_answer="convert"
    )
    drive(("No", False))
    labels: list[tuple[str, bool]] = []

    def inspect_question() -> None:
        dialog = QApplication.activeModalWidget()
        [question] = dialog.findChildren(QComboBox)
        [label] = [item for item in dialog.findChildren(QLabel) if item.buddy() is question]
        labels.append((label.text(), bool(question.focusPolicy() & Qt.FocusPolicy.TabFocus)))
        labels.append((question.view().accessibleName(), not question.isEditable()))
        dialog.reject()

    QTimer.singleShot(0, inspect_question)
    assert run_batch(tmp_path, crate, manager) is None
    assert labels == [(conversion_dialogs.FORMAT_QUESTION, True)] * 2


@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        (SAFE_FORMAT_CHOICE, "1 compressed file(s) will become FLAC."),
        ("XDJ_LOSSLESS_AUTO", "1 compressed file(s) will become WAV."),
    ],
)
def test_lossless_warning_names_format(
    tmp_path: Path, crate: Any, drive: Any, choice: str, expected: str
) -> None:
    """The warning about a lossless output names that output for each choice."""
    driver = drive(("Cancel", False))
    manager = store_settings(tmp_path, transcode_preset=choice)
    assert run_batch(tmp_path, crate, manager) is None
    assert driver.texts[0].startswith(expected)


def test_preset_advice_names_same_tab(tmp_path: Path, crate: Any, drive: Any) -> None:
    """The warning and the confirmation send the reader to the same place."""
    driver = drive((CONVERT, False), ("No", False))
    assert run_batch(tmp_path, crate, store_settings(tmp_path)) is None
    assert "Change the mode and preset in Settings > Transcode." in driver.texts[1]


def test_long_warning_details_every_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    """The warning lists ten names, and its details hold every name."""
    folder = tmp_path / "crate"
    folder.mkdir()
    names = [f"track_{index:02}.mp3" for index in range(conversion_dialogs.MAX_LISTED_FILES + 2)]
    # Each file differs in length, since the import refuses identical content.
    for index, name in enumerate(names):
        tone = 0.5 * np.sin(2 * np.pi * 220 * np.arange(RATE + index * RATE // 10) / RATE)
        sf.write(str(folder / name), tone, RATE, format="MP3")
    repo = build_memory_repository()
    report = ImportService(repo, MetadataTagAdapter()).import_paths([folder / n for n in names])
    file_ids = [asset.id for asset in report.imported_files]
    seen: list[tuple[str, str]] = []

    def inspect_box(box: QMessageBox) -> int:
        seen.append((box.text(), box.detailedText()))
        return 0

    monkeypatch.setattr(QMessageBox, "exec", inspect_box)
    assert run_batch(tmp_path, (repo, file_ids), store_settings(tmp_path)) is None
    [(text, details)] = seen
    assert "...and 2 more file(s)" in text
    assert sorted(details.splitlines()) == names


def test_replacement_always_asks(tmp_path: Path, crate: Any, drive: Any) -> None:
    """Remembered warnings never skip the question that names the replacement."""
    manager = store_settings(
        tmp_path,
        transcode_preset=SAFE_FORMAT_CHOICE,
        transcode_mode="in_place_backed_up",
        lossy_to_lossless_answer="convert",
    )
    driver = drive(("No", False))

    assert run_batch(tmp_path, crate, manager) is None
    assert "replaces each original file" in driver.texts[0]
    assert {path.name for path in (tmp_path / "crate").iterdir()} == {"lossless.wav", "lossy.mp3"}
    assert not (tmp_path / "backups").exists()
