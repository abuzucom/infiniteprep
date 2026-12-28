"""Tests that each guard in the analyzers, adapters, and settings runs before the use."""

from __future__ import annotations

import http.client
import subprocess
from pathlib import Path
from typing import Any

import keyring
import numpy as np
import pytest
import soundfile as sf
from keyring.errors import PasswordDeleteError

from infiniteprep.adapters.analyzers.local_dsp import LocalDspAnalyzer
from infiniteprep.adapters.analyzers.windowed_key import FullTrackDspAnalyzer
from infiniteprep.adapters.catalog.itunes import ItunesSearchAdapter, RequestLimiter
from infiniteprep.adapters.fingerprint import chromaprint_acoustid
from infiniteprep.adapters.fingerprint.chromaprint_acoustid import ChromaprintAcoustIDAdapter
from infiniteprep.adapters.http_json import cached_lookup
from infiniteprep.adapters.llm import ollama_bootstrap
from infiniteprep.adapters.llm.ollama_bootstrap import OllamaBootstrapService
from infiniteprep.config.credentials import FORGET_FAILED_EXIT_CODE, forget_all_credentials
from infiniteprep.config.settings import validate_endpoint_url
from infiniteprep.domain.playlist_export_names import MAX_NAME_LENGTH, sanitize_export_name
from infiniteprep.domain.ports import MetadataSearchQuery
from infiniteprep.domain.similarity import string_similarity
from tests.fixtures.memory_keyring import MemoryKeyring
from tests.fixtures.memory_repository import build_memory_repository

RATE = 44_100
TONE_HZ = 440.0


@pytest.fixture
def restore_keyring() -> Any:
    """Put the real keyring backend back after the test."""
    previous = keyring.get_keyring()
    yield
    keyring.set_keyring(previous)


def write_float_wav(path: Path, bad_sample: float | None) -> Path:
    """Write a float WAV tone, with one sample replaced when bad_sample is given."""
    samples = 0.5 * np.sin(2 * np.pi * TONE_HZ * np.arange(RATE * 4) / RATE)
    if bad_sample is not None:
        samples[RATE] = bad_sample
    sf.write(str(path), samples, RATE, subtype="FLOAT")
    return path


@pytest.mark.parametrize("analyzer", [LocalDspAnalyzer, FullTrackDspAnalyzer])
@pytest.mark.parametrize("bad_sample", [float("nan"), float("inf")], ids=["nan", "inf"])
def test_nonfinite_audio_gives_no_result(
    tmp_path: Path, analyzer: type[LocalDspAnalyzer], bad_sample: float
) -> None:
    """One nonfinite sample gives a decode warning instead of an invented BPM and key."""
    result = analyzer().analyze(write_float_wav(tmp_path / "bad.wav", bad_sample))
    assert (result.bpm, result.key_tonic, result.key_mode) == (None, None, None)
    assert "nonfinite" in result.warnings[0]


def test_empty_audio_reports_decode_failure(tmp_path: Path) -> None:
    """A stream that decodes to no frame reports a failure instead of a clean result."""
    path = tmp_path / "empty.wav"
    sf.write(str(path), np.zeros(0), RATE)
    assert "no audio" in LocalDspAnalyzer().analyze(path).warnings[0]


def build_itunes(payload: dict[str, Any], calls: list[dict[str, str]]) -> ItunesSearchAdapter:
    """Return an iTunes adapter that answers every request with payload."""

    def answer(_url: str, params: dict[str, str]) -> dict[str, Any]:
        calls.append(params)
        return payload

    return ItunesSearchAdapter(build_memory_repository(), answer, limiter=RequestLimiter(0.0))


def test_huge_itunes_duration_is_dropped() -> None:
    """A duration past the float range reads as absent."""
    row = {"trackId": 1, "artistName": "Artist", "trackName": "Title", "trackTimeMillis": 10**400}
    adapter = build_itunes({"results": [row]}, [])
    [candidate] = adapter.search(MetadataSearchQuery(artist="Artist", title="Title"))
    assert candidate.duration is None


