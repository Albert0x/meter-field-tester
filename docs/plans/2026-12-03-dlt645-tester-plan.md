# DL/T 645-2007 电表现场测试工具 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用 Python + PySide6 做一个 Windows 桌面工具，经 USB 转 RS485 连接现场电表，验证电表是否支持 DL/T 645-2007、485 通信线是否接对，并实时显示带逐字段含义的报文日志。

**Architecture:** 纯 Python 的协议层（组帧/解帧/解码/逐字段注释，无 I/O）+ 可替换的传输层（pyserial 串口、内置模拟电表）+ 会话层（请求应答、超时重试、后续帧、诊断分类）+ 检查流程层（一键检查、1997 试探、试波特率）+ PySide6 界面（串口 I/O 全部在 QThread 工作线程中）。

**Tech Stack:** Python 3.13、PySide6 6.11、pyserial 3.5、pytest 9（均已安装，不装其他包）。

**Spec:** `dlt645-tester/docs/specs/2026-12-03-dlt645-tester-design.md`（下文"设计 §x"）。规格书原文：`DLT 645-2007 多功能电能表通信协议.pdf`。

**工作目录：** 所有路径相对 `c:\Users\zlee\Desktop\aaaaaa\dlt645-tester\`；所有命令在该目录下执行。

## Global Constraints

- 只允许四个组帧函数：2007 的 11H、12H、13H，1997 的 01H。不得出现任何写入/控制命令的组帧代码（设计 §2 反目标）。
- 串口参数：8 数据位、偶校验、1 停止位（8E1）；缺省 2400bps。
- 应答超时缺省 1000ms，字节间超时 500ms（固定），失败重试缺省 1 次；界面可调超时和重试（设计 §5.3、§5.8 草图）。
- 前导 4 个 FE；数据域发送加 33H、接收减 33H；地址与多字节数据低字节在前；CS = 从第一个 68 到 CS 前所有字节和 mod 256。
- 字节显示一律大写十六进制、空格分隔，如 `FE FE 68`。
- 界面、日志、提示文字全部中文；窗口标题 `DL/T 645-2007 电表测试工具`。
- 会话日志：每次打开串口在 `logs/` 下新建 `YYYYMMDD-HHMMSS.log`（UTF-8，详细格式，实时追加）。
- 不引入新依赖；测试用 `python -m pytest`。
- 代码标识符用英文，用户可见文字用中文。

## Review Focus

1. **转换器在检查中途被拔出** → 不崩溃；界面提示"串口已断开"并回到未打开状态。测试：Task 9 `test_disconnect_mid_check`。
2. **表号输入带空格、不足 12 位、含字母、超过 12 位** → 空格去掉、左补 0；非法输入给出中文错误而不是异常。测试：Task 1 `test_normalize_address`，Task 9 `test_bad_address_text`。
3. **应答字节分多次到达**（低波特率下每次 read 只拿到 1 字节）→ 仍拼成一帧。测试：Task 6 `test_chunked_reply`。
4. **帧前有上电噪声等杂散字节**（如 `00 FF`）→ 仍能识别帧。测试：Task 1 `test_parse_skips_noise`。
5. **手动数据标识的各种写法**（带空格、无空格、`0x` 前缀、小写、长度不对）→ 能接受的接受，不能接受的给出中文错误。测试：Task 2 `test_parse_di_text`。

---

## 文件结构

```
dlt645-tester/
  .gitignore                      logs/ __pycache__/ .pytest_cache/
  run.bat                         双击启动
  dlt645_tester/
    __init__.py
    __main__.py                   启动入口
    protocol/__init__.py
    protocol/frame.py             地址、加减33H、校验、组帧、解帧
    protocol/codes.py             版本枚举、控制码解释、错误信息字解释
    protocol/catalog.py           数据项目录、DI 文本解析/格式化
    protocol/decode.py            数据值解码（BCD/符号位/日期/ASCII/数据块）
    protocol/annotate.py          帧 → 逐字段（字节片段 + 含义）
    transport/__init__.py
    transport/base.py             Transport 抽象类、TransportError
    transport/serial_transport.py pyserial 实现、列出串口
    transport/sim_transport.py    模拟电表（四种情形）
    session.py                    请求应答引擎、日志条目、诊断结果
    checks.py                     一键检查、1997 试探、试波特率、结论
    logformat.py                  日志条目 → 文本行；会话日志文件
    gui/__init__.py
    gui/worker.py                 QThread 工作对象
    gui/log_view.py               报文日志控件
    gui/data_view.py              数据项结果表
    gui/main_window.py            主窗口
  tests/
    test_frame.py  test_codes_catalog.py  test_decode.py  test_annotate.py
    test_transport.py  test_session.py  test_checks.py  test_logformat.py
    test_worker.py  test_gui_smoke.py
```

依赖方向：`protocol` ← `transport` ← `session` ← `checks` ← `gui`；`logformat` 只依赖 `protocol` 与 `session` 的数据类。

---

### Task 1: 项目骨架与帧层

**Files:**
- Create: `.gitignore`, `dlt645_tester/__init__.py`, `dlt645_tester/protocol/__init__.py`, `dlt645_tester/protocol/frame.py`
- Test: `tests/test_frame.py`

**Interfaces:**
- Produces（`dlt645_tester/protocol/frame.py`）：
  ```python
  PREAMBLE: bytes = b"\xFE" * 4
  WILDCARD_ADDRESS: str = "AAAAAAAAAAAA"
  def normalize_address(text: str) -> str          # 去空格，1–12 位数字，左补 0 到 12 位；否则 ValueError（中文消息）
  def encode_address(address: str) -> bytes        # 12 位字符串 → 6 字节，低字节在前（bytes.fromhex(address)[::-1]）
  def decode_address(raw: bytes) -> str            # 6 字节 → 12 位大写字符串（反转后 hex）
  def add33(data: bytes) -> bytes
  def sub33(data: bytes) -> bytes
  def checksum(data: bytes) -> int
  def hexs(data: bytes) -> str                     # "FE FE 68"
  def build_frame(address: str, control: int, data: bytes = b"", preamble: bool = True) -> bytes
      # data 为未加 33H 的明文；len(data) > 200 → ValueError
  def build_read_2007(address: str, di: int) -> bytes
  def build_read_follow_2007(address: str, di: int, seq: int) -> bytes
  def build_read_address_2007() -> bytes
  def build_read_1997(address: str, di: int) -> bytes        # di 为 2 字节，如 0x9010
  class ParseStatus(Enum): OK, INCOMPLETE, NO_FRAME, CHECKSUM_ERROR, BAD_STRUCTURE
  @dataclass(frozen=True)
  class Frame:
      preamble: bytes      # 紧挨第一个 68 之前的连续 FE
      raw: bytes           # 从第一个 68 到 16（含）
      address: str
      control: int
      data: bytes          # 已减 33H
      @property
      def data_wire(self) -> bytes   # 线路上的数据域（未减 33H）
  @dataclass(frozen=True)
  class ParseResult:
      status: ParseStatus
      frame: Frame | None
      consumed: int        # OK 时为帧结束位置；其他为 0
      leading: bytes       # 第一个 68 之前的所有字节
      detail: str          # 失败原因中文描述；OK 时为 ""
  def parse_frame(buf: bytes) -> ParseResult
  ```

`parse_frame` 判定顺序（决定行为，照此实现）：
1. 找第一个 `68`，其前所有字节为 `leading`。找不到：`leading` 中有非 FE 字节 → `NO_FRAME`，detail `"未找到帧起始符 68"`；否则 `INCOMPLETE`。
2. 从 68 起不足 10 字节 → `INCOMPLETE`。
3. 第 8 字节（偏移 7）不是 68 → `BAD_STRUCTURE`，detail `f"第 8 字节应为 68，收到 {b:02X}"`。
4. L = 偏移 9；从 68 起不足 `12 + L` 字节 → `INCOMPLETE`。
5. CS 不符 → `CHECKSUM_ERROR`，detail `f"校验和错误：计算 {calc:02X}，收到 {got:02X}"`。
6. 结束符不是 16 → `BAD_STRUCTURE`，detail `f"帧结束符应为 16，收到 {b:02X}"`。
7. 否则 `OK`，`consumed = 68 的位置 + 12 + L`。

- [ ] **Step 1: 初始化仓库**（仅当用户同意使用 git）：`git init`，创建 `.gitignore`（内容：`logs/`、`__pycache__/`、`.pytest_cache/`）。

- [ ] **Step 2: 写失败测试 `tests/test_frame.py`**

```python
import pytest
from dlt645_tester.protocol.frame import *

A = "000012345678"
RX = bytes.fromhex("FEFEFEFE68785634120000689106333434353455D416")

def test_build_read_2007_matches_spec_example():
    assert hexs(build_read_2007(A, 0x02010100)) == "FE FE FE FE 68 78 56 34 12 00 00 68 11 04 33 34 34 35 C9 16"

