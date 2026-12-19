#!/usr/bin/env python3
"""Set the Z5II sensor version field in SNOR_USER record 0x63.

The Z5II firmware validates the image-sensor record before the capture path
starts.  The check at runtime 0x41146D70 (IDA static 0x4FFCDE8) reads the two
bytes at record offset +0x117014:

  b0 = record[0x117014]
  b1 = record[0x117015]
  version = (b0 << 4) | (b1 >> 4)

It returns error bit 0x400 when version < 0x100, and bit 0x200 when b0 !=
0x11; either bit ends in the "Error. Turn the camera off and then on again."
dialog.  The Z 6III's version offset (+0x117ab4) is not read by this
firmware.  Record 0x63 lives at SNOR_USER + 0x2500000 (0x47e80000).

This script writes b0 = 0x11 and b1 = 0x00 at that field.  It is a synthetic
input fix for the bring-up image, not recovered calibration; the rest of the
record remains as built by snor_user_build.py.

    snor_user_sensor_version.py <snor_in.bin> <snor_out.bin>
"""
import hashlib
import sys
from pathlib import Path

SNOR_SIZE = 0x2680000
RECORD_OFFSET = 0x47E80000 - 0x45980000
VERSION_OFFSET = 0x117AB4  # Z 6III; kept only for the diagnostic below
Z5II_VERSION_OFFSET = 0x117014
Z5II_VERSION = b"\x11\x00"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__.splitlines()[0] + "\nusage: snor_user_sensor_version.py "
                 "<snor_in.bin> <snor_out.bin>")
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    data = bytearray(src.read_bytes())
    if len(data) != SNOR_SIZE:
        sys.exit("input must be the 0x%x-byte SNOR_USER image" % SNOR_SIZE)
    off = RECORD_OFFSET + Z5II_VERSION_OFFSET
    before = bytes(data[off:off + 2])
    data[off:off + 2] = Z5II_VERSION
    dst.write_bytes(bytes(data))
    print("patched record 0x63 +0x%x..+0x%x: %s -> %s"
          % (Z5II_VERSION_OFFSET, Z5II_VERSION_OFFSET + 1, before.hex(),
             Z5II_VERSION.hex()))
    print("in  sha256 %s" % sha(src))
    print("out sha256 %s" % sha(dst))
    print("note: the Z6III offset +0x%x is not used by the Z5II check; this "
          "is a synthetic input fix, not recovered calibration"
          % VERSION_OFFSET)


if __name__ == "__main__":
    main()