@pytest.mark.parametrize(
    "query", [MetadataSearchQuery(title="Title"), MetadataSearchQuery(artist="Artist")]
)
def test_one_sided_itunes_query_skipped(query: MetadataSearchQuery) -> None:
    """A query that no row can match sends no request."""
    calls: list[dict[str, str]] = []
    assert build_itunes({"results": []}, calls).search(query) == []
    assert calls == []


def test_broken_http_reply_fails_lookup() -> None:
    """A garbage HTTP reply fails one lookup instead of the batch."""

    def fail() -> object:
        raise http.client.BadStatusLine("garbage")

    assert (
        cached_lookup(
            build_memory_repository(),
            cache_key="key",
            provider="provider",
            label="Provider",
            ttl_seconds=60,
            fetch=fail,
        )
        is None
    )


def test_broken_ollama_reply_lists_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A garbage reply from the Ollama server returns an empty model list."""

    def fail(*_args: object, **_kwargs: object) -> object:
        raise http.client.BadStatusLine("garbage")

    monkeypatch.setattr(ollama_bootstrap.urllib.request, "urlopen", fail)
    assert OllamaBootstrapService().list_installed_models() == []


@pytest.mark.parametrize(
    "url",
    ["http://localhost:99999/v1", "http://[::1", f"https://{'a' * 70}.example.test/v1"],
    ids=["port", "bracket", "label"],
)
def test_malformed_endpoint_returns_reason(url: str) -> None:
    """A URL that cannot be parsed or resolved returns a reason instead of raising."""
    valid, reason = validate_endpoint_url(url, resolve_dns=True)
    assert not valid
    assert reason


@pytest.mark.parametrize("output", ["[]", "null", '{"duration": null, "fingerprint": null}'])
def test_odd_fpcalc_output_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, output: str
) -> None:
    """Unexpected fpcalc JSON becomes a warning for that file."""
    completed = subprocess.CompletedProcess([], 0, stdout=output, stderr="")
    monkeypatch.setattr(chromaprint_acoustid.subprocess, "run", lambda *_a, **_k: completed)
    adapter = ChromaprintAcoustIDAdapter(build_memory_repository(), api_key="placeholder")
    monkeypatch.setattr(adapter.bootstrap, "resolve_fpcalc_path", lambda: tmp_path / "fpcalc")
    result = adapter.identify(tmp_path / "track.wav")
    assert result.raw_fingerprint is None
    assert "fpcalc execution failed" in result.warnings[0]


def test_blank_text_has_no_similarity() -> None:
    """Two texts that hold only spaces do not count as a match."""
    assert string_similarity("  ", "   ") == 0.0


@pytest.mark.parametrize("name", ["a" * 254 + " bbb", "a" * 254 + "..b"], ids=["space", "dot"])
def test_cut_name_drops_trailing_mark(name: str) -> None:
    """A cut that ends on a space or a dot removes that mark too."""
    assert sanitize_export_name(name) == "a" * 254


def test_cut_reserved_name_is_prefixed() -> None:
    """A name that the cut turns into a device name still gains the prefix."""
    assert sanitize_export_name("CON" + " " * MAX_NAME_LENGTH + "b") == "_CON"


class DenyingKeyring(MemoryKeyring):
    """A backend that reports a refused delete the way it reports an absent key."""

    def delete_password(self, service: str, username: str) -> None:
        """Refuse every delete."""
        raise PasswordDeleteError("access denied")


def test_refused_delete_is_not_success(restore_keyring: None) -> None:
    """A key that is still stored after a refused delete gives the failure code."""
    backend = DenyingKeyring()
    backend.set_password("InfinitePrep", "discogs_token", "placeholder")
    keyring.set_keyring(backend)
    assert forget_all_credentials() == FORGET_FAILED_EXIT_CODE