def test_build_read_address():
    assert hexs(build_read_address_2007()) == "FE FE FE FE 68 AA AA AA AA AA AA 68 13 00 DF 16"

def test_build_read_follow():
    assert hexs(build_read_follow_2007(A, 0x04000403, 1)) == "FE FE FE FE 68 78 56 34 12 00 00 68 12 05 36 37 33 37 34 06 16"

def test_build_read_1997():
    assert hexs(build_read_1997(A, 0x9010)) == "FE FE FE FE 68 78 56 34 12 00 00 68 01 02 43 C3 ED 16"
    assert hexs(build_read_1997(WILDCARD_ADDRESS, 0x9010)) == "FE FE FE FE 68 AA AA AA AA AA AA 68 01 02 43 C3 D5 16"

def test_build_frame_rejects_long_data():
    with pytest.raises(ValueError):
        build_frame(A, 0x11, bytes(201))

def test_normalize_address():
    assert normalize_address("12345678") == A
    assert normalize_address(" 0000 1234 5678 ") == A
    for bad in ["", "   ", "1234567890123", "12A4"]:
        with pytest.raises(ValueError):
            normalize_address(bad)

def test_address_roundtrip():
    assert encode_address(A) == bytes.fromhex("785634120000")
    assert decode_address(bytes.fromhex("785634120000")) == A

def test_parse_ok_with_preamble():
    r = parse_frame(RX)
    assert r.status is ParseStatus.OK
    assert r.frame.address == A and r.frame.control == 0x91
    assert r.frame.data == bytes.fromhex("000101020122")
    assert r.frame.preamble == PREAMBLE and r.consumed == len(RX)

def test_parse_ok_without_preamble():
    r = parse_frame(RX[4:])
    assert r.status is ParseStatus.OK and r.frame.preamble == b""

def test_parse_skips_noise():
    r = parse_frame(b"\x00\xFF" + RX)
    assert r.status is ParseStatus.OK
    assert r.leading == b"\x00\xFF" + PREAMBLE and r.frame.preamble == PREAMBLE

def test_parse_incomplete():
    for buf in [b"", b"\xFE\xFE", RX[:-3]]:
        assert parse_frame(buf).status is ParseStatus.INCOMPLETE

def test_parse_checksum_error():
    bad = RX[:-2] + b"\xD5\x16"
    r = parse_frame(bad)
    assert r.status is ParseStatus.CHECKSUM_ERROR
    assert r.detail == "校验和错误：计算 D4，收到 D5"

def test_parse_bad_structure():
    assert parse_frame(RX[:11] + b"\x00" + RX[12:]).status is ParseStatus.BAD_STRUCTURE
    assert parse_frame(RX[:-1] + b"\x17").status is ParseStatus.BAD_STRUCTURE

def test_parse_no_frame():
    r = parse_frame(b"\x12\x34\x56")
    assert r.status is ParseStatus.NO_FRAME and r.detail == "未找到帧起始符 68"
```

- [ ] **Step 3: 运行确认失败** — `python -m pytest tests/test_frame.py -v`，预期：ImportError / 全部 FAIL。
- [ ] **Step 4: 实现 `frame.py`**（按上面 Interfaces 与判定顺序）。
- [ ] **Step 5: 运行确认通过** — `python -m pytest tests/test_frame.py -v`，预期：全部 PASS。
- [ ] **Step 6: 提交** — `git add -A && git commit -m "feat: DL/T645 帧层（组帧/解帧/地址/校验）"`

---

### Task 2: 控制码解释与数据项目录

**Files:**
- Create: `dlt645_tester/protocol/codes.py`, `dlt645_tester/protocol/catalog.py`
- Test: `tests/test_codes_catalog.py`

**Interfaces:**
- Consumes：无。
- Produces（`codes.py`）：
  ```python
  class Version(Enum): V2007 = "2007"; V1997 = "1997"
  @dataclass(frozen=True)
  class ControlInfo: from_slave: bool; abnormal: bool; has_follow: bool; func: int; func_name: str
  def explain_control(control: int, version: Version) -> ControlInfo
  def describe_control(control: int, version: Version) -> str
  def explain_err(err: int) -> list[tuple[int, str]]      # [(位号, 含义)]，按位号升序
  ```
  - 2007 功能码名（设计 §5.2 / 规格书 5.2.3）：08 广播校时、11 读数据、12 读后续数据、13 读通信地址、14 写数据、15 写通信地址、16 冻结命令、17 更改通信速率、18 修改密码、19 最大需量清零、1A 电表清零、1B 事件清零。1997 只收录 01 读数据。未知 → `f"功能码 {func:02X}H"`。（这些名称只用于解释收到的帧，不对应任何组帧函数。）
  - ERR 位：0 其他错误、1 无请求数据、2 密码错/未授权、3 通信速率不能更改、4 年时区数超、5 日时段数超、6 费率数超、7 保留。
  - `describe_control` 格式：主站 `"主站请求 · " + ["1997 · "] + 功能名`；从站 `"从站应答 · " + ("异常" | "正常 · 有后续帧" | "正常 · 无后续帧") + " · " + ["1997 · "] + 功能名`。
- Produces（`catalog.py`）：
  ```python
  @dataclass(frozen=True)
  class DataItem:
      di: int; name: str; group: str; pattern: str; length: int
      unit: str = ""; signed: bool = False; version: Version = Version.V2007; count: int = 1
      # length = 每个子项字节数；count = 数据块子项个数
  CHECK_ITEMS: tuple[DataItem, ...]   # 一键检查顺序，18 项
  MANUAL_ITEMS: tuple[DataItem, ...]
  ADDRESS_ITEM: DataItem              # 04 00 04 01 通信地址（也在 MANUAL_ITEMS 中）
  PROBE_1997: DataItem                # 0x9010 当前正向有功总电能，XXXXXX.XX，4，kWh，V1997，group "电能"
  def find_item(di: int, version: Version = Version.V2007) -> DataItem | None
  def format_di(di: int, version: Version = Version.V2007) -> str    # "02 01 01 00" / "90 10"
  def parse_di_text(text: str) -> int
      # 去首尾空白、可选 0x/0X 前缀、去所有空格；须恰为 8 位十六进制
      # 否则 ValueError("数据标识应为 4 字节（8 位十六进制）")
  ```

`CHECK_ITEMS`（顺序、名称、格式照抄设计 §5.4，pattern 中 X/N 为数字位）：

| DI | name | group | pattern | length | unit | signed |
|---|---|---|---|---|---|---|
| 04000402 | 表号 | 表信息 | NNNNNNNNNNNN | 6 | | |
| 04000101 | 日期及星期 | 表信息 | YYMMDDWW | 4 | | |
| 04000102 | 时间 | 表信息 | hhmmss | 3 | | |
| 02010100/0200/0300 | A相电压/B相电压/C相电压 | 电压 | XXX.X | 2 | V | |
| 02020100/0200/0300 | A相电流/B相电流/C相电流 | 电流 | XXX.XXX | 3 | A | ✓ |
| 02030000/0100/0200/0300 | 瞬时总有功功率/瞬时A相有功功率/瞬时B相有功功率/瞬时C相有功功率 | 功率 | XX.XXXX | 3 | kW | ✓ |
| 02060000 | 总功率因数 | 功率 | X.XXX | 2 | | ✓ |
| 02800002 | 电网频率 | 功率 | XX.XX | 2 | Hz | |
| 00000000 | (当前)组合有功总电能 | 电能 | XXXXXX.XX | 4 | kWh | ✓ |
| 00010000 | (当前)正向有功总电能 | 电能 | XXXXXX.XX | 4 | kWh | |
| 00020000 | (当前)反向有功总电能 | 电能 | XXXXXX.XX | 4 | kWh | |

`MANUAL_ITEMS`（group 均为 "手动读取"）：02060100/0200/0300 A/B/C相功率因数（X.XXX，2，signed）；02040000 瞬时总无功功率（XX.XXXX，3，kvar，signed）；02050000 瞬时总视在功率（XX.XXXX，3，kVA，signed）；0201FF00 电压数据块（XXX.X，2，V，count 3）；0202FF00 电流数据块（XXX.XXX，3，A，signed，count 3）；0203FF00 瞬时有功功率数据块（XX.XXXX，3，kW，signed，count 4）；04000401 通信地址（NNNNNNNNNNNN，6）；ASCII 项 pattern 为 `"ASCII"`：04000403 资产管理编码 32、04000404 额定电压 6、04000405 额定电流/基本电流 6、04000406 最大电流 6、0400040B 电表型号 10、0400040C 生产日期 10、0400040D 协议版本号 16。

- [ ] **Step 1: 写失败测试 `tests/test_codes_catalog.py`**

```python
import pytest
from dlt645_tester.protocol.codes import *
from dlt645_tester.protocol.catalog import *

V7, V9 = Version.V2007, Version.V1997

