#!/usr/bin/env python3
"""Verify the Z5II Slot 1 SDHCI / ADMA2 / SDBus implementation.

Four independent scenarios:

1. Default boot without sd-card=, with real Live View frames.
2. 1 GiB SDSC FAT32 mount, ADMA2 reads and Silent Mode still capture.
3. system_reset with an attached 1 GiB SDSC FAT32 card.
4. Fresh sparse 4 GiB SDHC blank-card enumeration and DMA.

Environment:
    Z5II_FW
    Z5II_UI_QEMU
    Z5II_LIVEVIEW_SNOR
    Z5II_LIVEVIEW_NAND
    Z5II_LIVEVIEW_RAW

Test 2 drives the firmware's Silent setting and known still job-event chain
(0x4110004, 0x4110008, 0x40D000D) over the QEMU GDB stub before pressing the
shutter, because the natural shutter-release completion chain is not yet fully
modelled.  The base SNOR is sufficient; --capture-snor can still provide a
separate image for Test 2.

Requires Python 3.10+, Pillow, mformat, mdir, mcopy and gdb-multiarch.
All acceptance checks remain active under python -O.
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

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, NoReturn

try:
    from PIL import Image, ImageFile
except ImportError as exc:
    raise SystemExit(
        "[FAIL] Pillow is required for complete JPEG and EXIF verification"
    ) from exc


HERE = Path(__file__).resolve().parent
QEMU_TREE = HERE.parent

GIB = 1024**3
SECTOR_SIZE = 512
PARTITION_START = 8192
PARTITION_OFFSET = PARTITION_START * SECTOR_SIZE

BOOT_TIMEOUT = 90.0
RESET_TIMEOUT = 120.0
CAPTURE_TIMEOUT = 65.0
CAPTURE_SETTLE = 4.0
QMP_TIMEOUT = 10.0
SHUTDOWN_TIMEOUT = 15.0
POLL_INTERVAL = 0.25

ImageFile.LOAD_TRUNCATED_IMAGES = False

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


DMA_RE = re.compile(
    r"Z63_SD:\s+DMA\s+#(?P<number>\d+)\s+"
    r"CMD(?P<cmd>\d+)\s+"
    r"arg=0x[0-9a-fA-F]+\s+"
    r"(?P<direction>READ|WRITE)\s+"
    r"(?P<size>\d+)\s+B\s+"
    r"mode=(?P<mode>ADMA2|SDMA)\s+"
    r"\(hc1=0x(?P<hc1>[0-9a-fA-F]+)\b"
)

OCR_RE = re.compile(
    r"Z63_SD:\s+ACMD41 ready\s+"
    r"ocr=0x(?P<ocr>[0-9a-fA-F]{8})\s+CCS=(?P<ccs>[01])\b"
)

ATTACH_RE = re.compile(
    r"Z63_SD:\s+attached Slot 1 SD card image [^\n]*"
    r"\((?P<size>\d+) bytes\)"
)

RESET_RE = re.compile(
    r"Z63_SD:\s+storage reset\s+"
    r"\(cmds=(?P<commands>\d+)\s+"
    r"dmas=(?P<dmas>\d+)\s+"
    r"R=(?P<read>\d+)\s+W=(?P<write>\d+)\)"
)

CMD0_RE = re.compile(r"Z63_SD:\s+cmd #1\s+CMD0\b")

SD_ERROR_RE = re.compile(
    r"\btimeout\b"
    r"|\bR1\s+error\b"
    r"|\bAuto\s+CMD"
    r"|incomplete/error"
    r"|\bincomplete\b"
    r"|\bunmapped\b"
    r"|\bADMA2?\s+error\b"
    r"|\bSDMA\s+error\b"
    r"|\bDMA\s+error\b"
    r"|\bdata\s+error\b"
    r"|\bcommand\s+error\b"
    r"|\bexceeds\s+bound\b"
    r"|\bunsupported\b"
    r"|\binvalid\b"
    r"|\bfailed\b"
    r"|\bfailure\b"
    r"|\bmismatch\b"
    r"|\berror\b",
    re.IGNORECASE,
)

STOP_RE = re.compile(
    r"Z63_STOP|\bUNMODELLED\b|unmodeled\s+(?:read|write)\b.*--\s*stopping"
)


def fail(message: str) -> NoReturn:
    raise RuntimeError(message)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)


def read_log(path: Path, offset: int = 0) -> str:
    if not path.exists():
        return ""

    with path.open("rb") as stream:
        stream.seek(offset)
        return stream.read().decode("utf-8", errors="replace")


def log_tail(path: Path, limit: int = 3500) -> str:
    if not path.exists():
        return "(log unavailable)"

    size = path.stat().st_size

    with path.open("rb") as stream:
        stream.seek(max(0, size - limit))
        return stream.read().decode("utf-8", errors="replace")


def check_log(
    text: str,
    *,
    tag: str,
    allow_sd: bool = True,
) -> None:
    for line in text.splitlines():
        if STOP_RE.search(line):
            fail(f"[{tag}] Unexpected stop or unmodelled access\n{line}")

        if "Z63_SD:" not in line:
            continue

        if not allow_sd:
            fail(f"[{tag}] Unexpected SD activity without sd-card=\n{line}")

        payload = line.split("Z63_SD:", 1)[1].strip()

        if payload.startswith("attached Slot 1 SD card image "):
            continue

        if SD_ERROR_RE.search(payload):
            fail(f"[{tag}] SD controller error\n{line}")


def print_sd_evidence(text: str, limit: int = 30) -> None:
    lines = [line for line in text.splitlines() if "Z63_SD:" in line]

    if len(lines) <= limit:
        for line in lines:
            print("   ", line)
        return

    head = limit // 2
    tail = limit - head

    for line in lines[:head]:
        print("   ", line)

    print(f"    [{len(lines) - limit} additional SD log entries retained]")

    for line in lines[-tail:]:
        print("   ", line)


def find_main_bi(fw_dir: Path) -> Path:
    names = (
        "eg2270_0120i0.bi",
        "eg2270_012000.bi",
        "eg2270.bi",
        "eg2270_nor_slice.bin",
    )

    for name in names:
        candidate = fw_dir / name
        if candidate.is_file():
            return candidate

    matches = sorted(p for p in fw_dir.glob("eg2270*") if p.is_file())

    if matches:
        return matches[0]

    fail(f"No eg2270 firmware image found in {fw_dir}")


def require_tools() -> dict[str, str]:
    tools: dict[str, str] = {}

    for name in ("mformat", "mdir", "mcopy"):
        resolved = shutil.which(name)

        if resolved is None:
            fail(
                f"Required executable {name!r} is missing. "
                "Install mtools before running verification."
            )

        tools[name] = resolved

    return tools


def machine_value(value: Path) -> str:
    return str(value.resolve()).replace(",", ",,")


class QmpClient:
    def __init__(
        self,
        sock_path: Path,
        proc: subprocess.Popen,
        timeout: float = 20.0,
    ) -> None:
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._buf = b""
        self._next_id = 1
        self._closed = False
        self._quit_sent = False
        deadline = time.monotonic() + timeout

        try:
            while True:
                if proc.poll() is not None:
                    fail(
                        "QEMU exited before QMP initialization "
                        f"(rc={proc.returncode})"
                    )

                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    raise TimeoutError(
                        f"QMP socket {sock_path} did not become available"
                    )

                self.s.settimeout(min(1.0, remaining))

                try:
                    self.s.connect(str(sock_path))
                    break
                except (FileNotFoundError, ConnectionRefusedError):
                    time.sleep(min(0.1, remaining))

            greeting = self._recv(deadline)

            require(
                "QMP" in greeting,
                f"Invalid QMP greeting: {greeting!r}",
            )

            self.cmd(
                "qmp_capabilities",
                timeout=max(0.01, deadline - time.monotonic()),
            )
        except BaseException:
            self.s.close()
            self._closed = True
            raise

    def _recv(self, deadline: float) -> dict:
        while True:
            if b"\n" in self._buf:
                line, _, self._buf = self._buf.partition(b"\n")

                if not line.strip():
                    continue

                result = json.loads(line.decode("utf-8"))

                require(
                    isinstance(result, dict),
                    f"Invalid QMP message: {result!r}",
                )

                return result

            remaining = deadline - time.monotonic()

            if remaining <= 0:
                raise TimeoutError("Timed out waiting for a QMP response")

            self.s.settimeout(remaining)

            try:
                chunk = self.s.recv(65536)
            except socket.timeout as exc:
                raise TimeoutError(
                    "Timed out waiting for a QMP response"
                ) from exc

            if not chunk:
                raise EOFError("QMP connection closed")

            self._buf += chunk

    def cmd(
        self,
        execute: str,
        arguments: dict | None = None,
        *,
        timeout: float = QMP_TIMEOUT,
    ) -> dict:
        if self._closed:
            fail(f"Attempted QMP command {execute!r} on a closed connection")

        deadline = time.monotonic() + timeout
        request_id = self._next_id
        self._next_id += 1

        message: dict = {
            "execute": execute,
            "id": request_id,
        }

        if arguments is not None:
            message["arguments"] = arguments

        self.s.settimeout(timeout)
        self.s.sendall((json.dumps(message) + "\r\n").encode("utf-8"))

        while True:
            response = self._recv(deadline)

            if "event" in response:
                continue

            if response.get("id") != request_id:
                fail(
                    f"Unexpected QMP response ID for {execute}: "
                    f"{response!r}"
                )

            if "error" in response:
                fail(f"QMP {execute} failed: {response['error']!r}")

            require(
                "return" in response,
                f"Malformed QMP response to {execute}: {response!r}",
            )

            return response

    def frames(self, timeout: float = QMP_TIMEOUT) -> int:
        response = self.cmd(
            "qom-get",
            {
                "path": "/machine/z9lab",
                "property": "raw-pipeline-state",
            },
            timeout=timeout,
        )

        state = response["return"]

        if isinstance(state, str):
            try:
                state = json.loads(state)
            except json.JSONDecodeError as exc:
                fail(f"Invalid raw-pipeline-state JSON: {exc}")

        require(
            isinstance(state, dict),
            f"Unexpected raw-pipeline-state type: {type(state).__name__}",
        )

        frames = state.get("frames")

        require(
            type(frames) is int and frames >= 0,
            f"Invalid or missing raw-pipeline-state frames: {frames!r}",
        )

        return frames

    def set_keys(self, keys: str) -> None:
        self.cmd(
            "qom-set",
            {
                "path": "/machine",
                "property": "mcu-keys",
                "value": keys,
            },
        )

    def quit(self) -> None:
        if self._closed or self._quit_sent:
            return

        self._quit_sent = True
        self.cmd("quit", timeout=5.0)

    def close(self) -> None:
        if self._closed:
            return

        try:
            if not self._quit_sent:
                try:
                    self.quit()
                except (OSError, EOFError, RuntimeError, TimeoutError):
                    pass
        finally:
            self._closed = True
            self.s.close()


@dataclass
class RunningVm:
    tag: str
    proc: subprocess.Popen
    qmp: QmpClient
    log: Path
    serial: Path
    allow_sd: bool
    gdb_port: int = 0
    boot_frames: int = 0

    def check_running(self) -> None:
        if self.proc.poll() is not None:
            fail(
                f"[{self.tag}] QEMU exited unexpectedly "
                f"(rc={self.proc.returncode})\n{log_tail(self.log)}"
            )

    def checked_log(self, offset: int = 0) -> str:
        self.check_running()
        text = read_log(self.log, offset)
        check_log(text, tag=self.tag, allow_sd=self.allow_sd)
        return text

    def frames(self, timeout: float = QMP_TIMEOUT) -> int:
        self.check_running()
        return self.qmp.frames(timeout=timeout)

    def monitor(self, duration: float) -> None:
        deadline = time.monotonic() + duration

        while True:
            self.checked_log()
            remaining = deadline - time.monotonic()

            if remaining <= 0:
                return

            time.sleep(min(POLL_INTERVAL, remaining))


def stop_process(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return

    try:
        proc.terminate()
    except ProcessLookupError:
        pass

    try:
        proc.wait(timeout=5.0)
        return
    except subprocess.TimeoutExpired:
        pass

    try:
        proc.kill()
    except ProcessLookupError:
        pass

    proc.wait(timeout=10.0)


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def run_gdb_script(
    vm: RunningVm,
    gdb: Path,
    lines: list[str],
    *,
    timeout: float = 30.0,
) -> str:
    script = vm.log.parent / f"gdb_{vm.tag}.gdb"
    script.write_text(
        "\n".join(
            ["set pagination off", "set confirm off",
             f"target remote 127.0.0.1:{vm.gdb_port}"]
            + lines
            + ["detach", "quit"]
        )
        + "\n",
        encoding="utf-8",
    )
    try:
        result = subprocess.run(
            [str(gdb), "-batch", "-x", str(script)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"[{vm.tag}] GDB command timed out") from exc
    return result.stdout.decode(errors="replace")


def gdb_call_idle(
    vm: RunningVm,
    gdb: Path,
    func: int,
    regs: tuple[int, ...] = (),
) -> str:
    lines = ["hbreak *0x40189a9c", "continue"]
    for index, value in enumerate(regs):
        lines.append(f"set $x{index} = {value:#x}")
    lines += [
        "set $x30 = $pc",
        "delete 1",
        f"set $pc = {func:#x}",
    ]
    return run_gdb_script(vm, gdb, lines)


def gdb_set_setting(vm: RunningVm, gdb: Path, dsid: int, value: int) -> str:
    lines = [
        f"set {{unsigned int}}0xA03D20FB4 = {dsid:#x}",
        f"set {{unsigned int}}0xA03D20FB8 = {value:#x}",
        "hbreak *0x40189a94",
        "hbreak *0x40189a9c",
        "continue",
        "set $x0 = 0xA03D20FB4",
        "set $x1 = 0xA03D20FB8",
        "set $x2 = 1",
        "set $x30 = $pc",
        "delete 1 2",
        "set $pc = 0x410b18bc",
    ]
    return run_gdb_script(vm, gdb, lines)


def gdb_write_u32(vm: RunningVm, gdb: Path, addr: int, value: int) -> str:
    return run_gdb_script(
        vm, gdb, [f"set {{unsigned int}}0x{addr:x} = {value:#x}"]
    )


def gdb_inject_event(
    vm: RunningVm,
    gdb: Path,
    func: int,
    event: int,
    words: list[int],
) -> str:
    payload_addr = 0xA03D20FB4
    last = ""
    for _ in range(40):
        lines = [
            f"set {{unsigned int}}0x{payload_addr + i * 4:x} = {word & 0xffffffff:#x}"
            for i, word in enumerate(words)
        ]
        lines += [
            "python",
            "import gdb",
            "inf = gdb.selected_inferior()",
            "ths = inf.threads()",
            "pick = None",
            "old = 0",
            "pcs = []",
            "for t in ths:",
            "    try:",
            "        t.switch()",
            "        pc = int(gdb.parse_and_eval('$pc'))",
            "    except Exception:",
            "        pc = 0",
            "    pcs.append((t.num, pc))",
            "for t in ths:",
            "    if t.num == 2:",
            "        try:",
            "            t.switch()",
            "            pc = int(gdb.parse_and_eval('$pc'))",
            "        except Exception:",
            "            pc = 0",
            "        if pc == 0x40189a94:",
            "            pick = t; old = pc",
            "if pick is None:",
            "    for t in ths:",
            "        for n, p in pcs:",
            "            if n == t.num and p == 0x40189a94 and pick is None:",
            "                pick = t; old = p",
            "if pick is None:",
            "    print('NOPICK')",
            "else:",
            "    pick.switch()",
            f"    gdb.execute('set $x1 = 0x{payload_addr:x}')",
            f"    gdb.execute('set $x0 = 0x{event:x}')",
            "    gdb.execute('set $x30 = $pc')",
            f"    gdb.execute('set $pc = 0x{func:x}')",
            "    print('INJ thread', pick.num, 'oldpc', hex(old))",
            "end",
        ]
        try:
            last = run_gdb_script(vm, gdb, lines, timeout=25.0)
        except (OSError, TimeoutError, subprocess.SubprocessError) as exc:
            last = repr(exc)
        if "NOPICK" not in last and "Timeout" not in last and "Traceback" not in last:
            return last
        time.sleep(0.2)
    fail(f"[{vm.tag}] failed to inject event 0x{event:x}: {last[-400:]}")


@contextmanager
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
    boot_timeout: float = BOOT_TIMEOUT,
) -> Iterator[RunningVm]:
    require(boot_timeout > 0, "boot_timeout must be positive")

    work.mkdir(parents=True, exist_ok=True)

    local_nand = work / f"nand_{tag}.img"
    local_snor = work / f"snor_{tag}.bin"

    for source, destination in (
        (nand, local_nand),
        (snor, local_snor),
    ):
        require(
            source.resolve() != destination.resolve(),
            f"[{tag}] Refusing to overwrite source image {source}",
        )

        shutil.copyfile(source, destination)

        require(
            destination.stat().st_size == source.stat().st_size,
            f"[{tag}] Incomplete image copy: {destination}",
        )

    serial = work / f"ser_{tag}.log"
    log = work / f"qemu_{tag}.log"

    for path in (serial, log):
        path.unlink(missing_ok=True)

    proc: subprocess.Popen | None = None
    qmp: QmpClient | None = None
    logf = None
    gdb_port = _free_tcp_port()

    with tempfile.TemporaryDirectory(prefix="z5qmp_") as socket_dir:
        sock = Path(socket_dir) / "qmp.sock"

        mcu_opt = (
            f"mcu-image={machine_value(mcu_image)}"
            if mcu_image is not None and mcu_image.is_file()
            else "mcu-peer=on"
        )

        machine = (
            f"nikon-z63,loader={machine_value(loader)},"
            f"snor-user={machine_value(local_snor)},"
            f"nand={machine_value(local_nand)},"
            f"{mcu_opt},"
            "mcu-wires=B14=a3:2+E3=a3:3+D12=a4:3+G6=a4:7+F4=a3:12+D7=a3:7,"
            "mcu-capture-sync=on,"
            f"z9-capture=on,z9-capture-raw={machine_value(raw_file)},"
            f"z9-capture-props={Z9_PROPS},"
            "liveview-ready=off,snor-user-save=off,power-off=continue,lens=on"
        )

        if sd_card is not None:
            machine += f",sd-card={machine_value(sd_card)}"

        command = [
            str(qemu.resolve()),
            "-machine", machine,
            "-cpu", "cortex-a53",
            "-smp", "4,maxcpus=5",
            "-bios", str(main_bi.resolve()),
            "-display", "none",
            "-serial", f"file:{serial.resolve()}",
            "-gdb", f"tcp:127.0.0.1:{gdb_port},server=on,wait=off",
            "-qmp", f"unix:{sock},server=on,wait=off",
        ]

        try:
            logf = log.open("wb")
            started = time.monotonic()
            deadline = started + boot_timeout

            proc = subprocess.Popen(
                command,
                stdout=logf,
                stderr=subprocess.STDOUT,
            )

            qmp = QmpClient(
                sock,
                proc,
                timeout=min(20.0, boot_timeout),
            )

            vm = RunningVm(
                tag=tag,
                proc=proc,
                qmp=qmp,
                log=log,
                serial=serial,
                allow_sd=sd_card is not None,
                gdb_port=gdb_port,
            )

            last_frames = 0
            shell_seen = False

            while True:
                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    raise TimeoutError(
                        f"[{tag}] Boot timeout after {boot_timeout:.1f}s. "
                        f"frames={last_frames}, shell_seen={shell_seen}\n"
                        f"{log_tail(log)}"
                    )

                vm.checked_log()

                if serial.is_file():
                    shell_seen = shell_seen or bool(
                        re.search(
                            r"(?m)^#(?:\s|$)",
                            read_log(serial),
                        )
                    )

                last_frames = vm.frames(
                    timeout=min(QMP_TIMEOUT, max(0.01, remaining))
                )

                if last_frames > 0:
                    vm.boot_frames = last_frames
                    break

                time.sleep(min(POLL_INTERVAL, remaining))

            print(
                f"[*] [{tag}] Live View ready "
                f"frames={vm.boot_frames} "
                f"elapsed={time.monotonic() - started:.1f}s"
            )

            yield vm

            vm.checked_log()

            try:
                qmp.quit()
            except EOFError:
                # QEMU may close the monitor while processing quit.
                # A successful process exit is still mandatory.
                pass

            try:
                proc.wait(timeout=SHUTDOWN_TIMEOUT)
            except subprocess.TimeoutExpired as exc:
                raise TimeoutError(
                    f"[{tag}] QEMU did not exit after QMP quit"
                ) from exc

            require(
                proc.returncode == 0,
                f"[{tag}] Unclean QEMU shutdown "
                f"(rc={proc.returncode})\n{log_tail(log)}",
            )

            logf.flush()

            check_log(
                read_log(log),
                tag=tag,
                allow_sd=sd_card is not None,
            )

        finally:
            try:
                if qmp is not None:
                    qmp.close()
            finally:
                try:
                    if proc is not None and proc.poll() is None:
                        stop_process(proc)
                finally:
                    if logf is not None:
                        logf.close()


@contextmanager
def launch_z5ii_retry(*, retries: int = 3, **kwargs: object) -> Iterator[RunningVm]:
    last_exc: Exception | None = None
    tag = str(kwargs.get("tag", "vm"))
    for attempt in range(1, retries + 1):
        cm = launch_z5ii(**kwargs)
        try:
            vm = cm.__enter__()
        except Exception as exc:
            last_exc = exc
            print(
                f"[*] [{tag}] boot attempt {attempt}/{retries} failed: "
                f"{exc}",
                flush=True,
            )
            time.sleep(1.0)
            continue
        try:
            yield vm
        finally:
            cm.__exit__(None, None, None)
        return
    if last_exc is not None:
        raise last_exc
    raise TimeoutError(f"[{tag}] boot retries exhausted")


def wait_for_log(
    vm: RunningVm,
    predicate: Callable[[str], bool],
    *,
    description: str,
    timeout: float,
    offset: int = 0,
) -> str:
    deadline = time.monotonic() + timeout

    while True:
        text = vm.checked_log(offset)

        if predicate(text):
            return text

        remaining = deadline - time.monotonic()

        if remaining <= 0:
            raise TimeoutError(
                f"[{vm.tag}] Timed out waiting for {description} "
                f"after {timeout:.1f}s\n{text[-3500:]}"
            )

        time.sleep(min(POLL_INTERVAL, remaining))


def valid_ocr(text: str, expected_ccs: int) -> bool:
    matches = list(OCR_RE.finditer(text))

    if not matches:
        return False

    for match in matches:
        ocr = int(match.group("ocr"), 16)
        logged_ccs = int(match.group("ccs"))

        require(
            bool(ocr & (1 << 31)),
            f"ACMD41 ready line has an unready OCR: 0x{ocr:08x}",
        )

        actual_ccs = (ocr >> 30) & 1

        require(
            actual_ccs == logged_ccs,
            f"ACMD41 OCR and CCS disagree: 0x{ocr:08x}, "
            f"CCS={logged_ccs}",
        )

        require(
            actual_ccs == expected_ccs,
            f"Expected CCS={expected_ccs}, observed CCS={actual_ccs}",
        )

    return True


def has_attachment(text: str, expected_size: int) -> bool:
    matches = list(ATTACH_RE.finditer(text))

    if not matches:
        return False

    for match in matches:
        size = int(match.group("size"))

        require(
            size == expected_size,
            f"Unexpected attached card size {size}, expected {expected_size}",
        )

    return True


def has_dma1(text: str, *, require_read: bool = False) -> bool:
    for match in DMA_RE.finditer(text):
        if int(match.group("number")) != 1:
            continue

        if require_read and match.group("direction") != "READ":
            continue

        if int(match.group("size")) > 0:
            return True

    return False


def is_adma2_hc16(match: re.Match) -> bool:
    return (
        match.group("mode") == "ADMA2"
        and int(match.group("hc1"), 16) == 0x16
    )


def has_multiblock_cmd18(text: str) -> bool:
    return any(
        int(match.group("cmd")) == 18
        and match.group("direction") == "READ"
        and int(match.group("size")) > 512
        and is_adma2_hc16(match)
        for match in DMA_RE.finditer(text)
    )


def successful_writes(text: str) -> list[re.Match]:
    return [
        match
        for match in DMA_RE.finditer(text)
        if match.group("direction") == "WRITE"
        and int(match.group("cmd")) in (24, 25)
        and int(match.group("size")) > 0
        and is_adma2_hc16(match)
    ]


def has_sdsc_mount_evidence(text: str) -> bool:
    return (
        has_attachment(text, GIB)
        and valid_ocr(text, 0)
        and has_dma1(text)
        and has_multiblock_cmd18(text)
    )


def verify_sdsc_mount(text: str, tag: str) -> None:
    check_log(text, tag=tag)

    require(
        has_attachment(text, GIB),
        f"[{tag}] Missing 1 GiB card attachment",
    )

    require(
        valid_ocr(text, 0),
        f"[{tag}] Missing ACMD41 ready with CCS=0",
    )

    require(
        has_dma1(text),
        f"[{tag}] Missing successful DMA #1",
    )

    require(
        has_multiblock_cmd18(text),
        f"[{tag}] Missing CMD18 READ >512 B via ADMA2 with hc1=0x16",
    )


def capture_still(
    vm: RunningVm,
    gdb: Path,
) -> tuple[int, int, int]:
    vm.checked_log()

    # Exclude all filesystem initialization writes before the shutter.
    offset = vm.log.stat().st_size

    for dsid, value in (
        (0x6000579, 1),  # SilentPhotography
        (0x6000209, 0),  # release_category: single
        (0x600020A, 0),  # selftimer_flag
        (0x600020B, 0),  # continuous_submode
        (0x6000508, 0),  # RawAdBits: 12-bit
    ):
        out = gdb_set_setting(vm, gdb, dsid, value)
        require(
            "detach" in out.lower(),
            f"[{vm.tag}] firmware setting 0x{dsid:x} call did not finish: "
            f"{out[-300:]}",
        )
        time.sleep(0.35)

    for _ in range(8):
        if read_phys_u32(vm, 0xA03D2942C) == 1:
            break
        bits = {
            word_index * 32 + bit
            for word_index in range(5)
            for bit in range(32)
            if (read_phys_u32(vm, 0xA03D29384 + word_index * 4) >> bit) & 1
        }
        for bit, arg in ((45, 0x2D), (92, 0x5C)):
            if bit in bits:
                out = gdb_call_idle(vm, gdb, 0x40FA9C6C, (arg,))
                require(
                    "detach" in out.lower(),
                    f"[{vm.tag}] ready-bit {bit} injection failed: {out[-300:]}",
                )
                time.sleep(0.6)
        time.sleep(0.3)

    require(
        read_phys_u32(vm, 0xA03D2942C) == 1,
        f"[{vm.tag}] firmware live-view readiness did not assert "
        f"(2942C=0x{read_phys_u32(vm, 0xA03D2942C) or 0:x})",
    )
    gdb_write_u32(vm, gdb, 0xA03D20ED0, 2)
    gdb_write_u32(vm, gdb, 0xA03D2965C, 17)
    time.sleep(0.8)
    vm.checked_log()

    reached = False
    for _ in range(3):
        try:
            vm.qmp.set_keys("half")
            time.sleep(0.8)
            vm.qmp.set_keys("half:full")
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                vm.checked_log()
                if read_phys_u32(vm, 0xA03D1B184) == 14:
                    reached = True
                    break
                time.sleep(0.2)
            if reached:
                break
        finally:
            if not reached:
                vm.qmp.set_keys("")
        if not reached:
            time.sleep(1.0)

    require(
        reached,
        f"[{vm.tag}] shutter key never reached 0xA03D1B184 == 14 "
        f"(B184=0x{read_phys_u32(vm, 0xA03D1B184) or 0:x})",
    )

    vm.qmp.set_keys("")
    time.sleep(1.2)
    vm.checked_log()

    cam = 0
    cam_ptr = 0
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        vm.checked_log()
        cam = read_phys_u64(vm, 0xA03D1CE00)
        if cam:
            cam_ptr = read_phys_u64(vm, cam + 0x710)
            if cam_ptr:
                break
        time.sleep(0.25)

    require(
        cam != 0 and cam_ptr != 0,
        f"[{vm.tag}] capture-manager pointer not ready "
        f"(cam=0x{cam:x}, ptr710=0x{cam_ptr:x})",
    )

    words = [0, 0, 0, 16, cam & 0xFFFFFFFF, cam >> 32, 0, 0]
    gdb_inject_event(vm, gdb, 0x40F3F8EC, 0x4110004, words)
    time.sleep(0.8)
    vm.checked_log()

    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        vm.checked_log()
        if (
            read_phys_u32(vm, 0xA03D1C1CE) == 1
            and (read_phys_u32(vm, 0xA03D1C900) or 0) != 0
        ):
            break
        time.sleep(0.25)

    require(
        read_phys_u32(vm, 0xA03D1C1CE) == 1
        and (read_phys_u32(vm, 0xA03D1C900) or 0) != 0,
        f"[{vm.tag}] still job initialisation did not complete",
    )

    gdb_inject_event(vm, gdb, 0x40F41D8C, 0x4110008, [0, 0])
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        vm.checked_log()
        if read_phys_u32(vm, 0xA03D1B950) == 6:
            break
        time.sleep(0.25)

    require(
        read_phys_u32(vm, 0xA03D1B950) == 6,
        f"[{vm.tag}] still job did not reach state 6 "
        f"(B950=0x{read_phys_u32(vm, 0xA03D1B950) or 0:x})",
    )

    gdb_inject_event(vm, gdb, 0x40F7DEC8, 0x40D000D, [0, 0])
    time.sleep(1.0)

    deadline = time.monotonic() + CAPTURE_TIMEOUT
    last_progress: float | None = None
    previous_count = 0
    write_bytes = 0

    while True:
        text = vm.checked_log(offset)
        writes = successful_writes(text)

        if len(writes) > previous_count:
            previous_count = len(writes)
            write_bytes = sum(int(m.group("size")) for m in writes)
            last_progress = time.monotonic()

        now = time.monotonic()

        if last_progress is not None:
            # Wait for write activity to settle. A second burst restarts
            # the quiet interval instead of being cut off by a fixed sleep.
            if now - last_progress >= CAPTURE_SETTLE:
                break

        if now >= deadline:
            if not writes:
                raise TimeoutError(
                    f"[{vm.tag}] No post-shutter ADMA2 WRITE observed "
                    f"within {CAPTURE_TIMEOUT:.0f}s\n{text[-3500:]}"
                )

            # If writes were still active at the polling deadline, grant
            # the requested settle interval before clean shutdown.
            vm.monitor(CAPTURE_SETTLE)
            text = vm.checked_log(offset)
            writes = successful_writes(text)
            previous_count = len(writes)
            write_bytes = sum(int(m.group("size")) for m in writes)
            break

        time.sleep(min(POLL_INTERVAL, deadline - now))

    require(
        previous_count > 0 and write_bytes > 0,
        f"[{vm.tag}] No successful post-shutter card writes",
    )

    print(
        f"[*] [{vm.tag}] Post-shutter successful ADMA2 writes "
        f"count={previous_count} bytes={write_bytes}"
    )

    return offset, previous_count, write_bytes

def read_phys_u32(vm: RunningVm, addr: int) -> int:
    response = vm.qmp.cmd(
        "human-monitor-command",
        {"command-line": f"xp /1wx 0x{addr:x}"},
    )
    out = response["return"]
    require(isinstance(out, str), f"Unexpected HMP xp output: {out!r}")
    match = re.search(r":\s*0x([0-9a-fA-F]+)", out)
    if match is None:
        fail(f"[{vm.tag}] Failed to parse HMP xp 0x{addr:x}: {out!r}")
    return int(match.group(1), 16)


def read_phys_u64(vm: RunningVm, addr: int) -> int:
    low = read_phys_u32(vm, addr)
    high = read_phys_u32(vm, addr + 4)
    return low | (high << 32)


def exercise_reset(vm: RunningVm, timeout: float) -> int:
    before_frames = vm.frames()

    require(
        before_frames > 0,
        f"[{vm.tag}] Live View inactive before reset",
    )

    vm.checked_log()

    hc1_before = read_phys_u32(vm, 0x17820028)
    adma_before = read_phys_u32(vm, 0x17820058)
    ps_before = read_phys_u32(vm, 0x17820024)

    require(
        (hc1_before & 0xFF) == 0x16,
        f"[{vm.tag}] Expected active ADMA2 hc1=0x16 before reset, "
        f"got 0x{hc1_before:08x}",
    )
    require(
        adma_before != 0,
        f"[{vm.tag}] Expected non-zero ADMA address before reset",
    )
    require(
        ps_before == 0x01FF0000,
        f"[{vm.tag}] Unexpected Present State before reset: "
        f"0x{ps_before:08x}",
    )

    # This offset is a byte offset. Use binary reads after reset.
    offset = vm.log.stat().st_size
    vm.qmp.cmd("system_reset")

    post = wait_for_log(
        vm,
        lambda text: RESET_RE.search(text) is not None,
        description="Z63_SD storage reset after system_reset",
        timeout=timeout,
        offset=offset,
    )

    reset_match = RESET_RE.search(post)
    require(reset_match is not None, f"[{vm.tag}] Missing storage reset log")
    assert_cmds = int(reset_match.group("commands")) if reset_match else 0
    assert_dmas = int(reset_match.group("dmas")) if reset_match else 0
    require(
        assert_cmds > 0 and assert_dmas > 0,
        f"[{vm.tag}] Storage reset ran without prior SD activity "
        f"(cmds={assert_cmds} dmas={assert_dmas})",
    )

    hc1_after = read_phys_u32(vm, 0x17820028)
    int_after = read_phys_u32(vm, 0x17820030)
    adma_err_after = read_phys_u32(vm, 0x17820054)
    adma_after = read_phys_u32(vm, 0x17820058)
    ready_after = read_phys_u32(vm, 0x178200B4)
    ps_after = read_phys_u32(vm, 0x17820024)

    require(
        hc1_after == 0,
        f"[{vm.tag}] HC1/Power not cleared by reset: 0x{hc1_after:08x}",
    )
    require(
        int_after == 0,
        f"[{vm.tag}] Int Status not cleared by reset: 0x{int_after:08x}",
    )
    require(
        adma_err_after == 0,
        f"[{vm.tag}] ADMA Error Status not cleared by reset: "
        f"0x{adma_err_after:08x}",
    )
    require(
        adma_after == 0,
        f"[{vm.tag}] ADMA System Address not cleared by reset: "
        f"0x{adma_after:08x}",
    )
    require(
        (ready_after & 0x3F) == 0,
        f"[{vm.tag}] SDIO ready latch not cleared by reset: "
        f"0x{ready_after:08x}",
    )
    require(
        ps_after == 0x01FF0000,
        f"[{vm.tag}] Present State corrupted after reset: 0x{ps_after:08x}",
    )

    print(
        f"[*] [{vm.tag}] Storage reset confirmed "
        f"(cmds={assert_cmds} dmas={assert_dmas} "
        f"hc1=0x{hc1_before:08x}->0x{hc1_after:08x} "
        f"adma=0x{adma_before:08x}->0x{adma_after:08x})"
    )

    return offset


def run_mtool(
    command: list[str],
    *,
    timeout: float = 60.0,
) -> str:
    env = os.environ.copy()
    env["LC_ALL"] = "C"

    result = subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        env=env,
        timeout=timeout,
    )

    if result.returncode != 0:
        fail(
            f"mtools command failed (rc={result.returncode})\n"
            f"{command!r}\n"
            f"{result.stdout[-2000:]}\n"
            f"{result.stderr[-2000:]}"
        )

    return result.stdout


def make_fat32_image(
    img_path: Path,
    tools: dict[str, str],
    size_bytes: int = GIB,
) -> None:
    require(
        size_bytes == GIB,
        f"Expected a 1 GiB SDSC test image, got {size_bytes}",
    )

    img_path.unlink(missing_ok=True)

    total_lba = size_bytes // SECTOR_SIZE
    part_secs = total_lba - PARTITION_START

    require(part_secs > 0, "Invalid FAT32 partition size")

    mbr = bytearray(SECTOR_SIZE)

    struct.pack_into(
        "<BBBBBBBBII",
        mbr,
        446,
        0x00,
        0x00,
        0x00,
        0x00,
        0x0C,
        0xFE,
        0xFF,
        0xFF,
        PARTITION_START,
        part_secs,
    )

    mbr[510:512] = b"\x55\xaa"

    with img_path.open("wb") as stream:
        stream.truncate(size_bytes)
        stream.seek(0)
        stream.write(mbr)

    spec = f"{img_path.resolve()}@@{PARTITION_OFFSET}"

    run_mtool(
        [
            tools["mformat"],
            "-i", spec,
            "-F",
            "-v", "NIKON Z5_2",
            "-T", str(part_secs),
            "-c", "8",
            "::",
        ]
    )

    require(
        img_path.stat().st_size == size_bytes,
        "mformat changed the expected card image size",
    )

    validate_fat32_geometry(img_path)

    root = list_fat_directory(tools, spec, "/")

    require(
        "NIKON001.DSC" not in root and "DCIM" not in root,
        "Fresh FAT32 image unexpectedly contains capture artifacts",
    )


def validate_fat32_geometry(img_path: Path) -> str:
    require(
        img_path.stat().st_size == GIB,
        f"Unexpected SDSC image size: {img_path.stat().st_size}",
    )

    with img_path.open("rb") as stream:
        mbr = stream.read(SECTOR_SIZE)

        require(
            len(mbr) == SECTOR_SIZE and mbr[510:512] == b"\x55\xaa",
            "Missing or invalid MBR signature",
        )

        part_type = mbr[450]
        start, count = struct.unpack_from("<II", mbr, 454)

        require(
            part_type in (0x0B, 0x0C),
            f"Expected FAT32 partition, observed type 0x{part_type:02x}",
        )

        require(
            start == PARTITION_START,
            f"Unexpected FAT32 partition start {start}",
        )

        require(
            count == GIB // SECTOR_SIZE - PARTITION_START,
            f"Unexpected FAT32 partition length {count}",
        )

        stream.seek(start * SECTOR_SIZE)
        boot = stream.read(SECTOR_SIZE)

    require(
        len(boot) == SECTOR_SIZE and boot[510:512] == b"\x55\xaa",
        "Invalid FAT32 boot-sector signature",
    )

    bps = struct.unpack_from("<H", boot, 11)[0]
    spc = boot[13]
    reserved = struct.unpack_from("<H", boot, 14)[0]
    fats = boot[16]
    root_entries = struct.unpack_from("<H", boot, 17)[0]
    fat16_size = struct.unpack_from("<H", boot, 22)[0]
    total_sectors = struct.unpack_from("<I", boot, 32)[0]
    fat32_size = struct.unpack_from("<I", boot, 36)[0]
    root_cluster = struct.unpack_from("<I", boot, 44)[0]

    require(bps == SECTOR_SIZE, f"Unexpected FAT sector size {bps}")
    require(
        spc > 0 and (spc & (spc - 1)) == 0,
        f"Invalid FAT cluster size {spc}",
    )
    require(
        reserved > 0 and fats > 0,
        "Invalid FAT reserved-sector or FAT-copy count",
    )
    require(
        root_entries == 0 and fat16_size == 0 and fat32_size > 0,
        "Boot-sector geometry does not describe FAT32",
    )
    require(
        total_sectors == count,
        f"FAT32 sector count {total_sectors} differs from MBR {count}",
    )
    require(root_cluster >= 2, "Invalid FAT32 root cluster")

    data_sectors = total_sectors - reserved - fats * fat32_size
    require(data_sectors > 0, "Invalid FAT32 data area")

    clusters = data_sectors // spc
    require(clusters >= 65525, f"Insufficient FAT32 cluster count {clusters}")

    return f"{img_path.resolve()}@@{start * SECTOR_SIZE}"


def list_fat_directory(
    tools: dict[str, str],
    spec: str,
    directory: str,
) -> dict[str, tuple[str, bool]]:
    require(
        directory.startswith("/"),
        f"Invalid FAT directory path {directory!r}",
    )

    target = "::" + directory.rstrip("/") + "/"

    output = run_mtool(
        [
            tools["mdir"],
            "-a",
            "-b",
            "-i", spec,
            target,
        ]
    )

    entries: dict[str, tuple[str, bool]] = {}

    for raw_line in output.splitlines():
        line = raw_line.strip()

        if not line:
            continue

        line = line.replace("\\", "/")

        require(
            line.startswith("::"),
            f"Unexpected mdir -b output: {raw_line!r}",
        )

        path = line[2:]
        is_dir = path.endswith("/")
        path = path.rstrip("/")

        if not path:
            continue

        name = path.rsplit("/", 1)[-1]

        if name in (".", ".."):
            continue

        require(
            bool(name) and "/" not in name,
            f"Invalid FAT directory entry: {raw_line!r}",
        )

        key = name.upper()

        require(
            key not in entries,
            f"Duplicate FAT directory entry in {directory}: {name}",
        )

        entries[key] = (name, is_dir)

    return entries


def require_directory(
    entries: dict[str, tuple[str, bool]],
    name: str,
    parent: str,
) -> str:
    entry = entries.get(name.upper())

    require(entry is not None, f"Missing FAT directory {parent}/{name}")

    if entry is None:
        fail(f"Missing FAT directory {parent}/{name}")

    actual, is_dir = entry

    require(
        is_dir,
        f"Expected a directory at {parent}/{actual}",
    )

    return actual


def require_file(
    entries: dict[str, tuple[str, bool]],
    name: str,
    parent: str,
) -> str:
    entry = entries.get(name.upper())

    require(entry is not None, f"Missing FAT file {parent}/{name}")

    if entry is None:
        fail(f"Missing FAT file {parent}/{name}")

    actual, is_dir = entry

    require(
        not is_dir,
        f"Expected a regular FAT file at {parent}/{actual}",
    )

    return actual


def extract_fat_file(
    tools: dict[str, str],
    spec: str,
    fat_path: str,
    destination: Path,
) -> int:
    require(
        fat_path.startswith("/"),
        f"Invalid FAT source path {fat_path!r}",
    )

    require(
        not destination.exists(),
        f"Extraction target already exists: {destination}",
    )

    run_mtool(
        [
            tools["mcopy"],
            "-o",
            "-i", spec,
            "::" + fat_path,
            str(destination),
        ]
    )

    require(
        destination.is_file(),
        f"mcopy did not create {destination}",
    )

    size = destination.stat().st_size

    require(size > 0, f"Extracted FAT file is empty: {fat_path}")

    return size


def exif_text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("ascii", errors="strict").rstrip("\x00 ")

    if isinstance(value, str):
        return value.rstrip("\x00 ")

    fail(f"Missing or invalid EXIF text value {value!r}")


def verify_jpeg(path: Path) -> dict:
    size = path.stat().st_size
    require(size >= 4, f"JPEG too short: {path}")

    with path.open("rb") as stream:
        soi = stream.read(2)
        stream.seek(-2, os.SEEK_END)
        eoi = stream.read(2)

    require(soi == b"\xff\xd8", f"Missing JPEG SOI in {path}")
    require(eoi == b"\xff\xd9", f"Missing JPEG EOI in {path}")

    with Image.open(path) as im:
        fmt = im.format

        require(
            fmt in ("JPEG", "MPO"),
            f"Unexpected image format {fmt!r} in {path}",
        )

        require(
            im.size == (6048, 4032),
            f"Unexpected image dimensions {im.size} in {path}",
        )

        # Decode the full primary image with truncated-image recovery off.
        im.load()

        exif = im.getexif()
        make = exif_text(exif.get(0x010F))
        model = exif_text(exif.get(0x0110))
        software = exif_text(exif.get(0x0131))

        require(
            "NIKON" in make.upper(),
            f"Unexpected EXIF Make {make!r}",
        )

        require(
            model == "NIKON Z5_2",
            f"Unexpected EXIF Model {model!r}",
        )

        require(
            "Ver.01.20" in software,
            f"Unexpected EXIF Software {software!r}",
        )

        dimensions = im.size
        image_count = getattr(im, "n_frames", 1)

        if fmt == "MPO":
            for frame_number in range(1, image_count):
                im.seek(frame_number)
                im.load()

    return {
        "format": fmt,
        "size": size,
        "dimensions": dimensions,
        "make": make,
        "model": model,
        "software": software,
        "images": image_count,
    }


def inspect_fat_image(
    img_path: Path,
    tools: dict[str, str],
    *,
    require_capture: bool,
) -> dict:
    spec = validate_fat32_geometry(img_path)
    root = list_fat_directory(tools, spec, "/")

    dsc_name = require_file(root, "NIKON001.DSC", "")
    dcim_name = require_directory(root, "DCIM", "")
    nikon_name = require_directory(root, "NIKON", "")

    nikon = list_fat_directory(tools, spec, f"/{nikon_name}")
    model_name = require_directory(nikon, "Z5_2", f"/{nikon_name}")

    # Opening the directory also verifies that it can be traversed.
    list_fat_directory(
        tools,
        spec,
        f"/{nikon_name}/{model_name}",
    )

    dcim = list_fat_directory(tools, spec, f"/{dcim_name}")

    result: dict = {
        "dsc_bytes": 0,
        "dcim": f"/{dcim_name}/",
        "nikon": f"/{nikon_name}/{model_name}/",
        "captures": [],
    }

    with tempfile.TemporaryDirectory(prefix="z5fat_") as temp:
        temp_dir = Path(temp)

        result["dsc_bytes"] = extract_fat_file(
            tools,
            spec,
            f"/{dsc_name}",
            temp_dir / "NIKON001.DSC",
        )

        if not require_capture:
            return result

        candidate_count = 0

        for _, (directory, is_dir) in sorted(dcim.items()):
            if not is_dir:
                continue

            folder = f"/{dcim_name}/{directory}"
            entries = list_fat_directory(tools, spec, folder)

            jpgs = [
                actual
                for key, (actual, entry_is_dir) in sorted(entries.items())
                if not entry_is_dir and key.endswith(".JPG")
            ]

            if not jpgs:
                continue

            fllst_name = require_file(
                entries,
                "NC_FLLST.DAT",
                folder,
            )

            fllst_bytes = extract_fat_file(
                tools,
                spec,
                f"{folder}/{fllst_name}",
                temp_dir / f"fllst_{candidate_count}.dat",
            )

            for jpg_name in jpgs:
                candidate_count += 1

                source = f"{folder}/{jpg_name}"
                output = temp_dir / f"capture_{candidate_count}.jpg"

                jpg_bytes = extract_fat_file(
                    tools,
                    spec,
                    source,
                    output,
                )

                details = verify_jpeg(output)

                require(
                    details["size"] == jpg_bytes,
                    f"JPEG size changed during inspection: {source}",
                )

                details["path"] = source
                details["fllst_path"] = f"{folder}/{fllst_name}"
                details["fllst_bytes"] = fllst_bytes

                result["captures"].append(details)

        require(
            candidate_count > 0 and bool(result["captures"]),
            "Missing JPEG under DCIM/*/. "
            "Use the Silent Mode SNOR and confirm shutter operation.",
        )

    return result


def make_blank_sdhc(path: Path) -> None:
    path.unlink(missing_ok=True)

    with path.open("wb") as stream:
        stream.truncate(4 * GIB)

    require(
        path.stat().st_size == 4 * GIB,
        "Failed to create a fresh 4 GiB SDHC image",
    )

    with path.open("rb") as stream:
        for offset in (0, GIB, 2 * GIB, 3 * GIB, 4 * GIB - 4096):
            stream.seek(offset)

            require(
                stream.read(4096) == bytes(4096),
                f"Nonzero data in fresh SDHC image at offset {offset}",
            )


def verify_sdhc(text: str, tag: str) -> None:
    check_log(text, tag=tag)

    require(
        has_attachment(text, 4 * GIB),
        f"[{tag}] Missing 4294967296-byte attachment log",
    )

    require(
        valid_ocr(text, 1),
        f"[{tag}] Missing SDHC ACMD41 ready with CCS=1",
    )

    ocr = OCR_RE.search(text)

    if ocr is None:
        fail(f"[{tag}] No ACMD41 response")

    require(
        has_dma1(text[ocr.end():], require_read=True),
        f"[{tag}] Missing successful DMA #1 READ after SDHC enumeration",
    )


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify Z5II Slot 1 SDHCI / ADMA2 / SDBus."
    )

    parser.add_argument(
        "--qemu",
        type=Path,
        default=Path(
            os.environ.get(
                "Z5II_UI_QEMU",
                str(QEMU_TREE / "build/qemu-system-aarch64"),
            )
        ),
    )

    parser.add_argument(
        "--fw",
        type=Path,
        default=Path(
            os.environ.get("Z5II_FW", str(QEMU_TREE.parent / "z5ii-fw"))
        ),
    )

    parser.add_argument(
        "--main",
        type=Path,
        default=None,
        help="Explicit eg2270 main firmware image",
    )

    parser.add_argument(
        "--snor",
        type=Path,
        default=Path(
            os.environ.get("Z5II_LIVEVIEW_SNOR", "snor_user.bin")
        ),
        help="Base SNOR image",
    )

    parser.add_argument(
        "--capture-snor",
        type=Path,
        default=None,
        help="Optional separate SNOR image for Test 2 (Silent mode is set at runtime)",
    )

    parser.add_argument(
        "--nand",
        type=Path,
        default=Path(
            os.environ.get("Z5II_LIVEVIEW_NAND", "nand.img")
        ),
    )

    parser.add_argument(
        "--raw",
        type=Path,
        default=Path(
            os.environ.get("Z5II_LIVEVIEW_RAW", "bars.raw")
        ),
    )

    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="Parent directory for a fresh verification run",
    )

    parser.add_argument(
        "--boot-timeout",
        type=float,
        default=BOOT_TIMEOUT,
    )

    parser.add_argument(
        "--reset-timeout",
        type=float,
        default=RESET_TIMEOUT,
    )

    parser.add_argument(
        "--boot-retries",
        type=int,
        default=3,
        help="Retry a flaky boot before failing a scenario",
    )

    parser.add_argument(
        "--gdb",
        default=os.environ.get("Z5II_UI_GDB", "gdb-multiarch"),
        help="GDB binary used for the still-capture job-event setup",
    )

    return parser.parse_args()


def main() -> None:
    args = parse_arguments()
    tools = require_tools()

    require(args.boot_timeout > 0, "--boot-timeout must be positive")
    require(args.reset_timeout > 0, "--reset-timeout must be positive")
    require(args.boot_retries > 0, "--boot-retries must be positive")

    loader = args.fw / "LOADER"
    main_bi = args.main if args.main is not None else find_main_bi(args.fw)
    mcu_image = args.fw / "ex2270_010000.bi"
    capture_snor = args.capture_snor or args.snor

    inputs = {
        "QEMU": args.qemu,
        "LOADER": loader,
        "main firmware": main_bi,
        "MCU image": mcu_image,
        "SNOR": args.snor,
        "capture SNOR": capture_snor,
        "NAND": args.nand,
        "RAW": args.raw,
    }

    for label, path in inputs.items():
        require(path.is_file(), f"Missing {label}: {path}")
        require(path.stat().st_size > 0, f"Empty {label}: {path}")

    require(
        os.access(args.qemu, os.X_OK),
        f"QEMU is not executable: {args.qemu}",
    )

    gdb_name = shutil.which(args.gdb) if not os.path.isabs(args.gdb) else args.gdb
    require(
        gdb_name is not None and os.access(gdb_name, os.X_OK),
        f"GDB is not executable: {args.gdb}",
    )
    gdb_path = Path(gdb_name).resolve()

    if args.work_dir is not None:
        args.work_dir.mkdir(parents=True, exist_ok=True)

    work = Path(
        tempfile.mkdtemp(
            prefix="z5ii_sd_verify_",
            dir=str(args.work_dir.resolve())
            if args.work_dir is not None
            else None,
        )
    ).resolve()

    print(f"[*] Work directory: {work}")
    print(f"[*] QEMU: {args.qemu.resolve()}")
    print(f"[*] Main firmware: {main_bi.resolve()}")
    print(f"[*] Base SNOR: {args.snor.resolve()}")
    print(f"[*] Capture SNOR: {capture_snor.resolve()}")
    print(f"[*] NAND: {args.nand.resolve()}")
    print(f"[*] RAW: {args.raw.resolve()}")
    print(
        f"[*] MCU: "
        f"{mcu_image.resolve() if mcu_image.is_file() else 'mcu-peer=on'}"
    )

    common = {
        "qemu": args.qemu,
        "loader": loader,
        "main_bi": main_bi,
        "nand": args.nand,
        "raw_file": args.raw,
        "mcu_image": mcu_image,
        "boot_timeout": args.boot_timeout,
    }

    # ---------------------------------------------------------------
    # Test 1
    # ---------------------------------------------------------------

    print("\n=== [1/4] Default boot without sd-card= ===")

    dir1 = work / "01_default"
    dir1.mkdir()

    with launch_z5ii_retry(
        **common,
        retries=args.boot_retries,
        snor=args.snor,
        work=dir1,
        tag="default",
    ) as vm:
        vm.monitor(3.0)
        frames1 = vm.frames()

        require(
            frames1 > 0,
            "[default] No real Live View frames",
        )

        log1 = vm.log

    text1 = read_log(log1)
    check_log(text1, tag="default", allow_sd=False)

    require(
        "Z63_SD:" not in text1,
        "[default] Unexpected SD controller activity",
    )

    print(
        f"[PASS] Default boot, frames={frames1}, "
        "zero stops, zero unmodelled accesses, zero SD activity, "
        "clean QEMU exit"
    )

    # ---------------------------------------------------------------
    # Test 2
    # ---------------------------------------------------------------

    print("\n=== [2/4] SDSC FAT32 mount and Silent Mode capture ===")

    dir2 = work / "02_capture"
    dir2.mkdir()

    sd1 = dir2 / "sd_1g_fat32.img"
    make_fat32_image(sd1, tools)

    with launch_z5ii_retry(
        **common,
        retries=args.boot_retries,
        snor=capture_snor,
        work=dir2,
        tag="capture",
        sd_card=sd1,
    ) as vm:
        wait_for_log(
            vm,
            has_sdsc_mount_evidence,
            description="SDSC CCS=0 and ADMA2 multi-block CMD18",
            timeout=args.boot_timeout,
        )

        vm.monitor(3.0)

        require(
            vm.frames() > 0,
            "[capture] Live View inactive before shutter",
        )

        shutter_offset, write_count, write_bytes = capture_still(vm, gdb_path)
        log2 = vm.log

    text2 = read_log(log2)
    post_shutter = read_log(log2, shutter_offset)

    verify_sdsc_mount(text2, "capture")
    check_log(post_shutter, tag="capture-post-shutter")

    require(
        bool(successful_writes(post_shutter)),
        "[capture] No successful ADMA2 card WRITE after shutter",
    )

    require(
        write_count > 0 and write_bytes > 0,
        "[capture] No recorded successful card writes",
    )

    print_sd_evidence(text2)

    info2 = inspect_fat_image(
        sd1,
        tools,
        require_capture=True,
    )

    require(
        info2["dsc_bytes"] > 0,
        "[capture] Missing or empty NIKON001.DSC",
    )

    require(
        bool(info2["captures"]),
        "[capture] Missing validated JPEG",
    )

    print(
        f"[*] FAT root NIKON001.DSC={info2['dsc_bytes']} bytes, "
        f"{info2['dcim']} and {info2['nikon']}"
    )

    for capture in info2["captures"]:
        print(
            f"[*] {capture['path']} "
            f"{capture['format']} "
            f"{capture['dimensions'][0]}x{capture['dimensions'][1]} "
            f"{capture['size']} bytes"
        )

        print(
            f"[*] EXIF Make={capture['make']!r} "
            f"Model={capture['model']!r} "
            f"Software={capture['software']!r}"
        )

        print(
            f"[*] {capture['fllst_path']} "
            f"{capture['fllst_bytes']} bytes"
        )

    print(
        "[PASS] SDSC CCS=0, ADMA2 hc1=0x16, multi-block CMD18, "
        "post-shutter writes, FAT directories, hidden DSC, "
        "decoded JPEG/MPO, parsed EXIF and non-empty NC_FLLST.DAT"
    )

    # ---------------------------------------------------------------
    # Test 3
    # ---------------------------------------------------------------

    print("\n=== [3/4] system_reset controller/SDBus reset + cold remount ===")

    dir3 = work / "03_reset"
    dir3.mkdir()

    sd_reset = dir3 / "sd_reset_1g_fat32.img"
    make_fat32_image(sd_reset, tools)

    with launch_z5ii_retry(
        **common,
        retries=args.boot_retries,
        snor=args.snor,
        work=dir3,
        tag="reset",
        sd_card=sd_reset,
    ) as vm:
        wait_for_log(
            vm,
            has_sdsc_mount_evidence,
            description="initial SDSC mount before reset",
            timeout=args.boot_timeout,
        )

        vm.monitor(2.0)
        reset_offset = exercise_reset(vm, args.reset_timeout)
        log3 = vm.log

    text3 = read_log(log3)
    post_reset = read_log(log3, reset_offset)

    check_log(text3, tag="reset")
    check_log(post_reset, tag="reset-post")
    require(
        RESET_RE.search(post_reset) is not None,
        "[reset] Missing Z63_SD storage reset log after system_reset",
    )

    # nikon-z63 does not reload guest DRAM/CPUs in-process on system_reset,
    # so verify full re-enumeration and FAT32 remount on a second cold boot
    # using the exact same Slot 1 image without reformatting.
    dir3b = work / "03_remount"
    dir3b.mkdir()

    with launch_z5ii_retry(
        **common,
        retries=args.boot_retries,
        snor=args.snor,
        work=dir3b,
        tag="remount",
        sd_card=sd_reset,
    ) as vm:
        wait_for_log(
            vm,
            has_sdsc_mount_evidence,
            description="cold remount SDSC CCS=0 and ADMA2 multi-block CMD18",
            timeout=args.boot_timeout,
        )

        vm.monitor(2.0)
        remount_frames = vm.frames()
        require(
            remount_frames > 0,
            "[remount] Live View inactive on cold remount",
        )
        log3b = vm.log

    text3b = read_log(log3b)
    verify_sdsc_mount(text3b, "remount")
    require(
        CMD0_RE.search(text3b) is not None,
        "[remount] Missing fresh cmd #1 CMD0 on cold remount",
    )
    print_sd_evidence(text3b)

    info3 = inspect_fat_image(
        sd_reset,
        tools,
        require_capture=False,
    )

    require(
        info3["dsc_bytes"] > 0,
        "[reset] Missing or empty NIKON001.DSC after reset + remount",
    )

    print(
        f"[PASS] system_reset cleared SDHCI regs/SDBus cleanly, and cold "
        f"remount re-enumerated CMD0/ACMD41 CCS=0/DMA #1/CMD18 ADMA2 "
        f"(frames={remount_frames}, FAT32 intact) with clean QEMU exit"
    )

    # ---------------------------------------------------------------
    # Test 4
    # ---------------------------------------------------------------

    print("\n=== [4/4] Fresh sparse 4 GiB SDHC blank card ===")

    dir4 = work / "04_sdhc"
    dir4.mkdir()

    sd4 = dir4 / "sd_4g_blank.img"
    make_blank_sdhc(sd4)

    def sdhc_ready(text: str) -> bool:
        if not has_attachment(text, 4 * GIB):
            return False

        if not valid_ocr(text, 1):
            return False

        ocr = OCR_RE.search(text)

        if ocr is None:
            return False

        return has_dma1(text[ocr.end():], require_read=True)

    with launch_z5ii_retry(
        **common,
        retries=args.boot_retries,
        snor=args.snor,
        work=dir4,
        tag="sdhc",
        sd_card=sd4,
    ) as vm:
        wait_for_log(
            vm,
            sdhc_ready,
            description="4 GiB SDHC ACMD41 CCS=1 and DMA #1 READ",
            timeout=args.boot_timeout,
        )

        vm.monitor(4.0)
        log4 = vm.log

    text4 = read_log(log4)
    verify_sdhc(text4, "sdhc")
    print_sd_evidence(text4)

    require(
        sd4.stat().st_size == 4 * GIB,
        "[sdhc] Card image size changed unexpectedly",
    )

    print(
        "[PASS] 4294967296-byte SDHC image, CCS=1, "
        "successful DMA #1 READ, zero SD errors and clean QEMU exit"
    )

    print("\nALL 4 SLOT-1 SDHCI VERIFICATION CHECKS PASSED!")
    print(f"[*] Logs and images retained in {work}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[FAIL] Verification interrupted", file=sys.stderr)
        sys.exit(130)
    except (
        RuntimeError,
        TimeoutError,
        OSError,
        EOFError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"\n[FAIL] {exc}", file=sys.stderr)
        sys.exit(1)
