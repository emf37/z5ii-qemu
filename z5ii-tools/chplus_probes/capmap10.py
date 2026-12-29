import os, subprocess, time, socket, json, shutil, sys, struct, re, pty, threading

FW = "/home/build/z5ii-fw"
QEMU = "/home/build/qemu/build/qemu-system-aarch64"
OUT = "/tmp/capmap10"; QMP = OUT + ".qmp"; PORT = 14529
for s in (".serial", ".log", ".qmp", ".gdb", ".tmpbin", ".hit", ".gdblog"):
    try: os.remove(OUT + s)
    except FileNotFoundError: pass
SNOR = "/tmp/final_snor.bin"
NAND = OUT + "_nand.img"
shutil.copyfile(FW + "/nand_z5ii.img", NAND)
sys.path.insert(0, "/home/build/qemu/z5ii-tools")
import z5ii_liveview as lv
machine = (
    f"nikon-z63,loader={FW}/LOADER,mcu-image={FW}/ex2270_010000.bi,"
    f"snor-user={SNOR},nand={NAND},"
    "mcu-wires=B14=a3:2+E3=a3:3+D12=a4:3+G6=a4:7+F4=a3:12+D7=a3:7,"
    f"z9-capture=on,z9-capture-raw={FW}/bars.raw,z9-capture-props={lv.Z9_PROPS},"
    "mcu-capture-sync=on,snor-user-save=off,power-off=continue,lens=on"
)
log = open(OUT + ".log", "w")
RT = 0x3C149F88
def rt(s): return s + RT
posts = [0x4AB6318, 0x4AB6320, 0x4BE6F88, 0x4BE6FC4]
keeps = [
    0x4DE495C, 0x4AB6284, 0x4AB62E0,
    0x4DDE1C8, 0x4DDE228, 0x4DDE2AC, 0x4DDE318, 0x4DDE3DC, 0x4DDE4A8, 0x4DDE4D0,
    0x4DDE564, 0x4DDE78C, 0x4DDE818,
    0x4DD8758, 0x4DC813C, 0x4DDD250, 0x4DE44D0, 0x4DF203C, 0x4DF214C, 0x4DEF1AC,
    0x4DD851C, 0x4DD7E10, 0x4DE29F4, 0x4DE28B0, 0x4DE2AA0, 0x4DD3624,
    0x4DF5964, 0x4EBB430, 0x4E4F7FC, 0x4E32680, 0x4DF7E04, 0x4DF1DF8,
    0x4DE23F8, 0x4DF05E4, 0x4DEA950, 0x4DCE05C,
    0x4AD6240, 0x4AD6260, 0x4AD6138,            # engine150c commit+start / ctrl2 / stop
    0x4B74C14, 0x4B74C5C,                        # event1508 front mode 3 / 2
    0x4B74DB4, 0x4B74D24, 0x4B74DD8, 0x4B74CDC, 0x4B74E50, 0x4B74DFC,  # worker slot ops
    0x4DF39F8,                                   # SEQ/SUB setter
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
     "-plugin", f"/tmp/libevtarg4.so,out={OUT}.hit,pcs={pcs},keep={keep},objs={objs}"],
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

def snap(tag, i=None):
    vals = {}
    for k, a in [("SEQ",0xA03D158EC),("SUB",0xA03D158F0),("TG",0xA03D148B4),
                 ("C24",0xA03D14C24),("C28",0xA03D14C28),("C30",0xA03D14C30),
                 ("C4C",0xA03D14C4C),("C58",0xA03D14C58),("C59",0xA03D14C59),
                 ("C5A",0xA03D14C5A),("C5B",0xA03D14C5B),("C5C",0xA03D14C5C),
                 ("C5D",0xA03D14C5D),("C5E",0xA03D14C5E),("C5F",0xA03D14C5F),
                 ("C60",0xA03D14C60),("C61",0xA03D14C61),("C62",0xA03D14C62),
                 ("C63",0xA03D14C63),("C64",0xA03D14C64),("C68",0xA03D14C68),
                 ("C69",0xA03D14C69),("C6A",0xA03D14C6A),("C6B",0xA03D14C6B),
                 ("C6C",0xA03D14C6C),("C6D",0xA03D14C6D),("C6E",0xA03D14C6E),
                 ("C6F",0xA03D14C6F),("C70",0xA03D14C70),("C71",0xA03D14C71),
                 ("C72",0xA03D14C72),("C73",0xA03D14C73),("C74",0xA03D14C74),
                 ("C75",0xA03D14C75),("C94",0xA03D14C94),("C98",0xA03D14C98)]:
        vals[k] = u8(a)
    for k, a in [("DD8",0xA03D14DD8),("DE8",0xA03D14DE8),("5538",0xA03D15538),
                 ("5544",0xA03D15544),("14CDC",0xA03D14CDC),("14CE0",0xA03D14CE0),
                 ("145C0",0xA03D145C0),("145C4",0xA03D145C4),("20ED0",0xA03D20ED0),
                 ("2965C",0xA03D2965C),("14BA8",0xA03D14BA8),("148D0",0xA03D148D0),
                 ("14C7C",0xA03D14C7C),("15644",0xA03D15644),("155FC",0xA03D155FC),
                 ("15600",0xA03D15600),("9325F8",0xA029325F8),("CE11A0",0xA03CE11A0)]:
        vals[k] = u32(a)
    dd = prop("primary-d980-state") or {}
    ee = prop("engine150c-state") or {}
    dshort = {k: dd.get(k) for k in ("frames", "submits", "pending", "acks", "writes", "stream_enabled")}
    eshort = {k: v for k, v in ee.items() if not isinstance(v, (dict, list))}
    print("SNAP", tag, i, " ".join(f"{k}={v:x}" for k, v in vals.items() if v is not None and v != 0),
          "| d980", dshort, "| eng", eshort, flush=True)

