"""Behavioral tests for device profiles and the safe-file policy (D85, D86, D333)."""

from __future__ import annotations

import pytest

from infiniteprep.domain.device_profiles import (
    DEVICE_PROFILES,
    DeviceCodec,
    DeviceTarget,
    ProfileTier,
    SafeFilePolicy,
    resolve_safe_file_policy,
)

LOSSY_HARDWARE_DEPTHS = frozenset({16})
LOSSLESS_HARDWARE_DEPTHS = frozenset({16, 24})
RATES_UP_TO_48K = frozenset({44_100, 48_000})
RATES_UP_TO_96K = frozenset({44_100, 48_000, 88_200, 96_000})
XDJ_LOSSY_RATES = frozenset({32_000, 44_100, 48_000})
VENDOR_HOSTS = (
    "https://downloads.support.alphatheta.com/",
    "https://support.native-instruments.com/",
    "https://support.serato.com/",
    "https://help.algoriddim.com/",
)


def _codecs(policy: SafeFilePolicy) -> list[DeviceCodec]:
    """Return the codecs a policy allows, in policy order."""
    return [safe_format.codec for safe_format in policy.formats]


def _limits(policy: SafeFilePolicy, codec: DeviceCodec) -> tuple[frozenset[int], frozenset[int]]:
    """Return the sample rates and bit depths a policy allows for one codec."""
    for safe_format in policy.formats:
        if safe_format.codec is codec:
            return safe_format.sample_rates_hz, safe_format.bit_depths
    raise AssertionError(f"policy allows no {codec.value}")


@pytest.mark.parametrize(
    ("target", "tier"),
    [
        (DeviceTarget.TRAKTOR_PRO_4, ProfileTier.TIER_1),
        (DeviceTarget.XDJ_RX3, ProfileTier.TIER_1),
        (DeviceTarget.CDJ_3000, ProfileTier.TIER_1),
        (DeviceTarget.SERATO_DJ_PRO, ProfileTier.TIER_2),
        (DeviceTarget.DJAY_PRO, ProfileTier.TIER_2),
        (DeviceTarget.CDJ_3000X, ProfileTier.TIER_2),
    ],
)
def test_profile_tier_matches_issue(target: DeviceTarget, tier: ProfileTier) -> None:
    assert DEVICE_PROFILES[target].tier is tier


def test_profiles_cover_every_target() -> None:
    assert set(DEVICE_PROFILES) == set(DeviceTarget)


def test_capability_cites_vendor_source() -> None:
    for profile in DEVICE_PROFILES.values():
        for capability in profile.capabilities:
            source = capability.source
            assert source.url.startswith(VENDOR_HOSTS), (profile.target, capability.codec)
            assert source.accessed.isoformat() == "2026-12-04"
            assert source.title


def test_xdj_rx3_profile_limits() -> None:
    policy = resolve_safe_file_policy([DeviceTarget.XDJ_RX3])

    assert _codecs(policy) == [
        DeviceCodec.MP3,
        DeviceCodec.AAC,
        DeviceCodec.WAV,
        DeviceCodec.AIFF,
        DeviceCodec.FLAC,
    ]
    assert _limits(policy, DeviceCodec.MP3) == (XDJ_LOSSY_RATES, LOSSY_HARDWARE_DEPTHS)
    assert _limits(policy, DeviceCodec.AAC) == (XDJ_LOSSY_RATES, LOSSY_HARDWARE_DEPTHS)
    assert _limits(policy, DeviceCodec.FLAC) == (RATES_UP_TO_48K, LOSSLESS_HARDWARE_DEPTHS)
    assert policy.warnings == ()
    assert not policy.blocked


@pytest.mark.parametrize("target", [DeviceTarget.CDJ_3000, DeviceTarget.CDJ_3000X])
def test_cdj_3000_family_limits(target: DeviceTarget) -> None:
    policy = resolve_safe_file_policy([target])

    assert _codecs(policy) == [
        DeviceCodec.MP3,
        DeviceCodec.AAC,
        DeviceCodec.WAV,
        DeviceCodec.AIFF,
        DeviceCodec.FLAC,
        DeviceCodec.ALAC,
    ]
    assert _limits(policy, DeviceCodec.MP3) == (RATES_UP_TO_48K, LOSSY_HARDWARE_DEPTHS)
    assert _limits(policy, DeviceCodec.ALAC) == (RATES_UP_TO_96K, LOSSLESS_HARDWARE_DEPTHS)
    assert _limits(policy, DeviceCodec.WAV) == (RATES_UP_TO_96K, LOSSLESS_HARDWARE_DEPTHS)
    assert not policy.blocked


@pytest.mark.parametrize(
    "target",
    [DeviceTarget.TRAKTOR_PRO_4, DeviceTarget.SERATO_DJ_PRO, DeviceTarget.DJAY_PRO],
)
def test_software_profile_limits_unknown(target: DeviceTarget) -> None:
    profile = DEVICE_PROFILES[target]

    assert profile.capabilities
    for capability in profile.capabilities:
        assert capability.sample_rates_hz is None
        assert capability.bit_depths is None
        assert not capability.limits_verified