@pytest.mark.parametrize("c,v,text", [
    (0x11, V7, "主站请求 · 读数据"),
    (0x91, V7, "从站应答 · 正常 · 无后续帧 · 读数据"),
    (0xB1, V7, "从站应答 · 正常 · 有后续帧 · 读数据"),
    (0xD1, V7, "从站应答 · 异常 · 读数据"),
    (0x93, V7, "从站应答 · 正常 · 无后续帧 · 读通信地址"),
    (0x01, V9, "主站请求 · 1997 · 读数据"),
    (0x81, V9, "从站应答 · 正常 · 无后续帧 · 1997 · 读数据"),
    (0xC1, V9, "从站应答 · 异常 · 1997 · 读数据"),
])
def test_describe_control(c, v, text):
    assert describe_control(c, v) == text

def test_explain_err():
    assert explain_err(0x02) == [(1, "无请求数据")]
    assert explain_err(0x05) == [(0, "其他错误"), (2, "密码错/未授权")]
    assert explain_err(0x80) == [(7, "保留")]
    assert explain_err(0x00) == []

def test_check_items():
    assert len(CHECK_ITEMS) == 18
    assert len({i.di for i in CHECK_ITEMS}) == 18
    assert [i.group for i in CHECK_ITEMS[:4]] == ["表信息", "表信息", "表信息", "电压"]

def test_patterns_match_lengths():
    for item in CHECK_ITEMS + MANUAL_ITEMS + (PROBE_1997,):
        if item.pattern != "ASCII":
            assert sum(ch.isalpha() for ch in item.pattern) == item.length * 2, item.name

def test_find_and_format():
    assert find_item(0x02010100).name == "A相电压"
    assert find_item(0x9010, V9) is PROBE_1997
    assert find_item(0x12345678) is None
    assert format_di(0x02010100) == "02 01 01 00"
    assert format_di(0x9010, V9) == "90 10"

def test_parse_di_text():
    for ok in ["02 01 01 00", "02010100", "0x02010100", "0X02010100", " 02 01 01 00 "]:
        assert parse_di_text(ok) == 0x02010100
    assert parse_di_text("0400040b") == 0x0400040B
    for bad in ["", "020101", "0201010000", "02 01 01 0G"]:
        with pytest.raises(ValueError, match="数据标识应为 4 字节"):
            parse_di_text(bad)
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_codes_catalog.py -v`，预期 FAIL。
- [ ] **Step 3: 实现 `codes.py` 与 `catalog.py`**。
- [ ] **Step 4: 运行确认通过** — 同上命令，预期全部 PASS。
- [ ] **Step 5: 提交** — `git add -A && git commit -m "feat: 控制码/错误字解释与数据项目录"`

---

### Task 3: 数据值解码

**Files:**
- Create: `dlt645_tester/protocol/decode.py`
- Test: `tests/test_decode.py`

**Interfaces:**
- Consumes：`DataItem`（Task 2）、`hexs`（Task 1）。
- Produces：
  ```python
  @dataclass(frozen=True)
  class Decoded:
      text: str                                   # 显示用，如 "220.1 V"
      value: float | str | tuple[float, ...] | None
      ok: bool
      steps: str                                  # 日志用推导过程（从"倒序"开始，不含"减33H"部分）
  def decode_value(item: DataItem, payload: bytes) -> Decoded   # payload = DI 之后、已减 33H 的数据
  ```

规则（设计 §5.4）：
- 数字类：倒序 → 十六进制串；signed 时最高字节最高位为符号位，取出后清零；每个半字节须 0–9，否则 `ok=False`、`text=f"非 BCD 数据（{hexs(payload)}）"`；按 pattern 中 `.` 的位置插小数点，去掉整数部分多余前导 0（至少留一个 0），保留全部小数位；`text` = 数值 + (" " + unit 若有)。
- `steps` 格式：`f"倒序 → {digits}，格式 {pattern} → {text}"`；signed 且为负时在中间加 `"，最高位为符号位（负）"`；digits 为倒序后的原始十六进制串（含符号位，如 `801234`）。
- `NNNNNNNNNNNN`：text/value 为 12 位字符串。`YYMMDDWW`：`"2026-12-03 星期四"`（WW 0=星期日…6=星期六）。`hhmmss`：`"14:03:21"`。日期时间类 steps：`f"倒序 → {digits}，格式 {pattern} → {text}"`。
- ASCII：倒序后按 ASCII 解码，去首尾空格与 `\x00`；steps `f"倒序 → ASCII → {text}"`。
- 数据块（count > 1）：按 length 切分逐项解码；value 为 tuple；text 用 `" / "` 连接各项 text；steps `f"按 {length} 字节切分为 {k} 项 → {text}"`。
- 长度不符（单项：≠ length；数据块：不是 length 整数倍）：`ok=False`，`text=f"长度不符：应为 {length} 字节，收到 {n} 字节（{hexs(payload)}）"`。
- `ok=False` 时 `value=None`，`steps=text`。

- [ ] **Step 1: 写失败测试 `tests/test_decode.py`**

```python
import pytest
from dlt645_tester.protocol.catalog import find_item, PROBE_1997
from dlt645_tester.protocol.decode import decode_value

def d(di, hexstr):
    return decode_value(find_item(di), bytes.fromhex(hexstr))

@pytest.mark.parametrize("di,payload,text,value", [
    (0x02010100, "0122", "220.1 V", 220.1),
    (0x02020100, "341280", "-1.234 A", -1.234),
    (0x02030000, "238100", "0.8123 kW", 0.8123),
    (0x02060000, "8709", "0.987", 0.987),
    (0x02060000, "0000", "0.000", 0.0),
    (0x02800002, "0150", "50.01 Hz", 50.01),
    (0x00000000, "67452301", "12345.67 kWh", 12345.67),
    (0x00000000, "34120080", "-12.34 kWh", -12.34),
    (0x00010000, "00000000", "0.00 kWh", 0.0),
    (0x04000402, "785634120000", "000012345678", "000012345678"),
    (0x04000101, "04031226", "2026-12-03 星期四", "2026-12-03 星期四"),
    (0x04000102, "210314", "14:03:21", "14:03:21"),
])
def test_decode(di, payload, text, value):
    r = d(di, payload)
    assert r.ok and r.text == text and r.value == value

def test_steps():
    assert d(0x02010100, "0122").steps == "倒序 → 2201，格式 XXX.X → 220.1 V"
    assert d(0x02020100, "341280").steps == "倒序 → 801234，最高位为符号位（负），格式 XXX.XXX → -1.234 A"

def test_ascii():
    r = decode_value(find_item(0x0400040B), (b"DTSD341" + b"\x00" * 3)[::-1])
    assert r.ok and r.text == "DTSD341"

def test_block():
    r = d(0x0201FF00, "012298211322")
    assert r.value == (220.1, 219.8, 221.3)
    assert r.text == "220.1 V / 219.8 V / 221.3 V"

def test_non_bcd():
    r = d(0x02010100, "AB22")
    assert not r.ok and r.value is None and r.text == "非 BCD 数据（AB 22）"

def test_length_mismatch():
    r = d(0x02010100, "01")
    assert not r.ok and r.text == "长度不符：应为 2 字节，收到 1 字节（01）"

