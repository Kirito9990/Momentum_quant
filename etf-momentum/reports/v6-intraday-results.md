# V6 日内与隔夜研究验收

研究日期 2026-12-10，香港时间。预登记提交 `32f4f41`。

**研究判断：保留隔夜收益分解作为研究证据。停止调参，日线 D/E 均未达到前瞻门槛。** 如随后审批专业行情，优先做 I4 执行核验，先测冻结订单的价格和成交时机。I1–I3 保留原登记，实测证据仍缺。

## 1. 数据验收

- Yahoo Finance 免费日线，SPY、QQQ、IWM 原始快照共同覆盖 **2000-05-26 至 2026-11-30，共 6,667 场**。请求范围中 2000-05-22 至 05-25 的四场只有 SPY 和 QQQ 有数据，IWM 最早观察日是 05-26。共同范围内部覆盖完整。按 XNYS 核验时间标签、检查 OHLC 同日区间、正成交量、重复、行动字段和最后一场。日线日期对应纽约交易场。[IWM 基金说明](https://www.ishares.com/us/products/239710/ishares-russell-2000-etf)
- 因 SMA20 及进入前一场已知信号，所有候选使用共同评估起点 **2000-06-27**，全期 **6,646 场**。研究段 4,657 场，2019–2022 验证段 1,008 场，2023 至截止日历史检验段 981 场。使用实际基金历史。三只大型存续 ETF 的事后固定选择限制外推，历史段也不能视为真正未见。
- 按 Yahoo 同一份额口径恢复名义开、收盘及分配金额，再在拆分日调整前收份额。记录 IWM 2005-06-09 的拆分，SPY/QQQ/IWM 分别有 107/90/107 个分配事件日。单次最大推导收益与 Yahoo 复权收盘收益差分别为 2.52/0.71/1.26 bps，记录最大差日期；均值绝对差均小于 0.007 bps。供应商复权与现金应收模型属于两种实现，尚缺独立拍卖及公司行动来源复核。归因最大误差 2.23×10⁻¹⁶；历史截断前后的一致性检查通过。SHA-256 与环境见 [清单](v6-results/manifest.json)，诊断见 [数据质量](v6-results/quality.csv)。
- 本地保留原始 OHLC 缓存。结构化输出是聚合结果。Yahoo 开、收盘字段仅作日线价格代理，缺乏实际竞价标记、盘中报价和可成交量。分配权益于除息日归前收持有人，按应收记经济收益。日线未提供付款时间或历史逐日结算现金，此处不能证明名义现金可立即再投。价格指数与现金应收约束下的实际账户账本可能不同。

## 2. 全期收益分解与归因

设 S 为本场拆分后份额倍率，O/C 为本场名义开收价，P 为前收名义价，D 为每份除息权益。收盘到收盘总收益为 S(C+D)/P−1，可拆成 S·O/P−1、S·D/P、S(C−O)/P。三项统一用前收基数，可以相加。C 的独立财富指数用 C/O−1 折算本场开盘本金。B 与 C 的几何年化数字各自复利，不能把两项年化数字相加。风险份额用各分量与总日收益的协方差除以总日收益方差。

- **SPY**：买入持有 **8.20%**，隔夜 **6.95%**，日内 **1.16%** 年化。前收基数下隔夜价格、分配及日内收益三项的算术年化贡献为 5.59、1.76、2.35 个百分点。
- **QQQ**：买入持有 **8.36%**，隔夜 **10.67%**，日内 **−2.08%** 年化。三项算术年化贡献为 10.47、0.65、0.21 个百分点。
- **IWM**：买入持有 **7.92%**，隔夜 **13.03%**，日内 **−4.52%** 年化。三项算术年化贡献为 11.83、1.29、−2.66 个百分点。
- 日内分量解释全期总日收益方差约 **65%–71%**。历史检验段三只隔夜均为正，日内 SPY/QQQ 为正、IWM 为负。完整 [归因表](v6-results/attribution.csv) 和 [逐年结果](v6-results/annual_returns.csv) 保留所有三只资产。

纽约联储研究描述美国股指期货在欧洲开盘时段的漂移，Gao 等研究的是首段到尾段的 ETF 日内关联。本轮日线证据未定位隔夜哪个小时提供收益，Gao 型信号还需分钟行情。[纽约联储](https://libertystreeteconomics.newyorkfed.org/2021/05/the-overnight-drift-in-us-equity-returns/) · [Gao 等](https://doi.org/10.1016/j.jfineco.2018.05.009)

## 3. 条件隔夜与开盘跳空

D 在 t−2 收盘得出信号，研究以 t−1 收盘进、t 开盘出。A/B/C 时段指数是研究归因，条件 D 与无条件 B 成本对照同用双边交易成本，费用各按入场、退出名义金额计。无仓日为零现金收益。单位成本盈亏平衡为终值等于本金所允许的最高单边费率。已登记 0/1/2/5/10/15 bps、全年及危机窗口均见 [全面指标](v6-results/metrics.csv) 及 [盈亏平衡](v6-results/break_even.csv)。

- **D 的全期盈亏平衡**：SPY **1.13**、QQQ **1.81**、IWM **3.04 bps**。历史检验段分别为 **1.70、2.58、3.14 bps**。历史检验段单边 2 bps 的年化净收益分别为 **−1.04%、+1.96%、+3.38%**，5 bps 降至 **−10.82%、−7.82%、−5.28%**。2 bps 情景下全期每次平均净收益约 **−1.61、−0.16、+2.31 bps**，胜率约 **49.6%、52.2%、52.5%**。双边换手代理约为每年本金的 **321、309、297 倍**，按每次一买一卖名义规模估算。
- **D 相对无条件 B**：历史检验段 2 bps 下年化净收益差为 **−3.61、−5.70、−1.10 个百分点**；20 场 Bootstrap 的 95% 区间分别约 **[−9.60, +4.03]、[−13.79, +5.28]、[−10.16, +11.27]**。三个区间均跨零。2 bps 下疫情前期三只均录得正累计收益，2022 年则全部为负（约 −15.46%、−20.57%、−8.46%）。过去的时段溢价不足以推导出长期稳定的条件优势。
- **E**：历史检验段负跳空事件数 **114、180、193**。条件日与全时段同日开收到收均值差约 **+14.80、−2.02、+14.33 bps**。20 场区块区间分别约 **[−6.47, +32.48]、[−14.98, +11.64]、[−1.20, +28.49] bps**，Holm p 约 **0.659、1.000、0.354**。跨场诊断均值差 **+10.39、+7.86、+14.52 bps**，连续变量 Spearman 仅约 **−0.011、−0.016、+0.045**。这些是开盘后信息的描述，存在共享开盘报价的测量误差，实际成交收益、价差承受力及开盘后执行仍待专业行情验收。见 [预测诊断](v6-results/gap_diagnostics.csv)。
- 推断采用同一日期配对的非循环连续区块，预登记跨度 5、20、60 场。区块 20 的六个预登记检验采用 Holm 校正，分段与其他时段为描述性结果。完整 [Bootstrap](v6-results/bootstrap.csv) 保留原始和主区块校正结果。
- D 在单边 2 bps 下与冻结 V1 的日收益 Pearson 相关为 **0.124–0.158**，与 no_daily_macro 为 **0.121–0.155**，与 V3-B 为 **0.181–0.234**。完全按归档日期对齐，2019-07-01 至 2026-11-30，共 1,865 场。低相关同时受不同时段、约四成零敞口日和收益测量时间影响，尚未证实独立净 Alpha。详见 [相关性](v6-results/correlations.csv)。

## 4. Databento 成本与后续执行验收

此前账户级只读元数据已确认 **SPY、EQUS.SUMMARY、ohlcv-1d、2025-12-18 00:00 至 12-23 00:00 UTC** 的估价为 **$0.000004693866**，覆盖字段给出该日线自 2024-07-01 起，截点时至 2026-12-09 00:00 UTC；请求未提取行情。该范围包含 3 个常规交易日，真实 API 记录计数未返回。样本、完整预算、EQUS.MINI 分 schema 账户覆盖及赠额余额的未知项保留在 [询价清单](v6-results/databento-budget.json)。

- 最小样本包含 XLE 同期日线、三只 ETF 的 2025-12-19 RTH 分钟 OHLCV、同日 SPY 开盘和尾盘各三分钟 BBO、三只 ETF 次一交易场尾盘三分钟独立样本。完整询价为 2024-07-01 至 2026-12-01 左闭右开的三只 ETF 分钟及 SPY BBO 全天上界，按实际 schema 覆盖裁剪。官方披露 EQUS.MINI 产品历史从 2023-03-28 起，此日期属于产品目录口径。EQUS.MINI 报价来自选定交易场所，成交价格和数量需独立验收。[EQUS.MINI 规范](https://databento.com/docs/datasets/equs-mini) · [目录起点](https://databento.com/blog/databento-us-equities-mini-now-available)
- 用户的邮件确认最初获得 **$125 团队共享赠额**。官方通常在发放后六个月过期，当前团队余额及实际到期日需在 Portal 的 Billing 确定。建议初始样本额度最多 **$1**，以真实询价及用户另行批准为准，完整研究需单独审批。本次没有新行情支出。报价工具只调用 `get_dataset_range`、`get_cost` 和 `get_record_count`。[收费与赠额 FAQ](https://databento.com/docs/faqs/usage-pricing-and-data-credits) · [Billing 指南](https://databento.com/docs/portal/billing)
- Codex 终端未能继承用户原 Windows PowerShell 的授权变量，浏览器清单也没有可复用的 Databento 标签。下一步仅在仍有该变量的 PowerShell 用以下报价命令。只需向研究交付估价、记录数、覆盖范围与余额/到期日。密钥由用户保留在本地。

```powershell
$project = 'D:/CDS/quant/momentum_quant/Momentum_quant/etf-momentum'
$v6 = 'C:/Users/cuber/.codex/worktrees/v6-intraday-overnight/Momentum_quant/etf-momentum'
$env:PYTHONPATH = "$project/data_cache/pro_data_sdk"
& "$project/.venv/Scripts/python.exe" "$v6/27_v6_databento_quotes.py"
```

I1–I4 仍停在预登记，当前没有实际价差、时延、撮合容量、整股或现金结算实验。下一阶段优先以少量固定时间的双边报价核对同一已冻结订单的成交成本，区分价差与择时损益。模拟报价必须满足订单时点、报价有效性和可成交数量约束。按当时适用结算周期检查现金，拒绝用前收或同日有利报价替代。[Databento BBO 定义](https://databento.com/docs/schemas-and-data-formats/bbo) · [SEC T+1 说明](https://www.sec.gov/resources-for-investors/investor-alerts-bulletins/new-t1-settlement-cycle-what-investors-need-know-investor-bulletin)

## 5. 比赛与复现

公开规则设双路径门槛，日均持仓率至少 50% 且累计空仓至多十个交易日，或日均换手率至少 100%。公开材料未核实盘中仓位的采样时点、盘中平仓的空仓认定及同场双边成交如何计换手。日内平仓或隔夜在开盘退出的策略均不能用本报告的暴露或换手代理换算官方参评资格。Round 5 本地授权目录检查仅计文件数量，仍为 **0 份 Activity CSV** 且缺成交确认报告，维持真实资格未知。[赛事实务规则](https://fundconnecthk.com/zh-cn/quant-league/)

在 V6 工作树运行下列命令。去掉 `--refresh` 可使用本地封存快照复核本次哈希；供应商日后修订行情可能导致新旧快照不同。归档目录读取已有 V3 同期研究日收益，不复跑前序策略。

```powershell
$project = 'D:/CDS/quant/momentum_quant/Momentum_quant/etf-momentum'
$v3 = 'C:/Users/cuber/.codex/worktrees/v3-adaptive-multi-asset/Momentum_quant/etf-momentum'
$env:PYTHONPATH = "$PWD/src"
& "$project/.venv/Scripts/python.exe" -m pytest
& "$project/.venv/Scripts/python.exe" 26_v6_overnight_research.py `
  --cache "$project/data_cache/v6" `
  --archive "$v3/reports/generated/v3/common" `
  --output "$PWD/reports/generated/v6-replay" --refresh
```

本地验收：150 项测试全部通过，其中新增 6 项日线及 2 项询价测试。使用相同封存输入重放，9 份日线结果文件的 SHA-256 与交付文件一致。
