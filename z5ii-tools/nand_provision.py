#!/usr/bin/env python3
"""Z5II adaptation of the Z 6III NAND provisioning tool.

Writes the Z5II `li` NISI container into the NAND image with the firmware's
own ANAND volume-0 write, so the RTOS's STSQNAND task can load Linux out of
NAND on later boots.

Validated 2026-12-17 on QEMU Z5II (eg2270_0120i0.bi):

    STSQNAND task 0x40d6de64
      -> 0x411592a4 mount ANAND store (formats an erased chip)
      -> 0x41158ec0
      -> 0x40c9de88 Linux loader  [break at 0x40d6de88 = before this call]
             -> 0x41158fa0(0, 1, 0xa07800000)   read volume 0, unit 0
             -> 0x411590ec(0, units, src)       write volume 0, units
          the write API is the one called at 0x40c9ea0c (write-then-verify
          loop in 0x40c9e980)

At the breakpoint the store is already mounted and formatted.  The li file
is placed raw at LI_ADDR (0xa30000000, verified intact at that point) by
QEMU's generic loader; the script calls 0x411590ec(start=0, count=units,
src=LI_ADDR), waits for its return to the same breakpoint, then checks the
loader's unit-0 read returns 0 and reads back "NISI" at 0xa07800000.

The NAND image is opened through `-machine nand=<file>`; the QEMU model
creates it erased when absent and writes every program/erase through.

What this is: provisioning, like the Z 6III tool -- an input file made once,
recorded with hashes.  What it is not: part of a normal boot, or a claim
about how the body's NAND was laid out beyond what the firmware's own write
produced.
"""
import argparse, hashlib, json, os, re, socket, struct, subprocess, sys, time

BREAK = 0x40d6de88          # STSQNAND task, right before the Linux read call
READ_DONE = 0x40c9ded4      # after the unit-0 read in 0x40c9de88
WRITE = 0x411590ec          # sub(w0=start_unit, w1=units, x2=src)
LI_ADDR = 0xa30000000       # scratch DRAM, verified intact at BREAK
WIN_ADDR = 0xa07800000


