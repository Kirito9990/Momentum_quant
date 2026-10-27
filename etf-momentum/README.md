# Quant ETF Momentum Research

面向初学者的离线 Python 量化研究项目。目标是理解数据、数学、交易时间与验证方法，再研究 Momentum-Based ETF Allocation（基于动量的 ETF 资产配置）。当前仅完成第一轮：项目初始化、CSV 数据读取和基础测试。

所有内容均位于本目录，与父目录原有课件分离。仅使用人工合成价格，不代表真实 ETF 或真实市场收益。没有账户连接、交易接口、IBKR 自动下单或任何真实资金操作。

## 1. 安装与第一次运行

需要 Python **3.11 或以上**（本次使用 3.12）。在本目录操作：

```sh
cd etf-momentum  # 从仓库根目录进入
python3.12 --version
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install --no-deps -e .
python -m pytest
python -m etf_momentum data/synthetic_prices.csv --config config/research.json
```

若命令不存在，请用本机已安装的 Python 3.12 路径替换创建环境的命令，不要向系统 Python 安装依赖。两台电脑分别建立 `.venv`，不要复制或提交虚拟环境。首次安装依赖需要联网；读取数据与运行测试不需要联网。

Windows PowerShell（需要先安装 Python 3.12；以下命令尚未在 Windows 执行验证）：

```powershell
cd etf-momentum
py -3.12 --version
py -3.12 -m venv .venv
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m etf_momentum data/synthetic_prices.csv --config config/research.json
.\.venv\Scripts\python.exe -m pip check
```

直接使用虚拟环境解释器，无需修改 PowerShell 执行策略。`PYTHONUTF8` 使本次终端中的 Python 及测试子进程采用 UTF-8，避免中文 CLI 输出受系统默认编码影响。新的终端需重新设置。

跨设备续学先读 [LEARNING_LOG.md](LEARNING_LOG.md)。2026-10-28 的重新验证记录单独保存在 `reports/verification-2026-10-28-macos.txt`；原 `reports/phase1.md` 与 `reports/environment.txt` 保留为历史证据，不能当作 Windows 验证结果。

数据检查应报告 **90 行、3 个资产、0 条大幅变动**；这不是回测或收益报告。输入错误时命令以状态码 2 退出。所有依赖的直接版本已固定；具体测试环境和完整安装版本见 `reports/`。跨操作系统的完整环境锁定尚未完成。

## 2. 目录与阶段计划

```text
etf-momentum/
├── AGENTS.md                     开发与教学约定
├── requirements.txt              pandas/numpy/matplotlib/pytest 固定版本
├── pyproject.toml                Python 包及 pytest 配置
├── config/research.json          集中参数（planned_* 尚未执行）
├── data/
│   ├── README.md                 数据契约与合成公式
│   └── synthetic_prices.csv      90 行确定性合成数据
├── src/etf_momentum/
│   ├── config.py                 数据配置及参数校验
│   ├── data.py                   CSV 校验及异常复核清单
│   └── __main__.py               本地检查命令
├── tests/                        数据、配置、命令行测试
└── reports/                      阶段报告与测试证据
```

| 阶段 | 内容 | 状态 |
|---|---|---|
| 本轮 | 初始化、数据读取、异常检查、基础测试 | 已实现 |
| 下一轮 | 60 日动量、前两名等权目标、并列规则及信号层时间边界测试 | 未实现 |
| 再下一轮 | 每周评估日历、延迟成交、成本、持仓与现金账本 | 未实现 |
| 后续 | 风险收益指标、基准、图表、约束检查与完整报告 | 未实现 |

matplotlib 已列入依赖，本轮尚未生成图表。请先理解数据表，再开始策略模块。

## 3. 核心模块一：集中配置

**解决的问题：** 避免把研究参数写在许多函数中。`load_data_config` 读取 `config/research.json` 的 `data` 段，并生成不可变的 `DataConfig` 对象。

| 参数 | 含义 | 当前值 |
|---|---|---|
| `expected_symbols` | 必须出现的资产列，以及统一输出顺序 | SYNTH_A/B/C |
| `min_rows` | 读取器接受的最少观测行数 | 1 |
| `large_move_threshold` | 相邻观测收益绝对值的复核阈值 | 0.5，即 50% |

数学边界：\(N \ge N_{\min}\)，\(h > 0\) 且有限。其中 \(N\) 是文件观测行数，\(N_{\min}\) 是最少行数，\(h\) 是大幅变动阈值。代码在 `DataConfig.__post_init__` 检查参数，在 `load_prices_csv` 检查实际行数。

**手算验证：** 两行价格满足最少一行的要求；将最少行数设为三会报错。阈值设为 0、负数、NaN 或无穷大均无效，对应 `tests/test_config.py` 和 `test_min_rows_is_configurable`。

