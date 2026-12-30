# 第一轮结果 ｜ 先验证数据和账户能否支持研究

**2026-12-30 · 美股为主，八市场同日截面与日本交易所核验。** [研究方案](RESEARCH.md) · [数据字典与许可](DATA.md) · [机器可读结果与原始文件指纹](evidence/round1.json)

本轮实际计算了数据质量、公开时间、交易单位约束、历史申报的有效价差和假设费用。另以合成数据检验统计方法。**运行策略 0 个，收益参数组合 0 个，最终留出集评估 0 次。** 没有策略收益、夏普比率、回撤、排名或可交易候选。覆盖比例、可表达的仓位、名义价格跳空、费用比例都不代表策略收益。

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

### 把整股约束放回 21 个历史截面

取 [SPY 2000](https://www.sec.gov/Archives/edgar/data/884394/000095013500005227/b37488ssn-30d.txt) 至 [2020](https://www.sec.gov/Archives/edgar/data/884394/000119312520305082/d72640dn30d.htm) 每年 9 月末的投资明细。逐年校验股数与估值、记录合计对报表总额，修复下节所述 2019 年重复区段。21 张历史表共 10,532 行，同一股票跨年重复出现。两份更正件均核对数量和估值的组合，没有当作新增年份。每年只检查当年出现的行，不要求存活到今天。

下表列整股超过单个仓位预算的记录数，仍按 30 份。最右列问按当期估值，有多少本金能让**至少 95% 的记录分别有机会买到一股**。取第 `ceil(0.95 × 行数)` 个升序估值乘 30，再向上取整到整美元。不能理解为这些股票可同时买入，也不是启动资金建议。

| 9 月末 | 行数 | 1,000 美元 | 10,000 美元 | 100,000 美元 | 达 95% 所需名义本金，美元 |
|---|---:|---:|---:|---:|---:|
| 2000 | 499 | 290 | 0 | 0 | 2,819 |
| 2002 | 500 | 179 | 0 | 0 | 1,876 |
| 2008 | 499 | 267 | 3 | 0 | 2,684 |
| 2012 | 499 | 335 | 7 | 0 | 3,833 |
| 2015 | 505 | 395 | 8 | 0 | 5,454 |
| 2018 | 506 | 444 | 23 | 0 | 9,522 |
| 2019 | 505 | 430 | 20 | 1 | 8,739 |
| 2020 | 505 | 414 | 38 | 1 | 12,367 |

按本金 1,000 美元，21 个截面每年都有至少 35.8% 的行放不下，最高约 87.7%。按 1 万美元，最早六个截面没有该问题，2020 年有 38 行。即使各行总估值允许上下半美元打印误差，这三档的入选判断都不变。**这会改变能买到的股票集合。** 需同时保留不考虑整股的目标和实际可实施结果，不能先过滤贵股票再称为同一个动量组合。

这里名义本金固定，不按通胀更新。名义价格受拆股、市价、指数换股和股类变化影响。表内可能有极小残余持股，不能反推准确指数成分或完整证券名册。[逐年结果](evidence/round1.json)见 `spy_annual_accounting.annual_snapshots`。[代码](audit/fund_accounts.py)未计算持仓收益。

### 一只 ETF 也可能做不到半仓

从同一份 [SPY 日线样本](https://github.com/QuantConnect/Lean/tree/ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827/Data/equity/usa)取 2019–2020 年的 24 个月末，每次**独立**假设账户全为已结算现金。按当时已知收盘价乘 1.02、向下舍入到美分作为买价上限，预留示例固定佣金和每侧 5 bp，在 50% 或 100% 预算内求最多能买几股。用“股数 × 参考收盘价 / 总本金”衡量能表达的目标仓位。没有读取信号、转移持仓、按收盘价成交或计算收益。

| 本金（美元） | 目标 50% 的参考仓位，低 / 中位 / 高 | 对应股数 | 目标 100% 的参考仓位，低 / 中位 / 高 | 对应股数 |
|---:|---:|---:|---:|---:|
| 1,000 | 25.78% / 30.04% / 37.39% | 1 | 65.30% / 87.44% / 96.56% | 2–3 |
| 10,000 | 46.25% / 47.54% / 48.98% | 13–19 | 95.18% / 97.15% / 97.96% | 26–38 |
| 100,000 | 48.69% / 48.87% / 48.98% | 131–190 | 97.69% / 97.85% / 97.98% | 262–380 |

对 1,000 美元账户，50% 预算在 24 次都只能容纳一股，单股价格是主要约束。对 100,000 美元账户，2% 保护余量本身就压低了按参考价计的目标敞口，不能把全部差异归于整股。将来会同时报告理论配置和账户可达的配置。若两边的实际风险敞口偏离过大，不能把这部分收益差归为择时能力。

**跳空是另一个问题。** 按开盘所在年份，以原始日线开盘与前一个收盘比较。2019 年 252 次中，没有高于上述保护价或低于等于前收 98% 的开盘。2020 年 253 次中，分别有 13 次和 14 次。若只观察这 24 个月末之后的开盘（最后一次为 2021-01-04），只有 0 次和 1 次。两种取样都没有恰好触及保护价的情形。使用原始名义价格，包含除息影响。选择两个年份是为了比较日常和压力环境，样本太短，无法推断月度检查优于每日检查，更不能据此估计成交率。[复核计算](audit/affordability.py)将下单前数量计算与事后跳空计数分开。

### 同一指数，较低的每份价格有何帮助

同一只基金的身份、交易代码和跟踪目标可能分别改变。[2019 年 12 月公告](https://www.sec.gov/Archives/edgar/data/1064642/000119312519317490/d827180d497.htm)明确从 **2020-01-24** 起，SPLG 从 SSGA Large Cap Index 转到 S&P 500。SEC 在 [2019](https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2019.csv) 和 [2020](https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2020.csv) 的名册显示系列和份额 ID 保持不变。[2025 年公告](https://www.sec.gov/Archives/edgar/data/1064642/000119312525245123/d272135d497.htm)又将代码从 SPLG 改为 SPYM，10 月 31 日生效。不能按[今天的基金名称](https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-portfolio-sp-500-etf-spym)往前套用同一个指数。

在换指数日至 2021-03-31 的 299 个交易日，[SPLG 旧表](https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-splg.xlsx)与 [SPYM 新表](https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-spym.xlsx)的净值、份额和总净资产逐日相同。按每份六位小数、合计到分核验三者关系。[五期 N-PORT](DATA.md)的净资产均与对应季末值相同。[SPY 净值表](https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-spy.xlsx)也覆盖这 299 日。没有把另一张表当成另一个可交易品种。

只比较其中 **15 个月末**，两边都用每份净值代入上一节的静态预算公式。每笔独立，从全现金起算。**净值只是测量单位大小的尺子。** 保护余量、按股计费与额外 5 bp 相同。下表的仓位与单笔佣金取各自的月末中位数。最后一列单独对照 SPY 当日原始收盘价，统计替换净值后可容纳股数变化的次数。

| 本金，美元 | 目标 | SPY 仓位 | SPLG 仓位 | SPLG 更接近目标 | 佣金，美元，SPY / SPLG | SPY 计算股数变化 |
|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 50% | 32.6437% | 46.7946% | 15 / 15 | 1.000 / 1.000 | 0 / 15 |
| 1,000 | 100% | 77.2975% | 95.8537% | 13 / 15 | 1.000 / 1.000 | 1 / 15 |
| 10,000 | 50% | 48.1489% | 48.8271% | 11 / 15 | 1.000 / 1.000 | 0 / 15 |
| 10,000 | 100% | 97.2857% | 97.7708% | 11 / 15 | 1.000 / 1.275 | 0 / 15 |
| 100,000 | 50% | 48.8599% | 48.9709% | 15 / 15 | 1.000 / 6.385 | 1 / 15 |
| 100,000 | 100% | 97.8510% | 97.9667% | 15 / 15 | 1.500 / 12.775 | 2 / 15 |

- 在 1,000 美元、50% 目标下，SPY 只能容纳一股，SPLG 可以容纳 10 至 16 股。单价较低有助于小账户控制风险敞口，且不一定需要碎股。在满仓预算下，仍有两个月末 SPLG 的名义金额未占优。不能从单价判断哪一个回报更高。
- 在 100,000 美元、100% 预算下，中位仓位仅相差约 0.12 个百分点，单笔佣金中位数相差 11.275 美元。该比较没有计入实际买卖价差、基金跟踪误差、税或历史费率变化。
- 仅 SPY 从净值换到真实收盘参考，就有若干次跨过整股边界。SPLG 尚无同窗成交价验证，不能据表模拟成交。上节的 24 月样本起点和价格定义不同。[计算代码](audit/fund_units.py)和[结果](evidence/round1.json)均保留这些区分。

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

### 名册里的动量 ETF 当时真的在交易吗

[SEC 说明](https://www.sec.gov/data-research/sec-markets-data/investment-company-series-class-information)提示登记资料可能含尚未销售或已停止运营的份额。机械搜索 `Series Name` 同时含 `momentum` 和 `ETF` 的记录，忽略大小写。它会漏掉不含关键词的基金，也会纳入行业、国际及多因子产品。这里检验身份和时间，不能用作策略可投资范围或死亡率统计。

| SEC 所列 CSV 更新日 | 名称命中份额数 | 有代码 | 不同代码 | 出现在多个份额的代码数 |
|---|---:|---:|---:|---:|
| [2019-07-09](https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2019.csv) | 53 | 48 | 47 | 1 |
| [2020-07-13](https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2020.csv) | 53 | 51 | 46 | 5 |
| [2021-07-12](https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2021.csv) | 50 | 47 | 47 | 0 |

沿 2019 年有代码的 48 个类别 ID 到 2021 年**完整名册**，40 个仍在，8 个不见，其中 5 个代码在别的类别下出现。仅靠总数看不出构成变化。

- 三份旧记录在 2019 名册更新前就有终止依据。[SWIN 计划](https://www.sec.gov/Archives/edgar/data/1414040/000139834418013748/fp0035929_497.htm)载明最后交易日为 2018-10-19，[Form 25](https://www.sec.gov/Archives/edgar/data/1414040/000135445718000433/primary_doc.xml)在 10 月 26 日签署。[Invesco 计划](https://www.sec.gov/Archives/edgar/data/1378872/000119312518349918/d673113d497.htm)列出 DWLV 与一个 SPVM 份额的最后交易日为 2019-02-20，[DWLV](https://www.sec.gov/Archives/edgar/data/1378872/000135445719000099/primary_doc.xml)、[原 SPVM](https://www.sec.gov/Archives/edgar/data/1378872/000141783519000009/primary_doc.xml)的移除通知分别于 2 月 28 日和 3 月 1 日签署。两个 SPVM 类别在名册并存，另一个注册主体有[独立申报](https://www.sec.gov/Archives/edgar/data/1209466/000175272419205373/0001752724-19-205373-index.html)。不能从代码拼回连续价格。
- [USAA 申报第 16、26 项](https://www.sec.gov/Archives/edgar/data/1573099/000168386319003316/f2270d1.htm)载明 2019-07-01 已向 Victory 继承系列转移各组资产和负债，投资者按比例取得新份额。四个符合名称条件的旧类别在 2020 名册仍与新类别共用四个代码。旧 ID 消失不意味着本金消失。
- [PMOM 计划](https://www.sec.gov/Archives/edgar/data/1572661/000157266120000149/sp20194102principalsustain.htm)列出约 2020-08-14 最后交易、约 8 月 19 日清算。[Form 25](https://www.sec.gov/Archives/edgar/data/1572661/000135445720000423/primary_doc.xml)签署日为 8 月 19 日。计划日期、停牌、退市、现金到账应分别取证。40 个持续存在的类别中，[BEMO 在 2019-11-08 改为 ADME](https://www.sec.gov/Archives/edgar/data/1540305/000089418919006969/a497aptusstickerbemotoadme.htm)，目标从跟踪动量指数变为主动寻求资本增长及下行保护。保留 ID 也不能保证策略定义不变。

### 一只 AI 动量基金与一只指数动量基金

[核对 5 只基金](audit/momentum_holdings.py)，共 11 份原始 N-PORT 的 **984 条**普通股多头及另两份更正。原件受理距报告日 49–60 天，不提前交易。下列比较覆盖 AMOM 和 MTUM 报告月的同一最后美股交易日，即使一方以周末标注月末。原始披露分开保存。按各自普通股多头美元估值归一化，不包括基金现金、短期工具和衍生品。按 ISIN 对齐相同证券，不穿透同一公司的不同股类。

| AMOM / MTUM 报告日 | 股类数 | 等效等权股数 | 共同股类 | 重合权重 |
|---|---:|---:|---:|---:|
| [2020-04-30](https://www.sec.gov/Archives/edgar/data/1547950/000175272420125800/primary_doc.xml) / [04-30](https://www.sec.gov/Archives/edgar/data/1100663/000175272420131204/primary_doc.xml) | 48 / 124 | 27.67 / 42.43 | 12 | 17.59% |
| [2020-07-31](https://www.sec.gov/Archives/edgar/data/1547950/000175272420194547/primary_doc.xml) / [07-31](https://www.sec.gov/Archives/edgar/data/1100663/000175272420196397/primary_doc.xml) | 51 / 125 | 32.93 / 42.40 | 21 | 13.60% |
| [2020-10-30](https://www.sec.gov/Archives/edgar/data/1547950/000175272420270339/primary_doc.xml) / [10-31](https://www.sec.gov/Archives/edgar/data/1100663/000175272420272872/primary_doc.xml) | 50 / 125 | 32.36 / 39.67 | 21 | 26.93% |
| [2021-01-29](https://www.sec.gov/Archives/edgar/data/1547950/000175272421058271/primary_doc.xml) / [01-31](https://www.sec.gov/Archives/edgar/data/1100663/000175272421068093/primary_doc.xml) | 50 / 125 | 31.15 / 40.38 | 33 | 34.82% |

1. **重合权重**为每个相同股类两边较小权重之和。87 个跨表配对的每股隐含估值全部相同。持仓重合低不能推出收益低相关，行业和共同风险仍可相同。四个时点无法归因于 AI、指数变动或行情。
2. **等效等权股数**为 `1 / Σw²`，只度量权重集中度，不计相关性。在各自不同日期，[SPMO](https://www.sec.gov/Archives/edgar/data/1378872/000175272420015634/primary_doc.xml) 的 100 行折合 33.37 只，[QMOM](https://www.sec.gov/Archives/edgar/data/1592900/000159290020000145/primary_doc.xml) 的 50 行折合 48.93 只，[PMOM](https://www.sec.gov/Archives/edgar/data/1572661/000175272419168446/primary_doc.xml) 的 136 行折合 124.18 只。不能凭股票数判定分散度。后续同时报告前十大权重、行业与实际收益贡献。
3. **单位错误。** AMOM 2020 年 [4 月更正](https://www.sec.gov/Archives/edgar/data/1547950/000175272421001206/primary_doc.xml)和[7 月更正](https://www.sec.gov/Archives/edgar/data/1547950/000175272421001438/primary_doc.xml)分别晚于原受理 201 和 108 天。注释说明 B.5.a 把小数填进百分数字段。两份文件共 6 个月度字段均恰好乘 100，同期普通股数量、估值、表内比例和总净资产未变。只检查单位，不使用该字段作绩效比较。
4. **权重偏差待查。** QMOM 2020-09-30 的 50 行股票权重合为 100.48%，用股票估值 73,043,275.19 美元除以净资产 73,307,639.65 美元得 99.6394%。50 行偏差都超过两位小数正常四舍五入的 0.005 个百分点。[年报投资表第 15–16 页](https://www.sec.gov/Archives/edgar/data/1592900/000121390020040207/s128529_ncsr.htm)的整美元总额与 99.6% 股权占比支持重算结果。逐行按唯一股数复核，四行估值差超过半美元，最大 0.56 美元，不臆测原因。该表缺可用 CUSIP 和 ISIN，仅用其 SEDOL 区分表内行，未按代码跨基金配对。隔离原权重，不能对全库自动改单位。

### 同一天的基金持仓，为何相差数亿美元

**先查文件内部。** [SPY 2019 年报投资明细](https://www.sec.gov/Archives/edgar/data/884394/000119312519302203/d818891dn30d.htm)中 United Rentals、United Technologies 和 UnitedHealth Group 三行原样连续出现两次。照表读取 508 行会比原表合计多出 3,619,448,116 美元。仅去掉一组完全重复行，505 行估值恰好合到 274,267,350,525 美元，同期[另一份申报](https://www.sec.gov/Archives/edgar/data/884394/000175272419166260/primary_doc.xml)也是 505 行。只允许在该文件、三条完整重复且总额对上的情况下处理。不能对其他年份或多股类盲目去重。

**再查口径。** 即使修复重复行，两年 9 月 30 日的 N-30D 财务报表和 N-PORT 持仓数量仍不同。差值均为前者减后者。基金发行在外份额对比的是年报与发行人的[当日净值表](https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-spy.xlsx)。

| 同日项目 | 2019-09-30 | 2020-09-30 |
|---|---:|---:|
| 普通股投资估值差，美元 | +726,980,766.58 | −1,440,942,962.29 |
| 净资产差，美元 | +727,217,133.70 | −1,441,388,701.20 |
| 基金份额差，份 | +2,450,000 | −4,300,000 |
| 可按清洗后唯一名称配对的记录 | 395 / 505 | 401 / 505 |
| 年报中单股持有数量的方向 | 395 条全部较高 | 401 条全部较低 |
| 按另一表单价重估年报持股，配对行最大绝对残差 | 0.50 美元 | 0.50 美元 |

- 两期 N-PORT 的基金净资产都与当日发行人日表相同。基金份额差分别折合 49、−86 组 50,000 份。与申赎时间不同的解释相容，不足以还原某笔实际申赎。2020 年再对[年报](https://www.sec.gov/Archives/edgar/data/884394/000119312520305082/d72640dn30d.htm)、[N-PORT](https://www.sec.gov/Archives/edgar/data/884394/000175272420236128/primary_doc.xml)和[申报页](https://www.sec.gov/Archives/edgar/data/884394/000175272420236128/0001752724-20-236128-index.html)，后者受理是美东 11 月 18 日 20:32:42，申报日却是 19 日。
- 配对只规范大小写、标点及末尾注脚，不借助价格或数量匹配，不合并不同股类。名称相同不能担保身份，相异也不证明退出。另将每份报告的 505 个隐含每股估值分别排序，逐位最大差小于 0.000014 美元。2020 年有一个排序位置按年报持股重估差 0.51 美元，未强行归为舍入。排序只比较分布，不宣称逐只证券匹配。两期三档资金的整股受限行数跨表均相同。
- [2006](https://www.sec.gov/Archives/edgar/data/884394/000095013506007169/b62738ssnv30d.txt) 至 2020 年 15 个财年末，年报基金份额与截至当年 9 月末最后一个交易日的发行人记录均不同，与后一个交易日的份额全部相同。2004 和 2005 年相应日表缺少份额。每份净值没有完全一致，2006 年按报表净资产除以份额，与前一交易口径相差约 0.01182 美元。周末结账、应计项和估值差异需另查，不把所有差额都归入申赎。
- [会计规则与数据设计](DATA.md)提示要区分净值核算与年报的交易日记账。不能把次日数量移回报告日，不能混用一张表的总额和另一张表的份额。该核查只支持事后对账。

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

### SPY 的分红差异能用舍入解释吗

先按除息日归入截至 9 月 30 日的财年。取 [2000](https://www.sec.gov/Archives/edgar/data/884394/000095013500005227/b37488ssn-30d.txt) 至 [2020](https://www.sec.gov/Archives/edgar/data/884394/000119312520305082/d72640dn30d.htm) 财年 21 份 SPY N-30D 年度文件，另取 [2004](https://www.sec.gov/Archives/edgar/data/884394/000095013505000099/b52997nanv30dza.txt)、[2011](https://www.sec.gov/Archives/edgar/data/884394/000095012311100681/b88694a2nv30dza.htm) 两份更正。逐一比对 EDGAR 受理索引与正文封面、Financial Highlights 表头。早期报表含超出净投资收入的分派，用总分派行。1999 年由后续年报列覆盖。

| 核对项 | 发现 | 处理 |
|---|---|---|
| 申报期与版本 | [2014 申报索引](https://www.sec.gov/Archives/edgar/data/884394/000119312514428689/0001193125-14-428689-index.html)的报告期为 2013-09-30，而[封面和财务摘要](https://www.sec.gov/Archives/edgar/data/884394/000119312514428689/d813757dn30d.htm)都为 2014-09-30。全组 23 份仅此一处报告期冲突。两组更正前后的所查年度金额相同 | 留存冲突。该条只能在 2014-12-01 10:34:07 美东受理以后才有可能可见。不能按索引日期提前一年用它 |
| 1999–2020 完整财年 | 计 89 个除息日，核对 109 个含重复年份的金额栏，重复年度没有不一致。发行人逐次分派加总在全部 22 年都落入年报列示值的正负半美分内 | 年报和分派表都来自基金一方，只是不同披露渠道。一年加总一致不排除相互抵消的逐次差异 |
| 用复权因子反推 | 2002、2013、2014、2015、2016、2018 财年超出同一精度。给每个七位小数因子上下一个末位的误差，允许各笔误差独立取最有利端点，仍是这六年 | [2015 年报](https://www.sec.gov/Archives/edgar/data/884394/000119312515390230/d80506dn30d.htm)列 4.13，逐次加总 4.129230，因子反推 4.16000702，相差约 3.08 美分。不能仅靠七位小数的显示误差解释 |
| 单笔的全部 94 日 | 12 次偏差至少半美分，全部为反推值偏高。不改发行人金额、四舍五入到美分、向上取整到美分三种假设，与因子反推区间重合的笔数分别为 20、17、24 | 仅为对舍入解释的排查。三种口径可重叠，均不能解释全部。尚未定位原始调整算法、参考报价版本或历史修订 |

[方法和精度](audit/distributions.py)采用 `分派 = 参考收盘 × (1 − 前因子 / 后因子)`。固定该参考价，在每个因子上放宽 0.0000001。逐笔另允许对比金额上下 0.0000005 美元，财年总额只使用报表的半美分显示区间。更大的中间舍入、税务调整或公司行为版本仍可能改变结果。后续现金账优先以能确认的逐笔分派入账，不能由复权值发放现金，也不能靠年度总额补造 2006 年的支付日。

### 即使每月只看一次，股息也可能还在路上

假设投资者都具备领取资格。只查日期，**不模拟买卖或假设已到账**。在 1999–2020 完整自然年内，按日末、每个 ISO 周最后交易日和月末分别标记。采用 1998 年至 2021 年一季度内日期顺序正常的 93 条，含边界邻近记录，排除前述异常付款记录。定义应收为 `除息日 ≤ 检查日 < 付款日`。

| 检查节奏 | 检查次数 | 处于应收期间 | 其中下一交易日仍早于付款日 | 其中下一交易日恰为付款日 | 检查日恰为付款日 |
|---|---:|---:|---:|---:|---:|
| 每日 | 5,536 | 2,528 | 2,440 | 88 | 88 |
| 每周 | 1,148 | 552 | 539 | 13 | 36 |
| 每月 | 264 | 88 | 88 | 0 | 87 |

样本中没有两项合格应收期同时覆盖一次检查。月末 88 次落在应收期间时，次一交易日也都早于付款日。还有 87 个检查日正好是付款日，能否使用仍取决于券商实际入账时间和订单截止。若已卖出但仍有领取权利，应收继续留在账户。比例是**日历上的机会数**，与真实持股、调仓次数及损益无对应关系。暂不推断频率优劣。

### 交易日、利率报价日和结算标签不能互换

用 [XNYS 日历](https://raw.githubusercontent.com/gerrymanoim/exchange_calendars/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources/xnys.csv)、[美国财政部](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_bill_rates&field_tdr_date_value=2019)和 [SEC 交割失败文件](https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data)独立检查。22 个压缩包共 1,280,937 行、266 个不同的结算日期。对账只看不同日期的集合。逐文件可复算的数字和定义见[代码](audit/settlement.py)与[口径](DATA.md)。

| 比较区间 | 样本 | 差异 |
|---|---|---|
| 2012-01-01 至 2021-03-31 | 2,326 个股票交易日，2,312 个 13 周短票报价日 | 17 日只有股票交易，3 日只有短票报价 |
| 上述期间抽取 19 个半月窗口 | 968,857 条 SEC 交割记录，189 个股票交易日，183 个短票报价日，183 个不同的结算日期 | 9 个交易日没有结算标签。3 个结算日期没有股票交易，分别为 [2012-10-29、30](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201210b.zip) 与 [2018-12-05](https://www.sec.gov/files/data/fails-deliver-data/cnsfails201812a.zip) |
| 相同窗口的两组 183 日 | 共同 181 日 | [2012-04-06](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201204a.zip) 和 [2015-04-03](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201504a.zip) 有报价无结算标签，2012-10-30 和 2018-12-05 相反 |

对苹果 35 次现金分红，数一数从因子推断除息日的**次日**到登记日（含）的日期个数。用股票交易日计数相对简化规则有 4 次偏差，换成短票报价日则为 0 次。进一步查了 2012–2020 每年 11 月上半月的 9 个 SEC 文件。四个异常登记日 [2012-11-12](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201211a.zip)、[2013-11-11](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201311a.zip)、[2018-11-12](https://www.sec.gov/files/data/fails-deliver-data/cnsfails201811a.zip)、[2019-11-11](https://www.sec.gov/files/data/fails-deliver-data/cnsfails201911a.zip) 都有股票交易，均无短票报价和结算标签。其余五次 11 月登记日三者都有。

这支持“跨市场日历错位可能解释四个异常”的判断。样本按问题选择，没有估计普遍发生率。**缺少交割失败记录不能证明当天不交收，出现记录也不代表投资者收到现金。** 即使在 35 个事件上恰好相符，短票报价日仍会在上述四个反例中与结算标签不同，不能替代交收日历。

### 等到下次月末，四周短债一定能变回现金吗

**不能保证。** 取 2012–2020 年 108 个美股月末，逐月独立做日历核查。假设资金已就绪，参照月末收盘之后第一场对应期限的国库券拍卖，暂不提前卖出。把到期日同**下一个月的最后交易日之后、第一个美股交易日**比较。该日代表下一轮月末信号的潜在买入日。即使到期，也需要资金实际入账。

| 期限 | 108 次中初始月末已到公告日 | 到期日与下个月末相差天数，最小 / 中位 / 最大 | 早于潜在买入日 | 同日 | 晚于 |
|---|---:|---|---:|---:|---:|
| 四周 | 25 | 0 / 6 / 12 | 8 | 13 | 87 |
| 十三周 | 65 | 63 / 69 / 72 | 0 | 0 | 108 |

这是一项事后核对，不假定所有拍卖在出信号时已经公开，更不假定能赶上投标。以 2019 年为例，四周票据全部 12 次都比下个月末晚 4 至 12 天到期，其中 11 次也晚于下个月末后的首个交易日。先卖股票再等交收、等待公告或银行转账都可能增加延迟。提前出售和分批到期是另外的方案。不能同时把这笔本金列为全额投资短债和随时可买股票的现金。

| 对账项 | 四周 | 十三周 |
|---|---:|---:|
| 2012–2020 常规拍卖 | 471 | 470 |
| 实际期限及非常规天数笔数 | 25–29 天，23 场不是 28 天 | 90–92 天，26 场不是 91 天 |
| 从拍卖到当期发行，日历日 | 1–6 | 1–4 |
| 非竞争截止并非美东 11 时的场数 | 32 | 22 |
| 当日二级贴现报价与拍卖高贴现率不同的场数 | 354 | 339 |
| 绝对差中位 / 最大 | 0.5 / 10 bp | 0.5 / 7 bp |

- [原始查询说明与假设](DATA.md) · [实现](audit/bills.py) · [完整汇总](evidence/round1.json)。共 1,877 场各期限票据，另取 [2021 年 1 月](https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query?filter=security_type:eq:Bill,auction_date:gte:2021-01-01,auction_date:lte:2021-01-31&page%5Bsize%5D=1000) 33 场作边界。入选的 941 场均为增发，只有 592 个不同证券标识。按证券与当期发行日联合区分。用 `每百美元价格 = 100 − 高贴现率百分数 × 实际天数 / 360`，六位小数全部对上。
- 抽查 20 组公告与结果，交叉核对当期发行日、到期日、标识、天数、截止、金额单位、利率与价格。2019-01-14 [公告](https://www.treasurydirect.gov/instit/annceresult/press/preanre/2019/A_20190110_3.pdf)对应的[拍卖结果](https://www.treasurydirect.gov/instit/annceresult/press/preanre/2019/R_20190114_2.pdf)为 91 天，贴现率 2.405%，价格 99.392069，投资收益率字段为 2.453%。[2018 年 11 月](https://www.treasurydirect.gov/instit/annceresult/press/preanre/2018/A_20181119_2.pdf)一张四周票据的实际期限只有 25 天。
- [2012-10-29](https://www.treasurydirect.gov/instit/annceresult/press/preanre/2012/A_20121029_1.pdf)与[2015-01-26](https://www.treasurydirect.gov/instit/annceresult/press/preanre/2015/A_20150126_1.pdf)当天公告且当天截标。前者恰逢股票休市，后者公告标出上午 10:45 解禁、中午截标。月末决策不赋予在任何时刻追加临时指令的权利。委托只能使用可证明已公开且账户能办理的具体机会。
- 两类最大利率差分别见 [2013-10-16](https://www.treasurydirect.gov/instit/annceresult/press/preanre/2013/R_20131016_1.pdf) 和 [2020-03-09](https://www.treasurydirect.gov/instit/annceresult/press/preanre/2020/R_20200309_2.pdf)。二级报价与拍卖的标的剩余天数、市场及时间可能不同。报价在多数场次有差异，不能据此推断对账户有多少收益影响。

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

### 每日复核会带来多少次机会

[日历检查](audit/cadence.py)仅用[固定版本的美股时钟](https://raw.githubusercontent.com/gerrymanoim/exchange_calendars/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources/xnys.csv)。先取下一潜在交易时段在 2000–2021 年的日期，再看上一交易日收盘是否跨本地月或 ISO 周。第一次参考收盘为 1999-12-31，下一时段为 2000-01-03。不看未来行情。周一遇假期允许移到周二，月末提前收盘仍是有效观测。代码同时按开发和滚动两段核算。

| 检查间隔 | 机会数 | 每年次数，最小 / 中位 / 最大 | 前一日提前收盘 | 距前一交易日超过 3 个自然日 | 231 日窗口重合的涨跌区间中位数 |
|---|---:|---:|---:|---:|---:|
| 每日 | 5,536 | 248 / 252 / 253 | 50 | 146 | 230 |
| 每周 | 1,148 | 52 / 52 / 53 | 31 | 146 | 226 |
| 每月 | 264 | 12 / 12 / 12 | 7 | 25 | 210 |

**周末与月末并不嵌套。** 39 次周度参考收盘不在周五，107 次周度候选交易日不在周一。78 次月度参考收盘不在日历月最后一天。月度与周度同日只有 119 次，另外 145 次月度信号不能直接从周表抽出。2001-09-10 至 09-17 在时钟上相邻。[SEC 于 9 月 11 日说明当日不开市](https://www.sec.gov/news/press/2001-90.txt)，[9 月 16 日确认次日重开](https://www.sec.gov/news/press/2001-92.txt)。不能在 9 月 10 日就利用这一事实提前换仓。需按当时已公布的安排和重开条件处理。历史日历也不能证明市场能在某日准时竞价。

**只改频率前，先让信号可比。** 对 264 个月初潜在交易日，B0 的 11 个自然月实际覆盖 225–234 个交易日，跳过的 1 个月为 15–23 个交易日。中位数恰是 231 和 21，但两端同时和 B5 一致的仅 45 次，开发期 21 / 144，滚动期 24 / 120。A0 十个月末点中最老的点距最近收盘 183–192 个交易日，各次的十点平均年龄中位数为 94.4 日。A3 连续 210 点的对应数字恒为 209 和 104.5 日。计算窗口重合不等于持仓重合或收益相关，无法据此估算独立样本量。

**卖款何时可用也影响换仓。** 设本次第一时段已卖出，隔 `L` 个股票交易时段才能首次用这笔钱买入。下次计划检查若改目标，在其首个交易时段前撤换旧目标。若两次首个时段相距 `n` 个交易日，则本轮可供首次买入和重试的时段共 `max(n−L, 0)`。忽略个股停牌和其他现金，最后一次因看不到下一次而不计。以下都是人为延迟，不是交收法规或真实成交率。

| 周度相邻检查，共 1,147 段 | 无可用时段 | 只有 1–2 个 | 至少 3 个 |
|---|---:|---:|---:|
| L = 2 | 1 | 198 | 948 |
| L = 3 | 3 | 1,144 | 0 |
| L = 4 | 199 | 948 | 0 |

同一假设下，日频的 5,535 段全部会先遇到下次检查，月频的 263 段全部能容纳至少三个时段。**日频仍然可以成交。** 原目标延续时，沿用已等天数和剩余次数。已有现金也可独立支付。后续须分别报告目标替换、现金不足和无法成交，否则同一笔未成交订单可能重复计数，或因每天重置而失去时限。

**按月执行未必超过 30 天。** 相邻月份第一个潜在交易日相差 27–34 个自然日。263 段中有 134 段不超过 30 天，其中 59 段恰为 30 天。开发期 73 / 143，滚动期 61 / 119，两段之间还有一次跨年间隔。若适用[有关的税务规则](DATA.md)，须基于实际成交和关联持有记录判断。这里没有亏损卖出或回补，不能当作税务事件率。

### 订单规模和报告制度会改变成本口径

**旧版**　从 [NYSE Arca 重列档案](https://www.nyse.com/trade/reports/rule-605/archive)核查 2019 年 12 月和 2020 年 3 月两个示例月。按[字段说明](https://www.sec.gov/files/rules/other/34-44177.htm)，限定 PARCAX 接收的市价单（11）、单笔 100–499 股（21）。逐行对账申报、撤单、本地及转出成交、各耗时和价格改善类别的股数。对两个文件中都不少于 30 单且有成交的同名代码作比较，大多数代码第二个月的有效价差更宽。样本量门槛只用于说明，未经永久 ID 映射，无法排除标的、路由和订单构成的影响。不能直接外推为固定的危机倍数。

[当时的定义](https://www.govinfo.gov/content/pkg/CFR-2019-title17-vol4/pdf/CFR-2019-title17-vol4-sec242-600.pdf)基于到单时的全国最优买卖中间价，带方向的成交偏差乘二后按股数加权。第 18 栏是美元/股的完整有效价差，第 17 栏是已实现价差。估算单边偏差应将前者除以二，不能与同口径的完整价差重复扣费。

**新版**　[2026 年 8 月起的合规要求](https://www.sec.gov/rules/2022/12/disclosure-order-execution-information)与[字段代码表](https://www.sec.gov/files/rules/sro/nms/2025/34-103939-appendix.pdf)引入按美元名义金额及不足一股、零股和足手分类。核对 [Arca 8–11 月](https://www.nyse.com/trade/reports/rule-605)四组 CSV 与 PDF 的最小三个金额档，按标普 500 标记拆分，24 格平均有效价差百分比均一致。汇总的非成分标的组包含大量低单价证券，不能把组间差异全部解释为市值效应。8 月文件存在过更正，须固定版本。

另验 11 月明细中 SPY、QQQ、AAPL 的 `MXXNN / ODD / 250` 档，即 250 至不足 1,000 美元的零股市价单。美国 odd lot 指小于标准整手，包含按整数股下单的情形，区别于不足一股。金额档均值无法转移到其他股票、其他路由或全年。[新规](https://www.sec.gov/files/rules/final/2024/34-99679.pdf)仍排除指定开盘价或收盘价成交的订单。上述核查没有使用任何策略收益，也不据此调整下表的 5 bp 假设。

[来源与指纹](evidence/execution_sources.json) · [本地核验程序](audit/spreads.py) · [使用条款](https://www.ice.com/terms-of-use)。单独核验 11 份文件，限本地有权使用的副本。公开仓库不提供原表、逐证券数值副本或交易所站点自动抓取功能。

### 动量基金实际申报的经纪佣金

[Form N-CEN C.16(b)、C.19(a)](https://www.sec.gov/files/formn-cen.pdf)按基金系列分别披露当期总经纪佣金和月均净资产。下表计算当期佣金除以月均净资产再乘 10,000。报告期不同，不做优劣排序。[计算代码](audit/fund_benchmarks.py)同时比较表内最多十家主要经纪商的明细。MTUM 两期明细均小于总计，AMOM 的总计为整美元，低于明细合计 0.43、0.45 美元。保留原总计及差额。

| 基金 | 报告期末 | 申报经纪佣金，美元 | 月均净资产，美元 | 当期佣金，bp |
|---|---|---:|---:|---:|
| AMOM | [2020-04-30](https://www.sec.gov/Archives/edgar/data/1547950/000175272420134552/primary_doc.xml) | 1,576.00 | 3,096,354.00 | 5.09 |
| AMOM | [2021-04-30](https://www.sec.gov/Archives/edgar/data/1547950/000175272421145707/primary_doc.xml) | 2,683.00 | 5,881,075.00 | 4.56 |
| MTUM | [2020-07-31](https://www.sec.gov/Archives/edgar/data/1100663/000175272420206192/primary_doc.xml) | 2,532,357.29 | 9,648,230,806.80 | 2.62 |
| MTUM | [2021-07-31](https://www.sec.gov/Archives/edgar/data/1100663/000175272421217558/primary_doc.xml) | 1,732,044.13 | 13,415,692,543.29 | 1.29 |
| PMOM | [2020-06-30](https://www.sec.gov/Archives/edgar/data/1572661/000175272420181851/primary_doc.xml) | 2,630.61 | 5,234,391.00 | 5.03 |
| QMOM | [2020-09-30](https://www.sec.gov/Archives/edgar/data/1592900/000114554920074294/primary_doc.xml) | 28,405.19 | 62,288,904.54 | 4.56 |
| SPMO | [2020-08-31](https://www.sec.gov/Archives/edgar/data/1378872/000175272420230482/primary_doc.xml) | 9,165.92 | 59,938,433.60 | 1.53 |

- [AMOM](https://www.sec.gov/Archives/edgar/data/1547950/000121390021046125/s133298_497k.htm)截至 2021 年 4 月的财年换手率为 346%，披露明确不含实物申赎。其[前一期](https://www.sec.gov/Archives/edgar/data/1547950/000121390020023946/s127084_497k.htm)从 2019-05-20 开始，不能按完整年度解释。[MTUM](https://www.sec.gov/Archives/edgar/data/1100663/000119312521345268/d224119d497k.htm)2021 年版列出最近财年 107%，[QMOM](https://www.sec.gov/Archives/edgar/data/1592900/000159290021000026/497K_QMOM.htm)披露截至 2020 年 9 月为 84%。基金的[换手口径](https://www.sec.gov/files/form-n-1a.pdf)以买卖较小一侧和规定的月度平均持仓价值为基础，另有短期限资产等排除项，不能直接比较本项目的双边订单金额。
- 这些佣金没有包含所有买卖价差、冲击或管理费用。也没有提供每笔个人订单的成本。持有一份 ETF 的投资者要付自己的买卖成本，不能把基金内部佣金占比重复扣在已扣费净值上。对 B0，应比较实际净回报与可买产品，而非把披露的换手率套进个人账户公式。

### 交易频率的费用敏感性

这是 **9 个静态费用情景**，便于比较资金量和交易次数。假定股价固定 40 美元，十个仓位各占期初资本 8%，留 20% 现金，每次换掉两个仓位，共两卖两买。每笔整股按[美国 IBKR Pro Fixed 公开示例费表](https://www.interactivebrokers.com/en/pricing/commissions-stocks.php)简化为 `min(订单金额 × 1%, max(1 美元, 股数 × 0.005 美元))`，另假设每侧 5 bp 的合计摩擦。费表为核查时截面，未还原历史费率。账户、路由、税费和碎股条款会改变结果。

| 每年实际换仓次数 | 年订单数 | 双边成交额 / 初始资金 | 1,000 美元成本占比 | 10,000 美元 | 100,000 美元 |
|---:|---:|---:|---:|---:|---:|
| 4 | 16 | 1.28 倍 | 1.344% | 0.224% | 0.080% |
| 12 | 48 | 3.84 倍 | 4.032% | 0.672% | 0.240% |
| 52 | 208 | 16.64 倍 | 17.472% | 2.912% | 1.040% |

例如 1,000 美元、每年 12 次，单笔 80 美元，佣金触及 1% 上限，48 笔共 38.40 美元，另有 1.92 美元摩擦。未模拟价格、成交、初始建仓及资金复利。相同订单簿下，每日检查与每周检查产生的交易费相同。固定替换两只的例子主动改变了年成交量，不能推断最优调仓频率。

[交互计算器](tools/costs.html)可以把检查本身的开支也算进去。假设每次检查用一次 0.10 美元的分析服务，年检查 252 次和 12 次分别花 25.20 和 1.20 美元。若同样换仓 12 次，多出的 24 美元相当于三档本金的 2.4%、0.24% 与 0.024%。这是推理开支示例，未实测任何模型的费率或预测能力。若只在出现新信息时才推理，需按实际调用数重算。

**个人税费敏感性。** 仅假设每年普通现金股息为本金的 2%，以 0%、15%、30% 三档不可抵补预扣率测算，到手现金分别减少本金的 0、30、60 bp。对应 10 万美元账户相差 0、300、600 美元。只作量级比较，不含抵免、退税或本地税。若基准也收同额股息并承受同档扣税，不能把 60 bp 全算成策略相对损失。按日核算时，使用实际股息、资格和到账时间。

[Sharadar 全历史年费](https://www.sharadar.com/subscribe)单独看，299 美元对三档本金的占比分别为 29.9%、2.99%、0.299%，499 美元为 49.9%、4.99%、0.499%。这是单账户承担全部开销的压力情景。研究共用开销和策略必要运行费要分开披露，禁止重复扣减。当前采购支出为零。

## 6. 只有十年时，能区分运气和真实优势吗

本节没有任何市场数据。先[登记设计](spec/inference_audit.json)，再运行[合成实验](audit/inference.py)。假设比较 A、B 各自相对基准的月度对数增长差，每组 120 个月。A、B 仅为两列人造差值，完全没有模拟股票交易。

**如果看完再挑。** 假定全部无效，各统计量标准正态、等相关，每个都用 5% 单侧线、互不校正。只看两次时，相关性为 0、0.5、0.9 下至少一次误报的概率分别为 9.75%、8.78%、6.81%。从 14 个规格里任意挑则升至 51.23%、29.06%、12.58%。用共同正态分量的一维积分算出。真实规格的相关性未知，210 个资本和成本组合也不能算成 210 次独立检验。

**如果事先只指定两个主比较。** 已使用 Holm 调整。下表是两者真实优势均为零时，至少误报一项的频率，单位为 %。已知方差列使用真实 AR(1) 协方差及正态临界值，仅前四行是准确的正态对照。独立法忽略月间相关。NW 为 5 阶稳健标准误。SB 为平稳重抽，数字代表平均连续月数。分组列为连续 5 组和 10 组的 t 检验。联合要求 SB、分组和 NW 六项一起过同一个门槛，详见[方法与限制](RESEARCH.md)。

| 生成方式及月相关 | 已知方差 | 独立法 | NW | SB3 | SB6 | SB12 | 分 5 组 | 分 10 组 | 联合 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 独立正态 | 4.670 | 5.020 | 6.130 | 5.715 | 6.660 | 8.855 | 4.545 | 4.690 | 1.975 |
| 短期反转 −0.2 | 4.615 | 1.740 | 5.190 | 4.070 | 5.755 | 8.025 | 4.515 | 4.360 | 1.640 |
| 轻度持续 0.3 | 4.715 | 13.485 | 7.790 | 8.705 | 8.580 | 10.145 | 5.250 | 5.215 | 2.545 |
| 较强持续 0.6 | 4.300 | 26.230 | 10.830 | 13.635 | 11.400 | 11.990 | 5.005 | 5.900 | 3.035 |
| 对称厚尾 0.3 | 4.605 | 13.440 | 7.785 | 8.485 | 8.440 | 10.155 | 4.945 | 5.080 | 2.485 |
| 负跳跃 0.3 | 3.485 | 17.220 | 11.145 | 13.155 | 12.810 | 14.195 | 6.880 | 7.830 | 4.330 |

两项均为正态且方差结构确知时，理论家族误报率约 4.538%。在相关性 0.6 下，忽略月间相关使误报率达到 26.23%，原提案中的 SB6 也有 11.40%。事前规定任何情景点估计超过 6% 就警告该方法不宜单独使用。所有实际可用的单项方法均曾触发。6% 只是警示线，正式目标仍为 5%。

**更谨慎的代价。** 另一组实验只把 A 的年均对数差从 0 提至 0.03，B 仍为零。下表为联合要求下的频率，括号为模拟标准误，单位均为百分数。标准误只衡量重复抽样的不确定性。

| 生成方式 | 全无优势时误报任一项 | 只有 A 有优势时识别 A | 只有 A 有优势时误报 B |
|---|---:|---:|---:|
| 独立正态 | 1.975 (0.098) | 7.155 (0.180) | 1.490 (0.079) |
| 短期反转 −0.2 | 1.640 (0.084) | 6.505 (0.194) | 1.290 (0.081) |
| 轻度持续 0.3 | 2.545 (0.118) | 8.595 (0.182) | 1.780 (0.092) |
| 较强持续 0.6 | 3.035 (0.120) | 9.625 (0.205) | 2.230 (0.097) |
| 对称厚尾 0.3 | 2.485 (0.114) | 8.720 (0.206) | 1.855 (0.102) |
| 负跳跃 0.3 | 4.330 (0.135) | 11.845 (0.203) | 3.085 (0.115) |

在这些特定假设下，联合要求未触发警报，却会漏掉大多数小幅真实优势。较高检出率也可能伴随较高误报率。**不能把没通过当成证明无效，也不能把通过当成真实优势的概率。** 市场会变，非平稳、强烈偏态、少数危机和择时选择都可能破坏这些模拟。

**复核口径。** 每行 100 个独立批次，每批 200 对序列，预热 240 个月。基准扰动同期相关为 0.5，长期方差按年化标准差 10% 缩放，非每段实际波动。前四行为高斯 AR(1)，后两行分别用共同尺度的五自由度 t 扰动和居中的稀少负跳跃。跳跃在每个共同或个别分量中独立发生，概率 2.5%，贡献该分量 60% 的方差。同一批内共享重抽索引，按批计算模拟标准误。检验和备择共用相同路径，不能作为更多独立观测。

[完整输出](evidence/inference.json)保留 9 种计算各自的计数、标准误、警报与指纹。两套环境复算一致。另逐个机制取一个批次，用滤波、显式协方差矩阵、直接重抽索引和排序等价式交叉核对。初版数值积分在 14 次、高相关的例子中相差约 0.00079 个百分点，改用更密网格并与自适应积分复核。模拟计数和警报没有改变。

### 进一步挑战结论，联合检查也会失灵

首批输出已公布后，针对慢衰减和罕见损失做[第二组设计](spec/inference_challenge.json)。换独立种子，预热 600 个月，每行仍为 20,000 对十年样本。这里刻意寻找会让方法失灵的条件，不把组间极值解释为市场预测。[重算代码](audit/challenge.py) · [全部计数和解析对照](evidence/inference_challenge.json)。

下表单位为 %，前三个数字列均为真实均值全为零时至少误报一项的概率估计。括号内为模拟标准误。最后一列单独报告 A 有年化 0.03 对数优势而 B 无优势时，联合检查误报 B 的比例。

| 不利条件 | 忽略月相关 | SB6 | 联合误报任一项 | 联合误报 B |
|---|---:|---:|---:|---:|
| 月相关 0.97，半衰期 22.76 个月 | 58.660 | 43.960 | 21.735 (0.302) | 16.645 |
| 月相关 0.90，半衰期 6.58 个月 | 49.070 | 26.565 | 8.085 (0.191) | 6.150 |
| 罕见跳跃贡献 60% 方差 | 15.015 | 17.795 | 7.220 (0.180) | 5.680 |
| 罕见跳跃贡献 90% 方差 | 46.090 | 46.780 | 34.720 (0.347) | 25.700 |

前两行用高斯过程，已知真实标准误时误报率分别为 4.535% 与 4.575%，接近理论值。但有限样本估计会误判持续性的强弱。后两行月份彼此独立，问题仍出现。**没有看到损失并不代表没有承担风险。**

- 每列每月受一项共同和一项独有的独立冲击影响，每一项以 1/240 概率出现负跳跃，平时有补偿，两列期望对数差都为零。每列十年平均一次。指定一列在这十年里完全没有遭遇跳跃的概率是 `(239/240)^240 ≈ 36.71%`。两列至少一列未经历跳跃的概率为 `2(239/240)^240 − (239/240)^360 ≈ 51.18%`。
- 方差贡献 90% 的构造中，未遭遇跳跃条件下的预期年化对数差达 +3.006 个百分点，单次跳跃使相对对数差减少约 0.3006，两者按期望正好抵消。该冲击对应相对净值乘约 0.740，不能把对数差直接读成绝对账户亏损百分比。历史里从未抽到的损失，再对相同月份重抽多少次都抽不到。
- 知晓全部方差的正态临界值在跳跃下也不精确。对单列，给定跳跃总次数 J 后均值仍服从正态，按 `J ~ Binomial(240, 1/240)` 混合可直接求出通过 2.5% 首道门槛的概率。两个情景仅约 1.1603%、0.0260%。这是理论上知道全部风险、仍套用正态临界值的单项例子。与从短样本自己估风险的联合验收是两个问题。

**决策变化。** 四个压力情景中，联合检查都触发了原警报。保留它作为否决条件，不把通过解释为可投资。另报未观察风险、足以抹去累计优势的单次相对损失及历史危机之外的反向压力。举例说，即便假设连续十年每年积累 0.03 的相对对数优势，末期一次 `1 − exp(−0.30) ≈ 25.92%` 的额外相对损失也能将它全部抹掉。

## 7. 后续统一结果表

每次先写实验编号、时间窗、版本、交易限制和失败原因，再报下列指标。即使失败也保留。首轮各项策略绩效均为「尚未测量」。

| 维度 | 固定口径 |
|---|---|
| 增长 | 美元现金账户清算净值，含应收与可核对公司行为，扣一次实际开销。无外部流，CAGR 按实际天数与 365.2425 日年计算。并报总收益、月度和年度分布、滚动窗口、税前与可识别的税费 |
| 风险 | 日净值峰谷最大回撤，峰至谷、谷至重回前高、最长水下期，未恢复标记右删失。最差交易日、自然周、月，另报滚动 5 日。年化波动、历史 95% / 99% ES 与隔夜缺口 |
| 风险收益 | 同日超现金收益均值除以标准差，按当地年交易日数开方缩放。Sortino 用全部日收益低于目标的负偏差均方根，目标为同口径现金。Calmar 为 CAGR / 最大回撤绝对值。分母为零时报缺失。另给自相关修正和区块置信区间 |
| 执行 | 单边等效换手为买卖金额合计的一半除以同期平均净值，另列双边、单边买卖、建仓、成交率、现金占用、点差、滑点、影响、参与率、清盘天数。成本占正毛利比例，毛利非正时只列金额及 bp |
| 归因 | 匹配基准差、市场 beta、CAPM 与 FF5 加动量回归截距及不确定性、行业和规模偏离、前 1/5/10 名与最佳月份贡献。风险暴露不自动等于独立 alpha |
| 现实性 | 无杠杆为首要口径。分资金、日历、实际可交易性、固定开支、外汇与压力情景逐项披露。样本量不足则拒绝排名 |

代码映射见 [行情](audit/markets.py)、[长窗检查](audit/history.py)、[市场时钟](audit/calendars.py)、[日周月复核](audit/cadence.py)、[SEC](audit/filings.py)、[基金持仓](audit/holdings.py)、[东证](audit/japan.py)、[实际价差](audit/spreads.py)、[静态费用](audit/costs.py)。重新获取方法见 [README](README.md)。
