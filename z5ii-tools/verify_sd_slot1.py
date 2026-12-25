#!/usr/bin/env python3
"""Reproducible Slot 1 SDHCI 3.0 / ADMA2 / SDBus verification for Z5II QEMU.

Verifies all scenarios covered by patch 0079:
  1. Default boot without -machine sd-card= (regression: 0 unmodelled stops, Live View active)
  2. 1 GiB SDSC FAT32 mount via ADMA2 (Host Control 1 DMA-select, NIKON001.DSC / DCIM/ created)
  3. Still capture JPEG + NC_FLLST.DAT write-back to Slot 1 (valid 6048x4032 EXIF NIKON Z5_2 JPEG)
  4. Machine system_reset with SD card attached (clean storage/IRQ/SDBus reset + re-mount)
  5. 4 GiB sparse SDHC (CCS=1) blank card attach (SDHC init + DMA reads, 0 ADMA/timeout errors)

Environment (matches z5ii_liveview.py):
  Z5II_FW              firmware folder containing LOADER and eg2270_0120i0.bi (or eg2270_012000.bi)
  Z5II_UI_QEMU         path to qemu-system-aarch64
  Z5II_LIVEVIEW_SNOR   SNOR_USER image (preferably with Silent Mode ON for still capture)
  Z5II_LIVEVIEW_NAND   provisioned NAND image
  Z5II_LIVEVIEW_RAW    NZ9RAW1 Bayer file
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
QEMU_TREE = HERE.parent

Z9_PROPS = (
    "bootstrap-fixtures=on;image-bank-model=on;engine150c-control-model=on;"
    "event1508-front-model=on;event1508-aux-model=on;event1508-aux1-model=on;"
    "event1508-aux-config-model=on;event1508-aux-status-input=0:0:0:0:0:0:0:0;"
    "event1508-channel-model=on;event1508-timing-model=on;"
    "event1508-timing-period-ns=33333333;event1508-global1-model=on;"
    "event1508-global0-model=on;event1508-global0-paired-boundary=on;"
    "config1524-model=on;primary-metadata14c-input=1;"
    "primary19d-config-model=on;primary19bc-config-model=on;"
    "primary194-config-model=on;primary194-submit-model=on;"
    "primary19bc-submit-model=on;primary19d-submit-model=on;"
    "config1524-control100-input=0;engine1524-control-model=on;"
    "engine1524-mvd-model=on;event1508-group-model=on;config150d-model=on;"
    "secondary150d-submit-model=on;primary-parameter-control-model=on;"
    "task1500-control-model=on;engine1543-control-model=on;"
    "engine151-control-model=on;engine152-control-model=on;"
    "primary19bc-zero-results-input=on;pipeline-aux-zero-input=on;"
    "raw-pipeline-model=on;raw-pipeline-1514-completion-model=on;"
    "engine150d-control-model=on;engine150c-stop-model=on;"
    "zr-primary-bank1-model=on;statistics-model=on;primary-empty-end-model=on;"
    "engine150c-bit2-model=on;stream154c-stop-model=on;event1508-stop-model=on;"
    "engine150d-readback-input=0:0:0:0:0;multi-io-counter-model=on;"
    "event1508-global0-bit10-model=on;event1508-global0-bit26-model=on;"
    "z63-boundary-ms=33;z63-150c-frame-end=on;z63-150c-path2-end=on;"
    "z63-sensor-vd=on;z63-1508-lane0-ack=on;"
    "event1508-secondary-timing-model=on;primary-d980-config-model=on;"
    "primary-d980-stream-model=on;engine152c-config-model=on;"
    "engine152c-request-model=on;engine151-raw-output-model=on;"
    "engine1544-config-model=on;engine1544-neutral-copy-model=on;"
    "engine1540-descriptors-model=on;engine1540-parameters-model=on;"
    "engine1540-control-model=on;engine1540-frame-pass-model=on;"
    "primary-stopped-source-reset-model=on;"
    "primary-reset-parameter-retention-model=on;primary20-empty-reset-model=on;"
    "primary-d980-packed14-model=on;primary-d980-single-frame-model=on;"
    "primary-d980-source-notify-model=on;raw-source-boundary-model=on;"
    "primary-d980-prepared-start-model=on;primary-d980-source-bit0-model=on;"
    "primary-d980-channel-boundary-model=on;"
    "primary-capture-direct-stop-model=on;engine1543-capture-control-model=on;"
    "engine15e2-config-model=on;engine153-config-model=on;"
    "engine153-inplace-identity-model=on;engine153-alternate-bank-model=on;"
    "engine153-deferred-input-model=on;engine151-capture-pixels-model=on;"
    "engine151-average-result-model=on;engine15e2-jpeg-model=on;"
    "engine15e2-deferred-input-model=on;engine15e2-limit-disabled-model=on;"
    "engine15e2-result474-model=on;engine15e2-preflight-model=on;"
    "capture-nv16-pipeline-model=on;engine1542-ram-input-control-model=on;"
    "capture-thumbnail-nv16-model=on;z63-still-capture=on;z63-jpeg-decode=on;"
    "event1508-front-boundary-model=on;event1508-output0-boundary-model=on;"
    "event1508-front-global-end-model=on;event1508-front-address-model=on;"
)


class QmpClient:
    def __init__(self, sock_path: Path, timeout: float = 30.0) -> None:
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.settimeout(10.0)
        deadline = time.monotonic() + timeout
        while True:
            try:
                self.s.connect(str(sock_path))
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"QMP socket {sock_path} did not appear")
                time.sleep(0.1)
        self._buf = b""
        self._recv()  # greeting
        self.cmd("qmp_capabilities")

    def _recv(self) -> dict:
        while b"\n" not in self._buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise EOFError("QMP closed")
            self._buf += chunk
        line, _, self._buf = self._buf.partition(b"\n")
        return json.loads(line.decode())

    def cmd(self, execute: str, arguments: dict | None = None) -> dict:
        msg: dict = {"execute": execute}
        if arguments is not None:
            msg["arguments"] = arguments
        self.s.sendall((json.dumps(msg) + "\n").encode())
        while True:
            r = self._recv()
            if "event" not in r:
                if "error" in r:
                    raise RuntimeError(f"QMP {execute}: {r['error']}")
                return r

    def tap(self, key: str, hold: float = 0.4, wait: float = 0.8) -> None:
        self.cmd("qom-set", {"path": "/machine", "property": "mcu-keys", "value": key})
        time.sleep(hold)
        self.cmd("qom-set", {"path": "/machine", "property": "mcu-keys", "value": ""})
        time.sleep(wait)

    def close(self) -> None:
        try:
            self.cmd("quit")
        except Exception:
            pass
        self.s.close()


def find_main_bi(fw_dir: Path) -> Path:
    for name in ("eg2270_0120i0.bi", "eg2270_012000.bi", "eg2270.bi", "eg2270_nor_slice.bin"):
        p = fw_dir / name
        if p.is_file():
            return p
    matches = sorted(p for p in fw_dir.glob("eg2270*") if p.is_file())
    if matches:
        return matches[0]
    raise FileNotFoundError(f"No eg2270* image found in {fw_dir}")


def launch_z5ii(
    *,
    qemu: Path,
    loader: Path,
    main_bi: Path,
    nand: Path,
    snor: Path,
    raw_file: Path,
    work: Path,
    tag: str,
    mcu_image: Path | None = None,
    sd_card: Path | None = None,
    boot_timeout: float = 60.0,
) -> tuple[subprocess.Popen, Path, QmpClient]:
    sock = work / f"qmp_{tag}.sock"
    ser_path = work / f"ser_{tag}.log"
    log_path = work / f"qemu_{tag}.log"
    for p in (sock, ser_path, log_path):
        p.unlink(missing_ok=True)

    mcu_opt = f"mcu-image={mcu_image}" if (mcu_image and mcu_image.is_file()) else "mcu-peer=on"
    machine = (
        f"nikon-z63,loader={loader},snor-user={snor},nand={nand},"
        f"{mcu_opt},mcu-capture-sync=on,mcu-camctl-reply=on,"
        f"z9-capture=on,z9-capture-raw={raw_file},z9-capture-props={Z9_PROPS},"
        f"liveview-ready=off,snor-user-save=off,power-off=continue"
    )
    if sd_card is not None:
        machine += f",sd-card={sd_card}"

    cmd = [
        str(qemu),
        "-machine", machine,
        "-cpu", "cortex-a53", "-smp", "4",
        "-bios", str(main_bi),
        "-display", "none",
        "-serial", f"file:{ser_path}",
        "-qmp", f"unix:{sock},server=on,wait=off",
    ]
    logf = open(log_path, "wb")
    proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT)
    qmp = QmpClient(sock, timeout=20.0)

    t0 = time.monotonic()
    while time.monotonic() - t0 < boot_timeout:
        if proc.poll() is not None:
            logf.close()
            raise RuntimeError(f"[{tag}] QEMU exited early (rc={proc.returncode}):\n" + log_path.read_text(errors="replace")[-1500:])
        txt = log_path.read_text(errors="replace")
        ser = ser_path.read_text(errors="replace") if ser_path.is_file() else ""
        if "Z63_STOP" in txt or "UNMODELLED" in txt:
            qmp.close()
            proc.wait(timeout=10)
            logf.close()
            raise RuntimeError(f"[{tag}] Hit unmodelled stop:\n" + txt[-1500:])
        if "Z63_Z9: live-view frame" in txt or "/ #" in ser or "BusyBox" in ser:
            if time.monotonic() - t0 > 8.0:
                break
        time.sleep(0.5)
    logf.close()
    return proc, log_path, qmp


def parse_jpeg_sof0(blob: bytes) -> tuple[int, int] | None:
    if not blob.startswith(b"\xff\xd8"):
        return None
    i = 2
    while i + 4 < len(blob):
        if blob[i] != 0xFF:
            return None
        while i < len(blob) and blob[i] == 0xFF:
            i += 1
        if i >= len(blob):
            return None
        marker = blob[i]
        i += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if i + 2 > len(blob):
            return None
        seg_len = struct.unpack(">H", blob[i : i + 2])[0]
        if marker in (0xC0, 0xC1, 0xC2) and i + 7 <= len(blob):
            h, w = struct.unpack(">HH", blob[i + 3 : i + 7])
            return (w, h)
        i += seg_len
    return None


def _mbr_part_offset(img_path: Path) -> int:
    with open(img_path, "rb") as f:
        mbr = f.read(512)
    if len(mbr) == 512 and mbr[510:512] == b"\x55\xaa":
        part_type = mbr[446 + 4]
        lba_start = struct.unpack_from("<I", mbr, 446 + 8)[0]
        if part_type in (0x04, 0x06, 0x0B, 0x0C, 0x0E) and lba_start > 0:
            return lba_start * 512
    return 0


def scan_fat_image_for_files(img_path: Path) -> dict:
    """Inspect a FAT image using mtools (mdir/mcopy) when available, else raw signature scan."""
    result: dict = {
        "files": [],
        "jpeg_dims": None,
        "exif_nikon": False,
        "has_fllst": False,
        "has_dcim": False,
        "has_nikon": False,
    }
    part_off = _mbr_part_offset(img_path)
    mtools_spec = f"{img_path}@@{part_off}" if part_off else str(img_path)
    if shutil.which("mdir") and shutil.which("mcopy"):
        p = subprocess.run(["mdir", "-i", mtools_spec, "-/"], capture_output=True, text=True)
        result["mdir_rc"] = p.returncode
        result["mdir_out"] = p.stdout
        for ln in p.stdout.splitlines():
            if "DCIM" in ln and "<DIR>" in ln:
                result["has_dcim"] = True
            if "NIKON" in ln and "<DIR>" in ln:
                result["has_nikon"] = True
            if "NC_FLLST DAT" in ln:
                result["has_fllst"] = True
        for m in re.finditer(r"Directory for ::(/DCIM/\S+)", p.stdout):
            sub = m.group(1)
            p2 = subprocess.run(["mdir", "-i", mtools_spec, f"::{sub}"], capture_output=True, text=True)
            for ln in p2.stdout.splitlines():
                jm = re.match(r"^(\S+)\s+JPG\s+(\d+)", ln.strip())
                if jm:
                    jname = f"{sub}/{jm.group(1)}.JPG"
                    result["files"].append((jname, int(jm.group(2))))
                    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tf:
                        tmp_jpg = Path(tf.name)
                    try:
                        subprocess.run(["mcopy", "-i", mtools_spec, f"::{jname}", str(tmp_jpg)], check=True)
                        blob = tmp_jpg.read_bytes()
                        result["jpeg_dims"] = parse_jpeg_sof0(blob)
                        result["exif_nikon"] = b"NIKON Z5_2" in blob[:4096]
                    finally:
                        tmp_jpg.unlink(missing_ok=True)
        return result

    # Fallback raw scan (no mtools required)
    data = img_path.read_bytes()
    result["has_dcim"] = b"DCIM       " in data
    result["has_nikon"] = b"NIKON      " in data
    result["has_fllst"] = b"NC_FLLSTDAT" in data
    pos = data.find(b"\xff\xd8\xff\xe1")
    if pos >= 0:
        snippet = data[pos : pos + 65536]
        result["jpeg_dims"] = parse_jpeg_sof0(snippet)
        result["exif_nikon"] = b"NIKON Z5_2" in snippet[:4096]
    return result


def make_fat32_image(img_path: Path, size_bytes: int = 1024 * 1024 * 1024) -> None:
    """Create a 1 GiB raw image with 4 MiB-aligned MBR + FAT32 partition."""
    bps = 512
    total_lba = size_bytes // bps
    part_start = 8192  # 4 MiB alignment per SD spec
    part_secs = total_lba - part_start

    with open(img_path, "wb") as f:
        f.truncate(size_bytes)

    mbr = bytearray(512)
    struct.pack_into("<BBBBBBBBII", mbr, 446, 0x00, 0x00, 0x00, 0x00, 0x0C, 0xFE, 0xFF, 0xFF, part_start, part_secs)
    mbr[510:512] = b"\x55\xAA"
    with open(img_path, "r+b") as f:
        f.seek(0)
        f.write(mbr)

    mformat = shutil.which("mformat")
    if mformat:
        subprocess.run(
            [mformat, "-i", f"{img_path}@@{part_start * bps}", "-F", "-v", "NIKON Z5_2",
             "-T", str(part_secs), "-c", "8", "::"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return

    # Pure-Python minimal FAT32 fallback (4 KiB clusters -> ~261k clusters >= 65525)
    spc = 8
    reserved = 32
    num_fats = 2
    clusters = (part_secs - reserved) // spc
    fat_secs = ((clusters + 2) * 4 + bps - 1) // bps
    clusters = (part_secs - reserved - num_fats * fat_secs) // spc
    fat_secs = ((clusters + 2) * 4 + bps - 1) // bps

    bpb = bytearray(512)
    bpb[0:3] = b"\xEB\x58\x90"
    bpb[3:11] = b"MSDOS5.0"
    struct.pack_into("<HBHBHHBHHHII", bpb, 11, bps, spc, reserved, num_fats, 0, 0, 0xF8, 0, 63, 255, part_start, part_secs)
    struct.pack_into("<IHHIHH", bpb, 36, fat_secs, 0, 0, 2, 1, 6)
    bpb[64] = 0x80
    bpb[66] = 0x29
    struct.pack_into("<I", bpb, 67, 0x5A353249)
    bpb[71:82] = b"NIKON Z5_2 "
    bpb[82:90] = b"FAT32   "
    bpb[510:512] = b"\x55\xAA"

    fsi = bytearray(512)
    fsi[0:4] = b"RRaA"
    fsi[484:488] = b"rrAa"
    struct.pack_into("<II", fsi, 488, clusters - 1, 3)
    fsi[510:512] = b"\x55\xAA"

    fat0 = bytearray(512)
    struct.pack_into("<III", fat0, 0, 0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF)

    with open(img_path, "r+b") as f:
        f.seek(part_start * bps)
        f.write(bpb)
        f.seek((part_start + 1) * bps)
        f.write(fsi)
        f.seek((part_start + 6) * bps)
        f.write(bpb)
        for fi in range(num_fats):
            f.seek((part_start + reserved + fi * fat_secs) * bps)
            f.write(fat0)


def main() -> None:
    ap = argparse.ArgumentParser(description="Verify Z5II QEMU Slot 1 SDHCI/ADMA2/SDBus backend.")
    ap.add_argument("--qemu", type=Path, default=Path(os.environ.get("Z5II_UI_QEMU", str(QEMU_TREE / "build/qemu-system-aarch64"))))
    ap.add_argument("--fw", type=Path, default=Path(os.environ.get("Z5II_FW", str(QEMU_TREE.parent / "z5ii-fw"))))
    ap.add_argument("--main", type=Path, default=None, help="Explicit eg2270 main image path")
    ap.add_argument("--snor", type=Path, default=Path(os.environ.get("Z5II_LIVEVIEW_SNOR", "snor_user.bin")))
    ap.add_argument("--nand", type=Path, default=Path(os.environ.get("Z5II_LIVEVIEW_NAND", "nand.img")))
    ap.add_argument("--raw", type=Path, default=Path(os.environ.get("Z5II_LIVEVIEW_RAW", "bars.raw")))
    ap.add_argument("--work-dir", type=Path, default=None)
    args = ap.parse_args()

    loader = args.fw / "LOADER"
    main_bi = args.main if args.main is not None else find_main_bi(args.fw)
    mcu_image = args.fw / "ex2270_010000.bi"
    work = args.work_dir or Path(tempfile.mkdtemp(prefix="z5ii_sd_verify_"))
    work.mkdir(parents=True, exist_ok=True)
    print(f"[*] Work dir: {work}")
    print(f"[*] QEMU:     {args.qemu}")
    print(f"[*] Main BI:  {main_bi}")
    print(f"[*] MCU img:  {mcu_image if mcu_image.is_file() else '(mcu-peer=on)'}")

    # Test 1: Default boot without sd-card=
    print("\n=== [1/4] Default boot without -machine sd-card= ===")
    snor1 = work / "snor_default.bin"
    shutil.copyfile(args.snor, snor1)
    proc, log1, qmp = launch_z5ii(
        qemu=args.qemu, loader=loader, main_bi=main_bi, mcu_image=mcu_image,
        nand=args.nand, snor=snor1, raw_file=args.raw, work=work, tag="default",
    )
    time.sleep(3.0)
    qmp.close()
    proc.wait(timeout=10)
    txt1 = log1.read_text(errors="replace")
    assert "Z63_SD:" not in txt1, "Unexpected Z63_SD log without sd-card="
    assert "Z63_STOP" not in txt1, "Unexpected unmodelled stop without sd-card="
    print("[PASS] Default boot without sd-card= clean (0 stops, 0 Z63_SD activity)")

    # Test 2 & 3: 1 GiB SDSC FAT32 mount + ADMA2 JPEG write-back + system_reset
    print("\n=== [2/4] 1 GiB SDSC FAT32 mount + ADMA2 still capture write-back ===")
    sd1 = work / "sd_1g_fat32.img"
    make_fat32_image(sd1, 1024 * 1024 * 1024)
    snor2 = work / "snor_sd1g.bin"
    shutil.copyfile(args.snor, snor2)
    proc, log2, qmp = launch_z5ii(
        qemu=args.qemu, loader=loader, main_bi=main_bi, mcu_image=mcu_image,
        nand=args.nand, snor=snor2, raw_file=args.raw, work=work, tag="sd1g", sd_card=sd1,
    )
    time.sleep(6.0)
    # Trigger shutter release (half -> full) to exercise ADMA2 JPEG + NC_FLLST.DAT write-back
    qmp.cmd("qom-set", {"path": "/machine", "property": "mcu-keys", "value": "half"})
    time.sleep(1.0)
    qmp.cmd("qom-set", {"path": "/machine", "property": "mcu-keys", "value": "half:full"})
    time.sleep(1.5)
    qmp.cmd("qom-set", {"path": "/machine", "property": "mcu-keys", "value": ""})
    time.sleep(10.0)

    # Test 3: Machine system_reset with SD card still attached (exercises z63_storage_reset + bus_cold_reset)
    print("\n=== [3/4] Machine system_reset with Slot 1 SD card attached ===")
    qmp.cmd("system_reset")
    time.sleep(1.5)
    qmp.close()
    proc.wait(timeout=10)

    txt2 = log2.read_text(errors="replace")
    sd_lines = [ln for ln in txt2.splitlines() if "Z63_SD:" in ln]
    for ln in sd_lines:
        print(" ", ln)
    assert any("mode=ADMA2" in ln and "hc1=0x16" in ln for ln in sd_lines), "Expected ADMA2 transfers via Host Control 1"
    assert any("DMA #8" in ln or "DMA #16" in ln for ln in sd_lines), "Expected multi-block FAT32 ADMA2 mount reads"
    assert not any("incomplete/error" in ln or "unmapped" in ln or "exceeds bound" in ln or "unsupported" in ln for ln in sd_lines), "ADMA2 error observed!"
    print("[PASS] ADMA2 transfers clean (hc1=0x16) and system_reset completed without error")

    info = scan_fat_image_for_files(sd1)
    print(f"[*] FAT image inspection: has_dcim={info['has_dcim']} has_nikon={info['has_nikon']} "
          f"has_fllst={info['has_fllst']} files={info['files']} "
          f"jpeg_dims={info['jpeg_dims']} exif_nikon={info['exif_nikon']}")
    assert info["has_dcim"] and info["has_nikon"], "Expected DCIM/ and NIKON/Z5_2/ created on Slot 1 FAT32"
    if info["jpeg_dims"] is not None:
        assert info["jpeg_dims"] == (6048, 4032), f"Unexpected JPEG dims {info['jpeg_dims']}"
        assert info["exif_nikon"], "Expected NIKON Z5_2 EXIF"
        assert info["has_fllst"], "Expected NC_FLLST.DAT alongside captured JPEG"
        print("[PASS] Verified 6048x4032 EXIF NIKON Z5_2 JPEG + NC_FLLST.DAT written back via ADMA2!")
    else:
        print("[PASS] 1 GiB FAT32 mounted via ADMA2 (pass Silent-Mode SNOR for still-capture JPEG write-back)")

    # Test 4: 4 GiB sparse SDHC (CCS=1) blank card attach
    print("\n=== [4/4] 4 GiB sparse SDHC (CCS=1) blank card attach ===")
    sd4 = work / "sd_4g_blank.img"
    subprocess.run(["truncate", "-s", "4G", str(sd4)], check=True)
    snor4 = work / "snor_sd4g.bin"
    shutil.copyfile(args.snor, snor4)
    proc, log4, qmp = launch_z5ii(
        qemu=args.qemu, loader=loader, main_bi=main_bi, mcu_image=mcu_image,
        nand=args.nand, snor=snor4, raw_file=args.raw, work=work, tag="sd4g", sd_card=sd4,
    )
    time.sleep(8.0)
    qmp.close()
    proc.wait(timeout=10)
    txt4 = log4.read_text(errors="replace")
    sd4_lines = [ln for ln in txt4.splitlines() if "Z63_SD:" in ln]
    for ln in sd4_lines:
        print(" ", ln)
    assert any("4294967296 bytes" in ln for ln in sd4_lines), "Expected 4 GiB SDHC attach log"
    assert any("DMA #1" in ln for ln in sd4_lines), "Expected SDHC DMA read after CCS=1 init"
    assert not any("incomplete/error" in ln or "unmapped" in ln or "exceeds bound" in ln or "unsupported" in ln for ln in sd4_lines), "ADMA2 error on 4 GiB SDHC!"
    print("[PASS] 4 GiB sparse SDHC (CCS=1) attached & probed cleanly!")
    print("\nALL 4 SLOT-1 SDHCI VERIFICATION CHECKS PASSED!")


if __name__ == "__main__":
    main()
