# V5-A 股票池核验与报价

## 自定义历史股票池

Index One 的公开操作目录显示，证券参考接口可按历史上市日期及退市日期筛选，包含交易所、证券类型和永久标识。它也说明已归档记录会被直接丢弃，即使关闭当前活动状态筛选也不能恢复。历史请求时间能过滤当前参考目录里的上市区间，仍需要证明进入和退出的全集。事前市值、成交额必须从逐日 EOD 和可知窗口取，禁止用参考主表的当前市值或平均成交量排序。需要独立取得历史公告、证券交易状态和归档证券。 [Index One 开发文档](https://indexone.io/docs)

本账户三个定向新增测试的结果如下。

- **TWTR** 的精确 2022-10-27 查询返回最后一条报价，复权和名义收盘相同，均比公告现金对价低 **92.251 bps**。11 月 7 日精确报价与选股 as_of 无记录，估值 as_of_full 则仍返回 10 月 27 日原报价。此前公司行动查询没有返回终止现金行。NYSE 正式通知确认实际终止对价和停牌。EOD 字段在该案例不包含终止支付。Index One 指数引擎有独立公司行动节点，未能确认它是否有未公开的 TWTR 结算台账。 [NYSE 退市通知](https://www.sec.gov/Archives/edgar/data/876661/000087666122000890/ruleprovisionnotice.htm) · [Index One 公式](https://indexone.io/formulas)
- **SIVB** 的 2023-03-13 精确价格为零行，普通选股 as_of 和估值 as_of_full 均返回 3 月 9 日价格。这会把最后报价带过停牌或退出日期。筛选必须检查真实成交日期与独立交易状态，否则不能把返回值当作当日成交或继续可选。
- **META** 在 2022-06-08 和 06-10 的历史参考预览均显示 META.US，底层永久 ID 相同。发行人公告的新 ticker 生效日为 06-09。该样本验证了可连接同一标识，也证明返回的符号可能是统一后的当前口径，历史 ticker 需独立有效日表。 [Meta 正式公告](https://www.sec.gov/Archives/edgar/data/1326801/000132680122000070/may312022-exhibit991.htm)

**当前仍不能验收自定义池。** 未解决项目为完整归档成员覆盖、停复牌状态和可复核的终止现金／换股台账。等待供应商提供清单及试点数据前，股票单因子与 A–F 不运行。英文询问信已备好，未发送。 [邮件草稿](v5a-index-one-support-draft.md)

## Databento 预算与 Round 5

Databento 的公开 Security Master 提供自 2005 年起的上市级别时点标识和退出记录，按周更新，交易日级停牌还需专门的 status 数据和可成交记录。Corporate Actions 支持保留历史版本、拆并及分配类记录，可能作为归档和现金事件的补充。现有赛事赠额未证明解锁参考订阅或 TWTR 实际现金字段。参考产品另立订阅核验，不能用市场行情的每次报价替代。SEC 公开事件可抽审个案，不能作为十年全池的完整缺失补丁。 [Security Master](https://databento.com/docs/datasets/security-master) · [Corporate Actions](https://databento.com/docs/datasets/corporate-actions) · [账单与参考产品](https://databento.com/docs/portal/billing)

| Databento 最小行情请求 | 范围采用 UTC，结束不含 | 实际账户报价 |
|---|---|---:|
| SPY 日线，EQUS.SUMMARY ohlcv-1d | 2025-12-18 00:00 至 12-23 00:00 | USD 0.000004693866 |
| XLE 日线，EQUS.SUMMARY ohlcv-1d | 2025-12-04 00:00 至 12-09 00:00 | 未获得 |
| SPY 分钟，EQUS.MINI ohlcv-1m | 2025-12-19 20:57 至 21:00 | 未获得 |
| SPY BBO，EQUS.MINI bbo-1m | 2025-12-19 20:57 至 21:00 | 未获得 |

当前执行进程没有继承用户 Databento PowerShell 密钥，因此四项总报价仍未知。证据仅支持已知一项金额。建议把四项初始市场行情的批准上限定为 **1 美元**，参考订阅另行确认。明确批准前没有付费下载或消耗赠额。以下脚本可在原先已经填好环境变量的 PowerShell 里一次补齐三项报价，不传送密钥，也不开启下载选项。

    $project = 'D:\CDS\quant\momentum_quant\Momentum_quant\etf-momentum'
    $probe = 'C:\Users\cuber\.codex\worktrees\pro-data-acceptance\Momentum_quant\etf-momentum'
    $env:PYTHONPATH = "$probe\src;$project\data_cache\pro_data_sdk"
    $python = "$project\.venv\Scripts\python.exe"
    $entry = "$probe\23_pro_data_acceptance.py"
    & $python $entry databento --symbol XLE --start 2025-12-04T00:00Z --end 2025-12-09T00:00Z
    & $python $entry databento --symbol SPY --dataset EQUS.MINI --schema ohlcv-1m --start 2025-12-19T20:57Z --end 2025-12-19T21:00Z
    & $python $entry databento --symbol SPY --dataset EQUS.MINI --schema bbo-1m --start 2025-12-19T20:57Z --end 2025-12-19T21:00Z

**Round 5 当前授权目录仍有 0 份逐日 CSV，也没有补充成交确认文件。** 优先等收到从 2026-10-23 期初到最新可用日的报表后运行既有进口和资格检查。真实参评状态、SHY 口径和策略切换条件仍待核验。此次新研究没有改动 Round 5 分支或比赛账户。
