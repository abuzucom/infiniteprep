"""Download GiantSteps key previews for the MODEL-R research run (issue 174, D227).

The previews stay on the CI runner. The run never commits or redistributes them. The
sources and the MD5 check mirror the dataset's own audio_dl.sh.
"""

from __future__ import annotations

import hashlib
import re
import urllib.request
from pathlib import Path

PRIMARY_BASE_URL = "https://www.cp.jku.at/datasets/giantsteps/backup/"
BACKUP_BASE_URL = "https://geo-samples.beatport.com/lofi/"
SOURCE_NAMES = ("primary", "backup")
USER_AGENT = "giantsteps-research-run"
DOWNLOAD_TIMEOUT_SECONDS = 60
# A two-minute preview holds about 1.5 MB. The cap stops an oversized response.
MAX_PREVIEW_BYTES = 20 * 1024 * 1024

# A stem comes from a file name in the dataset checkout. The pattern keeps path
# separators and URL syntax out of the request URL and the output path.
TRACK_STEM_PATTERN = re.compile(r"[0-9]+\.LOFI")
MD5_HEX_PATTERN = re.compile(r"[0-9a-f]{32}")


def build_preview_urls(stem: str) -> tuple[str, str]:
    """Return the primary and backup URL of one preview. Reject an unsafe stem."""
    if TRACK_STEM_PATTERN.fullmatch(stem) is None:
        raise ValueError(f"Track stem {stem!r} must look like '<digits>.LOFI'.")
    return (f"{PRIMARY_BASE_URL}{stem}.mp3", f"{BACKUP_BASE_URL}{stem}.mp3")


def matches_md5_digest(payload: bytes, expected_hex: str) -> bool:
    """Return whether the payload matches the dataset's published MD5 checksum."""
    # MD5 serves as the dataset's download checksum. It detects corruption only and
    # protects no secret. The dataset publishes no stronger digest.
    actual_hex = hashlib.md5(payload, usedforsecurity=False).hexdigest()
    return actual_hex == expected_hex.strip().lower()


def fetch_url_bytes(url: str) -> bytes | None:
    """Return the response body of one HTTPS request, or None after a failure."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
            payload = response.read(MAX_PREVIEW_BYTES + 1)
    except OSError as error:
        # URLError, HTTPError, and socket timeouts all derive from OSError.
        print(f"download failed: {url}: {type(error).__name__}")
        return None
    if len(payload) > MAX_PREVIEW_BYTES:
        print(f"download rejected: {url}: body exceeds {MAX_PREVIEW_BYTES} bytes")
        return None
    return payload


def fetch_verified_preview(stem: str, expected_md5: str) -> tuple[bytes, str] | None:
    """Return the first payload that matches the checksum, with its source name."""
    for source_name, url in zip(SOURCE_NAMES, build_preview_urls(stem), strict=True):
        payload = fetch_url_bytes(url)
        if payload is not None and matches_md5_digest(payload, expected_md5):
            return payload, source_name
    return None


def read_expected_md5(md5_file: Path) -> str:
    """Read one checksum file. Raise ValueError when it holds no MD5 value."""
    expected_md5 = md5_file.read_text(encoding="ascii").strip().lower()
    if MD5_HEX_PATTERN.fullmatch(expected_md5) is None:
        raise ValueError(f"Checksum file {md5_file.name} holds no 32-digit MD5 value.")
    return expected_md5


def download_previews(md5_dir: Path, audio_dir: Path, limit: int | None) -> dict[str, int]:
    """Download every listed preview into audio_dir and return counts per outcome."""
    audio_dir.mkdir(parents=True, exist_ok=True)
    counts = {"listed": 0, "cached": 0, "primary": 0, "backup": 0, "failed": 0}
    md5_files = sorted(md5_dir.glob("*.md5"))
    for md5_file in md5_files[:limit]:
        counts["listed"] += 1
        expected_md5 = read_expected_md5(md5_file)
        target = audio_dir / f"{md5_file.stem}.mp3"
        if target.is_file() and matches_md5_digest(target.read_bytes(), expected_md5):
            counts["cached"] += 1
            continue
        verified = fetch_verified_preview(md5_file.stem, expected_md5)
        if verified is None:
            counts["failed"] += 1
            continue
        payload, source_name = verified
        target.write_bytes(payload)
        counts[source_name] += 1
    return counts
