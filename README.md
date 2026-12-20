# qemu-nikon-z5ii

Patches for QEMU 10.2.4 that add `nikon-z63`, the EXPEED 7 machine from the
Z 6III project, brought up for a Nikon Z5II's own firmware. The Z5II's RTOS
runs on three Cortex-A53 cores, Linux on the fourth, and the real ex2270 body
MCU firmware runs beside them on a modelled Cortex-M4. The camera boots to its
GUI, displays the shooting menus at 1280x960, accepts button presses through
its real MCU key path (`mcu-keys=`), and takes deterministic synthetic button
taps from `z5ii-tools/z5ii_qemu_ui.py`.

The repository contains no firmware and no data from a camera.

```
patches/     71 patches for QEMU v10.2.4 (git format-patch; apply with git am)
z5ii-tools/  the scripts this README uses, as the patches add them
SHA256SUMS   the firmware files the machine was brought up against
COPYING      GNU General Public License version 2
```

Patches 0001-0061 are the shared `nikon-z63` machine and its device models
from the Z 6III project. Patches 0062-0071 are the Z5II bring-up, display,
hand-off, live-view-state, tool, SNOR write-back, live-view/save and real-MCU
key patches. The commands below run from the
patched QEMU tree, which has the same `z5ii-tools/` directory. The Python
scripts also run from this repository's copy when `Z5II_FW` and
`Z5II_UI_QEMU` point at your firmware folder and QEMU binary.

## What works

- **Boot.** The Z5II RTOS starts on CPUs 0-2 and runs without unmodelled
  accesses. The real `ex2270` body MCU image runs on the fifth CPU.
- **Linux hand-off.** The RTOS copies the LI members (kernel, device tree,
  initramfs) out of the SNOR_USER window, then hands CPU3 to Linux 4.14.313.
  Before the hand-off QEMU patches the RTOS-loaded device tree with the
  initramfs range and removes the UART's `console` property, giving the
  firmware's own exception reporter and a BusyBox shell on UART0.
- **NAND provisioning.** `z5ii-tools/nand_provision.py` writes the LI NISI
  container into ANAND volume 0 with the firmware's own write routine
  `0x411590ec`, then lets the loader read it back.
- **Display.** Display unit 1 output 1 drives a 1280x960 scanout. The 2D GFX
  engine renders the menu canvas and layer 0 is composed through YYUV+A with
  alpha. `scanout-dump=` writes the frame as a PPM about once a second.
- **Menus and keys.** With the liveview-ready shim below, the firmware's own
  APPLV MENU path opens the PHOTO SHOOTING MENU from a synthetic MENU key.
  The reachable tabs (photo shooting, video recording, custom settings,
  playback, setup and network) and their submenus render and respond.
  On the tested boot, `center` opens a submenu and `ok` toggles the Focus
  point checkbox in Playback display options and selects Slot 2 in the
  Dual-format recording PB slot list.
- **Real body MCU keys.** With the real `ex2270` image, the `mcu-keys=`
  machine property (at startup, or `qom-set /machine mcu-keys` at run time)
  drives the MCU's own key scan and the real MCU sends family2 kind 1 switch
  reports to the EXPEED. Verified through that path: `menu` (`0x43`, opens
  the shooting menu), `ok` (`0x4a`), `up`/`down`/`left`/`right`
  (`0x24`/`0x25`/`0x23`/`0x22`), `iso` (`0x16`), `fn` (`0x3b`), `exp-comp`
  (`0x15`), `half` (`0x07`), `af-on` (`0x1b`) and `play` (`0x44`). The
  ex2270 key task does not poll the Z 6III FMPI2C1 expanders: it scans a 5x6
  active-low GPIO matrix on PF2..PF6 rows and PF7..PF12 columns plus direct
  active-low GPIO keys.
- **Touch routing.** The Z5II firmware's touch probes on I2C bank 3
  (addresses `0x38` and `0x48`) are routed to the shared touch model.
