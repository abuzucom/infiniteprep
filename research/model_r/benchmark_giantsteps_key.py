"""Run the MODEL-R GiantSteps key benchmark inside a CI research run (issue 174, D227).

Subcommands:
    download     Fetch the previews listed in the dataset checkout and check each MD5.
    fetch-model  Fetch the pinned drone v2 model file and check its SHA-256.
    score        Score one method group on the downloaded previews.

The audio and the model stay on the runner. The run commits and uploads neither.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import platform
import sys
import time
from collections.abc import Callable
from functools import partial
from importlib import metadata
from pathlib import Path
from types import ModuleType

from giantsteps_audio import download_previews, fetch_url_bytes
from key_estimators import (
    KRUMHANSL_KESSLER,
    TEMPERLEY_CBMS,
    KeyProfile,
    compute_stft_chroma,
    match_key_profile,
)
from key_scoring import KeyLabel, parse_key_label, summarize_key_scores

from infiniteprep.adapters.analyzers import local_dsp

Estimator = Callable[[Path], KeyLabel | None]
Track = tuple[Path, KeyLabel]

REPORTED_PACKAGES = ("numpy", "soundfile", "onnxruntime", "librosa", "numba", "soxr")
METHOD_GROUPS = ("baselines", "drone")
EXIT_FAILURE = 1
SCORE_DECIMALS = 2
CPU_DECIMALS = 3


def estimate_with_app(audio_path: Path) -> KeyLabel | None:
    """Estimate a key with the app's shipped estimator."""
    mono, sample_rate = local_dsp.read_bounded_mono_pcm(audio_path)
    pitch_class, mode, _ = local_dsp.estimate_key_from_chroma(mono, sample_rate)
    if pitch_class is None or mode is None:
        return None
    return KeyLabel(local_dsp.PITCH_CLASSES_ORDERED.index(pitch_class), mode.value)


def estimate_with_profile(audio_path: Path, profile: KeyProfile) -> KeyLabel | None:
    """Estimate a key from full-track STFT chroma and one key profile."""
    mono, sample_rate = local_dsp.read_bounded_mono_pcm(audio_path)
    return match_key_profile(compute_stft_chroma(mono, sample_rate), profile)


def build_estimators(method_group: str, model_path: Path | None) -> dict[str, Estimator]:
    """Return the named estimators of one method group."""
    if method_group == "baselines":
        return {
            "app-current (30 s FFT chroma, Krumhansl-Kessler)": estimate_with_app,
            "stft-chroma + Krumhansl-Kessler": partial(
                estimate_with_profile, profile=KRUMHANSL_KESSLER
            ),
            "stft-chroma + Temperley CBMS": partial(estimate_with_profile, profile=TEMPERLEY_CBMS),
        }
    if model_path is None:
        raise ValueError("The drone method group needs --model-path.")
    drone = load_drone_module()
    model_bytes = drone.read_verified_model(model_path, drone.DRONE_MODEL_SHA256)
    estimator = drone.DroneKeyEstimator(model_bytes)
    return {"drone v2 (ONNX Runtime, librosa CQT)": estimator.estimate_key}


def load_drone_module() -> ModuleType:
    """Load the model module, present only in the model environment of the runner."""
    return importlib.import_module("drone_estimator")


def load_tracks(dataset_dir: Path, audio_dir: Path) -> list[Track]:
    """Pair each downloaded preview with its reference key."""
    tracks = []
    for audio_path in sorted(audio_dir.glob("*.mp3")):
        key_file = dataset_dir / "annotations" / "key" / f"{audio_path.stem}.key"
        tracks.append((audio_path, parse_key_label(key_file.read_text(encoding="ascii"))))
    return tracks


def run_estimator(name: str, estimator: Estimator, tracks: list[Track]) -> dict[str, object]:
    """Score one estimator on every track and measure its CPU time."""
    pairs = []
    failures = 0
    started = time.process_time()
    for audio_path, reference in tracks:
        try:
            estimate = estimator(audio_path)
        except (OSError, ValueError, RuntimeError) as error:
            # A decode or inference failure counts as a wrong answer and stays visible.
            detail = " ".join(str(error).split())
            print(f"{name}: {audio_path.name}: {type(error).__name__}: {detail}")
            failures += 1
            estimate = None
        pairs.append((reference, estimate))
    cpu_seconds = time.process_time() - started
    row: dict[str, object] = {"method": name, "failures": failures}
    row.update(summarize_key_scores(pairs))
    row["mean_cpu_seconds"] = cpu_seconds / len(tracks) if tracks else 0.0
    return row


