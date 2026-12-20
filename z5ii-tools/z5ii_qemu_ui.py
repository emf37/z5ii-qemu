#!/usr/bin/env python3
"""Drive the Z5II QEMU UI with synthetic MCU switch frames and save screenshots.

Run from the patched QEMU tree:

  Z5II_UI_NATURAL=1 Z5II_UI_SEQ=menu,left,down \
      python3 z5ii-tools/z5ii_qemu_ui.py

When run from this repository's copy instead, point it at the tree and
firmware folder with Z5II_FW and Z5II_UI_QEMU.

Environment:
  Z5II_FW              folder holding the Z5II firmware files
  Z5II_UI_QEMU         qemu-system-aarch64 binary
  Z5II_UI_GDB          gdb-multiarch binary (default: gdb-multiarch)
  Z5II_UI_SNOR         SNOR_USER image, relative to Z5II_FW unless absolute
                       (default: snor_user.bin)
  Z5II_UI_NAND         NAND image, relative to Z5II_FW unless absolute
                       (default: nand.img)
  Z5II_UI_SEQ          comma-separated keys to tap after boot/menu setup
  Z5II_UI_OUT          screenshot prefix (default: /tmp/z5ui)
  Z5II_UI_NATURAL=1    skip the GDB menu transition and let the firmware's
                       own APPLV MENU path open the menu
  Z5II_UI_MACHINE_EXTRA extra -machine options appended verbatim
  Z5II_UI_PORT         GDB stub TCP port (default: 12449)
  Z5II_UI_AFTER        extra seconds to wait after the screen settles
  Z5II_UI_SAVE_DS=1    after SEQ, trigger the firmware DS task's settings
                       save event (eventflag 0x1000 on 0xA03D34714) and wait
                       Z5II_UI_SAVE_WAIT seconds (default 12). With the machine
                       default snor-user-save=on this writes the settings
                       records and power-down RAM dump to the SNOR_USER image.
  Z5II_UI_DEBUG=1      show gdb output

Keys currently mapped (payload byte offsets):
  right=34, left=35, up=36, down=37, center=42 (submenu/enter),
  menu=67, ok=74 (confirm/toggle), i=72
The frame is injected through the firmware's MCU family2 route2 handler
0x40ff69c8.  Each tap holds the key until the firmware reaches the APPLV or
APPMENU key-decode point, waits for that thread to return to idle, then
releases it, so one tap always yields exactly one decoded key event.
The machine now boots through the RTOS's own CPU3 hand-off path and its
normal APPLV MENU/live-view path no longer needs the old liveview-ready shim
(which is off by default), so Z5II_UI_NATURAL=1 opens the menu from the
firmware's own transition path. The tool still leaves the optional GDB
SCRTRANS fallback for older boots, and uses `power-off=continue` so an
exploratory key sequence does not terminate the VM before screenshots.
"""
import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
QEMU_TREE = HERE.parent
FW = os.environ.get("Z5II_FW", str(QEMU_TREE.parent / "z5ii-fw"))
QEMU = os.environ.get(
    "Z5II_UI_QEMU", str(QEMU_TREE / "build" / "qemu-system-aarch64"))
GDB = os.environ.get("Z5II_UI_GDB", "gdb-multiarch")
PORT = int(os.environ.get("Z5II_UI_PORT", "12449"))
OUT = os.environ.get("Z5II_UI_OUT", "/tmp/z5ui")
SEQ = [s.strip() for s in os.environ.get("Z5II_UI_SEQ", "").split(",") if s.strip()]
AFTER = float(os.environ.get("Z5II_UI_AFTER", "1.0"))
NATURAL = os.environ.get("Z5II_UI_NATURAL", "") not in ("", "0")
SAVE_DS = os.environ.get("Z5II_UI_SAVE_DS", "") not in ("", "0")
SAVE_WAIT = float(os.environ.get("Z5II_UI_SAVE_WAIT", "12"))
DEBUG = os.environ.get("Z5II_UI_DEBUG", "") not in ("", "0")
MACHINE_EXTRA = os.environ.get("Z5II_UI_MACHINE_EXTRA", "")
SNOR = os.environ.get("Z5II_UI_SNOR", "snor_user.bin")
NAND = os.environ.get("Z5II_UI_NAND", "nand.img")
PLUGIN = os.environ.get("Z5II_UI_PLUGIN", "")


