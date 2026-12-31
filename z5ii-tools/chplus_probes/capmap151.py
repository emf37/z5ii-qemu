import os, subprocess, time, socket, json, shutil, sys, struct, re

# capmap151: repeat the capmap150 zero-poke CH+ run N times in a row and record
# whether the slot-9 completion / arm-0 race ever fires.  Each iteration is a
# fresh QEMU boot; only the summary fields are printed so a loop is easy to scan.
N = int(os.environ.get("CAPMAP151_N", "6"))
FW = "/home/build/z5ii-fw"
QEMU = "/home/build/qemu/build/qemu-system-aarch64"
RT = 0x3C149F88
PORT_BASE = 14720


def rt(s): return s + RT


def u32_of(readmem, a):
    b = readmem(a, 4)
    return struct.unpack("<I", b)[0] if len(b) == 4 else None


def u8_of(readmem, a):
    b = readmem(a, 1)
    return b[0] if len(b) == 1 else None


def one(iter_no):
    tag = "capmap151_%d" % iter_no
    OUT = "/tmp/" + tag
    QMP = OUT + ".qmp"
    PORT = PORT_BASE + iter_no
    for s in (".serial", ".log", ".qmp", ".gdb", ".tmpbin", ".hit"):
        try: os.remove(OUT + s)
        except FileNotFoundError: pass
    SNOR = "/tmp/capmap150_snor_in.bin"
    NAND = OUT + "_nand.img"
    shutil.copyfile(FW + "/nand_z5ii.img", NAND)
    sys.path.insert(0, "/home/build/qemu/z5ii-tools")
    import z5ii_liveview as lv
    machine = (
        f"nikon-z63,loader={FW}/LOADER,mcu-image={FW}/ex2270_010000.bi,"
        f"snor-user={SNOR},nand={NAND},"
        "mcu-wires=B14=a3:2+E3=a3:3+D12=a4:3+G6=a4:7+F4=a3:12+D7=a3:7,"
        f"z9-capture=on,z9-capture-raw={FW}/bars.raw,z9-capture-props={lv.Z9_PROPS};primary-d980-native-burst-model=on;primary-d980-keepalive-model=on;event1508-front-slot-model=on,"
        "mcu-capture-sync=on,snor-user-save=off,power-off=continue,lens=on"
    )
    log = open(OUT + ".log", "w")
    posts = [0x4AB6318, 0x4AB6320, 0x4BE6F88, 0x4BE6FC4]
    keeps = [
        0x4DF39F8, 0x4DD48C0, 0x4DD4914,
        0x4C1A1D8,
        0x4D1DEB0, 0x4DFE770, 0x4D229C8, 0x4DF7E04,
        0x4DF9C90,
        0x4DF203C, 0x4DF214C, 0x4DEF1AC,
        0x4DD8758, 0x4DC813C,
        0x4DDE564, 0x4DDE1C8, 0x4DDE78C,
        0x4DE44D0, 0x4DE495C,
        0x4AE2308, 0x4AE2420, 0x4B74C5C, 0x4B74C14,
        0x4AD6138, 0x4AD6240, 0x4AD6260,
        0x4DCF1D8, 0x4DD3624, 0x4DD0C10,
    ]
    pcs = ";".join(hex(rt(x)) for x in posts + keeps)
    keep = ";".join(hex(rt(x)) for x in keeps)
    objs = ";".join(hex(x) for x in [0xA03D14E88, 0xA03D14760, 0xA03D13538, 0xA03D147D8, 0xA03D147E4,
                                     0xA03D147A0, 0xA03D147AC, 0xA03D147B8, 0xA03D147F8])
    q = subprocess.Popen(
        [QEMU, "-machine", machine, "-cpu", "cortex-a53", "-smp", "4,maxcpus=5",
         "-bios", f"{FW}/eg2270_0120i0.bi",
         "-serial", "file:" + OUT + ".serial", "-display", "none",
         "-gdb", f"tcp::{PORT}", "-qmp", f"unix:{QMP},server=on,wait=off",
         "-plugin", f"/tmp/libevtarg5.so,out={OUT}.hit,pcs={pcs},keep={keep},objs={objs}",
         "-plugin", f"/tmp/libmemw2.so,out={OUT}.memw,lo=0xA03D158E0,hi=0xA03D158F8",
         "-plugin", f"/tmp/libmemw2.so,out={OUT}.memw2,lo=0xA035B1450,hi=0xA035B14C0"],
        stdout=log, stderr=subprocess.STDOUT)

    def qcmd(o):
        for _ in range(120):
            if os.path.exists(QMP): break
            if q.poll() is not None: return None
            time.sleep(0.25)
        s = socket.socket(socket.AF_UNIX); s.connect(QMP); f = s.makefile("rwb")
        def send(x):
            f.write(json.dumps(x).encode() + b"\n"); f.flush()
            while True:
                line = f.readline()
                if not line: return None
                try: m = json.loads(line)
                except Exception: continue
                if "return" in m or "error" in m: return m
        send({"execute": "qmp_capabilities"}); r = send(o); s.close(); return r

    def prop(n):
        r = qcmd({"execute": "qom-get", "arguments": {"path": "/machine/z9lab", "property": n}})
        if not isinstance(r, dict) or "return" not in r: return None
        try: return json.loads(r["return"])
        except Exception: return r["return"]

    def readmem(pa, n):
        path = OUT + ".tmpbin"
        qcmd({"execute": "pmemsave", "arguments": {"val": pa, "size": n, "filename": path}})
        try: return open(path, "rb").read()
        except Exception: return b""

    def u32(a): return u32_of(readmem, a)
    def u8(a): return u8_of(readmem, a)
    def keys(v):
        return qcmd({"execute": "qom-set", "arguments": {"path": "/machine", "property": "mcu-keys", "value": v}})

    def run_gdb(lines, timeout=40):
        script = "\n".join(["set pagination off", "set confirm off", f"target remote :{PORT}"] + lines + ["detach", "quit"]) + "\n"
        open(OUT + ".gdb", "w").write(script)
        r = subprocess.run(["gdb-multiarch", "-batch", "-x", OUT + ".gdb"], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout)
        return r.stdout.decode(errors="replace")

    def call_idle(func, args=(), retries=2):
        out = ""
        for _ in range(retries):
            lines = ["hbreak *0x40189a9c", "continue"]
            for i, a in enumerate(args):
                lines.append(f"set $x{i} = {a:#x}")
            lines += ["set $x30 = $pc", "delete 1", "set $pc = %#x" % func]
            try: return run_gdb(lines)
            except Exception as e: out = repr(e); time.sleep(0.5)
        return "TIMEOUT " + out

    def poll_until(fn, limit, step=0.25):
        t = time.time()
        while time.time() - t < limit:
            if fn(): return True
            time.sleep(step)
        return False

    try:
        t0 = time.time()
        while time.time() - t0 < 180:
            if q.poll() is not None: break
            try:
                if b"Enter 'help'" in open(OUT + ".serial", "rb").read(): break
            except OSError: pass
            time.sleep(0.25)
        if q.poll() is not None:
            return dict(iter=iter_no, result="BOOTDEAD")
        ok = poll_until(lambda: ((prop("raw-pipeline-state") or {}).get("frames") or 0) >= 20, 60)
        print("DBG rawframes", (prop("raw-pipeline-state") or {}).get("frames"), "ok", ok, flush=True)
        if not ok:
            return dict(iter=iter_no, result="BOOTFAIL")
        time.sleep(1.2)
        def bits():
            bm = readmem(0xA03D29384, 20); w = struct.unpack("<5I", bm)
            return [i * 32 + j for i, x in enumerate(w) for j in range(32) if x >> j & 1]
        for _ in range(8):
            if u32(0xA03D2942C) == 1: break
            cur = set(bits())
            for bit, arg in ((45, 0x2D), (92, 0x5C)):
                if bit in cur:
                    call_idle(0x40FA9C6C, (arg,)); time.sleep(0.6)
            time.sleep(0.3)
        if u32(0xA03D2942C) != 1:
            return dict(iter=iter_no, result="READYFAIL")
        base = 0xA02932C1C
        run_gdb(["set {unsigned int}0xA03EB4F20 = 1", f"set {{unsigned int}}{base + 36*8 + 4:#x} = 1"])
        run_gdb(["hbreak *0x40189a9c", "continue", "set $x0 = 0x40E93A14", "set $x1 = 0x1000",
                 "set $x30 = $pc", "delete 1", "set $pc = 0x40f81094"])
        time.sleep(0.5)
        for round_ in range(6):
            if u32(0xA03D2942C) == 1: break
            cur = bits()
            for bit in cur:
                if bit == 50: continue
                call_idle(0x40FA9C6C, (bit,))
                time.sleep(0.5)
            time.sleep(0.5)
        if u32(0xA03D2942C) != 1:
            return dict(iter=iter_no, result="READYFAIL")
        reached = False
        for attempt in range(5):
            keys("half"); time.sleep(0.8); keys("half:full")
            reached = poll_until(lambda: u32(0xA03D1B184) == 14, 12, 0.2)
            if reached: break
            keys(""); time.sleep(1.0)
        if not reached:
            return dict(iter=iter_no, result="KEYFAIL", b184=u32(0xA03D1B184),
                        k2942c=u32(0xA03D2942C), k2965c=u32(0xA03D2965C),
                        kstatus=u32(0xA03CFBBD0))
        for _ in range(80):
            time.sleep(0.25)
            if (prop("primary-d980-state") or {}).get("frames", 0) >= 1: break
        else:
            return dict(iter=iter_no, result="NOFRAME")
        # watch until final standby (SEQ 8 / SUB d) or 90 s
        final = None
        t1 = time.time()
        while time.time() - t1 < 90:
            time.sleep(1.0)
            fr = (prop("primary-d980-state") or {}).get("frames", 0)
            seq = u32(0xA03D158EC); sub = u32(0xA03D158F0)
            if seq == 8 and sub == 0xD and fr > 0:
                final = dict(iter=iter_no, result="OK", frames=fr, seq=seq, sub=sub,
                             tg=u8(0xA03D148B4), c58=u8(0xA03D14C58), c59=u8(0xA03D14C59),
                             c5a=u8(0xA03D14C5A), c5b=u8(0xA03D14C5B), c5c=u8(0xA03D14C5C),
                             c5e=u8(0xA03D14C5E),
                             e1508=(prop("event1508-channel-state") or {}))
                break
        if final is None:
            final = dict(iter=iter_no, result="TIMEOUT",
                         frames=(prop("primary-d980-state") or {}).get("frames", 0),
                         seq=u32(0xA03D158EC), sub=u32(0xA03D158F0),
                         c58=u8(0xA03D14C58), c59=u8(0xA03D14C59), c5a=u8(0xA03D14C5A),
                         c5b=u8(0xA03D14C5B), c5c=u8(0xA03D14C5C), c5e=u8(0xA03D14C5E))
        # count front-slot arm/complete lines in the QEMU log
        try:
            lg = open(OUT + ".log", errors="replace").read()
            final["fs_arm"] = lg.count("Z9_1508_FRONT_SLOT arm")
            final["fs_done"] = lg.count("Z9_1508_FRONT_SLOT complete")
            final["fs_skip"] = lg.count("Z9_1508_FRONT_SLOT skip")
        except Exception:
            pass
        serial = ""
        try: serial = open(OUT + ".serial", errors="replace").read()
        except Exception: pass
        final["exc"] = serial.count("exception")
        return final
    finally:
        if q.poll() is None:
            q.terminate()
            try: q.wait(5)
            except Exception: pass
        log.close()
        try: os.remove(NAND)
        except Exception: pass


if __name__ == "__main__":
    for i in range(N):
        r = one(i)
        print("ITER", json.dumps(r, sort_keys=True), flush=True)