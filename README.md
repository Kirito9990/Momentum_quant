# Momentum Quant

用 Python 研究美股行业 ETF 的月度动量轮动。月末信号从 11 只行业 ETF 中最多选出 3 只排名靠前且动量为正的标的，并按 60 日逆波动率计算目标权重。项目用于历史回测和模拟盘手工调仓估算。

`v1.0.0` 固定策略规则，`v1.0.0-paper` 固定整股执行、每日模拟盘账本与现金审计。回测、测试和模拟盘脚本在本地 Python 环境运行。

- [安装、运行和冻结参数](etf-momentum/README.md)
- [策略公式与月末清单使用指南](etf-momentum/MONTHLY_GUIDE.md)
- [执行基线、81 项测试记录与行情快照](etf-momentum/reports/monthly-verification.md#执行基线与行情快照)