- **SNOR_USER write-back.** Erases and page programs issued through the
  serial-NOR controller are now written back to the `snor-user=` image
  file at the same offset (`snor-user-save=on`, the default). The
  firmware stores its settings journal and power-down RAM dump in
  SNOR_USER, so those writes no longer vanish when QEMU exits. Use a copy
  of the image for each run, as with `nand=`; set `snor-user-save=off` to
  keep the input read-only.
- **Real live-view capture pipeline.** With record 0x63's minimal parameter
  table (`snor_user_sensor_tables.py`) and the deterministic firmware event
  sequence driven by `z5ii-tools/z5ii_liveview.py`, the Z5II firmware's own
  live-view/capture path configures engines 151, 1518 and 1543 and makes the
  z9lab raw pipeline produce real frames: the verified run reached 177 frames
  and three outputs (`640x480` NV12, `1024x680` NV12, `1920x1080` NV16). The
  tool drives the firmware frontend event bits, capture init and the
  event1508 group-0 enable through GDB; it still consumes the synthetic
  `NZ9RAW1` bars input, not a physical sensor.
- **Declared liveview-ready state.** `-machine liveview-ready=on` (the
  default) writes the five APPLV readiness words once when the Linux shell
  banner reaches UART0. With it, MENU runs the firmware's own transition
  path without GDB state pokes. Set `liveview-ready=off` to see the
  unmodified register-level boot, where MENU does nothing. Setting `0x208C`
  (storage `0xA03EB4D0C`) is already cleared to zero by the firmware's own
  settings initialisation on this boot, so the shim does not write it.
- **Settings persistence across restart.** The SNOR_USER write-back plus the
  firmware DS task's settings-save event (`sub_4E9CADC(0)`: records plus the
  power-down RAM dump) persists menu edits. Verified with the Dual-format
  recording PB slot: edit it to Slot 2, trigger the DS save event with
  `Z5II_UI_SAVE_DS=1`, exit and reboot with the same SNOR_USER image; the
  Playback menu shows Slot 2. The Z5II power-down dump load PC `0x40c07cb4`
  is accepted alongside the Z 6III `0x40c07914`, so the dump completes
  without stopping on unmodeled sensor-interface words.

### What does not work yet

- **Live-view still needs a driven event sequence, and the sensor data is
  synthetic.** The `liveview-ready` shim remains required for the normal
  MENU/app path, and live-view frames require the firmware event sequence in
  `z5ii_liveview.py` rather than a normal boot. Record 0x63's parameter table
  is a minimal declared fill, not recovered calibration, and the z9lab capture
  models consume synthetic `NZ9RAW1` bars; the physical sensor protocol and
  real calibration tables are not modeled or recovered.
- **Still capture, playback, movie recording, card storage, USB, lens and
  Wi-Fi/Bluetooth** are not brought up or validated on the Z5II. The shared
  Z 6III models for those paths are in the tree but have not been adapted
  to this body.
- **MCU power-off and a few key names remain unvalidated.** The ex2270
  firmware contains no FMPI2C1 base (`0x40006000`) and no `IoExpCyc` task,
  so it never issues the Z 6III expander reads at `0x22`/`0x23`; its key
  path is the GPIO matrix and direct pins modelled by patch `0071`.
  `ss-up`/`ss-down`/`ss-left`/`ss-right` and `illuminate` are accepted by
  `mcu-keys` but are no-ops because those switches are not present in this
  body's switch tables. `power=off` produces a family2 route2 kind 1 report
  whose byte 4 changes 1→0, which the EXPEED's `sub_4EAB2B4` parses into SW0
  bit 9 (`0x200`), but the tested boot state does not reach the power-down
  frame or drop the power-hold line.
- **SNOR_USER is synthetic.** The real factory parameter partition has not
  been read from a body. `snor_user_build.py` builds the bring-up image from
  the firmware components, `snor_user_param_fix.py` zeroes two object-34 loop
  counts, `snor_user_sensor_version.py` sets the Z5II sensor version field at
  record 0x63 `+0x117014` to `11 00`, and `snor_user_sensor_tables.py` writes
  the minimal record 0x63 selector/parameter table; these are diagnostic
  inputs, not recovered calibration or per-unit data.
