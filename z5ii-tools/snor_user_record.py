#!/usr/bin/env python3
"""Z5II: write the SNOR setting store records (0x10 and 0x57) into SNOR_USER.

The firmware's own settings journal lives in the SNOR record store:

  record 0x10, bank 0 at SNOR 0x45e00000 (file 0x480000)
  record 0x10, bank 1 at SNOR 0x461e0000 (file 0x860000)
  record 0x57, bank 0 at SNOR 0x46c20000 (file 0x12a0000)

Record 0x10 is the settings block store: `[u32 block][u32 len][payload]`
4-byte aligned for 154 blocks, then an `ENDM` trailer and a u32 sequence
number (bank 0 -> 0, bank 1 -> 1); the bytes after the trailer must be
erased 0xFF (sub_4C29A6C / sub_4C29644 scan rule).  Record 0x57 (len
0x317f0) is the second record the loader validates in sub_4EA10CC
(`MEMORY[0xA03EBCA94] == 0x317f0` plus the version comparison); without it
the whole settings record is rejected and A03D34710 stays 0.

The block table in 0x10 is 154 blocks; block 2..7 are six copies of the
DSID group-2 field array and block 10 is `DSC\0` (group 5).  Five settings
are written:

  block 2..7  +0x24  release_category      = 1   (continuous release, 0x6000209)
  block 2..7  +0x28  selftimer_flag        = 0   (0x600020a)
  block 2..7  +0x2c  continuous_submode    = 2   (CH+, 0x600020b)
  block 10    +0x20  RawAdBits             = 0   (12-bit, 0x6000508)
  block 10    +0x1e4 SilentPhotography     = 1   (0x6000579)

All six copies 2..7 must carry the same value: the boot-time DSID field
copy (sub_4F6DDD8 -> sub_4F705E4 -> sub_4E9DC18 -> sub_4EA0890) copies
field 0 to field (mode+2) for the six blocks, so patching only block 2 lets
a later field copy clobber it.

The block payload blob is the firmware's own default settings area (the
same 0x18638-byte block stream it builds when the record is rejected),
captured once; the record-0x57 blob is the record the firmware's own
power-off save left in SNOR (its data are the DSID/settings store for the
"0x57" record).  Setting the five fields in the blob is the only declared
change.

This is declared synthetic input: the image the firmware boots with gets
its settings store from here, not from a camera dump.
"""
import base64
import hashlib
import struct
import sys
import zlib
from pathlib import Path

SNOR_SIZE = 0x2680000
SNOR_BASE = 0x45980000

REC_STORE_PRIMARY = 0x45e00000 - SNOR_BASE      # file 0x480000
REC_STORE_BACKUP = 0x461e0000 - SNOR_BASE       # file 0x860000
REC57_STORE = 0x46c20000 - SNOR_BASE            # file 0x12a0000
REC57_LEN = 0x40000

BLOCK_COUNT = 154
BLOCK_RECORD_OFFSETS = (2, 3, 4, 5, 6, 7)

# 154 u32 block lengths (zlib+b64), the 0x18638-byte settings blob, and
# the 0x40000-byte record-0x57 store.
LENS_B64 = """eNorYGJgmMDAwPAAB54BxBbMQDVM2HEGEBcwYMcOtgwMGxgZGA4wYccXQHYwY8caQLkfzNjxChxYQoKBQQBktikDwwuQ+UCs
APIDK9CtvAwMASC3ANU5SAPVQv3mwQBRgw0HAPV0AM0wYIC4hwOo3wRIs4DYQGzADREHhV8CA8RMA6heCSRzbgAVCwBpBqB+
BwbseFjIsUDksWEAr8M7hQ=="""

