"""Tests for the safe output formats and the quality loss kinds of a conversion."""

from __future__ import annotations

from itertools import combinations

import pytest

from infiniteprep.domain.conversion_choice import (
    ConversionLoss,
    find_conversion_loss,
    list_blocking_names,
    list_format_choices,
    pick_bit_depth,
    pick_preferred_format,
    pick_sample_rate,
)
from infiniteprep.domain.device_profiles import (
    DeviceCodec,
    DeviceTarget,
    SafeFilePolicy,
    SafeFormat,
    resolve_safe_file_policy,
)
from infiniteprep.domain.enums import AudioFormat

CD_AND_DAT_RATES = frozenset({44_100, 48_000})


def build_policy(*codecs: DeviceCodec) -> SafeFilePolicy:
    """Return a policy that allows the given codecs at 44.1 and 48 kHz."""
    formats = tuple(SafeFormat(codec, CD_AND_DAT_RATES, frozenset({16, 24})) for codec in codecs)
    return SafeFilePolicy(formats, ())


def test_choices_follow_lossless_order() -> None:
    """FLAC leads, AIFF and WAV follow, and MP3 comes last."""
    policy = resolve_safe_file_policy([DeviceTarget.XDJ_RX3])
    choices = [choice.codec for choice in list_format_choices(policy)]
    assert choices == [DeviceCodec.FLAC, DeviceCodec.AIFF, DeviceCodec.WAV, DeviceCodec.MP3]


def test_choices_drop_unwritable_codecs() -> None:
    """The app writes no AAC, ALAC, or Ogg Vorbis output, so no choice names one."""
    policy = build_policy(DeviceCodec.ALAC, DeviceCodec.AAC, DeviceCodec.OGG_VORBIS)
    assert list_format_choices(policy) == ()


@pytest.mark.parametrize(
    "targets",
    [
        [],
        [DeviceTarget.XDJ_RX3],
        [DeviceTarget.CDJ_3000, DeviceTarget.SERATO_DJ_PRO],
    ],
)
def test_preferred_format_is_flac(targets: list[DeviceTarget]) -> None:
    """FLAC needs no question where every target plays it."""
    preferred = pick_preferred_format(resolve_safe_file_policy(targets))
    assert preferred is not None
    assert preferred.codec is DeviceCodec.FLAC


def test_rejected_flac_needs_a_choice() -> None:
    """A policy without FLAC yields no silent pick and lists AIFF ahead of WAV."""
    policy = build_policy(DeviceCodec.MP3, DeviceCodec.WAV, DeviceCodec.AIFF)
    assert pick_preferred_format(policy) is None
    choices = [choice.codec for choice in list_format_choices(policy)]
    assert choices == [DeviceCodec.AIFF, DeviceCodec.WAV, DeviceCodec.MP3]


def test_blocked_policy_has_no_choice() -> None:
    """Traktor states no limits, so its policy offers nothing."""
    policy = resolve_safe_file_policy([DeviceTarget.TRAKTOR_PRO_4])
    assert pick_preferred_format(policy) is None
    assert list_format_choices(policy) == ()


@pytest.mark.parametrize(
    ("targets", "expected"),
    [
        (["traktor_pro_4", "xdj_rx3", "serato_dj_pro"], ["Traktor Pro 4"]),
        (["serato_dj_pro", "djay_pro"], ["Serato DJ Pro", "djay Pro"]),
        (["xdj_rx3", "serato_dj_pro"], []),
        (["old_player"], []),
        ([], []),
    ],
)
def test_blocking_names_match_policy(targets: list[str], expected: list[str]) -> None:
    """The names cover the targets without published limits that block the policy."""
    assert list_blocking_names(targets) == expected


@pytest.mark.parametrize("size", range(len(DeviceTarget) + 1))
def test_blocking_names_cover_selections(size: int) -> None:
    """Every blocked selection names a target, and the policy blocks a format for each name."""
    for selection in combinations(DeviceTarget, size):
        policy = resolve_safe_file_policy(selection)
        names = list_blocking_names([target.value for target in selection])
        assert bool(names) == policy.blocked
        for name in names:
            assert any(name in text and "stays blocked" in text for text in policy.warnings)


@pytest.mark.parametrize(
    ("source_rate", "allowed", "expected"),
    [
        (44_100, {44_100, 48_000}, 44_100),
        (96_000, {44_100, 48_000}, 48_000),
        (88_200, {44_100, 48_000}, 44_100),
        (96_000, {44_100, 48_000, 88_200, 96_000}, 96_000),
        (192_000, {44_100, 48_000, 88_200, 96_000}, 96_000),
        (176_400, {44_100, 48_000, 88_200, 96_000}, 88_200),
        (32_000, {44_100, 48_000}, 48_000),
        (22_050, {44_100, 48_000}, 44_100),
        (96_000, {44_100}, 44_100),
    ],
)
def test_sample_rate_stays_in_family(source_rate: int, allowed: set[int], expected: int) -> None:
    """A safe rate stays, and another rate moves to the closest one of its family."""
    safe_format = SafeFormat(DeviceCodec.FLAC, frozenset(allowed), frozenset({24}))
    assert pick_sample_rate(source_rate, safe_format) == expected


@pytest.mark.parametrize(("allowed", "expected"), [({16, 24}, 24), ({16}, 16), ({16, 32}, 16)])
def test_bit_depth_respects_limit(allowed: set[int], expected: int) -> None:
    """The output takes the highest safe depth that the app writes."""
    safe_format = SafeFormat(DeviceCodec.WAV, CD_AND_DAT_RATES, frozenset(allowed))
    assert pick_bit_depth(safe_format) == expected


def test_unwritable_bit_depth_is_refused() -> None:
    """A format without a 16-bit or 24-bit depth raises a clear error."""
    safe_format = SafeFormat(DeviceCodec.WAV, CD_AND_DAT_RATES, frozenset({8}))
    with pytest.raises(ValueError, match="bit depth"):
        pick_bit_depth(safe_format)


@pytest.mark.parametrize(
    ("source", "output", "expected"),
    [
        (AudioFormat.WAV, DeviceCodec.MP3, ConversionLoss.LOSSLESS_TO_LOSSY),
        (AudioFormat.FLAC, DeviceCodec.MP3, ConversionLoss.LOSSLESS_TO_LOSSY),
        (AudioFormat.MP3, DeviceCodec.MP3, ConversionLoss.LOSSY_TO_LOSSY),
        (AudioFormat.OGG, DeviceCodec.MP3, ConversionLoss.LOSSY_TO_LOSSY),
        (AudioFormat.MP3, DeviceCodec.FLAC, ConversionLoss.LOSSY_TO_LOSSLESS),
        (AudioFormat.OGG, DeviceCodec.WAV, ConversionLoss.LOSSY_TO_LOSSLESS),
        (AudioFormat.AIFF, DeviceCodec.FLAC, None),
    ],
)
def test_loss_kind_names_both_ends(
    source: AudioFormat, output: DeviceCodec, expected: ConversionLoss | None
) -> None:
    """Each source and output pair maps to one loss kind, or none for lossless to lossless."""
    assert find_conversion_loss(source, output) is expected