def fw_path(name):
    return name if os.path.isabs(name) else os.path.join(FW, name)

KEY_OFF = {"right": 34, "left": 35, "up": 36, "down": 37,
           "center": 42, "menu": 67, "ok": 74, "i": 72}
IDLE = 0x40189A9C
KEY_FRAME = 0x40FF69C8
# Return addresses of the firmware key-decode calls: APPLV's key read
# (sub_43671F8) and every caller of the shared app key read (sub_42A8108),
# which covers APPMENU and the other app/dialog screens.
KEY_DECODE = (
    0x40392314, 0x403925AC, 0x4039264C, 0x403F328C, 0x403F3404,
    0x4040D008, 0x40411BC0, 0x404126E8, 0x40495F28, 0x40495F68,
    0x40513560, 0x40519418, 0x4061169C, 0x4062B2A0, 0x4062EB4C,
    0x4062EC14, 0x4064E684, 0x40697270, 0x40697284,
)
PPM = OUT + ".ppm"


def frame_sets(off, val):
    return f"""set {{unsigned long long}}0xa02f9e7d0 = 0x00000000007c0202
set {{unsigned long long}}0xa02f9e7d8 = 0xa02f9e7e8
set {{unsigned long long}}0xa02f9e7e0 = 0x0000010100000000
set {{unsigned long long}}0xa02f9e7e8 = 0
set {{unsigned char}}0xa02f9e7e8 = 0x01
set {{unsigned char}}0xa02f9e7ec = 0x01
set {{unsigned char}}0xa02f9e7f7 = 0x06
set {{unsigned char}}{0xa02f9e7e8 + off:#x} = {val}
"""