def test_probe_1997():
    assert decode_value(PROBE_1997, bytes.fromhex("67452301")).text == "12345.67 kWh"
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_decode.py -v`。
- [ ] **Step 3: 实现 `decode.py`**（浮点值用 `float(带小数点的字符串)`，避免二进制误差导致断言失败）。
- [ ] **Step 4: 运行确认通过**。
- [ ] **Step 5: 提交** — `git add -A && git commit -m "feat: 数据值解码"`

---

### Task 4: 逐字段注释

**Files:**
- Create: `dlt645_tester/protocol/annotate.py`
- Test: `tests/test_annotate.py`

**Interfaces:**
- Consumes：`Frame`, `hexs`, `WILDCARD_ADDRESS`（Task 1）；`Version`, `explain_control`, `describe_control`, `explain_err`（Task 2）；`find_item`, `format_di`（Task 2）；`decode_value`（Task 3）。
- Produces：
  ```python
  @dataclass(frozen=True)
  class Segment: raw: bytes; meaning: str
  def annotate(frame: Frame, version: Version, request_address: str | None = None) -> list[Segment]
  ```

片段顺序与含义文字（设计 §5.9 示例为准）：
1. 前导（`frame.preamble` 非空才有）：主站帧 `"前导唤醒字节"`，从站帧 `"前导字节"`。
2. `68` → `"帧起始"`。
3. 地址：通配 → `"地址 = AA AA AA AA AA AA（通配地址）"`；主站帧或 `request_address is None` → `f"地址 = {addr}（低字节在前）"`；从站帧且请求为通配地址 → `f"地址 = {addr}（电表实际地址）"`；从站帧且一致 → `f"地址 = {addr} ✓ 与请求一致"`；不一致 → `f"地址 = {addr} ✗ 与请求不符（请求 {req}）"`。
4. `68` → `"帧起始"`。
5. 控制码 → `"控制码：" + describe_control(...)`。
6. L → `f"数据长度 {L} 字节"`。
7. 数据域（L=0 时省略；以下 `w` 为线路字节、`p` 为减 33H 后字节，DI 字节数：2007 为 4、1997 为 2）：
   - 主站读数据/读后续：DI 段 `f"数据标识（减33H → {hexs(p_di)}，倒序 → {format_di}「{name}」）"`（未收录时不带「」）；读后续另有 SEQ 段 `f"帧序号 {seq}"`。
   - 从站异常（D6=1）：ERR 段 `f"错误信息字（减33H → {err:02X} = " + "、".join(f"Bit{b} {t}") + "）"`。
   - 从站读通信地址应答（功能码 13）：`f"通信地址（减33H → {hexs(p)}）= {decode_address(p)}"`。
   - 从站读数据正常：DI 段 `f"数据标识 {format_di}「{name}」"`；数据段：无后续帧且为读数据（91H/81H）且已收录 → `f"数据（减33H → {hexs(p_data)}，{decoded.steps}）"`；已收录但解码失败 → `f"数据（减33H → {hexs}）：{decoded.text}"`；未收录 → `f"数据（减33H → {hexs}）：未收录的数据项，按原始字节显示"`；有后续帧或读后续应答（B1/92/B2）→ `f"数据片段（减33H → {hexs}），收齐全部后续帧后拼接解码"`；读后续应答末字节另成 SEQ 段 `f"帧序号 {seq}"`。
8. CS → `"校验和 ✓"`（只注释 OK 帧）。
9. `16` → `"帧结束"`。

- [ ] **Step 1: 写失败测试 `tests/test_annotate.py`**

```python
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
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_annotate.py -v`。
- [ ] **Step 3: 实现 `annotate.py`**。
- [ ] **Step 4: 运行确认通过**；再跑全部 `python -m pytest -q`。
- [ ] **Step 5: 提交** — `git add -A && git commit -m "feat: 报文逐字段注释"`

---

### Task 5: 传输层（串口 + 模拟电表）

**Files:**
- Create: `dlt645_tester/transport/__init__.py`, `transport/base.py`, `transport/serial_transport.py`, `transport/sim_transport.py`
- Test: `tests/test_transport.py`

**Interfaces:**
- Consumes：Task 1 帧函数；Task 2 `find_item`；Task 3 不需要。
- Produces（`base.py`）：
  ```python
  class TransportError(Exception): ...
  class Transport(ABC):
      def open(self) -> None; def close(self) -> None
      @property is_open -> bool
      def write(self, data: bytes) -> None
      def read(self, timeout: float) -> bytes        # 最多等 timeout 秒拿到至少 1 字节，返回当前可读的全部字节；超时返回 b""
      def reset_input(self) -> None
      @property baudrate -> int
      def set_baudrate(self, baud: int) -> None
      @property name -> str
      def describe(self) -> str                      # f"{self.name} {self.baudrate} 8E1"（基类实现）
  ```
- Produces（`serial_transport.py`）：
  ```python
  def list_ports() -> list[tuple[str, str]]          # [(device, f"{device} - {description}")]
  class SerialTransport(Transport):
      def __init__(self, port: str, baudrate: int = 2400)
  ```
  pyserial：`bytesize=8, parity=PARITY_EVEN, stopbits=1`；`read`：设 `timeout` 后 `read(1)`，有字节再 `read(in_waiting)`。所有 `serial.SerialException`/`OSError` 转为 `TransportError(f"串口已断开或无法访问：{e}")`。
- Produces（`sim_transport.py`）：
  ```python
  class SimScenario(Enum):
      THREE_PHASE_2007 = "2007 三相表"; SINGLE_PHASE_2007 = "2007 单相表"
      METER_1997 = "1997 旧表"; SILENT = "无应答"
  class SimTransport(Transport):
      def __init__(self, scenario=SimScenario.THREE_PHASE_2007, *, address="000012345678",
                   meter_baud: int | None = None, baudrate: int = 2400, echo=False, garble=False,
                   chunk_size=0, delay=0.0, fail_after_writes: int | None = None,
                   reply_address: str | None = None)
  GARBLE_BYTES: bytes = bytes.fromhex("007F80F00F")
  ```
  行为：
  - `name = f"模拟电表（{scenario.value}）"`；`meter_baud` 缺省：METER_1997 为 1200，其余 2400。
  - `write`：已写次数达到 `fail_after_writes` → `TransportError("串口已断开或无法访问：模拟断开")`；`echo` → 先把请求原样放入接收队列；`baudrate != meter_baud` → 不应答；`garble` → 放入 `GARBLE_BYTES` 代替应答；否则按情形应答。应答字节在写入后 `delay` 秒才可读。
  - `read`：无可读字节时等待至可读或 `timeout` 到期；`chunk_size > 0` 时每次最多返回 `chunk_size` 字节。
  - 2007 情形：只应答地址等于 `address` 的请求（13H 只应答通配地址）；`reply_address` 设定时应答任意地址并在应答中使用 `reply_address`。11H：已知 DI → 91H（`DI + 数值`）；单相表的 B/C 相项（02010200、02010300、02020200、02020300、02030200、02030300、02060200、02060300）和所有数据块 → D1H ERR=02；未知 DI → D1H ERR=02。04000403 → B1H 带前 16 字节，随后 12H SEQ=1 → 92H 带剩余 16 字节 + SEQ。其他 12H → D2H ERR=02。01H → 不应答。
  - METER_1997：只应答 01H（含通配地址）：9010 → 81H，数据 `67 45 23 01`；其他 DI → C1H ERR=02；其余命令不应答。
  - SILENT：从不应答（`echo` 仍生效）。
  - 模拟数值：电压 220.1/219.8/221.3；电流 1.234/1.198/1.305；有功 总 0.8123、A 0.2701、B 0.2632、C 0.2790；功率因数 总及各相 0.987；无功 0.1234；视在 0.8216；频率 50.01；组合有功 12345.67、正向 12340.12、反向 5.55；表号与通信地址 = `address`；日期时间取 `datetime.now()`；资产管理编码 `"SIM-ASSET-0001"`（补 `\x00` 至 32 字节，线上倒序）；额定电压 `"220V"`、额定电流 `"5(60)A"`、最大电流 `"60A"`、电表型号 `"SIM-645"`、生产日期 `"2026-01-01"`、协议版本号 `"DL/T645-2007"`（均补 `\x00` 至规定长度、倒序）；三相表数据块为对应各项拼接。用 `build_frame(..., preamble=True)` 组应答帧。

- [ ] **Step 1: 写失败测试 `tests/test_transport.py`**

```python
import pytest
from dlt645_tester.protocol.frame import *
from dlt645_tester.transport.base import TransportError
from dlt645_tester.transport.serial_transport import SerialTransport, list_ports
from dlt645_tester.transport.sim_transport import SimTransport, SimScenario, GARBLE_BYTES

A = "000012345678"
def ask(t, req):
    t.write(req); return t.read(0.05)

def opened(**kw):
    t = SimTransport(**kw); t.open(); return t

def test_three_phase_voltage():
    assert hexs(ask(opened(), build_read_2007(A, 0x02010100))) == \
        "FE FE FE FE 68 78 56 34 12 00 00 68 91 06 33 34 34 35 34 55 D4 16"

def test_single_phase_b_unsupported():
    f = parse_frame(ask(opened(scenario=SimScenario.SINGLE_PHASE_2007), build_read_2007(A, 0x02010200))).frame
    assert f.control == 0xD1 and f.data == b"\x02"

def test_meter_1997_needs_1200():
    t = opened(scenario=SimScenario.METER_1997)
    assert ask(t, build_read_1997(A, 0x9010)) == b""
    t.set_baudrate(1200)
    assert hexs(ask(t, build_read_1997(A, 0x9010))) == \
        "FE FE FE FE 68 78 56 34 12 00 00 68 81 06 43 C3 9A 78 56 34 0D 16"

def test_echo_and_chunks():
    req = build_read_2007(A, 0x02010100)
    t = opened(echo=True)
    assert ask(t, req).startswith(req)
    t = opened(chunk_size=1)
    t.write(req)
    assert len(t.read(0.05)) == 1

def test_garble_and_wrong_address():
    assert ask(opened(garble=True), build_read_2007(A, 0x02010100)) == GARBLE_BYTES
    assert ask(opened(), build_read_2007("000099999999", 0x02010100)) == b""

def test_follow_frames():
    t = opened()
    f1 = parse_frame(ask(t, build_read_2007(A, 0x04000403))).frame
    assert f1.control == 0xB1 and len(f1.data) == 4 + 16
    f2 = parse_frame(ask(t, build_read_follow_2007(A, 0x04000403, 1))).frame
    assert f2.control == 0x92 and f2.data[-1] == 1

