# qemu-nikon-z5ii

[English](README.md) | [简体中文](README_ZH.md)

Patches for QEMU 10.2.4 that add `nikon-z63`, the EXPEED 7 machine from the
Z 6III project, brought up for a Nikon Z5II's own firmware. **The machine under
test is the Nikon Z5II**: the `nikon-z63` name and the shared device models are
inherited from the Z 6III project, but every behaviour, model and verification
described here targets the Z5II machine and its own firmware. The Z5II's RTOS
runs on three Cortex-A53 cores, Linux on the fourth, and the real ex2270 body
MCU firmware runs beside them on a modelled Cortex-M4. The camera boots to its
GUI, displays the shooting menus at 1280x960, accepts button presses through
its real MCU key path (`mcu-keys=`), and takes deterministic synthetic button
taps from `z5ii-tools/z5ii_qemu_ui.py`.

The repository contains no firmware and no data from a camera.

```
patches/     95 patches for QEMU v10.2.4 (git format-patch; apply with git am)
z5ii-tools/  the scripts this README uses, as the patches add them
SHA256SUMS   the firmware files the machine was brought up against
COPYING      GNU General Public License version 2
```

Patches 0001-0061 are the shared `nikon-z63` machine and its device models
from the Z 6III project. Patches 0062-0095 are the Z5II bring-up, display,
hand-off, live-view-state, tool, SNOR write-back, live-view/save, real-MCU
key, RTOS CPU3 handoff, power-off, SD handshake, playback YUV paint,
still-capture front-request, CH+ diagnostic burst-pacing, SD Slot 1 storage,
board/UI and synthetic-MCU transport fix, firmware-native CH+ re-arm, CAPTG
C5A stage-time, SNOR settings-store record, I2C eye-sensor/touch-reset and
D980 keepalive patches.
The commands below run from the
patched QEMU tree, which has the same `z5ii-tools/` directory. The Python
scripts also run from this repository's copy when `Z5II_FW` and
`Z5II_UI_QEMU` point at your firmware folder and QEMU binary.

## What works

- **Boot.** The Z5II RTOS starts on CPUs 0-2 and runs without unmodelled
  accesses. The real `ex2270` body MCU image runs on the fifth CPU.
- **Linux hand-off.** The RTOS copies the LI members (kernel, device tree,
  initramfs) out of the SNOR_USER window and releases CPU3 itself through the
  release controller (mailbox entry `0x40160000`, then the DRAM trampoline to
  `0xA07800000`). No `li-image=`/`cpu3-entry=` stand-in is needed. While CPU3
  waits on GPIO bank 4 bit 0 (`0x0d151404`), QEMU patches the RTOS-loaded
  device tree with the initramfs range, removes the UART's `console` property
  and moves CPU3's PPIs to Group 1 Non-secure, giving the firmware's own
  exception reporter and a BusyBox shell on UART0.
- **NAND provisioning.** `z5ii-tools/nand_provision.py` writes the LI NISI
  container into ANAND volume 0 with the firmware's own write routine
  `0x411590ec`, then lets the loader read it back.
- **Display.** Display unit 1 output 1 drives a 1280x960 scanout. The 2D GFX
  engine renders the menu canvas and layer 0 is composed through YYUV+A with
  alpha. `scanout-dump=` writes the frame as a PPM about once a second.
- **Menus and keys.** The firmware's own APPLV MENU path opens the PHOTO
  SHOOTING MENU from a MENU key on the normal boot; the old
  `liveview-ready` readiness shim is no longer required (and is off by
  default). The reachable tabs (photo shooting, video recording, custom
  settings, playback, setup and network) and their submenus render and
  respond. On the tested boot, `center` opens a submenu and `ok` toggles the
  Focus point checkbox in Playback display options and selects Slot 2 in the
  Dual-format recording PB slot list.
- **Playback YUV path.** Deep navigation into playback
  (`menu → down → down → ok → right → right → center → play`) reaches the
  GFX draw committed by `0x4604a001` into a YUV target. Patch `0077`
  implements that black-alpha paint path and the scanout changes without
  `gfx-skip-unmodelled` or a model refusal.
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
- **Touch routing and I2C bank 3 sensors.** The rear touch controller lives
  on I2C bank 0 address `0x55` (matching Z 6III), powered/reset by GPIO
  port 9 bit 15 (`0x8C`) or bit 13 (`0x8A`, the Z5II board-strap pin). I2C
  bank 3 addresses `0x48` (ambient temperature, patch `0081`) and `0x38`
  (`EyeSensorDeviceS` EVF eye proximity sensor, patch `0089`) are handled by
  separate minimal stand-ins instead of aliasing the touch model.
- **SNOR_USER write-back.** Erases and page programs issued through the
  serial-NOR controller are now written back to the `snor-user=` image
  file at the same offset (`snor-user-save=on`, the default). The
  firmware stores its settings journal and power-down RAM dump in
  SNOR_USER, so those writes no longer vanish when QEMU exits. Use a copy
  of the image for each run, as with `nand=`; set `snor-user-save=off` to
  keep the input read-only.
- **Real live-view capture pipeline.** With record 0x63's minimal parameter
  table (`snor_user_sensor_tables.py`) and the RTOS CPU3 hand-off path, the
  normal boot starts live-view on its own: once the Linux shell banner is on
  UART0 the Z5II firmware's own APPLV live-view/capture path has configured
  engines 151, 1518 and 1543 and the z9lab raw pipeline is producing real
  frames. A normal-boot run with the synthetic SNOR_USER reached 143–174
  frames with three outputs (`640x480` NV12, `1280x852` NV12, `1920x1080`
  NV16), reject count 0, with no GDB attached and no event injection.
  `z5ii-tools/z5ii_liveview.py` now checks this normal-boot path by default;
  `Z5II_LIVEVIEW_DRIVE=1` still allows the old deterministic GDB event
  sequence (`sub_4E11E74`, capture init and event1508 enable) as a fallback.
  The input is still the synthetic `NZ9RAW1` bars file, not a physical
  sensor.
