# SPDX-FileCopyrightText: 2024 Alexander Sosedkin <monk@unboiled.info>
# SPDX-License-Identifier: GPL-3.0

"""Tests for smudger activity gating.

Params: pre_roll_ms=96, activity_ms=64, silence_ms=128
Limits: pre_roll_max=3, activity_limit=2, silence_limit=4
Window: maxlen=3 (matches pre_roll_max)
"""

from autosync_voice.record.smudger import smudge


def _smudge(text: str) -> list[str]:
    bools = [c == '!' for c in text]
    raw_chunks = [bytes([b]) for b in bytes('0123456789abcdef', 'ascii')]
    pairs = list(zip(raw_chunks, bools, strict=False))
    result = list(
        smudge(iter(pairs), pre_roll_ms=96, activity_ms=64, silence_ms=128),
    )
    segments: list[str] = []
    current: list[int] = []
    for item in result:
        if item is None:
            segments.append(''.join(chr(b) for b in current))
            current = []
        else:
            current.extend(item)
    return segments


def test_smudger() -> None:
    """Test smudger with compact string notation (!=active, .=silent)."""
    # time axis:    0123456789abcdef
    assert _smudge('!..!..!..!...!..') == []

    # time axis:    0123456789abcdef
    assert _smudge('.....!!.........') == ['456789a']
    #                   TRG4321

    # time axis:    0123456789abcdef
    assert _smudge('!!..............') == ['012345']
    #               TR4321

    # time axis:    0123456789abcdef
    assert _smudge('!.!.............') == ['0123456']
    #               TRG4321

    # time axis:    0123456789abcdef
    # ruff: ignore[hardcoded-string-charset]
    assert _smudge('!!...!....!!....') == ['0123456789', 'abcdef']
    #               TR432X4321TR4321

    # time axis:    0123456789abcdef
    assert _smudge('...!!...!..!...!..') == ['23456789abcdef']
    #                 -TR432X43X432X43
