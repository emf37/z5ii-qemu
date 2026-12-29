"""Summarize a capmap hit file: timeline of key events around a marker PC.

usage: python hitline.py <hitfile> [before] [after]
"""
import sys, re, collections

RT = 0x3C149F88
NAMES = {
    0x4DE495C: "handler", 0x4AB6284: "register", 0x4AB62E0: "disploop",
    0x4AB6318: "postA", 0x4AB6320: "postB", 0x4BE6F88: "rawpostA", 0x4BE6FC4: "rawpostB",
    0x4DDE1C8: "disp28x", 0x4DDE228: "setC59", 0x4DDE2AC: "setC5A", 0x4DDE318: "setC5B",
    0x4DDE3DC: "setC5C", 0x4DDE4A8: "ev287", 0x4DDE4D0: "ev288",
    0x4DDE564: "disp30x", 0x4DDE78C: "STRB_C5E", 0x4DDE818: "STRB_C5F",
    0x4DD8758: "CAPTGcb", 0x4DC813C: "CAPSEQcb", 0x4DDD250: "h2010",
    0x4DE44D0: "eval44D0", 0x4DF203C: "send301", 0x4DF214C: "send302", 0x4DEF1AC: "regdef1ac",
    0x4DD851C: "f4DD851C", 0x4DD7E10: "f4DD7E10", 0x4DE29F4: "f4DE29F4", 0x4DE28B0: "f4DE28B0",
    0x4DE2AA0: "f4DE2AA0", 0x4DD3624: "f4DD3624", 0x4DF5964: "f4DF5964", 0x4EBB430: "f4EBB430",
    0x4E4F7FC: "f4E4F7FC", 0x4E32680: "f4E32680", 0x4DF7E04: "f4DF7E04", 0x4DF1DF8: "f4DF1DF8",
    0x4DE23F8: "f4DE23F8", 0x4DF05E4: "f4DF05E4", 0x4DEA950: "f4DEA950", 0x4DCE05C: "notify18x",
}
OBJ = {0xA03D14E88: "SIG", 0xA03D14EC0: "SIG+38", 0xA03D14760: "CAPTG", 0xA03D14798: "CAPTG+38",
       0xA03D13538: "CAPSEQ", 0xA03D13570: "CAPSEQ+38", 0xA03D147D8: "D8", 0xA03D147E4: "E4",
       0xA03D147A0: "A0", 0xA03D147AC: "AC", 0xA03D147B8: "B8", 0xA03D147F8: "F8"}

def name(pc):
    s = pc - RT
    if s in NAMES: return NAMES[s]
    return "sub_%X" % s if 0x400000 < s < 0x600000 else hex(pc)

def main():
    path = sys.argv[1]
    before = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    after = int(sys.argv[3]) if len(sys.argv) > 3 else 120
    rows = []
    rx = re.compile(r"HIT (\d+) pc=([0-9a-f]+) vcpu(\d+) x0=([0-9a-f]+) x1=([0-9a-f]+) x2=([0-9a-f]+) x30=([0-9a-f]+)")
    for line in open(path, errors="replace"):
        m = rx.match(line)
        if not m: continue
        n, pc, vcpu, x0, x1, x2, x30 = m.groups()
        rows.append((int(n), int(pc, 16), int(vcpu), int(x0, 16), int(x1, 16), int(x2, 16), int(x30, 16)))
    print("rows", len(rows))
    cnt = collections.Counter(name(r[1]) for r in rows)
    print("by name:", dict(cnt.most_common()))
    # find marker index (STRB_C5E or disp30x)
    marks = [i for i, r in enumerate(rows) if name(r[1]) in ("STRB_C5E", "disp30x")]
    print("marks at", marks[:10])
    if marks:
        i0 = marks[0]
        lo, hi = max(0, i0 - before), min(len(rows), i0 + after)
        for r in rows[lo:hi]:
            n, pc, vcpu, x0, x1, x2, x30 = r
            nm = name(pc)
            extra = ""
            if nm.startswith("post") or nm.startswith("rawpost"):
                extra = " %s bits=%s" % (OBJ.get(x0, hex(x0)), hex(x1))
            elif nm == "disploop":
                extra = " obj=%s mask=%s" % (OBJ.get(x0 - 0x48, hex(x0 - 0x48)), hex(x1) if x1 else "")
            elif nm in ("disp28x", "disp30x", "h2010"):
                extra = " ev=%s" % hex(x0)
            elif nm.startswith("setC") or nm.startswith("STRB") or nm in ("ev287", "ev288"):
                extra = " from=%s" % name(x30)
            elif nm.startswith("f4D") or nm.startswith("notify"):
                extra = " from=%s x1=%s" % (name(x30), hex(x1))
            tag = "<<<" if nm in ("STRB_C5E", "STRB_C5F", "disp30x") else ""
            print("%6d v%d %-11s%s%s" % (n, vcpu, nm, extra, tag))

main()
