import os, subprocess, time, socket, json, shutil, sys, struct, re

FW = "/home/build/z5ii-fw"
QEMU = "/home/build/qemu/build/qemu-system-aarch64"
OUT = "/tmp/capmap146"; QMP = OUT + ".qmp"; PORT = 14693
for s in (".serial", ".log", ".qmp", ".gdb", ".tmpbin", ".hit"):
    try: os.remove(OUT + s)
    except FileNotFoundError: pass
SNOR = "/tmp/capmap146_snor_in.bin"
NAND = OUT + "_nand.img"
shutil.copyfile(FW + "/nand_z5ii.img", NAND)
sys.path.insert(0, "/home/build/qemu/z5ii-tools")
import z5ii_liveview as lv
machine = (
    f"nikon-z63,loader={FW}/LOADER,mcu-image={FW}/ex2270_010000.bi,"
    f"snor-user={SNOR},nand={NAND},"
    "mcu-wires=B14=a3:2+E3=a3:3+D12=a4:3+G6=a4:7+F4=a3:12+D7=a3:7,"
    f"z9-capture=on,z9-capture-raw={FW}/bars.raw,z9-capture-props={lv.Z9_PROPS};primary-d980-native-burst-model=on;event1508-front-slot-model=on,"
    "mcu-capture-sync=on,snor-user-save=off,power-off=continue,lens=on"
)
log = open(OUT + ".log", "w")
RT = 0x3C149F88
def rt(s): return s + RT
# posts are filtered by objs= ; everything else is always recorded via keep=
posts = [0x4AB6318, 0x4AB6320, 0x4BE6F88, 0x4BE6FC4]
keeps = [
    0x4DF39F8,   # CAPSEQ state setter
    0x4DD48C0, 0x4DD4914,
    0x4C1A1D8,   # event state handler (v2 = *(x0+32))
    0x4C1A660, 0x4C1A5B0, 0x4C1A678, 0x4C1A6AC, 0x4C1A6C4, 0x4C1A6FC,
    0x4C1A7B0, 0x4C1A7C8, 0x4C1A978, 0x4C1AA9C, 0x4C1A730,
    0x4C1A888, 0x4C1A8B4, 0x4C1A8C0, 0x4C1A8EC, 0x4C1A94C, 0x4C1A984,
    0x4C1A648, 0x4C1A6DC, 0x4C1A714, 0x4C1A7FC, 0x4C1A794, 0x4C1A690,
    0x4C1A624, 0x4C1A7E0, 0x4C1A748, 0x4C1AAB4, 0x4C1AC00, 0x4C1A0AC,
    0x4C1B394, 0x4C1B4E8,
    0x4D1DEB0, 0x4DFE770, 0x4D229C8, 0x4DF7E04,
    0x4DF9C90,
    0x4DF203C, 0x4DF214C, 0x4DEF1AC,
    0x4DD8758, 0x4DC813C,
    0x4DDE564, 0x4DDE1C8, 0x4DDE78C,
    0x4DE44D0, 0x4DE495C,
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

def u32(a):
    b = readmem(a, 4)
    return struct.unpack("<I", b)[0] if len(b) == 4 else None

def u64(a):
    b = readmem(a, 8)
    return struct.unpack("<Q", b)[0] if len(b) == 8 else None

def u8(a):
    b = readmem(a, 1)
    return b[0] if len(b) == 1 else None

def keys(v):
    return qcmd({"execute": "qom-set", "arguments": {"path": "/machine", "property": "mcu-keys", "value": v}})

def run_gdb(lines, timeout=40):
    script = "\n".join(["set pagination off", "set confirm off", f"target remote :{PORT}"] + lines + ["detach", "quit"]) + "\n"
    open(OUT + ".gdb", "w").write(script)
    r = subprocess.run(["gdb-multiarch", "-batch", "-x", OUT + ".gdb"], stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=timeout)
    return r.stdout.decode(errors="replace")

def call_idle(func, args=(), retries=2):
    last = ""
    for _ in range(retries):
        lines = ["hbreak *0x40189a9c", "continue"]
        for i, a in enumerate(args):
            lines.append(f"set $x{i} = {a:#x}")
        lines += ["set $x30 = $pc", "delete 1", "set $pc = %#x" % func]
        try: return run_gdb(lines)
        except Exception as e: last = repr(e); time.sleep(0.5)
    return "TIMEOUT " + last

def set_setting(ds, val):
    lines = ["set {unsigned int}0xA03D20FB4 = 0x%x" % ds,
             "set {unsigned int}0xA03D20FB8 = 0x%x" % val,
             "hbreak *0x40189a94", "hbreak *0x40189a9c", "continue",
             "set $x0 = 0xA03D20FB4", "set $x1 = 0xA03D20FB8", "set $x2 = 1",
             "set $x30 = $pc", "delete 1 2", "set $pc = 0x410b18bc"]
    last = ""
    for _ in range(3):
        try: return run_gdb(lines)
        except Exception as e: last = repr(e); time.sleep(0.5)
    return "TIMEOUT " + last

def poll_until(fn, limit, step=0.25):
    t = time.time()
    while time.time() - t < limit:
        if fn(): return True
        time.sleep(step)
    return False

SCRATCH = 0xA03D20FB4   # zeroed scratch used by set_setting; safe as a dummy arg pointer

def inj(tag, func, args, n=10, step=0.5):
    """call_idle injection + periodic snapshots; stops early when d980 frames advance."""
    f0 = (prop("primary-d980-state") or {}).get("frames", 0)
    print("INJECT", tag, hex(func), [hex(a) for a in args], flush=True)
    out = call_idle(func, args)
    print("INJECT out", out[-160:].replace("\n", " | "), flush=True)
    for i in range(n):
        time.sleep(step)
        if i % 2 == 0: snap(tag, i)
        if (prop("primary-d980-state") or {}).get("frames", 0) > f0:
            time.sleep(1.0); snap(tag + " FRAMES+", i); break
    snap(tag + " END", None)

def snap(tag, i=None):
    vals = {}
    for k, a in [("SEQ",0xA03D158EC),("SUB",0xA03D158F0),("TG",0xA03D148B4),
                 ("C24",0xA03D14C24),("C28",0xA03D14C28),("C2C",0xA03D14C2C),("C30",0xA03D14C30),
                 ("C4C",0xA03D14C4C),("C58",0xA03D14C58),("C59",0xA03D14C59),
                 ("C5A",0xA03D14C5A),("C5B",0xA03D14C5B),("C5C",0xA03D14C5C),
                 ("C5D",0xA03D14C5D),("C5E",0xA03D14C5E),("C5F",0xA03D14C5F),
                 ("C60",0xA03D14C60),("C61",0xA03D14C61),("C62",0xA03D14C62),
                 ("C63",0xA03D14C63),("C64",0xA03D14C64),("C68",0xA03D14C68),
                 ("C69",0xA03D14C69),("C6A",0xA03D14C6A),("C6B",0xA03D14C6B),
                 ("C6C",0xA03D14C6C),("C6D",0xA03D14C6D),("C6E",0xA03D14C6E),
                 ("C6F",0xA03D14C6F),("C70",0xA03D14C70),("C71",0xA03D14C71),
                 ("C72",0xA03D14C72),("C73",0xA03D14C73),("C74",0xA03D14C74),
                 ("C75",0xA03D14C75),("C94",0xA03D14C94),("C98",0xA03D14C98),
                 ("13B1C",0xA03D13B1C)]:
        vals[k] = u8(a)
    for k, a in [("DD8",0xA03D14DD8),("DE8",0xA03D14DE8),("5538",0xA03D15538),
                 ("5544",0xA03D15544),("14CDC",0xA03D14CDC),("14CE0",0xA03D14CE0),
                 ("145C0",0xA03D145C0),("145C4",0xA03D145C4),("20ED0",0xA03D20ED0),
                 ("2965C",0xA03D2965C),("14BA8",0xA03D14BA8),("148D0",0xA03D148D0),
                 ("14C7C",0xA03D14C7C),("15644",0xA03D15644),("155FC",0xA03D155FC),
                 ("15600",0xA03D15600),("9325F8",0xA029325F8)]:
        vals[k] = u32(a)
    for k, a in [("155D8",0xA03D155D8),("147F8",0xA03D147F8),("14E30",0xA03D14E30),
                 ("14F10",0xA03D14F10),("14F00",0xA03D14F00),("14800",0xA03D14800)]:
        vals[k] = u64(a)
    dd = prop("primary-d980-state") or {}
    ee = prop("engine150c-state") or {}
    # compact: bytes as hex, only show what is non-trivial
    for k, a in [("B1450",0xA035B1450),("B1458",0xA035B1458),("B145C",0xA035B145C),("B1460",0xA035B1460),
                 ("B1464",0xA035B1464),("B1468",0xA035B1468),("B1470",0xA035B1470),
                 ("B1488",0xA035B1488),("B148C",0xA035B148C),("B1490",0xA035B1490)]:
        if k == "B1458" or k == "B145C" or k == "B1460" or k == "B1470" or k == "B148C":
            vals[k] = u32(a)
        else:
            vals[k] = u8(a)
    print("SNAP", tag, i, " ".join(f"{k}={v:x}" for k, v in vals.items() if v is not None and v != 0),
          "| zeros:", ",".join(k for k, v in vals.items() if v == 0),
          "| d980", dd.get("frames"), "e", ee.get("active"), "e2", u32(0xA03CE11A0), flush=True)

def inject_timer_state2():
    out1 = call_idle(0x40C7CBDC, (0xA03D20FB4,))
    ts = 0
    for _ in range(40):
        time.sleep(0.05)
        b = readmem(0xA03D20FB4, 8)
        if len(b) == 8:
            ts = struct.unpack("<Q", b)[0]
            if ts: break
    if not ts:
        return "NOTS " + out1[-120:].replace(chr(10)," | ")
    run_gdb(["set {unsigned long long}0xA03D20FCC = 0x%x" % ts,
             "set {unsigned int}0xA03D20FB4 = 2",
             "set {unsigned int}0xA03D20FB8 = 0",
             "set {unsigned int}0xA03D20FBC = 0",
             "set {unsigned int}0xA03D20FC0 = 0",
             "set {unsigned int}0xA03D20FC4 = 0",
             "set {unsigned int}0xA03D20FC8 = 0",
             "set {unsigned int}0xA03D20FD4 = 0",
             "set {unsigned int}0xA03D20FD8 = 0",
             "set {unsigned int}0xA03D20FDC = 0",
             "set {unsigned int}0xA03D20FE0 = 0"])
    out2 = call_idle(rt(0x4E3129C), (0x40D000C, 0xA03D20FB4))
    return "TS=%d %s" % (ts, out2[-200:].replace(chr(10)," | "))

def jumptable(pa, n):
    b = readmem(pa, 8 * n)
    if len(b) != 8 * n: return []
    return list(struct.unpack("<%dQ" % n, b))

try:
    t0 = time.time()
    while time.time() - t0 < 180:
        if q.poll() is not None: break
        try:
            if b"Enter 'help'" in open(OUT + ".serial", "rb").read(): break
        except OSError: pass
        time.sleep(0.25)
    print("boot", round(time.time() - t0, 1), "raw", (prop("raw-pipeline-state") or {}).get("frames"), flush=True)
    if q.poll() is not None: raise SystemExit("BOOTDEAD")
    poll_until(lambda: (prop("raw-pipeline-state") or {}).get("frames", 0) >= 20, 30)
    raw = (prop("raw-pipeline-state") or {}).get("frames", 0)
    print("rawready", raw, flush=True)
    if raw < 20: raise SystemExit("BOOTFAIL")
    time.sleep(1.2)
    def bits():
        bm = readmem(0xA03D29384, 20); w = struct.unpack("<5I", bm)
        return [i * 32 + j for i, x in enumerate(w) for j in range(32) if x >> j & 1]
    for _ in range(8):
        if u32(0xA03D2942C) == 1: break
        cur = set(bits())
        for bit, arg in ((45, 0x2D), (92, 0x5C)):
            if bit in cur:
                out = call_idle(0x40FA9C6C, (arg,))
                print("INJECT", bit, hex(arg), "detach", "detach" in out.lower(), flush=True)
                time.sleep(0.6)
        time.sleep(0.3)
    print("readybits", bits(), "2942C", u32(0xA03D2942C), "B184", u32(0xA03D1B184), flush=True)
    if u32(0xA03D2942C) != 1: raise SystemExit("BOOTFAIL")
    base = 0xA02932C1C
    run_gdb(["set {unsigned int}0xA03EB4F20 = 1", f"set {{unsigned int}}{base + 36*8 + 4:#x} = 1"])
    out = run_gdb(["hbreak *0x40189a9c", "continue", "set $x0 = 0x40E93A14", "set $x1 = 0x1000",
                   "set $x30 = $pc", "delete 1", "set $pc = 0x40f81094"])
    print("ZERO-POKE: change-flag dispatch (no settings/20ED0/2965C/p2c poke):", "detach" in out.lower(), flush=True)
    time.sleep(0.5)
    print("state: 20ED4=%x 2965C=%x status=%x 2942C=%x" % (u32(0xA03D20ED4), u32(0xA03D2965C), u32(0xA03CFBBD0), u32(0xA03D2942C)), flush=True)
    # try: inject any ready-bit that is currently set (bit number == arg)
    for round_ in range(6):
        if u32(0xA03D2942C) == 1: break
        cur = bits()
        print("bits now:", cur, flush=True)
        for bit in cur:
            if bit == 50: continue
            out = call_idle(0x40FA9C6C, (bit,))
            print("  inject bit", bit, hex(bit), "detach", "detach" in out.lower(), flush=True)
            time.sleep(0.5)
        time.sleep(0.5)
    print("after bits-inject: 2942C=%x 2965C=%x status=%x" % (u32(0xA03D2942C), u32(0xA03D2965C), u32(0xA03CFBBD0)), flush=True)
    # runtime jump tables (static image has 0xFF; filled by loader)
    t28 = jumptable(0xA02AFAB08, 8)
    t30 = jumptable(0xA02AFAB48, 5)
    print("JT419028x", [hex(x - RT) if x else None for x in t28], flush=True)
    print("JT419030x", [hex(x - RT) if x else None for x in t30], flush=True)
    ev_c5e = ev_c5f = None
    for i, x in enumerate(t30):
        s = x - RT if x else None
        if s == 0x4DDE598: ev_c5e = 0x4190301 + i
        if s == 0x4DDE60C: ev_c5f = 0x4190301 + i
    print("EV C5E event", hex(ev_c5e) if ev_c5e else None, "C5F event", hex(ev_c5f) if ev_c5f else None, flush=True)
    if ev_c5e is None: ev_c5e = 0x4190301
    if ev_c5f is None: ev_c5f = 0x4190303
    print("CB155D8", hex(u64(0xA03D155D8) or 0), "expect", hex(rt(0x4DDE564)), flush=True)

    reached = False
    for attempt in range(5):
        keys("half"); time.sleep(0.8); keys("half:full")
        reached = poll_until(lambda: u32(0xA03D1B184) == 14, 12, 0.2)
        print("T", round(time.time(), 3), "KEY", attempt, "B184", u32(0xA03D1B184), "reached", reached, flush=True)
        if reached: break
        keys(""); time.sleep(1.0)
    if not reached: raise SystemExit("KEYFAIL")
    for i in range(80):
        time.sleep(0.25)
        d = prop("primary-d980-state") or {}
        if d.get("frames", 0) >= 1:
            print("T", round(time.time(), 3), "FRAME1", i, d.get("frames"), flush=True); break
    else: raise SystemExit("NOFRAME")
    for _ in range(80):
        st0 = prop("engine150c-state") or {}
        if u32(0xA03CE11A0) == 2 and st0.get("active") == 0x7f1f: break
        time.sleep(0.05)
    print("T", round(time.time(), 3), "READY", u32(0xA03CE11A0), (prop("engine150c-state") or {}).get("active"), flush=True)
    time.sleep(0.5)
    snap("BEFORE_INJ", 0)
    print("SNAP_MARK BEFORE_INJ", flush=True)
    # zero-injection run: the native burst model + the firmware handshake
    # should finish the 3-frame CH+ sequence on their own
    seen3 = False
    for i in range(120):
        time.sleep(0.5)
        d = prop("primary-d980-state") or {}
        fr = d.get("frames", 0)
        if i % 4 == 0: snap("TAIL", i)
        if fr >= 3 and not seen3:
            seen3 = True
            print("T", round(time.time(), 3), "FRAMES", fr, "2965C", u32(0xA03D2965C), flush=True)
            snap("FRAMES3", i)
            print("TIMER139", inject_timer_state2(), flush=True)
            time.sleep(0.5)
            snap("AFTER_TIMER", 0)
        if seen3 and i % 4 == 0 and u32(0xA03D158EC) in (0, 13, 1):
            print("T", round(time.time(), 3), "STANDBY SEQ", u32(0xA03D158EC), "TG", u8(0xA03D148B4), flush=True)
            break
    print("RESULT frames", (prop("primary-d980-state") or {}).get("frames"), "2965C", u32(0xA03D2965C),
          "20ED4", u32(0xA03D20ED4), "2942C", u32(0xA03D2942C), flush=True)
    print("SNAP_MARK TAIL", flush=True)
    try:
        print("MEMW SEQ:")
        for l in open(OUT + ".memw").read().splitlines(): print("  ", l)
    except Exception as e: print("memw missing", e)
    try:
        print("MEMW2 STATEBLOCK:", len(open(OUT + ".memw2").read().splitlines()), "lines")
    except Exception as e: print("memw2 missing", e)
finally:
    if q.poll() is None:
        q.terminate()
        try: q.wait(5)
        except Exception: pass
    log.close()
