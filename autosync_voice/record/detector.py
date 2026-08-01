# SPDX-FileCopyrightText: 2024 Alexander Sosedkin <monk@unboiled.info>
# SPDX-License-Identifier: GPL-3.0

"""Combined VAD + volume activity detection generator."""

import math
from collections.abc import Callable, Iterable, Iterator
from typing import NamedTuple

import numpy as np
from pysilero_vad import SileroVoiceActivityDetector
from scipy.signal import resample_poly  # type: ignore[import-untyped]

VAD_SAMPLES = 512  # fixed by Silero VAD
VAD_CHUNK_MS = 32  # 32ms @ 16kHz
VAD_RESET_SECONDS = 10

DEFAULT_VAD_THRESHOLD = 0.1
DEFAULT_VOLUME_DBFS = -30.0  # RMS threshold in dBFS


class Stats(NamedTuple):
    """VAD detector statistics over a reset interval."""

    active_frac: float  # fraction of chunks where VAD or volume triggered
    vad_frac: float  # fraction where VAD alone triggered
    loud_frac: float  # fraction where volume alone triggered
    avg_vad: float  # mean Silero VAD score (0-1)
    max_vad: float  # peak Silero VAD score (0-1)


def _rms_dbfs(samples: np.ndarray) -> float:
    """Return RMS level of int16 samples in dBFS."""
    rms = float(np.sqrt(np.mean(samples.astype(np.int32) ** 2)))
    return 20.0 * math.log10(rms / 32767.0) if rms > 0 else -math.inf


# ruff: ignore[too-many-locals]
def detect(
    chunks: Iterable[bytes],
    vad_threshold: float = DEFAULT_VAD_THRESHOLD,
    volume_dbfs: float = DEFAULT_VOLUME_DBFS,
    on_reset: Callable[[Stats], None] | None = None,
) -> Iterator[tuple[bytes, bool]]:
    """Run Silero VAD and RMS volume check in parallel, OR the results.

    Chunk must be 48 kHz, 1536 samples each.
    Resets the VAD model every ``VAD_RESET_SECONDS`` and calls on_reset.

    Yields:
        tuple[bytes, bool]: Raw chunk and whether activity was detected.

    """
    model = SileroVoiceActivityDetector()
    rms_threshold = volume_dbfs
    reset_interval = VAD_RESET_SECONDS * 1000 // VAD_CHUNK_MS
    chunks_since_reset = 0
    n_active = 0
    n_vad = 0
    n_loud = 0
    vad_sum = 0.0
    vad_max = 0.0

    for raw in chunks:
        pcm = np.frombuffer(raw, dtype=np.int16)
        vad_pcm = resample_poly(pcm, 1, 3).astype(np.int16)

        vad_score = model(vad_pcm.tobytes())
        vad_active = vad_score > vad_threshold
        vol_active = _rms_dbfs(pcm) > rms_threshold

        is_active = vad_active or vol_active
        if is_active:
            n_active += 1
            if vad_active:
                n_vad += 1
            if vol_active:
                n_loud += 1
        vad_sum += vad_score
        vad_max = max(vad_max, vad_score)

        chunks_since_reset += 1
        if chunks_since_reset >= reset_interval:
            model.reset()
            total = chunks_since_reset
            if on_reset is not None:
                on_reset(
                    Stats(
                        active_frac=n_active / total,
                        vad_frac=n_vad / total,
                        loud_frac=n_loud / total,
                        avg_vad=vad_sum / total,
                        max_vad=vad_max,
                    ),
                )
            chunks_since_reset = 0
            n_active = 0
            n_vad = 0
            n_loud = 0
            vad_sum = 0.0
            vad_max = 0.0

        yield raw, is_active