- **Setting 0x208C** is an internal settings-manager item, not a raw
  live-view flag or a named menu setting: it lives in settings group 0x20
  (item 0x8C), has type 9 (u32), size 4, storage pointer `0xA03EB4D0C` and
  default value 0. The generic getter `sub_4E9FBDC` (with wrappers
  `sub_4E9D324` and `sub_42AEDBC`) reads it. The firmware's name table
  (`0x89D63D0` pointers, `0x89D8320` setting IDs) maps the 1002 named
  `eDSID_Setting_*` entries to IDs through `0x064A` and has no name for
  `0x208C`, so no user-facing menu label can be recovered from it. Its
  boot-time role is concrete: `sub_4C0E7DC` reads it as the fallback for
  internal setting `0x0003` when internal `0x2725` is clear, combines it
  with `FuncReleaseButton` (`0x158D`), and stores state 1/2/4 in an object
  field. On a change, `sub_4E3710C` updates global `0xA03D20EB4` and
  enables/disables feature flags 77/78 and event 40 when the value is 1.
  UI/menu predicates (`sub_42449A0`, `sub_44F47F4`, `sub_456588C`) query it
  as an internal gate. It also selects which switch-mapping table
  `sub_4BF0600` applies while building the remapped switch snapshot:
  `0xA0282BAD8` when clear (61 entries in nine banks) and `0xA0282E088`
  when set (81 entries), before posting event flag `0x200` on the switch
  event object `0xA033634B0`. Writing storage `0xA03EB4D0C` to 1 in a debugger
  therefore changes the synthetic MENU key mapping (the unmodified menu key
  stops opening the menu unless the menu transition is driven directly), which
  matches an internal layout/capability selector rather than a plain live-view
  knob. No writes to its storage were observed during boot or the tested menu
  paths, and the `liveview-ready` shim does not write it; what product feature
  the 77/78 gates name is still not recovered.
- **Menu edits still need an explicit save trigger in this emulation.** A
  menu change alone does not reach the firmware's save path before QEMU is
  terminated. Use `Z5II_UI_SAVE_DS=1` (DS task event flag `0x1000`) after the
  edit; normal power-off/standby triggering through the real body MCU has not
  yet been validated.

The machine follows one rule: an access that no model claims stops the VM and
prints the PC. It never returns an invented value. `-action shutdown=pause`
turns that stop into a pause, which keeps the last frame and QMP available.

## Build

```sh
git clone --depth 1 --branch v10.2.4 https://gitlab.com/qemu-project/qemu.git qemu-z5ii
cd qemu-z5ii
git switch -c nikon-z5ii
git am /path/to/z5ii-qemu/patches/*.patch
./configure --target-list=aarch64-softmmu --enable-plugins --disable-pvg --disable-docs --disable-werror
ninja -C build qemu-system-aarch64
```

Tag `v10.2.4` is upstream commit `3e0bcba1ca7d`. Applying the 71-patch series
gives tree `5bd72cd4`, which builds from scratch with the commands above.

`--disable-pvg` avoids QEMU 10.2.4's Apple graphics device on systems where
the SDK no longer has `PGTask_t` (macOS 27); the machine does not use that
device. The shared tree needs glib, pixman, libfdt (dtc), libjpeg
(jpeg-turbo), and x264/x265 for the inherited Wave5 encoder model. On macOS:
`brew install glib pixman jpeg-turbo dtc x264 x265 meson ninja pkg-config`.

## Firmware

The machine was brought up against the Z5II firmware files below. They are
not included. Check yours against the hashes; the same list is in
`SHA256SUMS`, so `sha256sum -c SHA256SUMS` (or `shasum -a 256 -c SHA256SUMS`)
works in the folder that holds them:

```
d6280b2678ec68883189520ebfb24e03f1371a5b44303c015d9ae5a5d556c44c  eg2270_0120i0.bi
59be11e23d53025c3fb1e5c6471b09911894effa061313aaa06627ed89f350ae  li2270_0120i0.bi
f768b7ef0a6150ab93a97738b664f7de2ef58475b00c6b948f7cb0b566a02908  vr2270_010000.bi
171f180a5eec1be3176b63d78c4d05dee2f3f0d82d2ddc7d60e78e75c05c02be  ex2270_010000.bi
7adff76278e0a0f1fc1489b348255b1cae41f963407119cb1e427b17c2f606df  LOADER
809515c1a28b339b284c751663190135dcb6df778345f581a5f7c9c6ea8c054e  _tpj01_0210.bin
```

| file | what it is | how the machine takes it |
| --- | --- | --- |
| `eg2270_0120i0.bi` | the EXPEED's RTOS image | `-bios` |
| `li2270_0120i0.bi` | the Linux component (kernel, two device trees, initramfs) | `li-image=`, NAND provisioning, and `snor_user_build.py` |
| `vr2270_010000.bi` | the remaining component of the set | `snor_user_build.py` |
| `ex2270_010000.bi` | the body MCU's flash image | `mcu-image=` |
| `LOADER` | the 0x160000-byte loader band below the image | `loader=` |
| `_tpj01_0210.bin` | the firmware set's `tpj` component | `snor_user_build.py` |

### Inputs you make

- **Synthetic SNOR_USER** (`snor-user=`). The Z5II RTOS reads the Linux
  members from this 0x2680000-byte window. Build the bring-up image from your
  firmware files, clear the object-34 loop counts, and set the Z5II sensor
  version field:

  ```sh
  python3 z5ii-tools/snor_user_build.py --li li2270_0120i0.bi \
      --tpj _tpj01_0210.bin --vr vr2270_010000.bi --out snor_user_raw.bin
  # snor_user_raw.bin sha256: c713102775d642963021c9db210711827b9d1f40f1a2b831bf137b528923111f
  python3 z5ii-tools/snor_user_param_fix.py snor_user_raw.bin snor_user_tmp.bin
  # snor_user_tmp.bin sha256: 62e4cd9e190740addf8b4d2f5afe455df6c2fff5707d02218579954208433181
  python3 z5ii-tools/snor_user_sensor_version.py snor_user_tmp.bin snor_user_ver.bin
  # snor_user_ver.bin sha256: 35cea8fb3bb420b40704752fac705e04d37cabc0467a5c050d7c1bbeddb54b36
  python3 z5ii-tools/snor_user_sensor_tables.py snor_user_ver.bin snor_user.bin
  # snor_user.bin     sha256: e619df0988bfa21b336cbf54c5266fc3c9f67136b1f8bc64fb35d6a206cdb653
  ```

  The builder lays out the ENDM subpartition sentinels, `_tpj01_0210.bin` at
  0x462e0000, `vr` at 0x46300000, the kernel at 0x46400000, the selected
  device tree at 0x469e0000 and the initramfs at 0x46a00000. The parameter
  fix zeroes 12 bytes at `0x462edb2c..0x462edb37`; without it the RTOS's
  config builder treats `0xffffffff` as a loop count and wipes DRAM. The
  sensor version fix writes `11 00` at record 0x63 `+0x117014`, matching the
  Z5II check at runtime `0x41146D70` (the Z 6III `+0x117ab4` field is not
  read by this firmware) and clearing the capture-path error dialog.
  `snor_user_sensor_tables.py` fills the minimal record 0x63 live-view table
  (selector bytes at `+0x10EAB0` all point at entry 1 at `+0x10EAD0`, with
  size 1024 and mode 0); the live-view config reader at runtime `0x41147D88`
  faults when that selector is zero. A real per-unit SNOR_USER dump from a
  camera would replace the synthetic image.
  Give each run its own copy: with `snor-user-save=on` (default) the
  firmware's settings-journal writes are written back to this file.

