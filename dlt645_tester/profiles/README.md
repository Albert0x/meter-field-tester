# 表型模板说明

每个 `*.json` 是一种表型。程序启动时先加载内置模板，再加载**程序所在目录下 `profiles/`** 里的模板；同名文件以后者为准。现场新增表型时，把 JSON 放进 exe 旁边的 `profiles/` 文件夹即可，不必重新打包。

## 字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `name` | 是 | 下拉框里显示的名称 |
| `protocol` | 是 | `645` 或 `modbus` |
| `baud` / `format` | 否 | 缺省串口参数，如 `9600` / `8N1` |
| `verified` | 否 | 是否已在真表上核对过（未核对的模板在界面上会提示） |
| `note` | 否 | 备注：数据来源、说明书版本、注意事项 |
| `ratio.ct` / `ratio.pt` | 否 | 变比在哪里读，写法同下面的点（645 写 `di`，Modbus 写 `func`/`address`/`dtype`） |
| `points` | 是 | 点列表 |

### 点（645）

```json
{"tag": "Ua", "di": "02010100", "side": "unknown"}
```

`di` 必须是程序目录（`protocol/catalog.py`）已收录的数据标识。

### 点（Modbus）

```json
{"tag": "Ua", "func": 3, "address": 0, "dtype": "f32", "order": "ABCD", "scale": 1, "unit": "V", "side": "secondary"}
```

- `func`：3（读保持寄存器）或 4（读输入寄存器）
- `address`：**0 基协议地址**。说明书写 40001 的填 0；说明书直接写 0x0000 的填 0
- `dtype`：`u16` `i16` `u32` `i32` `f32`
- `order`：`ABCD`（标准大端）`CDAB`（字交换）`BADC` `DCBA`
- `scale`：解码倍率，把读数换算成 **V / A / kW / kvar / kVA / kWh / Hz**。例如寄存器单位是 0.1V 就写 0.1，单位是 W 就写 0.001

### `tag` 取值

ECOWatch 标准点位：`E P Ua Ub Uc Uab Ubc Uca Ia Ib Ic Pa Pb Pc Q Qa Qb Qc S Sa Sb Sc PF PFa PFb PFc F`

### `side`：一次值还是二次值

| 值 | 含义 | 建议倍率 |
|---|---|---|
| `primary` | 表内已乘变比，读数即一次值 | 1 |
| `secondary` | 读数是二次值 | 电压 ×PT，电流 ×CT，功率/电能 ×CT×PT |
| `unknown` | 不确定 | 不给出，提示核对 |

**说明书没写清楚时一律填 `unknown`**，接真表后对照液晶屏读数再改。同一块表里电能和瞬时量可能不在同一侧，要逐点填。
