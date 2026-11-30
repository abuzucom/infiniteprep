"""Network failures in the default fpcalc download surface and install no binary.

The tests drive FpcalcBootstrapService.install_fpcalc through the default downloader.
Only urllib.request.urlopen, the network boundary, is stubbed. A macOS platform name
selects the pinned TAR archive, and each test pins the digest of its own archive.
"""

from __future__ import annotations

import hashlib
import io
import os
import stat
import tarfile
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from infiniteprep.adapters.fingerprint import fpcalc_bootstrap as fpcalc_module
from infiniteprep.adapters.fingerprint.fpcalc_bootstrap import FpcalcBootstrapService
from tests.fixtures.call_recorder import CallRecorder

PINNED_PLATFORM = "Darwin"
PINNED_PLATFORM_KEY = "darwin"
FAKE_BINARY = b"synthetic fpcalc executable bytes"
OFFLINE_REASON = "synthetic offline network"


class RecordingResponse:
    """Stand in for a urlopen response and record each requested read size."""

    def __init__(self, body: bytes) -> None:
        """Store the body that read serves."""
        self._body = body
        self.requested_sizes: list[int] = []

    def __enter__(self) -> RecordingResponse:
        """Return the response itself, as urlopen does."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Hold no resources. Nothing to release."""
        return None

    def read(self, size: int = -1) -> bytes:
        """Return at most size bytes of the body."""
        self.requested_sizes.append(size)
        return self._body if size < 0 else self._body[:size]


def build_fpcalc_tar(payload: bytes) -> bytes:
    """Return gzip TAR bytes holding one fpcalc entry with the given payload."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        member = tarfile.TarInfo("chromaprint/fpcalc")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()


@pytest.fixture
def archive_bytes(monkeypatch: pytest.MonkeyPatch) -> bytes:
    """Pin the macOS platform and the digest of a synthetic fpcalc archive."""
    archive = build_fpcalc_tar(FAKE_BINARY)
    monkeypatch.setattr(fpcalc_module.platform, "system", CallRecorder(reply=PINNED_PLATFORM))
    digest = hashlib.sha256(archive).hexdigest()
    monkeypatch.setitem(fpcalc_module.OFFICIAL_FPCALC_SHA256, PINNED_PLATFORM_KEY, digest)
    return archive


def serve_response(monkeypatch: pytest.MonkeyPatch, response: RecordingResponse) -> None:
    """Answer every urlopen call with response."""
    monkeypatch.setattr(fpcalc_module.urllib.request, "urlopen", CallRecorder(reply=response))


def raise_on_open(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    """Make every urlopen call raise error."""

    def failing_urlopen(*_args: Any, **_kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(fpcalc_module.urllib.request, "urlopen", failing_urlopen)


def installed_names(install_dir: Path) -> list[str]:
    """Return the names in install_dir, staged files included, or none when it is absent."""
    if not install_dir.exists():
        return []
    return sorted(path.name for path in install_dir.iterdir())


def test_download_installs_whole_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, archive_bytes: bytes
) -> None:
    """A complete download installs the executable binary through the default downloader."""
    response = RecordingResponse(archive_bytes)
    serve_response(monkeypatch, response)
    install_dir = tmp_path / "bin"

    installed = FpcalcBootstrapService(install_dir=install_dir).install_fpcalc(user_consented=True)

    assert installed.read_bytes() == FAKE_BINARY
    assert installed_names(install_dir) == [installed.name]
    assert response.requested_sizes == [fpcalc_module.MAX_FPCALC_BINARY_BYTES]
    if os.name != "nt":
        assert installed.stat().st_mode & stat.S_IXUSR


@pytest.mark.usefixtures("archive_bytes")
@pytest.mark.parametrize(
    "error",
    [TimeoutError("synthetic read timeout"), urllib.error.URLError(OFFLINE_REASON)],
    ids=["timeout", "url-error"],
)
def test_download_failure_installs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: OSError
) -> None:
    """A timeout or an unreachable host surfaces the network error and installs nothing."""
    raise_on_open(monkeypatch, error)
    install_dir = tmp_path / "bin"

    with pytest.raises(type(error)):
        FpcalcBootstrapService(install_dir=install_dir).install_fpcalc(user_consented=True)

    assert installed_names(install_dir) == []


def test_truncated_download_installs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, archive_bytes: bytes
) -> None:
    """A stream that ends early fails the pinned digest and installs nothing."""
    serve_response(monkeypatch, RecordingResponse(archive_bytes[: len(archive_bytes) // 2]))
    install_dir = tmp_path / "bin"

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        FpcalcBootstrapService(install_dir=install_dir).install_fpcalc(user_consented=True)

    assert installed_names(install_dir) == []


def test_over_cap_download_installs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, archive_bytes: bytes
) -> None:
    """A stream past the read cap is cut at the cap, fails the digest, and installs nothing."""
    read_cap = len(archive_bytes) - 1
    monkeypatch.setattr(fpcalc_module, "MAX_FPCALC_BINARY_BYTES", read_cap)
    response = RecordingResponse(archive_bytes)
    serve_response(monkeypatch, response)
    install_dir = tmp_path / "bin"

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        FpcalcBootstrapService(install_dir=install_dir).install_fpcalc(user_consented=True)

    assert response.requested_sizes == [read_cap]
    assert installed_names(install_dir) == []