- **Optional declared liveview-ready state.** Patch `0067`'s
  `-machine liveview-ready=on` shim is off by default after patch `0074`.
  It can still write the five APPLV readiness words once when the Linux shell
  banner reaches UART0, but the normal RTOS boot and APPLV MENU/live-view path
  no longer need it. Setting `0x208C` (storage `0xA03EB4D0C`) is already
  cleared to zero by the firmware's own settings initialisation on this boot,
  so the shim does not write it.
- **SD Slot 1 storage (`sd-card=`).** Patch `0080` attaches a raw
  power-of-two SD image (`-machine sd-card=<path>`) to Slot 1 (`F_SDH30` at
  `0x17820000`, active-low `EXS +0x000C` bit 0 card-detect,
  `Z63_SPI_EXS_UHS2_1_F_SDH30_ALL`) backed by QEMU `TYPE_SD_CARD` (`SDBus`)
  with SDHCI 3.0 command/PIO/SDMA/32-bit ADMA2 transfers (selected from Host
  Control 1 `+0x28` bits `4:3`) and NoC Group 12 DRAM tiling. Verified on Z5II
  `Ver.01.20.i0` via `z5ii-tools/verify_sd_slot1.py`: 1 GiB SDSC FAT32 mount
  (`[-E-]` → `[ 120]`, `DCIM/` + `NIKON/Z5_2/` created), 1 GiB and 4 GiB SDHC
  (`CCS=1`) card attach/in-camera format (`[ For ]` → MBR + FAT16B/FAT32
  `NIKON Z5_2`), machine `system_reset`, and full-size `6048x4032` JPEG +
  `NC_FLLST.DAT` write-back to Slot 1 with Silent Mode set and the known still
  job-event chain injected over the GDB stub (the verification script drives
  this; natural shutter-release completion is still unmodelled). When
  `sd-card=` is omitted, default behaviour is unchanged.
- **Normal power-off and persistence.** The real body-MCU `power=off` path now
  runs the complete shutdown state machine: the EXPEED saves settings and the
  power-down RAM dump (`sub_4E9CADC`, `Z63_RAMDMP`), signals `SysC_Sus`,
  completes the WaitShutdown phase workers, holds CPUs 1/2 in reset and runs
  the WorkSRAM power-down (`pc=0x82012f0`), which drops the power-hold line
  and shuts QEMU down (`Z63_POWER`; verified with `power-off=shutdown`,
  QEMU exit 0, and the SNOR_USER image hash changing). The Z5II power-down
  dump load PC `0x40c07cb4` is accepted alongside the Z 6III `0x40c07914`.
  Menu edits persist across restart through the SNOR_USER write-back; the old
  explicit DS save event remains available as `Z5II_UI_SAVE_DS=1`.

### What does not work yet

Open items, in priority order:

1. **Firmware-native CH+ continuous capture** — the active sequence still
   ends after three frames, but patches `0094`/`0095` let its cleanup front
   writes complete frames 4–5, so the synthetic baseline reaches five frames
   without keepalive (keepalive still works); it is not yet an open-ended
   held-shutter burst: with
   `primary-d980-native-burst-model=on` (patch `0083`),
   `event1508-front-slot-model=on` (patch `0084`) and the SNOR_USER image
   from `snor_user_record.py` (patch `0087`), the firmware's own CAPSEQ and
   CAPTG state machines run the first three shots and the D980 writer
   follows. The probe `z5ii-tools/chplus_probes/capmap125.py` (patch `0088`)
   runs that path with **no runtime state pokes**: the five release settings
   come from the SNOR record 0x10, the TPJ `p2c` word from
   `snor_user_param_fix.py`, and `0xA03D2965C` becomes 0x11 (17) by itself
   when the firmware's change-flag dispatcher
   `sub_4E3710C(0x40E93A14, 0x1000)` runs for the `0x4002216` entry (the
   probe only marks that change-list entry and its storage through GDB; it
   never writes `2965C`).
   The dispatch's bit-96 edge clears the ready bit `0xA03D2942C`; the probe
   re-asserts it by calling the firmware's own ready-event entry
   `sub_4E5FCE4(0x60)`. Pressing the shutter then reaches `B184=14`, the
   first frame, the second front mode 2→3 46 ms later, the CAPTG state 19
   handshake (C58, C59, C5A, C5B, C5C, C5E), the third frame and a return
   to standby. **Why it stopped at three (patch `0090`):** after frame 3
   the firmware finishes its own sequence — the CAPTG callback posts
   `0x4190102`, `sub_4DCF1D8` turns that into a `0x2000` post to CAPSEQ,
   CAPSEQ runs `12→13` and engine150c is stopped (`active` `0x7f1f`→0;
   some runs take the abort ending through `sub_4DD48C0(5)` and
   `0x80000000` instead, with the same three frames). About 5.6 s later (after CAPSEQ state 8) the firmware writes two more
   channel 0 front 2→3 pairs; on the synthetic image timing logs place the
   engine-stop path's clear of unit `0x4000` at about 38.68 s and these two
   pairs at about 38.86 s and 38.90 s (176–217 ms later), so the old
   `engine150c_active & 0x4000` gate dropped both. With the opt-in
   `primary-d980-keepalive-model=on` (patch `0090`, on top of native burst)
   those front writes already arm frames 4 and 5. Patch `0094` completes an
   accepted native-burst frame across a later engine stop; patch `0095`
   records a bounded 300 ms cleanup window after a native-burst engine stop
   clears unit `0x4000` and lets the D980 arm/source_ready/receive path treat
   it as active inside that window. With `0095` the synthetic baseline reaches
   five frames without keepalive (`SEQ=8`, `SUB=0xD`, `TG=5`); real SNOR +
   synthetic record 0x10 reaches 4–5 frames without keepalive, the full real
   SNOR effective-field image reaches 5 frames without keepalive, and
   keepalive still reaches 5 frames. Ruled out as the original cause:
   `PostReleaseBurst` (writing 10 to `0x1A07` still gives 3 active-sequence
   frames), the C5E handshake flag (injecting `0x4190301` after frame 3 gives
   no fourth frame), SD card presence, and the timer ring `0xA04786C60` (the
   image has no CPU-side reader of it). Still open: this is not an open-ended
   burst — the firmware itself still ends each sequence after three frames
   (`SEQ=8`, `SUB=0xD`, `TG=5`) rather than running a held-shutter burst on
   the 71/89 ms plan grid, and frames 4–5 are post-stop cleanup front writes
   rather than a restarted `engine150c` (observed `active` 0 or 6, never
   `0x7f1f`). Resource 0x44's other words live in SNOR bank 0x13 factory data,
   which the synthetic SNOR fills with the VR/IBIS-unit firmware container
   `vr2270_010000.bi` (`NikonBVR` records); the loader only copies raw bytes
   and has no decoder, so the synthetic image cannot recover the timing table
   from that file. Patch 0086's `+0x3C` value is declared, not recovered
   sensor timing. `primary-d980-burst-model` remains a QEMU-paced diagnostic.