SETTINGS_B64 = """eNrtnc9vnEcZx+d93921ndSxW0Nw1FZYtGqSilZb1wk5gMh6vfWubO9aGzuQXtJDkFoh0h6QKFIEKxSqCiEUCSFx4MCxBw4c
OVZwgJ7gyAlFSJbIf4C4LDPZd+zxZOb9sbv2vrY/H/nR++77Y96ZZ57vzLs7r+e98UkgZoQQH4VCPJLLxx77rbQbkTwmdNv7
0j4Sbrv5LSH+GAjxeei2f6hrRG67Ivf9N3LbZx5bXBRiXqV9TYj/qPSlLakylGVeZ4XYVnmRx918UR4bl60pBse4bFue86lM
oyoG+ZmW56/IZUmtS6ueH2xX/ntPDNKsxucuGun8Ux48L5dCnn9TuO1U7CsN9jvNgd48Jy20til6vd6+RVG0v8+V7I3gYPmx
GFgaL1uf1bmL8brrfHO/DCEhQ0lU4s/fjPNTMSwvj0sDGxdntXzBkOUT1B/lo3yZCHLsM9vqB8b2nxrbIuucyDDXteztuljt
1kanLZf3UvLoYykDp+m4NEJHf6t8/2TK3bUHjnr31UM5Xl7ynKfr9J5xrC+tyJFvM35K1jWPE53nTxcGyx9GMnvhH0KVyVHW
Q6OsYdwm2Ot9aV8Y5b4g71xnrGPUcu1W3akrc5uy7wYDC4xrLwXpbUIetJ988RimxNWssa7uLc/FlodozJ+nrO1mvoIhfKf7
BluXpoUJ5Y4ceUxq2wPHurlUaa07+jwxxPUF8Ug8nsB4FBOMx3PEI/FI+0g8Eo/EI/FIPBKPhYpHs66z/DZylISW9S37wrKy
Zc/48jBjz29/CH4TnP7zXJSM37qGacNcMflkyn881+N6ea4HAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABwWhh2zgjm
NT3MuObg1PNp+lDz0Ohp0UtGHap5N7aDw3NVj2M+EHuuGXNeG9c8MypP5rwr5hwoc1ba5jztrvnabew5RvWyubmeWIaeKoe0
h9J+Fn825yfpObYlWdHTC3vimbntXfMb67rScaS8+NKQbYiun7eN9Ilf4vcsx684gvgV4mDuKuKX+KX9JX6JX+KX+CV+iV/i
96jjN7Bi1tz+wFjXMb4oDr/GTd+/TnviYxz3zMOUP3KUJ+nVc0mvpAsS4t/0gdZZOfbR36y6SLu+Xv4pXn/kycNXpb0q7cvS
LhpafkfaK3FdqPdDrUq7LO1rCXlXeb6asn/G4VtfTKnz2lZ7qNOascr8erx+KUOMBEa5vx3rQpf7nFHujbjcb8TlNstolseM
6dCRp7JRr3q7cMTLq3G+VF1ckPZanKepeN/FuC70OdMJ+puz2uSSEcMLhi/V/K7mua24XO14WXNo8BWjTLqOXHXXPz9Yfz9O
3HwfWZDQF0UpGjOtbC3tvCp+ZNRN6NAj+kbf6Bt9nxR9C/SNvtE3/Tf6Rt/oG32jb/SNvtE3+kbfBdN3njEGrZcpuaEs7eXg
YCwpUuNf0i4FyWMUl61tVzJct+TJsznmsODQkI7RRWNds2ps+4qx3rWOLTv8aV/jchw39hiP/jxjrK/Ey5qjfFcT2li7bP8T
vz/0/jutE5Vf/Y7AqTiWzqf42LZKhvFL33sMw4S236fVSS9LVrxsOMbIXNuEo287znf53Zb2ndjM9byEjjHlAN2je3SP7tE9
ukf36B7do3t0j+7RPbpH9+ge3aN7dH8ide+LE3vsweRxaTDeouJxPdbFemxfNz67/Jfm1x9Iux8vsxxv13PFOmc6NqWZi578
mOclpWlu+zBhn2/7RUdb6WvvQscxatxNjX29aG3LQ9p47TjJOm7lqlPbl5Uc171mnP9jY30xY8yYbb5rfdiYSdqnxgf/PZvf
r+gUnaJTdIpO0Sk6RafoFJ2iU3SKTtEpOkWn6BSdCmvMYsGIh7Jh9udA+J8/BwAAAAAAAMj73b6IhCLbM1Ku7+ausiXNSzCM
D2ZOoE8B4GwRCv+cL/q53FJK++X7HDquBQCj0W5tdNp33712d/mu9xg1LvD29eV7b13/xvcy3eP1+/0g+Ozzoxo/uP/B9z+8
fwz3o0GOdI6inO26qhexJRm5HFGO88dZHt//leSuq9ruTifpgP6Q1vNY0dP7e7hXv7VTa6/Vums+n6jjfikOXnRh5yVv3oqe
XiD26u3G7k63timSfGK/+GPUMhQ5vT9He/XbrduttQTtqPQejblei5zeX2ScbHXanXqz29lquBvDtNjMe+2ip7dV2atvd7pS
O62dNO342rZhY72o6X1S2qtvyib2Vr223UA7T+2v0ifvbNZ2REp78nDM9Vrk9H4l++K1bqO2leKTn4jBC5ceiGwvnPpFShmK
nF4wrdrYbrvVXs/VF49ahiKnF06rNnZbpGnHbtdHLUOR04ukT27tytvYO/hEW0n5pLO12ujmu2ezr9nPWYYip1eeVm1sbasm
8Im2ioqT1majXW+M1Mb2x9wmTjK9KemT1c1Grd4kTrRNq764Ie9k683OZqtOnEibUX3xbreR1hefJZ+cU21so93aGvH+pD/m
vnOS6Z2XPtnp3Bn5nu00+eQ51e80tls1zyBgFp/Y11bt3c9HKMOk05t92u/sNgQ+2bcL0ifdxprAJwc2p/qdVnsDnxzYvPRJ
vVnr1jvP/nAfZuyLXd+1Ruk7J53e89In693adrO100jyyaOM9dAbw33npNN7QbWxrXate2c82umNoe+cdHoLSju17mqnjU+0
fUn6hEc7AAAAAE4E5jPkrvmLk/7/Rj8Od6W5uX41x890PTHco3pFTy+YNx9zOuyVIKNPxvFYUpHSm50fPL7iixHtk4cOn49S
r0VO74L0iW9OfltjJ+JZYaPtcLYh3Va9ubTTaTeW3E+8mb/ljOsZrCKn9+v4ma4lx0ORdkPxMCXI8gq7qOntVNRYWGP7aZhY
fjmrPtmt8LsKAECBiMThufs+Nr4/6fufOc99mz1npO/7lU5f3SdWhHt+xYrjnjCYoD90ns2laWY5AmvpK2OW++Ok+8/gCK47
jF+iFH+Y+RvmHj/MYWbcmvGbpTxJ72tKync4RHwGE9hv10voiRXf/mAMebA1H6XkIUrJw0n9XWoU8zGT8frLdHMAZ4bf9fv9
e7gBAAAAoBD0AeDMQgtY+AYZnwAAAAAAAAAAAAAAAAAAAMDE+dfUcy9lPTbIuL1affPpny8d9X9bSfOAFH3/qeMIC/rG9Wsr
K9dXEBoAAAAAwBmEJ+YL89UMLJ5MBfvuNv+5w/ePHtW33lyu7q8vVz+ong0/Rcccq9OEJgAAAAAAHAOnZV5RAAAAAAAAAAAA
AAAAAAAAAAAAgOPi/wkz/j0="""

