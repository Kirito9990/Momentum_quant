# 行业 ETF 动量研究

**v1.0.0 冻结模型**使用行业 Top 3 轮动、60 日逆波动率加权和 20% 日度追踪止损。`3_monthly_signal.py` 生成模拟盘整股调仓清单，`12_run_volatility_adjusted.py` 复现选定配置及其对照实验。

| 模块 | 冻结规则 |
|---|---|
| 行业选择 | 11 只 SPDR 行业 ETF，按 63、126、252 个交易日复权收益率的平均值排名。前三名中只保留正动量标的，关闭排名滞回。 |
| 权重 | 60 日逆波动率加权，单只行业 ETF 的目标权重上限为 50%。 |
| 月末入场 | SPY 收盘价和 SMA50 都须严格高于 SMA200。进攻池锁定时，TLT 或 GLD 须同时满足正动量和高于自身 SMA200，合格者中得分最高的一只接收防守资金，两只均未通过则使用 SHY。 |
| 日度风控 | 回测中，SPY 收盘低于 SMA200 或在持行业 ETF 自持有高点回撤超过 20% 时，次交易日收盘模拟退出并转入 SHY。 |
| 模拟成交 | 月末信号在次交易日收盘模拟成交，月末调仓须超过 5 个百分点的权重差，费率为 5 bps。手工整股清单按先卖后买排列，预留 0.5% 现金。 |

实现与默认值见 [冻结配置](src/etf_momentum/config.py)。

## 安装与运行

从仓库根目录进入 `etf-momentum/`，使用 Python 3.12 建立项目环境。

```sh
cd etf-momentum
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/python -m pytest
```

Windows PowerShell 可用 `py -3.12 -m venv .venv` 建环境，后续将解释器换成 `.\.venv\Scripts\python.exe`。Windows 尚未实测。

首次运行时可用 `--refresh` 从 Yahoo Finance 下载公开行情。若已有本地快照，可改用 `--snapshot data_cache/sector_prices.csv` 离线运行。快照随数据源更新，历史验收结果对应当时的本地快照。

```sh
.venv/bin/python 12_run_volatility_adjusted.py --refresh
.venv/bin/python 3_monthly_signal.py --snapshot data_cache/sector_prices.csv
```

月末清单会提示输入模拟组合美元净值与整股持仓。日度风控由回测引擎按持仓路径评估。参数含义和输入示例见 [月度使用指南](MONTHLY_GUIDE.md#手动股数与差额)。

## v1.0.0 验收结果

2019-07-01 至 2026-11-27 的历史回测采用 5 bps 估算费率。冻结模型的夏普仅领先 0.00022，年化双边换手为 1060.28%。发布时 59 项 pytest 全部通过。[完整实验和测试记录](reports/monthly-verification.md#行业加权与排名滞回验收)

| 组合 | 年化收益 | 最大回撤 | 夏普 | 年化双边换手 |
|---|---:|---:|---:|---:|
| 冻结版行业 Top 3 | 12.04% | −17.28% | 0.67944 | 1060.28% |
| SPY/SHY 50/50 月度再平衡 | 8.43% | −16.59% | 0.67922 | 36.56% |

## 脚本索引

| 入口 | 用途 |
|---|---|
| `1_run_backtest.py` | 早期宽基模型与 SPY 买入持有对照，生成净值与回撤图 |
| `2_param_sensitivity.py` | 扫描早期宽基模型的八组参数并分样本内外报告 |
| `3_monthly_signal.py` | 生成冻结版行业 Top 3 的模拟调仓清单，支持交互输入和离线行情快照 |
| `4_run_experiments.py` | 比较 50/50 基准、四种动量窗口和 SMA200 防守版，输出 Markdown 表格 |
| `5_run_ensemble_experiments.py` | 比较复合动量与 5 个百分点调仓缓冲，报告换手、回撤和夏普是否达标 |
| `6_run_defensive_experiments.py` | 对比 TLT／GLD 防守轮动、SHY 兜底和 50/50 基准 |
| `7_run_intra_month_risk.py` | 比较日度 SMA200 熔断、15% 追踪止损及两者并用 |
| `8_run_anti_whipsaw.py` | 保留日度风控，对比月末 SMA200 入场锁对换手和回撤的影响 |
| `9_run_universal_lock.py` | 对比加入 TLT／GLD 自身 SMA200 筛选前后的全期与 2022 年表现 |
| `10_run_dual_sma_lock.py` | 对比单均线与双均线入场锁 |
| `11_run_sector_rotation.py` | 同期比较 11 个行业 ETF 的 Top 3、Top 4 等权轮动、宽基动量及 50/50 基准 |
| `12_run_volatility_adjusted.py` | 比较逆波动率加权、排名滞回及 20% 止损的八种组合 |

各阶段的复跑命令和手算练习见 [月度使用指南](MONTHLY_GUIDE.md)。
