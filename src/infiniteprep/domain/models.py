"""Domain models for InfinitePrep."""

from __future__ import annotations

import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from itertools import pairwise
from typing import Any, Final

from infiniteprep.domain.cue_colors import CueColor, HotCueColor
from infiniteprep.domain.enums import (
    WRITE_SUPPORTED_FORMATS,
    ApprovalOrigin,
    AudioFormat,
    BeatGridSource,
    BeatGridState,
    CueKind,
    CueSource,
    EntityType,
    GroupingBasis,
    KeyMode,
    OperationStatus,
    PitchClass,
    ProposalReviewStatus,
    ReviewStatus,
    SourceType,
    TaskStatus,
)

# Keys the full-track key mode writes into AnalysisResult.configuration.
KEY_DETECTION_MODE_FIELD: Final[str] = "key_detection_mode"
# The analyzed windows that fed the estimate. A window too short to frame is not counted.
KEY_WINDOW_COUNT_FIELD: Final[str] = "key_window_count"
# All windows of the track, analyzed or not.
KEY_TRACK_WINDOW_COUNT_FIELD: Final[str] = "key_track_window_count"
KEY_ALTERNATIVES_FIELD: Final[str] = "key_alternatives"
# True when the tonal evidence is weak. The key then needs an explicit acceptance.
KEY_TENTATIVE_FIELD: Final[str] = "key_tentative"
# Key of FieldProposal.evidence. A proposal that carries True here never bulk approves.
TENTATIVE_EVIDENCE_FIELD: Final[str] = "tentative"
# A track without a detected meter counts as 4/4.
DEFAULT_BEATS_PER_BAR: Final[int] = 4


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format.

    The text always carries microseconds. One fixed width keeps text order equal to time order.
    """
    return datetime.now(UTC).isoformat(timespec="microseconds")


class CollectionKind(StrEnum):
    """Distinguish ordered playlists from unordered crates."""

    PLAYLIST = "playlist"
    CRATE = "crate"


@dataclass(frozen=True)
class CollectionFolder:
    """A named folder with a stable identity and an optional parent."""

    id: str
    name: str
    parent_id: str | None = None


@dataclass(frozen=True)
class TrackCollection:
    """A named playlist or crate in the root or a collection folder."""

    id: str
    name: str
    kind: CollectionKind
    folder_id: str | None = None
    allow_repeats: bool = False


@dataclass
class SourceGroup:
    """Represents files believed to share an original disc, release, or transfer session."""

    id: str
    user_label: str
    grouping_basis: GroupingBasis
    original_folder: str
    source_type: SourceType = SourceType.UNKNOWN
    notes: str = ""


@dataclass
class FileAsset:
    """Represents the actual audio file on disk."""

    id: str
    current_path: str
    original_path: str
    file_size: int
    content_hash: str
    format: AudioFormat
    duration: float | None
    original_tags: dict[str, Any]
    import_batch_id: str
    source_group_id: str | None
    suspected_multitrack: bool = False
    task_status: TaskStatus = TaskStatus.IDLE
    review_status: ReviewStatus = ReviewStatus.UNPROCESSED
    error_message: str | None = None
    imported_at: str = ""

    @property
    def is_write_supported(self) -> bool:
        return self.format in WRITE_SUPPORTED_FORMATS


@dataclass
class ReleaseDetails:
    """Structured release attributes attached to a CandidateMatch."""

    release_title: str | None = None
    label: str | None = None
    catalog_number: str | None = None
    track_number: str | None = None
    disc_number: str | None = None
    vinyl_position: str | None = None
    year: str | None = None
    country: str | None = None
    genre: str | None = None
    style: str | None = None
    format_description: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "release_title": self.release_title,
            "label": self.label,
            "catalog_number": self.catalog_number,
            "track_number": self.track_number,
            "disc_number": self.disc_number,
            "vinyl_position": self.vinyl_position,
            "year": self.year,
            "country": self.country,
            "genre": self.genre,
            "style": self.style,
            "format_description": self.format_description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ReleaseDetails:
        if not data:
            return cls()
        return cls(
            release_title=data.get("release_title"),
            label=data.get("label"),
            catalog_number=data.get("catalog_number"),
            track_number=data.get("track_number"),
            disc_number=data.get("disc_number"),
            vinyl_position=data.get("vinyl_position"),
            year=data.get("year"),
            country=data.get("country"),
            genre=data.get("genre"),
            style=data.get("style"),
            format_description=data.get("format_description"),
        )


@dataclass
class CandidateMatch:
    """Represents a recording or release candidate from a catalog or fingerprint provider."""

    id: str
    file_id: str
    provider: str
    provider_entity_id: str
    entity_type: EntityType
    artist: str | None
    title: str | None
    mix_name: str | None = None
    remixer: str | None = None
    duration: float | None = None
    release_details: ReleaseDetails = field(default_factory=ReleaseDetails)
    match_evidence: dict[str, Any] = field(default_factory=dict)
    match_score: float = 0.0
    retrieved_at: str = ""


@dataclass
class FieldProposal:
    """Stores an individual field proposal with separate provider confidence and match score."""

    id: str
    file_id: str
    field_name: str
    proposed_value: str
    provider: str
    provider_entity_id: str
    evidence: dict[str, Any] = field(default_factory=dict)
    provider_confidence: float | None = None
    application_match_score: float | None = None
    review_status: ProposalReviewStatus = ProposalReviewStatus.PENDING
    retrieved_at: str = ""


@dataclass
class AnalysisResult:
    """Represents a local BPM and key analysis result."""

    id: str
    file_id: str
    analyzer_name: str
    analyzer_version: str
    configuration: dict[str, Any]
    bpm: float | None
    key_tonic: PitchClass | None
    key_mode: KeyMode | None
    analysis_strength: float | None
    beat_positions_optional: list[float] | None = None
    warnings: list[str] = field(default_factory=list)
    analyzed_at: str = ""
    # True when the analyzer version that wrote this result is no longer the one the app
    # runs. A stale result stays in the table for reference, and the app does not use it
    # as the current BPM or key.
    stale: bool = False


@dataclass(frozen=True)
class BeatMarker:
    """One beat of a grid, in seconds from the first decoded audio sample."""

    position_seconds: float
    is_downbeat: bool = False

    def __post_init__(self) -> None:
        """Reject a position that no beat can have."""
        # math.isfinite raises OverflowError for a whole number past the float range.
        if not 0 <= self.position_seconds <= sys.float_info.max:
            raise ValueError("A beat position must be a finite number of seconds from zero up.")


@dataclass(frozen=True)
class BeatGrid:
    """The beats of one track, with its meter.

    Every beat keeps its own position. A track with a changing tempo needs no other form.
    unsure is a separate flag, because a grid without downbeats is unsure at any confidence.
    """

    file_id: str
    state: BeatGridState
    source: BeatGridSource
    beats: tuple[BeatMarker, ...]
    beats_per_bar: int = DEFAULT_BEATS_PER_BAR
    # None means that nothing measured the value.
    meter_confidence: float | None = None
    confidence: float | None = None
    unsure: bool = False
    # Both stay empty on a grid that no analyzer wrote.
    analyzer_name: str = ""
    analyzer_version: str = ""
    # The repository sets this on every write.
    updated_at: str = ""

    def __post_init__(self) -> None:
        """Reject a grid that bar and beat math cannot use."""
        if not self.beats:
            raise ValueError("A beat grid needs at least one beat.")
        positions = [beat.position_seconds for beat in self.beats]
        if any(later <= earlier for earlier, later in pairwise(positions)):
            raise ValueError("The beats of a grid must be in time order with no repeats.")
        if self.beats_per_bar < 1:
            raise ValueError("A beat grid needs at least one beat per bar.")
        for value in (self.confidence, self.meter_confidence):
            if value is not None and not 0 <= value <= 1:
                raise ValueError("A beat grid confidence must be between 0 and 1.")


# The largest whole number that an SQLite column holds.
MAX_CUE_SLOT: Final[int] = 2**63 - 1


@dataclass(frozen=True)
class CuePoint:
    """One hot cue or memory cue, in seconds from the first decoded audio sample."""

    # The ID stays the same through every edit and through an accept.
    id: str
    position_seconds: float
    kind: CueKind = CueKind.MEMORY
    # Hot cues count from zero, so 0 is hot cue A. A memory cue has no slot.
    slot: int | None = None
    # None means that the cue has no name or no color.
    name: str | None = None
    # A memory cue takes a CueColor. A hot cue takes a HotCueColor.
    color: CueColor | HotCueColor | None = None
    source: CueSource = CueSource.MANUAL

    def __post_init__(self) -> None:
        """Reject a cue that no player can hold."""
        # Plain text equals an enum value but fails the identity checks below.
        object.__setattr__(self, "kind", CueKind(self.kind))
        object.__setattr__(self, "source", CueSource(self.source))
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("A cue needs a text ID.")
        # Python counts a bool as a number.
        position = self.position_seconds
        is_number = isinstance(position, (int, float)) and not isinstance(position, bool)
        # math.isfinite raises OverflowError for a whole number past the float range.
        if not is_number or not 0 <= position <= sys.float_info.max:
            raise ValueError("A cue position must be a finite number of seconds from zero up.")
        # The database returns a float without a negative zero. Equal cues need the same form.
        object.__setattr__(self, "position_seconds", float(position) + 0.0)
        if self.name is not None and (not isinstance(self.name, str) or not self.name.strip()):
            raise ValueError("A cue name must be text and not blank. Pass None for no name.")
        self._check_color()
        if self.kind is CueKind.MEMORY and self.slot is not None:
            raise ValueError("A memory cue has no hot cue slot.")
        if self.kind is CueKind.HOT and (type(self.slot) is not int or self.slot < 0):
            raise ValueError("A hot cue needs a whole slot number from zero up.")
        if self.slot is not None and self.slot > MAX_CUE_SLOT:
            raise ValueError(f"A hot cue slot number must not exceed {MAX_CUE_SLOT}.")

    def _check_color(self) -> None:
        """Reject a color that rekordbox cannot store on this kind of cue."""
        if self.color is None:
            return
        if self.kind is CueKind.MEMORY:
            object.__setattr__(self, "color", CueColor(self.color))
        elif not isinstance(self.color, HotCueColor):
            raise ValueError("A hot cue takes one of the numbered hot cue colors.")


@dataclass(frozen=True)
class CueSet:
    """The saved cues of one track and the candidates that wait for a review.

    Both lists stay in time order. A candidate can name a slot that a saved cue or another
    candidate holds.
    """

    saved: tuple[CuePoint, ...] = ()
    candidates: tuple[CuePoint, ...] = ()

    def __post_init__(self) -> None:
        """Sort both lists and reject a repeated ID or hot cue slot."""
        for list_name in ("saved", "candidates"):
            cues = sorted(getattr(self, list_name), key=lambda cue: (cue.position_seconds, cue.id))
            object.__setattr__(self, list_name, tuple(cues))
        cue_ids = [cue.id for cue in (*self.saved, *self.candidates)]
        if len(set(cue_ids)) != len(cue_ids):
            raise ValueError("Each cue of a track needs its own ID.")
        slots = [cue.slot for cue in self.saved if cue.slot is not None]
        if len(set(slots)) != len(slots):
            raise ValueError("Each saved hot cue of a track needs its own cue slot.")

    def with_candidates(self, candidates: Iterable[CuePoint]) -> CueSet:
        """Return the set with new candidates in place of the earlier ones."""
        return CueSet(self.saved, tuple(candidates))

    def accept_candidate(self, cue_id: str) -> CueSet:
        """Return the set with one candidate saved.

        An accepted hot cue replaces the saved hot cue in its slot. Every other saved cue stays.
        """
        accepted = next((cue for cue in self.candidates if cue.id == cue_id), None)
        if accepted is None:
            raise LookupError("The track holds no candidate cue with this ID. Reload the cues.")
        kept = (
            cue
            for cue in self.saved
            if accepted.kind is CueKind.MEMORY or cue.slot != accepted.slot
        )
        waiting = (cue for cue in self.candidates if cue.id != cue_id)
        return CueSet((*kept, accepted), tuple(waiting))


@dataclass
class ApprovedField:
    """Represents a user-approved and optionally locked field value."""

    file_id: str
    field_name: str
    approved_value: str
    approval_origin: ApprovalOrigin
    approved_at: str
    locked: bool = False
    provider_attribution: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ImportedLibrary:
    """A DJ library that was imported into the app."""

    id: str
    format_id: str
    source_path: str
    detected_version: str = ""
    imported_at: str = ""


@dataclass(frozen=True)
class LibraryPathMapping:
    """A saved prefix mapping between a source library and this machine."""

    id: str
    library_id: str
    source_prefix: str
    target_prefix: str
    root_path: str


@dataclass
class ChangeRecord:
    """Journal record tracking a tag write and/or rename operation."""

    operation_id: str
    file_id: str
    previous_path: str
    new_path: str
    previous_tags: dict[str, Any]
    written_tags: dict[str, Any]
    backup_reference: str
    operation_status: OperationStatus
    timestamp: str
    batch_operation_id: str | None = None
    pre_write_hash: str | None = None
    post_write_hash: str | None = None
    error_message: str | None = None
    # The repository sets this on every write. timestamp keeps the first write.
    updated_at: str = ""