def test_disconnect():
    with pytest.raises(TransportError):
        opened(fail_after_writes=0).write(b"\x00")

def test_serial_open_missing_port():
    assert isinstance(list_ports(), list)
    with pytest.raises(TransportError):
        SerialTransport("COM_DOES_NOT_EXIST").open()
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_transport.py -v`。
- [ ] **Step 3: 实现 `base.py`、`serial_transport.py`、`sim_transport.py`**。
- [ ] **Step 4: 运行确认通过**。
- [ ] **Step 5: 提交** — `git add -A && git commit -m "feat: 串口与模拟电表传输层"`

---

### Task 6: 会话层（请求应答引擎）

**Files:**
- Create: `dlt645_tester/session.py`
- Test: `tests/test_session.py`

**Interfaces:**
- Consumes：Task 1–5 全部公开接口。
- Produces：
  ```python
  class Outcome(Enum):
      OK = "正常应答"; ABNORMAL = "异常应答"; ADDRESS_MISMATCH = "应答地址不符"
      NO_RESPONSE = "无任何字节"; ECHO_ONLY = "仅收到回显"; INVALID = "有字节但非有效帧"; INCOMPLETE = "不完整帧"
  VALID_FRAME_OUTCOMES = {Outcome.OK, Outcome.ABNORMAL, Outcome.ADDRESS_MISMATCH}
  HINTS: dict[Outcome, str]        # 设计 §5.6 表"现场含义"列原文
  @dataclass(frozen=True)
  class LogEntry:
      time: datetime; kind: str; summary: str
      raw: bytes = b""; segments: tuple[Segment, ...] = (); note: str = ""
      # kind ∈ {"tx","rx","abnormal","error","echo","info"}
  @dataclass
  class Settings: timeout_s: float = 1.0; inter_byte_s: float = 0.5; retries: int = 1
  @dataclass(frozen=True)
  class ReadResult:
      outcome: Outcome; decoded: Decoded | None; payload: bytes; err: int | None
      address: str | None; hint: str; elapsed_ms: int | None
  class Session:
      def __init__(self, transport: Transport, on_log: Callable[[LogEntry], None], settings: Settings | None = None)
      transport: Transport; settings: Settings
      def info(self, text: str) -> None                                    # 发出 kind="info" 条目
      def read_address(self, retries: int | None = None) -> ReadResult      # 13H；address = 电表地址
      def read_item(self, address: str, item: DataItem, retries: int | None = None) -> ReadResult
      def read_di(self, address: str, di: int) -> ReadResult               # 已收录走 read_item；未收录按原始字节
      def read_1997(self, address: str, item: DataItem, retries: int | None = None) -> ReadResult
  ```
  `TransportError` 不捕获，向上抛。

`HINTS` 原文：
- OK `"通过"`；ABNORMAL `"表支持本协议，但不支持此数据项"`；NO_RESPONSE `"未收到任何回应：检查 485 A/B 是否接反或断线、表号是否正确、波特率是否正确、电表是否上电"`；INVALID `"收到数据但无法解析：可能波特率或校验位不对、线路干扰，或多块表同时应答（使用通配地址时）"`；INCOMPLETE `"应答中途中断：线路接触不良或干扰"`；ADDRESS_MISMATCH `"有其他表应答，或表号输错"`；ECHO_ONLY `"只收到自己发出的字节：转换器回显正常，但电表无回应（按\"无任何字节\"排查）"`。

单次收发算法（私有 `_exchange`，每次尝试）：
```
reset_input(); write(req); 记 tx 日志
t0 = now; buf = b""; last = None; echo_seen = False
循环：
  deadline = last + inter_byte_s if last else t0 + timeout_s
  到期 → 跳出
  chunk = transport.read(deadline - now)；有则 buf += chunk, last = now
  r = parse_frame(buf)
  OK：若 r.frame.raw == req 去掉前导 → 记 echo 日志，echo_seen = True，buf = buf[r.consumed:]，t0 = now，last = None，继续
      否则：不是从站帧或功能码 ≠ 请求功能码 → INVALID（detail f"应答控制码 {c:02X}H 与请求不匹配"）
            地址不符（期望地址非 None 且非通配）→ ADDRESS_MISMATCH；D6=1 → ABNORMAL（err = data[0]）；否则 OK
  CHECKSUM_ERROR / BAD_STRUCTURE → INVALID（detail = r.detail），跳出
跳出后：buf 去掉 FE 后仍有字节 → INCOMPLETE（parse 为 INCOMPLETE 时）或 INVALID；否则 ECHO_ONLY（echo_seen）或 NO_RESPONSE
NO_RESPONSE / ECHO_ONLY / INVALID / INCOMPLETE 且还有重试次数 → 重试
```
后续帧：`read_item` 首帧 OK 且有后续帧 → SEQ 从 1 起发 12H，直到无后续帧或 SEQ>255；数据取 `data[4:-1]`，SEQ 不符 → INVALID（detail `"帧序号不符"`）；拼接后解码。

日志摘要原文（`ms` 为整数毫秒，`label` 由调用者构造）：
- tx：`f"→ 发送  {label}"`，重试时加 `f"（重试 {n}）"`。label：读数据 `f"读数据「{name}」 表号 {addr}"`；读后续 `f"读后续数据「{name}」 帧序号 {seq}"`；读地址 `"读通信地址（通配地址）"`；1997 `f"[1997 试探] 读数据「{name}」 表号 {addr}"`（通配时表号写 `AAAAAAAAAAAA`）。
- rx：`f"← 接收  {ms}ms  {text}"`；text：OK `f"正常应答「{name}」= {decoded.text}"`；有后续帧 `f"正常应答「{name}」（有后续帧，继续读取）"`；读地址 `f"正常应答 读通信地址 = {addr}"`；ABNORMAL `f"异常应答「{name}」：{'、'.join(含义)}"`，ERR 含 Bit1 时再加 `"（表不支持此项）"`；ADDRESS_MISMATCH `f"应答地址不符：收到 {got}，请求 {req}"`；1997 前缀 `"[1997 试探] "`。kind：OK → "rx"，ABNORMAL/ADDRESS_MISMATCH → "abnormal"。
- echo：`"转换器回显（非电表应答）"`。
- error：NO_RESPONSE `f"✕ 超时 {timeout_ms}ms 未收到任何字节"`；ECHO_ONLY `"✕ 只收到转换器回显，电表无应答"`；INVALID `f"✕ 接收原始字节 {n} 个，无法解析：{detail}"`；INCOMPLETE `f"✕ 接收原始字节 {n} 个，帧不完整（字节间隔超过 {inter_ms}ms）"`。
- 有完整帧的条目带 `segments = annotate(...)`；error 条目带 `raw = buf`，无 segments。

- [ ] **Step 1: 写失败测试 `tests/test_session.py`**

```python
import pytest
from dlt645_tester.protocol.catalog import find_item, PROBE_1997
from dlt645_tester.protocol.frame import build_read_2007
from dlt645_tester.session import Session, Settings, Outcome, HINTS
from dlt645_tester.transport.base import TransportError
from dlt645_tester.transport.sim_transport import SimTransport, SimScenario

A = "000012345678"
def mk(**kw):
    t = SimTransport(**kw); t.open(); logs = []
    return Session(t, logs.append, Settings(timeout_s=0.05, inter_byte_s=0.02, retries=1)), logs

def test_read_item_ok():
    s, logs = mk()
    r = s.read_item(A, find_item(0x02010100))
    assert r.outcome is Outcome.OK and r.decoded.text == "220.1 V"
    assert [e.kind for e in logs] == ["tx", "rx"]
    assert logs[0].raw == build_read_2007(A, 0x02010100)
    assert logs[1].summary.endswith("正常应答「A相电压」= 220.1 V") and logs[1].segments

def test_abnormal_single_phase():
    s, logs = mk(scenario=SimScenario.SINGLE_PHASE_2007)
    r = s.read_item(A, find_item(0x02010200))
    assert r.outcome is Outcome.ABNORMAL and r.err == 0x02 and r.hint == HINTS[Outcome.ABNORMAL]
    assert logs[-1].kind == "abnormal"
    assert logs[-1].summary.endswith("异常应答「B相电压」：无请求数据（表不支持此项）")

def test_no_response_retries():
    s, logs = mk(scenario=SimScenario.SILENT)
    assert s.read_item(A, find_item(0x02010100)).outcome is Outcome.NO_RESPONSE
    assert [e.kind for e in logs] == ["tx", "error", "tx", "error"]
    assert logs[2].summary.endswith("（重试 1）")
    assert logs[1].summary == "✕ 超时 50ms 未收到任何字节"

def test_echo_then_reply_and_echo_only():
    s, logs = mk(echo=True)
    assert s.read_item(A, find_item(0x02010100)).outcome is Outcome.OK
    assert [e.kind for e in logs] == ["tx", "echo", "rx"]
    s, _ = mk(scenario=SimScenario.SILENT, echo=True)
    assert s.read_item(A, find_item(0x02010100)).outcome is Outcome.ECHO_ONLY

