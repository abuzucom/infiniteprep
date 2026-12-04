"""The lvndry/drone v2 key model for the MODEL-R research run (issue 174).

Only the model environment of the research runner installs onnxruntime and librosa.
The benchmark therefore loads this module on demand. The model file loads only after a
SHA-256 check against a pinned digest, the model file rule of issue 174.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import librosa
import numpy as np
import onnxruntime
from key_scoring import MODES, SEMITONES_PER_OCTAVE, KeyLabel

# The model file, pinned by Hugging Face commit. The digest comes from the file page
# of that commit.
DRONE_MODEL_URL = (
    "https://huggingface.co/lvndry/drone/resolve/"
    "89fcce41045ff06acdff37cd75b012cd77ee343f/drone-v2.onnx"
)
DRONE_MODEL_SHA256 = "d0f0f1dff52150b8c3fe1b7d70958a6fe17cdb862ba921421fecefeb4d302d0f"
# Feature recipe "cqt24-8oct-c1-pad4-hop4096-v2" from the model's own features.py.
DRONE_SAMPLE_RATE = 22_050
DRONE_HOP_SAMPLES = 4096
DRONE_BINS_PER_OCTAVE = 24
DRONE_TOTAL_BINS = 208
DRONE_FIRST_CORE_BIN = 8
DRONE_CORE_BINS = 192
C0_FREQUENCY_HZ = 16.351597933828117
DRONE_PAD_SEMITONES = 4
# The lowest bin sits four semitones below C1.
DRONE_MIN_FREQUENCY_HZ = (
    C0_FREQUENCY_HZ * 2.0 * 2.0 ** (-DRONE_PAD_SEMITONES / SEMITONES_PER_OCTAVE)
)
# The model needs at least eight feature frames.
DRONE_MIN_FRAMES = 8
# Class id = tonic * 2 + minor flag, from the model's own keys.py.
CLASSES_PER_TONIC = len(MODES)


def read_verified_model(model_path: Path, expected_sha256: str) -> bytes:
    """Return the model bytes after a SHA-256 check. Raise ValueError on a mismatch."""
    model_bytes = model_path.read_bytes()
    actual_sha256 = hashlib.sha256(model_bytes).hexdigest()
    if actual_sha256 != expected_sha256:
        raise ValueError(
            f"Model file {model_path.name} has SHA-256 {actual_sha256}, not the pinned "
            f"{expected_sha256}. Download the pinned file again."
        )
    return model_bytes


class DroneKeyEstimator:
    """Run the drone v2 key model on one ONNX Runtime CPU thread."""

    def __init__(self, model_bytes: bytes) -> None:
        options = onnxruntime.SessionOptions()
        # One thread gives a CPU time that compares with the single-threaded baselines.
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self._session = onnxruntime.InferenceSession(
            model_bytes, sess_options=options, providers=["CPUExecutionProvider"]
        )

    def estimate_key(self, audio_path: Path) -> KeyLabel | None:
        """Estimate the key of one audio file. Return None for too little audio."""
        samples, _ = librosa.load(str(audio_path), sr=DRONE_SAMPLE_RATE, mono=True)
        # The model's own recipe calls librosa.cqt at library defaults.
        coefficients = librosa.cqt(
            samples,
            sr=DRONE_SAMPLE_RATE,
            hop_length=DRONE_HOP_SAMPLES,
            fmin=DRONE_MIN_FREQUENCY_HZ,
            n_bins=DRONE_TOTAL_BINS,
            bins_per_octave=DRONE_BINS_PER_OCTAVE,
        )
        core_end = DRONE_FIRST_CORE_BIN + DRONE_CORE_BINS
        features = np.log1p(np.abs(coefficients)).astype(np.float32)
        features = features[DRONE_FIRST_CORE_BIN:core_end]
        if features.shape[1] < DRONE_MIN_FRAMES:
            return None
        logits = self._session.run(["logits"], {"features": features[np.newaxis]})[0]
        class_id = int(np.argmax(logits[0]))
        return KeyLabel(class_id // CLASSES_PER_TONIC, MODES[class_id % CLASSES_PER_TONIC])
