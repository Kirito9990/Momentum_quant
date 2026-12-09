# 行业 ETF 动量研究

**v1.0.0 冻结模型**使用行业 Top 3 轮动、60 日逆波动率加权和 20% 日度追踪止损。`3_monthly_signal.py` 生成模拟盘整股调仓清单，`12_run_volatility_adjusted.py` 复现选定配置及其对照实验。

`v1.0.0` 固定 `config.py` 和 `strategy.py` 的研究规则。`v1.0.0-paper` 固定整股执行、四路前瞻账本与现金审计的代码基线，封板时 81 项 pytest 全部通过。封存行情保存在本机，跨设备复现需单独同步同一份 CSV。[执行基线与行情快照](reports/monthly-verification.md#执行基线与行情快照)

| 模块 | 冻结规则 |
|---|---|
| 行业选择 | 11 只 SPDR 行业 ETF，按 63、126、252 个交易日复权收益率的平均值排名。前三名中只保留正动量标的，关闭排名滞回。 |
| 权重 | 60 日逆波动率加权，单只行业 ETF 的目标权重上限为 50%。 |
| 月末入场 | SPY 收盘价和 SMA50 都须严格高于 SMA200。进攻池锁定时，TLT 或 GLD 须同时满足正动量和高于自身 SMA200，合格者中得分最高的一只接收防守资金，两只均未通过则使用 SHY。 |
| 日度风控 | 回测中，SPY 收盘低于 SMA200 或在持行业 ETF 自持有高点回撤超过 20% 时，次交易日收盘模拟退出并转入 SHY。 |
| 模拟成交 | 月末信号在次交易日收盘模拟成交，月末调仓须超过 5 个百分点的权重差，费率为 5 bps。手工整股清单按先卖后买排列，预留 0.5% 现金。 |

实现与默认值见 [冻结配置](src/etf_momentum/config.py)。

V2 多策略实验使用独立虚拟账本。复现命令、均值回归规则、全部历史结果与前瞻方案见 [V2 中文研究报告](reports/v2-multi-strategy-research.md)。

第二轮增加现金和 SHY 风险预算对照、宏观退出归因、整股差异及逐日封存。见 [V2 独立审计与复现命令](reports/v2-independent-audit.md)。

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

月末清单可输入模拟组合美元净值与整股持仓，按同一股数规划器计算单次月末申请。维护日度模拟账本时，用 `3_monthly_signal.py --paper-book 路径` 读取账本已确定的申请，包括风控与月末冲突时的紧急退出指令。手工输入示例见 [月度使用指南](MONTHLY_GUIDE.md#手动股数与差额)。

## 每日云端研究

GitHub Actions 每天北京时间 07:00 检查最近一个已收盘的美股交易日。每次产生简报，风控异常或运行失败时尝试发邮件，月末输出动量报告。云端组合来自公开行情回放，比赛收益、排名和账户明细分别在香港资管通和 IBKR 查看。[首次部署与日常查看](MONTHLY_GUIDE.md#github-actions-云端收盘研究)

## 整股回测与每日模拟盘

Windows 可用 `.\install_competition_monitor.ps1` 安装每日 07:00 的比赛模拟持仓检查。独立监控从本地 IBKR 模拟成交 CSV 重建持仓，记录收盘指标，并在触发风控或月末时弹出桌面提醒。首次导入和日报字段见[月度指南](MONTHLY_GUIDE.md#Windows-比赛模拟持仓收盘监控)。

```sh
.venv/bin/python 13_run_state_machine.py --refresh
.venv/bin/python 13_run_state_machine.py --snapshot data_cache/sector_execution.csv --output reports/generated/execution-audit
.venv/bin/python 13_run_state_machine.py --scan-gaps --snapshot data_cache/sector_execution.csv --output reports/generated/gap-scan
.venv/bin/python 14_daily_paper_monitor.py --book paper_books/forward.json --refresh --capital 1000000 --gap-cushion 0.02
```

初始化以有完整预热的某个已完成交易日从现金开始。**如果首次初始化发生在非月末交易日，组合会保持空仓现金直至首个已完成月末信号日，最早在次一交易日成交后取得持仓。**以后每个美股交易日收盘后移除 `--capital` 并运行同一命令，从前一天状态继续。若有待成交订单，使用 `--fills paper_books/fills.csv` 导入手工整理的本地模拟成交 CSV，或用 `--no-fills` 确认未成交。复盘用 `--snapshot` 加 `--date YYYY-MM-DD`，`--simulate` 可对冻结版试演撮合。账本需连续推进，跳过的交易日可按日期逐日补记。单笔成交 CSV 使用以下字段，买量为正，卖量为负，多笔成交可以同标的分行。

```csv
execution_date,ticker,delta_shares,price,fee
2019-07-01,XLK,12,105.00,0.63
```

四路账本记录冻结版、SPY/SHY 50/50、保留攻防目标的 11 行业等权、关闭日度宏观熔断的研究对照。影子成交用冻结版先前导入的观测成本估算。月末撞上日度止损时只执行紧急退出批次。历史比较、订单状态口径和执行假设见 [P0/P1 验收记录](reports/monthly-verification.md#p0-执行一致性与-p1-前瞻账本)。

### 模拟盘执行与现金对账

- 固定股数的本地演练用 `--gap-cushion 0.02` 作为候选。2% 是当前两档资金同时达到零资金拒单的最小测试档，仍按 0.5% 预留和每边 5 bps 规划。两种撮合、两档资金及 50/50 同期明细见 [执行缓冲扫描](reports/monthly-verification.md#跳空缓冲与比赛口径验收)。
- 冻结版日报与每日账本列出原计划买入额 `unconstrained_buy_notional`、现金上限削减额 `cash_limit_suppressed_usd` 及连续高现金闲置日 `high_cash_idle_days`。两项金额按信号日收盘价及取整后的股数计算，单位为美元，金额本身不含费用。高现金闲置从首个有效月末信号的次交易日起计，收盘现金占净值严格大于 5% 才累计，回到 5% 及以下清零。后续意外全空仓也纳入统计。SHY 属于持仓，应收分配属于净值中的应收，两者均不计入现金分子。旧账本继续可读，历史行的现金占比可用于续算连续日数。
- 冻结版在除息日将预计分配计入应收和本地净值。到账时根据 IBKR 模拟盘活动报表输入 `--dividend-credit 80.00 --dividend-withheld 20.00`，分别代表实际净到账和已确认扣税。旧账本升级从下一交易日开始用应收口径，既往记录保留原来的入账结果。三路影子账本继续在除息日入现金。[IBKR 分红说明](https://www.interactivebrokers.com/support/faq/content/dividends-paid-out-46321594)
- 核对模拟账户的已结算可买美元现金并用 `--settled-cash` 传入。这个值只为当日生成的买单设上限且仍留预留额度，和本地账面现金的差额单列，预计卖款不会扩大平台确认上限。卖款未结算时，即使历史回测能完成同场换仓，模拟账户仍可能只有卖腿能提交。可用现金低于计划所需时，应先以平台预览和报表为准。影子成本率按此前的报告样本估算，佣金率与额外滑点率各上限 100 bps，实际观测保留原始值。拒单审计列 `affordable_fraction` 给出在该笔检查时的资金覆盖比例，用于复盘。[IBKR 现金账户购买力](https://www.interactivebrokers.com/support/faq/content/buying-power-less-than-available-699740704)
- FundConnectHK 用 IBKR Activity Flex Query 的成交、现金交易及净值记录计分。项目只接收本地整理的模拟成交和现金值。§4.2 的持仓路径要求日均持仓率至少 50% 且全赛期累计空仓不超过 10 个交易日，另设日均换手率至少 100% 的替代路径。工具采用本地收盘持仓市值除以净值并统计零持仓日，空仓一天即提示。日内交易后收盘平仓在官方规则下不计空仓。赛中启动或非月末初始化时，用完整比赛期的券商记录和赛事口径核对此前空仓，不能从本地建账日重新起算。[比赛正式规则 §2.2 与 §4.2](https://fundconnecthk.com/docs/quant-competition-rules-2026-10-13.pdf)

### 后续研究候选

防守仓剩余额度也应用自身 SMA200、行业相关性或组合方差约束、防守单资产上限及独立止损均属于未来单独研究。

## v1.0.0 策略研究验收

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
| `13_run_state_machine.py` | 对比固定股数与收盘比例缩量，扫描两档资金和八档缓冲，导出持仓与订单审计 |
| `14_daily_paper_monitor.py` | 推进四路账本，核对模拟成交、已结算现金、分红到账和持仓健康度 |

各阶段的复跑命令和手算练习见 [月度使用指南](MONTHLY_GUIDE.md)。
