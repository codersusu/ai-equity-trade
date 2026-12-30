# 第一轮结果 ｜ 先验证数据和账户能否支持研究

**2026-12-30 · 美股为主，八市场同日截面与日本交易所核验。** [研究方案](RESEARCH.md) · [数据字典与许可](DATA.md) · [机器可读结果与原始文件指纹](evidence/round1.json)

本轮实际计算了数据质量、公开时间、交易单位约束、历史申报的有效价差和假设费用。**运行策略 0 个，收益参数组合 0 个，最终留出集评估 0 次。** 没有策略收益、夏普比率、回撤、排名或可交易候选。覆盖比例、可表达的仓位、名义价格跳空、费用比例都不代表策略收益。

| 研究决策 | 证据带来的改变 |
|---|---|
| 1,000 美元先做单只宽基 ETF 与现金 | 整股约束会系统性排除高价股。个股模型先按完整目标生成，再独立量化不可实施的部分 |
| 选股要单独验证 | 先查历史上市状态、公司行为和退出对价。缺一项都可能造成虚假超额 |
| 小额现金按经纪商实际计息 | 股息到账有延迟，短债报价也无法自动变成账户利息 |
| 美国以外先核查日本 | 先验证日历、整手和分红数据，再做跨市场检验。海外因子文件的日期不能直接用于下单 |

## 1. 账户规模在选股前就起作用

从三组基金向 SEC 提交的 [N-PORT](https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets) 原始 XML 读取两个季度末的普通股多头。SPY、VOO、VTI 是基金识别标签。Vanguard 的申报覆盖对应基金的多个份额类别。只对单位为股、以美元计、正数量和正市值的记录，用申报市值除以股数，得到当期每股估值。**没有生成买卖信号。**

假设 30 等份，整股，不准超配，不计手续费，现金缓冲为零。如果一股高于本金的 1/30，连最小目标仓位都建不起来。

