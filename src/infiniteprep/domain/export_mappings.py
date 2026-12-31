"""Approximate export values that wait for or hold the DJ's approval (D167 to D170)."""

from __future__ import annotations

from dataclasses import astuple, dataclass


def _check_text(parts: tuple[object, ...], owner: str) -> None:
    """Reject a part that names nothing."""
    if any(not isinstance(part, str) or not part.strip() for part in parts):
        raise ValueError(f"{owner} needs text in each part. No part can be blank.")


@dataclass(frozen=True)
class ExporterKey:
    """Name the exporter, its version, and the destination profile an approval belongs to.

    A new exporter version or another profile starts without any approval (D170).
    """

    exporter: str
    exporter_version: str
    destination_profile: str

    def __post_init__(self) -> None:
        """Reject a key with a blank part."""
        _check_text(astuple(self), "An exporter key")


@dataclass(frozen=True)
class ValueMapping:
    """One source value and the closest value that a destination can hold.

    An approval covers this exact pair in every track. The report shows both texts.
    """

    field_name: str
    source_value: str
    target_value: str

    def __post_init__(self) -> None:
        """Reject a mapping with a blank part."""
        _check_text(astuple(self), "A value mapping")
