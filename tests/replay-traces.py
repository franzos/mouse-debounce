#!/usr/bin/env python3
"""Replay recorded and synthetic click traces through the debounce filter.

The filter is timer driven, so this feeds the traces in as real evdev event
structs at real wall-clock spacing and counts the clicks that come out. That
makes the suite a bit sensitive to scheduling; a badly delayed write can stretch
a 60 ms bounce past the hold window, so each case gets a few attempts before it
counts as a failure.

Usage: replay-traces.py [path-to-mouse-debounce]   (default: ./mouse-debounce)
"""

import struct
import subprocess
import sys
import threading
import time

EVENT_FORMAT = "llHHi"
EVENT_SIZE = struct.calcsize(EVENT_FORMAT)
EV_SYN, EV_KEY, EV_REL = 0x00, 0x01, 0x02
SYN_REPORT, BTN_LEFT, BTN_RIGHT, REL_X = 0, 272, 273, 0
ATTEMPTS = 3

HOLD_MS = 70
SHORT_MS = 80


def packEvent(eventType, code, value):
    now = time.time()
    return struct.pack(
        EVENT_FORMAT, int(now), int((now % 1) * 1e6), eventType, code, value
    )


def runTrace(binaryPath, trace, buttonCode):
    """trace: list of (offsetMs, edge), edge one of press / release / move."""
    process = subprocess.Popen(
        [binaryPath, "--hold-ms", str(HOLD_MS), "--short-ms", str(SHORT_MS)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )

    collected = []
    startTime = time.monotonic()

    def reader():
        while True:
            data = process.stdout.read(EVENT_SIZE)
            if not data or len(data) < EVENT_SIZE:
                break
            _, _, eventType, code, value = struct.unpack(EVENT_FORMAT, data)
            if eventType == EV_KEY and code == buttonCode:
                collected.append("press" if value else "release")

    readerThread = threading.Thread(target=reader, daemon=True)
    readerThread.start()

    for offsetMs, edge in trace:
        remaining = offsetMs / 1000.0 - (time.monotonic() - startTime)
        if remaining > 0:
            time.sleep(remaining)
        if edge == "move":
            process.stdin.write(packEvent(EV_REL, REL_X, 3))
        else:
            process.stdin.write(
                packEvent(EV_KEY, buttonCode, 1 if edge == "press" else 0)
            )
        process.stdin.write(packEvent(EV_SYN, SYN_REPORT, 0))
        process.stdin.flush()

    time.sleep((HOLD_MS + 60) / 1000.0)
    process.stdin.close()
    process.wait(timeout=5)
    readerThread.join(timeout=5)
    return collected


def countClicks(edges):
    clicks = 0
    isDown = False
    for edge in edges:
        if edge == "press":
            isDown = True
        elif isDown:
            clicks += 1
            isDown = False
    return clicks


# Recorded off an MX Anywhere 2S with a worn left switch: bounces opened 36-60 ms
# after a press and closed 44-52 ms later, real clicks held for 92-120 ms.
BOUNCE_INTO_TWO_CLICKS = [(0, "press"), (60, "release"), (104, "press"), (140, "release")]

CASES = [
    ("recorded: clean click, 104 ms", [(0, "press"), (104, "release")], 1, BTN_LEFT),
    ("recorded: clean click, 120 ms", [(0, "press"), (120, "release")], 1, BTN_LEFT),
    (
        "recorded: bounce during a drag",
        [(0, "press"), (60, "release"), (104, "press"), (200, "move"), (1100, "release")],
        1,
        BTN_LEFT,
    ),
    ("recorded: bounce turning one click into two", BOUNCE_INTO_TWO_CLICKS, 1, BTN_LEFT),
    (
        "recorded: bounce then a long hold",
        [(0, "press"), (52, "release"), (104, "press"), (720, "release")],
        1,
        BTN_LEFT,
    ),
    ("recorded: short click, no bounce", [(0, "press"), (48, "release")], 1, BTN_LEFT),
    (
        "deliberate double-click, 200 ms gap",
        [(0, "press"), (104, "release"), (304, "press"), (408, "release")],
        2,
        BTN_LEFT,
    ),
    (
        "deliberate double-click, 80 ms gap",
        [(0, "press"), (100, "release"), (180, "press"), (280, "release")],
        2,
        BTN_LEFT,
    ),
    (
        "long drag, no bounce",
        [(0, "press"), (300, "move"), (900, "move"), (1500, "release")],
        1,
        BTN_LEFT,
    ),
    # Only --buttons is touched, so the same bounce elsewhere stays two clicks.
    ("undebounced button is left alone", BOUNCE_INTO_TWO_CLICKS, 2, BTN_RIGHT),
]


def main():
    binaryPath = sys.argv[1] if len(sys.argv) > 1 else "./mouse-debounce"
    failures = 0

    print(f"{'case':<44} {'clicks':>6} {'want':>5}")
    for name, trace, expectedClicks, buttonCode in CASES:
        for attempt in range(ATTEMPTS):
            clicks = countClicks(runTrace(binaryPath, trace, buttonCode))
            if clicks == expectedClicks:
                break
        note = "" if clicks == expectedClicks else "   FAIL"
        if attempt and not note:
            note = f"   (passed on attempt {attempt + 1})"
        if clicks != expectedClicks:
            failures += 1
        print(f"{name:<44} {clicks:>6} {expectedClicks:>5}{note}")

    print()
    if failures:
        print(f"{failures} failed")
        return 1
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