REC57_B64 = """eNrt2t1u41QCwHE3HUqGYYbhQ9oV2ote7r7C3rmOaSwSO3Kd0fY9uOACjaJVQSu0QpW44Xnggktu9zH2DYJdJmLI5LOOyPH0
95PO1cBJc2r72P73/385jR5HUfRlPX54EkV//dvq8a9P14xo//9n+DICAAACEE+rYtO/z+85ZmtG6PP90ouiqyrOB3E5WLcm
zX/333r8px43K36WfX+20Oc7qUeeTqsyHkWb1mTxef8+0HcIeb4fT6PoRfYiG2w4d5r5bg/8ew15vp/qMS7yIhmWxTj941qc
7Hju7PvZoc83PouiSVHW505WbTt31l3b7nushzrfN4+iaFRfYq+SeJI6d+7Gz/WafDaKq2jL9eTmwL/XkOf7ruf+DACgCxbv
T/4+HF3+Y8f3J/MW73ZCn+/k+evPxX9clZMd1+QQz7Ehzff0+W/PO+uOkXXPO21/ryHP96xekzJLhudVkafnq98avP4e61DP
sSHP9/2r5+LzFS+Wls+dmy3rvu+xHup81VkUDdJ0cneYLK3LQ12Tab0m8yV2YrgfXVAX1AV1QV1QF9QFdcGQ5tMFAQC6QRfU
BXVBXVAX1AV1QegeXVAX1AV1QV1QF9QFdcGQ5tMFAQC6QRfUBXVBXVAX1AV1QegeXVAX1AV1QV1QF9QFdcGQ5tMFAQC6QRfU
BXVBXVAX1AV1QegeXVAX1AV1QV1QF9QFdcGQ5tMFAQC6QRfUBXVBXVAX1AV1QegeXVAX1AV1QV1QF9QFdcGQ5tMFAQC6QRfU
BXVBXVAX1AV1QeieQZnG4y3vIl/W46tXY7bDefvtlutByPOd9Jt7uDLP8suNa7LcmNp+h5Dn6/WbtjHZeBytu29s8x1Cnu+0
XpOraf34c21NFuNRsybF+CItN6/J7ZbPnO/5HUKe751+c42Nx3FkTRbjrDlOslGaJ2mra+z8wNfEY873br0mF6M0ToaOk8Xo
N3txOorzZFiMssRxUo/HzV48LdNte/FDWpP3mmtsmmfjlvcn8wPvncec70m9JlVx3fqe7W1ak/ebfSedZKv24t6Oa7L82c31
7usW3+HY8z2923emK68nD3VNntVrUqar/+Lvoa7JB82+k+WfW5Pfx/N6TZJhXCbFm38w29txL171rNVm7zz2fB/Wa3JZxpNh
VqWb1uR2x9/D7AD3ncee76PmGpvlcXl9mHNndoC989jzfdycO3F5UeTWZDE+6XsfDehKupKupCtZE11JV9KVdCVdSVfSlXQl
XUlX0pV0JV1JV9KVdCVdSVcCdCVdSVfSlXQlXUlX0pV0JV1JV9KVdCVdSVfSlXQlXUlX0pV0JV1JVwLQlXQlXUlX0pV0JV1J
V9KVdCVdSVfSlXQlXUlX0pV0JV1JV9KVdCUAXUlX0pV0JV1JV9KVdCVdSVfSlXQlXUlX0pV0JV1JV9KVdCVdSVcC0JV0JV1J
V9KVdCVdSVfSlXQlXUlX0pV0JV1JV9KVdCVdSVfSlXQlgLdJPK2KTf8+v+eYrRmhz/dLvVleVXE+iMvBPs/5sy3v+bf9LCHP
d1KPPJ1W5Zu35RvfkbX9DiHP9+NpFL3IXmSDPTtE2+8Q8nw/RU3rzYtkWBbjpaeVkx3PnX0/O/T5xmdN6y3rcyertp07665t
9z3WQ53vm0dRNKovsVdJPEmdO3fj53pNPhvF1bb3yzcH/r2GPN93PfdnAABdUGbJ8Lwq8vR89ZPP68/ih7oXD3m+71/d25+v
eDhefi6+2fJ+a9/n2FDnq86avzFKJ3eHydK6PNQ1mdZrMl/iagLAn0kX1AV1QV1QF9QFdUFdMKT5dEEAgG7QBXVBXVAXBKB7
dEFdUBfUBXVBXVAX1AVDmk8XBADoBl1QF9QFdUEAukcX1AV1QV1QF9QFdUFdMKT5dEEAgG7QBXVBXVAXBKB7dEFdUBfUBXVB
XVAX1AVDmk8XBADoBl1QF9QFdUEAukcX1AV1QV1QF9QFdUFdMKT5dEEAgG7QBXVBXVAXBKB7BmUajzf8e7OfvazHV6/GbIc9
79ste2nI8530m7ZR5ll+uXFNlhtT2+8Q8ny9ftM2JhuPo8U90uvvydt+h5DnO63X5GqaD+Jra7IYj5o1KcYXabl5TW63fOZ8
z+8Q8nzv9JtrbDyOI2uyGGfNcZKN0jxJW11j5we+Jh5zvnfrNbkYpXEydJwsRr/Zi9NRnCfDYpQljpN6PG724mmZbtuLH9Ka
vNdcY9M8G7e8P5kfeO885nxP6jWpiuvW92xv05q83+w76SRbtRf3dlyT5c9urndft/gOx57v6d2+M115PXmoa/KsXpMyXf0X
fw91TT5o9p0s/9ya/D6e12uSDOMyKd78g9nejnvxqmetNnvnsef7sF6TyzKeDLMq3bQmtzv+HmYHuO889nwfNdfYLI/L68Oc
O7MD7J3Hnu/j5tyJy4sityaL8Unf+2hAV9KVdCVdyZroSrqSrqQr6Uq6kq6kK+lKupKupCvpSrqSrqQr6Uq6EqAr6Uq6kq6k
K+lKupKupCvpSrqSrqQr6Uq6kq6kK+lKupKupCvpSroSgK6kK+lKupKupCvpSrqSrqQr6Uq6kq6kK+lKupKupCvpSrqSrqQr
AehKupKupCvpSrqSrqQr6Uq6kq6kK+lKupKupCvpSrqSrqQr6Uq6EoCupCvpSrqSrqQr6Uq6kq6kK+lKupKupCvpSrqSrqQr
6Uq6kq6kKwEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA0H1zAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAaGH6v39+keaD8a/Nvonp"""


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def build_record10(settings, lens):
    """Build the record-0x10 stream (block list + ENDM trailer)."""
    out = bytearray()
    pos = 0
    for i in range(BLOCK_COUNT):
        ln = lens[i]
        out += struct.pack("<II", i, ln)
        out += settings[pos:pos + ln]
        out += bytes([0]) * ((-ln) % 4)
        pos += ln
    if pos != len(settings):
        sys.exit("block lengths do not add up to the settings blob")
    return bytes(out)


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__.splitlines()[0] + "\nusage: snor_user_record.py "
                 "<snor_in.bin> <snor_out.bin>")
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    if src.resolve() == dst.resolve():
        sys.exit("refusing to overwrite the input; give a different output path")
    data = bytearray(src.read_bytes())
    if len(data) != SNOR_SIZE:
        sys.exit("input must be the 0x%x-byte SNOR_USER image" % SNOR_SIZE)

    lens = list(struct.unpack("<%dI" % BLOCK_COUNT,
                              zlib.decompress(base64.b64decode(LENS_B64))))
    settings = bytearray(zlib.decompress(base64.b64decode(SETTINGS_B64)))
    rec57 = zlib.decompress(base64.b64decode(REC57_B64))
    if len(settings) != sum(lens) or len(rec57) != REC57_LEN:
        sys.exit("embedded blob size mismatch")
    if struct.unpack_from("<I", rec57, 0)[0] != 0x317f0:
        sys.exit("record 0x57 blob lacks the 0x317f0 header")

    # offsets inside the settings blob
    starts = []
    pos = 0
    for ln in lens:
        starts.append(pos)
        pos += ln

    # declared settings: block 2..7 +0x24/0x28/0x2c, block 10 +0x20/+0x1e4
    for b in BLOCK_RECORD_OFFSETS:
        struct.pack_into("<I", settings, starts[b] + 0x24, 1)   # release_category
        struct.pack_into("<I", settings, starts[b] + 0x28, 0)   # selftimer_flag
        struct.pack_into("<I", settings, starts[b] + 0x2c, 2)   # continuous_submode (CH+)
    struct.pack_into("<I", settings, starts[10] + 0x20, 0)      # RawAdBits (12-bit)
    struct.pack_into("<I", settings, starts[10] + 0x1e4, 1)     # SilentPhotography

    stream = build_record10(settings, lens)
    endm = b"ENDM"

    for bank, (base, seq) in enumerate(((REC_STORE_PRIMARY, 0),
                                        (REC_STORE_BACKUP, 1))):
        data[base:base + len(stream) + 8] = stream + endm + struct.pack("<I", seq)
        # erased-NOR tail after the (partial) next erase page
        data[base + len(stream) + 8:base + len(stream) + 8 + 0x1000] = b"\xff" * 0x1000
        print("wrote record 0x10 bank %d at %#x (%d bytes, ENDM seq %d)"
              % (bank, base, len(stream), seq))

    data[REC57_STORE:REC57_STORE + REC57_LEN] = rec57
    print("wrote record 0x57 at %#x (%d bytes)" % (REC57_STORE, REC57_LEN))

    dst.write_bytes(bytes(data))
    print("in  sha256 %s" % sha(src))
    print("out sha256 %s" % sha(dst))
    print("classification: synthetic record store (declared settings block "
          "fields + firmware-saved record 0x57), not recovered calibration")


if __name__ == "__main__":
    main()
