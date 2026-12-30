# V5-B Factor ETF Portfolio Study

[English](#english) · [简体中文](#简体中文)

## English

### CV wording

Compared equal-weight, inverse-volatility, and equal-risk-contribution allocations across five factor ETFs in Codex-assisted backtests. In the historical test period, the volatility-matched factor portfolio had a smaller drawdown but lower net return and Sharpe than the SPY/SHY benchmark.

**The historical factor ETF backtest covered seven candidates and benchmarks, three trading-cost levels, and 21/42/63-session windows under frozen rules.** Static factor diversification improved some tail-risk measures without improving net return or Sharpe. Dynamic allocation reduced some crisis-period losses and traded more frequently. It missed the review thresholds in the historical test period, so the study did not proceed to portfolio integration. At the time of the report, Track A still lacked complete historical universe and delisting settlement records, and the Round 5 account analysis lacked daily reports. [Preregistration](v5b-factor-etf-protocol.md) · [Track A, budget, and Round 5](v5a-data-and-budget.md)

### Data and execution

The study used Yahoo market total-return series for seven actual funds and checked coverage against the XNYS calendar. The common window ran from 2019-07-01 to 2026-11-30, covering 1,865 sessions. The longer F0–F4 sample ran from 2014-07-18 to 2026-11-30, covering 3,111 sessions. F5 and MktMatch started on 2023-01-03. Earlier returns served only to fit the volatility target. The study used archived returns for V1, `no_daily_macro`, and V3-B at 5 bps for correlation and calibration without rerunning those models. [Data quality](v5b-results/data_quality.csv) · [Data sources and SHA-256](v5b-results/manifest.json)

- Issuer inception dates were 2011-10-18 for USMV, 2013-04-16 for MTUM, VLUE, and SIZE, and 2013-07-16 for QUAL. The first observed Yahoo market close was two days later for each fund. SIZE provides relatively low market-cap exposure within U.S. large- and mid-cap stocks. [iShares fund catalogue](https://www.ishares.com/us/literature/brochure/ishares-product-list-en-us.pdf) · [USMV fund page](https://www.ishares.com/us/products/239695/ishares-msci-minimum-volatility-etf) · [SIZE fund page](https://www.ishares.com/us/products/251465/SIZE)
- Several underlying indexes changed. On 2015-09-01, QUAL moved to a sector-neutral quality index and VLUE to an enhanced value index. SIZE changed from Risk Weighted to Low Size on 2018-12-03. MTUM switched to the Momentum SR Variant on 2020-11-23. The long sample uses historical fund prices and reflects the methods in force at the time. USMV currently discloses the MSCI USA Minimum Volatility Index. The study did not confirm that its rules stayed identical throughout. [QUAL filing](https://www.sec.gov/Archives/edgar/data/1100663/000119312515403930/R220.htm) · [VLUE history](https://www.sec.gov/Archives/edgar/data/886982/000156459020033506/gs-424b2.htm) · [SIZE history](https://www.sec.gov/Archives/edgar/data/886982/000156459022035036/gs-424b2.htm) · [MTUM supplement](https://www.sec.gov/Archives/edgar/data/1100663/000119312520282941/d13854d497.htm)
- SIZE had 192 historical quote rows with zero volume and 1,427 sessions with rolling 30-session average dollar volume under USD 1 million. Its 30-session average near the cutoff was about USD 824,000. The issuer's 2026-11-06 page showed a recent 30-day median bid–ask spread of about **10 bps**. The simulation retained valuations and skipped the affected trade legs on zero-volume days while processing other eligible trades. It waited until the next monthly signal to try again. F1, F2, and F3 each had one blocked leg in the long sample and none in the common or historical test periods. The execution review added this constraint without changing candidate weights or thresholds. [SIZE liquidity statistics](https://www.ishares.com/us/products/251465/SIZE)
- The simulation used fractional shares, completed month-end targets, next-session regular closes, and immediate reuse of sale proceeds for same-session buys. Fees were charged on traded notional. ETF total returns already incorporate fund operating expenses. A zero quote provides no evidence of a fill. Positive quotes do not establish closing auction depth, slippage, or whole-share settlement. Rolling dollar volume served as a capacity proxy. The three cost levels are stress scenarios, and the fixed candidate list is subject to retrospective selection and survivorship bias.

### Static weights, tactical allocation, and risk matching

The main historical test ran from 2023-01-03 through 2026-11-30 at 15 bps per side. F0 is SPY buy-and-hold, F1 equally weights the factor ETFs, F2 uses inverse volatility, F3 uses equal risk contribution, F4 rotates by relative momentum, F5 mixes the static factor portfolio with SHY, and MktMatch mixes SPY with SHY to match the same training-period volatility target.

| Model | Annualized net return | Sharpe | Max drawdown | Information ratio vs. SPY | Annualized two-way turnover |
|---|---:|---:|---:|---:|---:|
| F0 | 19.63% | 1.113 | −18.76% | N/A | 0.00% |
| F1 | 17.13% | 1.029 | −16.46% | −0.468 | 20.96% |
| F2 | 16.23% | 1.041 | −15.75% | −0.632 | 61.46% |
| F3 | 16.09% | 1.036 | −15.67% | −0.653 | 64.89% |
| F4 | 14.67% | 0.803 | −19.91% | −0.439 | 502.55% |
| F5 | 10.36% | 1.131 | −7.76% | −0.997 | 47.18% |
| MktMatch | 11.39% | 1.212 | −8.86% | −1.001 | 43.22% |

Over the full common window at 15 bps per side, annualized net returns for F0/F1/F2/F3/F4 were 14.64%, 12.32%, 12.13%, 12.13%, and 11.45%, respectively. Full-period maximum drawdown was −35.83% for F1 and −33.72% for SPY. F1 had smaller tail losses in some short windows. F2 and F3 had slightly shallower test-period drawdowns than F1 and similar Sharpe ratios, with more trading. F3 hit a weight cap on 7 of 157 signals and never needed the solver fallback. The largest absolute deviation from a 20% risk share was 6.82 percentage points after constraints.

- F4 returned about **−3.56%** in the 2020 pandemic window, versus **−13.23%** for F0. The figures were **−9.62% versus −18.18%** in 2022 and **+25.94% versus +57.58%** in the 2023–2024 rebound. Average test-period equity exposure was 78.08%, so the defensive allocation contributed to downside protection. With costs of 5, 15, and 30 bps, its annualized net return over the same test window fell from **15.24% to 14.67% and 13.82%**. Cumulative linked contributions included +34.27 percentage points from VLUE, −6.74 from SIZE, and −3.80 from trading costs.
- F5 targeted **49.61%** in factor ETFs and MktMatch targeted **48.90%** in SPY, with the rest in SHY. Both were fitted to about **11.22%** annualized volatility in training, near the archived V3-B target. In the test period, F5 had a 1.10-percentage-point shallower maximum drawdown, a 1.04-point lower annualized return, and a 0.082 lower Sharpe than MktMatch. The trade-off provided insufficient evidence of additional returns at a matched risk budget.
- Pairwise daily factor ETF correlations in the test period ranged from about **0.483 to 0.883**, with QUAL and SIZE the most correlated. F4's daily return correlations with V1/V3-B were **0.518/0.644**. F5's were **0.570/0.715**. The correlation requirement was met, while the return, risk, and statistical thresholds were not all satisfied. [Full metrics, including Sortino, Calmar, stability, beta, and tracking error](v5b-results/metrics.csv) · [Linked asset contributions](v5b-results/contributions.csv) · [Factor correlations](v5b-results/correlations_holdout.csv) · [Risk calibration](v5b-results/risk_fit.csv)

### Block bootstrap and competition-length windows

At 15 bps in the historical test period, the 20-session block analysis gave an annualized return difference of −2.50 percentage points for F1 minus F0 with a 95% interval of [−7.59, +3.14]. The differences were −2.46 [−9.74, +6.93] for F4 minus F1, −1.04 [−3.39, +1.58] for F5 minus MktMatch, and +3.28 [−7.22, +17.64] for F4 minus MktMatch. Each primary comparison had a Holm-adjusted one-sided p-value of 1.00. F4 and F5 did not qualify for further integration. [All costs, block lengths, and intervals](v5b-results/paired_bootstrap.csv) · [Review thresholds](v5b-results/review_gates.csv)

The study used 961, 940, and 919 date-aligned windows of 21, 42, and 63 sessions, respectively. Across 63-session windows at 15 bps, median net returns for F0, F1, F4, F5, and MktMatch were **4.98%, 4.54%, 4.45%, 2.66%, and 2.90%**. Average returns in the worst 5% of windows were **−8.58%, −6.75%, −7.46%, −2.90%, and −3.61%**, respectively. The windows inherit existing simulated holdings and can overlap. They describe historical risk. Competition eligibility relies on the actual Round 5 account records and official rules. [All 63 window summary rows](v5b-results/contest_summary.csv)

### Validation and reproduction

The original suite passed **142 tests**, including 5 new cases. It produced 117 performance rows, 63 window summary rows, and 59,220 window-level rows. Each group was aligned on fees, window length, and start and end dates across all seven models. The Yahoo input snapshot, detailed window outputs, and forward records remain local.

From the original worktree, run the following with the project's Python environment. Replace `--frozen-references` with the location of the archived comparison results.

    $env:PYTHONPATH = Join-Path (Get-Location) "src"
    python 25_v5b_factor_etf.py --prices data_cache/v5b/yahoo_factors_2026-11-30.csv --frozen-references "path/to/frozen-v3-common-results" --output reports/generated/v5b-verified

---

## 简体中文

### V5-B 真实因子 ETF 回测与双路线验收

### 简历表述

用 Codex 辅助回测五只因子 ETF 的等权、逆波动率及等风险贡献配置。历史检验段中，按训练期波动率匹配的因子组合回撤较小，但扣费后收益和夏普均低于 SPY/SHY 基准。

**完成本轮要求的实际绩效研究。** Track B 在冻结规则下跑完真实基金行情、七组候选与对照、三个成本档及 21/42/63 场窗口。静态因子分散改善了一些尾部指标，未改善同期净收益或夏普。动态配置降低了部分危机损失，交易更频密，检验段也未达门槛。**这轮不进入策略融合。** Track A 仍缺完整历史股票池和退市结算，Round 5 授权目录仍缺真实日报。 [预登记](v5b-factor-etf-protocol.md) · [Track A、预算及 Round 5](v5a-data-and-budget.md)

### 数据与执行

独立获取七只真实基金的 Yahoo 市场总收益序列，校验 XNYS 预期交易日。共同区间 2019-07-01 至 2026-11-30，1,865 场。F0–F4 的长样本为 2014-07-18 至 2026-11-30，3,111 场。F5 与 MktMatch 自 2023-01-03 才投入，较早的数据仅用于训练期风险匹配。V1、no_daily_macro 与 V3-B 的已封存 5 bps 收益作为关联和校准输入，旧模型未重跑。 [数据质量](v5b-results/data_quality.csv) · [来源和 SHA-256](v5b-results/manifest.json)

- 发行人设立日为 USMV 2011-10-18，MTUM、VLUE、SIZE 2013-04-16，QUAL 2013-07-16。Yahoo 首个市场收盘均为两天后。SIZE 当前是美国中大盘内部的相对低市值暴露，和专门小盘基金存在区别。 [iShares 产品目录](https://www.ishares.com/us/literature/brochure/ishares-product-list-en-us.pdf) · [USMV 基金资料](https://www.ishares.com/us/products/239695/ishares-msci-minimum-volatility-etf) · [SIZE 基金资料](https://www.ishares.com/us/products/251465/SIZE)
- 跟踪指数曾变更。QUAL 和 VLUE 自 2015-09-01 分别改用行业中性质量及增强价值指数，SIZE 自 2018-12-03 从 Risk Weighted 改用 Low Size，MTUM 自 2020-11-23 切至 Momentum SR Variant。长历史使用真实基金每日行情，包含当时不同的指数实施方式。USMV 发行人当前仍披露 MSCI USA Minimum Volatility，未据此断言其历次规则都相同。 [QUAL 更换公告](https://www.sec.gov/Archives/edgar/data/1100663/000119312515403930/R220.htm) · [VLUE 历史说明](https://www.sec.gov/Archives/edgar/data/886982/000156459020033506/gs-424b2.htm) · [SIZE 历史说明](https://www.sec.gov/Archives/edgar/data/886982/000156459022035036/gs-424b2.htm) · [MTUM 基金补充文件](https://www.sec.gov/Archives/edgar/data/1100663/000119312520282941/d13854d497.htm)
- SIZE 历史有 192 个报价行的成交量为零，长期 30 场滚动美元成交额低于 100 万美元的日期有 1,427 个。截止日前 30 场平均约 **82.4 万美元**。发行人 2026-11-06 页面样本报告 30 日中位买卖价差约 **10 bps**，这是近期口径。回测发现在零量日不能验证成交，对受影响交易腿一律保留估值、跳过交易，其他可成交腿照常计算，下一次月度信号才再调仓。长窗 F1、F2、F3 各有一个实际被拦的腿，共同区间和检验段无拦截。初次执行审查后落实这一成交限制，候选权重和门槛未调。 [SIZE 流动性披露](https://www.ishares.com/us/products/251465/SIZE)
- 分数份额，先按已知月末目标在下个常规收盘模拟，销售款用于同场模拟买入，费用按成交额计算。ETF 总收益已包含基金运作费，没有另扣一次基金管理费。报价为零不是有效成交证据，报价为正仍无法证明拍卖深度、滑点和整股清算。滚动 ADV 是容量代理，三档成本是情景压力。固定基金初始池有事后选择与生存者风险。

### 静态、动态与风险匹配

主结果为 2023-01-03 至 2026-11-30 历史检验段，费用为单边 15 bps。F0 为 SPY，F1 等权，F2 逆波，F3 等风险贡献，F4 主动动量，F5 静态因子加 SHY，MktMatch 为同风险 SPY 加 SHY。

| 候选 | 年化净收益 | 夏普 | 最大回撤 | 对 SPY 信息比率 | 年化双边换手 |
|---|---:|---:|---:|---:|---:|
| F0 | 19.63% | 1.113 | −18.76% | 不适用 | 0.00% |
| F1 | 17.13% | 1.029 | −16.46% | −0.468 | 20.96% |
| F2 | 16.23% | 1.041 | −15.75% | −0.632 | 61.46% |
| F3 | 16.09% | 1.036 | −15.67% | −0.653 | 64.89% |
| F4 | 14.67% | 0.803 | −19.91% | −0.439 | 502.55% |
| F5 | 10.36% | 1.131 | −7.76% | −0.997 | 47.18% |
| MktMatch | 11.39% | 1.212 | −8.86% | −1.001 | 43.22% |

全共同区间（单边 15 bps）F0/F1/F2/F3/F4 的年化净收益依次为 14.64%、12.32%、12.13%、12.13%、11.45%。F1 全期最大回撤 −35.83%，SPY 为 −33.72%。F1 在部分短窗有较轻尾部，不能用这项结果概括全时期。F2/F3 检验段回撤略比 F1 轻，夏普接近，交易更多。F3 在 157 个信号中有 7 次达到上限，无求解退回；约束后的最大绝对风险份额离差 6.82 个百分点，绑定风险预算仍可能偏离 20%。

- F4 在 2020 疫情段约 **−3.56%**，同期 F0 **−13.23%**。2022 年为 **−9.62% 对 −18.18%**；2023–2024 年反弹期为 **+25.94% 对 +57.58%**。其检验段平均权益配置 78.08%，防御仓位贡献了部分下行表现。相同检验段年化净收益随 5、15、30 bps 从 **15.24% 降到 14.67%、13.82%**。其检验段累计联结贡献中，VLUE 为 +34.27 个百分点、SIZE 为 −6.74 个百分点、成交费用为 −3.80 个百分点。
- F5 固定 **49.61%** 因子、MktMatch 固定 **48.90%** SPY，其余 SHY。各自拟合的训练波动都约 **11.22%**，贴近存档 V3-B 的目标。进入检验段后 F5 回撤比 MktMatch 浅 1.10 个百分点，收益低 1.04 个百分点，夏普低 0.082。持有差异不足以确认同风险条件的额外收益。
- 因子间检验段日相关约 **0.483–0.883**，QUAL 与 SIZE 最高。F4 对 V1/V3-B 的日相关为 **0.518/0.644**，F5 为 **0.570/0.715**。低相关达到预登记相关性条件，收益、风险与统计条件没有同时达到。 [完整指标、Sortino、Calmar、稳定性、beta 与跟踪误差](v5b-results/metrics.csv) · [各资产联结贡献](v5b-results/contributions.csv) · [因子相关矩阵](v5b-results/correlations_holdout.csv) · [风险拟合](v5b-results/risk_fit.csv)

### 区块推断和比赛窗口

检验段 15 bps、20 场区块，F1 对 F0 的年化差为 −2.50 个百分点，95% 区间 [−7.59, +3.14]；F4 对 F1 为 −2.46 [−9.74, +6.93]；F5 对 MktMatch 为 −1.04 [−3.39, +1.58]；F4 对 MktMatch 为 +3.28 [−7.22, +17.64]。主比较经 Holm 调整的单边 p 值均为 1.00。F4、F5 均未满足融合条件，未运行融合。 [全部成本、区块长度及区间](v5b-results/paired_bootstrap.csv) · [评审闸门](v5b-results/review_gates.csv)

21、42、63 场分别保留 961、940、919 个同日对齐窗口。15 bps 的 63 场窗口里，F0、F1、F4、F5、MktMatch 的净收益中位为 **4.98%、4.54%、4.45%、2.66%、2.90%**。最差 5% 窗口的平均收益为 **−8.58%、−6.75%、−7.46%、−2.90%、−3.61%**。窗口沿用既有持有路径。重叠窗口仅供描述风险，比赛资格仍依 Round 5 实际账本及官方规则。 [全部 63 个窗口汇总行](v5b-results/contest_summary.csv)

### 验收与复现

全套 **142 项测试通过**，其中 5 项为新用例。输出 117 行绩效、63 行比赛窗口汇总和 59,220 条窗口明细。窗口按费用、长度与开始结束日逐组校验，七个模型均在。原始 Yahoo 快照、逐窗口明细与前瞻资料仍在本机。

使用项目 Python，在本研究工作树运行以下命令。可以根据已有存档位置替换 --frozen-references 参数。

    $env:PYTHONPATH = Join-Path (Get-Location) "src"
    python 25_v5b_factor_etf.py --prices data_cache/v5b/yahoo_factors_2026-11-30.csv --frozen-references "C:/Users/cuber/.codex/worktrees/v3-adaptive-multi-asset/Momentum_quant/etf-momentum/reports/generated/v3/common" --output reports/generated/v5b-verified