- **NAND image** (`nand=`). The firmware writes the LI container into ANAND
  volume 0 with its own code:

  ```sh
  FW=/path/to/z5ii-fw
  python3 z5ii-tools/nand_provision.py --qemu build/qemu-system-aarch64 \
      --eg "$FW/eg2270_0120i0.bi" --loader "$FW/LOADER" \
      --mcu-image "$FW/ex2270_010000.bi" --snor-user "$FW/snor_user.bin" \
      --li "$FW/li2270_0120i0.bi" --nand "$FW/nand.img"
  ```

  The firmware writes to the NAND while it runs, so give each run a copy.
  The script records the hashes and units written in `nand.img.json`.

## Run

```sh
FW=/path/to/z5ii-fw
cp "$FW/nand.img" "$FW/run-nand.img"
build/qemu-system-aarch64 -name z5ii \
  -machine "nikon-z63,loader=$FW/LOADER,mcu-image=$FW/ex2270_010000.bi,li-image=$FW/li2270_0120i0.bi,cpu3-entry=0xa07800000,snor-user=$FW/snor_user.bin,nand=$FW/run-nand.img,mcu-wires=B14=a3:2+E3=a3:3+D12=a4:3+G6=a4:7+F4=a3:12+D7=a3:7,scanout-dump=frame.ppm" \
  -cpu cortex-a53 -smp 4,maxcpus=5 -bios "$FW/eg2270_0120i0.bi" \
  -serial file:serial.log -display none
```

- `-smp 4,maxcpus=5` is required with `mcu-image=`, because the M4 is the
  fifth CPU.
- The serial log carries the RTOS exception reporter and the Linux boot log,
  ending at the BusyBox shell banner. `liveview-ready` fires once on that
  banner, after the GUI has settled.
- `scanout-dump=` writes the screen as a PPM about once a second.
- Add `,liveview-ready=off` to the machine options to disable the declared
  ready-state shim.
- SNOR_USER write-back is on by default (`snor-user-save=on`); add
  `,snor-user-save=off` to keep the `snor-user=` image unchanged.
- `qemu-system-aarch64 -machine nikon-z63,help` lists every machine option
  and its description.

### Driving the camera

`z5ii-tools/z5ii_qemu_ui.py` boots the machine, waits for the Linux shell
banner, optionally runs the firmware's own APPLV MENU path, and taps keys
through the firmware's MCU family2 route2 handler `0x40ff69c8`. Each tap is
deterministic: it holds the synthetic key until one of the firmware's key
decode calls runs (APPLV's key read and every caller of the shared app key
read `sub_42A8108`, covering APPMENU and the other app/dialog screens), waits
for the same thread to return to idle, then releases it.

```sh
cd qemu-z5ii
Z5II_FW="$FW" Z5II_UI_NATURAL=1 Z5II_UI_SEQ=menu \
    python3 z5ii-tools/z5ii_qemu_ui.py
```

The screenshots are written as `<Z5II_UI_OUT>_00_base.ppm` and
`<Z5II_UI_OUT>_NN_<key>.ppm` (and `.png` when Pillow is installed). Without
`Z5II_UI_NATURAL=1` the tool opens the menu by calling the firmware's own
`SCRTRANS` and app-switch routines through GDB instead.

Environment variables:

- `Z5II_FW` — firmware folder; defaults to `../z5ii-fw` beside the patched
  QEMU tree.
- `Z5II_UI_QEMU` — QEMU binary; defaults to
  `<patched tree>/build/qemu-system-aarch64`.
- `Z5II_UI_GDB` — GDB binary; defaults to `gdb-multiarch`.
- `Z5II_UI_SNOR` / `Z5II_UI_NAND` — image names relative to `Z5II_FW`
  (defaults `snor_user.bin` and `nand.img`).
- `Z5II_UI_SEQ` — comma-separated keys: `left`, `right`, `up`, `down`,
  `center` (submenu/enter), `ok` (confirm/toggle), `menu`, `i`.
- `Z5II_UI_OUT` — output prefix (default `/tmp/z5ui`).
- `Z5II_UI_PORT` — GDB stub TCP port (default `12449`).
- `Z5II_UI_MACHINE_EXTRA` — text appended to the `-machine` argument.
- `Z5II_UI_SAVE_DS=1` — after the key sequence, trigger the firmware DS task's
  settings-save event (event flag `0x1000`) and wait `Z5II_UI_SAVE_WAIT`
  seconds (default 12). With `snor-user-save=on` this writes the settings
  records and power-down RAM dump into the SNOR_USER image.
