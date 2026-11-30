"""Boundary tests for ArtworkService.normalize_image_bytes and its guarded decoder.

Every image comes from QImage or a hand-built BMP inside the test. The service sets the
process-wide QImageReader allocation limit. A fixture puts the prior limit back.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator

import pytest
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage, QImageReader

from infiniteprep.services.artwork_service import (
    MAX_ARTWORK_BYTES,
    MAX_DECODE_DIMENSION,
    QT_ALLOCATION_LIMIT_MB,
    ArtworkService,
)

FILL_COLOR = "#2563eb"
MAX_DIMENSION = 800
# QImage.scaled rounds the short side to whole pixels.
ROUNDING_TOLERANCE_PX = 1
SMALL_WIDTH = 300
SMALL_HEIGHT = 200
# PNG signature (8 bytes) plus the IHDR chunk (25 bytes): a header with no pixel data.
PNG_HEADER_ONLY_BYTES = 33
# BMP file header and BITMAPINFOHEADER sizes, 24-bit pixels, and the 4-byte row alignment.
BMP_FILE_HEADER_BYTES = 14
BMP_INFO_HEADER_BYTES = 40
BMP_BITS_PER_PIXEL = 24
BMP_BYTES_PER_PIXEL = 3
BMP_ROW_ALIGNMENT = 4
BMP_PLANES = 1
BMP_UNCOMPRESSED = 0


@pytest.fixture(autouse=True)
def restore_allocation_limit() -> Iterator[None]:
    """Put back the QImageReader allocation limit that the service changes."""
    original_limit = QImageReader.allocationLimit()
    yield
    QImageReader.setAllocationLimit(original_limit)


def encode_png(width: int, height: int) -> bytes:
    """Return PNG bytes of a solid width x height image."""
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(FILL_COLOR))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    buffer.close()
    return bytes(data.data())


def decode_jpeg(jpeg_bytes: bytes) -> QImage:
    """Decode the JPEG bytes the service returns."""
    image = QImage.fromData(jpeg_bytes, "JPG")
    assert not image.isNull()
    return image


def build_top_down_bmp(width: int, height: int) -> bytes:
    """Return a 24-bit top-down BMP. Its header stores the height as a negative number."""
    row_bytes = -(-width * BMP_BYTES_PER_PIXEL // BMP_ROW_ALIGNMENT) * BMP_ROW_ALIGNMENT
    pixel_bytes = bytes(row_bytes * height)
    offset = BMP_FILE_HEADER_BYTES + BMP_INFO_HEADER_BYTES
    file_header = struct.pack("<2sIHHI", b"BM", offset + len(pixel_bytes), 0, 0, offset)
    info_header = struct.pack(
        "<IiiHHIIiiII",
        BMP_INFO_HEADER_BYTES,
        width,
        -height,
        BMP_PLANES,
        BMP_BITS_PER_PIXEL,
        BMP_UNCOMPRESSED,
        len(pixel_bytes),
        0,
        0,
        0,
        0,
    )
    return file_header + info_header + pixel_bytes


def header_size_is_valid(image_bytes: bytes) -> bool:
    """Return whether QImageReader reports a valid size from the image header."""
    # QBuffer keeps a pointer to the array. The local name holds the array for the read.
    data = QByteArray(image_bytes)
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    is_valid = QImageReader(buffer).size().isValid()
    buffer.close()
    return is_valid


def test_normalize_empty_payload_rejected() -> None:
    """An empty payload raises before any decode."""
    with pytest.raises(ValueError, match="empty or exceeds"):
        ArtworkService().normalize_image_bytes(b"")


def test_normalize_oversized_payload_rejected() -> None:
    """A payload one byte above MAX_ARTWORK_BYTES raises before any decode."""
    with pytest.raises(ValueError, match="empty or exceeds"):
        ArtworkService().normalize_image_bytes(bytes(MAX_ARTWORK_BYTES + 1))


@pytest.mark.parametrize(
    ("width", "height"),
    [(1600, 400), (400, 1600), (1000, 700), (1203, 801)],
    ids=["wide", "tall", "landscape", "odd-sizes"],
)
def test_normalize_keeps_aspect_ratio(width: int, height: int) -> None:
    """A rectangular image fits max_dimension on its long side and keeps its aspect ratio."""
    output = decode_jpeg(ArtworkService().normalize_image_bytes(encode_png(width, height)))

    long_side = max(width, height)
    expected_width = width * MAX_DIMENSION / long_side
    expected_height = height * MAX_DIMENSION / long_side
    assert max(output.width(), output.height()) == MAX_DIMENSION
    assert abs(output.width() - expected_width) <= ROUNDING_TOLERANCE_PX
    assert abs(output.height() - expected_height) <= ROUNDING_TOLERANCE_PX


def test_normalize_small_image_not_upscaled() -> None:
    """An image already within max_dimension keeps its size."""
    jpeg_bytes = ArtworkService().normalize_image_bytes(encode_png(SMALL_WIDTH, SMALL_HEIGHT))

    output = decode_jpeg(jpeg_bytes)
    assert (output.width(), output.height()) == (SMALL_WIDTH, SMALL_HEIGHT)


@pytest.mark.parametrize("max_dimension", [0, -1], ids=["zero", "negative"])
def test_normalize_nonpositive_dimension_returns_empty(max_dimension: int) -> None:
    """A non-positive max_dimension scales to a null image and returns empty bytes."""
    jpeg_bytes = ArtworkService().normalize_image_bytes(
        encode_png(SMALL_WIDTH, SMALL_HEIGHT), max_dimension=max_dimension
    )

    assert jpeg_bytes == b""


def test_normalize_sets_allocation_limit() -> None:
    """A normalize call caps the QImageReader allocation limit at QT_ALLOCATION_LIMIT_MB."""
    QImageReader.setAllocationLimit(QT_ALLOCATION_LIMIT_MB * 2)

    ArtworkService().normalize_image_bytes(encode_png(SMALL_WIDTH, SMALL_HEIGHT))

    assert QImageReader.allocationLimit() == QT_ALLOCATION_LIMIT_MB


def build_corrupt_bytes(kind: str) -> bytes:
    """Return image bytes that no decoder reads whole, picked by kind."""
    png_bytes = encode_png(SMALL_WIDTH, SMALL_HEIGHT)
    corrupt_by_kind = {
        "garbage": b"not an image at all",
        "png-header-only": png_bytes[:PNG_HEADER_ONLY_BYTES],
        "png-truncated": png_bytes[: len(png_bytes) // 2],
    }
    return corrupt_by_kind[kind]


@pytest.mark.parametrize("kind", ["garbage", "png-header-only", "png-truncated"])
def test_decode_rejects_corrupt_bytes(kind: str) -> None:
    """Unreadable or truncated image bytes decode to a null image and raise ValueError."""
    with pytest.raises(ValueError, match="Invalid or unsupported cover art"):
        ArtworkService().normalize_image_bytes(build_corrupt_bytes(kind))


def test_decode_rejects_oversized_decoded_image() -> None:
    """A top-down BMP hides its size from the header check and fails the decoded check."""
    bmp_bytes = build_top_down_bmp(MAX_DECODE_DIMENSION + 1, 1)
    # The negative header height makes QImageReader.size() invalid. Only the check after
    # the decode sees the width.
    assert not header_size_is_valid(bmp_bytes)

    with pytest.raises(ValueError, match="Decoded image exceeds maximum pixel count"):
        ArtworkService().normalize_image_bytes(bmp_bytes)