class Rsp:
    def __init__(self, port):
        for _ in range(100):
            try:
                self.s = socket.create_connection(("127.0.0.1", port), 600)
                break
            except OSError:
                time.sleep(0.2)
        else:
            sys.exit("no gdbstub on port %d" % port)
        self.buf = b""

    def send(self, cmd):
        self.s.sendall(b"$" + cmd + b"#%02x" % (sum(cmd) & 0xff))
        while True:
            c = self.s.recv(1)
            if c == b"+":
                return
            if not c:
                raise EOFError

    def recv(self):
        while True:
            i = self.buf.find(b"#")
            if i >= 0 and len(self.buf) >= i + 3:
                body = self.buf[self.buf.find(b"$") + 1:i]
                self.buf = self.buf[i + 3:]
                self.s.sendall(b"+")
                return body.decode()
            d = self.s.recv(65536)
            if not d:
                raise EOFError
            self.buf += d

    def cmd(self, c):
        self.send(c)
        return self.recv()

    def regs(self):
        g = self.cmd(b"g")
        return [int.from_bytes(bytes.fromhex(g[i * 16:(i + 1) * 16]), "little")
                for i in range(34)]

    def setreg(self, n, v):
        r = self.cmd(b"P%x=%s" % (n, v.to_bytes(8, "little").hex().encode()))
        if r != "OK":
            sys.exit("cannot set register %d: %r" % (n, r))

    def mem(self, addr, n):
        r = self.cmd(b"m%x,%x" % (addr, n))
        return bytes.fromhex(r) if not r.startswith("E") else None

    def run_to(self, addr):
        """Continue to a breakpoint at addr; return the stopping thread."""
        self.cmd(b"Z0,%x,4" % addr)
        self.send(b"c")
        stop = self.recv()
        self.cmd(b"z0,%x,4" % addr)
        m = re.search(r"thread:([0-9a-fp.]+);", stop)
        if m:
            self.cmd(b"Hg" + m.group(1).encode())
        return m.group(1) if m else "?"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for a in ("qemu", "eg", "loader", "mcu-image", "snor-user", "li", "nand"):
        ap.add_argument("--" + a, required=True)
    ap.add_argument("--port", type=int, default=41235)
    ap.add_argument("--settle", type=float, default=0,
                    help="seconds to let the boot carry on after the check")
    a = ap.parse_args()

    li = open(a.li, "rb").read()
    if li[:4] != b"NISI":
        sys.exit("%s is not a NISI container" % a.li)
    units = 0
    for o in range(0x20, 0x60, 0x10):
        start, count = struct.unpack_from("<II", li, o)
        units = max(units, start + count)
    if units * 2048 > len(li) or units >= 0x10000:
        sys.exit("NISI table says %d units, file has %d bytes" % (units, len(li)))
    if os.path.exists(a.nand) and os.path.getsize(a.nand) not in (0, 138412032):
        sys.exit("%s exists and is not a NAND chip image" % a.nand)

    log = open(a.nand + ".qemu.log", "w")
    q = subprocess.Popen([
        a.qemu, "-machine",
        "nikon-z63,loader=%s,mcu-image=%s,snor-user=%s,nand=%s"
        % (a.loader, a.mcu_image, a.snor_user, a.nand),
        "-cpu", "cortex-a53", "-smp", "4,maxcpus=5", "-bios", a.eg,
        "-device", "loader,file=%s,addr=0x%x,force-raw=on" % (a.li, LI_ADDR),
        "-serial", "null", "-monitor", "none", "-display", "none",
        "-gdb", "tcp:127.0.0.1:%d" % a.port, "-S"], stdout=log, stderr=log)
    try:
        r = Rsp(a.port)
        r.cmd(b"qSupported:multiprocess+")
        r.cmd(b"?")
        th = r.run_to(BREAK)
        head = r.mem(LI_ADDR, 0x10)
        w = r.mem(WIN_ADDR, 0x10)
        print("stopped in STSQNAND (%s); li at 0x%x %s; window before: %s"
              % (th, LI_ADDR, "intact" if head == li[:0x10] else "CHANGED",
                 "empty" if w == b"\0" * 16 else w.hex()))
        if head != li[:0x10]:
            sys.exit("the li copy at 0x%x was overwritten before STSQNAND"
                     % LI_ADDR)
        regs = r.regs()
        r.setreg(0, 0)
        r.setreg(1, units)
        r.setreg(2, LI_ADDR)
        r.setreg(30, BREAK)
        r.setreg(32, WRITE)
        t0 = time.time()
        r.run_to(BREAK)
        result = r.regs()[0] & 0xffffffff
        print("sub_411590ec(0, %d, 0x%x) = %d after %.1f s"
              % (units, LI_ADDR, result, time.time() - t0))
        if result != 0:
            sys.exit("the store refused the write")
        assert r.regs()[31] == regs[31], "stack pointer moved"
        r.run_to(READ_DONE)       # the loader reads unit 0 back immediately
        rd = r.regs()[0] & 0xffffffff
        got = r.mem(WIN_ADDR, 0x10)
        print("loader unit-0 read returned %d, window: %s"
              % (rd, got.hex() if got else "unreadable"))
        if rd != 0 or got[:4] != b"NISI":
            sys.exit("the loader could not read the provisioned header back")
        if a.settle:
            r.send(b"c")
            time.sleep(a.settle)
    finally:
        q.terminate()
        q.wait()
        log.close()
    rec = {
        "nand": a.nand, "nand_sha256": sha256(a.nand),
        "li": a.li, "li_sha256": sha256(a.li), "units": units,
        "eg_sha256": sha256(a.eg), "tool_sha256": sha256(__file__),
        "how": "Z5II STSQNAND task (0x40d6de64) break at 0x40d6de88, then "
               "0x411590ec(0, units, 0xa30000000) (ANAND volume 0), "
               "checked by the loader's own unit-0 read; synthetic "
               "provisioning input, not a claim about the body's NAND",
    }
    json.dump(rec, open(a.nand + ".json", "w"), indent=1)
    print(json.dumps(rec, indent=1))


if __name__ == "__main__":
    main()