def test_garbled():
    s, logs = mk(garble=True)
    assert s.read_item(A, find_item(0x02010100)).outcome is Outcome.INVALID
    assert logs[1].kind == "error" and logs[1].raw

def test_chunked_reply():
    s, _ = mk(chunk_size=1)
    assert s.read_item(A, find_item(0x02010100)).decoded.text == "220.1 V"

def test_follow_frames():
    s, logs = mk()
    r = s.read_di(A, 0x04000403)
    assert r.outcome is Outcome.OK and r.decoded.text == "SIM-ASSET-0001"
    assert [e.kind for e in logs] == ["tx", "rx", "tx", "rx"]

def test_unknown_di_raw():
    s, _ = mk()
    assert s.read_di(A, 0x12345678).outcome is Outcome.ABNORMAL

def test_address_mismatch():
    s, _ = mk(reply_address="000099999999")
    assert s.read_item(A, find_item(0x02010100)).outcome is Outcome.ADDRESS_MISMATCH

def test_read_address():
    s, _ = mk()
    r = s.read_address()
    assert r.outcome is Outcome.OK and r.address == A

def test_read_1997():
    s, _ = mk(scenario=SimScenario.METER_1997)
    s.transport.set_baudrate(1200)
    assert s.read_1997(A, PROBE_1997).decoded.text == "12345.67 kWh"

def test_transport_error_propagates():
    s, _ = mk(fail_after_writes=0)
    with pytest.raises(TransportError):
        s.read_item(A, find_item(0x02010100))
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_session.py -v`。
- [ ] **Step 3: 实现 `session.py`**（计时用 `time.monotonic()`）。
- [ ] **Step 4: 运行确认通过**；再跑全部 `python -m pytest -q`。
- [ ] **Step 5: 提交** — `git add -A && git commit -m "feat: 会话层（超时重试/回显/后续帧/诊断）"`

---

### Task 7: 一键检查、1997 试探、试波特率

**Files:**
- Create: `dlt645_tester/checks.py`
- Test: `tests/test_checks.py`

**Interfaces:**
- Consumes：`Session`, `Outcome`, `VALID_FRAME_OUTCOMES`, `HINTS`（Task 6）；`CHECK_ITEMS`, `ADDRESS_ITEM`, `PROBE_1997`（Task 2）；`WILDCARD_ADDRESS`（Task 1）；`Decoded`（Task 3）。
- Produces：
  ```python
  class RowStatus(Enum):
      PASS = "✓"; UNSUPPORTED = "不支持"; FAIL = "✕"; WARN = "地址不符"; SKIPPED = "未执行"
      INFO = "手动输入"; PROBE_YES = "已应答（1997 表）"; PROBE_NO = "无应答"
  @dataclass(frozen=True)
  class CheckRow: key: str; group: str; name: str; value: str; status: RowStatus; detail: str = ""
      # key: "address" | f"{di:08X}" | "probe1997"；value 无值时为 "—"
  class Verdict(Enum): OK_2007, ONLY_1997, NO_RESPONSE, BAD_COMM, ADDRESS_FAILED, STOPPED
  @dataclass(frozen=True)
  class CheckSummary: verdict: Verdict; message: str; passed: int; unsupported: int; failed: int; address: str | None
  @dataclass(frozen=True)
  class ProbeResult: baud: int | None; decoded: Decoded | None
  NO_REPLY_SKIP_AFTER = 3
  BAUD_SCAN = (1200, 2400, 4800, 9600)
  def initial_rows() -> list[CheckRow]          # 地址行（group "表信息"）+ 18 项 + 试探行（group "协议试探"），全部 SKIPPED、"—"
  def run_check(session: Session, address: str | None, on_row: Callable[[CheckRow], None],
                stop_event: threading.Event) -> CheckSummary
  def probe_1997(session: Session, address: str | None) -> ProbeResult
  def scan_baud(session: Session, address: str | None) -> int | None
  ```

规则（设计 §5.5–§5.7）：
- Outcome → RowStatus：OK→PASS（value = decoded.text）；ABNORMAL→UNSUPPORTED（detail = 错误位含义）；ADDRESS_MISMATCH→WARN；其余→FAIL（detail = hint）。计数只算 18 个数据项：passed=PASS，unsupported=UNSUPPORTED，failed=FAIL+WARN。
- address 为 None：`read_address()`；OK → 地址行 PASS；否则地址行 FAIL，若为 NO_RESPONSE/ECHO_ONLY 则 `probe_1997(session, None)` 并更新试探行，返回 ADDRESS_FAILED。address 已给 → 地址行 INFO。
- 逐项读；每项前检查 `stop_event`，已置位 → 剩余项 SKIPPED，返回 STOPPED。前 3 项全是 NO_RESPONSE/ECHO_ONLY → 剩余项 SKIPPED，结束读取。
- `on_row` 只在行变化时调用：地址行、每个已读项、每个被跳过的项（逐项发出 SKIPPED 行）、试探行（执行了试探时）。开始时不批量发出初始行（界面自己用 `initial_rows()` 布局）。
- 结论：passed+unsupported > 0 → OK_2007（异常应答也是有效的 2007 帧，设计 §5.6"表支持本协议"）；否则若所有已读项都是 NO_RESPONSE/ECHO_ONLY → `probe_1997` → ONLY_1997 或 NO_RESPONSE；否则 BAD_COMM。未执行试探时试探行保持 SKIPPED。
- 结论文字原文：
  - OK_2007：`f"通信正常，电表支持 DL/T 645-2007（成功 {p} 项 / 不支持 {u} 项 / 失败 {f} 项）"`
  - ONLY_1997：`f"该表应答 DL/T 645-1997，不支持 DL/T 645-2007；485 通信线正常（1997 应答波特率 {baud}）"`
  - NO_RESPONSE：`"电表无应答：检查 485 A/B 是否接反或断线、表号是否正确、波特率是否正确、电表是否上电；也可能是非 645 协议的表（如 Modbus）。可点击「试波特率」。"`
  - BAD_COMM：`f"收到数据但无法正确通信：{第一个非无应答失败项的 hint}"`
  - ADDRESS_FAILED：`"自动读表号失败：多表总线请手动输入表号。" + hint + "（注意：读通信地址出错时电表按规定不应答）"`，若做了试探再加 `f"；1997 试探：该表应答 DL/T 645-1997（波特率 {baud}）"` 或 `"；1997 试探：无应答"`
  - STOPPED：`f"已停止（成功 {p} 项 / 不支持 {u} 项 / 失败 {f} 项）"`
- `probe_1997`：先 `session.info("[1997 试探] 2007 无应答，尝试用 DL/T 645-1997 读数据")`，address 为 None 时再 info `"[1997 试探] 使用通配地址 AA…AA，并非所有 1997 表支持"`；波特率依次 `dict.fromkeys([原波特率, 1200, 2400])`，每个 `read_1997(..., retries=0)`，结果属于 `VALID_FRAME_OUTCOMES` 即返回；`finally` 恢复原波特率。试探行：PROBE_YES（value = decoded.text 或 "—"）/ PROBE_NO。
- `scan_baud`：依次 `BAUD_SCAN`，有地址用 `read_item(address, ADDRESS_ITEM, retries=0)`，否则 `read_address(retries=0)`；结果属于 `VALID_FRAME_OUTCOMES` → info `f"波特率 {b} 收到有效应答，已切换"` 并返回 b（保持该波特率）；全部失败 → 恢复原波特率，info `f"所有波特率均无有效应答，已恢复 {原波特率}"`，返回 None。

- [ ] **Step 1: 写失败测试 `tests/test_checks.py`**

```python
import threading
from dlt645_tester.checks import *
from dlt645_tester.session import Session, Settings
from dlt645_tester.transport.sim_transport import SimTransport, SimScenario

A = "000012345678"
def mk(**kw):
    t = SimTransport(**kw); t.open()
    return Session(t, lambda e: None, Settings(timeout_s=0.05, inter_byte_s=0.02, retries=1))

def check(s, address=A, stop=None):
    rows = {}
    summ = run_check(s, address, lambda r: rows.__setitem__(r.key, r), stop or threading.Event())
    return summ, rows

def test_three_phase():
    summ, rows = check(mk())
    assert summ.verdict is Verdict.OK_2007
    assert summ.message == "通信正常，电表支持 DL/T 645-2007（成功 18 项 / 不支持 0 项 / 失败 0 项）"
    assert rows["02010100"].value == "220.1 V" and rows["address"].status is RowStatus.INFO

def test_single_phase():
    summ, rows = check(mk(scenario=SimScenario.SINGLE_PHASE_2007))
    assert (summ.passed, summ.unsupported, summ.failed) == (12, 6, 0)
    assert rows["02010200"].status is RowStatus.UNSUPPORTED

