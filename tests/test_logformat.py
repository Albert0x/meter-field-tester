from datetime import datetime
from dlt645_tester.logformat import format_entry, FileLog
from dlt645_tester.protocol.annotate import annotate
from dlt645_tester.protocol.codes import Version
from dlt645_tester.protocol.frame import build_read_2007, parse_frame
from dlt645_tester.session import LogEntry

T = datetime(2026, 12, 3, 14, 3, 21, 512000)
raw = build_read_2007("000012345678", 0x02010100)
E = LogEntry(T, "tx", "→ 发送  读数据「A相电压」 表号 000012345678", raw,
             tuple(annotate(parse_frame(raw).frame, Version.V2007)))


def test_detailed():
    lines = format_entry(E)
    assert lines[0] == "14:03:21.512  → 发送  读数据「A相电压」 表号 000012345678"
    assert lines[1] == "  FE FE FE FE 68 78 56 34 12 00 00 68 11 04 33 34 34 35 C9 16"
    assert lines[2] == "  ├ " + "FE FE FE FE".ljust(19) + "前导唤醒字节"
    assert lines[-1] == "  └ " + "16".ljust(19) + "帧结束"
    assert len(lines) == 11


def test_long_segment_does_not_push_alignment():
    from dlt645_tester.protocol.annotate import Segment
    long_seg = Segment(bytes(16), "数据片段")
    e = LogEntry(T, "rx", "x", b"\x68", (Segment(b"\x68", "帧起始"), long_seg, Segment(b"\x16", "帧结束")))
    lines = format_entry(e)
    assert lines[2] == "  ├ " + "68".ljust(25) + "帧起始"
    assert lines[3] == "  ├ " + " ".join(["00"] * 16) + "  数据片段"


def test_compact():
    assert len(format_entry(E, detailed=False)) == 2


def test_file_log(tmp_path):
    log = FileLog(tmp_path / "logs", now=datetime(2026, 12, 3, 14, 3, 21))
    log.write(E)
    log.close()
    assert log.path.name == "20261203-140321.log"
    assert "前导唤醒字节" in log.path.read_text(encoding="utf-8")