| 申报组合与估值日 | 有效行数 | 1,000 美元账户超出预算 | 10,000 美元账户超出预算 | 100,000 美元账户超出预算 |
|---|---:|---:|---:|---:|
| [SPY 2019-09-30](https://www.sec.gov/Archives/edgar/data/884394/000175272419166260/0001752724-19-166260-index.html) | 505 | 430（85.15%） | 20（3.96%） | 1（0.20%） |
| [SPY 2019-12-31](https://www.sec.gov/Archives/edgar/data/884394/000175272420042737/0001752724-20-042737-index.html) | 505 | 442（87.52%） | 23（4.55%） | 1（0.20%） |
| [VOO 2019-09-30](https://www.sec.gov/Archives/edgar/data/36405/000175272419184504/0001752724-19-184504-index.html) | 511 | 435 | 21 | 2 |
| [VOO 2019-12-31](https://www.sec.gov/Archives/edgar/data/36405/000175272420043551/0001752724-20-043551-index.html) | 508 | 444 | 24 | 2 |
| [VTI 2019-09-30](https://www.sec.gov/Archives/edgar/data/36405/000175272419184953/0001752724-19-184953-index.html) | 3,623 | 1,364（37.65%） | 37（1.02%） | 3（0.08%） |
| [VTI 2019-12-31](https://www.sec.gov/Archives/edgar/data/36405/000175272420043566/0001752724-20-043566-index.html) | 3,572 | 1,449（40.57%） | 43（1.20%） | 3（0.08%） |

**即使能买，权重也会偏离。** 在 SPY 2019 年末样本中，目标金额按整股向下取整后，每条记录未用预算比例的中位数依次为 100%、11.07%（精确值 11.065%）、1.12%。计算式为 `1 − floor(预算 / 单价) × 单价 / 预算`。这是逐只股票的可达性诊断，不能解读为实际组合闲置比例。按价格过滤赢家、允许超配、减少持仓数量或改用碎股都会改变风险，必须分案记录。

**边界。** 两个历史截面、特定基金、等额且不超配。没有选择当时的赢家，也不能据此推断今天的股价分布。ETF 持仓估值没有提供次日成交价。三只基金对苹果公司两次报告日的隐含股价均与日线样本收盘价相差不到半美分。估值口径可能共享上游行情。

### 一只 ETF 也可能做不到半仓

从同一份 [SPY 日线样本](https://github.com/QuantConnect/Lean/tree/ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827/Data/equity/usa)取 2019–2020 年的 24 个月末，每次**独立**假设账户全为已结算现金。按当时已知收盘价乘 1.02、向下舍入到美分作为买价上限，预留示例固定佣金和每侧 5 bp，在 50% 或 100% 预算内求最多能买几股。用“股数 × 参考收盘价 / 总本金”衡量能表达的目标仓位。没有读取信号、转移持仓、按收盘价成交或计算收益。

| 本金（美元） | 目标 50% 的参考仓位，低 / 中位 / 高 | 对应股数 | 目标 100% 的参考仓位，低 / 中位 / 高 | 对应股数 |
|---:|---:|---:|---:|---:|
| 1,000 | 25.78% / 30.04% / 37.39% | 1 | 65.30% / 87.44% / 96.56% | 2–3 |
| 10,000 | 46.25% / 47.54% / 48.98% | 13–19 | 95.18% / 97.15% / 97.96% | 26–38 |
| 100,000 | 48.69% / 48.87% / 48.98% | 131–190 | 97.69% / 97.85% / 97.98% | 262–380 |

对 1,000 美元账户，50% 预算在 24 次都只能容纳一股，单股价格是主要约束。对 100,000 美元账户，2% 保护余量本身就压低了按参考价计的目标敞口，不能把全部差异归于整股。将来会同时报告理论配置和账户可达的配置。若两边的实际风险敞口偏离过大，不能把这部分收益差归为择时能力。

**跳空是另一个问题。** 按开盘所在年份，以原始日线开盘与前一个收盘比较。2019 年 252 次中，没有高于上述保护价或低于等于前收 98% 的开盘。2020 年 253 次中，分别有 13 次和 14 次。若只观察这 24 个月末之后的开盘（最后一次为 2021-01-04），只有 0 次和 1 次。两种取样都没有恰好触及保护价的情形。使用原始名义价格，包含除息影响。选择两个年份是为了比较日常和压力环境，样本太短，无法推断月度检查优于每日检查，更不能据此估计成交率。[复核计算](audit/affordability.py)将下单前数量计算与事后跳空计数分开。

### 日本本地市场能买几手

用 [东京证券交易所 2019 年 12 月九份股票行情表](https://www.jpx.co.jp/english/markets/statistics-equities/price/00-archives-07.html)和[市场总表](https://www.jpx.co.jp/english/markets/statistics-equities/monthly/b5b4pj0000039dz7-att/01_sokatu1912.pdf)交叉核对。共读取 3,711 个不同代码，排除 1 个优先股代码、2 个出资证券、4 个外股及 2 个当月已退市标的。剩余 **3,702** 家与六个板块各自公布的数量逐项相符。两项退市的日期和代码与[退市公告汇总](https://www.jpx.co.jp/english/listing/stocks/delisted/archives-07.html)一致。

排除 33 个 TOKYO PRO Market 标的，以及 32 个最后报价日早于 12 月 30 日的标的。剩余 3,637 个均核对为[每手 100 股](https://www.jpx.co.jp/english/equities/trading/domestic/03.html)。19 个当月存在两段报价的代码按后一段取月末价，每个只计一次。采用 12 月 23 日已发布的[美联储 H.10，12 月 20 日参考值](https://www.federalreserve.gov/releases/h10/20191223/)每美元 109.45 日元，用来统一表示资金量。整手名义价值中位数为 143,300 日元，约 1,309 美元。

| 预算 | 一手高于整个账户 | 一手高于 1/30 预算 | 假如可买一股，仍超出 1/30 |
|---|---:|---:|---:|
| 1,000 美元 | 2,231（61.34%） | 3,622（99.59%） | 448（12.32%） |
| 10,000 美元 | 33（0.91%） | 3,333（91.64%） | 5（0.14%） |
| 100,000 美元 | 0 | 448（12.32%） | 0 |

同一截面让最小交易单位从 100 股变成 1 股，只为隔离整手约束。没有假设券商提供同价格、同订单类型的零股服务。未计汇兑、税、手续费、冲击。月报在次月才发布，价格和币种转换仅作规模诊断。美日样本分别取自基金持仓与交易所报价，不能据此比较两地收益或流动性。

**对优先级的影响。** 日本适合检验行情日历、成本和市场差异。若直接照搬 30 只股票等权方案，10,000 美元本金中每个仓位只能在 304 个可买一手的代码中选择，存在强烈价格选择偏差。海外上市的宽基基金、美国上市的日本 ETF 和日股零股服务分别建模。

### 同一申报日比较八个市场

再用 [SEC 2019 年 7 月更新的基金名册](https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2019.csv)核对九个 iShares 组合的发行主体、系列和份额类别。估值日都是 2019-11-30，恰为周六。SEC 受理均在 2020-01-28 美东 16:45 至 16:53 之间，相隔 59 天。这里买得起与否针对**基金内股票**。不同基金的指数和抽样方式不同，尤其 EUSA 追踪等权指数，另有日本小盘基金。不能用基金份额价格解释本表。

2,375 条 EC 多头中，先排除 7 条与目标当地币种不同的持仓，再排除 94 条非明确 CORP 编码的记录。余下 2,274 条都是非受限、一级估值、股数与美元估值为正的股票记录。`valUSD` 已经折算，不重复乘汇率。保留注册地不同的 68 条，不能据此认定当地挂牌、税务身份或营收地域。下表均为 30 份等额预算，前三列逐列报告买不下一股的条数。最后一列把每个证券一律改成 100 股来检验敏感性，**没有假定各地都要求 100 股**。

| 2019-11-30 申报 | 入选行 | 1 千美元，1 股 | 1 万美元，1 股 | 10 万美元，1 股 | 1 万美元，100 股 |
|---|---:|---:|---:|---:|---:|
| [美国等权 EUSA](https://www.sec.gov/Archives/edgar/data/930667/000175272420015386/0001752724-20-015386-index.html) | 618 | 535 | 30 | 1 | 617 |
| [加拿大 EWC](https://www.sec.gov/Archives/edgar/data/930667/000175272420015279/0001752724-20-015279-index.html) | 86 | 45 | 3 | 0 | 84 |
| [英国 EWU](https://www.sec.gov/Archives/edgar/data/1100663/000175272420015336/0001752724-20-015336-index.html) | 93 | 21 | 0 | 0 | 76 |
| [德国 EWG](https://www.sec.gov/Archives/edgar/data/930667/000175272420015319/0001752724-20-015319-index.html) | 56 | 41 | 0 | 0 | 55 |
| [法国 EWQ](https://www.sec.gov/Archives/edgar/data/930667/000175272420015379/0001752724-20-015379-index.html) | 72 | 51 | 5 | 0 | 72 |
| [澳洲 EWA](https://www.sec.gov/Archives/edgar/data/930667/000175272420015309/0001752724-20-015309-index.html) | 62 | 9 | 0 | 0 | 53 |
| [香港 EWH](https://www.sec.gov/Archives/edgar/data/930667/000175272420015277/0001752724-20-015277-index.html) | 36 | 0 | 0 | 0 | 21 |
| [日本 EWJ](https://www.sec.gov/Archives/edgar/data/930667/000175272420015391/0001752724-20-015391-index.html) | 315 | 125 | 4 | 0 | 312 |
| [日本小盘 SCJ](https://www.sec.gov/Archives/edgar/data/930667/000175272420015401/0001752724-20-015401-index.html) | 936 | 167 | 0 | 0 | 914 |

- 小盘股的单股价格较低，也不一定解决整手问题。即使在 SCJ，1 万美元分 30 份时假设每笔 100 股，仍有 914 条超预算。基金编码不保证当地交易单位。上节 JPX 真实整手数更适合评估日本普通股。两次检验的日期、分母不同。
- 在加拿大，1 股和 100 股情景差距大。[TSX 零股](https://www.tsx.com/en/trading/toronto-stock-exchange/order-types-and-features)与普通限价簿的成交机制不同。香港每手股数必须逐只查，1 股情景全通过不能推出实际可执行。
- [ASX 程序定义](https://www.asx.com.au/content/dam/asx/rules-guidance-notes-waivers/asx-operating-rules/rules/asx_or_procedures.pdf)的普通权益 Marketable Parcel 门槛为 500 澳元。按 [2019 年 11 月 25 日已发布 H.10](https://www.federalreserve.gov/releases/h10/20191125/)所载 11 月 22 日参考汇率，约合 339.20 美元，高于 1 万分 30 份的 333.33 美元。若渠道要求首次买入达到该门槛，EWA 一股情景零超额也不够。是否适用于具体账户、新仓、加仓及经纪商需另证。

**成本量级。** 同一笔 333.33 美元等值订单，只用[核查时的 IBKR Fixed 最低收费栏](https://www.interactivebrokers.com/en/pricing/commissions-stocks.php)，有路由差异时取智能路由，配合上面的历史汇率示例，折算相当于美股 1 美元 30.00 bp、加拿大 1 加元 22.57 bp、日本 80 日元 22.09 bp、德国或法国 3 欧元 99.26 bp、英国 3 英镑 115.46 bp、香港 18 港元 69.02 bp、澳洲 6 澳元 122.11 bp。把名义订单金额固定是为了看费率尺度。它没有扣历史费用、计算按股或按金额费用、上限、汇兑、税和最低委托资格，也不代表报价或可成交订单。见 [复验代码](audit/international.py)。美国开盘与其他市场的委托类型和最终成交成本需分开核算。

## 2. 免费持仓记录可以校验历史，不能直接当成当日股票池

| 组合 | 9 月底持仓的 SEC 接收日 | 相隔日历天 | 12 月底持仓的接收日 | 相隔日历天 |
|---|---|---:|---|---:|
| SPY | 2019-11-18 | 49 | 2020-02-28 | 59 |
| Vanguard 500 | 2019-11-27 | 58 | 2020-02-28 | 59 |
| Vanguard Total Stock Market | 2019-11-29 | 60 | 2020-02-28 | 59 |

三者 9 月底都披露持有 Celgene。按[收购方公告](https://news.bms.com/news/details/2019/Bristol-Myers-Squibb-Completes-Acquisition-of-Celgene-Creating-a-Leading-Biopharma-Company/default.aspx)，它在 **11 月 20 日收盘后停止交易**。后两份申报接收时距最后交易日已分别过去 7 天、9 天。若只知道申报时点，不能早于此时使用。若另有当年发布的网站持仓快照，需单独证明公开时间。

- SPY 两期都有 505 条普通股多头，按 ISIN 比对，前一期独有 11 个、后一期也独有 11 个。标识变化也可能来自公司行为，不能直接推成指数调仓次数。
- 两期 SPY 的全零 CUSIP 分别有 28、31 行，VTI 分别有 20、19 行没有可用 ISIN。这六份申报的普通股多头行均无 ticker 元素。不能用空标识关联，也不能把同一发行人的不同股类合并计价。
- 两期 VOO 对应组合都包含 SPY 的 505 个 ISIN，另有 6 个、4 个，额外权重合计仅约 5.25、4.95 bp。按两边都有正美元股价筛选，分别有 505、504 对可比，同日估值差达到半美分的均为 0。**微小权重差在等权重构时会被放大。**

### 13F 每股估值能否用来复核历史价格

用 [State Street Corp](https://www.sec.gov/Archives/edgar/data/93751/000009375120000012/0000093751-20-000012-index.html)、[BlackRock](https://www.sec.gov/Archives/edgar/data/1364742/000108636420000006/0001086364-20-000006-index.html)、[JPMorgan Chase](https://www.sec.gov/Archives/edgar/data/19617/000001961720000205/0000019617-20-000205-index.html) 三份 2019 年末 13F-HR 原件，核对当日基金持仓和日线。分别在次年 2 月 6、13、11 日由 SEC 受理。合计 67,950 行，逐份核对封面、明细行数及申报总值。保留股数为正、按股计量且无 Put/Call 标记的行，保留舍入后为零的金额。按同期股类标识聚合，基金端排除空值、占位、非唯一标识和无有效估价的行。匹配用于同日检查，不能将两端的标识当作长久不变。

按 [SEC 关于新旧表单的说明](https://www.sec.gov/rules-regulations/staff-guidance/division-investment-management-frequently-asked-questions/frequently-asked-questions-about-form-13f)，旧申报金额以千美元计。若合计股数为 `Q`，有 `n` 行、原表合计金额为 `V`，以同期 N-PORT 推算价格 `p` 为对照，计算 `max(0, |1,000V − pQ| − 500n) / Q`。即使各行舍入方向一致，也先给足每行 500 美元容差。这里只检验“13F 金额取整能否单独解释差别”。没有假定任何一方是精确成交价。

| 2019-12-31 对照 | 13F 中 SPY 本身的隐含单价（美元） | SPY 持仓中差额仍超 1 美分 / 可匹配数 | SPY 持仓取整半径超过 1 美分 / 可匹配数 | VTI 持仓中差额仍超 1 美分 / 可匹配数 |
|---|---:|---:|---:|---:|
| State Street Corp | 323.238715 | 96 / 474 | 0 / 474 | 384 / 2,995 |
| BlackRock | 321.859875 | 0 / 474 | 1 / 474 | 7 / 3,422 |
| JPMorgan Chase | 321.860001 | 1 / 474 | 99 / 474 | 1 / 3,009 |

- 表中第 2 列核验 ETF 单位，第 3、4 列核验 ETF 内的股票。第 4 列分母为全部匹配项，半径是 `500n/Q`。精度不足会降低发现问题的能力，不能按冲突率给机构排名。价格保留六位便于查算，不代表有六位交易精度。
- 日线样本中 SPY 收盘为 321.86 美元，前一家申报无法仅靠舍入对上，后两家聚合后都在范围内。但 JPMorgan 的 9 行中仍有 1 行单独核算时超出取整范围。三家 AAPL 及后两家 QQQ 的汇总估值与样本收盘也能在误差内核对。
- State Street 与 SPY 组合比对时，96 项差异全部向上，其中 15 项扣完舍入容差后仍超过对照估价的 1%。查[当前申报索引](https://data.sec.gov/submissions/CIK0000093751.json)、[历史段 1](https://data.sec.gov/submissions/CIK0000093751-submissions-001.json)和[历史段 2](https://data.sec.gov/submissions/CIK0000093751-submissions-002.json)，截至索引可见的 2026-12-18，按表单与报告期未检出该季 13F-HR/A。无法确认是估值、股数、申报口径还是其他原因。**保留冲突，不平均，不改价。** 三家机构可能共享上游行情，不构成三个独立交易所价格源。结果仅限单一历史截面。

[复验代码](audit/valuation.py)仅输出汇总及三个预先关注标的的核查结果，不发布原始持仓行和代码表。

### 同一个股票代码可以连续 64 天，却跨越两家发行人

[SEC 按证券的季度数据](https://www.sec.gov/data-research/sec-markets-data/marketstructuredata-security)可以用来找历史异常。[方法](https://www.sec.gov/marketstructure/mar_methodology.html)采用 CRSP 分类，名册按月更新，有约 3–4 周滞后，订单样本从 9:35 开始。文件只有部分分组排名和交易统计，缺永久证券 ID 和开盘成交价。以 [2019 年第四季度](https://www.sec.gov/files/node/add/data_distribution/individual_security_2019_q4.zip)和纽约交易日历对照，64 个交易日完整。以下统计单位是**代码**。

| 原表类型 | 代码数 | 首日 / 末日 | 首日有、末日无 | 末日有、首日无 | 每个交易日都出现 | 两端都无 |
|---|---:|---:|---:|---:|---:|---:|
| Stock | 3,706 | 3,634 / 3,616 | 89 | 71 | 3,544 | 1 |
| ETF | 2,196 | 2,132 / 2,154 | 42 | 64 | 2,090 | 0 |

- 369,433 行里有 6 个“日期、类别、代码”重复键。每对只有市值、换手和价格排名三栏一份为空、另一份有值，交易字段相同。覆盖统计按键计一次，不能把交易量加总两次。去重后 232,333 个股票代码日中，3,747 个在两种统计口径下的交易笔数都是零。这不能证明全天停牌。89 个消失代码也不能当成 89 只退市股。
- **2019-11-20 的 GCI 就是其中一对。** [联合公告](https://www.sec.gov/Archives/edgar/data/1579684/000114036119020986/nc10003799x30_ex99-1.htm)与[旧公司 8-K](https://www.sec.gov/Archives/edgar/data/1635718/000119312519295996/d722337d8k.htm)显示，原 NEWM 的发行人（CIK 1579684）改用被收购方的代码 GCI。[原 GCI 股份](https://www.sec.gov/Archives/edgar/data/1635718/000087666119001159/primary_doc.xml)属于另一主体（CIK 1635718）。原股东每股得 6.25 美元现金和 0.5427 股收购方股票，零碎股另折现金。NEWM 记录止于 11 月 19 日，GCI 在全部 64 天出现。按代码不变延续一股，现金、股数和动量历史全会错。不能因这对重复行就推断数据处理商的成因。
- 同期 [EDGAR 主索引](https://www.sec.gov/Archives/edgar/full-index/2019/QTR4/master.zip)里 `25-NSE` 有 444 行，对应 222 份独立申报，各有交易所和发行主体两行，涉及 189 个发行主体。另有 1 份修订件。区分 NYSE 98、Nasdaq 81、NYSE American 7、NYSE Arca 36 份。不能只用申报编号前十位猜交易所，[NYSE American](https://www.sec.gov/Archives/edgar/data/1143313/000087666119001026/primary_doc.xml)和 [Arca](https://www.sec.gov/Archives/edgar/data/1143362/000087666119001171/primary_doc.xml) 各有一个反例。后者还是 ETF。另有发行人 `25` 申报 41 份，涉及 36 个主体，其中 6 个也出现在 `25-NSE` 的发行人集合中。[Form 25](https://www.sec.gov/files/form25.pdf)针对特定证券类别，[规则](https://www.law.cornell.edu/cfr/text/17/240.12d2-2)也涵盖到期和撤销挂牌。两类表单都不能直接按主体或行数计普通股退市。

**数据取舍。** 以上免费文件适合从外部抽查商业名册漏项。先按证券身份、历史股类和有效时间核实，再按当时已知的事件条款转移持仓。对日期范围、重复键及交易所与发行人角色的检查见 [identity.py](audit/identity.py)。季度文件完成后才可见，不能直接生成当季历史信号。

### 四种退出路径

| 案例与原始文件 | 证据和应有的持仓处理 |
|---|---|
| [LinkedIn 8-K](https://www.sec.gov/Archives/edgar/data/1271024/000110465916161289/a16-22816_18k.htm) · [Form 25](https://www.sec.gov/Archives/edgar/data/1271024/000087666116001454/primary_doc.xml) | 符合条件的每股换取 196 美元现金权利。交易停止后应收对价与可用现金分开记录 |
| [Celgene 8-K](https://www.sec.gov/Archives/edgar/data/816284/000110465919065939/tm1923405d1_8k.htm) · [Form 25](https://www.sec.gov/Archives/edgar/data/816284/000135445719000613/primary_doc.xml) | 每股换 50 美元现金、1 股 BMY 和 1 个可交易 CVR。9 美元为有条件支付金额，不能立即记入现金 |
| [原 J.C. Penney 的 Old Copper 8-K](https://www.sec.gov/Archives/edgar/data/1166126/000119312521023867/d123081d8k.htm) | 旧权益无偿注销，持仓在证据确认后按零价值处理，不能先知先觉在最后一天离场 |
| [Hertz 8-K](https://www.sec.gov/Archives/edgar/data/1657853/000110465921089858/tm2121430d1_8k.htm) | 注销旧股同时向旧股东分配部分新股，并涉及认股权证。不能把所有重整机械记为归零，具体应得数量和到账仍需逐笔核对 |

这是手工阅读加程序核对关键条款。未实现完整公司行为引擎。Form 25 签署日期不等于持有人获得对价的日期。未核实的退出须单列冻结头寸、回收情景及敏感性，禁止按最后一根日线自动卖出。

**进一步追踪 Celgene。** 同一 CIK 在 2019-11-20 的交易所文件指普通股，在 [12 月 2 日的另一份 Form 25](https://www.sec.gov/Archives/edgar/data/816284/000114036119021751/form25.htm)指纳斯达克挂牌的既有附条件权利。11 月 [8-K](https://www.sec.gov/Archives/edgar/data/816284/000110465919065939/tm1923405d1_8k.htm)区分了原有的 Abraxane 权利（CELGZ，2010 年协议）和新发的并购权利（BMYRT，2019 年协议）。[BMY 2021 年 1 月 4 日的公告](https://www.sec.gov/Archives/edgar/data/14272/000114036121000023/brhc10018575_8k.htm)确认后一协议因未满足里程碑，已于 1 月 1 日自动终止，按该协议不再享有付款资格。不能因后来知道结局而把 2019 年可交易权利预先按零入账。处置收入、合同付款以及其他可能的法律索赔需要单独处理。

## 3. 财报日和可用日相差多远

把 [2019 年第一季度 EDGAR 主索引](https://www.sec.gov/Archives/edgar/full-index/2019/QTR1/master.zip) 与 [SEC 财务报表季包](https://www.sec.gov/files/dera/data/financial-statement-data-sets/2019q1.zip) 的 `sub.txt` 对照。前者有 297,106 条各类索引行，后者有 5,708 条申报。先按表单和 accession number 去重，再校验 CIK 与 filing date。

| 表单 | 主索引行 | 独立申报 | 季包匹配 | 匹配比例 | 季包接收时钟 ≥16 时 | 接收日与 filed 不同 | 报告期末至 filed 中位 / P90 天 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 10-K | 4,870 | 4,621 | 3,883 | 84.03% | 2,484 | 448 | 60 / 86 |
| 10-Q | 1,269 | 1,263 | 1,204 | 95.33% | 665 | 93 | 42 / 91 |
| 10-K/A | 154 | 151 | 48 | 31.79% | 35 | 8 | 80.5 / 562 |
| 10-Q/A | 95 | 95 | 62 | 65.26% | 36 | 13 | 159 / 874 |

192 份 10-K 涉及多个申报主体。表内每一类在季包中都没有主索引外的独立申报。分母包含不同类型的申报人，季包只含符合提取范围的表单，且 SEC 于 [2024 年重新处理](https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets)。**84.03% 不能当作上市普通股财务覆盖率。** P90 取升序最近秩。16 时只作时钟统计，未推导精确可交易时间。

全部 5,708 条的接收时间都落在整分钟。[苹果](https://www.sec.gov/Archives/edgar/data/320193/000032019319000010/0000320193-19-000010-index.html)与[微软](https://www.sec.gov/Archives/edgar/data/789019/000156459019001392/0001564590-19-001392-index.html)的两份 10-Q 索引页分别记录美东时间 16:31:37、16:09:56，季包分别为 16:32:00、16:10:00。不可据此假设所有文件都能精确到秒，更不能直接代替新闻发布时间。

### 相同财年出现不同历史版本

[微软 FY2016 净利润，US GAAP NetIncomeLoss](https://data.sec.gov/api/xbrl/companyconcept/CIK0000789019/us-gaap/NetIncomeLoss.json)，统一期间 2015-07-01 至 2016-06-30。

| 来源 | EDGAR 接收时间（美东） | 比较栏或当期金额 |
|---|---|---:|
| [FY2016 10-K](https://www.sec.gov/Archives/edgar/data/789019/000119312516662209/0001193125-16-662209-index.html) | 2016-07-28 16:12:18 | 167.98 亿美元 |
| [FY2017 10-K](https://www.sec.gov/Archives/edgar/data/789019/000156459017014900/0001564590-17-014900-index.html) | 2017-08-02 16:15:01 | 167.98 亿美元 |
| [FY2018 10-K](https://www.sec.gov/Archives/edgar/data/789019/000156459018019062/0001564590-18-019062-index.html) | 2018-08-03 11:03:33 | 205.39 亿美元 |

[微软 2018 年报，附注 1](https://www.microsoft.com/investor/reports/ar18/index.html)解释了新收入确认与租赁准则及追溯列报。直接按 fiscal period 取最后值会把后来的信息带回 2016 年。上表只取三份年报中不带额外维度的汇总值。

### 追查原始附件后，事件日期提前了多少

[代码](audit/disclosures.py)按 CIK、期间、币种、精度与 XBRL 维度复核[2016](https://www.sec.gov/Archives/edgar/data/789019/000119312516662209/msft-20160630.xml)、[2017](https://www.sec.gov/Archives/edgar/data/789019/000156459017014900/msft-20170630.xml)、[2018](https://www.sec.gov/Archives/edgar/data/789019/000156459018019062/msft-20180630.xml) 三个原件。相同期间、同一 `NetIncomeLoss` 分别找到 **2、5、4 条**，每份只有一条不带额外维度。其余包含留存收益列、预计准则影响、以前列报及调整项。只按标签和期间取最后一行可能取到调整额。

| 受理时间（美东） | 文档与可核实内容 | 对实验的约束 |
|---|---|---|
| [2016-07-19 16:06:56](https://www.sec.gov/Archives/edgar/data/789019/000119312516651176/0001193125-16-651176-index.html) | [8-K 业绩附件](https://www.sec.gov/Archives/edgar/data/789019/000119312516651176/d232602dex991.htm)已列全年 GAAP 净利润 167.98 亿美元 | 比 10-K 的受理早 9 个日历日。不能把年报日直接当业绩首发日 |
| 2017-08-02 16:15:01 | [10-K 准则转换表](https://www.sec.gov/Archives/edgar/data/789019/000156459017014900/msft-10k_20170630.htm)列出原报 167.98，加收入准则影响 37.41，加租赁影响 0，调整后 205.39 亿。XBRL 的 `ScenarioPlanMember` 同时包含这个预期数 | 同份文件的原报值仍为 167.98，必须给会计口径单独编码 |
| [2017-08-03 16:04:04](https://www.sec.gov/Archives/edgar/data/789019/000119312517247395/0001193125-17-247395-index.html) | [8-K 正文](https://www.sec.gov/Archives/edgar/data/789019/000119312517247395/d410488d8k.htm)与[未审计重列附件](https://www.sec.gov/Archives/edgar/data/789019/000119312517247395/d410488dex991.htm)列出新旧值，差额 37.41 亿 | 比下一份年报无额外维度的 205.39 亿提前 365 个日历日 |
| 2018-08-03 11:03:33 | 年报汇总值变成 205.39 亿，维度里另存原报值 167.98 亿 | 可以更新此后的同比口径。不得重写 2016 年可见信息 |

本例展示**两种相反错误**。用最新版覆盖历史会过早知道新数，只看年报汇总又会过晚识别已披露的信息。受理时间只证明文档的先后，没有证明全市场最早公开时刻，也没有证明个人何时收到数据。历史样本不产生交易。合成时钟测试覆盖收盘后、跨周末夏令时、延迟接收、缺失时钟、乱序到达、不同口径、未来修订与冲突。

## 4. 价格、现金与数据版本

| 核验 | 结果 | 不能由此推出 |
|---|---|---|
| [NYSE 2019 日历](https://ir.theice.com/press/news-details/2018/NYSE-Group-Announces-2019-2020-and-2021-Holiday-and-Early-Closings-Calendar/default.aspx) × [LEAN 日线样本](https://github.com/QuantConnect/Lean/tree/ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827/Data/equity/usa) × [SPY NAV](https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy) | SPY、QQQ、AAPL 各 252 条日线，日期均一致，OHLC 顺序和正成交量检查通过。NAV 有相同的 252 个日期 | NAV 能成交，或大单能拿到开盘价 |
| [SPY 分红](https://www.ssga.com/us/en/intermediary/resources/documents/etf-dividend-distributions) × LEAN 因子 | 四个除息日全部吻合，由前一日价格与因子比值反推的每股金额最大绝对差 0.00002504 美元。除息至付款为 46、40、41、42 个日历日 | 除息日能使用现金，或所有 ETF 分红均已核实 |
| [苹果拆股](https://investor.apple.com/dividend-history/default.aspx)与 QQQ 映射 | 2020-08-31 首个拆股后交易日，4 比 1 与因子一致。QQQ 在 2003、2007、2012 年 6 月的样本代码依次为 QQQ、QQQQ、QQQ | 当前股票代码可作历史主键 |
| [财政部 13 周票据贴现率](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2019/all?type=daily_treasury_bill_rates&field_tdr_date_value=2019&page&_format=csv) × [FRED DTB3](https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3&cosd=2019-01-01&coed=2019-12-31) | 2019 年 250 个共有报价日逐项相同。10 月 14 日和 11 月 11 日美股交易，票据缺报价 | 两个独立原始定价源，或能按贴现率直接累计现金收益 |
| [日本内阁府假期](https://www8.cao.go.jp/chosei/shukujitsu/syukujitsu.csv) × [French 日本日动量文件](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Japan_Mom_Factor_Daily_CSV.zip) × [JPX 退市表](https://www.jpx.co.jp/english/listing/stocks/delisted/index.html) | 2019 年因子文件 261 个日期，包含 17 个工作日法定假日。[东证市场总表](https://www.jpx.co.jp/english/markets/statistics-equities/monthly/b5b4pj0000039dz7-att/01_sokatu1912.pdf)列明全年实际交易 241 天。JPX 当年 42 条退市记录对应 42 个不同代码 | 因子行日就是交易日，或退市表包含回收金额 |

**同一段历史也会变化。** 读取 [French 历史档案](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_factors_archive.html)，固定 2000-01 至 2019-12 的 240 个月。每格为公布值不同的月数及最大绝对修订幅度。1 bp 为 0.01 个百分点。

| 7 月数据版本 | Mkt−RF | SMB | HML | RF |
|---|---:|---:|---:|---:|
| 2020 对 2021 | 10 / 1 bp | 230 / 109 bp | 237 / 226 bp | 0 / 0 bp |
| 2024 对 2025 | 159 / 12 bp | 223 / 68 bp | 234 / 81 bp | 4 / 1 bp |

[数据说明](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html)指出 2025 年开始从 FIZ 转到 CIZ，月度分红再投资口径等有变化。第一组在转换前也有修订。不能把第二组所有差异归因于单一原因。回归和归因必须锁定同一版本，若用作预测变量还要证明当时可获得。

### 复核长窗口后，单年通过的检查暴露了什么

对[固定版本的 LEAN 示例日线](https://github.com/QuantConnect/Lean/tree/ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827/Data/equity/usa)只查日期、OHLCV 合法性、参考价、代码映射和事件，截止 2021-03-31。对照 [XNYS 日历样本](https://raw.githubusercontent.com/gerrymanoim/exchange_calendars/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources/xnys.csv)、[SPY 分派](https://www.ssga.com/library-content/products/fund-data/etfs/us/spdr-etf-historical-distributions.xlsx)、[基金净值](https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-spy.xlsx)、[招募文件](https://www.sec.gov/Archives/edgar/data/884394/000095013606000518/file001.htm)与[苹果公司行动](https://investor.apple.com/dividend-history/default.aspx)。未执行策略。

| 检查 | 结果 | 处置 |
|---|---|---|
| 长期日线 | 1998-01-02 至 2021-03-31，SPY 和 AAPL 各 5,849 日与日历一致。QQQ 从 1999-03-10 起应有 5,552 日，实际 3,964 日 | QQQ 缺 1,588 日，全部落在 2004-12-01 至 2011-03-22 的旧代码 QQQQ 区间，24 个事件缺因子参考日行情。另查曾用代码同路径文件未取得。不能补零或跨缺口持有。该结论只针对示例文件 |
| SPY 分派金额 | 94 个除息日全部吻合。按当时每股单位，反推金额与发行人记录的绝对差达到 0.0001 美元、0.001 美元、0.005 美元的分别有 66、22、12 次，最大 0.00992316 美元，发生在 2015-06-19 | 对照每次原始分派，不能把 2019 单年精度外推。差异来源仍需区分舍入和输入版本，未估算对收益的影响 |
| SPY 付款日 | **2006-06-16** 被同时列为除息和付款日，登记日却是 06-20。[当时 485BPOS](https://www.sec.gov/Archives/edgar/data/884394/000095013606000518/file001.htm)写明常规付款为除息次月最后一个营业日 | 这行隔离，实际可动用时间为空。按规则推算的 07-31 不能冒充已核实到账。其余 93 行顺序正常，除息至付款中位 42 天、范围 17–47 天，尚未逐笔独立核实 |
| 真正的特殊分红 | 2004-11-15 除息、11-17 登记、12-02 支付，只有 17 天。[同一文件](https://www.sec.gov/Archives/edgar/data/884394/000095013606000518/file001.htm)明确涉及微软特别股息 | 这一笔本身有原始佐证。不能用“统一延迟 42 天”清洗付款异常 |
| SPY 净值日 | 窗口内 NAV 表自 2003-12-01 有记录，共 4,366 个日期。覆盖其后的交易日，多出 2012-10-29、10-30 和 2014-04-18 三天 | 前两日有 Nasdaq 飓风闭市通知（[周一](https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2012-44)、[周二](https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2012-45)）。净值条目不能创建成交日 |
| 苹果公司分派 | 4 次拆股比例与日期核对，35 次现金分红按 0–7 天登记窗口唯一匹配，最大每股金额差 0.00006136 美元 | 错用“登记日前倒推固定交易日数”会有 4 次偏差，都在 11 月。逐笔用真实除息日，交易日历不能代替交收日历 |

最后一项的简单倒推在 [2017-09-05](https://www.sec.gov/newsroom/press-releases/2017-68-0) 前取 2 个交易日，此后取 1 个。2012、2013、2018 和 2019 年 11 月的观测分别为 3、3、2、2 个交易日。这里只验证倒推会失误，尚未逐日重建所有交收日。

### 交易日、利率报价日和结算标签不能互换

用 [XNYS 日历](https://raw.githubusercontent.com/gerrymanoim/exchange_calendars/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources/xnys.csv)、[美国财政部](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_bill_rates&field_tdr_date_value=2019)和 [SEC 交割失败文件](https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data)独立检查。22 个压缩包共 1,280,937 行、266 个不同的结算日期。对账只看不同日期的集合。逐文件可复算的数字和定义见[代码](audit/settlement.py)与[口径](DATA.md)。

| 比较区间 | 样本 | 差异 |
|---|---|---|
| 2012-01-01 至 2021-03-31 | 2,326 个股票交易日，2,312 个 13 周短票报价日 | 17 日只有股票交易，3 日只有短票报价 |
| 上述期间抽取 19 个半月窗口 | 968,857 条 SEC 交割记录，189 个股票交易日，183 个短票报价日，183 个不同的结算日期 | 9 个交易日没有结算标签。3 个结算日期没有股票交易，分别为 [2012-10-29、30](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201210b.zip) 与 [2018-12-05](https://www.sec.gov/files/data/fails-deliver-data/cnsfails201812a.zip) |
| 相同窗口的两组 183 日 | 共同 181 日 | [2012-04-06](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201204a.zip) 和 [2015-04-03](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201504a.zip) 有报价无结算标签，2012-10-30 和 2018-12-05 相反 |

对苹果 35 次现金分红，数一数从因子推断除息日的**次日**到登记日（含）的日期个数。用股票交易日计数相对简化规则有 4 次偏差，换成短票报价日则为 0 次。进一步查了 2012–2020 每年 11 月上半月的 9 个 SEC 文件。四个异常登记日 [2012-11-12](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201211a.zip)、[2013-11-11](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201311a.zip)、[2018-11-12](https://www.sec.gov/files/data/fails-deliver-data/cnsfails201811a.zip)、[2019-11-11](https://www.sec.gov/files/data/fails-deliver-data/cnsfails201911a.zip) 都有股票交易，均无短票报价和结算标签。其余五次 11 月登记日三者都有。

这支持“跨市场日历错位可能解释四个异常”的判断。样本按问题选择，没有估计普遍发生率。**缺少交割失败记录不能证明当天不交收，出现记录也不代表投资者收到现金。** 即使在 35 个事件上恰好相符，短票报价日仍会在上述四个反例中与结算标签不同，不能替代交收日历。

### 交易代码与申报日期发生冲突时

- [2004 年招募书](https://www.sec.gov/Archives/edgar/data/1067839/000120677404000023/d13831.txt)的 Market Symbol 为 QQQ。[2005 年招募书](https://www.sec.gov/Archives/edgar/data/1067839/000120677405000077/d16120_s-6.txt)为 QQQQ，两者证券标识一致。后者在净值比较表下注明 2004 年 11 月底以前采用 Amex 美东 16:15 的价格，从 12 月 1 日起当月采用 Nasdaq 16:00 的价格。该注释针对这张表，不把所有早年 ETF 收盘都设为 16:15。
- [2011 年 1 月招募书](https://www.sec.gov/Archives/edgar/data/1067839/000110465911003685/a10-18718_1485bpos.htm)为 QQQQ。[补充文件](https://www.sec.gov/Archives/edgar/data/1067839/000110465911015699/a11-3083_6497.htm)于[3 月 22 日 11:07:50 美东受理](https://www.sec.gov/Archives/edgar/data/1067839/000110465911015699/0001104659-11-015699-index.html)，说明改为 QQQ。[2012 年 1 月 30 日版本](https://www.sec.gov/Archives/edgar/data/1067839/000110465912005092/a11-30095_1485bpos.htm)的 Market Symbol 仍写 QQQQ，[2013 年版本](https://www.sec.gov/Archives/edgar/data/1067839/000110465913006545/a12-28280_1485bpos.htm)写 QQQ。后三份年度版本的证券标识一致，与 2004 年的不同。不凭一份最新文件覆盖所有历史。
- 联查 [2004 年第四季度](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsp_sec_fails_2004q4.zip)、2011 年 3 月[前半](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201103a.zip)与[后半](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201103b.zip)、[2012 年 1 月下半](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201201b.zip)与[2 月上半](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201202a.zip)的 SEC 历史文件。相应证券标识在各自期间匹配。共 99 个含目标证券的日期，其中 [LEAN 代码表](https://raw.githubusercontent.com/QuantConnect/Lean/ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827/Data/equity/usa/map_files/qqq.csv)按结算标签日对应有 2 次差异，分别在 2004-12-01 与 2011-03-23。改用前一个股票交易日对应时差异为 0。2012 年所查的 17 条都是 QQQ。
- SEC 说明价格栏在可得时是前一日收盘价。其中能与样例前一交易日价格比较的仅有 23 条，均相等。标签对齐结果与该定义相容，仍未独立证明第一笔新代码交易的时刻。**这些记录不能填补缺失的 1,588 根日线，更不能用作开盘价。**

### 跨市场信号究竟赶得上哪一次开盘

读取固定版本 [exchange_calendars 测试日历](https://github.com/gerrymanoim/exchange_calendars/tree/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources)。纽约 2019 年 252 个日历标签、三次美东 13 时提前收市与公告核对，东京的 241 日与交易所年统计相符。多伦多、巴黎的测试文件在 2019-10-04、09-27 截止。统一取 **2019 年 1–8 月**，保留 9 月查找下一次开盘。数据是开源项目的历史测试样例，海外六个其他市场尚未逐日用交易所原件验证。

对这 168 个纽约收盘时刻，分别找其后当地第一次常规开盘。假定[美国日线供应商](https://www.sharadar.com/docs/stocks)公布的两个更新时点适用，并要求至少留出 30 分钟处理订单。用时区换算后真实的时间先后，不按日线标签拼表。17:30、23:30 都是美东时间。计算未加入网络延迟，更新未必每次准点，且当前公布的安排不能证明 2019 年实际交付时间。

| 市场 | 当地开市日 | 仅当地开 / 仅纽约开 | 对应不同开盘数 | 17:30 后最少剩余分钟 | 若等到 23:30 会错过几次 |
|---|---:|---:|---:|---:|---:|
| 纽约 | 168 | 0 / 0 | 168 | 960 | 0 |
| 多伦多 | 168 | 3 / 3 | 165 | 960 | 0 |
| 伦敦 | 168 | 3 / 3 | 165 | 570 | 0 |
| 巴黎 | 170 | 4 / 2 | 166 | 570 | 0 |
| 德国 Xetra | 169 | 4 / 3 | 165 | 570 | 0 |
| 东京 | 160 | 5 / 13 | 156 | 90 | 128 |
| 香港 | 163 | 4 / 9 | 159 | 180 | 127 |
| 悉尼 | 168 | 4 / 4 | 164 | 30 | 132 |

每个美国收盘算一次观察，长假可把多次观察集中到同一海外开盘。实际指令应合并、重新评估有效性并去重。以第一批更新为准，30 分钟余量在这段日历全部满足。若要求 60 分钟，悉尼有 36 次不满足。**后果**是等修订版的全球模型与只用第一版的模型必须分开测试。拿不到当时的首版快照，默认顺延。

## 5. 成交质量与换仓成本

### 订单规模和报告制度会改变成本口径

**旧版**　从 [NYSE Arca 重列档案](https://www.nyse.com/trade/reports/rule-605/archive)核查 2019 年 12 月和 2020 年 3 月两个示例月。按[字段说明](https://www.sec.gov/files/rules/other/34-44177.htm)，限定 PARCAX 接收的市价单（11）、单笔 100–499 股（21）。逐行对账申报、撤单、本地及转出成交、各耗时和价格改善类别的股数。对两个文件中都不少于 30 单且有成交的同名代码作比较，大多数代码第二个月的有效价差更宽。样本量门槛只用于说明，未经永久 ID 映射，无法排除标的、路由和订单构成的影响。不能直接外推为固定的危机倍数。

[当时的定义](https://www.govinfo.gov/content/pkg/CFR-2019-title17-vol4/pdf/CFR-2019-title17-vol4-sec242-600.pdf)基于到单时的全国最优买卖中间价，带方向的成交偏差乘二后按股数加权。第 18 栏是美元/股的完整有效价差，第 17 栏是已实现价差。估算单边偏差应将前者除以二，不能与同口径的完整价差重复扣费。

**新版**　[2026 年 8 月起的合规要求](https://www.sec.gov/rules/2022/12/disclosure-order-execution-information)与[字段代码表](https://www.sec.gov/files/rules/sro/nms/2025/34-103939-appendix.pdf)引入按美元名义金额及不足一股、零股和足手分类。核对 [Arca 8–11 月](https://www.nyse.com/trade/reports/rule-605)四组 CSV 与 PDF 的最小三个金额档，按标普 500 标记拆分，24 格平均有效价差百分比均一致。汇总的非成分标的组包含大量低单价证券，不能把组间差异全部解释为市值效应。8 月文件存在过更正，须固定版本。

另验 11 月明细中 SPY、QQQ、AAPL 的 `MXXNN / ODD / 250` 档，即 250 至不足 1,000 美元的零股市价单。美国 odd lot 指小于标准整手，包含按整数股下单的情形，区别于不足一股。金额档均值无法转移到其他股票、其他路由或全年。[新规](https://www.sec.gov/files/rules/final/2024/34-99679.pdf)仍排除指定开盘价或收盘价成交的订单。上述核查没有使用任何策略收益，也不据此调整下表的 5 bp 假设。

[来源与指纹](evidence/execution_sources.json) · [本地核验程序](audit/spreads.py) · [使用条款](https://www.ice.com/terms-of-use)。单独核验 11 份文件，限本地有权使用的副本。公开仓库不提供原表、逐证券数值副本或交易所站点自动抓取功能。

### 交易频率的费用敏感性

这是 **9 个静态费用情景**，便于比较资金量和交易次数。假定股价固定 40 美元，十个仓位各占期初资本 8%，留 20% 现金，每次换掉两个仓位，共两卖两买。每笔整股按[美国 IBKR Pro Fixed 公开示例费表](https://www.interactivebrokers.com/en/pricing/commissions-stocks.php)简化为 `min(订单金额 × 1%, max(1 美元, 股数 × 0.005 美元))`，另假设每侧 5 bp 的合计摩擦。费表为核查时截面，未还原历史费率。账户、路由、税费和碎股条款会改变结果。

| 每年实际换仓次数 | 年订单数 | 双边成交额 / 初始资金 | 1,000 美元成本占比 | 10,000 美元 | 100,000 美元 |
|---:|---:|---:|---:|---:|---:|
| 4 | 16 | 1.28 倍 | 1.344% | 0.224% | 0.080% |
| 12 | 48 | 3.84 倍 | 4.032% | 0.672% | 0.240% |
| 52 | 208 | 16.64 倍 | 17.472% | 2.912% | 1.040% |

例如 1,000 美元、每年 12 次，单笔 80 美元，佣金触及 1% 上限，48 笔共 38.40 美元，另有 1.92 美元摩擦。未模拟价格、成交、初始建仓及资金复利。相同订单簿下，每日检查与每周检查产生的交易费相同。固定替换两只的例子主动改变了年成交量，不能推断最优调仓频率。

[Sharadar 全历史年费](https://www.sharadar.com/subscribe)单独看，299 美元对三档本金的占比分别为 29.9%、2.99%、0.299%，499 美元为 49.9%、4.99%、0.499%。这是单账户承担全部开销的压力情景。研究共用开销和策略必要运行费要分开披露，禁止重复扣减。当前采购支出为零。

## 6. 后续统一结果表

每次先写实验编号、时间窗、版本、交易限制和失败原因，再报下列指标。即使失败也保留。首轮各项策略绩效均为「尚未测量」。

| 维度 | 固定口径 |
|---|---|
| 增长 | 美元现金账户清算净值，含应收与可核对公司行为，扣一次实际开销。无外部流，CAGR 按实际天数与 365.2425 日年计算。并报总收益、月度和年度分布、滚动窗口、税前与可识别的税费 |
| 风险 | 日净值峰谷最大回撤，峰至谷、谷至重回前高、最长水下期，未恢复标记右删失。最差交易日、自然周、月，另报滚动 5 日。年化波动、历史 95% / 99% ES 与隔夜缺口 |
| 风险收益 | 同日超现金收益均值除以标准差，按当地年交易日数开方缩放。Sortino 用全部日收益低于目标的负偏差均方根，目标为同口径现金。Calmar 为 CAGR / 最大回撤绝对值。分母为零时报缺失。另给自相关修正和区块置信区间 |
| 执行 | 单边等效换手为买卖金额合计的一半除以同期平均净值，另列双边、单边买卖、建仓、成交率、现金占用、点差、滑点、影响、参与率、清盘天数。成本占正毛利比例，毛利非正时只列金额及 bp |
| 归因 | 匹配基准差、市场 beta、CAPM 与 FF5 加动量回归截距及不确定性、行业和规模偏离、前 1/5/10 名与最佳月份贡献。风险暴露不自动等于独立 alpha |
| 现实性 | 无杠杆为首要口径。分资金、日历、实际可交易性、固定开支、外汇与压力情景逐项披露。样本量不足则拒绝排名 |

代码映射见 [行情](audit/markets.py)、[长窗检查](audit/history.py)、[市场时钟](audit/calendars.py)、[SEC](audit/filings.py)、[基金持仓](audit/holdings.py)、[东证](audit/japan.py)、[实际价差](audit/spreads.py)、[静态费用](audit/costs.py)。重新获取方法见 [README](README.md)。
