# SPDX-FileCopyrightText: 2024 Alexander Sosedkin <monk@unboiled.info>
# SPDX-License-Identifier: GPL-3.0

"""sounddevice capture generator."""

import signal
import threading
import typing
from collections import deque
from collections.abc import Iterator

import numpy as np
import structlog
from scipy.signal import resample_poly  # type: ignore[import-untyped]

TARGET_RATE = 48000
CHUNK_SAMPLES = 1536  # exactly 32ms @ 48kHz
CHANNELS = 1
DEVICE_NAME = 'USB PnP Sound Device: Audio (hw:0,0)'

native_rate: int = TARGET_RATE

_shutdown = False
_queue: deque[bytes] = deque()
_lock = threading.Lock()
_cond = threading.Condition(_lock)
_buffer: bytearray = bytearray()  # accumulator for resampled samples


def _handle_shutdown(_signum: int, _frame: None) -> None:
    global _shutdown
    _shutdown = True


def _callback(
    indata: bytes,
    _frames: int,
    _time: object,
    _status: 'sd.CallbackFlags',
) -> None:
    with _cond:
        _queue.append(indata)
        _cond.notify()


# ruff: ignore[undocumented-public-function]
def capture(device: str = DEVICE_NAME) -> Iterator[bytes]:
    import sounddevice as sd  # type: ignore[import-untyped]

    log = structlog.get_logger()

    def _find_device() -> int | str:
        while not _shutdown:
            try:
                for i, dev in enumerate(sd.query_devices()):
                    if device.lower() in dev['name'].lower():
                        return i
            except OSError:
                pass
            log.info('waiting for device', device=device)
            signal.pause()
        msg = 'shutting down'
        raise RuntimeError(msg)

    signal.signal(signal.SIGTERM, _handle_shutdown)  # type: ignore[arg-type]
    signal.signal(signal.SIGINT, _handle_shutdown)  # type: ignore[arg-type]

    dev_id = _find_device()
    log.info('capturing', device=dev_id)

    stream = sd.RawInputStream(
        channels=CHANNELS,
        dtype=np.int16,
        callback=_callback,
        device=dev_id,
    )
    stream.start()
    global native_rate
    native_rate = stream.samplerate
    log.info('native_rate', rate=native_rate)

    try:
        while not _shutdown:
            with _cond:
                while not _queue:
                    _cond.wait()
                raw = _queue.popleft()
            # resample to target 48kHz
            pcm = np.frombuffer(raw, dtype=np.int16)
            resampled = resample_poly(pcm, TARGET_RATE, native_rate).astype(
                np.int16,
            )
            _buffer.extend(resampled.tobytes())
            # yield complete VAD-sized chunks
            while len(_buffer) >= CHUNK_SAMPLES * 2:  # 2 bytes per int16
                chunk = bytes(_buffer[: CHUNK_SAMPLES * 2])
                del _buffer[: CHUNK_SAMPLES * 2]
                yield chunk
    finally:
        stream.stop()
        stream.close()


if typing.TYPE_CHECKING:
    import sounddevice as sd
