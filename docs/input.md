# JSON 输入与模拟口径

所有交易日期用 YYYY-MM-DD。价格、费用、权重可用十进制字符串，权重 0.05 = 5%，费用用 bp，最低佣金用元。各表不要有重复键。

## 目标生成：`targets`

`--slots` 必须显式提供。真实历史回测按 [Skill](../SKILL.md) 从官网获取教学名额，存到 Git 忽略的 `inputs/` 或任务临时目录；`examples/demo-slots.json` 是格式相同的虚构测试夹具，不提供真实策略输入。

| 部分 | 字段 | 口径 |
| --- | --- | --- |
| schedule | period, signal_date, trade_date | 每期一行。signal_date 严格早于 trade_date；trade_date 在该教学年月内。年月不是官方调仓日期。 |
| candidates | as_of, price_as_of, symbol, industry, total_market_cap, close_raw, min_buy | as_of=信号日；行业与市值必须当时可见；close_raw 是未复权收盘价，price_as_of 不晚于信号日。min_buy 是最小合法买入股数。 |
| 输出 | targets, unfilled_slots | 行业内按市值降序，同市值按代码升序；买入一手超过 2 万元跳过。每名额 5%，不跨行业递补。 |

股票池由输入决定。要研究中证 800，须传入在该信号日已生效的完整成分，不用今天的名单或把发布日期当作生效日。用户负责验证历史成分及行业覆盖。行业缺失和真实候选不足可能生成相同的空缺，请先检查输入覆盖。

## 交易回放：`simulate`

| 部分 | 字段 | 口径 |
| --- | --- | --- |
| 顶层 | calendar, price_basis, initial_cash | calendar 是完整、升序的交易日历；price_basis 固定为 raw；现金单位为元。 |
| costs | commission_bps, min_commission, slippage_bps；可选 sell_stamp_bps, transfer_bps, commission_includes_transfer_fee | 可省略。教学默认：股票佣金万 0.86、最低 5 元，滑点每边 5 bp。印花税及过户费按下文公开费率。券商报价若已含过户费，设 commission_includes_transfer_fee=true，防止重复计费。 |
| execution | sizing, retry_sells, refill_after_exit, limit_up_buy | 默认 pre_close、true、true、legacy_intraday_break。sizing=open 仅用于显式对照；limit_up_buy=block 禁止涨停开盘买入。 |
| instruments | symbol → min_buy, step | 最小买入数量和增量。初版每个证券全区间用同一规则。 |
| targets | signal_date, trade_date, weights | 目标权重只做多、合计不超 1。可用 --targets 接入目标生成的结果。非调仓日仅处理待重试卖单。 |
| bars | date, symbol, suspended, pre_close, open, low, close, limit_up, limit_down；可选 limit_rule、limit_status | 必须是未复权价，停牌用 suspended=true；未停牌须有正的开收盘价；参与调仓的未停牌标的还须提供实际可在开盘前取得的 pre_close（除权日使用当日已知的交易参考价），不拿开盘价补缺。无涨跌停限制必须明确写 limit_status=unrestricted（不能同时传价格或回退规则）。两侧空值但未明确标注，不代表无涨跌停。旧版兼容口径只在判断涨停开盘买入时使用日内 low；缺 low 则不成交。 |
| actions | date, symbol, share_ratio, gross_cash_per_old_share 或 net_cash_per_old_share, 可选 taxable_per_old_share、fractional_settlement | 给定统一生效日，开盘前作用于原持仓；股数乘 share_ratio，现金按变动前股数乘每股分红。gross 在卖出时依持有期补税，默认税基为税前派息，可显式传入含应税红股的每股税基；net 已扣税，不再补征，也不能另传税基。不内置历史修订。 |