# ---------- persistent gdb session with watchpoints ----------
class Gdb:
    PROMPT = b"GDBPROMPT>> "
    def __init__(self, port):
        self.master, slave = pty.openpty()
        self.p = subprocess.Popen(["gdb-multiarch", "-nx", "-q", "-iex", "set prompt GDBPROMPT>> ",
                                   "-iex", "set pagination off", "-iex", "set confirm off"],
                                  stdin=slave, stdout=slave, stderr=slave, close_fds=True,
                                  preexec_fn=os.setsid)
        os.close(slave)
        self.buf = b""; self.all = ""; self.lock = threading.Lock(); self.t0 = time.time()
        self.marks = []
        self.thr = threading.Thread(target=self._reader, daemon=True); self.thr.start()
        self.cmd("", 10)
        self.cmd(f"target remote :{port}", 30)
    def _reader(self):
        while True:
            try: d = os.read(self.master, 65536)
            except OSError: break
            if not d: break
            with self.lock: self.buf += d; self.all += d.decode(errors="replace")
    def wait_prompt(self, timeout):
        t = time.time()
        while time.time() - t < timeout:
            with self.lock:
                if self.buf.rstrip().endswith(self.PROMPT.strip()):
                    out = self.buf; self.buf = b""; return out.decode(errors="replace")
            time.sleep(0.01)
        raise TimeoutError("no prompt: " + self.buf[-400:].decode(errors="replace"))
    def cmd(self, c, timeout=30):
        os.write(self.master, (c + "\n").encode()); return self.wait_prompt(timeout)
    def interrupt(self, timeout=60):
        # no controlling tty (setsid) -> ^C is useless; signal gdb directly
        import signal
        t = time.time()
        while time.time() - t < timeout:
            self.p.send_signal(signal.SIGINT)
            try:
                return self.wait_prompt(10)
            except TimeoutError:
                continue
        raise TimeoutError("interrupt failed: " + self.buf[-400:].decode(errors="replace"))
    def mark(self, tag):
        self.marks.append((round(time.time() - self.t0, 2), tag))
        self.cmd(f"echo \\n=== MARK {tag} ===\\n", 10)
    def close(self):
        try: self.cmd("detach", 10); self.cmd("quit", 10)
        except Exception: pass
        try: self.p.kill()
        except Exception: pass

WATCHES = [("SEQ", 0xA03D158EC, "unsigned int"), ("SUB", 0xA03D158F0, "unsigned int"),
           ("TG", 0xA03D148B4, "unsigned char"), ("S15644", 0xA03D15644, "unsigned int"),
           ]
IDLE = 0x40189a9c
SCRATCH = 0xA03D20FB4

def gdb_setup_watches(g):
    for i, (name, addr, ty) in enumerate(WATCHES):
        out = g.cmd(f"watch *({ty}*){addr:#x}", 20)
        print("WATCH", name, [l for l in out.splitlines() if "watchpoint" in l.lower()][-1:], flush=True)
        g.cmd(f"commands\nsilent\nprintf \"W {name}=%d pc=%p lr=%p th=%d\\n\", *({ty}*){addr:#x}, $pc, $x30, $_thread\ncontinue\nend", 20)