`planned_strategy` 中的 60 日回看、前两名、每周评估，以及 `planned_backtest` 中的初始资金、1 个观测日延迟、手续费与滑点等均为**后续设计草案**，当前没有执行或完整验证。5 个基点手续费加 5 个基点滑点只是教学假设，不是任何券商报价；1 个基点等于 0.01%，即小数 0.0001。未来接入正式研究前应核对交易单位、税费、汇率、现金收益与成交可行性。

## 4. 核心模块二：CSV 读取与数据质量

**解决的问题：** 策略运算前先确认日期和价格可以被明确解释。每行代表同一个观测日，每列代表一个资产。完整契约见 `data/README.md`。

记 \(P_{t,i}\) 为资产 \(i\) 在第 \(t\) 个观测日的价格：\(i\) 是资产编号，\(t\) 是按时间递增的行编号，不是自然日天数。要求每个价格为有限实数且 \(P_{t,i}>0\)。代码用 `pd.to_numeric` 转成数字，用 `np.isfinite` 排除 NaN 和无穷大，再检查正值。

用于复核异常的相邻观测简单收益为：

\[
r_{t,i}=\frac{P_{t,i}}{P_{t-1,i}}-1,\qquad |r_{t,i}|>h
\]

其中 \(r_{t,i}\) 是两个相邻观测之间的价格变化比例；\(t-1\) 是前一行；\(|\cdot|\) 表示绝对值；\(h\) 为配置阈值。首行没有前一行，因此不定义首行收益。代码用 `prices.pct_change(fill_method=None).iloc[1:]` 对应公式，不填补数据，也不计算组合收益。

**手算验证：** 100 → 110 对应 \(110/100-1=0.10\)，即 +10%；200 → 180 对应 −10%。100 → 160 为 +60%，超过 50% 阈值，因此出现在 `large_moves` 表中。100 → 150 恰好 +50%，不满足严格“大于”的条件，不会触发。测试分别检查正负变动和阈值边界。

缺失价格、重复或乱序日期、非法日期、重复列、缺少/额外资产、非数值、非正数、无穷大、溢出与不规则 CSV 都会报错。读取器不排序、不删行、不填值、不剪裁价格。大幅变动会保留在原始输出，并附带日期、资产、收益供人工复核。

```python
from etf_momentum.config import load_data_config
from etf_momentum.data import load_prices_csv

config = load_data_config("config/research.json")
loaded = load_prices_csv("data/synthetic_prices.csv", config)
print(loaded.prices.head())       # DatetimeIndex + float64 资产列
print(loaded.large_moves)         # 异常复核表，可能为空
```

**检查的边界：** 读取器不能证明数据真实，也不能识别缺失交易日、错误复权、停牌、时区错位或幸存者偏差。没有交易所日历时不重采样；若日期间隔跨多天，上述收益是跨该间隔的收益，不能直接当作单日收益年化。研究真实 ETF 时应先提供数据来源、授权、币种、复权口径与可用时间。

## 5. 核心模块三：可复现与时间边界测试

**解决的问题：** 把“应该正确”变成可重复的检查。`pytest` 覆盖手算结果、异常输入、配置、CLI 和文件不被修改。

令 \(D\) 表示一个有效价格文件，\(L(D)\) 表示读取结果。相同输入重复读取应满足 \(L(D)=L(D)\)，此处等号表示日期、列顺序、数值和复核清单完全相同。测试还会修改第一次读取的结果，确认第二次结果不受影响。

若 \(D'\) 只改变 \(T\) 之后的有效价格，要求 \(L(D')_{\le T}=L(D)_{\le T}\)。\(T\) 是选定截止日期，\(\le T\) 表示仅比较该日期及此前行。测试将未来价格从 120 改为 900，核对过去价格和过去异常清单不变；历史空值也不能被未来价格填补。

这些只是**读取层**的时间边界检查，不证明尚未实现的策略或回测没有泄漏。读取器是完整文件质量检查，会拒绝任何位置的坏数据，不能当作逐日在线数据服务。

## 6. 下一轮的数学与时间约定（尚未实现）

动量拟定义为 \(M_{t,i}=P_{t,i}/P_{t-L,i}-1\)，其中 \(M_{t,i}\) 是动量，\(L\) 是回看间隔，默认 60 个交易观测间隔。因此至少需要 **61 个价格观测**，不是 60 行价格。例如第 0 行为 100、第 60 行为 115，动量为 15%。当前读取器只要求至少一行；策略模块将另行验证预热窗口，不以填补历史数据凑足窗口。

计划在已知本期收盘价后生成目标，下一交易观测日收盘模拟成交；成交前的价格变化由旧持仓承担，新持仓仅参与成交后的区间收益。每周评估时点、假期处理和排名并列规则将在实现前明确，并用时间线及未来数据扰动测试验证。前两名的目标权重各为 1/2，但成交成本意味着现金与净值必须单独对账。

比赛约束暂按用户提供的“日均持仓率 ≥50%、累计空仓 ≤10 个交易日”记录。未来必须明确评估区间、预热期和持仓率分母，展示原始统计与是否达标；目前均为**未评估**。不通过裁掉空仓日、隐藏异常或选择最优样本来制造达标或盈利结论。
