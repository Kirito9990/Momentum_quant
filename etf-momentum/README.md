# Quant ETF Momentum Research

月度双动量的三个入口、缓存和手算示例见 [月度使用指南](MONTHLY_GUIDE.md)。

原始周频研究第一版：本地历史价格 → 60日动量 → 前二等权 → 每周信号 → 次交易日收盘成交 → 成本账本 → 风险指标 → 基准/图表/报告。

先看 [START_HERE.md](START_HERE.md) 的数学与合成示例；逆向学习见 [LEARNING_GUIDE.md](LEARNING_GUIDE.md)，策略实验见 [EXPERIMENT_LOG.md](EXPERIMENT_LOG.md)。第一阶段历史说明保留在 reports/phase1.md，不代表当前实现范围。

## 安装

Python 3.12，每台电脑单独建环境；不要复制或提交.venv。Mac/Linux：

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/python -m pytest
```

Windows PowerShell（尚未实测）：

```powershell
py -3.12 -m venv .venv
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
.\.venv\Scripts\python.exe -m pytest
```

所有命令在etf-momentum子目录运行。Windows把下文解释器替换为`.\.venv\Scripts\python.exe`。

## 运行

离线合成演示（仓库自带，不能代表真实ETF）：

```sh
.venv/bin/python -m etf_momentum.research --config config/research.json
```

公开ETF历史下载（首次需联网，默认SPY/QQQ/IWM/GLD/TLT，不用账户或Token）：

```sh
.venv/bin/python -m etf_momentum.market --config config/market.json
.venv/bin/python -m etf_momentum.research --config config/market.json
```

已有下载目录将被拒绝覆盖。要更新数据，在market.json同时设置新的market.directory和simulation数据路径，再下载；保存旧快照。研究结果默认生成时间戳目录；也可用`--output reports/generated/my_experiment`指定不存在的新目录。打开其中report.html查看四张图、指标；CSV提供完整账本、成交与信号，summary.json含样本划分结果。

已运行的本机报告：`reports/generated/v1-market-final/report.html`（真实历史）与`reports/generated/v1-synthetic/report.html`（合成）。原始行情和生成物按.gitignore不上传；换设备需要自行下载或依法同步数据快照，不能假定重新下载完全一致。

## 架构与约定

- config.py / data.py：配置与严格CSV数据契约；只做可解释转换，异常拒绝。
- market.py：下载适配、原始响应、复权价格、XNYS日历与SHA256来源。
- backtest.py：动量、稳定排名、周频时序、成本成交、账本、指标；纯模拟函数可单独测试。
- risk.py：只做多、无杠杆、现金/净值/目标权重检查。
- research.py：策略、周频全资产等权、SPY买入持有的共同口径实验与HTML报告。
- config/research.json：合成配置；config/market.json：实际五ETF配置，研究区间与留出边界事先固定。
- tests：手算、时间、数据、对账、风险和离线端到端测试。

ETF采用供应商分红/拆股复权价格作为研究单位，不再另外计分红；这不是按原始价格执行的可下单份额。日历只确定预先公布交易日；样本最后一周须有下一周日历。完全并列按配置资产顺序，不因CSV列顺序改变排名。未就绪不生成目标，非评估日持仓延续。

真实价格输入可以按data/README.md导入本地宽表，另提供独立日历与来源说明，配置data.expected_symbols及simulation路径。market配置的metadata哈希必须匹配；新来源须如实提供记录，不伪称Yahoo。

核心公式、数值例子、为何采用及改进方向见学习指南。第一版不自动调参，不引入机器学习，不连接账户。无借款、卖空、止损或正动量过滤；价格缺日、非有限值及大幅变动会停止研究。交易成本按实际模拟交易额，费用不是券商报价。

## 结论边界

官方比赛账户及资格未评估。研究门槛按收盘持仓市值/净值、买卖成交额/前日净值计算，保留评估内所有现金日；官方计量细节待确认。不可把历史研究门槛通过当成比赛达标。

此次五ETF历史回测原策略落后两基准，留出收益为负。完整数据、价格复权、交易可行性、存续偏差和事后已知历史均限制结论。公共数据服务可变且不保证正确；yfinance不是Yahoo官方授权SDK，使用与分发须核对数据条款。

来源文档：[yfinance](https://ranaroussi.github.io/yfinance/)、[exchange_calendars](https://github.com/gerrymanoim/exchange_calendars)、[正式赛事规则](https://fundconnecthk.com/docs/quant-competition-rules-2026-10-13.pdf)。未读取私人后台或数据凭证。
