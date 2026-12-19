#!/usr/bin/env python3
"""Z5II: clear the two 0xFFFFFFFF count fields that crash the RTOS boot.

Background (measured 2026-12-17 on QEMU Z5II, eg2270_0120i0.bi):
  The RTOS boot stalled in the kernel assert at 0x401891B4 (hlt #0xb)
  inside the IRQ-entry hook 0x40189164, because CPU0's per-CPU nest counter
  had been zeroed.  A hardware watchpoint on the APCB showed the real
  culprit: CPU2's config builder 0x40dade30 had a loop with count
  [object 34 + 0x2c] = 0xFFFFFFFF (and rows [+0x30]), writing 4-byte values
  across DRAM from 0xA036900E0 upward and wiping the APCBs.

  Object 34 (id 0x22) is the 0xE00-byte slice at offset 0xDB00 of the SNOR
  parameter partition 0x462E0000 (object table entry 0x22).  The loader
  0x40d70d90 copies it from SNOR 0x462EDB00; in our synthetic SNOR_USER
  those bytes held 0xFF because they sit in the FF tail of the `tpj` file
  placed at 0x462E0000.

  This script is the minimal synthetic unblock: zero 12 bytes at
  0x462EDB2C..0x462EDB37 (object 34 fields +0x2c, +0x30, +0x34) so the loop
  counts read 0.  The body's real factory parameter partition is still
  unknown (a real per-unit SNOR dump via SAPP nor-read would replace this).

  It is a diagnostic input, not recovered calibration.  Applied to the
  image from snor_user_build.py, the result is the 0x2680000-byte
  SNOR_USER image the machine boots with (sha256 62e4cd9e...).
"""
import hashlib
import sys
from pathlib import Path

SNOR_BASE = 0x45980000
PATCH_BASE = 0x462E0000 + 0xDB00 + 0x2C   # object 34 fields +0x2c..+0x38
PATCH_LEN = 12


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__.splitlines()[0] + "\nusage: snor_user_param_fix.py "
                 "<snor_in.bin> <snor_out.bin>")
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    data = bytearray(src.read_bytes())
    if len(data) != 0x2680000:
        sys.exit("input must be the 0x2680000 SNOR_USER image")
    off = PATCH_BASE - SNOR_BASE
    before = bytes(data[off:off + PATCH_LEN])
    data[off:off + PATCH_LEN] = b"\x00" * PATCH_LEN
    dst.write_bytes(bytes(data))
    print("patched %#x..%#x: %s -> %s"
          % (PATCH_BASE, PATCH_BASE + PATCH_LEN - 1,
             before.hex(), "00" * PATCH_LEN))
    print("in  sha256 %s" % sha(src))
    print("out sha256 %s" % sha(dst))
    print("classification: synthetic unblock (zeroed object-34 loop counts), "
          "not recovered calibration")


if __name__ == "__main__":
    main()