def main():
    for suffix in (".serial", ".ppm"):
        try:
            os.remove(OUT + suffix)
        except FileNotFoundError:
            pass
    log = open(OUT + ".log", "w")
    machine = (
        f"nikon-z63,loader={os.path.join(FW, 'LOADER')}"
        f",mcu-image={os.path.join(FW, 'ex2270_010000.bi')}"
        f",snor-user={fw_path(SNOR)}"
        f",nand={fw_path(NAND)}"
        f",mcu-wires=B14=a3:2+E3=a3:3+D12=a4:3+G6=a4:7+F4=a3:12+D7=a3:7"
        f",liveview-ready=off,power-off=continue"
        f",scanout-dump={PPM}{MACHINE_EXTRA}"
    )
    qemu = subprocess.Popen([
        QEMU,
        "-machine", machine,
        "-cpu", "cortex-a53", "-smp", "4,maxcpus=5",
        "-bios", os.path.join(FW, "eg2270_0120i0.bi"),
        "-serial", "file:" + OUT + ".serial",
        "-display", "none",
    ] + (["-plugin", PLUGIN] if PLUGIN else []) + [
        "-gdb", "tcp::%d" % PORT,
    ], stdout=log, stderr=subprocess.STDOUT)

    def gdb_call(fn, x0, x1, tag):
        cmd = f"""set pagination off
set confirm off
target remote :{PORT}
hbreak *0x40189a9c
continue
set $x0 = {x0:#x}
set $x1 = {x1:#x}
set $x30 = 0x40189a9c
set $pc = {fn:#x}
delete 1
detach
quit
"""
        path = "/tmp/z5ui-%s.gdb" % tag
        open(path, "w").write(cmd)
        subprocess.run([GDB, "-batch", "-x", path], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)

    def snap(name):
        shutil.copyfile(PPM, OUT + "_" + name + ".ppm")

    def ppm_hash():
        try:
            return hashlib.sha256(open(PPM, "rb").read()).hexdigest()
        except OSError:
            return None

    def tap(off, name):
        # Deterministic tap: hold the key until the firmware key decode point
        # is reached once, return to idle, then release before the next poll.
        before = ppm_hash()
        decode_bps = []
        for idx, addr in enumerate(KEY_DECODE, start=2):
            decode_bps.append(f"hbreak *{addr:#x}\ncondition {idx} $x0 != 0")
        decode_delete = "delete " + " ".join(
            str(i) for i in range(2, 2 + len(KEY_DECODE)))
        idle_bp = 2 + len(KEY_DECODE)
        cmd = f"""set pagination off
set confirm off
target remote :{PORT}
hbreak *{IDLE:#x}
condition 1 $_thread == 1
continue
{frame_sets(off, 1)}
set $x0 = 1
set $x1 = 0xa02f9e7d0
set $x30 = {IDLE:#x}
set $pc = {KEY_FRAME:#x}
delete 1
{chr(10).join(decode_bps)}
continue
set $key_thread = $_thread
{decode_delete}
hbreak *{IDLE:#x}
condition {idle_bp} $_thread == $key_thread
continue
{frame_sets(off, 0)}
set $x0 = 1
set $x1 = 0xa02f9e7d0
set $x30 = {IDLE:#x}
set $pc = {KEY_FRAME:#x}
delete {idle_bp}
detach
quit
"""
        path = "/tmp/z5ui-%s.gdb" % name
        open(path, "w").write(cmd)
        subprocess.run([GDB, "-batch", "-x", path], check=True,
                       stdout=None if DEBUG else subprocess.DEVNULL,
                       stderr=None if DEBUG else subprocess.DEVNULL, timeout=30)
        # Wait for scanout-dump to publish a new frame and for it to settle
        # (menus can pass through intermediate highlight/transition frames).
        deadline = time.time() + max(AFTER, 8.0)
        last = before
        last_change = time.time()
        while time.time() < deadline:
            time.sleep(0.25)
            h = ppm_hash()
            if h != last:
                last = h
                last_change = time.time()
            if (last is not None and before is not None and last != before
                    and time.time() - last_change >= 1.5):
                break
        time.sleep(0.2)
        snap(name)

    try:
        # Wait for the Linux shell banner as a boot-complete marker.
        serial = OUT + ".serial"
        deadline = time.time() + 35
        while time.time() < deadline:
            try:
                if b"Enter 'help'" in open(serial, "rb").read():
                    break
            except OSError:
                pass
            time.sleep(0.5)
        time.sleep(1.5)

        def open_menu():
            gdb_call(0x4038E544, 0xA028342C8, 0x20002, "scr")  # APPLV -> APPMENU
            time.sleep(1.5)
            ev4 = f"""set pagination off
set confirm off
target remote :{PORT}
hbreak *0x40189a9c
continue
set {{unsigned int}}0xa02f9e7d0 = 1
set {{unsigned int}}0xa02f9e7d4 = 0
set $x0 = 4
set $x1 = 0xa02f9e7d0
set $x30 = 0x40189a9c
set $pc = 0x40d32f1c
delete 1
detach
quit
"""
            open("/tmp/z5ui-ev4.gdb", "w").write(ev4)
            subprocess.run([GDB, "-batch", "-x", "/tmp/z5ui-ev4.gdb"], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            time.sleep(0.5)
            gdb_call(0x40D32F1C, 3, 0, "ev3")
            time.sleep(0.8)
            gdb_call(0x40D32F1C, 2, 0, "ev2")
            time.sleep(2.8)

        if not NATURAL:
            open_menu()
            # If the menu did not paint (timing/boot race), retry the transition once.
            try:
                body = open(PPM, "rb").read().split(b"\n", 3)[3]
                painted = sum(1 for b in body[::4096] if b)
            except Exception:
                painted = 0
            if painted < 10:
                print("first menu transition did not paint; retrying")
                open_menu()
        snap("00_base")
        for idx, key in enumerate(SEQ, 1):
            if key not in KEY_OFF:
                raise SystemExit("unknown key: " + key)
            tap(KEY_OFF[key], "%02d_%s" % (idx, key))
        if SAVE_DS:
            print("triggering firmware DS settings-save event")
            # sub_4BE6F88(0xA03D34714, 0x1000): the DS task's event bits;
            # 0x1000 runs its settings save (sub_4E9CADC(0)) and power-down
            # record dump.  The target address is runtime 0x40D30F10.
            gdb_call(0x40D30F10, 0xA03D34714, 0x1000, "save-ds")
            time.sleep(SAVE_WAIT)
        print("done")
    finally:
        qemu.terminate()
        try:
            qemu.wait(5)
        except subprocess.TimeoutExpired:
            qemu.kill()
        log.close()
    try:
        from PIL import Image
        import glob
        for p in sorted(glob.glob(OUT + "_*.ppm")):
            im = Image.open(p)
            im.save(p[:-4] + ".png")
            im.resize((640, 480)).save(p[:-4] + "_small.png")
    except Exception as e:
        print("PIL conversion skipped:", e)


if __name__ == "__main__":
    main()
