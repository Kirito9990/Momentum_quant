# 月度双动量研究与手动股数表

在 `etf-momentum/` 目录使用 README 的 Python 环境。三个入口共用 `config.py`、`data_loader.py`、`strategy.py` 和 `backtest_engine.py` 中的实现。

```sh
.venv/bin/python 1_run_backtest.py
.venv/bin/python 2_param_sensitivity.py
.venv/bin/python 3_monthly_signal.py --snapshot data_cache/sector_prices.csv
.venv/bin/python 4_run_experiments.py --snapshot data_cache/monthly_prices.csv
.venv/bin/python 5_run_ensemble_experiments.py --snapshot data_cache/monthly_prices.csv
.venv/bin/python 6_run_defensive_experiments.py --snapshot data_cache/defensive_prices.csv
.venv/bin/python 7_run_intra_month_risk.py --snapshot data_cache/defensive_prices.csv
.venv/bin/python 8_run_anti_whipsaw.py --snapshot data_cache/defensive_prices.csv
.venv/bin/python 9_run_universal_lock.py --snapshot data_cache/defensive_prices.csv
.venv/bin/python 10_run_dual_sma_lock.py --snapshot data_cache/defensive_prices.csv
.venv/bin/python 11_run_sector_rotation.py --snapshot data_cache/sector_prices.csv
.venv/bin/python 12_run_volatility_adjusted.py --snapshot data_cache/sector_prices.csv
.venv/bin/python -m pytest
```

回测默认生成 `backtest_results.png`，可用 `--output` 指定路径。三个入口均支持 `--abs-mom-mode ZERO` 或 `--abs-mom-mode SHY` 和 `--refresh`。Windows 把解释器替换为 `.\.venv\Scripts\python.exe`。

### 价格与日历

