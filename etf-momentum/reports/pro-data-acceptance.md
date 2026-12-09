# 专业数据源权限与样本验收

首次验收日期为北京时间 2026-12-09，2026-12-10 补录 Databento 账户询价。证据包括两封用户提供的邀请函、供应商公开资料、匿名接口响应、当前本地凭据状态及冻结的 Yahoo 文件。Databento 历史元数据和询价认证已通过，行情载荷与账户额度待核。Index One 队内认证待核。

## 权限矩阵

| 检查项 | Databento 实际证据 | Index One 实际证据 | 下一项可验证证据 |
|---|---|---|---|
| 邀请及费用 | 团队收到 125 美元初始历史数据赠额。剩余、实际到期和参考数据是否抵扣未知。 | Professional 免费至 2027-03-31。团队绑定、席位角色、单独数据费或到期后的续费设定未知。 | 账户 Billing / License Manager 与团队计划页，隐藏组织与个人标识。 |
| 数据集、交易所、历史起止 | 已认证查询 EQUS.SUMMARY，目录从 2024-07-01 UTC 起，日线结束边界为 2026-12-09 00:00 UTC。其他数据集与逐交易所许可待核。 | 未实测。公开计划写全球 EOD 和 15 年以上时点数据。具体交易所、指数、字段及团队可读起止未知。 | Databento 按 dataset、schema 查询范围，再用两端样本验授权。Index One 由获准工作流及证券样本双证确认。 |
| 日线、分钟、逐笔、订单簿 | 认证目录返回 EQUS.SUMMARY 的 ohlcv-1d、statistics、definition。SPY 日线已得到报价，载荷未读取。分钟、逐笔、BBO 和 L2/L3 仍待核。 | 未实测。公开计划的全球行情口径为 EOD。日内指数计算、日内原始市场行情、逐笔和订单簿分别核对。 | 单标的、单 schema 逐项核对。首轮只请求日线、分钟和 BBO 的报价。 |
| 历史指数成分、权重 | 尚无该项账户权限证据；市场行情和 Security Master 不能替代历史指数权重档案。 | 公开 API 可读取属于同队的工作流历史 holdings、weightings、universes。第三方指数完整历史成分及权重授权未知。 | 先读一条历史工作流记录。再对目标指数核对公告日、生效日、权重及退出成员，并确认再利用授权。 |
| 时点 Security Master、永久 ID | 存在独立参考产品，账户访问未知。交易数据 instrument ID 的范围须单独验证。 | 文档支持 FIGI 映射，历史标识、ticker 变更、合并/拆分、证券和发行人对应关系与导出许可均未知。 | 测一只更名或 ticker 复用证券，检验同一 ID 跨事件的记录及可知日期。 |
| 公司行动、复权及退市 | 有单独 Corporate Actions、Adjustment Factors、Security Master。当前授权、退市收益或最终分配字段未知。 | 有工作流公司行动表与指数计算处理说明。第三方证券级原始可访问字段、修订和退市结算未知。 | 分别验现金股息、拆股、退市支付、公告/生效/供应商可知日期及记录修订。 |
| 基本面 | 当前授权未知，现有行情和证券定义不足以验证时点会计因子。 | 公开计划含基本面操作。财报公开时间、版本修订、币种、来源及下载范围均未验证。 | 同公司两次报告及修订记录，验证公开时间与原始值，阻止期末日期或最新修订穿越。 |
| 融券库存、借券费及召回 | 未发现本账户获准的历史逐日字段证据。 | 未发现本账户获准的历史逐日字段证据。策略支持多空计算不能验证现实融券。 | 补核独立证券融资来源及库存、费率、召回、可借数量与日期。 |
| API 限速、超额与有效期 | 本账户配置未知。公开文档有 429 和按使用量计价，预估以同一请求 get_cost 为准。 | API Key 用量计划可能返回 429。当前实际限速、用量和异常收费未知。公开所列 Professional 450 美元/月仅作目录参照。 | 只看账户面板和团队订单条款，适用上限不通过请求轰炸探测。 |
| 本地存储、内部研究、结果分享 | 每个 feed 和参考产品须核实协议，包含期限、团队内部、前瞻封存、可分享衍生结果及删档。尚未核实。 | 自建指数产出的权利与第三方底层市场数据许可不同。本队原始数据、外部审阅和到期后的保留许可未知。 | 先拿到有效协议或书面确认。未经确认，Git 仅保存代码、公共资料、方法和非敏感验证状态。 |