def test_auto_address():
    summ, rows = check(mk(), address=None)
    assert summ.address == A and rows["address"].status is RowStatus.PASS

def test_meter_1997():
    s = mk(scenario=SimScenario.METER_1997)
    summ, rows = check(s)
    assert summ.verdict is Verdict.ONLY_1997
    assert summ.message == "该表应答 DL/T 645-1997，不支持 DL/T 645-2007；485 通信线正常（1997 应答波特率 1200）"
    assert s.transport.baudrate == 2400
    assert sum(r.status is RowStatus.SKIPPED for r in rows.values()) == 15
    assert rows["probe1997"].status is RowStatus.PROBE_YES and rows["probe1997"].value == "12345.67 kWh"

def test_silent():
    summ, rows = check(mk(scenario=SimScenario.SILENT))
    assert summ.verdict is Verdict.NO_RESPONSE and summ.message.startswith("电表无应答：")
    assert rows["probe1997"].status is RowStatus.PROBE_NO

def test_garbled():
    summ, _ = check(mk(garble=True))
    assert summ.verdict is Verdict.BAD_COMM and summ.message.startswith("收到数据但无法正确通信：")

def test_address_failed_1997():
    summ, _ = check(mk(scenario=SimScenario.METER_1997), address=None)
    assert summ.verdict is Verdict.ADDRESS_FAILED
    assert "；1997 试探：该表应答 DL/T 645-1997（波特率 1200）" in summ.message

def test_stop():
    stop = threading.Event()
    rows = {}
    def on_row(r):
        rows[r.key] = r
        if r.key == "02010100": stop.set()
    summ = run_check(mk(), A, on_row, stop)
    assert summ.verdict is Verdict.STOPPED and rows["00020000"].status is RowStatus.SKIPPED

def test_scan_baud():
    s = mk(meter_baud=4800)
    assert scan_baud(s, A) == 4800 and s.transport.baudrate == 4800
    s = mk(scenario=SimScenario.SILENT)
    assert scan_baud(s, None) is None and s.transport.baudrate == 2400

def test_initial_rows():
    rows = initial_rows()
    assert len(rows) == 20 and rows[0].key == "address" and rows[-1].key == "probe1997"
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_checks.py -v`。
- [ ] **Step 3: 实现 `checks.py`**。
- [ ] **Step 4: 运行确认通过**；全部 `python -m pytest -q`。
- [ ] **Step 5: 提交** — `git add -A && git commit -m "feat: 一键检查/1997 试探/试波特率"`

---

### Task 8: 日志文本格式与会话日志文件

**Files:**
- Create: `dlt645_tester/logformat.py`
- Test: `tests/test_logformat.py`

**Interfaces:**
- Consumes：`LogEntry`（Task 6）、`Segment`（Task 4）、`hexs`（Task 1）。
- Produces：
  ```python
  def format_entry(entry: LogEntry, detailed: bool = True) -> list[str]
  class FileLog:
      def __init__(self, directory: Path, now: datetime | None = None)   # 建目录，文件名 now 的 "%Y%m%d-%H%M%S.log"
      path: Path
      def write(self, entry: LogEntry) -> None    # 追加 format_entry(entry, True) 各行，UTF-8，立即 flush
      def close(self) -> None
  ```
格式：第 1 行 `f"{HH:MM:SS}.{毫秒:03d}  {summary}"`；有 raw → 第 2 行 `"  " + hexs(raw)`；详细模式且有 segments → 每段一行 `"  ├ " + hexs(seg.raw).ljust(w) + meaning`，最后一段用 `"  └ "`，`w` = 本条所有段 `len(hexs(seg.raw))` 的最大值 + 2；有 note → 末尾加 `"  " + note`。简洁模式只输出前两行。

- [ ] **Step 1: 写失败测试 `tests/test_logformat.py`**

```python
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

def test_compact():
    assert len(format_entry(E, detailed=False)) == 2

def test_file_log(tmp_path):
    log = FileLog(tmp_path / "logs", now=datetime(2026, 12, 3, 14, 3, 21))
    log.write(E); log.close()
    assert log.path.name == "20261203-140321.log"
    assert "前导唤醒字节" in log.path.read_text(encoding="utf-8")
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_logformat.py -v`。
- [ ] **Step 3: 实现 `logformat.py`**。
- [ ] **Step 4: 运行确认通过**。
- [ ] **Step 5: 提交** — `git add -A && git commit -m "feat: 日志文本格式与会话日志文件"`

---

### Task 9: 界面工作线程对象

**Files:**
- Create: `dlt645_tester/gui/__init__.py`, `dlt645_tester/gui/worker.py`, `tests/conftest.py`
- Test: `tests/test_worker.py`

`tests/conftest.py`（所有 Qt 测试共用同一个 QApplication，避免 QCoreApplication 与 QApplication 冲突）：
```python
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest

@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])
```

**Interfaces:**
- Consumes：Task 5–8 全部公开接口。
- Produces：
  ```python
  SIM_PREFIX = "SIM:"     # 端口 id "SIM:THREE_PHASE_2007" 等，后缀为 SimScenario 成员名
  class Worker(QObject):
      log = Signal(object)            # LogEntry
      row = Signal(object)            # CheckRow
      finished = Signal(object)       # CheckSummary（一键检查）或 str（单项操作的结果文字）
      address_found = Signal(str)
      baud_changed = Signal(int)
      port_state = Signal(bool, str)  # (已打开?, 描述或错误信息)
      busy = Signal(bool)
      def __init__(self, logs_dir: Path, sim_delay: float = 0.08)
      stop_event: threading.Event
      def stop(self) -> None                                     # 直接在界面线程调用：stop_event.set()
      def attach_transport(self, transport: Transport, timeout_s: float, retries: int) -> None
      @Slot(str, int, float, int) def open_port(self, port_id, baud, timeout_s, retries) -> None
      @Slot() def close_port(self) -> None
      @Slot(float, int) def apply_settings(self, timeout_s, retries) -> None
      @Slot(int) def set_baud(self, baud) -> None
      @Slot(str) def run_check(self, address_text) -> None        # "" → 自动读表号
      @Slot() def read_address(self) -> None
      @Slot(str, str) def read_di(self, address_text, di_text) -> None
      @Slot(str) def scan_baud(self, address_text) -> None
  ```
行为：
- `open_port`：`SIM:` 前缀 → `SimTransport(scenario, baudrate=baud, delay=sim_delay)`，否则 `SerialTransport(port_id, baud)`；然后 `attach_transport`。`attach_transport`：打开、建 `Session(..., Settings(timeout_s, 0.5, retries))`、建 `FileLog(logs_dir)`、`port_state.emit(True, transport.describe())`；打开失败 → `port_state.emit(False, f"无法打开串口：{e}")`。
- 所有日志经内部回调：先 `FileLog.write`，再 `log.emit`。
- 每个操作：`busy(True)` → `stop_event.clear()` → 执行 → `busy(False)`；捕获 `TransportError` → 关闭传输、关闭日志文件、`port_state.emit(False, f"串口已断开：{e}")`。
- 表号文本经 `normalize_address`，非法 → `finished.emit(f"表号格式错误：{e}")`；DI 文本经 `parse_di_text`，非法 → `finished.emit(f"数据标识格式错误：{e}")`。
- `read_di` 完成后：`row.emit(CheckRow(f"manual:{di:08X}", "手动读取", 名称或 format_di, value, status, hint))`，`finished.emit(f"读取「{名称}」：{decoded.text 或 hint}")`。
- `read_address` 成功 → `address_found.emit(addr)`；`finished.emit(f"表号：{addr}")` 或 `f"读表号失败：{hint}"`。
- `scan_baud` → 成功 `baud_changed.emit(b)` + `finished.emit(f"已切换到 {b} bps")`；失败 `finished.emit("所有波特率均无有效应答")`。
- `run_check` → 行经 `row.emit`；结束 `finished.emit(summary)`；`summary.address` 非空 → `address_found.emit`。

- [ ] **Step 1: 写失败测试 `tests/test_worker.py`**

```python
import pytest
from dlt645_tester.gui.worker import Worker
from dlt645_tester.checks import Verdict, CheckSummary
from dlt645_tester.transport.sim_transport import SimTransport

pytestmark = pytest.mark.usefixtures("qapp")

def collect(w):
    got = {"state": [], "finished": [], "log": []}
    w.port_state.connect(lambda ok, msg: got["state"].append((ok, msg)))
    w.finished.connect(got["finished"].append)
    w.log.connect(got["log"].append)
    return got

def test_open_and_check(tmp_path):
    w = Worker(tmp_path, sim_delay=0.0); got = collect(w)
    w.open_port("SIM:THREE_PHASE_2007", 2400, 0.05, 0)
    assert got["state"][-1][0] is True and got["state"][-1][1].endswith("2400 8E1")
    w.run_check("12345678")
    s = got["finished"][-1]
    assert isinstance(s, CheckSummary) and s.verdict is Verdict.OK_2007
    assert list(tmp_path.glob("*.log")) and got["log"]

