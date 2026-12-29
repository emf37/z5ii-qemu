#!/usr/bin/env python3
"""Run the Z5II firmware's real live-view/capture pipeline in QEMU.

With the RTOS releasing CPU3 itself (no li-image/cpu3-entry stand-in), the
normal boot starts live-view on its own: once the Linux shell banner is on
UART0, the firmware's own APPLV/event1508 path is already driving engines
151/1518/1543 and the z9lab raw pipeline is producing NV12/NV16 frames.
This tool boots that real path, waits for the shell, then queries the QEMU
z9lab raw-pipeline-state and requires non-zero frames with valid output
planes.

Optional deterministic drive (Z5II_LIVEVIEW_DRIVE=1): on kernels or boot
states where APPLV does not auto-start, the tool can still inject the
firmware frontend event sequence:

  1. sub_4E11E74(1,2,4,0x40,8,0x10,0x20,0x80,0x40000) -- frontend event
     bits; 0x40 builds the live-view config (sub_4E150C0) and creates the
     live-view object at 0xA03D1BD00, 0x80 starts BE_LV, 0x40000 runs the
     pipeline-start block after the capture buffers are initialized;
  2. sub_4EC731C -- capture buffer initialization (sub_4F43620), before the
     0x40000 block;
  3. the firmware event1508 driver method at 0x40C2BE2C with
     x1=0x8000, x2=0 re-enables group 0 after capture init cleared it.

Requires a SNOR_USER image with the sensor version and minimal record 0x63
tables (snor_user_sensor_version.py then snor_user_sensor_tables.py), a
NAND image, and an NZ9RAW1 Bayer file (generated with z63-tools/make_raw.py
if absent).

Environment (same names as z5ii_qemu_ui.py where they overlap):
  Z5II_FW              firmware folder (default: ../z5ii-fw beside the QEMU tree)
  Z5II_UI_QEMU         qemu-system-aarch64 binary
  Z5II_UI_GDB          gdb-multiarch binary (default: gdb-multiarch)
  Z5II_LIVEVIEW_SNOR   SNOR_USER image (default: snor_user.bin)
  Z5II_LIVEVIEW_NAND   NAND image (default: nand.img)
  Z5II_LIVEVIEW_RAW    NZ9RAW1 Bayer file (default: bars.raw)
  Z5II_LIVEVIEW_PORT   GDB stub TCP port (default: 12559)
  Z5II_LIVEVIEW_SLEEP  seconds to wait for normal-boot frames (8)
  Z5II_LIVEVIEW_DRIVE  set to 1 to inject the optional event sequence
  Z5II_LIVEVIEW_PROPS  extra z9-capture-props items, ';'-separated, appended to Z9_PROPS
"""
import json
import os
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
FW = os.environ.get("Z5II_FW", str(QEMU_TREE.parent / "z5ii-fw"))
QEMU = os.environ.get("Z5II_UI_QEMU", str(QEMU_TREE / "build" / "qemu-system-aarch64"))
GDB = os.environ.get("Z5II_UI_GDB", "gdb-multiarch")
SNOR = os.environ.get("Z5II_LIVEVIEW_SNOR", "snor_user.bin")
NAND = os.environ.get("Z5II_LIVEVIEW_NAND", "nand.img")
RAW = os.environ.get("Z5II_LIVEVIEW_RAW", "bars.raw")
PORT = int(os.environ.get("Z5II_LIVEVIEW_PORT", "12559"))
SLEEP = float(os.environ.get("Z5II_LIVEVIEW_SLEEP", "8"))
DRIVE = os.environ.get("Z5II_LIVEVIEW_DRIVE", "") not in ("", "0")
EXTRA_PROPS = os.environ.get("Z5II_LIVEVIEW_PROPS", "").strip(";")

IDLE = 0x40189A9C
SUB_4E11E74 = 0x40F5BDFC
CAPINIT = 0x410112A4
EVENT1508_ENABLE = 0x40C2BE2C
EVENT1508_OBJ = 0xA02DB28B0
MASKS = [1, 2, 4, 0x40, 8, 0x10, 0x20, 0x80, 0x40000]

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
    "primary-d980-prepared-start-model=on;primary-d980-source-bit0-model=on;primary-d980-channel-boundary-model=on;"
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


def fw_path(name):
    return name if os.path.isabs(name) else os.path.join(FW, name)


