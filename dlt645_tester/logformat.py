"""日志条目 → 文本行；会话日志文件（设计 §5.9）。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .protocol.frame import hexs
from .session import LogEntry

__all__ = ["format_entry", "FileLog"]

ALIGN_MAX = len(hexs(bytes(8)))


def format_entry(entry: LogEntry, detailed: bool = True) -> list[str]:
    t = entry.time
    lines = [f"{t:%H:%M:%S}.{t.microsecond // 1000:03d}  {entry.summary}"]
    if entry.raw:
        lines.append("  " + hexs(entry.raw))
    if not detailed:
        return lines
    if entry.segments:
        # 对齐宽度最多按 8 字节（23 个字符）计；更长的片段不参与对齐，避免把含义列推得很远
        align = min(max(len(hexs(s.raw)) for s in entry.segments), ALIGN_MAX)
        last = len(entry.segments) - 1
        for i, seg in enumerate(entry.segments):
            branch = "└" if i == last else "├"
            text = hexs(seg.raw)
            column = text.ljust(align + 2) if len(text) <= align else text + "  "
            lines.append(f"  {branch} " + column + seg.meaning)
    if entry.note:
        lines.append("  " + entry.note)
    return lines


class FileLog:
    def __init__(self, directory: Path, now: datetime | None = None):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / f"{(now or datetime.now()):%Y%m%d-%H%M%S}.log"
        self._file = open(self.path, "a", encoding="utf-8", newline="\n")

    def write(self, entry: LogEntry) -> None:
        if self._file is None:
            return
        self._file.write("\n".join(format_entry(entry, True)) + "\n")
        self._file.flush()

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
