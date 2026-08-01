# SPDX-FileCopyrightText: 2024 Alexander Sosedkin <monk@unboiled.info>
# SPDX-License-Identifier: GPL-3.0

"""Activity-driven segmentation with pre-roll buffer."""

from collections import deque
from collections.abc import Iterator

VAD_CHUNK_MS = 32  # 32ms per chunk


def smudge(
    stream: Iterator[tuple[bytes, bool]],
    pre_roll_ms: int,
    activity_ms: int,
    silence_ms: int,
) -> Iterator[bytes | None]:
    """Segment audio based on activity.

    Buffer up to pre_roll_ms audio, wait for activity_ms, then start
    yielding segments until there's no activity for silence_ms.

    Yields:
        bytes | None: Audio chunk during active phase -or- end-of-segment.

    """
    pre_roll_max = pre_roll_ms // VAD_CHUNK_MS
    activity_limit = activity_ms // VAD_CHUNK_MS
    silence_limit = silence_ms // VAD_CHUNK_MS

    pre_roll: deque[bytes] = deque(maxlen=pre_roll_max)
    activity_window: deque[bool] = deque(maxlen=pre_roll_max)
    silence_count = 0
    recording = False

    for raw, is_active in stream:
        if not recording:  # idle
            activity_window.append(is_active)
            pre_roll.append(raw)
            if sum(activity_window) >= activity_limit:
                yield from pre_roll
                pre_roll.clear()
                recording = True
                silence_count = 0
                continue
        else:  # active
            yield raw
            if is_active:
                silence_count = 0
            else:
                silence_count += 1
                if silence_count >= silence_limit:
                    recording = False
                    activity_window.clear()
                    yield None
    if recording:
        yield None
