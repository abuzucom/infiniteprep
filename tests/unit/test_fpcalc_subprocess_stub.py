"""The real fpcalc subprocess seam runs an executable stub script installed like fpcalc.

The adapter gets no fpcalc_runner, and subprocess.run stays unpatched. A Python script
named fpcalc sits in the managed bin folder with the permission bits that
FpcalcBootstrapService sets. Only the AcoustID HTTP lookup is stubbed.
"""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

from infiniteprep.adapters.fingerprint.chromaprint_acoustid import ChromaprintAcoustIDAdapter
from infiniteprep.adapters.fingerprint.fpcalc_bootstrap import FpcalcBootstrapService
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.call_recorder import CallRecorder
from tests.fixtures.memory_repository import build_memory_repository

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows ignores shebang lines. The POSIX fpcalc stub script cannot execute there.",
)

STUB_DURATION_SEC = 187.4
STUB_FINGERPRINT = "AQADtEmUKEmUKEmU"
ARGUMENTS_FILE = "fpcalc-arguments.json"
STUB_FAILURE_EXIT = 3
# A placeholder. The stubbed lookup never sends it anywhere.
STUB_API_KEY = "placeholder-acoustid-key"
ACOUSTID_PAYLOAD = {
    "status": "ok",
    "results": [
        {
            "id": "acoustid-synthetic-1",
            "score": 0.97,
            "recordings": [
                {"id": "recording-1", "title": "The Dream", "artists": [{"name": "Deep Dish"}]},
            ],
        },
    ],
}


def install_stub_fpcalc(install_dir: Path, body_lines: list[str]) -> None:
    """Write an executable Python fpcalc into install_dir with the bootstrap mode bits."""
    install_dir.mkdir(parents=True, exist_ok=True)
    binary = install_dir / FpcalcBootstrapService(install_dir=install_dir).binary_filename()
    binary.write_text("\n".join([f"#!{sys.executable}", *body_lines, ""]), encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)


def json_stub_lines() -> list[str]:
    """Return a script body that records its arguments and prints fpcalc -json output."""
    output = json.dumps({"duration": STUB_DURATION_SEC, "fingerprint": STUB_FINGERPRINT})
    return [
        "import json, pathlib, sys",
        "arguments = json.dumps(sys.argv[1:])",
        f"pathlib.Path(__file__).with_name({ARGUMENTS_FILE!r}).write_text(arguments)",
        f"print({output!r})",
    ]


def build_adapter(install_dir: Path, lookup: CallRecorder) -> ChromaprintAcoustIDAdapter:
    """Return an adapter on the managed bin folder with the given lookup stub."""
    return ChromaprintAcoustIDAdapter(
        build_memory_repository(),
        api_key=STUB_API_KEY,
        bootstrap_service=FpcalcBootstrapService(install_dir=install_dir),
        http_get_json=lookup,
    )


def test_fpcalc_stub_feeds_acoustid_lookup(tmp_path: Path) -> None:
    """The stub runs with -json and the audio path, and its output reaches the lookup."""
    install_dir = tmp_path / "bin"
    install_stub_fpcalc(install_dir, json_stub_lines())
    audio = create_wav_fixture(tmp_path / "crate" / "track.wav")
    lookup = CallRecorder(1, reply=ACOUSTID_PAYLOAD)

    result = build_adapter(install_dir, lookup).identify(audio)

    recorded = json.loads((install_dir / ARGUMENTS_FILE).read_text(encoding="utf-8"))
    assert recorded == ["-json", str(audio)]
    assert result.warnings == []
    assert result.raw_fingerprint == STUB_FINGERPRINT
    assert result.duration == STUB_DURATION_SEC
    [params] = lookup
    assert params["fingerprint"] == STUB_FINGERPRINT
    assert params["duration"] == str(round(STUB_DURATION_SEC))
    [match] = result.matches
    assert match.recording_ids == ["recording-1"]
    assert match.artist == "Deep Dish"


def test_fpcalc_stub_failure_becomes_warning(tmp_path: Path) -> None:
    """A nonzero fpcalc exit returns a warning result and sends no lookup."""
    install_dir = tmp_path / "bin"
    install_stub_fpcalc(install_dir, ["import sys", f"sys.exit({STUB_FAILURE_EXIT})"])
    audio = create_wav_fixture(tmp_path / "crate" / "track.wav")
    lookup = CallRecorder(1, reply=ACOUSTID_PAYLOAD)

    result = build_adapter(install_dir, lookup).identify(audio)

    assert result.raw_fingerprint is None
    assert result.matches == []
    [warning] = result.warnings
    assert "fpcalc execution failed" in warning
    assert lookup == []
