#!/usr/bin/env python3
"""Log raw evdev button transitions for a mouse, with the gap since the last one.

Reads the kernel evdev node directly, so it sees the stream before libinput has
had a go at it. Run it before picking thresholds, and again afterwards to check
the filter is doing what you think.

Usage: measure-chatter.py [device-name-substring]   (default: "Mouse")

Needs read access to /dev/input/event*, which usually means being in the "input"
group. Ctrl-C to stop; the short intervals get a summary on the way out.
"""

import re
import struct
import sys

EVENT_FORMAT = "llHHi"
EVENT_SIZE = struct.calcsize(EVENT_FORMAT)
EV_KEY = 0x01
# Mouse buttons, plus the keypad keys a mouse emits when its side buttons are
# remapped to them in onboard memory (KEY_KP4 is 75, KEY_KP3 is 81).
BUTTONS = {
    272: "LEFT",
    273: "RIGHT",
    274: "MIDDLE",
    275: "SIDE",
    276: "EXTRA",
}
SUSPICIOUS_MS = 80.0


def findEventNodeByName(nameSubstring):
    with open("/proc/bus/input/devices") as handle:
        blocks = handle.read().split("\n\n")
    for block in blocks:
        if nameSubstring.lower() not in block.lower():
            continue
        if "mouse" not in block.lower():
            continue
        match = re.search(r"event(\d+)", block)
        if match:
            return "/dev/input/event" + match.group(1)
    return None


def main():
    nameSubstring = sys.argv[1] if len(sys.argv) > 1 else "Mouse"
    devicePath = findEventNodeByName(nameSubstring)
    if not devicePath:
        print(f"No mouse event node matching {nameSubstring!r} found.", file=sys.stderr)
        print("Known devices:", file=sys.stderr)
        with open("/proc/bus/input/devices") as handle:
            for line in handle:
                if line.startswith("N: Name"):
                    print("  " + line.strip(), file=sys.stderr)
        return 1

    print(f"Reading {devicePath} ({nameSubstring}). Click normally - especially")
    print("soft clicks and click-drag-select. Ctrl-C when done.\n")
    print(f"{'time':>12}  {'button':<6} {'edge':<7} {'since prev':>12}")

    suspicious = []
    lastTimestampByButton = {}
    firstTimestamp = None

    with open(devicePath, "rb") as device:
        try:
            while True:
                data = device.read(EVENT_SIZE)
                if not data:
                    break
                seconds, microseconds, eventType, code, value = struct.unpack(
                    EVENT_FORMAT, data
                )
                if eventType != EV_KEY or code not in BUTTONS or value == 2:
                    continue

                timestamp = seconds + microseconds / 1e6
                if firstTimestamp is None:
                    firstTimestamp = timestamp

                buttonName = BUTTONS[code]
                edge = "press" if value == 1 else "release"
                previous = lastTimestampByButton.get(buttonName)
                lastTimestampByButton[buttonName] = timestamp

                deltaText = "-"
                if previous is not None:
                    deltaMs = (timestamp - previous) * 1000.0
                    deltaText = f"{deltaMs:.1f} ms"
                    if deltaMs < SUSPICIOUS_MS:
                        deltaText += "  <-- chatter?"
                        suspicious.append((buttonName, edge, deltaMs))

                print(
                    f"{timestamp - firstTimestamp:>11.3f}s  {buttonName:<6} "
                    f"{edge:<7} {deltaText:>12}"
                )
        except KeyboardInterrupt:
            pass

    print("\n--- summary ---")
    if not suspicious:
        print(f"No transitions closer than {SUSPICIOUS_MS:.0f} ms. No chatter captured.")
        return 0
    intervals = sorted(entry[2] for entry in suspicious)
    print(f"{len(suspicious)} transitions closer than {SUSPICIOUS_MS:.0f} ms")
    print(
        f"min {intervals[0]:.1f} ms  "
        f"median {intervals[len(intervals) // 2]:.1f} ms  "
        f"max {intervals[-1]:.1f} ms"
    )
    print("\nPut --hold-ms above that maximum and below the gap you leave between")
    print("the two halves of a deliberate double-click. Put --short-ms above the")
    print("longest press-to-release of a bounce and below that of a real click.")
    for buttonName, edge, deltaMs in suspicious:
        print(f"  {buttonName} {edge} after {deltaMs:.1f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
