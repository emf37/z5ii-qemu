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

  A second synthetic unblock is needed for power-off/shutdown.  The `tpj`
  file's 0xFF tail fills resource 31 (copied from `_tpj01_0210.bin` offset
  0xBC00, length 0xE78, at 0x462E0000).  The word at resource +0x120
  (0x462EBD20, SNOR offset 0x96BD20) is 0xFFFFFFFF in the unpatched image
  and leaves the configuration sequencer completion / CAPSEQ timeout path
  waiting forever; writing 1 lets normal shutdown reach the remaining
  firmware save and power-down stages.  This is another declared synthetic
  unblock, not recovered parameter data.

  A third synthetic unblock lets the normal boot enter live-view.  The `vr`
  component at 0x46300000 (SNOR offset 0x980000) has a 0x100-byte NikonBVR
  header followed by payload; the next 0x100 bytes (0x46300100..0x463001ff,
  SNOR offset 0x980100) are opaque data from `vr2270_010000.bi`.  With those
  bytes present the RTOS boots but the z9lab raw pipeline reports frames=0;
  zeroing that 0x100-byte block makes the normal APPLV live-view path run
  without any GDB event injection (verified: 117 frames, 3 NV12/NV16
  outputs).  This is a declared synthetic input fix, not recovered VR data.

  A fourth synthetic unblock lets the firmware's own CH+ handshake complete.
  The `vr` component's resource 0x44 (0x46300400, SNOR offset 0x980400,
  0x400 bytes) is the sensor timing table the release plan builder reads
  (`sub_4DF4460` cases 0x39..0x48).  In the downloadable `vr2270_010000.bi`
  those bytes are an opaque `f9`-tagged stream, not plain words, so the
  CAPTG state-19 handshake stage timer for flag C5A (`sub_4DE8B10` ->
  `sub_4DEDCD8`, length 10 x word[+0x3C] in microseconds) was armed for
  about 52 minutes and the handshake never closed.  Writing 7100 (71 ms,
  the CH+ 12-bit release interval) at +0x3C lets the firmware raise C5A
  itself: on the CH+ path with patches 0083 and 0084 on, three D980 frames
  arrive with no event injection.  Only +0x3C is declared; the other words
  keep the file's values because they feed the engine150c plan block and
  changing +0x28..+0x30 crashed the body MCU at boot.  This is a declared
  timing value, not recovered sensor data.

  A fifth synthetic unblock clears the TPJ resource-31 word at +0x2C (SNOR
  0x96BC2C): the word the CAPSEQ path reads through *(0xA03D159A8) when it
  builds its plan.  In the synthesized TPJ resource 31 it holds the
  0x10101010 fill; clearing it to 0 is what the CAPSEQ state machine needs
  before it can settle on states 5/19 and reach the CH+ first frame.  Same
  resource 31 as the +0x120 field above (its file image is a 0xFF tail of
  _tpj01_0210.bin, so the value is declared, not recovered TPJ data).

  It is a diagnostic input, not recovered calibration.  Applied to the
  image from snor_user_build.py, the result is the 0x2680000-byte
  SNOR_USER image the machine boots with (sha256 recomputed below).
"""
import hashlib
import sys
from pathlib import Path

SNOR_BASE = 0x45980000
PATCH_BASE = 0x462E0000 + 0xDB00 + 0x2C   # object 34 fields +0x2c..+0x38
PATCH_LEN = 12
TPJ_CAPSEQ_ADDR = 0x462E0000 + 0xBC00 + 0x120  # resource 31 +0x120
TPJ_CAPSEQ_VALUE = 1
VR_LIVEVIEW_ADDR = 0x46300000 + 0x100          # vr payload after NikonBVR header
VR_LIVEVIEW_LEN = 0x100
VR_RES44_STAGE_ADDR = 0x46300000 + 0x400 + 0x3C  # vr resource 0x44 word +0x3C
VR_RES44_STAGE_VALUE = 7100                      # 10 x 7100 us = 71 ms
TPJ_P2C_ADDR = 0x462E0000 + 0xBC00 + 0x2C       # resource 31 +0x2C (plan word)
TPJ_P2C_VALUE = 0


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
    print("patched %#x..%#x: %s -> %s"
          % (PATCH_BASE, PATCH_BASE + PATCH_LEN - 1,
             before.hex(), "00" * PATCH_LEN))
    cap_off = TPJ_CAPSEQ_ADDR - SNOR_BASE
    cap_before = int.from_bytes(data[cap_off:cap_off + 4], "little")
    data[cap_off:cap_off + 4] = TPJ_CAPSEQ_VALUE.to_bytes(4, "little")
    print("patched %#x (tpj resource31 +0x120): 0x%08x -> 0x%08x"
          % (TPJ_CAPSEQ_ADDR, cap_before, TPJ_CAPSEQ_VALUE))
    vr_off = VR_LIVEVIEW_ADDR - SNOR_BASE
    vr_before = bytes(data[vr_off:vr_off + VR_LIVEVIEW_LEN])
    data[vr_off:vr_off + VR_LIVEVIEW_LEN] = b"\x00" * VR_LIVEVIEW_LEN
    print("zeroed %#x..%#x (vr payload block; was %d nonzero bytes)"
          % (VR_LIVEVIEW_ADDR, VR_LIVEVIEW_ADDR + VR_LIVEVIEW_LEN - 1,
             sum(1 for b in vr_before if b)))
    st_off = VR_RES44_STAGE_ADDR - SNOR_BASE
    st_before = int.from_bytes(data[st_off:st_off + 4], "little")
    data[st_off:st_off + 4] = VR_RES44_STAGE_VALUE.to_bytes(4, "little")
    print("patched %#x (vr resource 0x44 +0x3C, C5A stage time): 0x%08x -> 0x%08x"
          % (VR_RES44_STAGE_ADDR, st_before, VR_RES44_STAGE_VALUE))
    p2c_off = TPJ_P2C_ADDR - SNOR_BASE
    p2c_before = int.from_bytes(data[p2c_off:p2c_off + 4], "little")
    data[p2c_off:p2c_off + 4] = TPJ_P2C_VALUE.to_bytes(4, "little")
    print("patched %#x (tpj resource31 +0x2C, CH+ plan word): 0x%08x -> 0x%08x"
          % (TPJ_P2C_ADDR, p2c_before, TPJ_P2C_VALUE))
    dst.write_bytes(bytes(data))
    print("in  sha256 %s" % sha(src))
    print("out sha256 %s" % sha(dst))
    print("classification: synthetic unblock (object-34 counts, tpj CAPSEQ "
          "field, vr payload block, vr resource 0x44 stage time, tpj "
          "resource31 +0x2C plan word), not recovered calibration")


if __name__ == "__main__":
    main()
