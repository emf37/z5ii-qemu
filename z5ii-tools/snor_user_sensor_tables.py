#!/usr/bin/env python3
"""Write a minimal valid Z5II sensor parameter table into SNOR_USER record 0x63.

The firmware's sensor configuration reader (runtime 0x41147D88, IDA static
0x4FFDE00) indexes a one-byte selector table at record 0x63 +0x10EAB0 and then
reads a 32-byte entry from +0x10EAD0.  On the synthetic SNOR_USER image that
record is zero, so the selector byte is 0, `byte - 1` wraps and the reader
faults on a wild address (2026-12-19 bring-up: data abort at 0x41147D88 with
FAR 0x2047F8EAB6 when the live-view configuration builder ran).

This writes a DECLARED minimal table:

  * all 32 selector bytes at +0x10EAB0 = 1 (entry #1),
  * entry #1 at +0x10EAD0:
        +0x00 u16 = 1024   (size used by the geometry split; mode 0 -> /32)
        +0x02 u16 = 0
        +0x04 u16 = 0
        +0x06 u16 = 0      (mode 0; the other accepted value is 1)

It is a synthetic input fix, not recovered calibration; a real record 0x63
dump from a camera would replace it.  Combine it with
snor_user_sensor_version.py (which sets the version at +0x117014).

    snor_user_sensor_tables.py <snor_in.bin> <snor_out.bin>
"""
import hashlib
import struct
import sys
from pathlib import Path

SNOR_SIZE = 0x2680000
RECORD_OFFSET = 0x47E80000 - 0x45980000  # 0x2500000
SELECTOR_OFFSET = 0x10EAB0
ENTRY_OFFSET = 0x10EAD0
ENTRY_STRIDE = 32
SELECTOR_COUNT = 32
ENTRY_COUNT = 1
ENTRY_SIZE = 1024


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__.splitlines()[0] + "\nusage: snor_user_sensor_tables.py "
                 "<snor_in.bin> <snor_out.bin>")
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    if src.resolve() == dst.resolve():
        sys.exit("refusing to overwrite the input; give a different output path")
    data = bytearray(src.read_bytes())
    if len(data) != SNOR_SIZE:
        sys.exit("input must be the 0x%x-byte SNOR_USER image" % SNOR_SIZE)

    rec = RECORD_OFFSET
    if not any(data[rec + 0x117014:rec + 0x117016]):
        print("warning: +0x117014 is zero; run snor_user_sensor_version.py "
              "first or the sensor version check will still fail")

    sel = rec + SELECTOR_OFFSET
    ent = rec + ENTRY_OFFSET
    data[sel:sel + SELECTOR_COUNT] = bytes([1]) * SELECTOR_COUNT
    struct.pack_into("<HHHH", data, ent, ENTRY_SIZE, 0, 0, 0)
    for i in range(1, ENTRY_COUNT):
        data[ent + i * ENTRY_STRIDE:ent + (i + 1) * ENTRY_STRIDE] = bytes(ENTRY_STRIDE)

    dst.write_bytes(bytes(data))
    print("patched record 0x63 +0x%x (selectors=1) and +0x%x (entry 1 size=%d mode=0)"
          % (SELECTOR_OFFSET, ENTRY_OFFSET, ENTRY_SIZE))
    print("in  sha256 %s" % sha(src))
    print("out sha256 %s" % sha(dst))
    print("note: minimal synthetic table, not recovered sensor calibration")


if __name__ == "__main__":
    main()
