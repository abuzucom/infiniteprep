"""Safe output formats and quality loss kinds for a conversion (D86, D219).

The lossless output order is FLAC, then AIFF, then WAV. FLAC needs no question. A policy
without FLAC never falls back in silence. The caller offers the remaining formats, and the
DJ picks one.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from infiniteprep.domain.device_profiles import (
    DEVICE_PROFILES,
    DeviceCodec,
    ProfileTier,
    SafeFilePolicy,
    SafeFormat,
    resolve_safe_file_policy,
)
from infiniteprep.domain.enums import AudioFormat

PREFERRED_CODEC: Final[DeviceCodec] = DeviceCodec.FLAC
# Each codec the app writes, in the order a choice lists them.
OUTPUT_ORDER: Final[tuple[DeviceCodec, ...]] = (
    PREFERRED_CODEC,
    DeviceCodec.AIFF,
    DeviceCodec.WAV,
    DeviceCodec.MP3,
)
LOSSY_OUTPUTS: Final[frozenset[DeviceCodec]] = frozenset(
    {DeviceCodec.MP3, DeviceCodec.AAC, DeviceCodec.OGG_VORBIS}
)
# An M4A file holds AAC or ALAC, and the library stores no codec. AAC is the common case.
LOSSY_SOURCES: Final[frozenset[AudioFormat]] = frozenset(
    {AudioFormat.MP3, AudioFormat.M4A, AudioFormat.OGG}
)
WRITABLE_BIT_DEPTHS: Final[frozenset[int]] = frozenset({16, 24})
# The 44.1 kHz family counts in multiples of this rate.
CD_RATE_FAMILY_HZ: Final[int] = 11_025


class ConversionLoss(StrEnum):
    """The quality cost of a conversion. Each kind has its own warning."""

    LOSSLESS_TO_LOSSY = "lossless_to_lossy"
    LOSSY_TO_LOSSY = "lossy_to_lossy"
    LOSSY_TO_LOSSLESS = "lossy_to_lossless"


def list_format_choices(policy: SafeFilePolicy) -> tuple[SafeFormat, ...]:
    """Return the formats of a policy that the app writes, in the output order."""
    by_codec = {safe_format.codec: safe_format for safe_format in policy.formats}
    return tuple(by_codec[codec] for codec in OUTPUT_ORDER if codec in by_codec)


def pick_preferred_format(policy: SafeFilePolicy) -> SafeFormat | None:
    """Return the FLAC format of a policy, or None when the DJ has to choose."""
    for safe_format in policy.formats:
        if safe_format.codec is PREFERRED_CODEC:
            return safe_format
    return None


def list_blocking_names(targets: list[str]) -> list[str]:
    """Return the selected players and apps whose missing limits block every format.

    A Tier 1 target without limits always blocks. Tier 2 targets block only without one.
    """
    if not resolve_safe_file_policy(targets).blocked:
        return []
    unverified = [
        profile
        for target, profile in DEVICE_PROFILES.items()
        if target.value in targets
        and not all(capability.limits_verified for capability in profile.capabilities)
    ]
    tier_1 = [profile for profile in unverified if profile.tier is ProfileTier.TIER_1]
    return [profile.display_name for profile in tier_1 or unverified]


def pick_sample_rate(source_rate: int, safe_format: SafeFormat) -> int:
    """Return the source rate when it is safe, or the closest safe rate.

    A rate of the same family wins, since its resampling ratio is a small whole number. The
    lowest rate at or above the source keeps the full bandwidth. Without one, the highest
    rate below it applies.
    """
    in_cd_family = source_rate % CD_RATE_FAMILY_HZ == 0
    family = [
        rate
        for rate in safe_format.sample_rates_hz
        if (rate % CD_RATE_FAMILY_HZ == 0) == in_cd_family
    ]
    candidates = family or list(safe_format.sample_rates_hz)
    at_or_above = [rate for rate in candidates if rate >= source_rate]
    return min(at_or_above) if at_or_above else max(candidates)


def pick_bit_depth(safe_format: SafeFormat) -> int:
    """Return the highest safe bit depth that the app writes."""
    depths = safe_format.bit_depths & WRITABLE_BIT_DEPTHS
    if not depths:
        raise ValueError(
            f"No safe bit depth for {safe_format.codec.value} matches the 16-bit and 24-bit "
            "outputs. Pick another format."
        )
    return max(depths)


def find_conversion_loss(source: AudioFormat, output: DeviceCodec) -> ConversionLoss | None:
    """Return the loss kind of a conversion, or None from lossless to lossless."""
    lossy_source = source in LOSSY_SOURCES
    if output in LOSSY_OUTPUTS:
        return ConversionLoss.LOSSY_TO_LOSSY if lossy_source else ConversionLoss.LOSSLESS_TO_LOSSY
    return ConversionLoss.LOSSY_TO_LOSSLESS if lossy_source else None