2. **Natural single still release** — a key-only release reaches the first
   D980 frame and then stalls at `0x205F4 == 0x10000`; JPEG generation and SD
   write-back currently require injecting the still job events `0x4110004`,
   `0x4110008` and `0x40D000D` through GDB.
3. **Live View resume after a still capture** — not automatic yet.
4. **Z5II movie recording and video streaming** — the shared Z 6III video
   models still need Z5II adaptation and validation; video output is 0 frames
   with the models disabled.
5. **USB, real lens protocol and Wi-Fi/Bluetooth** — still incomplete; lens
   communication currently relies on the synthetic `lens=on` replies where
   used.
6. **Product meaning of setting `0x208C`, feature flags 77/78 and event 40** —
   internal mechanism is traced, but the user-facing feature name is unknown.
7. **Real sensor/calibration data** — live-view uses the synthetic `NZ9RAW1`
   bars, record 0x63 is a minimal declared table, and SNOR_USER is synthetic
   rather than recovered factory data.
8. **Dedicated UI/visual regression for recent fixes** — patch `0081` is
   compiled and passes the SD regression, but the portrait op-2 scanout and
   I2C/GPIO/APPLV fixes have not had a dedicated menu/screenshot comparison;
   patch `0082` is checked at the synthetic key-frame level, with a full
   synthetic-peer menu navigation capture still pending.

Detailed findings and limits:

- **Live-view parameter data is synthetic.** Normal boot now starts the
  firmware's own live-view path without GDB, but record 0x63's parameter
  table is still a minimal declared fill, not recovered calibration. The
  z9lab capture models consume synthetic `NZ9RAW1` bars; the physical sensor
  protocol and real calibration tables are not modeled or recovered.
- **Still capture writes to Slot 1 SD when attached (`sd-card=`), but natural
  shutter release, Live View resume, movie recording, USB, lens and
  Wi-Fi/Bluetooth are still incomplete.** With `sd-card=` attached, Silent
  Mode set, `primary-d980-source-bit0-model=on`, and the GDB-injected still
  job events `0x4110004`, `0x4110008` and `0x40D000D` (the chain used by
  `verify_sd_slot1.py`), still capture runs `engine150c` units `0x401e`, one
  D980 DMA frame, `engine15e2` encodes a valid full-size 6048x4032 JPEG (plus
  preview/thumbnail JPEGs), and the firmware writes
  `DCIM/xxxNZ5_2/DSC_nnnn.JPG` (Exif `"NIKON Z5_2"`, `"Ver.01.20"`) and
  `NC_FLLST.DAT` to the Slot 1 SD image via 32-bit ADMA2. Without `sd-card=`
  the same chain validates JPEG generation up to RAM (`A03FB91DC` stays 0,
  `A03FB91C0` remains `0x405f` without the `0x10000` bit, and Live View does
  not yet resume automatically after the shot); a key-only release still stops
  at release state `205F4==0x10000`. The `movie` key changes the scanout, but
  video stream models remain disabled with 0 frames; the shared Z 6III video
  models still need Z5II adaptation/validation. `mcu-keys=half`/`full` with
  `lens=on` still depends on the timing of the real MCU key/contact path, so
  capture experiments may need a retry or the injected events above.
- **A few key names have no Z5II switch.** The ex2270 firmware contains no
  FMPI2C1 base (`0x40006000`) and no `IoExpCyc` task, so it never issues the
  Z 6III expander reads at `0x22`/`0x23`; its key path is the GPIO matrix and
  direct pins modelled by patch `0071`. `ss-up`/`ss-down`/`ss-left`/
  `ss-right` and `illuminate` are accepted by `mcu-keys` but are no-ops
  because those switches are not present in this body's switch tables.
  Dials, mode dial, photo/video lever and power switch are exposed as
  `mcu-keys` controls (`dial-main`, `dial-sub`, `mode=`, `lever=`,
  `power=on|off`). `power=off` now completes the full shutdown and power-down.
