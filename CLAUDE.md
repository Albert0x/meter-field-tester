# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目是什么

电表现场调试工具：Windows 桌面程序（PySide6），经 USB 转 RS485 接现场电表，回答两个问题——**电表是否支持该协议（DL/T 645-2007/1997、Modbus RTU）**、**485 通信线是否接对**——并实时显示带逐字段中文含义的报文日志，供现场人员一眼看懂。

- **多协议扩展计划**（2026-12-11 起）：[docs/plans/2026-12-11-multi-protocol-plan.md](docs/plans/2026-12-11-multi-protocol-plan.md)。已完成：串口格式可配、Modbus RTU（03/04 只读）、站号/通讯参数扫描、寄存器探查、表型模板框架（645 通用模板 + 演示 Modbus 模板）、CT/PT 变比与建议倍率、倍率合理性校验、CSV 点表导出、exe 打包。**未完成**：真实 Modbus 品牌模板（等现场电表说明书）、EdgeLink 导入格式对齐（等样例）、真表验证。

- 设计文档（需求、决策来源）：[docs/specs/2026-12-03-dlt645-tester-design.md](docs/specs/2026-12-03-dlt645-tester-design.md)。其中 **【用户决定】** 的条目未经用户同意不得改动；**【设计者决定】** 的可以提出修改建议。
- 实施计划：[docs/plans/2026-12-03-dlt645-tester-plan.md](docs/plans/2026-12-03-dlt645-tester-plan.md)（含各任务的接口约定和 Review Focus 清单）。
- 协议规格书原文 PDF 在仓库外的上级目录：`../DLT 645-2007 多功能电能表通信协议.pdf`。代码注释中的"规格书 x.x / 附录 A"指它，"设计 §x"指设计文档。

## 当前开发状况（2026-12-04）

- 计划中的 10 个任务**全部实现并已提交**（`main` 分支），最后一次提交 `fix: 处理整体审阅发现的问题` 修完了整体审阅的问题。工作区干净。
- `python -m pytest -q`：**113 个测试全部通过**（约 19 秒）。
- 计划文档里的 `- [ ]` 复选框**没有勾选更新**，不能拿它判断进度；以 git 历史为准。
- **待完成：真表现场验证。** 实现者没有硬件；按计划由用户接真实电表跑"一键检查"并把 `logs/` 下的日志发回核对（重点核对 1997 试探和转换器回显处理）。目前 `logs/` 里只有一次真机记录（COM7、2400 8E1、重试 3）：通配地址读通信地址（13H）连续 4 次超时，未收到任何字节，原因尚未查明。注意规格书规定 13H 出错时电表不应答，所以这不一定是线路问题。
- 不在本期范围：TCP 连接（只预留了 Transport 接口）、PyInstaller 打包成 exe、批量检查多块表、计量接线分析、1997 协议数据读取（只做"识别试探"）。

## 常用命令

所有命令在本目录（`dlt645-tester/`）下执行。环境由 uv 管理（[pyproject.toml](pyproject.toml)：Python 3.13、pyside6-essentials、pyserial；开发依赖 pytest），首次执行 `uv sync`。**不要引入新的运行依赖**（协议层自己写，不用 pymodbus 等）。

```bash
uv run python -m dlt645_tester              # 启动界面（或双击 run.bat）
uv run pytest -q                            # 全部测试
uv run pytest tests/test_session.py -v      # 单个文件
uv run pytest -k echo -v                    # 按名称筛选
build_exe.bat                               # 打包单文件 exe → dist/电表调试工具.exe
```

没有配置 lint 或格式化工具。界面测试由 [tests/conftest.py](tests/conftest.py) 设置 `QT_QPA_PLATFORM=offscreen` 无头运行，`qapp` fixture 提供 QApplication。不接硬件时，在串口下拉框选"模拟电表（演示）"中的任一情形即可演示全部功能（645 四种情形 + Modbus RTU 站号 1、9600 8N1）。界面测试点击按钮前要等按钮可用（`busy(False)` 晚于结果行到达界面）。

## 架构

分层与依赖方向（不要打破）：

```
gui/main_window ──信号/槽──> gui/worker (QThread) ──> checks ──> session ──> protocol/*
                                                                     └──> transport/*
```

