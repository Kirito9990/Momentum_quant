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
| `3_monthly_signal.py` | 显示最近已完成月末的目标权重和手动股数，支持 `--holdings` |

首次运行需要联网下载公共历史行情。运行示例、计算口径和手算练习见 [月度使用指南](MONTHLY_GUIDE.md)。实测环境与结果见 [验收记录](reports/monthly-verification.md)。