- **SNOR_USER is synthetic.** The real factory parameter partition has not
  been read from a body. `snor_user_build.py` builds the bring-up image from
  the firmware components; `snor_user_param_fix.py` applies five declared
  synthetic unblocks (zero the object-34 loop counts, set `tpj` resource31
  `+0x120` from `0xffffffff` to 1 for the CAPSEQ timeout path, zero the
  0x100-byte `vr` payload block at 0x46300100 that otherwise suppresses
  normal-boot live-view, write 7100 at `vr` resource 0x44 `+0x3C`
  (0x4630043C) as the CAPTG C5A stage time, and clear `tpj` resource31
  `+0x2C` (0x462EBC2C) from the 0x10101010 fill to 0); `snor_user_sensor_version.py` sets the Z5II sensor
  version field at record 0x63 `+0x117014` to `11 00`;
  `snor_user_sensor_tables.py` writes the minimal record 0x63
  selector/parameter table; and `snor_user_record.py` writes the SNOR
  setting-store records 0x10 (both banks, block 2..7 and block 10 declared
  fields) and 0x57 so the firmware's own settings loader accepts the image
  (record 0x10 is the settings block store; `sub_4EA10CC` rejects it unless
  record 0x57 is valid as well). These are diagnostic inputs, not recovered
  calibration or per-unit data.
- **The CH+ continuous-release timer consumer is still a diagnostic model, not
  a firmware-native chain.** The firmware-native CH+ path runs three frames
  by itself, and five with the `0090` keepalive model (open item 1), but
  frames 4–5 there come from the firmware's post-sequence front writes about
  5.6 s after frame 3, not from this timer. The release-timer pacing below is
  still QEMU-side. On the tested CH+ path the firmware keeps `engine150c` at mask
  `0x7f1f` and writes the release plan at `0xA03D20610` (CH+ 12-bit 71 ms,
  14-bit 89 ms). Release event `0x40D000C` state 2 reaches `sub_4EF72A8`
  through `sub_4E4F7FC`, `sub_4E03914/39E8` and `sub_4E016E0`, scheduling
  27000 us / 45000 us timers after a common 44 ms offset (the 18 ms
  difference matches 71 vs 89 ms). Patch `0079` adds an opt-in
  `primary-d980-burst-model` diagnostic that paces D980 requests/completions
  on exact virtual `due_ns` grids (71 ms: 31 frames; 89 ms: 34 frames), but
  the firmware's own release timer consumer does not yet emit the next D980
  request: the release evaluator stalls with `0xA03D205F4 == 0x10000`,
  release state and flags at `0xA03D29640/2964C/29694/29698` and status bits
  0/67 remain blocked. The timer Ring `0xA04786C60` is not the missing
  consumer: it is plain DRAM with no MMIO/IRQ behind it, and the image
  never reads it back after init (dynamic watch over boot, key press and the
  three frames: 2621 accesses, all stores — the init in `sub_4F296B4` and the
  `sub_4F2ADE0` counters at `0xA04786C80/C84`; static scan: only the wrapper
  functions `sub_4F297B0/4F29710/4F29614/4F29760` reference it, three of
  which have no callers). Injecting the release-timer event `0x40D000C`
  state 2 (`sub_4E3129C` with a fresh timestamp) after the third frame does
  not produce a fourth frame either (`capmap146`: `RESULT frames 3`). This
  remains a QEMU-side diagnostic pacing model, not a firmware-native release
  chain.
- **Firmware-native CH+ second frame (patch `0083`).** Traced with hardware
  watchpoints on the CAPSEQ state (`0xA03D158EC`; sub-states 10–19 land at
  `0xA03D158F0`) and the CAPTG state (`0xA03D148B4`): the first shot runs
  CAPSEQ `17→18→19→1→2→3→4→5` and CAPTG `13→14→15→17→18→19`, with
  `engSTOP → START 0x4006` in CAPSEQ 2 and the D980 front mode 2→3 in CAPSEQ
  3, written twice 46 ms apart around the first DMA. The firmware then waits
  in CAPTG 19 for the flag C5E (`0xA03D14C5E`, set by event `0x4190301`). With
  C5E injected it runs CAPTG `19→20→21→22`, CAPSEQ `5→6→7→8→10` and writes a
  third 2→3 without restarting unit `0x4000`, which the single-frame model
  dropped (one arm per input epoch). Patch `0083` makes every channel 0 2→3
  with unit `0x4000` active re-arm the writer: 3 D980 frames on this CH+
  path (2 before any injection), 1 with the model off. Taking a trigger as
  the previous slot's acknowledgement is internal model bookkeeping: the
  firmware enables +0x20c as `0xe0240048` (occasionally `0xe0240068`), whose
  bits are 3, 5/6, 18, 21 and 29–31, so group1 bit 26 is masked from both the
  IRQ and the +0x210 readback and the image never W1Cs it. The probes that
  produced these numbers are in `z5ii-tools/chplus_probes/` as run on the
  build host.
- **CH+ frames 4 and 5 after the engine stop (patch `0090`).** The three-frame
  stop is the firmware ending its own sequence, not a frame limit in the D980
  model. With the opt-in `primary-d980-keepalive-model=on` (requires
  `primary-d980-single-frame-model`; combine with
  `primary-d980-native-burst-model=on`), once `primary_d980_frames > 0` the
  `engine150c_active & 0x4000` checks in `primary_d980_receive`,
  `primary_d980_single_tick` and `primary_d980_single_mode` are relaxed and an
  armed single counts as source-ready, so front 2→3 writes issued while
  `engine150c` is stopped still arm and complete D980 frames. Off by default;
  before the first frame nothing changes. Probes `capmap149.py` and
  `capmap150.py` are in `z5ii-tools/chplus_probes/` (`capmap150.py` gave
  `RESULT frames 5 2965C 17 20ED4 1 2942C 0`, 5 DMAs in the D980 log with
  `frames=4`/`frames=5` at `primary=0`, 0 `exception` lines in serial).
