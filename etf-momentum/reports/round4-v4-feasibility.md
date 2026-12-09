# V4 截面市场中性可行性

**股票级实施暂缓。** 本轮可以验证既有行业 ETF 的固定截面信号，但工作树里没有经授权且可查生效时间的股票历史池、退市结算和逐日融券库存及费率。前三项各有商业或机构数据来源，尚未取得可对账的样本，因此先停在 ETF 影子概念验证。这个决定不取决于 ETF 回测净值。

## 股票级数据验收

| 输入 | 可核验的公开说明 | 接入后才可通过的检查 |
|---|---|---|
| 历史股票池与行业 | CRSP/WRDS 描述历史名称、永久证券编号、交易所、证券类型、交易状态、行业和发行人历史。Norgate 明确列出多项美国指数的历史成分和退市数据，并区分订阅权限。 | 维护在当时可见的入池、出池、公告和有效日期。以永久证券标识连接价格、行业、退市和借券。检查同公司多类别证券、换 ticker、跨市场迁移及名称复用。 |
| 退市、停牌与公司行动 | CRSP 列出退市原因、支付日期、末期价值、现金分配和股数调整字段，并区分存在收回额、归零和缺失等分支。 | 抽样检查破产、并购、迁移、现金分派、拆股、停牌后跳空及无借券退出。选定并验证 CIZ 或历史 FIZ 的退市收益入账方式，避免二次计入。尚未结算的退市持仓保留状态。停牌日没有虚拟成交价格。 |
| 流动性及报价 | CRSP 的日价格、成交量和状态可用于研究筛选。收盘拍卖容量、点差和未成交深度需要更细的历史报价或交易记录。 | 以信号前可见的名义价格和近 30 日成交额筛选。对缺失、异常和换手密集标的分别报告。专门核对下一场仍可成交，限制单笔成交额占正常成交额的比例。 |
| 融券、库存和费用 | IBKR 的公开工具说明其显示库存和指示费率，实际可借数量及成本会变化。S&P Global 公开描述商业历史证券融资数据，含供应、需求和费率。 | 取得与信号、成交、交割时间对齐的可用库存、费用、可借标识、召回或强制平仓记录。估算持有期间日费率和股息补偿。行业汇总量无法证明个别账户在特定时点可借。 |

[CRSP 股票数据库说明](https://www.crsp.org/research__trashed/crsp-us-stock-databases/) · [WRDS 字段预览](https://wrds-www.wharton.upenn.edu/demo/crsp/form/) · [CRSP 退市字段说明](https://www.crsp.org/crsp_pdf/crsp-us-stock-indexes-databases-data-descriptions-guide-crspaccess/) · [Norgate 历史成分表](https://norgatedata.com/data-content-tables.php) · [S&P Global Securities Finance](https://www.spglobal.com/market-intelligence/en/solutions/products/securities-finance) · [IBKR 可借证券说明](https://www.interactivebrokers.com/en/trading/short-securities-availability.php)

## 执行条件

- 美国卖空需要满足适用的借券确认、交割与失败交收规则。券商会根据库存和账户权限决定接受，借出证券可能被召回。股息补偿、押品利息、借券费用和强平会改变空头实际损益。美股标准交割的适用范围见监管说明。 [SEC Regulation SHO 指引](https://www.sec.gov/rules-regulations/staff-guidance/trading-markets-frequently-asked-questions-8) · [SEC T+1 说明](https://www.sec.gov/exams/educationhelpguidesfaqs/t1-faq) · [IBKR 空头风险及股息补偿](https://www.interactivebrokers.com/support/faq/content/risks-short-selling-1179663601)
- IBKR 的 Paper Trading 使用模拟的盘口顶部成交，没有真实深度和清算能力，对某些订单类型、部分成交及保证金也有模拟差异。它不能证明困难标的有真实借券库存、可按报价成交或在压力事件中维持仓位。本轮全程使用研究账本。 [IBKR 模拟限制](https://www.interactivebrokers.com/support/faq/content/limitations-paper-trading-account-35807733) · [IBKR 模拟保证金](https://www.interactivebrokers.com/support/faq/content/margin-work-paper-trading-accounts-696232635)
- 香港资管通规则在市场中性和相对价值类别中允许申报多空类方向，实际交易范围受已审核的参赛账户、支持券商、风险限制和主办方规则约束。公开文本未给出对本项目适用的赛中重大变更批准流程，也无法确认该比赛账户的股券或保证金权限。 [香港资管通正式规则 §1.4、§3.1、§4](https://fundconnecthk.com/docs/quant-competition-rules-2026-10-13.pdf)

## 有限的股票级后续方案

研究协议先登记 A 公开价格相对强弱、B 剔除市场和行业后的残差动量、C 残差反转、D 固定行业内配对。获得样本后先用全部在册普通股的时点截面复核 A/B/C，采用永久 ID、行业生效日和信号可见日，训练期拟合系数，下一收盘执行标签。D 的股票配对方法须单独登记，ETF 阶段仅用一对预定消费行业 ETF。先验收退市和停牌前后完整账务、市场和行业敞口、分组 IC 与单调性，再逐级引入只能部分成交、动态借券费用、召回和保证金约束。逐日跟踪总敞口、净敞口、滚动 β 和压力损失，美元金额相等仍可能有方向性风险。

**推进条件。** 先拿到有权使用的一段可核验股票、退市和时点库存/费率样本，按永久标识和事件时间对账。再由 Research Lead 决定是否投入股票级验证。若只能获得现存股票、当下成分名单、示意卖空费率或模拟盘口，继续暂停股票级绩效研究。 [四个方向和固定参数](round4-research-protocol.md)

四个 ETF 影子候选在历史检验段扣费后净年化均为负，三个截面 IC 区间均跨零，低市场相关尚不足以为股票级执行立项提供证据。 [完整实验和成本结果](round4-research-audit.md)