def gdb_inject(g, tag, func, args, wait):
    """stop at idle, hijack registers to call func(args), then let it run for `wait` seconds."""
    g.mark(tag + " begin")
    out = g.cmd(f"hbreak *{IDLE:#x}", 10)
    m = re.search(r"[Bb]reakpoint (\d+) at", out)
    bpn = int(m.group(1)) if m else None
    g.cmd("continue", 30)
    for i, a in enumerate(args):
        g.cmd(f"set $x{i} = {a:#x}", 10)
    g.cmd("set $x30 = $pc", 10)
    if bpn is None:
        raise RuntimeError("no bp number: " + out[-300:])
    g.cmd(f"delete {bpn}", 10)
    g.cmd("set $pc = %#x" % func, 10)
    g.cmd(f"echo \\n--- injected {tag} ---\\n", 10)
    os.write(g.master, b"continue\n")        # run free; watchpoint commands auto-continue
    time.sleep(wait)
    g.interrupt(30)
    g.mark(tag + " end")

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
                time.sleep(0.6)
        time.sleep(0.3)
    print("readybits", bits(), "2942C", u32(0xA03D2942C), flush=True)
    if u32(0xA03D2942C) != 1: raise SystemExit("BOOTFAIL")
    for name, ds, val in [("SilentPhotography", 0x6000579, 1), ("release_category", 0x6000209, 1), ("selftimer_flag", 0x600020A, 0), ("continuous_submode", 0x600020B, 2), ("RawAdBits", 0x6000508, 0)]:
        set_setting(ds, val); time.sleep(0.5)
    run_gdb(["thread 2", "set {unsigned int}0xA03D20ED0 = 2"])
    run_gdb(["thread 2", "set {unsigned int}0xA03D2965C = 17"])
    time.sleep(1.5)
    ptr = struct.unpack("<Q", readmem(0xA03D159A8, 8))[0]
    print("BLOBPTR", hex(ptr), "p2c", hex(u32(ptr + 0x2c) or 0), flush=True)
    run_gdb([f"set {{unsigned int}}{ptr + 0x2c:#x} = 0"])
    time.sleep(0.3)
    g = Gdb(PORT)
    try:
        gdb_setup_watches(g)
        g.mark("watches armed (before key)")
        os.write(g.master, b"continue\n")        # run free; watchpoint commands auto-continue
        reached = False
        for attempt in range(5):
            keys("half"); time.sleep(0.8); keys("half:full")
            reached = poll_until(lambda: u32(0xA03D1B184) == 14, 20, 0.2)
            print("KEY", attempt, "B184", u32(0xA03D1B184), "reached", reached, flush=True)
            if reached: break
            keys(""); time.sleep(1.0)
        if not reached: raise SystemExit("KEYFAIL")
        for i in range(200):
            time.sleep(0.25)
            if (prop("primary-d980-state") or {}).get("frames", 0) >= 1:
                print("FRAME1", i, flush=True); break
        else: raise SystemExit("NOFRAME")
        for _ in range(200):
            if u32(0xA03CE11A0) == 2 and (prop("engine150c-state") or {}).get("active") == 0x7f1f: break
            time.sleep(0.05)
        time.sleep(0.5)
        g.interrupt(30)
        g.mark("shot1 ready")
        snap("BEFORE_INJ", 0)
        gdb_inject(g, "A1_0x2010005", rt(0x4DDD250), (0x2010005, 0), 2.0)
        snap("A1", 0)
        gdb_inject(g, "A2_0x4190284", rt(0x4DDE1C8), (0x4190284, 0), 2.0)
        snap("A2", 0)
        g.cmd(f"set {{unsigned int}}{SCRATCH:#x} = 0", 10)
        gdb_inject(g, "A4_0x4190301_C5E", rt(0x4DDE564), (0x4190301, SCRATCH), 10.0)
        snap("A4", 0)
        g.mark("observe 8s")
        os.write(g.master, b"continue\n"); time.sleep(8.0); g.interrupt(30)
        snap("OBS", 0)
    except Exception as e:
        print("GDBPHASE ERROR", repr(e), flush=True)
    finally:
        try: g.close()
        except Exception: pass
        open(OUT + ".gdblog", "w").write(g.all)
        print("MARKS", g.marks, flush=True)
        wl = [ln for ln in g.all.splitlines() if ln.startswith("W ")]
        print("WATCH lines", len(wl), flush=True)
        for ln in wl[:800]: print(ln)
finally:
    if q.poll() is None:
        q.terminate()
        try: q.wait(5)
        except Exception: pass
    log.close()