def test_disconnect_mid_check(tmp_path):
    w = Worker(tmp_path, sim_delay=0.0); got = collect(w)
    w.attach_transport(SimTransport(fail_after_writes=2), 0.05, 0)
    w.run_check("000012345678")
    ok, msg = got["state"][-1]
    assert ok is False and msg.startswith("串口已断开")

def test_bad_address_text(tmp_path):
    w = Worker(tmp_path, sim_delay=0.0); got = collect(w)
    w.open_port("SIM:THREE_PHASE_2007", 2400, 0.05, 0)
    w.run_check("12AB")
    assert got["finished"][-1].startswith("表号格式错误：")

def test_bad_di_text(tmp_path):
    w = Worker(tmp_path, sim_delay=0.0); got = collect(w)
    w.open_port("SIM:THREE_PHASE_2007", 2400, 0.05, 0)
    w.read_di("000012345678", "0201")
    assert got["finished"][-1] == "数据标识格式错误：数据标识应为 4 字节（8 位十六进制）"
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_worker.py -v`。
- [ ] **Step 3: 实现 `worker.py`**。
- [ ] **Step 4: 运行确认通过**；全部 `python -m pytest -q`。
- [ ] **Step 5: 提交** — `git add -A && git commit -m "feat: 界面工作线程对象"`

---

### Task 10: 主窗口、视图与启动

**Files:**
- Create: `dlt645_tester/gui/log_view.py`, `dlt645_tester/gui/data_view.py`, `dlt645_tester/gui/main_window.py`, `dlt645_tester/__main__.py`, `run.bat`
- Test: `tests/test_gui_smoke.py`

**Interfaces:**
- Consumes：`Worker`, `SIM_PREFIX`（Task 9）；`format_entry`（Task 8）；`CheckRow`, `RowStatus`, `CheckSummary`, `Verdict`, `initial_rows`（Task 7）；`CHECK_ITEMS`, `MANUAL_ITEMS`, `format_di`（Task 2）；`list_ports`（Task 5）；`SimScenario`（Task 5）。
- Produces：
  ```python
  class LogView(QWidget):
      def append(self, entry: LogEntry) -> None; def clear(self) -> None
      def text(self) -> str                       # 当前显示的纯文本（测试用）
  class DataView(QTreeWidget):
      def reset(self, rows: list[CheckRow]) -> None
      def update_row(self, row: CheckRow) -> None   # 按 key 更新；key 以 "manual:" 开头时追加到"手动读取"分组
      def value_of(self, key: str) -> str
  class MainWindow(QMainWindow):
      def __init__(self, logs_dir: Path, settings: QSettings | None = None, sim_delay: float = 0.08)
      # 测试用公开属性：
      port_combo: QComboBox; baud_combo: QComboBox; timeout_spin: QSpinBox; retries_spin: QSpinBox
      open_button: QPushButton; address_edit: QLineEdit; auto_address_button: QPushButton
      check_button: QPushButton; stop_button: QPushButton; scan_button: QPushButton
      di_edit: QLineEdit; di_combo: QComboBox; read_button: QPushButton
      data_view: DataView; log_view: LogView; banner: QLabel; port_open: bool
  ```

界面要求（设计 §5.8、§5.9）：
- 布局按设计 §5.8 草图：上两行工具栏；中间 QSplitter 左（DataView + 手动读取行）右（LogView），比例 2:3；下方结论横幅 `banner`；状态栏。
- `port_combo`：`list_ports()` 各项（显示描述，itemData 为 device）+ 每个 `SimScenario` 一项，显示 `f"模拟电表（演示）- {scenario.value}"`，itemData `f"SIM:{scenario.name}"`；旁边"刷新"按钮重新枚举。
- `baud_combo`：600、1200、2400、4800、9600、19200，缺省 2400；串口已打开时切换 → `set_baud`。`timeout_spin` 100–10000 步长 100 缺省 1000（ms）；`retries_spin` 0–5 缺省 1；改动 → `apply_settings`。
- `address_edit`：只允许数字和空格（QRegularExpressionValidator `[0-9 ]{0,16}`），编辑完成时若合法则显示为 12 位。
- 按钮：`open_button` 在"打开串口/关闭串口"间切换；串口未打开时读取类按钮禁用；`busy` 时除 `stop_button` 外全部禁用。`stop_button` 直接调用 `worker.stop()`。
- `di_combo`：`CHECK_ITEMS + MANUAL_ITEMS`，显示 `f"{format_di(di)} {name}"`，选中后填入 `di_edit`。
- `banner`：OK_2007 绿底；ONLY_1997、BAD_COMM 橙底；NO_RESPONSE、ADDRESS_FAILED 红底；STOPPED 灰底；单项操作的 str 结果显示在状态栏 5 秒。
- 状态栏常驻：`f"已发送 {n} 字节 | 已接收 {m} 字节 | {描述}"`；tx 条目计入发送，rx/abnormal/echo/error 条目的 raw 计入接收。首次出现 echo 条目时状态栏提示 `"检测到转换器回显（发送的字节被转换器回传），已自动忽略"` 10 秒。
- `LogView`：QPlainTextEdit 只读、等宽字体（Consolas）、`setMaximumBlockCount(100000)`；工具条含"详细"复选框（缺省勾选，切换时用保存的条目重新渲染）、"清空"、"保存"（QFileDialog，写出 `format_entry(e, True)` 全部行，UTF-8）；颜色：tx `#1565C0`、rx `#2E7D32`、abnormal `#EF6C00`、error `#C62828`、echo `#757575`、info `#455A64`；新条目自动滚动到底。
- `DataView`：三列"数据项 / 值 / 状态"，按 group 建可折叠的顶层节点并展开；状态颜色：PASS 绿、UNSUPPORTED 灰、FAIL 红、WARN 琥珀、SKIPPED 灰、INFO 蓝、PROBE_YES 橙、PROBE_NO 红；`run_check` 开始前用 `initial_rows()` `reset`。
- 线程：Worker `moveToThread(QThread)`；界面 → Worker 只经 MainWindow 自身定义的 Signal（自动队列连接）；关闭窗口时 `close_port`、`thread.quit()`、`wait()`。
- QSettings（缺省 `QSettings("dlt645-tester", "dlt645-tester")`）键：`port`、`baud`、`timeout_ms`、`retries`、`address`；启动时读取，关闭时保存。
- 窗口标题 `DL/T 645-2007 电表测试工具`，初始尺寸约 1280×800。
- `__main__.py`：`main()` 建 `QApplication`、`MainWindow(logs_dir=项目根/"logs")`、`show`、`sys.exit(app.exec())`；项目根 = `Path(__file__).resolve().parent.parent`。
- `run.bat`：
  ```bat
  @echo off
  cd /d "%~dp0"
  python -m dlt645_tester
  if errorlevel 1 pause
  ```

- [ ] **Step 1: 写失败测试 `tests/test_gui_smoke.py`**

```python
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from dlt645_tester.gui.main_window import MainWindow

def wait_until(cond, ms=15000):
    for _ in range(ms // 50):
        if cond(): return True
        QTest.qWait(50)
    return False

def test_check_with_simulator(qapp, tmp_path):
    w = MainWindow(tmp_path, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), sim_delay=0.0)
    w.show()
    w.port_combo.setCurrentIndex(w.port_combo.findData("SIM:THREE_PHASE_2007"))
    w.open_button.click()
    assert wait_until(lambda: w.port_open)
    w.address_edit.setText("12345678")
    w.check_button.click()
    assert wait_until(lambda: w.banner.text().startswith("通信正常"))
    assert w.data_view.value_of("02010100") == "220.1 V"
    assert "前导唤醒字节" in w.log_view.text()
    w.close()
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest tests/test_gui_smoke.py -v`。
- [ ] **Step 3: 实现 `log_view.py`、`data_view.py`、`main_window.py`、`__main__.py`、`run.bat`**。
- [ ] **Step 4: 运行确认通过**；全部 `python -m pytest -q`，预期全部 PASS。
- [ ] **Step 5: 人工验证（模拟电表）** — 执行 `python -m dlt645_tester`，依次选四种模拟情形各跑一次"一键检查"，确认：横幅文字与颜色符合 Task 7 规则；日志逐字段注释可读、颜色正确；"详细"切换、"清空"、"保存"可用；"试波特率"、"自动读表号(单表)"、手动读取 `04 00 04 03`（两帧后续帧）可用；`logs/` 下生成日志文件；关闭后重开记住上次设置。截图或口述结果交给用户。
- [ ] **Step 6: 提交** — `git add -A && git commit -m "feat: 主窗口、日志与数据视图、启动脚本"`

---

## 交付后由用户完成

- 插上 USB 转 RS485，接一块现场电表，用真实串口跑一遍"一键检查"，把 `logs/` 里的日志发回来，以便核对真实电表的应答（特别是 1997 试探与回显处理）。
