#!/usr/bin/env python3
"""Build the synthetic Z5II SNOR_USER image used for QEMU bring-up.

The Z5II RTOS reads the expanded Linux members out of the 0x2680000-byte
SNOR_USER window (0x45980000-0x48000000) instead of loading a fixed DRAM
placement.  This script lays out the same synthetic image used to bring the
machine up:

  0x45980000  zeroed 0x2680000-byte window
  0x45a3fffc  ... ENDM subpartition sentinels (see ENDM_OFFSETS below)
  0x462e0000  _tpj01_0210.bin  (0xe000 bytes)
  0x46300000  vr2270_010000.bi (0xccc06 bytes)
  0x46400000  arm64 kernel Image extracted from li2270_0120i0.bi
  0x469e0000  /chosen-bearing device tree extracted from the LI container
  0x46a00000  gzip initramfs extracted from the LI container

The LI members are selected by content: the gzip member is the initramfs,
the member with the "ARM\x64" Image footer is the kernel, and the device
tree is the FDT whose memory@ reg declares the 0x0A07800000 window.  No
bytes are guessed; with the firmware files listed in SHA256SUMS this
reproduces snor_user_z5ii.bin (sha256 c7131027...).

Then run snor_user_param_fix.py to zero the object-34 loop counts.  The
resulting image is a diagnostic input, not recovered per-unit NOR data.
"""
import argparse
import hashlib
import struct
import sys
from pathlib import Path

SNOR_BASE = 0x45980000
SNOR_SIZE = 0x2680000
ENDM_OFFSETS = [
    0x45a3fffc, 0x45a5fffc, 0x45c58000, 0x45d3c0a6,
    0x45dbfff8, 0x45ddfff8, 0x45dffff8, 0x462dfffc, 0x462ffffc,
]
TPJ_ADDR = 0x462e0000
VR_ADDR = 0x46300000
KERNEL_ADDR = 0x46400000
DTB_ADDR = 0x469e0000
INITRD_ADDR = 0x46a00000
LINUX_WINDOW = struct.pack(">QQ", 0x0A07800000, 0x0D400000)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def li_members(li):
    if len(li) < 0x30 or li[:4] != b"NISI":
        sys.exit("input is not a NISI LI container")
    count = struct.unpack_from("<I", li, 0x10)[0]
    if count == 0 or 0x20 + count * 16 > len(li):
        sys.exit("LI directory does not fit the container")
    members = []
    for i in range(count):
        first, blocks, nbytes = struct.unpack_from("<IIQ", li, 0x20 + i * 16)
        off = first << 11
        if nbytes == 0 or off + nbytes > len(li) or \
                blocks != (nbytes + 0x7FF) // 0x800:
            sys.exit("LI member %d contradicts its directory entry" % i)
        members.append(li[off:off + nbytes])
    return members


def split_li(li):
    kernel = initrd = None
    dtbs = []
    for i, m in enumerate(li_members(li)):
        if len(m) >= 2 and m[:2] == b"\x1f\x8b":
            initrd = m
        elif len(m) >= 0x3c and m[0x38:0x3c] == b"ARM\x64":
            kernel = m
        elif len(m) >= 4 and m[:4] == b"\xd0\x0d\xfe\xed":
            dtbs.append(m)
        else:
            sys.exit("LI member %d is not kernel, initramfs or dtb" % i)
    if kernel is None or initrd is None or not dtbs:
        sys.exit("LI container lacks kernel, initramfs or device tree")
    matching = [m for m in dtbs if LINUX_WINDOW in m]
    if len(matching) != 1:
        sys.exit("expected one device tree declaring the 0x0A07800000 window, "
                 "found %d" % len(matching))
    return kernel, matching[0], initrd


def put(snor, addr, data, name):
    off = addr - SNOR_BASE
    if off < 0 or off + len(data) > len(snor):
        sys.exit("%s does not fit the SNOR_USER window" % name)
    snor[off:off + len(data)] = data


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--li", required=True, help="li2270_0120i0.bi")
    ap.add_argument("--tpj", required=True, help="_tpj01_0210.bin")
    ap.add_argument("--vr", required=True, help="vr2270_010000.bi")
    ap.add_argument("--out", required=True, help="output SNOR_USER image")
    a = ap.parse_args()

    li = Path(a.li).read_bytes()
    tpj = Path(a.tpj).read_bytes()
    vr = Path(a.vr).read_bytes()
    kernel, dtb, initrd = split_li(li)

    snor = bytearray(SNOR_SIZE)
    for addr in ENDM_OFFSETS:
        put(snor, addr, b"ENDM", "ENDM sentinel")
    put(snor, TPJ_ADDR, tpj, "tpj")
    put(snor, VR_ADDR, vr, "vr")
    put(snor, KERNEL_ADDR, kernel, "kernel")
    put(snor, DTB_ADDR, dtb, "dtb")
    put(snor, INITRD_ADDR, initrd, "initramfs")

    out = bytes(snor)
    Path(a.out).write_bytes(out)
    print("kernel %d bytes at %#x" % (len(kernel), KERNEL_ADDR))
    print("dtb    %d bytes at %#x" % (len(dtb), DTB_ADDR))
    print("initrd %d bytes at %#x" % (len(initrd), INITRD_ADDR))
    print("out sha256 %s" % sha256(out))
    print("classification: synthetic SNOR_USER input; run "
          "snor_user_param_fix.py to clear object-34 counts")


if __name__ == "__main__":
    main()