- `Z5II_UI_DEBUG=1` — show GDB output.

Run from this repository's copy by setting `Z5II_FW` and `Z5II_UI_QEMU` to
the firmware folder and patched-tree binary.

The real MCU key path uses the machine `mcu-keys` property instead of GDB
injection. Supported Z5II names are `menu`, `ok`, `i`, `disp`, `play`, `up`,
`down`, `left`, `right`, `release-mode`, `ss-center`, `delete`, `zoom-in`,
`zoom-out`, `exp-comp`, `iso`, `picture-control`, `movie`, `fn`, `fn2`,
`half`, `full` (also holds `half`), `af-on`, `fn-v` and `af-on-vpos`;
`ss-up`/`ss-down`/`ss-left`/`ss-right` and `illuminate` are no-ops. For
example, add `,mcu-keys=menu` to the `-machine` string to hold MENU at
startup, or send QMP `qom-set /machine mcu-keys menu` and then
`qom-set /machine mcu-keys ""` to press and release it at run time.

Menu setting persistence across a restart (worked example, Dual-format PB
slot):

```sh
cp snor_user.bin persist_snor.bin
cp nand.img persist_nand.img
Z5II_FW="$FW" Z5II_UI_NATURAL=1 Z5II_UI_SNOR=persist_snor.bin \
  Z5II_UI_NAND=persist_nand.img Z5II_UI_OUT=/tmp/z5persist \
  Z5II_UI_SEQ=menu,left,down,down,down,right,down,down,down,down,right,down,ok \
  Z5II_UI_SAVE_DS=1 python3 z5ii-tools/z5ii_qemu_ui.py
# Reboot the same SNOR_USER image and navigate back to the row:
Z5II_FW="$FW" Z5II_UI_NATURAL=1 Z5II_UI_SNOR=persist_snor.bin \
  Z5II_UI_NAND=persist_nand.img Z5II_UI_OUT=/tmp/z5verify \
  Z5II_UI_SEQ=menu,left,down,down,down,right,down,down,down,down \
  python3 z5ii-tools/z5ii_qemu_ui.py
# /tmp/z5verify_10_down.png now shows Dual-format recording PB slot [2].
```

### Live-view pipeline check

`z5ii-tools/z5ii_liveview.py` runs the firmware's live-view/capture sequence
and asserts that the z9lab raw pipeline produced frames:

```sh
cp snor_user.bin lv_snor.bin
cp nand.img lv_nand.img
Z5II_FW="$FW" Z5II_LIVEVIEW_SNOR=lv_snor.bin Z5II_LIVEVIEW_NAND=lv_nand.img \
    python3 z5ii-tools/z5ii_liveview.py
```

A successful run prints `frames=...` (verified: `frames=177 bytes=1000488960
rejects=0 batches=44`) and three output planes (`640x480` NV12, `1024x680`
NV12, `1920x1080` NV16). If `bars.raw` is absent the tool writes a synthetic
`NZ9RAW1` test pattern; `snor-user-save=off` keeps the SNOR image unchanged.
The tool drives the firmware handlers with GDB (`sub_4E11E74` event bits,
`sub_4EC731C` capture init and the event1508 driver enable at `0x40C2BE2C`).

## Inside the patches

- `hw/arm/nikon-z63.c` is the board; every other device model is a header
  next to it: `nikon-z63-*.h` (MCU link, STM32, display, GFX, NAND, NOR,
  I2C, touch, storage, ...). The machine name and the shared device models
  keep the `z63`/`nikon-z63` names from the Z 6III tree.
- Z5II patch `0062` handles the boot-header ID byte, the extended TOP block,
  the two extra SD host bands at `0x17b00000`/`0x17b80000`, the SDIO first
  page and the four SD PHY configuration blocks.
