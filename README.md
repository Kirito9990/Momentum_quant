# Momentum Quant

用 Python 研究美股行业 ETF 的月度动量轮动。**v1.0.0 冻结模型**从 11 只行业 ETF 中筛选动量排名靠前的 3 只，按 60 日逆波动率分配权重，并在风险条件未通过时转向 TLT、GLD 或 SHY。项目用于历史回测和模拟盘手工调仓估算。

- [安装、运行和冻结参数](etf-momentum/README.md)
- [策略公式与月末清单使用指南](etf-momentum/MONTHLY_GUIDE.md)
- [历史对照实验与测试记录](etf-momentum/reports/monthly-verification.md#行业加权与排名滞回验收)
