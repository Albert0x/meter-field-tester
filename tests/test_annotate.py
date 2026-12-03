from dlt645_tester.protocol.frame import parse_frame, hexs
from dlt645_tester.protocol.codes import Version
from dlt645_tester.protocol.annotate import annotate

A = "000012345678"


def seg(hexstr, v=Version.V2007, req=None):
    f = parse_frame(bytes.fromhex(hexstr)).frame
    return [(hexs(s.raw), s.meaning) for s in annotate(f, v, req)]


def test_tx_read():
    assert seg("FEFEFEFE6878563412000068110433343435C916") == [
        ("FE FE FE FE", "前导唤醒字节"), ("68", "帧起始"),
        ("78 56 34 12 00 00", "地址 = 000012345678（低字节在前）"), ("68", "帧起始"),
        ("11", "控制码：主站请求 · 读数据"), ("04", "数据长度 4 字节"),
        ("33 34 34 35", "数据标识（减33H → 00 01 01 02，倒序 → 02 01 01 00「A相电压」）"),
        ("C9", "校验和 ✓"), ("16", "帧结束")]


def test_rx_read_ok():
    s = seg("FEFEFEFE68785634120000689106333434353455D416", req=A)
    assert s[0] == ("FE FE FE FE", "前导字节")
    assert s[2] == ("78 56 34 12 00 00", "地址 = 000012345678 ✓ 与请求一致")
    assert s[4] == ("91", "控制码：从站应答 · 正常 · 无后续帧 · 读数据")
    assert s[6] == ("33 34 34 35", "数据标识 02 01 01 00「A相电压」")
    assert s[7] == ("34 55", "数据（减33H → 01 22，倒序 → 2201，格式 XXX.X → 220.1 V）")


def test_rx_abnormal():
    s = seg("FEFEFEFE6878563412000068D10135EB16", req=A)
    assert s[4] == ("D1", "控制码：从站应答 · 异常 · 读数据")
    assert s[6] == ("35", "错误信息字（减33H → 02 = Bit1 无请求数据）")


def test_address_mismatch():
    s = seg("FEFEFEFE68785634120000689106333434353455D416", req="000012345679")
    assert s[2][1] == "地址 = 000012345678 ✗ 与请求不符（请求 000012345679）"


def test_read_address_req_and_resp():
    assert seg("FEFEFEFE68AAAAAAAAAAAA681300DF16")[2][1] == "地址 = AA AA AA AA AA AA（通配地址）"
    s = seg("FEFEFEFE68785634120000689306AB8967453333C316", req="AAAAAAAAAAAA")
    assert s[2][1] == "地址 = 000012345678（电表实际地址）"
    assert s[6][1] == "通信地址（减33H → 78 56 34 12 00 00）= 000012345678"


def test_follow_request():
    s = seg("FEFEFEFE6878563412000068120536373337340616")
    assert s[7] == ("34", "帧序号 1")


def test_1997():
    v = Version.V1997
    s = seg("FEFEFEFE6878563412000068010243C3ED16", v)
    assert s[4][1] == "控制码：主站请求 · 1997 · 读数据"
    assert s[6][1] == "数据标识（减33H → 10 90，倒序 → 90 10「当前正向有功总电能」）"
    s = seg("FEFEFEFE6878563412000068810643C39A7856340D16", v, A)
    assert s[7][1] == "数据（减33H → 67 45 23 01，倒序 → 01234567，格式 XXXXXX.XX → 12345.67 kWh）"
