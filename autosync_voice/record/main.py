# SPDX-FileCopyrightText: 2024 Alexander Sosedkin <monk@unboiled.info>
# SPDX-License-Identifier: GPL-3.0

"""Main recording loop combining capture and VAD."""

import datetime
import socket
import threading
from pathlib import Path

import ffmpeg  # type: ignore[import-untyped]
import numpy as np
import pystemd.daemon  # type: ignore[import-untyped]
import soundfile as sf  # type: ignore[import-untyped]
import structlog

from autosync_voice.record.capture import TARGET_RATE as RATE
from autosync_voice.record.capture import capture
from autosync_voice.record.detector import DEFAULT_VOLUME_DBFS, Stats, detect
from autosync_voice.record.smudger import smudge

DEFAULT_ACTIVITY_MS = 1000
DEFAULT_PRE_ROLL_MS = 60_000
DEFAULT_SILENCE_MS = 60_000


# ruff: ignore[too-many-arguments, too-many-positional-arguments]
# ruff: ignore[too-many-statements]
def record_cmd(
    out_dir: str,
    pre_roll_ms: int,
    activity_ms: int = DEFAULT_ACTIVITY_MS,
    silence_ms: int = DEFAULT_SILENCE_MS,
    vad_threshold: float = 0.5,
    volume_dbfs: float = DEFAULT_VOLUME_DBFS,
    device_name: str = '',
) -> None:
    """Run the VAD recording loop."""
    log = structlog.get_logger()
    log.info(
        'record starting',
        out_dir=out_dir,
        pre_roll_ms=pre_roll_ms,
        activity_ms=activity_ms,
        silence_ms=silence_ms,
        vad_threshold=vad_threshold,
        volume_dbfs=volume_dbfs,
    )

    watchdog_usec = pystemd.daemon.watchdog_enabled()
    log.debug('watchdog', usec=watchdog_usec)

    def _on_reset(stats: Stats) -> None:
        if watchdog_usec:
            # ruff:ignore[boolean-positional-value-in-call]
            pystemd.daemon.notify(False, watchdog=1)
        log.info(
            'detector_stats',
            active=f'{int(stats.active_frac * 100)}%',
            loud=f'{int(stats.loud_frac * 100)}%',
            vad=f'{int(stats.vad_frac * 100)}%',
            avg_vad=f'{int(stats.avg_vad * 100)}%',
            max_vad=f'{int(stats.max_vad * 100)}%',
        )

    # ruff:ignore[boolean-positional-value-in-call]
    pystemd.daemon.notify(False, ready=1)
    log.info('listening... (Ctrl+C to quit)')

    smudge_iter = iter(
        smudge(
            detect(capture(), vad_threshold, volume_dbfs, _on_reset),
            pre_roll_ms,
            activity_ms,
            silence_ms,
        ),
    )

    wav_file: sf.SoundFile | None = None
    samples_written = 0

    while True:
        raw = next(smudge_iter)

        if raw is None:  # end of segment
            if wav_file is not None:
                duration_ms = samples_written * 1000 // RATE
                log.info('segment ended', ms=duration_ms)
                wav_path = Path(wav_file.name)
                wav_file.close()
                log.info('saved', path=str(wav_path))

                def _transcode(wav_p: Path, flac_p: Path, tmp_p: Path) -> None:
                    tmp_p.unlink(missing_ok=True)
                    stream = ffmpeg.input(str(wav_p))
                    stream = ffmpeg.output(
                        stream,
                        str(tmp_p),
                        compression_level=12,
                        loglevel='quiet',
                    )
                    ffmpeg.run(stream)

                    orig_d = float(
                        ffmpeg.probe(str(wav_p))['format']['duration'],
                    )
                    post_d = float(
                        ffmpeg.probe(str(tmp_p))['format']['duration'],
                    )
                    log.debug('durations', wav=orig_d, flac=post_d)
                    # ruff:ignore[magic-value-comparison]
                    assert abs(orig_d - post_d) < 1e-3

                    tmp_p.rename(flac_p)
                    wav_p.unlink()
                    log.info('transcoded and removed wav', flac=str(flac_p))

                threading.Thread(
                    target=_transcode,
                    args=(
                        wav_path,
                        wav_path.with_suffix('.flac'),
                        wav_path.with_suffix('.tmp.flac'),
                    ),
                    daemon=True,
                ).start()

                wav_file = None
                samples_written = 0
            continue

        if wav_file is None:
            now = datetime.datetime.now().astimezone()
            day_dir = now.strftime('%Y-%m-%d')
            file_name = now.strftime('%H%M%S') + '.wav'
            name = device_name or socket.gethostname()
            out_path = Path(out_dir) / day_dir / name / file_name
            out_path.parent.mkdir(parents=True, exist_ok=True)
            wav_file = sf.SoundFile(
                out_path,
                'w',
                samplerate=RATE,
                channels=1,
                subtype='PCM_16',
            )
            log.info('segment started', path=str(out_path))
        wav_file.write(np.frombuffer(raw, dtype=np.int16))
        samples_written += len(raw) // 2

        if watchdog_usec:
            # ruff:ignore[boolean-positional-value-in-call]
            pystemd.daemon.notify(False, watchdog=1)