- Patch `0063` adds the SNOR_USER Linux hand-off placement and the I2C bank 3
  touch routing. Patch `0064` patches the RTOS-loaded device tree before the
  CPU3 hand-off. Patch `0065` attaches the capture-sync stand-in to the real
  body MCU.
- Patch `0066` gives display unit 1 output 1 its own `DISP_1B` interrupt
  line and `+0x1280` command word. Patch `0067` adds the `liveview-ready`
  machine property and its one-shot UART-banner hook (five values; setting
  `0x208C` is left to the firmware's own zero initialisation).
- Patch `0068` adds `z5ii-tools/`, including `snor_user_sensor_version.py`
  for record 0x63 `+0x117014`.
- Patch `0069` adds the `snor-user-save` property and writes completed NOR
  erase/program ranges back to the SNOR_USER image file, so the firmware's
  settings journal and power-down RAM dump survive QEMU exit.
- Patch `0070` adds the minimal record 0x63 sensor-table tool and
  `z5ii_liveview.py`, accepts the Z5II power-down register-dump load PC
  `0x40c07cb4` alongside the Z 6III `0x40c07914` in `z63_ramdmp_load`, and
  adds `Z5II_UI_SAVE_DS=1` to trigger the firmware DS settings-save event.
- Patch `0071` adds the Z5II `ex2270` key map: direct GPIO keys and the 5x6
  active-low GPIO matrix (`PF2..PF6` row selects, `PF7..PF12` columns) are
  wired to the modelled STM32 pins when an `ex2270` image is selected, so the
  real body MCU scans them and emits family2 kind 1 key reports.
- Commit messages carry the firmware addresses behind each modelled
  behaviour. Anything asserted that hardware could contradict is marked
  `DECLARED` in the source.

| patch | subject |
| --- | --- |
| 0001-0061 | shared `nikon-z63` (Z 6III) machine, devices and tools |
| 0062 | Z5II: boot bring-up -- TOP block, dual SD hosts and SD PHY blocks |
| 0063 | Z5II: Linux hand-off from SNOR_USER; touch on I2C bank 3 |
| 0064 | Z5II: patch the RTOS-loaded device tree before CPU3 hand-off |
| 0065 | Z5II: capture-sync stand-in with the real body MCU |
| 0066 | Z5II: display unit 1 output 1 has its own interrupt and command word |
| 0067 | Z5II: declared liveview-ready state for the APPLV MENU path |
| 0068 | Z5II tools: UI driver, input provisioning and sensor version fix |
| 0069 | Z5II: write SNOR_USER settings journal changes back to the image file |
| 0070 | Z5II: live-view sensor tables, power-down dump PC and save tools |
| 0071 | Z5II: drive ex2270 MCU key matrix and direct GPIO buttons |

## Acknowledgements

This machine builds on several open-source projects and their contributors:

- **QEMU** (<https://gitlab.com/qemu-project/qemu>) and its contributors, for
  the emulator and the v10.2.4 release this patch series is based on.
- **WonderLantern** for **z63-qemu**
  (<https://github.com/WonderLantern/z63-qemu>), whose shared `nikon-z63`
  machine and device models form the base of patches 0001-0061, and for
  **z9-qemu** and **zr-qemu** (<https://github.com/WonderLantern/zr-qemu>),
  whose capture and recording models are carried in the shared tree.
- **LibRaw** (<https://github.com/LibRaw/LibRaw>), whose Nikon RAW format
  notes informed the inherited decoder model.
- The earlier Z5II reverse-engineering and bring-up notes that supplied the
  firmware address map and the starting versions of the Z5II tools.

Thanks to them for the compute.   

- **FlintyLemming** for DeepSeek compute support.
- **exusiai-arc** for GLM compute support.

## License

The patches and tools contributed to this repository are licensed under the
GNU General Public License, version 2 or (at your option) any later version
(GPL-2.0-or-later). The shared Z 6III base patches retain their original
authorship and notices. QEMU itself retains its upstream licensing; see
`COPYING` and the license notices in its source files. No camera firmware is
licensed or distributed here.