def describe_environment() -> dict[str, str]:
    """Return the interpreter, platform, and package versions of this run."""
    environment = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cpu_count": str(os.cpu_count()),
    }
    for package in REPORTED_PACKAGES:
        try:
            environment[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            environment[package] = "not installed"
    return environment


def format_markdown(rows: list[dict[str, object]], environment: dict[str, str]) -> str:
    """Render the result rows and the environment as a Markdown report."""
    lines = [
        "| Method | Tracks | Accuracy % | Weighted, fifth above | Weighted, both fifths "
        "| Mean CPU s per preview | Failures |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row['method']} | {row['tracks']} "
            f"| {round(float(row['accuracy_percent']), SCORE_DECIMALS)} "
            f"| {round(float(row['weighted_ascending_fifths']), SCORE_DECIMALS)} "
            f"| {round(float(row['weighted_both_fifths']), SCORE_DECIMALS)} "
            f"| {round(float(row['mean_cpu_seconds']), CPU_DECIMALS)} | {row['failures']} |"
        )
    lines.append("")
    lines.extend(f"- {name}: {value}" for name, value in environment.items())
    return "\n".join(lines) + "\n"


def publish_report(report: str, payload: dict[str, object], output_path: Path) -> None:
    """Print the report, add it to the job summary, and write the JSON results."""
    print(report)
    output_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as summary_file:
            summary_file.write(report)


def run_download(arguments: argparse.Namespace) -> int:
    """Download the previews and fail when none arrives."""
    counts = download_previews(arguments.dataset_dir / "md5", arguments.audio_dir, arguments.limit)
    print(json.dumps(counts))
    available = counts["cached"] + counts["primary"] + counts["backup"]
    return 0 if available > 0 else EXIT_FAILURE


def run_fetch_model(arguments: argparse.Namespace) -> int:
    """Download the pinned model file and fail on a digest mismatch."""
    drone = load_drone_module()
    model_bytes = fetch_url_bytes(drone.DRONE_MODEL_URL)
    if model_bytes is None:
        return EXIT_FAILURE
    arguments.output.write_bytes(model_bytes)
    drone.read_verified_model(arguments.output, drone.DRONE_MODEL_SHA256)
    print(f"model verified: {len(model_bytes)} bytes, SHA-256 {drone.DRONE_MODEL_SHA256}")
    return 0


def run_score(arguments: argparse.Namespace) -> int:
    """Score one method group and publish the report."""
    tracks = load_tracks(arguments.dataset_dir, arguments.audio_dir)
    if not tracks:
        print("No preview found. Run the download subcommand first.")
        return EXIT_FAILURE
    estimators = build_estimators(arguments.methods, arguments.model_path)
    rows = [run_estimator(name, estimator, tracks) for name, estimator in estimators.items()]
    environment = describe_environment()
    payload: dict[str, object] = {"rows": rows, "environment": environment}
    publish_report(format_markdown(rows, environment), payload, arguments.output)
    return 0


def parse_arguments(argv: list[str]) -> argparse.Namespace:
    """Parse the command line of the benchmark."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    download = commands.add_parser("download")
    download.add_argument("--dataset-dir", type=Path, required=True)
    download.add_argument("--audio-dir", type=Path, required=True)
    download.add_argument("--limit", type=int, default=None)
    download.set_defaults(handler=run_download)

    fetch_model = commands.add_parser("fetch-model")
    fetch_model.add_argument("--output", type=Path, required=True)
    fetch_model.set_defaults(handler=run_fetch_model)

    score = commands.add_parser("score")
    score.add_argument("--dataset-dir", type=Path, required=True)
    score.add_argument("--audio-dir", type=Path, required=True)
    score.add_argument("--methods", choices=METHOD_GROUPS, required=True)
    score.add_argument("--model-path", type=Path, default=None)
    score.add_argument("--output", type=Path, required=True)
    score.set_defaults(handler=run_score)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run one benchmark subcommand and return its exit code."""
    arguments = parse_arguments(sys.argv[1:] if argv is None else argv)
    return int(arguments.handler(arguments))


if __name__ == "__main__":
    sys.exit(main())