def test_software_profile_platform_formats() -> None:
    traktor = DEVICE_PROFILES[DeviceTarget.TRAKTOR_PRO_4].codecs
    serato = DEVICE_PROFILES[DeviceTarget.SERATO_DJ_PRO].codecs
    djay = DEVICE_PROFILES[DeviceTarget.DJAY_PRO].codecs

    # A format with a platform condition in the vendor text stays out.
    assert DeviceCodec.AAC not in traktor
    assert DeviceCodec.AAC not in serato
    assert DeviceCodec.ALAC not in serato
    assert DeviceCodec.ALAC not in djay
    assert DeviceCodec.AAC in djay
    assert {DeviceCodec.MP3, DeviceCodec.WAV, DeviceCodec.AIFF, DeviceCodec.FLAC} <= traktor
    assert {DeviceCodec.MP3, DeviceCodec.WAV, DeviceCodec.AIFF, DeviceCodec.FLAC} <= serato


def test_no_target_default_format() -> None:
    policy = resolve_safe_file_policy([])

    assert _codecs(policy) == [DeviceCodec.FLAC]
    safe_format = policy.formats[0]
    assert safe_format.max_sample_rate_hz == 48_000
    assert safe_format.max_bit_depth == 24
    assert policy.warnings == ()
    assert not policy.blocked


def test_multi_target_strictest_limits() -> None:
    policy = resolve_safe_file_policy([DeviceTarget.XDJ_RX3, DeviceTarget.CDJ_3000])

    assert _codecs(policy) == [
        DeviceCodec.MP3,
        DeviceCodec.AAC,
        DeviceCodec.WAV,
        DeviceCodec.AIFF,
        DeviceCodec.FLAC,
    ]
    assert _limits(policy, DeviceCodec.MP3) == (RATES_UP_TO_48K, LOSSY_HARDWARE_DEPTHS)
    assert _limits(policy, DeviceCodec.FLAC) == (RATES_UP_TO_48K, LOSSLESS_HARDWARE_DEPTHS)
    assert not policy.blocked


def test_multi_target_order_independent() -> None:
    forward = resolve_safe_file_policy([DeviceTarget.XDJ_RX3, DeviceTarget.CDJ_3000X])
    reverse = resolve_safe_file_policy(
        [DeviceTarget.CDJ_3000X, DeviceTarget.XDJ_RX3, DeviceTarget.CDJ_3000X]
    )

    assert forward == reverse


@pytest.mark.parametrize(
    "target",
    [DeviceTarget.TRAKTOR_PRO_4, DeviceTarget.SERATO_DJ_PRO, DeviceTarget.DJAY_PRO],
)
def test_unknown_capability_blocks_conversion(target: DeviceTarget) -> None:
    policy = resolve_safe_file_policy([target])

    assert policy.blocked
    assert policy.formats == ()
    assert policy.warnings
    display_name = DEVICE_PROFILES[target].display_name
    assert all(display_name in warning for warning in policy.warnings)


def test_unrecognized_target_blocks_conversion() -> None:
    policy = resolve_safe_file_policy(["cdj_9000"])

    assert policy.blocked
    assert policy.formats == ()
    assert any("cdj_9000" in warning for warning in policy.warnings)


def test_unrecognized_target_blocks_known() -> None:
    policy = resolve_safe_file_policy([DeviceTarget.XDJ_RX3, "cdj_9000"])

    assert policy.blocked
    assert any("cdj_9000" in warning for warning in policy.warnings)


def test_string_target_resolves_profile() -> None:
    from_string = resolve_safe_file_policy(["xdj_rx3"])

    assert from_string == resolve_safe_file_policy([DeviceTarget.XDJ_RX3])
    assert not from_string.blocked


def test_tier_1_unknown_blocks_verified() -> None:
    policy = resolve_safe_file_policy([DeviceTarget.XDJ_RX3, DeviceTarget.TRAKTOR_PRO_4])

    assert policy.blocked
    assert any("Traktor Pro 4" in warning for warning in policy.warnings)


def test_tier_2_only_unknown_blocks() -> None:
    policy = resolve_safe_file_policy([DeviceTarget.CDJ_3000X, DeviceTarget.SERATO_DJ_PRO])

    assert policy.blocked
    assert any("Serato DJ Pro" in warning for warning in policy.warnings)


def test_tier_1_verified_takes_precedence() -> None:
    policy = resolve_safe_file_policy([DeviceTarget.XDJ_RX3, DeviceTarget.SERATO_DJ_PRO])

    assert _codecs(policy) == [
        DeviceCodec.MP3,
        DeviceCodec.WAV,
        DeviceCodec.AIFF,
        DeviceCodec.FLAC,
    ]
    assert _limits(policy, DeviceCodec.FLAC) == (RATES_UP_TO_48K, LOSSLESS_HARDWARE_DEPTHS)
    assert not policy.blocked
    assert len(policy.warnings) == len(policy.formats)
    assert all("Serato DJ Pro" in warning for warning in policy.warnings)
