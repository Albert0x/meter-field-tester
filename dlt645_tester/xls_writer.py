"""最小 .xls（Excel 97-2003 / BIFF8）写出器，只用标准库。

只支持本工具导出 EdgeLink 点表所需的最小子集：多个工作表、字符串单元格、数字单元格，无格式。
EdgeLink Studio 的点表导入/导出用的是 .xls（NPOI HSSF），项目约定不新增运行时依赖，故自写。
结构：OLE2 复合文档（512 字节扇区，单个 Workbook 流，≥4096 字节以避开 mini stream）
     + BIFF8 记录（全局区 BOF/CODEPAGE/WINDOW1/FONT/XF/STYLE/BOUNDSHEET/SST/EOF，每个工作表 BOF…EOF）。
"""
from __future__ import annotations

import struct
from pathlib import Path

__all__ = ["Workbook"]

_CELL_XF = 15          # 前 15 个是样式 XF，第 16 个（索引 15）是默认单元格 XF
_SST_LIMIT = 8224      # 单条 BIFF 记录数据部分上限


def _rec(rid: int, data: bytes) -> bytes:
    return struct.pack("<HH", rid, len(data)) + data


def _bof(dt: int) -> bytes:
    return _rec(0x0809, struct.pack("<HHHHII", 0x0600, dt, 0x0DBB, 0x07CC, 0, 0x06))


def _ustr8(s: str) -> bytes:
    """BOUNDSHEET 用：1 字节长度 + 标志 + UTF-16LE。"""
    return struct.pack("<BB", len(s), 1) + s.encode("utf-16-le")


class _Sheet:
    def __init__(self, name: str):
        if not name or len(name) > 31 or any(c in name for c in "[]:*?/\\"):
            raise ValueError(f"工作表名不合法：{name!r}")
        self.name = name
        self.cells: dict[tuple[int, int], str | float] = {}

    def write(self, row: int, col: int, value: str | float | int) -> None:
        if not (0 <= row < 65536 and 0 <= col < 256):
            raise ValueError("超出 .xls 行列范围")
        self.cells[(row, col)] = value if isinstance(value, str) else float(value)


