"""Format choice and quality warnings that a transcode batch asks before it starts (D219)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QInputDialog, QMessageBox, QPushButton, QWidget

from infiniteprep.adapters.transcoder.safe_transcoder import TranscodePreset
from infiniteprep.config.settings import (
    LOSS_ANSWER_ASK,
    LOSS_ANSWER_CONVERT,
    LOSS_ANSWER_LEAVE_OUT,
    SAFE_FORMAT_CHOICE,
    AppSettings,
    SettingsManager,
    split_transcode_targets,
)
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.conversion_choice import (
    ConversionLoss,
    list_blocking_names,
    list_format_choices,
    pick_preferred_format,
)
from infiniteprep.domain.device_profiles import (
    DeviceCodec,
    SafeFormat,
    resolve_safe_file_policy,
)
from infiniteprep.services.transcode_batch import PRESET_OUTPUTS, group_files_by_loss
from infiniteprep.ui.accessible_names import name_combo_box

logger = logging.getLogger(__name__)

ShowMessage = Callable[[QWidget | None, QMessageBox.Icon, str, str], None]

MAX_LISTED_FILES: Final[int] = 10
HERTZ_PER_KILOHERTZ: Final[int] = 1000
FORMAT_QUESTION: Final[str] = (
    "Your players and apps don't all play FLAC. Pick a format they all play:"
)
BLOCKED_ADVICE: Final[str] = (
    "Change your players and apps, or pick another format, in Settings > Transcode."
)
NOTHING_LEFT_TEXT: Final[str] = (
    "Your answers left out every file, so there is nothing to transcode. You can change saved "
    "answers in Settings > Transcode."
)
NOT_KEPT_TEXT: Final[str] = "Because nothing was transcoded, InfinitePrep will ask again next time."
NOT_SAVED_TEXT: Final[str] = (
    "Your answer applies now, but it couldn't be saved. InfinitePrep will ask again next time. "
    "Check that the settings folder is writable."
)
SAVED_LEFT_OUT_TEXT: Final[str] = (
    "A saved answer left files out. You can reset it in Settings > Transcode."
)
CONVERT_LABEL: Final[str] = "Convert anyway"
LEAVE_OUT_LABEL: Final[str] = "Leave these files out"
REMEMBER_LABEL: Final[str] = (
    "Don't ask again for files like these. You can reset this in Settings > Transcode."
)
# The settings field that remembers the answer to each warning.
ANSWER_SETTINGS: Final[dict[ConversionLoss, str]] = {
    ConversionLoss.LOSSLESS_TO_LOSSY: "lossless_to_lossy_answer",
    ConversionLoss.LOSSY_TO_LOSSY: "lossy_to_lossy_answer",
    ConversionLoss.LOSSY_TO_LOSSLESS: "lossy_to_lossless_answer",
}
LOSS_TEXTS: Final[dict[ConversionLoss, str]] = {
    ConversionLoss.LOSSLESS_TO_LOSSY: (
        "{count} lossless file(s) will become MP3. MP3 removes audio detail, and converting "
        "back later doesn't restore it."
    ),
    ConversionLoss.LOSSY_TO_LOSSY: (
        "{count} compressed file(s) will be compressed again as MP3. Each round lowers the "
        "sound quality."
    ),
    ConversionLoss.LOSSY_TO_LOSSLESS: (
        "{count} compressed file(s) will become {output}. The new files are larger, but "
        "they won't sound better than the originals."
    ),
}


@dataclass(frozen=True)
class ConversionPlan:
    """The files a batch converts, the files it leaves out, its safe format, and new answers.

    The caller stores remembered after the user confirms the batch. saved_left_out states
    that an answer from the settings left files out.
    """

    file_ids: list[str]
    left_out_names: tuple[str, ...] = ()
    safe_format: SafeFormat | None = None
    saved_left_out: bool = False
    remembered: dict[str, str] = field(default_factory=dict)


@dataclass
class _LossAnswers:
    """The answers to the quality warnings of one batch."""

    left_out: list[ConversionLoss] = field(default_factory=list)
    saved_left_out: bool = False
    remembered: dict[str, str] = field(default_factory=dict)


def describe_safe_format(safe_format: SafeFormat) -> str:
    """Return the format name with its limits, or its bitrate for MP3."""
    name = safe_format.codec.value.upper()
    if safe_format.codec is DeviceCodec.MP3:
        return f"{name}, 320 kbps"
    kilohertz = safe_format.max_sample_rate_hz / HERTZ_PER_KILOHERTZ
    return f"{name}, up to {kilohertz:g} kHz and {safe_format.max_bit_depth}-bit"


def describe_blocked_targets(targets: list[str]) -> str:
    """Return a short reason why no safe format remains for the selected targets."""
    names = list_blocking_names(targets)
    if not names:
        return "No safe format. " + " ".join(resolve_safe_file_policy(targets).warnings)
    return f"No safe format. No published sample rate or bit depth limits for: {', '.join(names)}."


def plan_conversion(
    parent: QWidget | None,
    repo: Repository,
    file_ids: list[str],
    settings_manager: SettingsManager,
    preset: TranscodePreset,
    *,
    title: str,
    show_message: ShowMessage,
) -> ConversionPlan | None:
    """Settle the format and each quality warning. Return None when the batch must not run."""
    settings = settings_manager.load()
    safe_format: SafeFormat | None = None
    if settings.transcode_preset == SAFE_FORMAT_CHOICE:
        safe_format = _choose_safe_format(parent, settings, title, show_message)
        if safe_format is None:
            return None
    groups = group_files_by_loss(repo, file_ids, preset=preset, safe_format=safe_format)
    # The automatic preset writes WAV for every compressed source.
    output = safe_format.codec if safe_format is not None else PRESET_OUTPUTS[preset]
    names = {loss: _list_file_names(repo, affected) for loss, affected in groups.items()}
    answers = _collect_answers(parent, title, settings, names, output)
    if answers is None:
        return None
    left_out = {file_id for loss in answers.left_out for file_id in groups[loss]}
    kept = [file_id for file_id in file_ids if file_id not in left_out]
    if kept:
        left_out_ids = [file_id for file_id in file_ids if file_id in left_out]
        return ConversionPlan(
            kept,
            tuple(_list_file_names(repo, left_out_ids)),
            safe_format,
            answers.saved_left_out,
            answers.remembered,
        )
    # Only Yes on the final confirmation stores an answer, and an empty batch has none.
    text = f"{NOTHING_LEFT_TEXT}\n\n{NOT_KEPT_TEXT}" if answers.remembered else NOTHING_LEFT_TEXT
    show_message(parent, QMessageBox.Icon.Information, title, text)
    return None


def _collect_answers(
    parent: QWidget | None,
    title: str,
    settings: AppSettings,
    names: dict[ConversionLoss, list[str]],
    output: DeviceCodec,
) -> _LossAnswers | None:
    """Settle each quality warning from its saved answer or a question. Cancel returns None."""
    answers = _LossAnswers()
    for loss in ConversionLoss:
        if loss not in names:
            continue
        setting = ANSWER_SETTINGS[loss]
        answer = getattr(settings, setting)
        is_saved = answer != LOSS_ANSWER_ASK
        if not is_saved:
            text = _build_loss_text(loss, names[loss], output)
            answer, remember = _ask_about_loss(parent, title, text, names[loss])
            if answer is None:
                return None
            if remember:
                answers.remembered[setting] = answer
        if answer == LOSS_ANSWER_LEAVE_OUT:
            answers.left_out.append(loss)
            answers.saved_left_out |= is_saved
    return answers


def _choose_safe_format(
    parent: QWidget | None, settings: AppSettings, title: str, show_message: ShowMessage
) -> SafeFormat | None:
    """Return FLAC where every target plays it, or the format the user picks."""
    targets = split_transcode_targets(settings.transcode_targets)
    policy = resolve_safe_file_policy(targets)
    preferred = pick_preferred_format(policy)
    if preferred is not None:
        return preferred
    choices = {describe_safe_format(choice): choice for choice in list_format_choices(policy)}
    if not choices:
        text = f"{describe_blocked_targets(targets)}\n\n{BLOCKED_ADVICE}"
        show_message(parent, QMessageBox.Icon.Warning, title, text)
        return None
    dialog = QInputDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setLabelText(FORMAT_QUESTION)
    dialog.setComboBoxItems(list(choices))
    # The open list is a popup of its own, and a screen reader needs a name for it.
    name_combo_box(dialog.findChild(QComboBox), FORMAT_QUESTION)
    accepted = dialog.exec()
    return choices[dialog.textValue()] if accepted else None


def _list_file_names(repo: Repository, file_ids: list[str]) -> list[str]:
    """Return the file name of each identifier."""
    assets = repo.files_by_id(file_ids)
    return [Path(assets[file_id].current_path).name for file_id in file_ids if file_id in assets]


def format_name_list(names: Sequence[str]) -> str:
    """Return one line per name, up to MAX_LISTED_FILES, and the count of the rest."""
    lines = [f"- {name}" for name in names[:MAX_LISTED_FILES]]
    hidden = len(names) - MAX_LISTED_FILES
    if hidden > 0:
        lines.append(f"- ...and {hidden} more file(s).")
    return "\n".join(lines)


def _build_loss_text(loss: ConversionLoss, names: list[str], output: DeviceCodec) -> str:
    """Return the warning with its output format and up to MAX_LISTED_FILES file names."""
    warning = LOSS_TEXTS[loss].format(count=len(names), output=output.value.upper())
    return f"{warning}\n\n{format_name_list(names)}"


def _ask_about_loss(
    parent: QWidget | None, title: str, text: str, names: list[str]
) -> tuple[str | None, bool]:
    """Return the answer and whether to remember it. Cancel returns None and False."""
    box = QMessageBox(QMessageBox.Icon.Warning, title, text)
    if len(names) > MAX_LISTED_FILES:
        box.setDetailedText("\n".join(names))
    if parent is not None:
        box.setParent(parent, box.windowFlags())
    # File names come from imported files, so the box never reads them as rich text.
    box.setTextFormat(Qt.TextFormat.PlainText)
    remember = QCheckBox(REMEMBER_LABEL, box)
    box.setCheckBox(remember)
    convert: QPushButton = box.addButton(CONVERT_LABEL, QMessageBox.ButtonRole.AcceptRole)
    leave_out: QPushButton = box.addButton(LEAVE_OUT_LABEL, QMessageBox.ButtonRole.ActionRole)
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    if clicked is convert:
        return LOSS_ANSWER_CONVERT, remember.isChecked()
    if clicked is leave_out:
        return LOSS_ANSWER_LEAVE_OUT, remember.isChecked()
    return None, False


def store_answers(
    parent: QWidget | None,
    settings_manager: SettingsManager,
    answers: dict[str, str],
    title: str,
    show_message: ShowMessage,
) -> None:
    """Remember the answers. A message reports a settings file that refuses the write."""
    if not answers:
        return
    try:
        settings_manager.update(**answers)
    except OSError as error:
        logger.warning(
            "Could not save the quality answers (%s). Check the settings folder. The app asks "
            "again.",
            error.strerror,
        )
        show_message(parent, QMessageBox.Icon.Warning, title, NOT_SAVED_TEXT)