`DATA_START_DATE` 为 2008-06-01。首条行情是下一个 XNYS 交易日 2008-06-02。Yahoo 历史收盘采用 `auto_adjust=True`，用于估计含分红和拆股调整的总回报，不另外加股息。手动股数使用同一快照最后一日的 `auto_adjust=False` 收盘价（未做股息复权），因此报价适用于当前股数估算。公共行情可能滞后或修订。若最新已收盘交易日数据不全，程序报错，请待供应商公布后重试。[yfinance 文档](https://ranaroussi.github.io/yfinance/reference/api/yfinance.download.html)

缓存为 `data_cache/monthly_prices.csv`。24 小时内且覆盖最新已收盘交易日的缓存可离线重用。过期、启动 `--refresh` 或已有新交易日收盘时，从起始日重新下载全历史。新数据通过五资产、价格有效性及逐日完整性检查后才原子替换 CSV，避免把新复权系数下的价格附加到旧历史。失败会保留旧文件。

按价格索引分组，取每月最后一行作为候选日，再用 XNYS 校验该月已走完最后一场交易。例 2026 年 10 月 31 日为周六，信号日为 10 月 30 日。11 月 17 日有收盘价，可以做股数估算，但当月还未完成，不会生成 11 月信号。[交易日历库](https://github.com/gerrymanoim/exchange_calendars)

### 信号与组合权重

风险池为 SPY、QQQ、IWM、MDY，防守资产为 SHY。动量 `M[t,i] = P[t,i]/P[t-L,i] - 1`，P 是复权价，t 是交易日，i 是资产，L 默认 126。若价格由 100 升至 106，动量为 6%。按动量降序，完全并列按配置顺序；只有严格高于门槛才合格。ZERO 门槛为 0，SHY 门槛为当日同窗口 SHY 动量。SHY 门槛为 2% 时，2% 的风险资产不会入选。

每日波动由 `σ[i] = std(过去60个日收益, ddof=1) × √252` 估计。入选的前两名按 `1/σ[i]` 分配，零波动使用数值下限。波动率 10% 和 20% 的原始权重约为 2/3 和 1/3；50% 上限把最终结果变为各 50%。只有一只合格时为该只 50%、SHY 50%；没有合格时 SHY 100%。在默认“两只、各最多 50%”设定下，双入选时逆波动率不会改变最终等权。

### 回测与敏感性

完整历史先计算信号。月末 t 收盘确定目标，在下一个交易日 t+1 收盘模拟换仓并扣成本。t 到 t+1 的涨跌归旧仓。新仓首次参与 t+1 到 t+2 的收盘间收益，记在 t+2。`BacktestResult.schedule` 记录信号日、计划成交日和新权重首个收益日，计划日期可晚于行情截止日。

每天先按复权价格比例更新持仓市值。净值等于各持仓市值之和加现金，日净收益等于今日收盘净值 ÷ 昨日收盘净值 − 1。只有计划成交日才计算双边换手 `Σ |目标权重 − 成交前实际权重|`。费用按成交前净值 × 换手 × 费率估算，再用扣费后的净值分配目标持仓。若两只持仓从各 50 元变成 55 元和 50 元，净值为 105 元，第一只权重升至 52.38%。下次恢复 50/50 的双边换手是 5 ÷ 105，约 4.76%，即使目标权重与上次一样也会发生调仓。

`position_values`、`cash` 和 `equity` 分别记录收盘持仓市值、现金和净值。`weights` 是承担当日涨跌的期初权重，`pre_trade_weights` 是计入当日涨跌之后、成交前的权重，`fees` 记录当日费用。策略与 SPY 基准都从现金开始，在首个评估日收盘买入。首日计入买入成本，从下一交易日开始计入持仓涨跌。SPY 之后一直持有，末日不强制卖出。

以 2010-01-01 为共同日期下界；当天休市，全部八组参数和基准均从 2010-01-04 起计入收益。CAGR 用交易日按 252 年化；夏普用日超额收益均值 `mean(r[t] - 0.02/252)` 除以日收益样本标准差再乘 `√252`。净值从 1 起，100 → 120 → 90 的最大回撤为 −25%。年化换手是日均双边换手乘 252。

敏感性为 63、126、189、252 日乘前 1 或前 2。先跑连续回测，再用 2020-01-01 切为样本内外，保留跨区间权重。查看 OOS 后再根据该表选参数，会让该窗口失去留出作用。结果是历史模拟，官方比赛资格仍未评估。

第 4 个入口固定 `TOP_K=2`，对比四个动量窗口、126 日防守版和每月恢复至 50% SPY／50% SHY 的固定基准。各组使用相同初始资金，且使用同一个回测引擎、调仓时点和费用模型。`--snapshot` 读取已保存且通过校验的行情 CSV。省略该参数可使用常规缓存与下载流程，`--refresh` 可全量刷新行情。复跑结果见 [实验验收记录](reports/monthly-verification.md#参数与防守实验验收)。

防守版在月末把当日 SPY 复权收盘价与含当日在内的最近 200 个交易日均价比较。若收盘价严格低于均价，股票目标总权重至多 50%，按原比例缩减超出上限的配置，余量给 SHY。两只股票 ETF 原本各 50% 时调整为各 25%，已有 50% 或更低的股票目标按原权重执行。50% 是调仓时的目标上限，成交后持仓随市场价格漂移。

### 复合动量与调仓缓冲

复合得分是 63、126、252 个交易日复权收益率的算术平均。三段收益各为 12%、6%、−3% 时，得分为 5%。月末按得分选前两名，得分小于等于零的名额分配给 SHY。默认权重上限下，只剩一只合格时，该 ETF 和 SHY 的目标各为 50%。

缓冲按月末实际漂移权重逐只判断。目标 50%、实际 45% 时差值等于 5 个百分点，跳过。实际 44% 时则计划买入。交易方向在信号日确定，次交易日收盘根据当时市值算交易金额。若方向已反转则取消该笔。先卖出，再用现金和扣费后的回款买入。资金不足时同比例缩减获准买入的标的。缓冲版的费用和换手按模拟成交金额计算。缓冲也适用于离场和 SHY，可能让小额残余持仓继续留在账上。复跑与测试结果见 [验收记录](reports/monthly-verification.md#复合动量与调仓缓冲验收)。

### 双资产池防守实验

月末仍用 63、126、252 日复合得分给 SPY、QQQ、IWM、MDY 排名。若进攻前两名中一只得分为正，另一只失效，默认将一半目标权重保留给合格进攻标的，另一半给防守资产。防守候选 TLT、GLD 使用同一复合得分，最高分严格为正即可接收全部闲置额度。两者均不为正时由 SHY 接收。例 SPY 得分 8%、第二名得分 0%、TLT 得分 3%、GLD 得分 5%，则目标为 SPY 和 GLD 各 50%。防守得分相同且为正时按配置顺序选 TLT。5 个百分点缓冲决定实际是否交易，次交易日收盘成交并扣费。

七只 ETF 的行情缓存在 `data_cache/defensive_prices.csv`。首次下载或全量刷新可运行 `6_run_defensive_experiments.py --refresh`，已有历史快照可用上方 `--snapshot` 命令离线复跑。[实验验收](reports/monthly-verification.md#双资产池防守实验验收)

### 月内日度风控实验

每月末照常计算双池目标和 5 个百分点调仓缓冲。另在每个交易日收盘检查已持有的股票 ETF。宏观熔断在 SPY 复权收盘严格低于含当日的 200 日均线时触发，可覆盖全部在持股票 ETF。追踪止损逐只检查复权收盘相对本轮连续持有期间最高收盘的跌幅，严格超过 15% 才触发。若持有高点为 120，收盘 102 时跌幅恰好为 15%，收盘 100 时跌幅约为 16.67%，此时才触发。清仓后该资产的高点清零，连续持有时沿用历史高点。

风控交易在次交易日收盘清掉相关持仓，用扣除卖出和买入费用后的资金增持 SHY，紧急交易直接执行。同期月度调仓继续处理其他标的，若同一成交日发生冲突，紧急退出与对应的 SHY 买入优先。清掉的标的只能由下一次月末信号重新选入。`BacktestResult.risk_events` 记录触发日、计划成交日、ETF 和触发条件。[实验验收](reports/monthly-verification.md#月内日度风控验收)

### 月末入场锁实验

月末只有 SPY 复权收盘严格高于含当日的 SMA200 时才评估进攻池。低于或等于均线时，进攻目标为零，整笔目标资金走 TLT／GLD 正动量轮动，两只都无正动量则目标为 SHY。两项日度风控与月度缓冲继续执行，已有小额持仓可能因缓冲暂时保留。第 8 个入口单独比较入场锁的影响。[实验验收](reports/monthly-verification.md#月末入场锁验收)

### 防守资产均线筛选实验

月末 SPY 低于或等于自身 SMA200 时，TLT 和 GLD 都要满足复合动量为正、复权收盘严格高于自身 SMA200 才能入选。合格资产中得分最高的一只获得全部目标权重，两只都未过关时目标为 100% SHY。SPY、TLT 和 GLD 的 SMA200 在同一张价格表逐列计算，均包含信号日收盘。例 TLT 得分 8% 但收盘等于自身均线，GLD 得分 5% 且高于自身均线，则目标为 100% GLD。[实验验收](reports/monthly-verification.md#防守资产均线筛选验收)

### 双均线入场确认实验

双均线版在月末要求 SPY 复权收盘和 SMA50 都严格高于 SMA200。两条均线均包含信号日收盘。例之前 150 个收盘为 110，随后 49 个为 90，信号日为 120。SMA50 为 90.60，SMA200 为 105.15。即使收盘 120 已站上 SMA200，SMA50 仍低于 SMA200，当月继续走防守筛选。[实验验收](reports/monthly-verification.md#双均线入场确认验收)

### 行业轮动实验

行业组在 11 只 SPDR 行业 ETF 内按相同的复合动量排名，比较 Top 3 和 Top 4。每个进攻名额的目标权重为 `1 / TOP_K`，因此 Top 3 中若两只通过正动量筛选，两只各占 1/3，剩下 1/3 走防守轮动。SPY 用于宏观信号与基准，日度退出检查实际持有的行业 ETF。首次获取行情可在项目目录运行 `.venv/bin/python 11_run_sector_rotation.py --refresh`。

共同价格历史从 XLC 上市交易日 2018-06-19 开始，所有对照组在 252 日窗口完成预热、生成首个月末信号后，于 2019-07-01 收盘从现金建仓。[实验验收](reports/monthly-verification.md#行业轮动验收)

### 行业加权与排名滞回实验

逆波动率版先给排名前三的行业按最近 60 个交易日年化波动率的倒数分配额度，单只上限为 50%。原始动量未过零的名额将额度交给原有防守轮动。例三只的波动率为 30%、20%、10%，上限调整后的权重为 20%、30%、50%。

排名滞回版在月末结算当日已执行的交易后，给仍有实际持仓的行业将排序分乘以 1.10。原始动量用于判断是否为正。例原始得分 20% 的在持行业按 22% 参与排名，胜过得分 21% 的挑战者。若已清仓，排序分仍是 20%。首次建仓从现金开始。实验同时比较严格超过 15% 或 20% 的两档日度追踪止损。[实验验收](reports/monthly-verification.md#行业加权与排名滞回验收)

### 手动股数与差额

月末脚本与第 12 步实验共用冻结配置。行业进攻池选 Top 3，以 60 日逆波动率加权，保留 SPY 双均线入场锁及 TLT／GLD 自身均线筛选。脚本生成月末调仓清单，日度熔断和 20% 追踪止损由回测引擎按持仓路径评估。

运行后输入模拟组合美元净值（现金加策略持仓市值）及整股持仓，也可传入 `--capital 100000 --holdings XLK:15,SHY:20`。空仓可直接回车或传 `--holdings ''`。估算使用 Yahoo 收盘价，或用 `--prices` 提供清单中每只 ETF 的美元收盘价。若输入 `--price-date`，该日须与快照最后一个交易日一致。已有 SPY 持仓可录入对账，目标权重为零。策略出现新月末信号后，清单会显示信号日与对应的下一个交易日。若计划成交日已过，终端会标明该清单基于历史信号。

当前权重为 `股数 × 收盘价 ÷ 净值`。差值小于或等于 5 个百分点时跳过，与回测的严格触发条件一致。对其余标的先从净值扣除 0.5% 预留，按目标权重计算目标市值并向下取整股数。扣除预计卖出费用后的回款与当前现金共同为买入提供资金。若买入金额、买入费用与预留之和超过可用现金，按比例缩减买单并向下取整。例组合净值 10,000 美元，持有 55 股 XLK 和 45 股 SHY，收盘价均为 100 美元。若目标为 XLK、XLV 各 50%，XLK 差值恰为 5 个百分点，保留原股数。卖出 45 股 SHY 后最多买入 44 股 XLV。按 5 bps 估算费用为 4.45 美元，成交后现金为 95.55 美元。

## GitHub Actions 云端收盘研究

### 在网页更新手动模拟持仓

1. 在 Windows、MacBook 或手机的浏览器登录 GitHub，打开私有仓库 `main` 分支的 `etf-momentum/monitor_holdings.toml`。点文件右上方的铅笔。手机页面未显示编辑按钮时，可切换浏览器的桌面版网页。[GitHub 网页编辑说明](https://docs.github.com/en/repositories/working-with-files/managing-files/editing-files)
2. 在 `[holdings]` 下每行填写一个大写 ETF 代码和带引号的美东交易日期，例如 `XLP = "2026-11-30"`。这是格式示例。部分卖出或加仓时保留日期，全部卖出后删除该行，清仓后再次建仓时填新的起始日。还未有完整收盘的开仓日，等该日收盘后再提交。空清单保留 `[holdings]` 标题。清单仅填写代码和日期。
3. 点 **Commit changes** 保存到 `main`，或按分支保护提示提交并合并。北京时间每天 07:00 跑一次。要立即检查，可去 **Actions → ETF Research Close Monitor → Run workflow**，保持 `initialize` 未勾选。同一交易日清单有变化时会重新评估，已投递的同日同标的同持有期提醒会去重。

日报和邮件用“手动模拟持仓清单”和“虚构研究组合”标明来源。手动清单的持有期从填入的美东交易日起算，用同一全量行情中的复权收盘价算最高价。以高点 100 为例，收盘 80 回撤恰好 20%，收盘 79 回撤 21% 才触发追踪风控。只有行业 ETF 执行冻结版的回撤和 SPY 宏观风控规则，SPY 和防守 ETF 可记录指标。手动监控评估最近一个有效收盘日，依据当前清单回算高点。缺行情或起始日无有效历史时发送运行失败邮件，并保留上次有效日报。无风险事件的成功运行只保存日报。

### 初始部署

1. **发布代码。** 将本次代码和仓库根目录的 `.github/workflows/etf-research-monitor.yml` 合入 GitHub 默认分支。确认仓库启用了 Actions，且仓库或组织规则允许工作流使用内置 `GITHUB_TOKEN` 写入 `etf-research-state` 分支。工作流已声明 `contents: write`。该分支由首次运行创建。
2. **配置邮件。** 在 GitHub 仓库打开 **Settings → Secrets and variables → Actions → New repository secret**。按邮箱服务商提供的 SMTP 参数添加 `SMTP_HOST`、`SMTP_PORT`（465 使用隐式 TLS，587 使用 STARTTLS）、`SMTP_USERNAME`、`SMTP_PASSWORD`、`SMTP_FROM` 和 `SMTP_TO`。密码可以使用服务商支持的应用专用密码。比赛报表、账户号和券商 Token 留在本地。也可启用 GitHub 的失败通知作为邮件服务异常时的备用渠道。[GitHub 通知设置](https://docs.github.com/en/subscriptions-and-notifications/how-tos/managing-github-actions-notifications)
3. **只初始化一次。** 打开 **Actions → ETF Research Close Monitor → Run workflow**，选择默认分支，首次勾选 `initialize`。打开这次运行的 **Summary** 查看日报，并在 **Code → 分支 → etf-research-state** 查找 `state.json` 和最近的 `month-YYYY-MM-DD.md`。以后手动补查保持 `initialize` 未勾选。Windows 监控可继续作为本地备用。

云端用 10 万美元虚构初始资金和 2% 股数缓冲，从冻结版首个具备预热数据的月末回放。风控和模拟成交时点复用原有状态机。回撤用同一行情快照的复权收盘除以连续持有期最高复权收盘后，用 1 减去比值。收盘严格低于 SMA200 时标记宏观风险，行业持仓回撤严格超过 20% 时触发追踪风控。防守 ETF 也记高点与回撤，退出规则沿用冻结版。日报区分已知空仓、持仓已评估和本次因数据或状态异常无法完成评估。

新交易日全量下载并校验覆盖，当天重复运行会复用状态。漏跑后补齐上次日期以来的日记录和月末报告。状态分支保留最新持仓高点、检查日期、风险记录、通知队列和报告的 Git 历史。状态缺失或损坏时，先在该分支找回最后一份有效状态再重跑。队列在发邮件前保存，发送成功后更新送达状态。若 SMTP 已接收但送达状态没能写回，下一次可能重发。正常日以 Summary 为准，详细下载校验及失败记录见运行日志。

每天 07:00（北京时间，UTC 23:00）由 GitHub 托管运行器触发。整点可能排队或漏调度，下一次成功运行会补记。公开仓库 60 天无活动可能停用定时任务。运行器是临时环境，工作流日志默认保留 90 天并受仓库设置约束，研究状态由 Git 分支持久保存。工作流单次上限为 20 分钟。公开仓库的标准托管运行器免费，私有仓库额度按套餐共享，GitHub Free 当前包含每月 12 美元计算额度，约等于标准 Linux 运行器 2,000 分钟。[调度说明](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) · [额度说明](https://docs.github.com/en/billing/concepts/product-billing/github-actions) · [日志保留](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/remove-workflow-artifacts)

完全未触发时，工作流没有运行记录或失败邮件。可在 Actions 查看最近一次 `schedule` 运行，并对照状态分支的 `latest.day` 与最近已完成的美股交易日。假期或周末状态日期可以保持在上一场收盘。确认漏跑后手动补查，保留 `initialize` 未勾选。

## Windows 比赛模拟持仓收盘监控

1. **运行时间。** 在项目目录执行 `.\install_competition_monitor.ps1`，为当前用户注册任务 `ETF-Momentum-Competition-Close`。默认每天本机时间 07:00，本机是北京时间。可用 `-At 08:00` 改时间。电脑开机并登录该 Windows 用户时才能看到桌面弹窗。任务启用错过后补跑，失败后每隔 30 分钟重试，最多两次。脚本按纽约交易日历查最近一个已收盘交易日，含提前收盘。周末复用同一交易日，重跑不会重复记一行。

2. **导入比赛模拟成交。** 把该模拟账户从首次建仓起的实际成交导出为带英文字段名的 IBKR Activity Flex CSV。选 **Trades → Executions**，只保留策略范围内的美元 ETF（含已有 SPY），使用单一账户、佣金之外的实际成交价、纽约日期时间、整股、带列名的逗号分隔文件。所需字段为 `TradeID,TradeDate,Date/Time,Symbol,Buy/Sell,Quantity,TradePrice`，可附带 AssetClass、CurrencyPrimary、LevelOfDetail。示例行 `123,20261201,20261201;160000,XLP,BUY,2,90.50` 仅说明格式。把文件放入 `paper_books/competition/imports/`，以后有新成交时继续放入。重复导出的 TradeID 自动去重，编号冲突或卖出超过已知持仓会报错。撤单、更正、转仓和零股需要先人工核对。导入支持持仓重建，现金、费用和汇率仍以平台为准。[IBKR 逐笔成交字段](https://www.ibkrguides.com/reportingreference/reportguide/tradesfq.htm)

3. **看当日报告。** 手动检查可运行 `.\.venv\Scripts\python.exe 15_monitor_competition.py`，加 `--notify` 可显示桌面通知。日常任务使用独立的 `paper_books/competition/monitor.sqlite3` 持久保存已导入的成交和提醒记录。行情以最新完整复权历史回放，先处理当日拆股、再按成交更新股数。收盘价、复权收盘、行业 ETF 持有期最高复权收盘、回撤、SPY 的 SMA200 和触发原因写入 `reports/generated/competition/daily.csv`。SPY 每天有一行市场指标，注意结合 `holdings_source` 及最近导入成交日期阅读。没有导入时，持仓状态为 `awaiting_fills`；已有导入时，后续仓位按已知成交延续。遗漏新成交会使持仓提醒失准，补导后会重建日报。

4. **看懂提示。** 回撤率 = 1 − 当日复权收盘 ÷ 本轮持有最高复权收盘。持有高点 100、今天收 80，恰好回撤 20%，继续观察；收 79 才触发。完全卖清后再买入会重设高点。SPY 复权收盘严格低于含当日的 SMA200，触发已持行业 ETF 的宏观风控。两项均复用冻结策略规则。月末的最后一个交易日另提醒运行 `3_monthly_signal.py` 做研究。弹窗显示触发日期，以免把补跑的历史信号误认作当天信号。完整事件和异常在同目录 `monitor.log`。可在任务计划程序中停用该任务。