class Workbook:
    def __init__(self):
        self.sheets: list[_Sheet] = []

    def add_sheet(self, name: str) -> _Sheet:
        if any(s.name == name for s in self.sheets):
            raise ValueError(f"工作表重名：{name}")
        sh = _Sheet(name)
        self.sheets.append(sh)
        return sh

    # ---------- BIFF8 ----------
    def _sst(self) -> tuple[bytes, dict[str, int]]:
        index: dict[str, int] = {}
        total = 0
        for sh in self.sheets:
            for v in sh.cells.values():
                if isinstance(v, str):
                    total += 1
                    index.setdefault(v, len(index))
        chunks, cur = [], struct.pack("<II", total, len(index))
        for s in index:                       # 字符串整条放进同一记录，不跨 CONTINUE 拆分
            enc = struct.pack("<HB", len(s), 1) + s.encode("utf-16-le")
            if len(cur) + len(enc) > _SST_LIMIT:
                chunks.append(cur)
                cur = b""
            cur += enc
        chunks.append(cur)
        out = _rec(0x00FC, chunks[0]) + b"".join(_rec(0x003C, c) for c in chunks[1:])
        return out, index

    def _sheet_stream(self, sh: _Sheet, sst: dict[str, int], first: bool) -> bytes:
        rows = max((r for r, _ in sh.cells), default=-1) + 1
        cols = max((c for _, c in sh.cells), default=-1) + 1
        out = [_bof(0x0010), _rec(0x0200, struct.pack("<IIHHH", 0, rows, 0, cols, 0))]
        out.append(_rec(0x023E, struct.pack("<HHHIHHI", 0x06B6 if first else 0x00B6, 0, 0, 0x40, 0, 0, 0)))
        for (r, c), v in sorted(sh.cells.items()):
            if isinstance(v, str):
                out.append(_rec(0x00FD, struct.pack("<HHHI", r, c, _CELL_XF, sst[v])))
            else:
                out.append(_rec(0x0203, struct.pack("<HHHd", r, c, _CELL_XF, v)))
        out.append(_rec(0x000A, b""))
        return b"".join(out)

    def _biff(self) -> bytes:
        if not self.sheets:
            raise ValueError("至少需要一个工作表")
        sst, index = self._sst()
        font = _rec(0x0031, struct.pack("<HHHHHBBBB", 200, 0, 0x7FFF, 400, 0, 0, 0, 0, 0)
                    + struct.pack("<BB", 5, 0) + b"Arial")
        style_xf = _rec(0x00E0, struct.pack("<HHHBBBBIIH", 0, 0, 0xFFF5, 0x20, 0, 0, 0, 0, 0, 0x20C0))
        cell_xf = _rec(0x00E0, struct.pack("<HHHBBBBIIH", 0, 0, 0x0001, 0x20, 0, 0, 0xF8, 0, 0, 0x20C0))
        head = b"".join([
            _bof(0x0005),
            _rec(0x0042, struct.pack("<H", 1200)),                                   # CODEPAGE UTF-16
            _rec(0x003D, struct.pack("<HHHHHHHHH", 0x01E0, 0x005A, 0x3FCF, 0x2A4E, 0x38, 0, 0, 1, 0x258)),
            font * 4,                                                                 # FONT 0-3（4 号保留不用）
            style_xf * 15, cell_xf,
            _rec(0x0293, struct.pack("<HBB", 0x8000, 0, 0xFF)),                      # STYLE Normal
        ])
        names = [_ustr8(sh.name) for sh in self.sheets]
        bs_len = sum(4 + 6 + len(n) for n in names)
        tail = sst + _rec(0x000A, b"")
        offset = len(head) + bs_len + len(tail)
        bounds, streams = [], []
        for i, (sh, nm) in enumerate(zip(self.sheets, names)):
            bounds.append(_rec(0x0085, struct.pack("<IBB", offset, 0, 0) + nm))
            s = self._sheet_stream(sh, index, i == 0)
            streams.append(s)
            offset += len(s)
        return head + b"".join(bounds) + tail + b"".join(streams)

    # ---------- OLE2 复合文档 ----------
    def to_bytes(self) -> bytes:
        wb = self._biff()
        size = len(wb)
        wb = wb.ljust(max(4096, -(-size // 512) * 512), b"\0")
        n_wb = len(wb) // 512
        n_fat = 1
        while (n_wb + 1 + n_fat) > n_fat * 128:
            n_fat += 1
        if n_fat > 109:
            raise ValueError("文件过大")
        dir_sec = n_wb
        fat_start = n_wb + 1
        end, free, fatsect = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD
        fat = [i + 1 for i in range(n_wb - 1)] + [end, end] + [fatsect] * n_fat
        fat += [free] * (n_fat * 128 - len(fat))

        def entry(name: str, typ: int, child: int, start: int, sz: int) -> bytes:
            nm = (name.encode("utf-16-le") + b"\0\0") if name else b""
            return (nm.ljust(64, b"\0") + struct.pack("<HBBIII", len(nm), typ, 1 if typ else 0,
                                                       free, free, child)
                    + b"\0" * 16 + b"\0" * 4 + b"\0" * 16 + struct.pack("<III", start, sz, 0))

        directory = (entry("Root Entry", 5, 1, end, 0) + entry("Workbook", 2, free, 0, len(wb))
                     + entry("", 0, free, 0, 0) * 2)
        header = (bytes.fromhex("D0CF11E0A1B11AE1") + b"\0" * 16
                  + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 6
                  + struct.pack("<IIIIIIIII", 0, n_fat, dir_sec, 0, 4096, end, 0, end, 0)
                  + struct.pack("<109I", *([fat_start + i for i in range(n_fat)] + [free] * (109 - n_fat))))
        return header + wb + directory + struct.pack(f"<{len(fat)}I", *fat)

    def save(self, path: Path | str) -> None:
        Path(path).write_bytes(self.to_bytes())