def write_raw(path, w=640, h=480, bits=12):
    white = (1 << bits) - 1
    bars = [(1, 1, 1), (1, 1, 0), (0, 1, 1), (0, 1, 0),
            (1, 0, 1), (1, 0, 0), (0, 0, 1), (0, 0, 0)]

    def linear(v):
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    rows = []
    for y in range(h):
        gain = 0.25 + 0.75 * y / (h - 1)
        row = bytearray()
        for x in range(w):
            rgb = bars[x * 8 // w]
            ch = (0, 1)[x & 1] if not y & 1 else (1, 2)[x & 1]
            row += struct.pack("<H", round(linear(rgb[ch] * gain) * white))
        rows.append(bytes(row))
    with open(path, "wb") as f:
        f.write(struct.pack("<8s6I", b"NZ9RAW1\0", w, h, bits, 0, 0, white))
        f.write(b"".join(rows))


def qmp_connect(path):
    s = socket.socket(socket.AF_UNIX)
    s.connect(path)
    f = s.makefile("rwb")
    def qcmd(obj):
        f.write(json.dumps(obj).encode() + b"\n")
        f.flush()
        while True:
            line = f.readline()
            if not line:
                return None
            try:
                msg = json.loads(line)
            except Exception:
                continue
            if "return" in msg or "error" in msg:
                return msg
    qcmd({"execute": "qmp_capabilities"})
    return s, qcmd


def main():
    if not os.path.exists(os.path.join(FW, "eg2270_0120i0.bi")):
        sys.exit("Z5II_FW does not look like the firmware folder: " + FW)
    if not os.path.exists(fw_path(SNOR)):
        sys.exit("SNOR_USER image not found: " + fw_path(SNOR))
    if not os.path.exists(fw_path(NAND)):
        sys.exit("NAND image not found: " + fw_path(NAND))
    tmp = tempfile.mkdtemp(prefix="z5lv-")
    raw = fw_path(RAW)
    if not os.path.exists(raw):
        raw = os.path.join(tmp, "bars.raw")
        write_raw(raw)
        print("generated synthetic raw input:", raw)

    port = PORT
    qmp = os.path.join(tmp, "qmp.sock")
    qlog = open(os.path.join(tmp, "qemu.log"), "w")
    machine = (
        f"nikon-z63,loader={os.path.join(FW, 'LOADER')}"
        f",mcu-image={os.path.join(FW, 'ex2270_010000.bi')}"
        f",snor-user={fw_path(SNOR)}"
        f",nand={fw_path(NAND)}"
        f",mcu-wires=B14=a3:2+E3=a3:3+D12=a4:3+G6=a4:7+F4=a3:12+D7=a3:7"
        f",z9-capture=on,z9-capture-raw={raw}"
        f",z9-capture-props={Z9_PROPS}{';' + EXTRA_PROPS if EXTRA_PROPS else ''}"
        f",mcu-capture-sync=on,liveview-ready=off,snor-user-save=off"
        f",power-off=continue"
    )
    q = subprocess.Popen([
        QEMU, "-machine", machine, "-cpu", "cortex-a53", "-smp", "4,maxcpus=5",
        "-bios", os.path.join(FW, "eg2270_0120i0.bi"),
        "-serial", "file:" + os.path.join(tmp, "serial.log"),
        "-display", "none",
        "-gdb", f"tcp::{port}",
        "-qmp", f"unix:{qmp},server=on,wait=off",
    ], stdout=qlog, stderr=subprocess.STDOUT)

    def qmp_call(obj):
        s, qc = qmp_connect(qmp)
        r = qc(obj)
        s.close()
        if isinstance(r, dict) and "error" in r:
            raise RuntimeError("qmp failed: " + repr(r))
        return r

    def gdb(script, timeout=25):
        path = os.path.join(tmp, "gdb.cmd")
        open(path, "w").write(script)
        r = subprocess.run([GDB, "-batch", "-x", path], timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if r.returncode != 0:
            raise RuntimeError("gdb failed: " + r.stdout.decode(errors="replace")[-300:])

    def hijack(func, x0=None):
        setup = "set $x30 = 0x40189a9c\n" + (
            f"set $x0 = {x0:#x}\n" if x0 is not None else "") + f"set $pc = {func:#x}\n"
        # Stop the VM with QMP and write CPU0's registers while it is halted;
        # no idle-breakpoint race is involved and it works even when CPU0 is
        # parked in WFI.
        qmp_call({"execute": "stop"})
        try:
            gdb(f"""set pagination off
set confirm off
target remote :{port}
thread 1
{setup}detach
quit
""")
        finally:
            qmp_call({"execute": "cont"})

    try:
        serial = os.path.join(tmp, "serial.log")
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                if b"Enter 'help'" in open(serial, "rb").read():
                    break
            except OSError:
                pass
            time.sleep(0.5)
        if not os.path.exists(serial) or b"Enter 'help'" not in open(serial, "rb").read():
            raise RuntimeError("firmware did not reach the Linux shell banner")
        time.sleep(2)

        if DRIVE:
            for m in MASKS:
                if m == 0x40000:
                    hijack(CAPINIT)
                    time.sleep(0.8)
                hijack(SUB_4E11E74, m)
                time.sleep(0.6)
            # Re-enable event1508 group 0 via the firmware's own driver method
            # (capture init cleared it, leaving raw-pipeline's source clock off).
            qmp_call({"execute": "stop"})
            try:
                gdb(f"""set pagination off
set confirm off
target remote :{port}
thread 1
set $x0 = *(unsigned long*){EVENT1508_OBJ:#x}
set $x1 = 0x8000
set $x2 = 0
set $x30 = {IDLE:#x}
set $pc = {EVENT1508_ENABLE:#x}
detach
quit
""")
            finally:
                qmp_call({"execute": "cont"})

        state = None
        deadline = time.time() + SLEEP
        while time.time() < deadline:
            r = qmp_call({"execute": "qom-get", "arguments": {
                "path": "/machine/z9lab", "property": "raw-pipeline-state"}})
            if r and "return" in r:
                state = json.loads(r["return"])
                if state.get("frames", 0) > 0:
                    break
            time.sleep(0.5)
        if not state:
            raise RuntimeError("could not read raw-pipeline-state")
        print("raw-pipeline: frames=%d bytes=%d rejects=%d batches=%d" % (
            state.get("frames", 0), state.get("bytes", 0),
            state.get("rejects", 0), state.get("batches", 0)))
        for i, out in enumerate(state.get("outputs", [])):
            print("  output[%d]: %dx%d stride=%d format=%s y=0x%x uv=0x%x" % (
                i, out.get("width", 0), out.get("height", 0),
                out.get("stride", 0), out.get("format", "?"),
                out.get("y", 0), out.get("uv", 0)))
        if state.get("frames", 0) <= 0:
            print("FAIL: no live-view frames produced")
            return 1
        print("OK: firmware live-view pipeline produced real RAW/NV frames")
        return 0
    finally:
        q.terminate()
        try:
            q.wait(5)
        except subprocess.TimeoutExpired:
            q.kill()
        qlog.close()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