- **CAPTG handshake stage chain (patch `0084`).** The firmware's event1508
  worker is a single object (`0xA0280D8C8`, also reached through the pointer
  slot `0xA030548F8`) whose state is the `0x15080000` register file. For the
  CAPTG 19 handshake it enables slot 9 (bit `0x200`) in `0x15080044`, writes
  mode 3 to channel 11 (`0x150800b8`) and waits for pending bit 9 in
  `0x15080048`; the runner (`sub_4AE1900`, dispatch code 254) W1Cs each
  pending bit and calls the slot callback, here `sub_4DF203C`, which sends
  event `0x4190301` and raises C5E. The model only raised pending bits 0/1
  from the timing ticks. The other handshake flags come from a stage-timer
  chain: SIG bit `0x40` → C59, `0x200` → C5A, `0x400` → C5B, `0x2000` → C5C,
  each posted by a notifier (`sub_4DED4B4`, `sub_4DED50C`, `sub_4DED58C`,
  `sub_4DED674`, gated on `[0xA03D14F30] == 7`) that the scheduler
  `sub_4DE9008` arms on the `0x0E001000` multi-IO timer block through
  `sub_4DEA740`/`sub_4DEDCD8`. The C5A timer's length is
  `sub_4DE8B10()` = `10 × resource(0x44)[+0x3C]` microseconds (with
  `[0xA03D14F58] == 0`; the neighbouring `sub_4DE8A9C` reads `+0x28` into
  the engine150c plan word `0xA03D150CC`). Resource 0x44 (`sub_4DF4394`)
  is SNOR bank 0x13 offset `+0x400` (`0x980400`), whose descriptor never
  gets its loaded flag (the RAM copy at `0xa1bf5fcbc` stays zero and is
  never written during boot or CH+), so the firmware reads the SNOR bytes
  in place. The synthetic SNOR places the VR/IBIS-unit firmware container
  `vr2270_010000.bi` there: 3201 `0x106`-byte records (6-byte header plus
  `0x100` payload, `NikonBVR` in the first record; stripped payload
  `0xC8000` already exceeds bank 0x13's `0x9FFFC` body), so the bytes at
  `+0x400` are a `f9`-tagged firmware stream, not a timing table, and the
  timer was armed for `0xba229ae8` microseconds. The resource loader family
  (`0x40d70d90` runtime = `sub_4C26E08`) only copies raw bytes or uses the
  DMA copy helpers; it has no decompressor. The real field values are
  factory SNOR data absent from the firmware package. Patching `+0x28..+0x30` in the image crashed the body MCU at
  boot, so patch `0086` only writes `+0x3C = 7100` (71 ms): the timer is
  then armed for 71000 us, C5A is raised, SIG `0x400`/`0x2000` follow (C5B,
  C5C), and with `0083` and `0084` on the run reaches 3 D980 frames with no
  event injection (CAPTG `19→22`, CAPSEQ `5→6→7→8→10→11→12→13`, back to
  standby within about 10 s). C59's timer (500 us) and the ticks work. With a
  real factory SNOR dump (not included), the 0x46300000 partition holds plain
  `CAPC` timing tables instead of the VR-unit container; in a synthetic-base
  image with real resource 0x44 and resource 0x1f bodies, CH+ reaches 3 native
  / 5 keepalive D980 frames (SEQ=8, SUB=d, TG=5). Patch
  `0091` aligns the slot-9 completion with the firmware handshake state: the
  CAPTG `0x4000` handler takes nearly a timing period before it enters state
  19 (`0xA03D148B4`) and sets C58 (`0xA03D14C58`) through `sub_4DEA5A4` and
  `sub_4DDD250`; a completion before C58 exists lets the slot callback's
  `0x4190301` run before the handshake state is ready and the chain stops
  after two frames (SEQ=5, SUB=0x13). Patch `0091` holds the completion while
  C58 is still clear (C58 is raised right after CAPTG enters state 19),
  polling every millisecond (bounded at 5000 polls). Patch `0093` keeps the
  channel-0 frame boundary alive while that hold waits for C58.
- **RawAdBits and release-settings diagnostics.** `RawAdBits` is DSID 0x0508
  at `0xA03E9D010` (1 = 14-bit, 0 = 12-bit); the release interval table is
  at `0xA02B7CC90` (CH+ 12-bit column offset +8, 14-bit +12). In the current
  synthetic path RawAdBits does not propagate to interval selector
  `0xA03D29688` (the 89 ms validation forces that bit). Real power-off
  persists the whole settings block directly to SNOR (`0x480c88`), and
  neither `0xA0294F278` nor `0xA02962684` suppresses the write; these are
  diagnostic findings, not a new patch.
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
  drives the generic subscription/notification registry: `sub_4E5FB04` /
  `sub_4E5FCE4` enable/disable entries 77 and 78 (`0x4D`/`0x4E`) in the list
  at `0xA03D29398`, notifying callbacks with IDs `0x04080001..0x04080004`,
  while `sub_4E5F470` / `sub_4E5F2D0` maintain event 40 across the three
  lists at `0xA03D29328/0xA03D29340/0xA03D29358` and notify
  `0x04080006`/`0x04080007` when the combined state changes. UI/menu
  predicates (`sub_42449A0`, `sub_44F47F4`, `sub_456588C`) query it as an
  internal gate. It also selects which switch-mapping table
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
- **Menu edits save on real power-off or via the explicit DS event.** A menu
  change alone still waits for the firmware's save trigger; either turn the
  body MCU power switch off (`mcu-keys=power=off`, now the full power-off path)
  or use `Z5II_UI_SAVE_DS=1` (DS task event flag `0x1000`) to trigger
  `sub_4E9CADC(0)` without shutting the machine down.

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

Tag `v10.2.4` is upstream commit `3e0bcba1ca7d`. The 86-patch series builds
with the commands above.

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
  # snor_user_tmp.bin sha256: 4ed9e05fc577d5b231f90c237f400812cbf14d572a905bdaf9967fb8ffd2158d
  python3 z5ii-tools/snor_user_sensor_version.py snor_user_tmp.bin snor_user_ver.bin
  # snor_user_ver.bin sha256: c2bb60bd282f6e4e0fd0ef5024913ee79682f77b027460f3b5c3e32fc65f4050
  python3 z5ii-tools/snor_user_sensor_tables.py snor_user_ver.bin snor_user.bin
  # snor_user.bin     sha256: a3a60f1bb193b229445f872b577bd80c1ad541b01867f233a28ac15c39773af4
  python3 z5ii-tools/snor_user_record.py snor_user.bin snor_user_rec.bin
  # snor_user_rec.bin sha256: f1c3f5107ce51af365b9cd28127d0774c1852bc0fe2d9c1b62e267b6ec93117e
  ```

  The builder lays out the ENDM subpartition sentinels, `_tpj01_0210.bin` at
  0x462e0000, `vr` at 0x46300000, the kernel at 0x46400000, the selected
  device tree at 0x469e0000 and the initramfs at 0x46a00000. The parameter
  fix now applies five declared synthetic unblocks: it zeroes 12 bytes at
  `0x462edb2c..0x462edb37` (without it the RTOS's config builder treats
  `0xffffffff` as a loop count and wipes DRAM); sets `tpj` resource31
  `+0x120` at `0x462ebd20` from `0xffffffff` to 1 (otherwise the CAPSEQ
  timeout completion never arrives and normal shutdown stalls); and zeroes
  the 0x100-byte `vr` payload block at `0x46300100..0x463001ff` (with those
  opaque bytes present the RTOS boots but normal-boot live-view produces 0
  frames); writes 7100 at `0x4630043c` (`vr` resource 0x44 `+0x3C`), the
  CAPTG C5A stage time in 10 us units, without which the firmware's CH+
  handshake never closes; and clears `tpj` resource31 `+0x2C` at
  `0x462ebc2c` from 0x10101010 to 0 (the CH+ plan word the CAPSEQ path
  reads through `*(0xA03D159A8)`, without which CAPSEQ never settles on
  states 5/19). The sensor version fix writes `11 00` at record 0x63 `+0x117014`,
  matching the Z5II check at runtime `0x41146D70` (the Z 6III `+0x117ab4`
  field is not read by this firmware) and clearing the capture-path error
  dialog. `snor_user_sensor_tables.py` fills the minimal record 0x63
  live-view table (selector bytes at `+0x10EAB0` all point at entry 1 at
  `+0x10EAD0`, with size 1024 and mode 0); the live-view config reader at
  runtime `0x41147D88` faults when that selector is zero.
  `snor_user_record.py` writes the SNOR setting store records 0x10 (banks
  at 0x45e00000 and 0x461e0000, 154 blocks, block 2..7 blocks carry the
  release settings and block 10 the `DSC\0` group) and 0x57 (0x46c20000,
  0x317f0 bytes), both of which the firmware's loader validates in
  `sub_4EA10CC`; without record 0x57 the whole settings record is rejected
  and `A03D34710` stays 0. The declared fields set release_category=1,
  selftimer_flag=0, continuous_submode=2 (all six block-2 copies), RawAdBits=0
  and SilentPhotography=1. A real per-unit
  SNOR_USER dump from a camera would replace the synthetic image.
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
  -machine "nikon-z63,loader=$FW/LOADER,mcu-image=$FW/ex2270_010000.bi,snor-user=$FW/snor_user.bin,nand=$FW/run-nand.img,mcu-wires=B14=a3:2+E3=a3:3+D12=a4:3+G6=a4:7+F4=a3:12+D7=a3:7,scanout-dump=frame.ppm" \
  -cpu cortex-a53 -smp 4,maxcpus=5 -bios "$FW/eg2270_0120i0.bi" \
  -serial file:serial.log -display none
```

- `-smp 4,maxcpus=5` is required with `mcu-image=`, because the M4 is the
  fifth CPU.
- No `li-image=`/`cpu3-entry=` is needed on the Z5II: the RTOS releases CPU3
  itself and the machine applies the boot-ROM dtb/PPI fixup while CPU3 waits
  on GPIO bank 4 bit 0. The old stand-in remains available for older boots.
- The serial log carries the RTOS exception reporter and the Linux boot log,
  ending at the BusyBox shell banner. Normal boot reaches the APPLV menu and
  live-view path on its own; the optional `liveview-ready=on` shim is off by
  default (patch `0074`).
- `scanout-dump=` writes the screen as a PPM about once a second.
- `power-off=shutdown` is the default: `mcu-keys=power=off` runs the full
  firmware save/RAMDMP/WaitShutdown path and drops the power-hold line, after
  which QEMU exits. Use `,power-off=continue` to keep the VM alive for
  inspection.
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

`z5ii-tools/z5ii_liveview.py` boots the real RTOS CPU3 hand-off path and
asserts that the z9lab raw pipeline produced frames on a normal boot, with no
GDB attached:

```sh
cp snor_user.bin lv_snor.bin
cp nand.img lv_nand.img
Z5II_FW="$FW" Z5II_LIVEVIEW_SNOR=lv_snor.bin Z5II_LIVEVIEW_NAND=lv_nand.img \
    python3 z5ii-tools/z5ii_liveview.py
```

A successful normal-boot run prints `frames=...` (verified with the synthetic
`snor_user.bin` above: 115 frames, `rejects=0`, 28 batches) and three output
planes (`640x480` NV12, `1280x852` NV12, `1920x1080` NV16). If `bars.raw` is
absent the tool writes a synthetic `NZ9RAW1` test pattern; `snor-user-save=off`
keeps the SNOR image unchanged. Set `Z5II_LIVEVIEW_DRIVE=1` to optionally run
the older deterministic GDB event sequence (`sub_4E11E74` event bits,
`sub_4EC731C` capture init and the event1508 driver enable at `0x40C2BE2C`);
that sequence now uses QMP `stop`/`cont` plus GDB register writes instead of
the unreliable idle-breakpoint race.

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
- Patch `0072` lets the RTOS release CPU3 through its own mailbox/trampoline
  path: while CPU3 waits on GPIO bank 4 bit 0, the machine patches the
  RTOS-loaded dtb and moves CPU3's PPIs to Non-secure, completing the normal
  Linux hand-off, loader task and full `power=off` shutdown/power-down path.
- Patch `0073` updates `z5ii_liveview.py` to check the normal-boot live-view
  path (with optional QMP-stop/GDB drive) and adds the `tpj` CAPSEQ and `vr`
  payload unblocks to `snor_user_param_fix.py`.
- Patch `0074` turns the declared `liveview-ready` shim off by default now
  that normal boot reaches the APPLV menu/live-view path without it.
- Patch `0075` moves `z5ii_qemu_ui.py` onto the RTOS CPU3 hand-off path with
  `liveview-ready=off` and `power-off=continue`.
- Patch `0076` models the SDIO vendor status handshake at `+0xb4` (returns
  `0x11` in the low six bits after `+0x58` bit 0 is raised) and keeps the
  active-low second-slot card-detect pin high when no card is inserted.
- Patch `0077` implements the black-alpha paint path into YUV targets for the
  playback GFX commit `0x4604a001` (formats `0x71`/`0x72`), delegating zero
  source alpha to the measured zero-paint path.
- Patch `0078` adds `primary-d980-source-bit0-model` for the Z5II front
  mode2→3 still-capture sequence that never writes source bitmap `0x200`,
  enables it in `z5ii_liveview.py`, and adds CPU/PC to the 150c control trace.
- Patch `0079` drives the ex2270 photo/video lever through matrix row 3
  column 0 (key id `0x2e`), accepts the Z5II 120 video job's alternate
  internal plane base `0xe000e100` for 1920x1080, and adds the opt-in
  `primary-d980-burst-model` CH+ diagnostic pacing model. The model reads the
  firmware release-plan fields `0xA03D20628/0xA03D2062C` and produces 31/34
  frames at exact 71/89 ms virtual `due_ns` grids; the firmware-native
  `engine150c 0x7f1f` chain remains unresolved (the timer ring
  `0xA04786C60` is not a hardware queue — see the diagnostics above).
- Patch `0080` adds `-machine sd-card=<path>` for SD Slot 1 (`F_SDH30` at
  `0x17820000`, `EXS +0x000C` bit 0 active-low CD, NoC Group 12 DRAM tiling)
  backed by QEMU `TYPE_SD_CARD` (`SDBus`) with SDHCI 3.0 PIO/SDMA/32-bit
  ADMA2 transfers, Z5II `ACMD51` empty-FIFO tolerance (`0x4029bf0c..0x4029bf38`),
  and SD-spec big-endian `ACMD22` (`0x4029becc`). Contributed by
  [@skyworldp](https://github.com/skyworldp).
- Patch `0081` fixes the Z5II portrait op-2 scanout mapping (960x1280 to
  1280x960 with unit-step 2048/-2048), splits I2C bank 3 address `0x48` into
  a minimal two-register 12-bit ambient-temperature stand-in instead of
  aliasing the touch controller at `0x38`, composes
  `z63_gpio_board_inputs()` on the synthetic MCU-peer GPIO read path so board
  inputs such as Slot 2 card-detect stay preserved, and writes the single-byte
  APPLV flag at `0x0A034363E2` as one byte. Contributed by
  [@ye602a](https://github.com/ye602a).
- Patch `0082` improves the synthetic MCU peer's key transport: handshake
  pacing moves from 50 us to 5 ms, the RX edge is retried up to eight times
  at 50 ms intervals only when the guest EXTI is armed without serial clocks,
  `center`/`i` key codes are added, and key reports use route 2 with
  `key[15] = 6` to match `z5ii_qemu_ui.py`. Contributed by
  [@ye602a](https://github.com/ye602a).
- Patch `0083` adds the opt-in `primary-d980-native-burst-model`: with
  `primary-d980-single-frame-model` on, each event1508 channel 0 front mode
  2→3 while engine150c unit `0x4000` is active and no request is armed clears
  `primary_d980_pending` and arms a new frame, counted as `native_rearms` in
  `primary-d980-state`. It is off by default, so the single-frame behaviour of
  patches `0078`/`0079` is unchanged.
- Patch `0084` adds the opt-in `event1508-front-slot-model`: a mode-3 write to
  an event1508 front channel completes one timing period later by raising the
  slot's pending bit in `0x15080048` (`Z9_1508_FRONT_SLOT arm/complete`,
  counted in `event1508-channel-state`). `event1508-front-slot-channels`
  defaults to `11` (slot 9, the CAPTG C5E handshake); the other slots that the
  firmware arms during boot stay excluded because completing them there
  derails the boot. Requires `event1508-channel-model`.
- Patch `0085` lets `z5ii_liveview.py` append extra `z9-capture-props` items
  from `Z5II_LIVEVIEW_PROPS` (`;`-separated), so the opt-in models of `0083`
  and `0084` can be enabled without editing the script.
- Patch `0086` extends `snor_user_param_fix.py` with a fourth declared
  unblock: `vr` resource 0x44 `+0x3C` (SNOR `0x98043c`) becomes 7100, the
  CAPTG C5A stage time. The resulting `snor_user.bin` differs from the
  previous one in those 4 bytes.
- Patch `0089` splits I2C bank 3 address `0x38` (`EyeSensorDeviceS`, EVF eye
  proximity sensor) off `i2c_to_touch[]` into a minimal `DECLARED`
  register-file stand-in so touch routing stays strictly on bank 0 `0x55`,
  and watches both GPIO port 9 bit 15 (`0x8C`) and bit 13 (`0x8A`, the
  Z5II board-strap touch reset pin verified on hardware) in
  `z63_gpio_write()`. Contributed by [@ye602a](https://github.com/ye602a).
- Patch `0090` adds the opt-in `primary-d980-keepalive-model` (default off)
  described under diagnostics above, plus probes `capmap144.py` (ring
  read/write watch), `capmap146.py` (timer event injection after frame 3),
  `capmap149.py` and `capmap150.py` in `z5ii-tools/chplus_probes/`.
- Patch `0091` extends the opt-in `event1508-front-slot-model` (`0084`): the
  one-shot completion is held while the guest C58 flag (`0xA03D14C58`) is
  still clear (C58 is raised right after CAPTG enters state 19), polling
  every millisecond (bounded at 5000 polls, `Z9_1508_FRONT_SLOT hold` logged
  on the first and every 100th poll). This removes the slot-9 completion vs
  firmware setup race that stopped CH+ at two frames (SEQ=5, SUB=0x13) in
  about one run in ten. Adds the repeated zero-poke regression probe
  `capmap151.py` in `z5ii-tools/chplus_probes/`.
- Patch `0092` generalizes the rotated FIFO B op 2 layer commit in
  `nikon-z63-gfx.h`: with `vstep > 0`, `hstep < 0` and
  `p[7] == (tw - 1) * (-hstep)` it resamples the rotated layer instead of
  stopping on an unknown step direction. This is the scaled rotated commit
  (`480x720 -> 1024x682`, `vstep=1441`, `hstep=-1440`) that a real factory
  SNOR dump makes the firmware issue at boot; the original unit-step
  `960x1280 -> 1280x960` portrait case still matches.
- Patch `0093` closes a deadlock left by `0091` when the D980 finite input
  owns channel 0: `event_timing_expire` stops raising the channel-0 pending
  bit during capture, and if the last D980 frame boundary lands just before
  CAPTG enters state 0x13, the channel-0 callback's event `0x2010005` never
  runs again, so C58 stays clear and the slot-9 hold times out at two frames
  (SEQ=5, SUB=0x13). While the hold is active in CAPTG state 0x13, `0093`
  raises the channel-0 pending bit every 33 ms if it is clear (still bounded
  by the 5000-poll limit; `Z9_1508_FRONT_SLOT nudge`). With a full real
  bank12 + real resource 0x44 image 5/5 runs reach 5 frames; full real SNOR
  + synthetic record 0x10 2/2 reach 4 frames; synthetic `capmap151` and
  synthetic + real-resource regressions still reach 5 frames with no nudge.
- Patch `0094` completes an accepted native-burst D980 input across an engine
  stop. With `primary-d980-native-burst-model` and keepalive off, a front
  mode 2->3 accepted while unit 0x4000 is active arms the 33 ms input, but
  `primary_d980_single_tick` used to cancel it if engine 150c stopped before
  the tick, making frame 4 a 33 ms race (real SNOR + synthetic record 0x10
  completed frame 4 in only two of four runs). After the first native frame,
  an armed input is no longer cancelled by the later engine stop; reset still
  cancels, and the synthetic baseline whose front 2->3 arrives after engine
  stop still stays at 3 frames.
- Patch `0095` keeps the native-burst cleanup window open across engine stop.
  Timing logs show the synthetic image stops unit 0x4000 at about 38.68 s
  while firmware cleanup writes two channel-0 front 2->3 pairs at about
  38.86 s and 38.90 s (176–217 ms later); the old active gate dropped both.
  After a native-burst engine stop clears 0x4000, `0095` records a bounded
  300 ms cleanup window and lets the D980 arm/source_ready/receive path treat
  it as active in that window. With `0095` the synthetic baseline reaches
  5 frames with keepalive off (`SEQ=8`, `SUB=0xD`, `TG=5`); real SNOR +
  synthetic record 0x10 reaches 4–5 frames with keepalive off, the full
  real SNOR effective-field image reaches 5 frames with keepalive off, and
  keepalive still reaches 5 frames.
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
| 0072 | Z5II: boot CPU3 through the RTOS hand-off and complete normal power-off |
| 0073 | Z5II: normal-boot live-view check and TPJ/VR SNOR unblocks |
| 0074 | Z5II: disable the declared liveview-ready shim by default |
| 0075 | Z5II: run the UI tool on the RTOS CPU3 hand-off path |
| 0076 | Z5II: complete SD host ready status and empty-second-slot detect |
| 0077 | Z5II: paint black-alpha playback paths into YUV targets |
| 0078 | Z5II: arm the still capture frame on front mode 2 to 3 |
| 0079 | Z5II: photo/video lever, 1080p video plane and D980 burst model |
| 0080 | Z5II: Slot 1 SDHCI 3.0 / ADMA2 / SDBus card backend (`-machine sd-card=`) |
| 0081 | Z5II: fix portrait op-2 scanout, I2C temp sensor, GPIO board inputs, and 1-byte APPLV flag |
| 0082 | Z5II: improve synthetic MCU key transport pacing, key codes, and RX edge retry |
| 0083 | Z5II: re-arm the D980 writer on each firmware front mode 2 to 3 (opt-in) |
| 0084 | Z5II: complete an event1508 front-slot one-shot for the CAPTG handshake |
| 0085 | Z5II tools: append extra z9-capture-props with Z5II_LIVEVIEW_PROPS |
| 0086 | Z5II tools: declare the vr resource 0x44 stage time for the CAPTG C5A flag |
| 0087 | Z5II tools: SNOR setting-store record writer, TPJ p2c unblock, declarative settings |
| 0088 | Z5II tools: zero-poke CH+ regression probe (capmap125) and open item correction |
| 0089 | Z5II: split I2C bank 3 0x38 eye sensor and accept 0x8A touch reset |
| 0090 | Z5II: keep the native D980 burst armed after the engine stops (opt-in) |
| 0091 | Z5II: hold the event1508 front-slot completion until the CAPTG handshake state |
| 0092 | Z5II: support scaled rotated GFX op2 layer commits |
| 0093 | Z5II: keep the channel0 frame boundary alive while slot 9 waits for C58 |
| 0094 | Z5II: complete an accepted native-burst D980 frame across engine stop |
| 0095 | Z5II: keep the native-burst cleanup window open across engine stop |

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
