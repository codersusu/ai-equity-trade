# 日内交易独立研究方案

2026-12-30 UTC，研究范围限流动性较好的股票和无杠杆股票 ETF。目标是检验普通现金账户能否在正常时段内获得有经济意义、可重复、能覆盖交易摩擦的增量回报。所有决策本地计算，不购买服务，不接入任何交易账户。

**研究起点。** 本目录自包含。开始时已经读过仓库 [6d81b6b 的研究](https://github.com/codersusu/ai-equity-trade/tree/6d81b6be2e41465287eaa4d0ac1d61a611c810c5/intraday)，知道原先 22 个检验、SPY 首小时趋势的跨期不稳定和 2025-04-09 的影响。也读过文献中的回测。新规则先登记再运行，其时间切分用于检验迁移与衰减，不把重复历史、不同来源的同一天、相关指数或重新定义的策略当成独立盲样。本文为事前方案，实施记录和最终判断见同目录 README。

## 一、先验与相互竞争的解释

以下列出对决策有影响的资料。期刊论文如果只核到摘要，严格按摘要使用。工作论文、交易者自述和社区代码不作为业绩凭证。

| 研究或案例 | 发现、反证及本轮用途 |
|---|---|
| [Barber 等，JFM 2014，全文](https://faculty.haas.berkeley.edu/odean/papers/Day%20Traders/The%20Cross-Section%20of%20Speculator%20Skill.pdf)；[SEBI 2024，第 1–2 页](https://www.sebi.gov.in/sebi_data/attachdocs/jul-2024/1721818619980.pdf) | 台湾 1992–2006 年账户中能持续、可预测地实现费后正异常收益的日内交易者不足 1%。印度 2022–23 财年，前十大券商样本中 71% 的现货日内个人交易者净亏。两项统计口径不同，都不能直接外推为某一美股规则的胜率。 |
| [Gao 等，JFE 2018，摘要](https://ideas.repec.org/a/eee/jfinec/v129y2018i2p394-414.html)；[Rosa，摘要](https://doi.org/10.1002/fut.22375) | 前者使用 1993–2013 年标普 ETF，前收至 10 点的收益预测最后半小时，在高波动、大成交量及重大宏观消息日较强。后者发现隔夜预测尾盘收益在样本外消失，信号强弱可能重要。固定方向检验，不按结果寻找最佳阈值。 |
| [Baltussen 等，JFE 2021，摘要](https://ideas.repec.org/a/eee/jfinec/v142y2021i1p377-403.html)；[Ivanov 与 Lenkey，美联储研究，全文](https://www.federalreserve.gov/econresdata/feds/2014/files/2014106pap.pdf) | 60 多种期货的尾盘延续可由负 gamma 对冲需求解释，预测变量为前收到最后半小时开始前。另一项研究表明资金流可大幅抵消杠杆 ETF 机械再平衡。仅见价格延续不足以识别谁在交易。 |
| [Heston、Korajczyk 与 Sadka，JF 2010，摘要](https://ideas.repec.org/a/bla/jfinan/v65y2010i4p1369-1407.html) | 个股相同半小时在不同交易日有延续，持续至少 40 日。短于一小时的反转可能来自暂时流动性失衡与成交价在买卖两侧交替。本轮分别测同一时段的重复需求、急跌修复、异常放量趋势，并检查执行延迟。 |
| [Lucca 与 Moench，纽约联储，全文](https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr512.pdf)；[Kurov 等，FRL 2021，摘要](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3134546) | 早期研究发现例行 FOMC 公告前有较高超额收益，后续研究延伸至 2019 年，发现 2015 年后基本消失。只截取当日公告前的部分，不承担前夜或公告跳空，不能完全复制原论文。 |
| [Limkriangkrai 等，PBFJ 2023，摘要](https://ideas.repec.org/a/eee/pacfin/v80y2023ics0927538x2300152x.html) | 亚太首尾动量在日本、中国较突出，韩国较弱，香港、新加坡证据不足。将同一可观察规则移到当地 ETF，控制各自交易时钟与费用。 |
| [Huang、Jorion、Lee、Schwarz，FEDS 2024，全文](https://www.federalreserve.gov/econres/feds/files/2024080pap.pdf) | 15 万笔真实交易，券商分配给不同做市商的成交成本持续有差异。这支持按实际成交披露校验数量级，也解释了为何不能把跨券商均值当作某个账户的保证。 |
| [SEC 工作人员复盘，2015-08-24，首页](https://www.sec.gov/marketstructure/research/equity_market_volatility.pdf) | SPY 较前收低开 5.2%，09:35 前跌至 −7.8%，09:40 已收复开盘价。开盘流动性供给和价格发现可制造反转，也可能恰好在最需要时无法成交。拒绝用同一根高低价的有利顺序构造收益。 |

### 实务与开源代码审阅

- [Brett Steenbarger 交易记录，11 月 23 日条目](https://traderfeed.blogspot.com/2026/11/innovation.html)建议看跨指数参与广度、相对同一时刻的成交量，区分广泛趋势和轮动。下文将其变成固定规则，只用当时已知的量，不使用当日总量。
- [Zarattini、Barbon、Aziz，开盘突破研究，§2–4](https://concretumgroup.com/wp-content/uploads/2026/02/A-Profitable-Day-Trading-Strategy-For-The-U.S.-Equity-Market.pdf)在 2016–2023 年逾 7,000 只股票中按相对量选前 20 名，报告夏普从 0.48 升至 2.81，使用多空、最高 4 倍杠杆与每股 0.0035 美元佣金。[QuantConnect 复作讨论](https://www.quantconnect.com/research/18444/opening-range-breakout-for-stocks-in-play/)指出分钟事件处理可能在进场下一分钟才挂止损。[Vaid 2026，工作论文，第 1 页及复盘](https://zenodo.org/records/23912606/files/ORB_Backtest_Paper_Riyansh_Vaid.pdf)说明分钟和日线复权不一致会在分拆日制造巨额假盈利。下文只比较预先完成的窗口，用股价乘量及同日比率，拒绝推断排队顺序。
- [SPY 动态区间论文，§2–4、表 3](https://concretumgroup.com/wp-content/uploads/2026/02/Beat-the-Market.pdf)的同侧区间与 VWAP 出场版本在 2007 年 5 月至 2024 年 4 月报告无杠杆年化 9.7%，19.6% 版本含波动调整和杠杆。作者实测的每股 0.001 美元平均滑点来自随机方向、整分钟开始前发单。[Delgado 2026 独立复作，SSRN 摘要](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7323419)强调典型价 VWAP 与入场确认，披露 2025 年 9 月至 2026 年 8 月的弱表现和扩展搜索。我们单独标注发表后的时段，只做多、一天一笔，不能据此断言原版表现。
- [开源实现 A](https://github.com/alienblack/Intraday-Momentum-Strategy-SPY-ETF-Python-/blob/2ca3c6365bcdf5e890dfc12f971be4ea0153416a/src/backtester.py)的日波动有滞后一日，但半小时判断和部分成交使用同一收盘，另有 4 倍杠杆上限。[实现 B](https://github.com/alex-c-ng/orb_backtest/tree/0b94604fb6f28c01f4bb25d292b3210d3d8f516e)依据首根蜡烛方向在 09:35 进入，与等待区间被突破有本质差别。[实现 C](https://github.com/sam-bateman/trading-orb/tree/23f2400a696296cddb00166dd429c0d048bee1bb)自述约 8,000 个组合、41 天样本的过拟合经历。[实现 D](https://github.com/nyyyaomi/intraday-momentum-research/tree/53c71081aba1c95cb53d82ca45c1b1e3577f5cb2)明确例子是合成数据。仅审阅公开文本及代码，不执行外部策略。

## 二、数据和可交易性

数据支出为零。原始文件不进入版本库。公开下载不保证上游授权、后续稳定性或数据正确性。数据只用于个人统计研究，复现者须核对原站许可。[inputs.csv](inputs.csv) 固定文件、地址、日期、数据段和 SHA-256。数值审查在计算任何策略损益之前进行。

| 输入 | 初检与边界 |
|---|---|
| [SPY 分钟](https://github.com/prsdro/spy/tree/36c18e584a32cd3b4f119a15ef786e3a023fdcb7) | 与旧项目共用上游，另写解析和回测。2000 年每个正常交易日均有缺条，先从 2007 年取样。2016 年 7 月精确重复 7,800 条，8 月整月缺失。2020 年 3 月四个熔断日各缺 14 条。时间解释为纽约时区的分钟起点。首笔与日线开盘价有时明显不符。 |
| [Doug Barton-Smith，Kaggle v374](https://www.kaggle.com/datasets/brtnsmth/intraday-market-data/versions/374) | 作者标注 CC0，Thinkorswim 经 Excel RTD 和数据库记录，约 3 秒更新，2020–2026。使用 SPY、QQQ、IWM 同步屏幕值。文件可能倒序、整周缺失、重复、陈旧、无表头或分隔符不同。2020-08-14 与 08-21 两周只保留到分钟，不能用于秒级延迟。记录时间不是交易所时间，既非逐笔成交也非盘口。 |
| [sujalgawas 两个分片](https://huggingface.co/datasets/sujalgawas/trade-1min-stock-5-yrs/tree/d9a6948f2297ca2b1b3ab030f067faa19e3cbb26) | 名称写 5 年，实际 8,649,731 行只跨 2025-03-28 至 2026-09-28。UTC 时间，3 只 ETF 和 [全部 65 只股票](stocks.csv)，只用 OHLCV。大量低成交量和缺条，不假设全市场覆盖。行业为研究员粗分类，缺退市股与当时成分，有事后选样偏差。 |
| [Yahoo Finance](https://finance.yahoo.com/quote/SPY/history/) | 日线用未作分红调整的 close 和除息日金额，限无近期拆分的三只 ETF。小时线仅用本地同日比值。部分市场首小时量常为零，拒绝用其做流动性筛选。校正时区、严格截断附赠的实时记录。小时历史滚动失效，保存本地快照尤其重要。 |
| [美联储日历](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm)和[历史会议](https://www.federalreserve.gov/monetarypolicy/fomc_historical.htm) | [逐条声明地址](fomc.csv)，从[2013-03 统一 14 点公告](https://www.federalreserve.gov/newsevents/pressreleases/monetary20130313a.htm)起。排除临时会、书面表决与 2020 年 3 月取消的例会。不用声明文本及事后分类。按最终公布的例会日期近似当时日程，未逐次锁定日历修订版本。 |
| [Citadel OTC](https://www.citadelsecurities.com/rule-605-606-statements) 与 [Virtu NITE](https://www.virtu.com/about/transparency/rule-605-and-606-reporting/) | 2026 年 8–10 月公开的六份新制 Rule 605(a)(1) 明细。按[技术规范第 11–14、24、32 页附近](https://www.sec.gov/files/rules/sro/nms/2025/34-103939-appendix.pdf)解析，[新制合规日期](https://www.sec.gov/files/rules/final/2025/34-104147.pdf)为 2026-08-01。统计仅供校准，不能将这三个月回填成历史每笔实际成本。 |
| 备选 | [FirstRateData 免费样本](https://firstratedata.com/free-intraday-data)仅两周。[Alpaca](https://docs.alpaca.markets/docs/about-market-data-api)免费实时美股覆盖 IEX，完整实时覆盖的个人套餐页面为每月 99 美元，免费历史有最近 15 分钟限制。未开户。[NYSE TAQ](https://www.nyse.com/market-data/historical/daily-taq)含全市场成交、NBBO 及管理消息，尚未核定适用于个人的总价。未下载受限数据。 |

### 订单与费用

[SEC 定义](https://www.law.cornell.edu/cfr/text/17/242.600)下有效价差是相对于基准中点、以交易方向计的价格偏离的两倍。新制 605 合并 ODD 与 ROUND，排除纯碎股。按已执行股数（本地加转出成交）加权字段 35，并用字段 34 除以 32 复核量级。字段 33/32 是报价价差近似值。MXXNN 为市价，LYNNN 为可成交限价，LNNNN 为已进入可成交状态的非市价化限价，LNYNN 为中点或更优限价。第 52 项只统计后两类中有部分或全额成交的订单。第 12、13 项之和与第 10 项的比率是股数口径，不能解释成每笔全成概率，也不要求与撤单比例加总为一。时间桶由到单或可执行时点起算，未计个人端延迟。

2–5 万美元 SPY 市价单在这两个渠道中合计 137,348 单，近似报价价差 0.251 bp，有效价差 0.067 bp；在 5 千至 1 万美元档，65 只股票的上述中位数为 3.88 和 0.45 bp。披露中同档 ETF 与个股的差别明显。选择额外摩擦缓冲，不叠加两种价差，不预支价格改善。没有逐笔 NBBO、队列深度或完整的全美个股清单，不把小盘抢单、做市、空头、ETF 套利列入可用候选。

- 美国[现金账户](https://www.finra.org/investors/insights/frequent-intraday-trading)以已结算现金全额支付，不能卖完循环使用未结算款再当日卖出。主模拟按[现行 T+1](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins/new-t1-settlement-cycle-what-investors-need-know-investor-bulletin)重放。另按 [2017-09-05](https://www.sec.gov/newsroom/press-releases/2017-68-0) 前 T+3、之后 T+2、2024-05-28 起 T+1 做历史重放。近似结算日取交易日再排除[联储假日](https://www.frbservices.org/about/holiday-schedules)中 10 月第二个周一与退伍军人节（周日顺延）。特殊休市可能仍有偏差。
- 保证金账户要问具体券商是否迁移。[原规则](https://www.finra.org/rules-guidance/notices/21-13)通常以 5 个营业日内至少 4 次日内且占比超过 6% 认定 PDT，亦可据预期认定，最低净值 25,000 美元。[FINRA 26-10](https://www.finra.org/rules-guidance/notices/26-10)于 2026-06-04 生效，过渡可至 2027-10-20。已实施者取消上述两项限制，检查日内保证金缺口。[使用融资](https://www.finra.org/investors/insights/intraday-margin-requirements)通常至少 2,000 美元，可融资股票多头维持比例最低一般 25%，券商可加码。
- [Reg SHO 203](https://www.sec.gov/investor/pubs/regsho.htm)通常要求卖空前有可借依据。[Rule 201](https://www.law.cornell.edu/cfr/text/17/242.201)触发 10% 跌幅限制后，当天余下时段及下一交易日通常不能在全国最佳买价或以下做空。[券源、费率](https://www.interactivebrokers.com/en/trading/short-securities-availability.php)、定位费、召回和强平风险未取得。若按 360 天计一天，年借费 3% 和 30% 即约 0.83 与 8.33 bp，实际是否计收取决于券商和结算。未用负信号虚构可交易空头。
- [市价单](https://www.investor.gov/introduction-investing/investing-basics/how-stock-markets-work/types-orders)无成交价保证。触及限价不保证排到。[LULD](https://www.luldplan.com/)尾盘最后十分钟暂停可能没有恢复连续交易的机会，需另考虑被迫隔夜。未建模税后收益、资金汇兑和人工时间。

## 三、事前登记

**统一口径。** 全部做多。每个规则独立一份资金，不把各列收益相加。美股按纽约时间，仅在预定 390 分钟正常日操作，短市、缺信号日与未成日保留在分母。日线前收一律用紧邻上一交易日，扣去当日每股现金除息。价格数据要求有限、正值、OHLC 合法，分钟量为正。完全重复行仅取一次，冲突时间隔离。不得用收盘后才知的信息决定当日是否进场。

| 模块 | 开发 | 验证 | 一次历史留出 | 数量 |
|---|---|---|---|---:|
| A · SPY 分钟 | 2007–2013 | 2014–2019 | 2020-01-02 至 2026-03-31 | 5 |
| B · 三只 ETF 屏幕记录 | 2020-02 至 2022 年底 | 2023 | 2024-01-02 至 2026-12-22 | 8 |
| C · 个股横截面 | 2025-03-28 至 06-30 | 2025 下半年 | 2026-01-02 至 09-28 | 3 |
| D · 本地交易所 | 2025 上半年 | 2025 下半年 | 2026 年至 12-22 | 18 |

区间重置本金，滚动窗口允许使用先前历史。先固定代码和数据版本，再查看开发、验证收益。只纠正可证实的口径或程序错误，记录变动。留出前锁定，留出后不得用结果选参数。补充诊断独立标注。对照更早研究，另列 A 自 2024-05-13 起的表现。A 的 F 仅从 2013-03 起计。

### A · 单一 ETF 与交易时段

1. **G**。前收至 09:59 收涨，15:31 买、15:55 卖，捕捉延迟再平衡。
2. **H**。前收至 15:29 收涨，同一窗口交易，捕捉对冲需求。与 G 比较信号定义的差别。
3. **V**。10:00 至 15:30 每半小时观察刚结束的收盘价。过去 14 个正常时长交易日各算从开盘到该时点绝对涨跌幅，取均值 σ。上界为 max(开盘，除息后前收) × (1+σ)。当日累计典型价 VWAP 用 (高+低+收)/3 乘成交量求加权均值。首次严格高于上界和 VWAP 才买。后续观察价不高于两者较大值就退出，最迟 15:55，日内不再进入。历史缺同一时点或当日至观察点有缺口，不开仓。仓中无法判断下一观察点则在该观察点加一分钟退出。此设计有意偏向可执行性。
4. **R**。相对除息后前收低开至少 1%，09:59 收高于开盘，10:01 买、15:55 卖。检验隔夜卖压修复。
5. **F**。仅预定的美联储议息声明日，09:35 买、13:50 卖。迟延情景仍在公告前平仓。低频机制对照。

开、收均用对应分钟的开盘参考价执行。决策到执行至少隔一整分钟。V 在整点或半点加 1 分钟交易。F 与预定窗口用入场前两根的收盘价定量。入场缺条视为漏单，退出缺条持续找本时段下一合法分钟，绝不因退出缺失抹掉入场。另以同一窗口每天持有作频率缩放对照。V 用 10:01 到 15:55 的宽窗口，仅作方向参考。

### B · 跨指数广度和成交时延

同一套屏幕记录取 SPY、QQQ、IWM。各自执行 G、H 共六项，改在 15:30 决策。另两项使用 09:31 至 10:30 的同日简单收益，避免抢首笔。**S** 为三者全涨，买涨幅最大的，持有到 15:55，检验普遍需求与相对强度。**L** 为恰好两只涨、一只跌，买唯一下跌者，12:00 卖，检验短时流动性修复。平局按代码字母序。不存在可交易的对冲腿。

决策读时间边界严格之前最近的屏幕值，最长容忍 12 秒。要求当前信号及定量时对应标的在过去 60 秒内有价格变化。基准成交取计划执行时刻加 15 秒起的第一条有效记录，入场最多再等 12 秒，离场跨缺口顺延。若当天没有后续退出记录，量化时使用当日日线收盘再扣 50 bp 的事故代理，另把事故按亏损至少 5% 压力处理，任何这种缺口均禁止该规则进模拟。没有按结果选择最快或最慢报价。同步时钟比较用 SPY 分钟，期末另核对日线。挂牌价未变可能恰好供需平衡，剔除陈旧报价也会改变样本。

### C · 股票组合

使用全部 65 只股票，不按表现删股。每个规则最多 3 只股票，三等份预算，未用仓位为现金。按分数降序、股票代码升序打破平局。信号边界前一分钟收盘价须 ≥ 10 美元且存在。资金数量亦受过去五分钟已观察到的总股数 1% 上限约束。缺入场分钟视为未成交，退出顺延到下一有价分钟。本模块仅诊断，不可晋级。

- **X 放量突破**。09:30–09:34 五根齐全，前 15 分钟至少 12 根。09:44 收盘高于首五分钟最高且首五分钟收涨。前 15 分钟成交额（收盘乘量之和）相对过去 20 个正常时长交易日同一窗口中位数至少两倍，至少 16 个有效历史值。按该倍数排名。09:46 至 15:55。
- **Y 相对反转**。前 30 分钟有至少 24 根且首尾均存在。当日开盘至 09:59 收盘收益落后同源 SPY 至少 1 个百分点，按落后幅度排名。10:01 至 10:30。
- **Z 重复订单**。前 20 个正常时长交易日 15:30 开至 15:59 收的简单收益均值为正，至少 16 个有效历史配对，按均值排名，15:31 至 15:55。信号完全剔除当日尾盘。

### D · 跨境可行性

当地首小时收高于开盘执行 U，收低执行 D。隔开完整一小时，取第三小时起点开盘参考价进入，最后一个预定连续交易小时条的起点退出。小时线仅为价差预算初筛，不能证实整点可成交。首小时允许无量但须有完整合法价格。进出参考条要求有价且有量，缺失退出先找后续可用条，同日无法观察的持仓单列为未解决，给出损失压力，不重选标的。预定短市剔除交易，保留日数。表中为当地时间与单次往返 bp，本币单位头寸，不办理跨境换汇。

| 市场及标的 | 信号完成 | 进入 → 退出 | 往返 bp | 费用考虑 |
|---|---|---|---:|---|
| [美国](https://www.nyse.com/markets/hours-calendars) SPY、QQQ、IWM | 10:30 | 11:30 → 15:30 | 3 | 固定佣金加价差等的近似 |
| [加拿大](https://www.tsx.com/en/trading/calendars-and-trading-hours/trading-hours) XIU.TO | 10:30 | 11:30 → 15:30 | 10 | 每股每侧 0.01 加元 |
| [德国](https://www.xetra.com/xetra-en/trading/trading-calendar-and-trading-hours) EXS1.DE | 10:00 | 11:00 → 17:00 | 16 | 每侧 0.05% 加摩擦 |
| 英国 ISF.L | 09:00 | 10:00 → 16:00 | 16 | 每侧 0.05%，按[合资格 ETF](https://www.gov.uk/hmrc-internal-manuals/stamp-taxes-shares-manual/stsm101065)处理，不外推普通股 |
| [日本](https://www.jpx.co.jp/english/equities/trading/domestic/01.html) 1321.T | 10:00 | 11:00 → 15:00 | 22 | 每侧 0.08%，持仓跨午休，分拆后只用同日比例 |
| [香港](https://www.hkex.com.hk/Services/Trading/Securities/Overview/Trading-Mechanism?sc_lang=en) 2800.HK | 10:30 | 11:30 → 15:30 | 24 | 每侧 0.08% 加征费及摩擦缓冲，持仓跨午休 |
| [澳洲](https://www.asx.com.au/markets/market-resources/trading-hours-calendar/cash-market-trading-hours) STW.AX | 11:00 | 12:00 → 15:00 | 24 | 每侧 0.08% 加摩擦，避开收盘竞价 |

依据[同一券商的公开费用表](https://www.interactivebrokers.com/en/pricing/commissions-stocks.php)，均假设订单足够大，最低佣金、地方税、手数、当地开户资格和非美结算未逐户核定。计时起点固定，最后一根通常不足一小时。市场长度、币种和风险不同，无法据此裁定全球最优市场。每个规则另给零和双倍费用结果。

### 共同的资金、统计和决策规则

- A–C 初始 30,000 美元，独立现金账户，按当日开盘已结算现金的 90% 预算分配整股。预留费用和跳价，无杠杆，卖出款按结算日归还。每单使用 IBKR Pro Fixed 每股 0.005 美元，最低 1 美元、最高 1%。[SEC 卖出费](https://www.sec.gov/rules-regulations/fee-rate-advisories/2026-2)每百万 20.60 美元，CAT 双边每股 0.000003 美元。TAF 虽在 2026 年第四季度按券商页暂免，仍使用[常规费率](https://www.govinfo.gov/content/pkg/FR-2026-09-23/pdf/2026-19393.pdf)卖出每股 0.000195 美元、上限 9.79 美元。取静态成本快照，不声称每年都如此。
- ETF 每侧加半价差 0.5 bp 与滑点 0.5 bp，压力 1+2 bp。个股每侧加 2+2 bp，压力 4+6 bp。另报零成本、免佣、初始 1 万美元、历史结算、迟延及选择性漏单。A/C 额外迟延入场 4 分钟、出场 2 分钟，B 改为 5、60、300 秒（提前预定的尾盘退出遇到 300 秒则限制在 15:59）。按原路径事后剔除最盈利的 5% 活跃日及随机漏掉 5% 活跃日，反映逆向选择边界。成交价代理不能识别价格改善、拒单、条件码、队列及跨场所深度。
- 日收益包括空仓日，净值逐日复利。报告累计、每笔 bp、活跃日、年化（252 日）、日收盘最大回撤、夏普比率（零增量基准）、胜率和成本盈亏平衡。剔除最好五日和最佳年份，分标的、行业、年份和波动分组。波动分组用首半小时高低差除开盘价 1%（A），仅作描述。少于一年的数据不将年化当作预测。
- [Harvey、Liu、Zhu](https://www.nber.org/papers/w20592)指出因子搜索的多重检验问题。对 **34 项** 留出日净回报均值同时进行[Holm 家族校正](https://stat.ethz.ch/R-manual/R-devel/library/stats/html/p.adjust.html)。按 20 个交易日循环区块重采样 20,000 次，固定种子。零均值原假设单侧检验，另报双侧 95% 区间。短期、稀疏事件和非平稳性会削弱推断。再看 5 和 60 日区块敏感性，不用其选优。不能校正其他研究者的探索。
- **晋级标准**由研究者预设。仅 A、B 有资格。验证期净收益为正，留出至少 100 个活跃日，净年化 ≥ 3%，日收益年化夏普 ≥ 1，Holm 调整 p < 0.05，压力、延迟、去最好五日与去最好一年仍各自为正，无无法确认的退出。即使达标也只进入独立模拟审核，先核实可合法获得的实时双边报价、时钟、拒单与异常处理，绝不连接真实账户。不得为达标事后调参。

### 实现细则，首次计算收益前追加

A/C 定量已知价格为计划入场前两根分钟线的收盘价。B 按决策前最后有效样本。C 的 SPY 也需要 24 根有效分钟，过去五分钟股数上限不足一股则不参加排名。预算超支拒单，不按实际成交价重新算数量。监管费各项按单向上取整至美分。补充压力为只成交计划数量的一半（向下取整）以及同时加压摩擦和延迟。A 预定半小时判断需要的历史 σ 以正常时长交易日为格，缺失不跳过补位。

D 的最后一根常规连续交易条之后没有可靠退出参考。初检发现香港和加拿大等市场有尾条零量。若已有持仓但退出无效，单列事故数，基准暂以价格变化零记账并照扣费用，压力将这些交易按 −5% 计价再扣费用。另列无量但有合法 OHLC 时容许价格作参考的版本。任何缺退出价的结果都不据以主张可盈利。−5% 只是压力数值，无法构成损失上限。所有模块都有选择性漏掉活跃日的事后敏感性，保持原路径不再分配资金。

各项留出按日算术均值做推断，使用百分位区间和中心化区块均值检验，重采样 p 值用加一修正。若没有波动，将检验视为没有支持。登记的年化净收益只作尺度比较。名义盈亏平衡为平均每笔毛 bp，另计算资金加权的实际摩擦。所有样本均采用同一标准，不把诊断中的最佳结果升级成新的主检验。
