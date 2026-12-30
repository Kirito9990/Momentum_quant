# V5-A Exploratory Equity Signal Study

[English](#english) · [简体中文](#简体中文)

## English

### CV wording

Designed a Codex-assisted study of four price and volume signals across 24 month-ends, with 500 U.S. stocks per month. Rank IC, quintile analysis, and block bootstrap found no robust evidence of next-month return predictability in this sample.

Research dated 2026-12-10, Hong Kong time. The supplemental protocol was preregistered in commit `3c0617e`. The original issuer-level Top 500 protocol remains in place.

**This exploratory study used historical stock cross-sections. None of the four price and volume signals showed a stable positive Rank IC, and the prerequisites for the formal A–F portfolio backtests remained unmet.**

### Sample and coverage

- The study uses 24 New York month-end signals from 2024-01 through 2025-12. Each return label spans from the next session's close to the first session's close after the following month-end. The sample includes U.S. common stocks on XNYS or XNAS covered by Index One. Selection used positive nominal market capitalization available on the signal date, deduplication by share-class FIGI, and a historical liquidity screen, leaving 500 securities at each month-end. All four signals use the same sample.
- The historical listings contained 3,959–4,134 rows per month, of which 3,788–3,884 had positive same-day market capitalization. The vendor excludes `is_archived` rows. Their total count and historical distribution remain unknown. Each month, 9–11 issuers had multiple securities sharing the same issuer key. Those issuers accounted for **12.62%** of sampled market capitalization on average, with a range of **11.43%–15.47%**. This measures the entire exposure to those issuers. Incremental duplication was not estimated. The sample covers the vendor's available securities and does not represent the full U.S. equity universe.
- On three historical dates, rerunning the study with data cut off at the final month-end session reproduced the same universe and four signal hashes as the run with later data. The exchange calendar determines the 127-session lookback. Later quotes and termination outcomes enter only the return labels. Two years is a short observation period, and missing historical records limit what the study can infer.
- Liquidity was used for eligibility and group diagnostics. Subsequent risk models require historical industry and factor data suitable for neutralization. Residual momentum, value, and profitability quality remain on hold, with no estimated historical substitutes.

### Signal results

The quintile assignments include every security that can be scored. Rank IC measures the rank correlation between the signal and subsequent returns for observations with verified labels. The primary test uses three-month blocks, 1,000 bootstrap resamples, and a Holm correction across four signals.

- **Price momentum.** Mean Rank IC **+0.0093**, ICIR **+0.051**, and primary 95% interval **[−0.0620, +0.0654]**. Mean IC was **+0.0251** in 2024 and **−0.0065** in 2025. The complete-case mean monthly Q5−Q1 spread was **+0.95 percentage points**, or **+1.17 percentage points** in the total-loss stress case.
- **Low volatility.** Mean Rank IC **−0.0296**, ICIR **−0.130**, and interval **[−0.1448, +0.0706]**. Mean IC was **+0.0020** in 2024 and **−0.0612** in 2025. The complete-case mean monthly Q5−Q1 spread was **−1.16 percentage points**, or **−1.12 percentage points** under stress. The signal retained its preregistered direction.
- **Short-term reversal.** Mean Rank IC **+0.0007**, ICIR **+0.005**, and interval **[−0.0479, +0.0460]**. Mean IC was **+0.0382** in 2024 and **−0.0367** in 2025. The complete-case mean monthly Q5−Q1 spread was **−0.21 percentage points**, or **−0.37 percentage points** under stress.
- **Change in trading activity.** Mean Rank IC **+0.0037**, ICIR **+0.042**, and interval **[−0.0265, +0.0319]**. Mean IC was **−0.0128** in 2024 and **+0.0203** in 2025. The complete-case mean monthly Q5−Q1 spread was **+0.41 percentage points**, or **+0.12 percentage points** under stress.
- All four adjusted p-values were **1.00**. Giving each issuer equal weight yielded mean ICs of **+0.0088, −0.0312, −0.0005, and +0.0040**, respectively, leaving the conclusion unchanged. The quintile results are averages of return labels before costs. They reflect differences in exposures and in which events could be verified. They provide exploratory evidence only, without an executable portfolio or independent forward results.

[Signal statistics](v5a-security-results/factor_statistics.csv) · [Quintiles and stress test](v5a-security-results/quintile_summary.csv) · [Yearly stability](v5a-security-results/yearly_ic.csv)

### Unverified return labels and corporate actions

- Of 12,000 sampled security-months, 11,963 had eligible daily return labels and **37 were unverified (0.308%)**. Of these, 9 had a recorded delisting before exit and 28 had an unusual or unapproved corporate action. There were no additional missing labels from absent entry, exit, or holding-period quotes. At the research cutoff, unverified labels accounted for **0.187%** of assigned market capitalization on average across months, peaking at **1.383%** on 2025-11-28. The figures cover the sampled rows and say nothing about securities absent from the vendor archive.
- The corporate actions and price continuity checks covered every sampled holding window. They found 3,437 approved dividend and 28 approved split records by security and window. The review also flagged spin-offs, mergers, attribute changes, tender offers, and unapproved or withdrawn events. An event may appear in adjacent windows, so the counts do not measure unique events or payments. Ordinary labels use adjusted closes that pass date and volume checks. Mergers and similar events go into a separate review queue.
- Missing labels varied by quintile. Q1–Q5 counts were **11/8/7/5/6** for momentum, **8/10/4/8/7** for low volatility, **3/5/9/13/7** for reversal, and **5/4/10/6/12** for trading activity, with 2,400 security-months per quintile. The preregistered stress test assigns a **−100%** loss of long capital as a scenario only. Actual recoveries and any evidence-based upper bound remain unknown.
- The terminal proceeds module validates **amounts receivable, share entitlements, ranges of contingent value, and dates when cash becomes available** separately. The model carries forward only verified and priceable entitlements from existing positions, with listing eligibility checked where applicable. Signals before the event remain unchanged. The last quote is never substituted for terminal proceeds. Independent primary sources verify TWTR's cash consideration, XLNX's share exchange, and SIVBQ's cancellation without final distribution. WBA's cash component is verified, while the contingent right remains uncertain. The 37 unverified observations retain their assigned quintiles. Actual payment dates and full terminal accounting still lack systematic verification. [TWTR filing](https://www.sec.gov/Archives/edgar/data/876661/000087666122000890/ruleprovisionnotice.htm) · [XLNX closing](https://www.sec.gov/Archives/edgar/data/743988/000110465922021762/tm226258d1_8k.htm) · [SIVBQ cancellation](https://www.finra.org/sites/default/files/2024-11/UPC-82-2024-SIVBQ%2CSIVPQ.pdf) · [WBA closing](https://www.sec.gov/Archives/edgar/data/1618921/000119312525190603/d87240d8k.htm)

The review rechecked 7 unverified security-windows across three higher-risk cross-sections and found independent documentation for the public terms of 6. The economic receivable for Kellanova was calculated as **+0.518%** of the nominal purchase cost, with the vendor's cash terms matching the NYSE record. No qualifying dividends were identified during the window. The date the cash became available was still unverified. This accounting check sits outside the formal sample. The original 37 missing labels and the registered factor results are unchanged. The other 30 security-windows remain in the reconciliation queue. [High-risk event review](v5a-security-event-review.md) · [Kellanova reconciliation](v5a-security-results/kellanova-reconciliation.json)

### Forward evidence and requirements for formal backtests

- The first actual forward observation occurred at **2026-12-10 14:38:51 Hong Kong time**, using the completed December 9 New York session. The vendor-side hash included permanent IDs, selection market capitalizations, issuer keys, and price factors for all 500 selected securities. Retention rights for the raw inputs lacked written confirmation, so the archive stores only a hash and aggregate data, along with a record that the vendor did not disclose the data version. The hash cannot reconstruct the underlying cross-section. This observation involved no funds or orders. [First archived observation](v5a-security-results/forward-2026-12-09.json)
- **Verified for the bounded sample:** same-day market capitalization, observation windows, price cutoffs, high-level event screening, and aggregate diagnostics. **Still open:** completeness of the archive and security master, economic entitlements and executability for the 37 cases, issuer deduplication and the issuer-level benchmark, historical industry classifications, and formal next-session close execution including fees, whole shares, and settlement. A–F portfolio results and formal comparisons against the frozen benchmarks remain pending. The ETF baselines were not rerun.
- The authorized Index One operation catalog confirmed that the current parameters cannot recover `is_archived` rows. The vendor still needs to clarify the scope of exclusions, licensed access to point-in-time records, and fields for cash, share-exchange, and contingent consideration. Access to a plan does not establish the right to store or redistribute raw data. The public evidence is limited to aggregate outputs. [Vendor pricing](https://indexone.io/pricing) · [Data terms](https://indexone.io/terms)

### Reproduction

Use the original research branch and its authorized Index One OAuth connection. Build each part from `--part 0` through `--part 3`. Keep the output aggregates local and preserve the archive trail. Old snapshots are used for retrospective validation only and cannot serve as new forward observations.

```powershell
$env:PYTHONPATH = "$PWD/src"
python 29_v5a_security_diagnostics.py build --output reports/generated/factor-part0.json --part 0
python -m etf_momentum.v5a_mcp_previews --worktree "$PWD" --plan reports/generated/factor-part0.json --output reports/generated/v5a-evidence
python 29_v5a_security_diagnostics.py summarize --input reports/generated/v5a-evidence --output reports/generated/v5a-summary
```

The original local regression suite passed 142 tests. Five new tests covered missing-label placements, signal date cutoffs, trading halts, cash and share consideration, and documented cancellation without distribution.

---

## 简体中文

### V5-A 证券级探索性因子研究

### 简历表述

设计研究并用 Codex 辅助检验四个价格与成交量信号，覆盖 24 个月末截面，每期 500 只美股。Rank IC、五分组和区块 Bootstrap 检验未发现稳健的次月收益预测证据。

2026-12-10 香港时间。补充预登记提交 `3c0617e`。原发行人级 Top 500 独立协议仍有效。

**取得了真实股票截面结果。四个价格和量能因子均未显示稳定的正向 Rank IC，正式 A–F 回测继续受阻。**

### 样本和覆盖

- 固定使用 2024-01 至 2025-12 的 24 个纽约月末信号及下一场收盘至下个月月末后一场收盘的结果标签。限定 Index One 覆盖范围内的 XNYS/XNAS 美国普通股，同日正历史市值名义筛选，股类 FIGI 去重，历史流动性过滤后每个截面取 500 行。四个因子都用这组股票，不存在按因子择取的不同母池。
- 历史上市行数为 3,959–4,134，同日正市值行数为 3,788–3,884。供应商仍无条件排除 `is_archived` 行，未取得遗漏证券总量及历史分布。每月多个证券行共用发行人键的发行人为 9–11 个，合计市值平均 **12.62%**，区间 **11.43%–15.47%**。该比例是受共同发行人影响的完整名义敞口，不能理解为重复计算的增量。样本不代表完整美国股票池。
- 用三个历史月末末场作截断再运行，选样和四因子内容哈希与包括后续行情的同一月诊断一致。过去 127 场的数据按交易所实际日历截断，之后的报价和终止结果只进入标签。当前两年观察期短；历史点位的参考档案保留仍影响可辨识性。
- 流动性只用于准入和分组观察。后续风险模型还需实际行业和因子中性化数据。残差动量、价值与盈利质量继续暂停，没有给这些字段填历史估计。

### 因子结果

每行保留全体可评分证券的 quintile 位置。排名相关性只纳入可核实例，固定主三个月区块、1,000 次 Bootstrap 和四重 Holm 校正。

- **价格动量**：平均 Rank IC **+0.0093**，ICIR **+0.051**，主 95% 区间 **[−0.0620, +0.0654]**。2024 与 2025 年均值分别 **+0.0251、−0.0065**。完整案例 Q5−Q1 月均差 **+0.95 个百分点**，全损压力下 **+1.17 个百分点**。
- **低波动率**：平均 Rank IC **−0.0296**，ICIR **−0.130**，区间 **[−0.1448, +0.0706]**。2024 与 2025 分别 **+0.0020、−0.0612**。完整案例 Q5−Q1 月均差 **−1.16 个百分点**，压力下 **−1.12 个百分点**。保持预登记方向。
- **短期反转**：平均 Rank IC **+0.0007**，ICIR **+0.005**，区间 **[−0.0479, +0.0460]**。2024 与 2025 分别 **+0.0382、−0.0367**。完整案例 Q5−Q1 月均差 **−0.21 个百分点**，压力下 **−0.37 个百分点**。
- **成交量变化**：平均 Rank IC **+0.0037**，ICIR **+0.042**，区间 **[−0.0265, +0.0319]**。2024 与 2025 分别 **−0.0128、+0.0203**。完整案例 Q5−Q1 月均差 **+0.41 个百分点**，压力下 **+0.12 个百分点**。
- 四项校正 p 值均为 **1.00**。发行人等权样本的四项平均 IC 分别为 **+0.0088、−0.0312、−0.0005、+0.0040**，不改变证据结论。五分组是未扣费的标签均值，包含敞口和事件选择性差异；分组收益不能解释成策略可实现净收益或提前冻结后的前瞻结果。

[因子统计](v5a-security-results/factor_statistics.csv) · [五分组与压力](v5a-security-results/quintile_summary.csv) · [逐年稳定性](v5a-security-results/yearly_ic.csv)

### 未核实标签和公司行动

- 在全部 12,000 个入样证券月中，11,963 个有合格日线结果标签，**37 个未核实（0.308%）**。离场前参考退市 9 个，异常或未批准公司行动 28 个。无额外进入、退出或持有期缺报价标签。截止时未核实标签的入组市值占比月均 **0.187%**，最高 **1.383%**（2025-11-28 截面）。这些数值只覆盖已入样行，无法衡量被供应商归档剔除的证券。
- 对所有入样持有期检索 CAS 与行情连续性。发现批准的股息 3,437、拆股 28 个证券窗口事件记录。另有分拆、合并、属性变更、要约及未批准／撤回事件。CAS 计数属于证券窗口，可能在相邻窗口重复，不能解释为唯一事件数或实际到账次数。普通标签用符合有效日期与成交量门槛的复权收盘，合并等项目通过显式审核队列处理。
- 各组未核标签数量并不均匀。动量 Q1–Q5 缺失为 **11/8/7/5/6**；低波 **8/10/4/8/7**；反转 **3/5/9/13/7**；量变 **5/4/10/6/12**，各组分母均 2,400 个证券月。全损压力用已登记的 **−100%** 多头本金损失场景，不用于填补实际交易。缺失标签的实际回收和无证据约束的表现上界保持未知。
- 终止权益模块将**经济应收、股票份额、或有价值区间和现金可用日**分开验证。只有可上市、可定价、现有持仓的已验证权益才可用；事件发生前保持原信号。不以最新价代替终止资产。TWTR 的现金对价、XLNX 的换股条款和 SIVBQ 的最终无分配注销有独立权威证据；WBA 的现金部分已确认，或有权利仍不可作为确定现金。样本内 37 个未核标签保持原组位，尚未批量覆盖真实付款日期和全部终止账务。 [TWTR 备案](https://www.sec.gov/Archives/edgar/data/876661/000087666122000890/ruleprovisionnotice.htm) · [XLNX 交割](https://www.sec.gov/Archives/edgar/data/743988/000110465922021762/tm226258d1_8k.htm) · [SIVBQ 注销](https://www.finra.org/sites/default/files/2024-11/UPC-82-2024-SIVBQ%2CSIVPQ.pdf) · [WBA 交割](https://www.sec.gov/Archives/edgar/data/1618921/000119312525190603/d87240d8k.htm)

高风险的三个截面共复核 7 个未核证券窗，独立文件证实其中 6 个的公开事件条款。Kellanova 的实际经济应收可计算为买入名义成本的 **+0.518%**，CAS 的现金内容与 NYSE 一致。已核到窗口内无合资格的持有期股息，实际现金可用日期仍空缺。这是正式样本之外的账务复核，原有 37 个缺失标签和因子结果保持登记口径。其余 30 个证券窗保留在待对账队列。 [高风险事件复核](v5a-security-event-review.md) · [Kellanova 对账](v5a-security-results/kellanova-reconciliation.json)

### 前瞻证据与正式闸门

- 真实第一次观测是 **香港 2026-12-10 14:38:51**，使用已收盘的纽约 12 月 9 日数据。500 个选中证券的永久标识、选样市值、发行人键和价格类因子内容均参与供应商侧哈希。由于原始数据保留许可未获书面确认，仅封存哈希和汇总，同步记录供应商没有披露数据版本号。单凭哈希不能独立重建原始截面。前瞻无资金及订单。 [首份前瞻记录](v5a-security-results/forward-2026-12-09.json)
- **通过**：定界样本的同日市值、观察窗口、价格截断、高层事件筛查和聚合诊断。**仍待**：历史归档和证券主档完整性、37 个个案的经济权益与可成交性、发行人真实去重和基准、行业历史、正式次场收盘成交与费用／整股／结算。A–F 和与冻结基准的正式比较仍保留空缺，不重复 ETF 基线。
- Index One 的已授权操作目录确认 `is_archived` 不可通过当前参数恢复。供应商仍需说明排除覆盖、以及可授权的时点档案入口、现金和换股及或有权利的输出。由 Chat 中提供的套餐权限不能推出底层数据可保存、转发或再分发，当前仅保留聚合衍生结果。 [供应商计价](https://indexone.io/pricing) · [数据条款](https://indexone.io/terms)

### 复现

从当前项目的独立分支使用已有 Index One OAuth。对 `--part 0` 至 `--part 3` 分别构建一次。运行时只将聚合结果写至本地。保持档案目录可回溯，不重新使用旧快照顶替真实观察时点。

```powershell
$env:PYTHONPATH = "$PWD/src"
python 29_v5a_security_diagnostics.py build --output reports/generated/factor-part0.json --part 0
python -m etf_momentum.v5a_mcp_previews --worktree "$PWD" --plan reports/generated/factor-part0.json --output reports/generated/v5a-evidence
python 29_v5a_security_diagnostics.py summarize --input reports/generated/v5a-evidence --output reports/generated/v5a-summary
```

本地全量回归 142 项通过。新增 5 项覆盖缺失证券组位、信号日期裁切、停牌、现金与换股和明确无分配注销。