[Databento Historical 文档](https://databento.com/docs/api-historical) · [EQUS.SUMMARY](https://databento.com/docs/datasets/equs-summary) · [EQUS.MINI](https://databento.com/docs/datasets/equs-mini) · [Databento 证券参考目录](https://databento.com/docs/datasets) · [Index One 计划](https://indexone.io/pricing) · [Index One 历史工作流查询](https://indexone.io/docs/reference/data-query) · [Index One 条款](https://indexone.io/terms)

## 接口验证与费用

- Databento 官方历史元数据入口匿名 GET 返回 **401**，仅验证网络和认证边界。2026-12-10 用户在本机密封输入凭据后成功取得认证目录和报价，本报告只保留所返回的非敏感结果。公开条款说明新客历史赠额通常注册后六个月到期，具体账户余额和期限看 Billing。官方历史元数据及成本查询免费，实际报价受 schema、交易所、区间和计划影响。参考产品有独立定价和许可，未假定可用历史赠额抵扣。 [赠额与定价](https://databento.com/pricing/) · [用户协议](https://databento.com/legal/user-agreement/fees) · [逐请求报价](https://databento.com/docs/api-historical/metadata/metadata-get-cost)
- Index One 公开操作目录和 OpenAPI 均返回 **200**。对 https://mcp.indexone.io/ 发送匿名 initialize 得到 **200** 和真实 JSON-RPC result。llms.txt 同时列出的旧 API 主机路径 /mcp 现场返回 **404**。当前 Codex 工具清单没有 Index One 连接器，已证明能到达 MCP 协议端点，尚未核对队内 OAuth 授权、可用的只读工具限制和工作流权限。REST 采用固定官方主机、禁止重定向的 GET，取一个明确日期、一行数据，仅记录结果条数和验证的字段，无队内发帖、创建、部署或发布。 [Index One 开发文档](https://indexone.io/docs) · [机器可读文档](https://indexone.io/llms.txt) · [OpenAPI](https://indexone.io/openapi.json)
- 本轮读取费用 **0 美元**，依据是只有公开目录、匿名认证探测、认证元数据与成本查询和本地文件，付费行情调用为 **0**。Index One 的 2027-03-31 免费截止来自邀请，账单及续费尚未验收。Databento 的 125 美元是初始团队额，实际剩余额未知。

### Databento 首次认证询价记录

- **请求** EQUS.SUMMARY / ohlcv-1d / SPY。UTC 开始 2025-12-18 00:00，结束 2025-12-23 00:00（不含）。对应预期美股交易日 12-18、12-19、12-22。
- **认证目录** 三项 schema 均从 2024-07-01 00:00 UTC 起。ohlcv-1d 的 end 为 2026-12-09 00:00 UTC，definition 和 statistics 的 end 为 2026-12-09 05:00 UTC。该目录窗口只有约两年半，不能作为十年股票回测的证据。日期边界未通过行情行验证。
- **报价和状态** 0.000004693866 美元。探针返回 nonzero_quote_payload_skipped，没有请求行情正文，未发生该笔读取费用。结果尚未证明下载授权或实际行数。团队剩余额度、参考数据及融券条件仍待独立确认。 [报价定义](https://databento.com/docs/api-historical/metadata/metadata-get-cost?lang=python)

## Yahoo 基准与下一批最小样本

适配层复用原代码恢复 Yahoo 名义收盘，使用 XNYS 日历按预期交易日外对齐。冻结 Yahoo 快照只读。已看到 SPY 2025-12-18 至 12-22 的三个交易日和一次现金分配，三个日期有成交量。XLE 2025-12-04 至 12-08 有三个交易日及一次拆股，现有成交量快照未覆盖 XLE。两窗共六个收盘齐全。实际供应商匹配收盘、报价及次日执行价均为 **0 条已验证**。冻结 Yahoo 行情 SHA-256 为 4e34e1e052d4b7232f2f6707c3b8d9f35578b50c356d6010352abb6e56a2fdaf，Yahoo 成交量来源 SHA-256 为 3af80faace76c6f5016d0c2d92e4f6e5b6a80797398b0216a34e9025a7b1a6af。

1. **第一批** EQUS.SUMMARY 日线，分别一只 SPY 和一只 XLE，每窗最多七个自然日，四个日期边界按 UTC 且 end 不含。以 Nasdaq NLS+ 汇总收盘核对 Yahoo 名义收盘。10 bps 是诊断复查线，计算结果结合市场和时间口径解释。对成交量只比较相同覆盖范围的比值。该产品文档示例使用未经拆股、股息复权的价格。 [官方美国股票收盘示例](https://databento.com/docs/examples/equities/closing-prices)
2. **第二批** EQUS.MINI 取 SPY 靠近常规收盘前最多三分钟，以最后完整分钟价格及临收盘 BBO 核对口径。聚合 BBO 只代表该产品覆盖的场所。最后完整分钟的交易价、UTC 全日 OHLCV、汇总收盘和下一交易日汇总收盘分别记录。Yahoo 日线没有 bid/ask，价差用于独立诊断，没有跨供应商价差基准。节假日、提前收盘和夏令时均按 XNYS 收盘比较。未见匹配记录保持缺失，并且不会跨缺失交易日向后借价。 [聚合 BBO 和时间戳](https://databento.com/docs/datasets/equs-mini)
3. **第三批** 独立验收上述两只标的参考行动文件，一条退市记录，以及 Index One 同一已授权工作流的明确历史值、持仓、权重和宇宙记录。只确认历史数据库在该时点可用的值与修订机制，不能从单个观察根推全量覆盖。参考文件用本地规范字段 event_split 和 event_cash，普通日 1 和 0 也需要数据完整性证据。比较校正后收益采用 (本日名义收盘 + 本日每新股份分配) × 本日拆股率 ÷ 前日名义收盘 − 1。原始复权级数基准可能不同，比较收益率和事件，而非直接比较复权价格级别。

**预算估计。** 公开面板与历史报价预计 0 美元，SPY 最小日线窗口已有账户报价，其他窗口与参考数据尚未询价。当前入口遇非零或无法核实的 get_cost 一律跳过行情读取。获得明确权限后，第一批按最多 10 个交易日证券行规划，第二批限制同一标的、每 schema 三分钟，第三批独立确认参考许可并先索取费用。若扩展到约 500 个成员、十年 2,520 场，日线约 126 万证券行的量级。仅用于估算，正式预算按历史成员逐日期和可计费字节，以及账户单价、平价抵扣和固定参考费算出，分享前另核条款。未拿到可核报价和团队余额前，已批准执行上限保持 0 美元。

## 本地复现

可在独立工作树用项目 Python 运行。Databento 官方 Python SDK 是可选、单独安装的工具，仓库现有依赖未改。本机凭据只从环境读取。PowerShell 可用 Read-Host -AsSecureString 手工密封输入，再只设置当前窗口的 DATABENTO_API_KEY。不要把字面密钥放在命令行、截图、聊天或提交中。Index One 先在供应商后台确认套餐、只读权限和已有队内工作流，然后通过官方机制授权。REST 探针仅读 INDEXONE_API_KEY、INDEXONE_ID_TOKEN、INDEXONE_WORKFLOW_ID，不需要从浏览器提取登录凭据。

    $env:PYTHONPATH = Join-Path (Get-Location) "src"
    $proSecret = Read-Host "Databento API Key" -AsSecureString
    $env:DATABENTO_API_KEY = ([pscredential]::new("local", $proSecret)).GetNetworkCredential().Password
    Remove-Variable proSecret
    python 23_pro_data_acceptance.py databento --symbol SPY --start 2025-12-18T00:00Z --end 2025-12-23T00:00Z
    python 23_pro_data_acceptance.py index-one --when 2025-12-19T21:00Z

Databento 默认仅检查元数据和询价。有明确的零价报价与本地许可才加 --read-zero-cost。若协议允许把最小片段留在本机，再加 --save-local，文件进入忽略的 data_cache/pro_data。Index One 只有确认当前套餐包含该只读请求才加 --confirmed-included-read，按实际工作流时点替换 --when。compare 子命令支持逐列合并本地已授权样本、Yahoo 封存收盘和成交量快照。

## 研究结论

**V4 仍阻塞。** 专业数据入口使历史股票池、PIT 标识和退市事件值得马上验收。指数组合成分许可、退市实现损益、以及逐日库存和借券费仍无账户级证据。市场中性股票策略继续暂停。

**V5 可以审核预登记草案。** 日线和公司行动若通过验收，可优先研究价格和成交量因子。价值、盈利质量需等待有原始公告时间和版本的基本面。研究仍在数据及协议阶段。 [V4 闸门和 V5 草案](pro-data-v4-v5-protocol.md)
## 工程验收

Windows / Python 3.12.15 全量 131 项通过，包括 9 项专业数据验收测试。验证了严格限时单标的请求、非零和异常报价不发下载、报价与读取条件一致、MCP/REST 查询边界、日线来源区分、拆股股息算术、缺失交易日及临收盘报价时序。账户样本仍未实测。实际询价使用本地独立目录安装的官方 Databento SDK 0.92.0。
