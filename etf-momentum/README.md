# 月度 ETF 双动量研究

每月最后一个交易日计算 SPY、QQQ、IWM、MDY 的动量，最多配置两只。单只风险 ETF 的目标上限为 50%，其余配置给 SHY。项目提供历史回测、八组参数的样本内外对比和手动整数股数表。

在本目录使用 Python 3.12 建立项目环境。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/python -m pytest
```

Windows PowerShell 可用 `py -3.12 -m venv .venv` 建环境，后续将解释器换成 `.\.venv\Scripts\python.exe`。Windows 尚未实测。

| 入口 | 用途 |
|---|---|
| `1_run_backtest.py` | 与 SPY 买入持有比较，生成净值与回撤图 |
| `2_param_sensitivity.py` | 扫描八组参数并分样本内外报告 |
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

首次运行需要联网下载公共历史行情。运行示例、计算口径和手算练习见 [月度使用指南](MONTHLY_GUIDE.md)。实测环境与结果见 [验收记录](reports/monthly-verification.md)。