- `protocol/` 是纯函数、无 I/O；`protocol` 与 `transport` 互不依赖；`session` 组合二者；`gui` 只通过 `Worker` 访问会话。以后加 TCP 只需新增 `transport/tcp_transport.py` 实现 [transport/base.py](dlt645_tester/transport/base.py) 的 `Transport` 接口，其他层不改。
- **protocol/**：`frame.py` 组帧/解帧（`parse_frame` 返回 `ParseStatus`，跳过前导 FE 和杂散字节）；`codes.py` 控制码和错误信息字的解释（2007/1997 两套功能码，以 `Version` 区分）；`catalog.py` 数据项目录（`CHECK_ITEMS` 是一键检查的项，`MANUAL_ITEMS` 是手动读取下拉框的项，`PROBE_1997` 是 1997 试探项 9010H）；`decode.py` 负责 BCD、符号位、日期、ASCII（需反转字节序）和数据块的解码；`annotate.py` 把一帧拆成 `Segment(raw, meaning)` 列表，供日志逐字段显示。
- **session.py**（核心收发引擎）：`_exchange` 负责发送和重试，只有 `RETRYABLE` 结果才重试；`_receive` 先解析已收到的字节再决定是否继续读，若收到与请求逐字节相同的帧，视为转换器回显并继续等待。超时分三种：首字节超时、500ms 字节间超时，以及防止噪声不断时无限等待的硬上限 `_max_wait_s`。`_classify` 把应答归为 `Outcome`（正常/异常/地址不符/无字节/仅回显/无效/不完整），并校验应答的数据标识与请求一致。`_read_2007` 收到 B1H 时自动发 12H 读后续帧并拼接数据。所有收发都通过 `on_log(LogEntry)` 回调输出。
- **checks.py**：`run_check`（一键检查：前 3 项都无应答就跳过剩余项，2007 全部无应答时自动做 1997 试探，最后给出 `Verdict` 结论）、`probe_1997`、`scan_baud`。试探和试波特率结束后**必须恢复原波特率**（用 `finally` 或在 `StopRequested` 分支中恢复）。
- **停止与断开**：停止通过 `threading.Event` 实现。读取按 50ms 时间片（`READ_SLICE_S`）进行，以便及时检查停止标志；检查到停止就抛 `StopRequested`。`TransportError`（如串口被拔出）不在 session 里捕获，由 `Worker._run` 统一处理：写日志、关闭端口、通知界面"串口已断开"。`Worker._run` 还会兜底捕获所有意外异常，避免界面一直停在"检查中…"。
- **日志流向**：`Session` → `Worker._emit_log` → 同时写 `FileLog`（每次打开串口在 `logs/` 下新建一个 `YYYYMMDD-HHMMSS.log`）和发 `log` 信号给 `LogView`。文本格式统一由 [logformat.py](dlt645_tester/logformat.py) 的 `format_entry` 生成。`LogEntry.kind`（tx/rx/abnormal/error/echo/info）决定显示颜色。
- **模拟电表** [transport/sim_transport.py](dlt645_tester/transport/sim_transport.py)：有 4 种情形（`SimScenario`）。界面中的端口 ID 为 `SIM:<枚举名>`，如 `SIM:THREE_PHASE_2007`。只有当前波特率等于 `meter_baud` 时才应答（1997 旧表默认 1200，其余 2400）。测试通过构造参数注入各类故障：`echo`、`garble`、`chunk_size`、`delay`、`fail_after_writes`、`reply_address`、`reply_di`、`address_reply_data`。`04 00 04 03`（资产管理编码）固定以两帧后续帧应答，用来测试 12H。
- **Modbus RTU**：`protocol/modbus/`（`frame.py` 组帧/CRC16/解帧，按应答自带长度判断收完、允许前导杂散字节；`decode.py` 类型 u16/i16/u32/i32/f32 × 字序 ABCD/CDAB/BADC/DCBA × 倍率；`annotate.py` 逐字段注释；`codes.py` 异常码）。`session_modbus.py` 的 `ModbusSession` 与 645 的 `Session` 共同继承 `SessionBase`，共用 `Outcome`/`ReadResult`/`LogEntry`。地址一律为 **0 基协议地址**，日志同时显示习惯编号（40001/30001）。模拟从站 [transport/sim_modbus.py](dlt645_tester/transport/sim_modbus.py) 是虚构寄存器表，不对应真实品牌。两个模拟设备共用 [transport/sim_base.py](dlt645_tester/transport/sim_base.py)，只有波特率**和字符格式**都对时才应答。
- **串口格式**：`transport/base.py` 的 `SerialFormat`（如 8E1/8N1/8O1/8N2），打开后可改。切换协议时界面把波特率/格式改为该协议缺省（645：2400 8E1；Modbus：9600 8N1）。
- **表型模板**：[protocol/profile.py](dlt645_tester/protocol/profile.py)（JSON 解析、ECOWatch 点名、一次/二次 `side`、`evaluate` 建议倍率与两条校验），[profile_run.py](dlt645_tester/profile_run.py)（按模板读变比和各点），[export.py](dlt645_tester/export.py)（CSV）。内置模板在 `dlt645_tester/profiles/`，用户模板放程序目录 `profiles/`（同名覆盖），格式见 [profiles/README.md](dlt645_tester/profiles/README.md)。模板里不确定一次/二次时必须写 `unknown`，不要猜。
- **EdgeLink 导出**：[edgelink.py](dlt645_tester/edgelink.py) 按现场 EdgeLink 导出文件逐列对齐（645：DI 点分地址/length=字节×8/conversionType 130；Modbus：6 位地址=0 基+1，conversionType 21 无符号/22 有符号/25 浮点；Scale.scale=解码倍率×CT/PT；点名按 ECOWatch 16 点 UL1/IL1/PFT…）。.xls 由自写的 [xls_writer.py](dlt645_tester/xls_writer.py)（OLE2+BIFF8，标准库）生成，**不要引入 xlwt 等依赖**。非 ABCD 字序 EdgeLink 点表无对应列，只提醒不猜。
- **扫描与探查**：[scan.py](dlt645_tester/scan.py) 扫站号（当前通讯参数）/扫通讯参数（已知站号，6 波特率×4 格式，找到即保持，否则恢复）；扫描期间临时把超时降到 ≤300ms、不重试，结束恢复。寄存器探查窗口 [gui/explore_dialog.py](dlt645_tester/gui/explore_dialog.py)，解读函数 `modbus/decode.py: interpret`。
- **判超时前必须再读一次**：两个会话的 `_receive` 在截止时先 `transport.read(0)` 再判超时。原因：发送后写日志可能占满应答等待时间，应答已在缓冲区却被误报"未收到任何字节"（有回归测试，勿删）。
- **串口实现**：[serial_transport.py](dlt645_tester/transport/serial_transport.py) 只在打开串口时设置一次固定的短读超时，等待循环在 Python 里做。原因：pyserial 在 Windows 上每改一次 timeout 都会重新配置整个端口，可能干扰 USB 转换器上正在到达的字节。不要改成每次读取都设置 timeout。

## 硬性约束

- **只读工具**：645 主站方向只允许 4 个控制码，即 2007 的 11H、12H、13H 和 1997 的 01H。[frame.py](dlt645_tester/protocol/frame.py) 的 `ALLOWED_MASTER_CONTROLS` 会在组帧时拒绝其他控制码。Modbus 只允许 03H/04H（[modbus/frame.py](dlt645_tester/protocol/modbus/frame.py) 的 `ALLOWED_FUNCS`），不得加写功能码（05/06/0F/10 等）。**不得添加任何写入或控制命令的组帧代码**（写数据、改地址、校时、冻结、清零等），这是设计文档列明的"反目标"。
- 协议层自己写，不使用第三方 645 库（设计 §4 方案 A）。
- 645 串口缺省 2400 8E1（格式可改，但 645 规定 8E1）；应答超时缺省 1000ms，字节间超时固定 500ms，重试缺省 1 次。
- 代码标识符用英文；界面、日志、提示等用户可见文字全部用中文。显示字节时一律用大写十六进制、空格分隔（`hexs()`）。
- 不要把"只支持 1997 的旧表"误判为"485 接线故障"；等待应答时界面不能卡死（串口 I/O 只在 Worker 线程中进行）。
