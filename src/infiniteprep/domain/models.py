"""Domain models for InfinitePrep."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from itertools import pairwise
from typing import Any, Final

from infiniteprep.domain.enums import (
    WRITE_SUPPORTED_FORMATS,
    ApprovalOrigin,
    AudioFormat,
    BeatGridSource,
    BeatGridState,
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
        if not math.isfinite(self.position_seconds) or self.position_seconds < 0:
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