- **停牌**：不成交，已有持仓以最近收盘价估值，送转和派息时同步调整旧估值。缺行直接报错，不把缺行情当停牌。完整日历必须来自正确的数据源，程序不能发现输入中被整体漏掉的交易日。
- **涨跌停**：日线无法判断排队和实际成交。跌停开盘拒绝卖出。默认兼容旧版：涨停开盘后若当日最低价低于开盘价，允许按开盘价模拟买入。这是事后日线近似，不代表开盘时知道会开板，也不证明能排到。做保守对照可设 limit_up_buy=block。成交价保留开盘价，滑点按成交额单独作为现金成本扣除，不推断集合竞价容量。
- **复权**：不把前／后复权价格当成交价。费用、整手和价格限制均用未复权价格，公司行动单独记账。教学版把派息和送转记在同一个指定日。税前派息的应税金额按原持仓批次登记，卖出按先进先出分摊，按自然月／年计算交易日前一日已持有的期限，以 20%／10%／0 补扣。按 [财税〔2015〕101号](https://shanghai.chinatax.gov.cn/zcfw/zcfgk/grsds/201509/t418999.html) 所述个人 A 股口径建模，不覆盖早期制度或其他纳税主体。不模拟除权与到账分离、配股、换股或退市清算。历史输入遇到这些情形应声明处理口径，不能把无行情当退市自动兑现。
- **执行**：默认使用已知的前收参考价计算组合预算和目标股数，开盘价只用于成交及现金约束。停牌时可用已知参考价或既有估值；缺有效前收不拿开盘价顶替。根据目标与现有持仓的差额、买卖最小量和可合法卖出的零股定量。先清非目标旧仓，再减持超配标的，之后买入；同类按代码序。遇停牌、跌停等，卖不掉的合法数量在后续开盘继续重试，直到成交或被新调仓目标替换；只有调仓时因旧仓卖不掉而未完全分配的买入预算，才会在旧仓后来卖出、释放现金时尝试补买；可关闭 refill_after_exit，不会每日无条件追买。送转时按事件调整待卖的保留股数。顺序仅是教学假设，不是实盘规则。
- **输出**：成交、未成交、每日现金／净值、期末持仓及尚待卖出的数量。成交里的 retry 表示延后重试，signal_date 保留触发该卖单的信号日期。总收益相对初始现金；最大回撤从初始净值开始计算；年化按首尾日历天数及 365.25 天计算，样例太短时无经济含义。交易记录仅为模拟。


## 沪深 A 股公开费率与教学假设

- **印花税**：卖出单向，2023-08-28 之前 10 bp，起日起 5 bp。参见[印花税法](https://guangdong.chinatax.gov.cn/gdsw/zjfg/2023-03/06/content_1f02a0e8bc254856aa0cc68a8cae0c74.shtml)和[减半公告](https://fgk.chinatax.gov.cn/zcfgk/c102416/c5211343/content.html)。
- **过户费**：沪深均买卖双向，2022-04-29 之前 0.2 bp，起日起 0.1 bp。参见[中国结算业务大事记](https://m.chinaclear.cn/zdjs/dsj/about_dsj.shtml)和[降低过户费通知原文（券商转载）](https://download.gjzq.com.cn/gonggao/nr/CSDC_About_Transfer_Fee_Decrease_Tips.html)。
- 各项费用分别取到分；非零滑点不改变成交价或涨跌停边界。滑点没有统一 A 股行业标准。5 bp 是教学假设，不是实测；建议与 0、10 和 20 bp 每边对照。佣金和最低收费不是券商报价；有交割单时，按自己账户的口径覆盖。框架不另加佣金已涵盖的经手费或监管费。
- 默认费率仅用于本仓库 2016 年起的沪深 A 股教学范围。更早历史、其他市场、非股票品种或合成测试，要明确指定相关税率；示例刻意使用 0 费用和 0 滑点，以展示执行路径。


## 送转后不足一股：显式结算

- 理论股数为整数时按比例入账。出现小数时，不自动四舍五入，也不把不足一股默认折现。
- 有账户结算事实时，将 `fractional_settlement` 写在该事件中，例如 `{"method":"reported","shares_after":1500,"cash_net":"2.50","source":"对应结算记录"}`。`shares_after` 是本模拟账户事件后总股数，而非新增股数；`cash_net` 是仅针对零碎股的实收净现金，不混入分红。不得对同一不足一股同时入账一整股和现金。
- 只有权益公告，没有账户分配结果时，可**显式**跑无现金的 `floor_scenario` 和 `ceil_scenario`，都须说明 `source`。这是对未知整股分配的两种敏感性，不是账户真实结算，也不保证收益构成上下界。零碎股的实际分配取决于集合分配或公告中的折现金额；深市可参见[中国结算发行人业务指南](https://www.chinaclear.cn/zdjs/editor_file/20200113140713492.pdf#page=26)。
- 不足一股且没有明确输入时停止；不会静默忽略。输出 `fractional_settlements` 单独保留理论股数、入账数、净现金、模式与来源。税批次在已结算总数内分配，不额外创造股票；暂仍假设与送转事件同日结算。对后续才支付的现金，不能提前按已收现金使用。


## 涨跌停价缺失：按当日规则回退

- 优先取 [Tushare 每日涨跌停价](https://tushare.pro/document/2?doc_id=183)或等价的交易所行情。有哪一侧的真实限价就保留哪一侧；只补缺失的部分。
- 对确知适用普通四舍五入规则的沪深股票，在缺价行填写 `"pre_close":"10.05"` 和 `"limit_rule":{"pct":"0.10","tick":"0.01","source":"已核实的当日规则和证券状态出处"}`。pct 用小数，10% 写 0.10；tick 用元。以除权日当日已知的参考前收为准，不用后复权价。按最小价位四舍五入，至少变化一档、下限不低于一档，见[深交所计算说明](https://www.szse.cn/www/investor/warning/t20190513_567105.html)。模拟器记录来源，不联网核验其是否适用于该证券和当日。
- Lite 不默认 10%，不按今天的 ST 状态倒填，也不从代码猜上市初期、退市整理首日或规则变更的适用范围。无涨跌停需要明确的 `limit_status: unrestricted`。非对称、非标准舍入或分以下报价的情形请提供原始限价。
- 输出 `limit_fallbacks` 记录实际判断订单时用到的推算日期、证券、侧别、参数、来源和限价；不把推算价伪装成原始报价。开盘价与限价冲突仍报错，不夹到区间里假装成交。
