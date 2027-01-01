"""Draw the cues of a track on the waveform and let the mouse pick and drag them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import QWidget

from infiniteprep.domain.enums import CueKind
from infiniteprep.domain.models import CuePoint, CueSet
from infiniteprep.ui.contrast import contrast_ratio
from infiniteprep.ui.tokens import readable_text_color

FIRST_SLOT_LETTER: Final[str] = "A"
SLOT_LETTER_COUNT: Final[int] = 26
MEMORY_CUE_LABEL: Final[str] = "M"
UNCOLORED_CUE_COLOR: Final[int] = 0xE5E7EB
FLAG_PADDING_PX: Final[float] = 4.0
MARKER_LINE_WIDTH_PX: Final[int] = 2
SELECTED_LINE_WIDTH_PX: Final[int] = 4
# A smaller mouse move is a click. It selects the cue and leaves its position alone.
DRAG_START_PX: Final[float] = 3.0
# WCAG asks for 3:1 on a graphic that carries information.
MIN_LINE_CONTRAST: Final[float] = 3.0
KEY_STEP_SECONDS: Final[float] = 0.01
LARGE_KEY_STEP_SECONDS: Final[float] = 0.1
LIGHTER_STEP_PERCENT: Final[int] = 110
LIGHTNESS_FLOOR: Final[int] = 40
LIGHTNESS_LIMIT: Final[int] = 250


def format_cue_label(cue: CuePoint) -> str:
    """Return the pad letter of a hot cue, or M for a memory cue."""
    if cue.kind is CueKind.MEMORY or cue.slot is None:
        return MEMORY_CUE_LABEL
    if cue.slot < SLOT_LETTER_COUNT:
        return chr(ord(FIRST_SLOT_LETTER) + cue.slot)
    return str(cue.slot + 1)


def lighten_for_background(color: QColor, background: QColor) -> QColor:
    """Return the color, raised in lightness until it stands out from a dark background."""
    hue, saturation, lightness, _alpha = color.getHsl()
    while contrast_ratio(color, background) < MIN_LINE_CONTRAST and lightness < LIGHTNESS_LIMIT:
        lightness = max(lightness, LIGHTNESS_FLOOR) * LIGHTER_STEP_PERCENT // 100
        color = QColor.fromHsl(hue, saturation, min(lightness, LIGHTNESS_LIMIT))
    return color


@dataclass(frozen=True)
class CueMarker:
    """One cue as the waveform draws it."""

    cue_id: str
    position_seconds: float
    label: str
    rgb: int
    candidate: bool


@dataclass
class _Drag:
    """A press on a flag or a held arrow key.

    After a press, the cue follows the mouse once the mouse leaves the start range.
    """

    cue_id: str
    press_x: float
    # The distance from the mouse to the marker line at the press.
    grab_offset: float
    position_seconds: float
    moved: bool = False
    from_keyboard: bool = False


def build_cue_markers(cues: CueSet) -> tuple[CueMarker, ...]:
    """Return one marker per cue. The candidates come last and draw on top."""
    return tuple(
        CueMarker(
            cue_id=cue.id,
            position_seconds=cue.position_seconds,
            label=format_cue_label(cue),
            rgb=UNCOLORED_CUE_COLOR if cue.color is None else cue.color.rgb,
            candidate=candidate,
        )
        for cue_list, candidate in ((cues.saved, False), (cues.candidates, True))
        for cue in cue_list
    )


class CueMarkerLayer(QObject):
    """Hold the markers of the loaded track, the selected cue, and a running drag.

    The waveform passes its size and its visible time window to every call, so one layer
    serves the overview and the zoom.
    """

    changed = Signal()
    editable_changed = Signal(bool)
    cue_selected = Signal(str)
    cue_moved = Signal(str, float)

    def __init__(self, background: str, waveform: QWidget) -> None:
        """Create a layer without markers that ignores the mouse."""
        super().__init__(waveform)
        self._waveform = waveform
        self.markers: tuple[CueMarker, ...] = ()
        self.selected_id: str | None = None
        self._editable = False
        self._drag: _Drag | None = None
        self._background = QColor(background)

    @property
    def dragging(self) -> bool:
        """Report whether the mouse holds a cue."""
        return self._drag is not None

    def set_markers(self, markers: tuple[CueMarker, ...], selected_id: str | None) -> None:
        """Replace the markers. A running drag goes on while its cue exists."""
        self.markers = markers
        self.selected_id = selected_id
        if self._drag is not None and self._drag.cue_id not in {m.cue_id for m in markers}:
            self._drag = None
        self.changed.emit()

    def select(self, cue_id: str) -> None:
        """Mark one cue. A running drag goes on."""
        self.selected_id = cue_id
        self.changed.emit()

    def set_editable(self, editable: bool) -> None:
        """Let the mouse pick and drag cues, or leave every click to the seek."""
        self._editable = editable
        if not editable:
            self._drag = None
        self.editable_changed.emit(editable)
        self.changed.emit()

    def press(self, point: QPointF, size: QSize, window: tuple[float, float]) -> bool:
        """Take a press on a flag. Return False for a press that belongs to the seek."""
        if not self._editable:
            return False
        if self.dragging:
            # A held arrow key still waits for its release. The new press would drop that move.
            self.release()
        hits = [m for m in self._paint_order() if self._place_flag(m, size, window).contains(point)]
        if not hits:
            return False
        marker = hits[-1]
        line_x = _time_to_x(marker.position_seconds, size.width(), window)
        self._drag = _Drag(marker.cue_id, point.x(), line_x - point.x(), marker.position_seconds)
        self.selected_id = marker.cue_id
        self.cue_selected.emit(marker.cue_id)
        self.changed.emit()
        return True

    def move(self, x: float, size: QSize, window: tuple[float, float], duration: float) -> None:
        """Let the held cue follow the mouse inside the track."""
        drag = self._drag
        if drag is None or drag.from_keyboard:
            # The mouse can cross the waveform while an arrow key is down.
            return
        if not drag.moved and abs(x - drag.press_x) < DRAG_START_PX:
            return
        drag.moved = True
        start, end = window
        target = start + (x + drag.grab_offset) * (end - start) / max(1, size.width())
        drag.position_seconds = _clamp_to_track(target, duration)
        self.changed.emit()

    def release(self) -> None:
        """End the drag and report the new position of a moved cue."""
        drag = self._drag
        self._drag = None
        if drag is not None and drag.moved:
            self.cue_moved.emit(drag.cue_id, drag.position_seconds)
        self.changed.emit()

    def handle_key(self, event: QKeyEvent, duration: float) -> bool:
        """Move the selected cue with Left and Right, and select with Up and Down.

        A held key moves the marker only. The key release reports one move, so one undo
        returns the cue.
        """
        if not self._editable or not self.markers:
            return False
        key = event.key()
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self._select_neighbor(1 if key == Qt.Key.Key_Down else -1)
            return True
        if key not in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            return False
        large = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        step = LARGE_KEY_STEP_SECONDS if large else KEY_STEP_SECONDS
        self._step_selected(step if key == Qt.Key.Key_Right else -step, duration)
        return True

    def _select_neighbor(self, offset: int) -> None:
        """Select the cue before or after the selected one in time order."""
        ordered = sorted(self.markers, key=lambda marker: (marker.position_seconds, marker.cue_id))
        ids = [marker.cue_id for marker in ordered]
        row = ids.index(self.selected_id) + offset if self.selected_id in ids else 0
        self.cue_selected.emit(ids[max(0, min(len(ids) - 1, row))])

    def _step_selected(self, step: float, duration: float) -> None:
        """Move the marker of the selected cue. release() reports the new position."""
        marker = next((m for m in self.markers if m.cue_id == self.selected_id), None)
        if marker is None:
            return
        if self._drag is None:
            self._drag = _Drag(
                marker.cue_id, 0.0, 0.0, marker.position_seconds, moved=True, from_keyboard=True
            )
        target = self._drag.position_seconds + step
        self._drag.position_seconds = _clamp_to_track(target, duration)
        self.changed.emit()

    def paint(self, painter: QPainter, size: QSize, window: tuple[float, float]) -> None:
        """Draw every marker inside the time window. The selected one comes last."""
        if window[1] <= window[0]:
            return
        for marker in self._paint_order():
            x = _time_to_x(self._shown_position(marker), size.width(), window)
            if 0 <= x <= size.width():
                self._paint_marker(painter, marker, x, self._place_flag(marker, size, window))

    def _place_flag(self, marker: CueMarker, size: QSize, window: tuple[float, float]) -> QRectF:
        """Return the flag of a marker. The press and the paint share this place."""
        if window[1] <= window[0]:
            # An unknown track length gives no place to a cue.
            return QRectF()
        x = _time_to_x(self._shown_position(marker), size.width(), window)
        if not 0 <= x <= size.width():
            return QRectF()
        metrics = QFontMetricsF(self._waveform.font())
        flag_width = metrics.horizontalAdvance(marker.label) + 2 * FLAG_PADDING_PX
        # The flag turns to the left at the right edge, so its letter stays visible.
        left = x if x + flag_width <= size.width() else x - flag_width
        return QRectF(left, 0, flag_width, min(metrics.height(), size.height()))

    def _paint_order(self) -> list[CueMarker]:
        return sorted(self.markers, key=lambda marker: marker.cue_id == self.selected_id)

    def _shown_position(self, marker: CueMarker) -> float:
        drag = self._drag
        if drag is not None and drag.cue_id == marker.cue_id:
            return drag.position_seconds
        return marker.position_seconds

    def _paint_marker(self, painter: QPainter, marker: CueMarker, x: float, flag: QRectF) -> None:
        """Draw a solid line and flag for a saved cue, dashed and hollow for a candidate."""
        fill = QColor.fromRgb(marker.rgb)
        line = lighten_for_background(fill, self._background)
        selected = marker.cue_id == self.selected_id
        width = SELECTED_LINE_WIDTH_PX if selected else MARKER_LINE_WIDTH_PX
        style = Qt.PenStyle.DashLine if marker.candidate else Qt.PenStyle.SolidLine
        # The dark edge keeps the line visible on a waveform column of the same color.
        painter.setPen(QPen(self._background, width + 2))
        painter.drawLine(QPointF(x, 0), QPointF(x, self._waveform.height()))
        painter.setPen(QPen(line, width, style, Qt.PenCapStyle.FlatCap))
        painter.drawLine(QPointF(x, 0), QPointF(x, self._waveform.height()))
        painter.fillRect(flag, self._background if marker.candidate else fill)
        painter.setPen(QPen(line, width / 2, style))
        painter.drawRect(flag)
        text_fill = self._background if marker.candidate else fill
        painter.setPen(QColor(readable_text_color(text_fill)))
        painter.drawText(flag, Qt.AlignmentFlag.AlignCenter, marker.label)


def _clamp_to_track(seconds: float, duration: float) -> float:
    """Return the time inside the track. A duration of zero is unknown and sets no end."""
    return max(0.0, min(duration, seconds) if duration > 0 else seconds)


def _time_to_x(seconds: float, width: int, window: tuple[float, float]) -> float:
    """Return the pixel column of a time. The caller passes a window that is not empty."""
    start, end = window
    if end <= start:
        return 0.0
    return (seconds - start) * width / (end - start)
