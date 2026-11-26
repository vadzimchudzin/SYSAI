"""Haiwell Happy .gpc container: read and write.

Format (reverse engineered from HaiwellHappy V2.2.13, see docs/opo/HAIWELL_GPC_FORMAT.md):

    0x000  b0 b0 "HaiWell"             magic, 9 bytes
    0x009  u32 LE                      total file size
    0x00d  00
    0x00e  32-byte header H            + CRC16/MODBUS (LE) at 0x02e
             H[8:12]   format version (02 02 0d 40 = V2.2 current)
             H[12:14]  00, S1 block count (u8)
             H[14]     S1 tail length
             H[15:24]  S2, S3, S4: u16 LE block count + u8 tail length each
    0x030  256-byte record R           + CRC16 at 0x130
    0x132  32-byte record P            + CRC16 at 0x152
    0x154  sections S1..S4, each cut into 64-byte blocks, every block
           followed by its CRC16/MODBUS (LE); the last block of a section is
           zero padded to 64 bytes. "tail" is the number of used bytes in the
           last block (64 when it is full).
    end    trailer (opaque, copied as is)

Sections, as the app names its temp files when it opens a project:
    S1  ~hclset~    hardware / module configuration (binary)
    S2  ~tilset~    the program itself (binary instruction stream)
    S3  ~tvarzset~  zlib -> project info (UTF-16LE strings: name, dates, ...)
    S4  ~tvarzset~  zlib -> symbol / comment table (UTF-16LE)
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

MAGIC = b"\xb0\xb0HaiWell"
BLOCK = 64
HDR_OFF, HDR_LEN = 0x0E, 32
R_OFF, R_LEN = 0x30, 256
P_OFF, P_LEN = 0x132, 32
DATA_OFF = 0x154
SECTION_NAMES = ("hardware", "program", "project_info", "symbols")


def crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _crc(data: bytes) -> bytes:
    return struct.pack("<H", crc16_modbus(data))


class GpcError(ValueError):
    pass


@dataclass
class Gpc:
    header: bytearray
    record: bytes
    params: bytes
    sections: list = field(default_factory=list)  # 4 x bytes, exact lengths
    trailer: bytes = b""

    @property
    def version(self) -> str:
        return self.header[8:12].hex(" ")

    def section(self, name: str) -> bytes:
        return self.sections[SECTION_NAMES.index(name)]

    def decoded(self, name: str) -> bytes:
        raw = self.section(name)
        return zlib.decompress(raw) if raw[:1] == b"\x78" else raw

    def set_section(self, name: str, data: bytes, compress: bool | None = None) -> None:
        i = SECTION_NAMES.index(name)
        if compress is None:
            compress = self.sections[i][:1] == b"\x78"
        self.sections[i] = zlib.compress(data, 9) if compress else bytes(data)


def _table(h: bytes) -> list:
    if h[12] != 0:
        raise GpcError("unexpected section table layout")
    out = [(h[13], h[14])]
    for k in range(3):
        n, tail = struct.unpack_from("<HB", h, 15 + 3 * k)
        out.append((n, tail))
    return out


def loads(buf: bytes) -> Gpc:
    if buf[:9] != MAGIC:
        raise GpcError("not a Haiwell .gpc file")
    if struct.unpack_from("<I", buf, 9)[0] != len(buf):
        raise GpcError("size field does not match the file length")
    h = buf[HDR_OFF:HDR_OFF + HDR_LEN]
    if _crc(h) != buf[HDR_OFF + HDR_LEN:HDR_OFF + HDR_LEN + 2]:
        raise GpcError("header CRC mismatch")
    if h[8:10] != b"\x02\x02":
        raise GpcError(f"unsupported format version {h[8:12].hex(' ')} (old V1 projects: open and re-save in Happy V2)")
    r = buf[R_OFF:R_OFF + R_LEN]
    p = buf[P_OFF:P_OFF + P_LEN]
    if _crc(r) != buf[R_OFF + R_LEN:R_OFF + R_LEN + 2] or _crc(p) != buf[P_OFF + P_LEN:P_OFF + P_LEN + 2]:
        raise GpcError("record CRC mismatch")
    pos = DATA_OFF
    sections = []
    for n, tail in _table(h):
        data = bytearray()
        for b in range(n):
            blk = buf[pos:pos + BLOCK]
            if _crc(blk) != buf[pos + BLOCK:pos + BLOCK + 2]:
                raise GpcError(f"block CRC mismatch at 0x{pos:x}")
            data += blk
            pos += BLOCK + 2
        if n:
            data = data[:(n - 1) * BLOCK + tail]
        sections.append(bytes(data))
    return Gpc(bytearray(h), r, p, sections, buf[pos:])


def load(path) -> Gpc:
    with open(path, "rb") as f:
        return loads(f.read())


def dumps(g: Gpc) -> bytes:
    h = bytearray(g.header)
    body = bytearray()
    entries = []
    for data in g.sections:
        n = (len(data) + BLOCK - 1) // BLOCK
        tail = len(data) - (n - 1) * BLOCK if n else 0
        entries.append((n, tail))
        padded = bytes(data) + b"\0" * (n * BLOCK - len(data))
        for k in range(n):
            blk = padded[k * BLOCK:(k + 1) * BLOCK]
            body += blk + _crc(blk)
    n1, t1 = entries[0]
    if n1 > 255:
        raise GpcError("hardware section too large")
    h[12], h[13], h[14] = 0, n1, t1
    for k, (n, tail) in enumerate(entries[1:]):
        struct.pack_into("<HB", h, 15 + 3 * k, n, tail)
    out = bytearray(MAGIC + b"\0\0\0\0\0")
    out += h + _crc(h)
    out += g.record + _crc(g.record)
    out += g.params + _crc(g.params)
    out += body + g.trailer
    struct.pack_into("<I", out, 9, len(out))
    return bytes(out)


def dump(g: Gpc, path) -> None:
    with open(path, "wb") as f:
        f.write(dumps(g))


def summary(g: Gpc) -> dict:
    info = {"version": g.version, "sections": {}}
    for name, raw in zip(SECTION_NAMES, g.sections):
        entry = {"stored_bytes": len(raw), "compressed": raw[:1] == b"\x78"}
        if entry["compressed"]:
            entry["bytes"] = len(zlib.decompress(raw))
        info["sections"][name] = entry
    return info
