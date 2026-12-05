"""Device profiles and the safe-file policy for DJ targets (D85, D86, D333).

Only vendor documentation counts as a verified source (D333). A profile holds
the formats every platform of the target plays. A format with a platform
condition in the vendor text stays out. A limit the vendor does not state is
None.

A None limit on a Tier 1 target warns and blocks safe conversion for that
codec. A None limit on a Tier 2 target blocks the same way, unless a selected
Tier 1 target verifies the limits for that codec. The verified Tier 1 limits
then apply with a warning.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import IntEnum, StrEnum
from typing import Final


class DeviceTarget(StrEnum):
    TRAKTOR_PRO_4 = "traktor_pro_4"
    XDJ_RX3 = "xdj_rx3"
    CDJ_3000 = "cdj_3000"
    SERATO_DJ_PRO = "serato_dj_pro"
    DJAY_PRO = "djay_pro"
    CDJ_3000X = "cdj_3000x"


class ProfileTier(IntEnum):
    TIER_1 = 1
    TIER_2 = 2


class DeviceCodec(StrEnum):
    """Audio codecs in policy order. An M4A container holds AAC or ALAC and names neither."""

    MP3 = "mp3"
    AAC = "aac"
    WAV = "wav"
    AIFF = "aiff"
    FLAC = "flac"
    ALAC = "alac"
    OGG_VORBIS = "ogg_vorbis"


@dataclass(frozen=True)
class VendorSource:
    """One vendor document that states a capability (D333)."""

    title: str
    locator: str
    url: str
    accessed: date


@dataclass(frozen=True)
class FormatCapability:
    """One codec a target plays, with the limits the vendor states."""

    codec: DeviceCodec
    extensions: tuple[str, ...]
    sample_rates_hz: frozenset[int] | None
    bit_depths: frozenset[int] | None
    source: VendorSource

    @property
    def limits_verified(self) -> bool:
        """Return whether the vendor states both the sample rates and the bit depths."""
        return self.sample_rates_hz is not None and self.bit_depths is not None


@dataclass(frozen=True)
class DeviceProfile:
    """The verified capabilities of one DJ target."""

    target: DeviceTarget
    tier: ProfileTier
    display_name: str
    capabilities: tuple[FormatCapability, ...]

    @property
    def codecs(self) -> frozenset[DeviceCodec]:
        """Return every codec the vendor lists for the target."""
        return frozenset(capability.codec for capability in self.capabilities)

    def find_capability(self, codec: DeviceCodec) -> FormatCapability | None:
        """Return the capability for a codec, or None when the vendor does not list it."""
        for capability in self.capabilities:
            if capability.codec is codec:
                return capability
        return None


@dataclass(frozen=True)
class SafeFormat:
    """One codec with limits that every selected target verifies."""

    codec: DeviceCodec
    sample_rates_hz: frozenset[int]
    bit_depths: frozenset[int]

    @property
    def max_sample_rate_hz(self) -> int:
        """Return the highest safe sample rate."""
        return max(self.sample_rates_hz)

    @property
    def max_bit_depth(self) -> int:
        """Return the highest safe bit depth."""
        return max(self.bit_depths)


@dataclass(frozen=True)
class SafeFilePolicy:
    """The formats a conversion may produce for a target selection."""

    formats: tuple[SafeFormat, ...]
    warnings: tuple[str, ...]

    @property
    def blocked(self) -> bool:
        """Return whether no verified format remains, so safe conversion cannot run."""
        return not self.formats


ACCESS_DATE: Final[date] = date(2026, 12, 4)
_LOSSY_DEPTHS: Final[frozenset[int]] = frozenset({16})
_LOSSLESS_DEPTHS: Final[frozenset[int]] = frozenset({16, 24})
_RATES_32K_TO_48K: Final[frozenset[int]] = frozenset({32_000, 44_100, 48_000})
_RATES_44K_TO_48K: Final[frozenset[int]] = frozenset({44_100, 48_000})
_RATES_44K_TO_96K: Final[frozenset[int]] = frozenset({44_100, 48_000, 88_200, 96_000})
_AAC_EXTENSIONS: Final[tuple[str, ...]] = (".m4a", ".aac", ".mp4")
_AIFF_EXTENSIONS: Final[tuple[str, ...]] = (".aif", ".aiff")
_FLAC_EXTENSIONS: Final[tuple[str, ...]] = (".flac", ".fla")

# D86: with no target device, the safe format is FLAC up to 48 kHz and 24-bit.
NO_TARGET_SAFE_FORMAT: Final[SafeFormat] = SafeFormat(
    DeviceCodec.FLAC, _RATES_44K_TO_48K, _LOSSLESS_DEPTHS
)

_ALPHATHETA_MANUALS: Final[str] = "https://downloads.support.alphatheta.com/manuals/"
_XDJ_RX3_SOURCE: Final[VendorSource] = VendorSource(
    title="Instruction Manual, All-In-One DJ System XDJ-RX3, revision DRI1702-C",
    locator="Supported file formats, page 10",
    url=f"{_ALPHATHETA_MANUALS}all-in-one-dj-systems/XDJ-RX3/XDJ-RX3_DRI1702C_manual.pdf",
    accessed=ACCESS_DATE,
)
_CDJ_3000_SOURCE: Final[VendorSource] = VendorSource(
    title="Instruction Manual, Multi player CDJ-3000, revision DRI1586-A",
    locator="Supported file formats, page 13",
    url=f"{_ALPHATHETA_MANUALS}dj-players/CDJ-3000/CDJ-3000_DRI1586A_manual.pdf",
    accessed=ACCESS_DATE,
)
_CDJ_3000X_SOURCE: Final[VendorSource] = VendorSource(
    title="Instruction Manual, Multi player CDJ-3000X, revision DRI1956-B",
    locator="Supported file formats, page 12",
    url=f"{_ALPHATHETA_MANUALS}dj-players/CDJ-3000X/CDJ-3000X_DRI1956B_manual.pdf",
    accessed=ACCESS_DATE,
)
# The article names TRAKTOR without a version. It lists AAC with a QuickTime
# condition on Windows. It states no sample rate or bit depth limit. It names
# formats without file extensions, so the Traktor rows carry no extensions
# (D333 admits no unstated value).
_TRAKTOR_SOURCE: Final[VendorSource] = VendorSource(
    title="Which Audio File Formats Does TRAKTOR Support?",
    locator="Format list",
    url=(
        "https://support.native-instruments.com/support/solutions/articles/"
        "69000879465-which-audio-file-formats-does-traktor-support-"
    ),
    accessed=ACCESS_DATE,
)
# The article limits ALAC to macOS and Windows 10 and AAC to macOS. It lists
# .M4A and .MP4 without a codec. It states no sample rate or bit depth limit.
_SERATO_SOURCE: Final[VendorSource] = VendorSource(
    title="Serato DJ Pro Supported File Types",
    locator="File type list",
    url=(
        "https://support.serato.com/hc/en-us/articles/204177974-Serato-DJ-Pro-Supported-File-Types"
    ),
    accessed=ACCESS_DATE,
)
_DJAY_MANUAL: Final[str] = "https://help.algoriddim.com/user-manual/"
_DJAY_PAGE: Final[str] = "/preparing-your-music/your-collection/my-collection"
# The Mac and Windows pages share these rows. ALAC appears on the Mac page only
# and WMA on the Windows page only. Neither page states a limit.
_DJAY_SOURCE: Final[VendorSource] = VendorSource(
    title="Adding music to your collection, djay Pro Mac and Windows user manuals",
    locator=(
        f"Supported file formats on the Mac page ({_DJAY_MANUAL}djay-pro-mac{_DJAY_PAGE}) "
        f"and the Windows page ({_DJAY_MANUAL}djay-pro-windows{_DJAY_PAGE})"
    ),
    url=f"{_DJAY_MANUAL}djay-pro-mac{_DJAY_PAGE}",
    accessed=ACCESS_DATE,
)


def _build_player_capabilities(
    source: VendorSource, lossy_rates: frozenset[int], lossless_rates: frozenset[int]
) -> list[FormatCapability]:
    """Return the rows the three AlphaTheta player manuals share."""
    return [
        FormatCapability(DeviceCodec.MP3, (".mp3",), lossy_rates, _LOSSY_DEPTHS, source),
        FormatCapability(DeviceCodec.AAC, _AAC_EXTENSIONS, lossy_rates, _LOSSY_DEPTHS, source),
        FormatCapability(DeviceCodec.WAV, (".wav",), lossless_rates, _LOSSLESS_DEPTHS, source),
        FormatCapability(
            DeviceCodec.AIFF, _AIFF_EXTENSIONS, lossless_rates, _LOSSLESS_DEPTHS, source
        ),
        FormatCapability(
            DeviceCodec.FLAC, _FLAC_EXTENSIONS, lossless_rates, _LOSSLESS_DEPTHS, source
        ),
    ]


def _build_cdj_3000_capabilities(source: VendorSource) -> tuple[FormatCapability, ...]:
    """Return the CDJ-3000 family rows. Both manuals carry the same table."""
    rows = _build_player_capabilities(source, _RATES_44K_TO_48K, _RATES_44K_TO_96K)
    rows.append(
        FormatCapability(DeviceCodec.ALAC, (".m4a",), _RATES_44K_TO_96K, _LOSSLESS_DEPTHS, source)
    )
    return tuple(rows)


def _build_unverified_capabilities(
    source: VendorSource, extensions_by_codec: dict[DeviceCodec, tuple[str, ...]]
) -> tuple[FormatCapability, ...]:
    """Return rows for a vendor that lists formats and states no limit."""
    return tuple(
        FormatCapability(codec, extensions, None, None, source)
        for codec, extensions in extensions_by_codec.items()
    )


_PROFILES: Final[tuple[DeviceProfile, ...]] = (
    DeviceProfile(
        DeviceTarget.TRAKTOR_PRO_4,
        ProfileTier.TIER_1,
        "Traktor Pro 4",
        _build_unverified_capabilities(
            _TRAKTOR_SOURCE,
            {
                DeviceCodec.MP3: (),
                DeviceCodec.WAV: (),
                DeviceCodec.AIFF: (),
                DeviceCodec.FLAC: (),
                DeviceCodec.OGG_VORBIS: (),
            },
        ),
    ),
    DeviceProfile(
        DeviceTarget.XDJ_RX3,
        ProfileTier.TIER_1,
        "XDJ-RX3",
        tuple(_build_player_capabilities(_XDJ_RX3_SOURCE, _RATES_32K_TO_48K, _RATES_44K_TO_48K)),
    ),
    DeviceProfile(
        DeviceTarget.CDJ_3000,
        ProfileTier.TIER_1,
        "CDJ-3000",
        _build_cdj_3000_capabilities(_CDJ_3000_SOURCE),
    ),
    DeviceProfile(
        DeviceTarget.SERATO_DJ_PRO,
        ProfileTier.TIER_2,
        "Serato DJ Pro",
        _build_unverified_capabilities(
            _SERATO_SOURCE,
            {
                DeviceCodec.MP3: (".mp3",),
                DeviceCodec.WAV: (".wav",),
                DeviceCodec.AIFF: (".aif",),
                DeviceCodec.FLAC: (".flac",),
                DeviceCodec.OGG_VORBIS: (".ogg",),
            },
        ),
    ),
    DeviceProfile(
        DeviceTarget.DJAY_PRO,
        ProfileTier.TIER_2,
        "djay Pro",
        _build_unverified_capabilities(
            _DJAY_SOURCE,
            {
                DeviceCodec.MP3: (".mp3",),
                DeviceCodec.AAC: (".m4a", ".mp4"),
                DeviceCodec.WAV: (".wav",),
                DeviceCodec.AIFF: (".aif", ".aiff", ".aifc"),
                DeviceCodec.FLAC: (".flac",),
                DeviceCodec.OGG_VORBIS: (".ogg",),
            },
        ),
    ),
    DeviceProfile(
        DeviceTarget.CDJ_3000X,
        ProfileTier.TIER_2,
        "CDJ-3000X",
        _build_cdj_3000_capabilities(_CDJ_3000X_SOURCE),
    ),
)

DEVICE_PROFILES: Final[dict[DeviceTarget, DeviceProfile]] = {
    profile.target: profile for profile in _PROFILES
}


def _find_blocking_profiles(rows: list[tuple[DeviceProfile, FormatCapability]]) -> list[str]:
    """Return the targets with an unknown limit that blocks one codec.

    The rows hold one codec only, so precedence applies per codec. A Tier 1
    unknown always blocks. A Tier 2 unknown blocks unless a selected Tier 1
    target verifies the limits for this codec.
    """
    tier_1_verified = any(
        profile.tier is ProfileTier.TIER_1 and capability.limits_verified
        for profile, capability in rows
    )
    return [
        profile.display_name
        for profile, capability in rows
        if not capability.limits_verified
        and (profile.tier is ProfileTier.TIER_1 or not tier_1_verified)
    ]


def _resolve_codec(
    codec: DeviceCodec, profiles: list[DeviceProfile]
) -> tuple[SafeFormat | None, list[str]]:
    """Return the strictest verified limits for one common codec, with its warnings."""
    rows = [
        (profile, capability)
        for profile in profiles
        if (capability := profile.find_capability(codec)) is not None
    ]
    blocking = _find_blocking_profiles(rows)
    if blocking:
        return None, [
            f"{name} states no sample rate or bit depth limit for {codec.value}. "
            f"Safe conversion to {codec.value} stays blocked."
            for name in blocking
        ]
    warnings = [
        f"{profile.display_name} states no sample rate or bit depth limit for {codec.value}. "
        "The verified Tier 1 limits apply."
        for profile, capability in rows
        if not capability.limits_verified
    ]
    # Without a block, a Tier 1 row verifies this codec, so verified holds at
    # least one capability and the intersections below receive arguments.
    verified = [capability for _, capability in rows if capability.limits_verified]
    sample_rates = frozenset.intersection(*(c.sample_rates_hz or frozenset() for c in verified))
    bit_depths = frozenset.intersection(*(c.bit_depths or frozenset() for c in verified))
    if not sample_rates or not bit_depths:
        warnings.append(f"The selected targets share no verified limit for {codec.value}.")
        return None, warnings
    return SafeFormat(codec, sample_rates, bit_depths), warnings


def _normalize_targets(
    targets: Iterable[DeviceTarget | str],
) -> tuple[set[DeviceTarget], list[str]]:
    """Convert each target value to a DeviceTarget with a profile.

    Settings files and CLI arguments carry targets as strings. The conversion
    is explicit, so membership never rests on StrEnum string equality.
    """
    selected: set[DeviceTarget] = set()
    unrecognized: set[str] = set()
    for value in targets:
        try:
            target = DeviceTarget(value)
        except ValueError:
            unrecognized.add(str(value))
            continue
        if target in DEVICE_PROFILES:
            selected.add(target)
        else:
            unrecognized.add(target.value)
    return selected, sorted(unrecognized)


def resolve_safe_file_policy(targets: Iterable[DeviceTarget | str]) -> SafeFilePolicy:
    """Return the safe formats for a target selection.

    No target yields the D86 default. Several targets yield the common formats
    with the strictest verified limits. An unrecognized target blocks. A typo
    or stale value must not fall back to the D86 default.

    Precedence applies per codec. A Tier 1 unknown limit blocks its codec. A
    Tier 2 unknown limit blocks its codec unless a selected Tier 1 target
    verifies the limits for that codec. The verified Tier 1 limits then apply
    with a warning.
    """
    selected, unrecognized = _normalize_targets(targets)
    if unrecognized:
        return SafeFilePolicy(
            (), tuple(f"No device profile exists for {value}." for value in unrecognized)
        )
    profiles = [profile for profile in _PROFILES if profile.target in selected]
    if not profiles:
        return SafeFilePolicy((NO_TARGET_SAFE_FORMAT,), ())
    # A codec outside the shared set drops without a warning. A selected target
    # does not play it, so no limit of that codec can matter.
    common = frozenset.intersection(*(profile.codecs for profile in profiles))
    formats: list[SafeFormat] = []
    warnings: list[str] = []
    for codec in DeviceCodec:
        if codec not in common:
            continue
        safe_format, codec_warnings = _resolve_codec(codec, profiles)
        warnings.extend(codec_warnings)
        if safe_format is not None:
            formats.append(safe_format)
    if not common:
        names = ", ".join(profile.display_name for profile in profiles)
        warnings.append(f"The selected targets share no format: {names}.")
    return SafeFilePolicy(tuple(formats), tuple(warnings))
