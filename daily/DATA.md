# 数据来源、可用时点与交易条件

**截至 2026-12-31**　[结论和实测](RESULTS.md) · [候选方案](RESEARCH.md) · [复现步骤](README.md)

当前能低成本核对成交日历、披露时差、持有数量、部分价格和公司行为。尚未取得足以覆盖整个研究期的可成交开盘价、历史美股证券主表和完整退市对价。**首轮支出为零。** 实测、阅读供应商说明、待验收是三个不同状态。没有把供应商宣称的完整性当作实测结果。

**本页索引**　[1 实际输入](#1-本轮用到什么) · [2 采购取舍](#2-美股数据采购的实际取舍) · [3 海外市场](#3-美国以外的股票市场) · [4 历史版本](#4-应怎样保存历史信息) · [5 委托与资金](#5-成交与资金账的最低要求) · [6 验收条件](#6-进入正式回测的条件)

| 要查的资料 | 重点核验 |
|---|---|
| 下一条行情源能否使用 | [免费账户](#免费账户能否支持收盘后决策) · [付费字段与限制](#sharadar-的具体核验卡) · [竞价成交](#代码目录分钟线和开盘成交) · [验收小样](#替换数据源时先检查哪些样本) |
| 价格和信号怎样分开 | [同指数 ETF](#两只宽基基金的价格与成交量) · [分派和再投资](#再投资计划的份额与金额) · [个股的连续覆盖](#监管记录的个股价格覆盖) · [退市和合并](#退市文件的类别与时钟) |
| 要怎样控制历史版本 | [会计比较数据](#同期比较值和原始版本) · [资产与租赁](#企业资产增长与租赁列报) · [信息截点](#哪个时间控制一条记录能否读取) · [公告原文](#公告阅读实验单独留存的-178-个输入) |
| 现金能否支持计划 | [卖出后可用款](#卖出到买入的日期检验) · [短债](#短期国库券怎样成为真实的对照) · [账户守恒](#虚构回执的账务验收) · [零股和竞价](#为什么碎股和竞价需要两套成交假设) |
| 换市场时要重查什么 | [账户资格](#个人账户要按身份与产品逐层核实) · [日本](#日本数据的关键陷阱) · [澳大利亚](#澳洲新仓门槛与汇率) · [欧洲](#欧洲监管数据的三个时钟) · [税](#证券交易税按工具和日期判断) · [汇率](#汇率的来源与时钟) |
| 怎样解释和核对结果 | [去重与指纹](#原始文件如何去重和复核) · [市场风险](#公开市场风险指标的计算口径) · [因子归因](#因子归因怎样处理基准差) · [购买力](#市场长期亏损与购买力) · [资料来源](#如何核对论文市场规则和数据说明) |

## 1. 本轮用到什么

[主清单](evidence/round1.json)逐文件记录来源、UTC 获取时间、字节数、SHA-256，以及汇总检查。637 个输入，806,807,273 字节。另有[同期 EPS 版本实验](#同期比较值和原始版本)、[178 个公告实验对象](#公告阅读实验单独留存的-178-个输入)、[244 个其他财报季输入](#另两个财报季与引用核对)、[158 个补读试验输入](#只补读规则放弃的公告)、[21 个持仓核对对象](#加拿大与美国持仓复核的独立清单)、[95 个招募书核对对象](#基金历史回报的两个披露年度)、[404 个退市核对输入](#退市文件的类别与时钟)、[2 个物价指数输入](#市场长期亏损与购买力)、[241 个日历补充输入](#卖出到买入的日期检验)、[11 个日本变更核验输入](#日本交易单位的历史变更)、[1 个日风险输入](#市场风险预测的输入与损失)、[40 个行业变更输入](#行业变更和实物分配)、[122 个持股申报输入](#董事和高管买入的公开记录)、[145 个澳元核对输入](#澳洲新仓门槛与汇率)与[2 份日元换算输入](#日本股票与日元的换算)。[11 个执行报告的索引](evidence/execution_sources.json)，仅供本地核对。来源网站若更新，即使路径不变，结果也需要重新比较。获取时间是本次研究的下载时间，不能据此推断历史公开时间。

| 来源与状态 | 能回答的问题 | 使用界限 |
|---|---|---|
| 已核验 [EDGAR 主索引](https://www.sec.gov/Archives/edgar/full-index/2019/QTR1/master.zip)、[季包](https://www.sec.gov/files/dera/data/financial-statement-data-sets/2019q1.zip)、[API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)、[10-K 索引实例](https://www.sec.gov/Archives/edgar/data/789019/000119312516662209/0001193125-16-662209-index.html) | 申报何时被接收，季包遗漏了哪些类别，同一财年如何出现不同版本 | 身份键为 CIK、accession、表单。CIK 指申报主体，无法直接标识普通股或股类。更正件不覆盖旧文件 |
| 已核验 [SEC N-PORT](https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets)、[表单](https://www.sec.gov/files/formn-port.pdf)、[公开样本](https://www.sec.gov/Archives/edgar/data/884394/000175272419166260/primary_doc.xml) | 公开基金历史持仓、股数与估值、ISIN 缺失、申报滞后 | 用 `repPdDate` 识别报告日，`repPdEnd` 是财年末。系列与份额类别分开。只按当时已公开的记录作预测。另有 [13F](https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets)，其申报实体、资产范围和时效不同 |
| 已核验[SEC 基金历史名册](https://www.sec.gov/data-research/sec-markets-data/investment-company-series-class-information)和[2019 年快照](https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2019.csv)中的九个组合，另取九份 11 月底申报 | 核对 CIK、系列、份额、估值、数量、币种和受理时间，比较八个市场的单位约束 | 2,274 条入选记录不能当作全部可交易股票。未核当地交易所、实际交易单位和原始竞价。币种节点可分直接美元和 `currencyConditional` 两种 |
| 已核验 [ESMA Registers](https://www.esma.europa.eu/publications-and-data/databases-and-registers)共 18 份输入 | 证券与场所的历史关系、监管流动性统计的版本、暂停或移除的通知 | 公开资料经本项目汇总转换。每次修订按可用时点另存，不能据此推断个人在某个板块可成交 |
| 已核验 2019–2021 年[三次登记名册](https://www.sec.gov/data-research/sec-markets-data/investment-company-series-class-information)、5 只动量基金的 11 份原始 N-PORT、两份更正、另查 7 份 [N-CEN](https://www.sec.gov/files/formn-cen.pdf) | 追踪类别变化、清算与换股。按 [N-PORT 第 C.2 项](https://www.sec.gov/files/formn-port.pdf)核对数量、估值和净资产占比。按 N-CEN C.16 和 C.19 计算基金申报佣金占月均净资产比例 | 申报更新可能慢于换股和终止。股票持仓数量及公允估值可对账，不得用表内申报权重代替自行校验。经纪佣金未含全部冲击。机构费率不能当个人费率 |
| 已核验三份 2019 年末 [13F 原始文件](https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets)、封面和明细 | 用持仓价值与股数独立核对当日估值。以[旧表千美元、新表美元](https://www.sec.gov/rules-regulations/staff-guidance/division-investment-management-frequently-asked-questions/frequently-asked-questions-about-form-13f)分别处理取整。会出现不同口径、期权、同股多行与申报滞后 | 用于复核，不作成交价。季度后可见。排除期权和以本金计量的记录。禁止将稀疏申报充当当日持仓范围 |
| 已核验 [GCI 换股条款](https://www.sec.gov/Archives/edgar/data/1635718/000119312519213237/d757688dex21.htm)、[Hertz 确认令](https://www.sec.gov/Archives/edgar/data/1657853/000110465921081986/tm2119738d1_ex99-1.htm)及[持股变动日索引](https://www.sec.gov/Archives/edgar/daily-index/2021/QTR3/master.20210702.idx)等 | 五宗旧股退出、一次权利终止的报告期与受理时刻。按交易行区分已归属股份、新股、付费认购、权证及到期日脚注 | 交易所交易日、申报受理日和权益分配日分开，登记股东不等于最终受益人。Form 4 只核对特定事件，不能代替零售账户分配通知和实际可用余额 |
| 已核验 [SEC MIDAS](https://www.sec.gov/data-research/sec-markets-data/marketstructuredata-security)、[统计定义](https://www.sec.gov/marketstructure/mar_methodology.html)及[同季退市索引](https://www.sec.gov/Archives/edgar/full-index/2019/QTR4/master.zip) | 2019 年第四季度 64 日的历史代码变动与重复，按交易所和发行人区分 25-NSE，核对 GCI 代码继承 | 名册有滞后，覆盖时段排除开盘初期。代码可复用，成交字段有范围差异，不能替代可交易股票池和全市场成交额 |
| 已核验四起 [现金并购](https://www.sec.gov/Archives/edgar/data/1271024/000110465916161289/a16-22816_18k.htm)、[混合对价](https://www.sec.gov/Archives/edgar/data/816284/000110465919065939/tm1923405d1_8k.htm)、[旧股注销](https://www.sec.gov/Archives/edgar/data/1166126/000119312521023867/d123081d8k.htm)、[重整](https://www.sec.gov/Archives/edgar/data/1657853/000110465921089858/tm2121430d1_8k.htm) | 检查退出对价是否拆成现金、继承证券和附条件权利 | 8-K、Form 25、收购方与代理人公告分工不同。确认条款后还要查交易截止、选择期限、换股比例、到账和零股补偿 |
| 已核验 [LEAN 代码库日线样本](https://github.com/QuantConnect/Lean/tree/ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827/Data/equity/usa)、[State Street SPY](https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy) 与[分派表](https://www.ssga.com/us/en/intermediary/resources/documents/etf-dividend-distributions)、[Apple](https://investor.apple.com/dividend-history/default.aspx) | 1998 至 2021 年一季度的日历和公司行为核查，另查 2019 年与发行人记录及票据日历的差异 | 基金净值不同于交易价。开源代码许可不必然覆盖行情的再分发。日线与分红核对还未覆盖完整样本期。[Invesco QQQ](https://www.invesco.com/qqq-etf/en/home.html)仅查资料，需补全分红与公司行为 |
| 已核验 [2020 年份额名册](https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2020.csv)、[投资目标变更](https://www.sec.gov/Archives/edgar/data/1064642/000119312519317490/d827180d497.htm)、[交易代码变更](https://www.sec.gov/Archives/edgar/data/1064642/000119312525245123/d272135d497.htm)和两份净值历史 | 以 `S000006983` 和 `C000019036` 定位同一系列、同一类别，独立记录代码和所跟踪指数的生效期。五个季末对 [2020 年 3 月](https://www.sec.gov/Archives/edgar/data/1064642/000175272420111552/primary_doc.xml)、[6 月](https://www.sec.gov/Archives/edgar/data/1064642/000175272420177282/primary_doc.xml)、[9 月](https://www.sec.gov/Archives/edgar/data/1064642/000175272420251343/primary_doc.xml)、[12 月](https://www.sec.gov/Archives/edgar/data/1064642/000175272421043826/primary_doc.xml)、[2021 年 3 月](https://www.sec.gov/Archives/edgar/data/1064642/000175272421119066/primary_doc.xml)的净资产 | 当前代码可用于寻找旧记录，交易时只能用当时有效代码。相同发行人的表和申报共享上游，不能据此推断成交折溢价 |
| 已核验 [SPY 早期年报](https://www.sec.gov/Archives/edgar/data/884394/000095013500005227/b37488ssn-30d.txt)、[更正件](https://www.sec.gov/Archives/edgar/data/884394/000095013505000099/b52997nanv30dza.txt)、[近期样本](https://www.sec.gov/Archives/edgar/data/884394/000119312520305082/d72640dn30d.htm)与各自 EDGAR 表头 | 23 份报告与 23 份索引。以封面及财务摘要核对申报期，按每单位总分派而非仅一行净收入对账。保留重复列、原件和更正件 | 后续年报只能事后核对。实际分派、实时可见性与付款日须另查。不同报告并不保证独立数据源 |
| 已核验 [美国财政部](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2019/all?type=daily_treasury_bill_rates&field_tdr_date_value=2019&page&_format=csv)、[FRED DTB3](https://fred.stlouisfed.org/series/DTB3)、[H.10 日元](https://www.federalreserve.gov/releases/h10/20191223/) | 独立检查日历、报价单位与汇率发布时间 | DTB3 是年化贴现报价，须处理债券期限、日计数、再投资和买卖成本。H.10 是参考值，未含银行点差 |
| 已核验 [交易日历项目](https://github.com/gerrymanoim/exchange_calendars/tree/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources)、[纽交所 2019 公告](https://ir.theice.com/press/news-details/2018/NYSE-Group-Announces-2019-2020-and-2021-Holiday-and-Early-Closings-Calendar/default.aspx)、[内阁府](https://www8.cao.go.jp/chosei/shukujitsu/syukujitsu.csv)、[JPX 月报](https://www.jpx.co.jp/english/markets/statistics-equities/price/00-archives-07.html)和[市场总表](https://www.jpx.co.jp/english/markets/statistics-equities/monthly/b5b4pj0000039dz7-att/01_sokatu1912.pdf) | 交易日重合、夏令时、半日市、跨国信号时差、日本整手约束 | 项目测试文件的年份覆盖不同，历史运行须换成逐市场核实的完整日历。证券交易时间、外汇与银行结算日历分设 |
| 本地核验 [旧版 605](https://www.nyse.com/trade/reports/rule-605/archive) 与 [新版 605](https://www.nyse.com/trade/reports/rule-605) | 有效价差单位和订单规模差异、修订风险 | [规则说明](https://www.sec.gov/files/rules/final/2024/34-99679.pdf)和[格式](https://www.sec.gov/files/rules/sro/nms/2025/34-103939-appendix.pdf)决定可比较的字段。只能在许可范围内处理。报告不能解决指定开盘成交问题 |
| 已核验 [French 美国历次档案](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_factors_archive.html)、[日本日动量文件](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Japan_Mom_Factor_Daily_CSV.zip) | 版本漂移，因子日期与实际交易日错位 | 历史档案用于研究校验。全市场因子收益不代表小账户可复制。当前档案不能直接做历史择时输入 |

### 原始文件如何去重和复核

主清单和二十二组附加实验的 2,609 条来源记录指向 2,561 个不同网址。按内容指纹去重为 2,548 份原文件，共 3,538,770,944 字节。主清单的 637 个键中有 626 份不同内容，例如不同提交的同一证券样例可以逐字节相同。相同内容不表示同一可用日期，多个网址也不表示多份独立证据。复算时保留每条来源、日期、版本和用途。

[离线清点程序](audit/inventory.py)只查固定清单的内容、大小和完整性。跨组的日历、持仓、报告和年度文件只在总数中计一次。原缓存核实 2,548 份，独立复取目录找到 2,402 份相同内容。其余 146 份均为 H.10 周报。仅在临时副本剔除样式和脚本引用中的动态标识后，146 份逐字节相同。所有计算字段和汇总一致，原始指纹仍分别记录。另两季公告复核、补读实验、交收日历和日本单位变更所需的新文件都与原始指纹一致。对外部材料的引用、两份产品目录、一个文献录用稿以及 11 份本地执行报告另列，不与这批原文件混计。只得到清单并不授权复制或重新发布原件。

**最少输入复核。** 为每个主题各建空目录，只放该组已核实的输入，分别离线复算。三十六个补充模块均得到原结果。整股预算 22 份，公告识别和时钟 179 份，市场回报与购买力 10 份，分派再投资 11 份，退市 407 份，两个年度间的份额跟踪 2 份，另加登记名册后 5 份，持仓交叉核对 31 份，基金招募书 95 份，卖款时钟 324 份，行业基金 10 份，另两季公告 245 份，原文位置复核 72 份，日本交易单位 11 份，日风险估计 2 份，行业变更 41 份，新来源样本 6 份，董事与高管申报 125 份，澳元与持仓门槛 149 份，EPS 跨年度比较 4 份，EPS 原件核对 89 份，持仓频率 34 份，公开组合 28 份，格式与版本复查 45 份，资产增长 4 份，年报日期 125 份，同指数基金 43 份，个股价格覆盖 53 份，开盘限价 6 份，三十仓成交量 45 份，市场风险指标 4 份，日元换算 4 份，因子归因 16 份，公告补读 159 份，分派股数 4 份，周报原始指纹 146 份。该测试验证最少输入能否运行，不能证明原版可再次下载。

### 同一周报为什么有不同指纹

**原版、复取版和计算值分开核对。** [事后登记的差异范围](https://github.com/codersusu/ai-equity-trade/commit/17115ec8ead0ce24a435f15d56a763d43db577e3)只涉及主清单用的 3 份 H.10 周报，以及澳元检查用的 144 份周报。2019 年 11 月 25 日的同一网址两边各取一次，所以是 146 个原件和 147 次复取。复取版文件指纹有 147 个，两次取得的共享周报也有差别。不同网址数和原件数不变。

[逐份核对](audit/retrieval.py)先验证每份文件自身的完整指纹和字节数，再检查紧邻页头结束标记的一对固定样式和脚本引用。仅当结构、路径、标记个数和格式准确对应，而且两处八字符标识彼此相同时，才在内存临时副本遮掉这两个标识。即使只是换行、时间、脚本路径或一个价格字符变化，都会要求另查。无法据此确定是发布者还是获取过程引入了标识。

[首轮记录](evidence/retrieval.json)保存原指纹、限定处理后的指纹、每次复取的完整指纹。所有 147 次复取都只有这两处标识不同。另用[合成反例](tests/test_retrieval.py)确认同大小但汇率数字变化、样式路径变化、额外标记、错误引用和损坏文件都会失败。严格入口继续只接受原件。这个[附加检查](README.md#换了版本的周报能否复核)不证明其他文件内容，也不证明汇率正确、当时能取得或可按该价格换汇。

### 公开动量研究组合的 12 个文件

[美国动量定义](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_mom_factor.html)、[国际分组定义](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/six_portfolios_momentum_developed.html)与[国际多空定义](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_developed_mom.html)有不同断点。每个地区依次查当月六个按市值加权组合、动量因子、市场因子及无风险利率。不加载等权表、年度表或每日表。数字以百分数表示，乘 100 转为基点。文件头所列数据库版本均为 202610，美国 CRSP，另三组 Bloomberg。仅截取 2000-01 到 2011-12 的第一个月度数据块，见[登记](spec/factor_audit.json)和[解析器](audit/factor_audit.py)。

| 地区 | 六组 | 因子 | 市场与短票 |
|---|---|---|---|
| 美国 | [规模 × 过去收益](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/6_Portfolios_ME_Prior_12_2_CSV.zip) | [Mom](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Momentum_Factor_CSV.zip) | [三因子](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip) |
| 日本 | [规模 × 过去收益](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Japan_6_Portfolios_ME_Prior_12_2_CSV.zip) | [WML](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Japan_Mom_Factor_CSV.zip) | [三因子](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Japan_3_Factors_CSV.zip) |
| 欧洲 | [规模 × 过去收益](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Europe_6_Portfolios_ME_Prior_12_2_CSV.zip) | [WML](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Europe_Mom_Factor_CSV.zip) | [三因子](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Europe_3_Factors_CSV.zip) |
| 亚太除日本 | [规模 × 过去收益](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Asia_Pacific_ex_Japan_6_Portfolios_ME_Prior_12_2_CSV.zip) | [WML](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Asia_Pacific_ex_Japan_MOM_Factor_CSV.zip) | [三因子](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Asia_Pacific_ex_Japan_3_Factors_CSV.zip) |

原文件会更新，保留指纹，禁止用来还原当时可见信号。用欧、日、亚太除日本的美元合计组合时，汇兑与当地收益可能交织。国际规模组按当地市值总额划分，大盘覆盖约 90% 市值。美国使用 NYSE 市值中位数分组。动量断点分别基于地区大股票和 NYSE 股票过去 2–12 个月收益的第 30 和 70 百分位。两者都与拟议 B0 可交易池不同。

### 公开市场风险指标的计算口径

[范围](spec/market_score.json)只用上表四个市场和短票文件，合计 28,292 字节。取整年连续月份，市场为同表的 Mkt−RF 加 RF。各用原表 RF 作月度现金对照，1995 年 4 月美国文件报 44 bp，其余三份为 45 bp，其他共同月份一致。短票序列不代表个人可得利息。四个市场共同区间最深回撤及恢复逐项与[早先计算](evidence/market_horizons.json)一致。用另一实现以对数累加、卷积和独立日期索引复核 891 个数值、计数与日期。

- 全部是整月，从上月末的单位基数开始。连续 `n` 月的总增长倍数取 `12/n` 次幂再减一。正式账户的实际日数口径另列。最深回撤的峰值包括初始端点。Calmar 分母取最大回撤深度的绝对值。
- 以同月简单收益减短票得到 `x`。Sharpe 为 `mean(x) × √12 / sd(x)`，分母为样本标准差。Sortino 将分母换作 `√mean(min(x,0)²)`，全部月份都进分母。分母为零时报空值。
- 参考 [Lo 2002 的摘要](https://rpc.cfainstitute.org/research/financial-analysts-journal/2002/the-statistics-of-sharpe-ratios)对跨期换算的提醒，另将 Sharpe 除以 `√[1 + 2Σ(1−k/12)ρ(k)]`，滞后 `k` 从 1 到 11。相关项用全样本去均值、仅重合期乘积之和除以全样本中心平方和。这个敏感值考虑平稳假设下十二个月超额收益之和的方差，不是复利收益的定理，也未处理所有非平稳性。
- 月度历史预期损失采用 [Acerbi 与 Tasche 的积分定义，式 3.3](https://arxiv.org/pdf/cond-mat/0104295)。各月份等权，从最低收益开始取恰好 5% 和 1% 的权重，边界观测按比例计，最后取负号。另查共同下跌用美国最低 13 个月，按收益升序、同值取较早月。条件计数与尾部均值的边界权重不同。

### 日本股票与日元的换算

[事前范围](spec/yen_translation.json)在看到日本组合的美元结果以后登记。只重新表示同一笔财富的计价单位。比较用的 13 个月沿用此前美元美国市场的日期，全年划分也不动。另取 2 份汇率文件，连同已有 2 份市场文件共 1,537,444 字节。

- [French 地区组合说明](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_developed.html)写明收益为美元计价、包含股息和资本利得、简单收益。不能把称作 Japan 的数字当作日元收益。
- 美联储理事会发布的 [H.10 日元口径，经 FRED 提供](https://fred.stlouisfed.org/series/DEXJPUS)是纽约中午每美元对应多少日元。[DEXJPUS 固定日期下载](https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXJPUS&cosd=1990-12-01&coed=2011-12-31)从 1990 年 12 月至 2011 年 12 月，5,500 个工作日标签中有 197 个空值。253 个月取各月最后一个有值的日期，其中 77 个不同于日历月末，最远相差 3 天。另取每月倒数第二个有效日期。都不能当作交易当天已经公开或可以成交的价格。
- [欧洲央行日值](https://data-api.ecb.europa.eu/service/data/EXR/D.JPY+USD.EUR.SP00.A?startPeriod=1999-01-01&endPeriod=2011-12-31&format=csvdata)按[参考汇率定义](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html)，用同一天每欧元的日元数除以美元数。1999 年起 156 个月，每币种 3,390 个标签，59 个 H 标记留空。两边必须同时有值。用于 2000–2011 年的 144 次变动，包含 1999 年 12 月的初始水平。交叉汇率和收益换算均由本研究计算，见 [ECB 使用条件](https://www.ecb.europa.eu/services/disclaimer/html/index.en.html)。
- 设 `q` 为每美元的日元数，`u` 为日本市场原报美元总增长倍数。日元换算为 `j = u × q末 / q初`，日元对美元的升值倍数为 `c = q初 / q末`。每月和全期按原精度核验 `j × c = u`。年化简单收益相加还要计入乘积项。换算前后各用自己的财富高点取月末回撤。不混用美元短票和日元收益。
- [读数核对](audit/yen_inputs.py)拒绝币种、状态、位数、日历和重复键异常。若月内不足两条有效记录，停止计算。[复算](audit/yen_translation.py)用有理数比对正负。另用独立的累计财富路径先换计价单位再取环比，核对 196 项结果。代码与[结果文件](evidence/yen_translation.json)不包含原始逐日汇率。

东京收盘、纽约中午、欧洲报价的时间均不相同，币种、市场、观察时钟不能互相代替。上述步骤不能精确还原原始股票逐笔的日元收益。研究可投资的外汇对冲还需独立列出对冲工具、远期点、滚动、利差、点差、税费及保证金。

### 估值、营业盈利和投资组合

在上面 12 份月度资料外，再固定 16 份。首先读取 2000 年 1 月至 2011 年 12 月每个文件的首个月度市值加权或因子区块。程序到期即停，后续月份、等权和年度行均不参与。各地用美元计价并含分红。选样不等于面向个人投资者、可无摩擦执行的股票池。

| 研究分组 ZIP | 账面市值比 | 营业盈利 | 资产增长 | 五因子 |
|---|---|---|---|---|
| 美国 | [B/M](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/6_Portfolios_2x3_CSV.zip) | [OP](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/6_Portfolios_ME_OP_2x3_CSV.zip) | [Inv](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/6_Portfolios_ME_INV_2x3_CSV.zip) | [FF5](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_5_Factors_2x3_CSV.zip) |
| 日本 | [B/M](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Japan_6_Portfolios_ME_BE-ME_CSV.zip) | [OP](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Japan_6_Portfolios_ME_OP_CSV.zip) | [Inv](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Japan_6_Portfolios_ME_INV_CSV.zip) | [FF5](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Japan_5_Factors_CSV.zip) |
| 欧洲 | [B/M](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Europe_6_Portfolios_ME_BE-ME_CSV.zip) | [OP](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Europe_6_Portfolios_ME_OP_CSV.zip) | [Inv](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Europe_6_Portfolios_ME_INV_CSV.zip) | [FF5](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Europe_5_Factors_CSV.zip) |
| 亚太除日本 | [B/M](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Asia_Pacific_ex_Japan_6_Portfolios_ME_BE-ME_CSV.zip) | [OP](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Asia_Pacific_ex_Japan_6_Portfolios_ME_OP_CSV.zip) | [Inv](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Asia_Pacific_ex_Japan_6_Portfolios_ME_INV_CSV.zip) | [FF5](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Asia_Pacific_ex_Japan_5_Factors_CSV.zip) |

- 美国按照 NYSE 规模中位数及特征的 30%、70% 分位划分。看 [B/M](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/six_portfolios.html)、[OP](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/six_portfolios_me_op.html)、[Inv](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/six_portfolios_me_inv.html) 和[五因子](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_5_factors_2x3.html)的具体入选条件。每年 6 月形成组合。B/M 用上个自然年内结束的财年账面值与上年 12 月市值。Inv 用前两个财年总资产差除以较早一年的总资产。资本支出不能替代这一比率。
- OP 分子为营收减销货成本、利息和销售一般管理费用。入选时要求营收与至少一项相关开支可得，不据此自行把其余空值改为零。[资料库变更记录](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html)说明从 2018 年 8 月起分母纳入少数股东权益。部分分组说明和文件开头只写账面权益。核对时保留该差异，避免把毛利润除总资产或其他盈利指标当作同一排序。
- 海外分区以当地总市值累计前 90% 作为大盘组，并从大盘组求特征分位。比较[国际五因子](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_5developed.html)与[估值](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/six_portfolios_developed.html)、[营业盈利](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/six_portfolios_profitability_developed.html)和[资产增长](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/six_portfolios_investment_developed.html)分组的要求。五因子说明对规模和三个基本面因子列出上年 12 月与当年 6 月市值，单独 OP、Inv 分组说明只列当年 6 月。这是待查的选样差异，无法从文档确认代码或归因。
- 以两个规模组中有利端减另一端的月收益差简单平均，分别核对 HML、RMW、CMA 和动量。三个基本面有利端分别为高、高、低。比较共同的市场、无风险利率、HML，不要求三因子与五因子的 SMB 相同。用原三因子市场超额加同文件 RF 为主。处理顺序、容差和列名详见[原假设](spec/published_styles.json)、[源文件索引与结果](evidence/published_styles.json)。
- 复核另用 9 份同版 TXT 和 4 份美国历史五因子 CSV。分别对照 2020、2021、2024、2025 年 8 月的[三因子档案](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_factors_archive.html)与[五因子档案](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_5_factors_2x3_archive.html)，按该年 7 月底稿版本配对。45 个所需对象包括前述 28 份、4 份已备历史三因子和新取的 13 份。复核区间不变。不同格式的同源文件只能查数值和解析，无法证明底层公司数据无误。[逐项核对](evidence/style_discrepancies.json) · [影响](RESULTS.md#价值和动量能分散多少风险)

### 因子归因怎样处理基准差

[归因范围](spec/style_loadings.json)在看过公开组合的简单差后、做回归前登记。沿用动量的 12 个原件及[公开风格组合](evidence/published_styles.json)中的 4 份五因子文件，合计 284,588 字节。所有列限同月 2000-01 至 2011-12，按原精度换算为月度基点。地区市场、短票与因子使用同一个文件的定义，五因子版的规模项与三因子版有区别。其他原始分组和因子间[已知差异](RESULTS.md#价值和动量能分散多少风险)不通过回填消除，统一用发布者公布的因子。

- **问题一。** 用大盘赢家减短票做左侧变量，解释比当地股票市场多或少的回报。差值均值等于截距加 `(市场系数 − 1) × 市场超短票均值`，再加其他各系数乘对应均值。扣除 1 可以避免将基准本来就有的市场回报算成增量。
- **问题二。** 改用大盘赢家减同一规模中间组。两边已相减，不再扣短票，市场系数也不再扣 1。该差值只用于归因，账户不做空。
- **对照。** 每题做市场、三因子、三因子加动量、五因子、五因子加动量，另把最后一组的动量改为小盘赢家减小盘输家。公布动量含左侧相同的大盘赢家成分。替代值不直接含这部分，同时会改变资产、波动和噪声。
- **计算。** 含常数的普通最小二乘，检查满秩与残差正交。[程序](audit/style_loadings.py)用 QR 分解，取将观测映射至截距的权数逐项乘残差。对所得序列取未修正的 [Newey–West](https://ideas.repec.org/a/ecm/emetrp/v55y1987i3p703-08.html) 三角权重协方差和，分别截到 5 与 12 阶。报告的参考带为截距加减 1.96 倍的 5 阶标准误，只针对给定方程，不是同时覆盖的区间。残差标准差按 `n−1` 作分母。
- **复核。** 4 地 × 2 个问题 × 6 种方程 × 3 段，共 144 次。主期的五因子加动量再逐年删去一次，共 96 次。用另一套解析与 statsmodels 0.14.6 的 OLS、`cov_hac(use_correction=False)` 核对 3,944 项，误差在保存精度内。复跑正式程序只依赖仓库列明的软件。[明细](evidence/style_loadings.json)保留全部结果与输入指纹。

### 市场长期亏损与购买力

[预定范围](spec/market_horizons.json)与[汇总结果](RESULTS.md#账户回本时购买力也回来了吗)。市场数据使用上表四份三因子月表和美国 [2020](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/Historical_Archives/08%202020%20Update/ftp/F-F_Research_Data_Factors_CSV.zip)、[2021](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/Historical_Archives/08%202021%20Update/ftp/F-F_Research_Data_Factors_CSV.zip)、[2024](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/Historical_Archives/08%202024%20Update/ftp/F-F_Research_Data_Factors_CSV.zip)、[2025](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/Historical_Archives/08%202025%20Update/ftp/F-F_Research_Data_Factors_CSV.zip) 年档案。[美国定义](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_factors.html)和[国际定义](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_3developed.html)都用各自的 `Mkt-RF + RF`，保留每月两个字段的原始精度。[资料库许可和定义变化](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html)允许发布学术式汇总，禁止再分发原始序列。2025 年起美国月收益改用 CIZ，分红再投资时点和复合方式改变。新的历史数据不能当作过去已经可见的数据。

- **购买力。** 美国劳工统计局 [CPI-U 全部项目](https://download.bls.gov/pub/time.series/cu/) `CUUR0000SA0`，美国城市平均、未经季调、1982–1984 为 100。忽略年均 `M13`。与圣路易斯联储 [FRED CPIAUCNS](https://fred.stlouisfed.org/series/CPIAUCNS) 经另一个通道复取的 1926 年 6 月至 2011 年 12 月 1,027 个数字逐个吻合。二者源头相同。[BLS 口径](https://www.bls.gov/cpi/questions-and-answers.htm)代表消费篮子，不代表具体投资人的通胀。[使用说明](https://www.bls.gov/bls/linksite.htm)与[两个原件的指纹](evidence/market_horizons.json)单列。只用于事后购买力核算。
- **日期和数值。** [解析](audit/market_inputs.py)到 2011 年 12 月即停止读取市场回报。前一月为起点。`h` 个月名义倍率为每月市场总倍率乘积，实际倍率另乘起点 CPI 除以终点 CPI。此处按完整月数年化，指数 `12/h`。比较名义、实际和短票的大小用整数基点和千分位 CPI 交叉相乘。滚动起点每次移一个月，非重叠敏感性从首月起每次移十年。原始两个字段各取半个基点向同一方向扰动，逐月重复，检查结果是否可能跨越边界。没有建立概率分布。
- **回撤。** 各序列独立确定前高，持平也算恢复。最深谷底若并列取第一次，高点若相等取谷前最近一次。按峰至恢复的日历月数统计，期末仍未恢复时给出持续时间下限。年末抽样不改变年内复合收益，只改变看见的高低点。没有将研究序列当作可交易资产或把月度风险当作每日风险。

### 市场风险预测的输入与损失

- [日汇总 ZIP](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_daily_CSV.zip)此前已取得，使用 CRSP 202610 标记版，单独记录 178,487 字节与指纹。[资料口径](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_factors.html)给美国股票的研究市场组合。取 `Mkt-RF + RF` 两个百分数相加再转为基点，保留舍入和零值。1998–2011 年与[交易日样例](https://raw.githubusercontent.com/gerrymanoim/exchange_calendars/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources/xnys.csv)严格对齐 3,523 行。只读此区间的金额，未用 2012 年以后的结果选模型。该日线使用后来发布的修订数据，不能保证在前一日收盘后及时取得。不能借此计算实盘交易。
- [预先定义](spec/risk_refresh.json)次日涨跌平方为 `y`，预测的条件二阶矩为 `f > 0`，拟合期均值为 `B`。主损失 `log(f/B) + y/f`，次损失 `((y−f)/B)²`，分别逐日算后再平均。前者在给定已有信息时，期望损失对 `f` 的导数为 `(f − E[y]) / f²`，最小点就是条件二阶矩。按固定均值归一化，也能处理评分期内涨跌为零的 8 天。这里没有扣去条件均值平方，也未直接观测盘中方差。
- [日历与拟合程序](audit/risk_refresh.py)把 1998 年起头 63 日均方作为平滑初值，以[指数加权法](https://arch.readthedocs.io/en/latest/univariate/generated/arch.univariate.EWMAVariance.html)滚动。周按 ISO 年周，月按自然月，用当期开始前最后一个交易日的估计。两个监督模型取最近 1、5、22 个交易日涨跌平方均值加 1 后的自然对数，第四项为最近 1 日指标乘下跌标记。只在训练期按列标准化。`f = B × exp(截距 + 系数与标准化特征的内积)`。最小化平均主损失加斜率平方和的 0.05 倍。截距免罚，参数不搜索。12 月不用于训练，允许更新已知特征。试评时不重估系数。
- [滞后检查](audit/risk_delay.py)中，前天收盘为止的估计为 `g`，昨天涨跌平方为 `x`，按 `a = 0.94 + 0.06 × x/g` 更新为 `f = a × g`。新减旧的分差为 `log(a) + y/g × (1/a − 1)`。前项是估计水平变化，后项还取决于实际变动。每组贡献取组内差值之和除以 1,511。事后极值按绝对变动、涨跌方向或分差选取，同值取较早。绝不把事后切片用作交易条件。
- 单元测试改写未来观测，逐项检查已有预测不变。另用 pandas 的指数加权与周月分组、SciPy 独立解一阶条件，复核两个模型的系数、九组评分、十二个差值的逐年和剔除结果、九项事后分解及各年最大差值。独立复取指纹相同。第二套算法共用同一事后版数据，不能消除修订偏差和危机集中，也不构成对交易可行性的验证。

### 企业资产增长与租赁列报

[SEC 财务报表汇编](https://www.sec.gov/dera/data/financial-statement-data-sets)四个 ZIP 分别为[2018 年第一季](https://www.sec.gov/files/dera/data/financial-statement-data-sets/2018q1.zip)、[2019 年第一季](https://www.sec.gov/files/dera/data/financial-statement-data-sets/2019q1.zip)、[2020 年第一季](https://www.sec.gov/files/dera/data/financial-statement-data-sets/2020q1.zip)、[2021 年第一季](https://www.sec.gov/files/dera/data/financial-statement-data-sets/2021q1.zip)。新增两侧文件，复用中间两季。每季各自按下节的年度资格筛选，报告期月末标签取前一自然年 12 月。按 CIK 追踪年报，无证券交易资格含义。留存汇编中的 FY 标签与报告原件的冲突。

- 取 `Assets` 及[美国会计分类表](https://xbrl.fasb.org/us-gaap/2019/elts/us-gaap-2019-01-31.xsd)中的 `OperatingLeaseRightOfUseAsset`。只接受 PRE 主资产负债表、非括号披露、标准 US GAAP、美元、时点、无分部和共同申报人的唯一非空数字。总资产 A 和上年比较数 B 需为正。经营租赁使用权资产 U、V 需非负且各自小于同日总资产。零保留原意，不用空值替代。`NUM` 有值也可能来自另一张表，`PRE` 的标签存在不能证明每个数来自表内同一行。
- 当期报告增长为 `A/B − 1`，另检查分母换作上年原报。比较 `(A−U)/B − 1` 与有两项显式余额时的 `(A−U)/(B−V) − 1`。先在汇编月份上计算，不用于选股。用精确比值判正负，并单列等于零的记录。每份变化单独取中位数。把以后才出现的比较栏当作上年原始输入会造成信息泄漏。
- [原始选择](spec/asset_growth.json)固定十六份，[追加规则](spec/asset_dates.json)移除已选后按上年余额分层另取 34 份。124 个新对象包括 50 个披露索引、50 份 XML 和 24 份 HTML，共 253,068,050 字节。日期复查另需主清单中的 2020 年第一季汇编。最初 16 份的金额与抽样结果来自[上一步](evidence/asset_growth.json)。[核读记录](evidence/asset_readings.json)存储规范化文本起点、字符数、片段指纹和判断，供定位复查。程序核对文本位置，解释由阅读者判断。
- 汇编的 `period` 和 `ddate` 均按最近月末标记。12 月 16 日至次年 1 月 15 日对应同一个 12 月月末。原始实例核对 CIK、表格、DEI 年结、金额、货币、上下文和确切日期。每个字段要求唯一日期，先检查期末总资产是否与索引报告期吻合，再分别查每端租赁数与总资产是否同日。原件日期优先。保留 [GP Strategies 年报](https://www.sec.gov/Archives/edgar/data/70415/000007041520000036/gpx-2019123110k.htm)封面为 10-K、XML 财季焦点为 Q4、汇编为 FY 的冲突。
- 抽样的 50 份汇编受理时间均落在整分钟，与索引相差 −29 至 +29 秒。不得用汇编时间推断截点前可用性，索引时间还要加实际传播滞后。文档写的采用日也可能与 XML 日期相差一天。不能据此自动挪动所有日期。
- 汇编与实例均由 SEC 提供，不能替代相互独立的数据源。两季汇编、相邻窗口、重复申报人和补取的原件不算多次独立验证。缺失或相反方向的个案全部留存。[方法](audit/asset_growth.py) · [精确日期](evidence/asset_dates.json) · [结果及个案](RESULTS.md#资产增加是扩张还是年报改了列报方式)

### 毛利和资产的提取范围

- 在两个季度的 [SEC Financial Statement Data Sets](https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets)中，取 `form=10-K`、`fp=FY`、`period` 分别为 20181231 和 20191231 的单主体原报。`nciks=1`，正的 SIC 且非 6000–6999。剩余 CIK 若重复，整组停止使用。近似行业与申报地区不能证明证券资格。两个文件来自 SEC 在 2024 年 12 月重做后的版本，限其渲染为主要财务报表的数字。不能把当前季包当成 2019 年逐日可下载的历史版本。
- [字段说明](https://www.sec.gov/files/financial-statement-data-sets.pdf)与季包内 `readme.htm` 对读。以 `adsh + tag + version` 联接 `PRE` 与 `NUM`。限定非括注展示、US GAAP 标准项、美元、无分部或共同登记人维度。两包都取 `ddate=20181231`。资产负债表 `BS` 的 `Assets` 取 `qtrs=0` 且金额为正。损益表 `IS` 取 `qtrs=4`，区分直接披露 `GrossProfit` 和候选的四种收入、三种成本标签。精确清单见[预定范围](spec/profitability.json)。多个标签即使同数也不自动选一条。原标签有多个金额则报错。缺失不填零。
- 同一期间的次年比较栏仅作修订检测，保留原始分母和不能配对的记录。绝对差用未舍入的原值，超过阈值才计。期间与季度数均为取整标签。跨报表重列还可能改变财务概念、合并范围或实际日期。没有将两包视为同源证券历史。
- 按原先登记的五个互斥组分层，用 `SHA256("R1-gp-v1|" + 原报 accession)` 排序。每组前三家，共 15 家，第一组另取次年原报。对 18 份年报各取索引、实例 XML、正文。见[受理索引](https://www.sec.gov/Archives/edgar/data/729580/000072958019000007/0000729580-19-000007-index.html)、[原始数值](https://www.sec.gov/Archives/edgar/data/729580/000072958019000007/belfb-20181231.xml)、[对应年报](https://www.sec.gov/Archives/edgar/data/729580/000072958019000007/bel10-k.htm)。人工标定列标题、美元单位、报表行与例外条目后，[代码](audit/profit_review.py)复核 2018 年底时点与 1 月 1 日到 12 月 31 日区间、币种、主体和显示数值。其他个案不能套用这些行号。抽查没有代替全期的原始披露校验。

### 基金历史回报的两个披露年度

[SEC 基金风险和回报摘要库](https://www.sec.gov/data-research/sec-markets-data/mutual-fund-prospectus-riskreturn-summary-data-sets)的 [2011 年](https://www.sec.gov/files/dera/data/mutual-fund-prospectus-risk/return-summary-data-sets/2011_rr1.zip)和 [2021 年](https://www.sec.gov/files/dera/data/mutual-fund-prospectus-risk/return-summary-data-sets/2021_rr1.zip)档案，分别对应本次选取的 2010、2020 年末回报。可选清单 [fund_horizons.json](evidence/fund_horizons.json)共 95 个对象，446,885,447 字节。两份年度档案、5 个季度索引、22 份申报各自的索引、XBRL 和正文，另有 11 组历史招募书索引及正文。仅发布指纹、地址、核查输出和复算步骤。登记分成[问题](spec/fund_horizons.json)、[看完字段后的筛选](spec/fund_horizons_selection.json)及[观察汇总后的异常追查](spec/fund_horizons_outliers.json)。没有下载个股或基金行情。

- **计量。** [2001 年标准化税后披露规则](https://www.govinfo.gov/content/pkg/FR-2001-02-05/pdf/01-2063.pdf)、[2009 年招募书与业绩表要求](https://www.govinfo.gov/content/pkg/FR-2009-01-26/pdf/E9-1035.pdf)和 [N-1A 第 4、26 项](https://www.sec.gov/files/form-n-1a.pdf)。使用扣除适用费用、税前、按分派再投及期末可赎回价值计的年均复合总回报。示意公式 `P(1+T)^n=ERV`。考虑适用的最高销售费等，年度柱图口径可不同。只用默认绩效维度的 1、5、10 年数，不以成立以来、税后、比较指数或某个短期收益替代。没有验证每一处费用豁免及其延续、合同外收费、个人税负或可购买性。
- **数据键。** [SEC 字段说明](https://www.sec.gov/dera/data/rr1.pdf)和[分类标准说明](https://xbrl.sec.gov/rr/2010/rr-architecture-2010-02-28.pdf)，对照 [2010](https://xbrl.sec.gov/rr/2010/rr-2010-02-28.xsd)、[2018](https://xbrl.sec.gov/rr/2018/rr-2018-01-31.xsd)、[2021](https://xbrl.sec.gov/rr/2021/rr-2021.xsd) 三版定义。解压流按列名读 `SUB / SCN / TAG / NUM / TXT` 五张表。基金系列、份额、文件、绩效维度分开，`pure` 是无量纲比率，0.50 对应 50%。数值包保留到小数点后四位。额外维度、单位不符、份额身份不唯一、空值、非首选行等按规则隔离。真实份额不同，即使名称相近也不串接。
- **期间。** 申报、接收和招募书年份均须符合，单一注册人，485BPOS 或 497。只有同一系列、同一文件的业绩表标题或说明中出现目标年 12 月 31 日、没有识别到另一个年末，且柱图最新年度标签为同年，才保留。仅识别指定英文及月日在前年在后的数字格式。`ddate` 是取整到最近月末的字段，不能当作此处的回报截止日。在两期默认十年标签中，只有 249/14,156 和 1,108/21,936 条为对应年末。最终代表类别中仅 43/2,321 和 269/4,479 条。标题筛选也会遗漏，不能证明每一行的期间都正确。
- **分母。** 两期分别有 6,964 和 10,674 个合格的申报、系列和文件组合，内含 14,435 与 23,250 个合格份额记录。要求有唯一的一年值，按接收时间、申报号、文件字段取最早一份，再取最小合格份额 ID。每个系列仅计一次，得到 757 和 878 个注册主体的 4,556 和 7,408 个系列。长周期缺值不换份额。中位数按通常定义，上分位数取向上整数秩。另列同一份额三档齐全、同份文件其他类别以及明确标普标签的敏感性。后者限制同一份额或未指定份额，以一年比较标签的识别为准，另两期可能缺失。未按基金类型或资产规模加权。
- **原件。** [核查程序](audit/horizon_review.py)复核 28 个位置、24 对系列与份额。核 XBRL 的维度、单位、文本年末和柱图年份。内嵌表用目标字段和上下文定位，再读行名、缩放与正负号。分离申报用 [历史索引](audit/horizon_filings.py)检查注册人、系列、份额与先后关系，再在相关原件查找人工核对过的行名和多列数值序列。原版的销售费用、图注、身份沿革与风险提示仍需人工阅读。案例覆盖极值，不可据此估总体错误率。
- **时钟。** [2009 年交互数据规则](https://www.govinfo.gov/content/pkg/FR-2009-02-19/pdf/E9-3359.pdf)曾允许交互文件晚于招募书，须看适用条款和生效时间。本轮 22 份申报的包内接收时刻与原始索引相差 −26 到 +30 秒，包内均落在整分。11 个关联原件的受理日期比带数据的申报早 13–35 个自然日。这个间隔不等于法定期限或数据商延迟。示例是 [IMOM 原件索引](https://www.sec.gov/Archives/edgar/data/1592900/000182912621000103/0001829126-21-000103-index.html)与[补交索引](https://www.sec.gov/Archives/edgar/data/1592900/000182912621000516/0001829126-21-000516-index.html)。回测须按实际使用的通道另存受理、公开、收到、解析和可决策时刻。年度档案不提供逐条历史接收日志。

[结果](RESULTS.md#单年赚五成与十年年化五成有多远)分开列示原始标签与原件差异。十年区间检验将每个单年数和十年年均数各自扩展 ±0.00005，比较逐年复合财富区间和十年年均数对应的终值区间。只检查同份额十个唯一年柱且精度够用的数字，不补空、不反解、不将其视为可交易价格链。

### 两期档案能否连上同一份额

[样本衔接方案](spec/fund_continuity.json)在两期分布、极值和少数个案已知后另行登记。只用上述两份年度档案。先把 `SUB` 主申报人 CIK 按申报号附在 `SCN` 系列和份额名册，检查全表和符合原筛选要求的两种口径。不同主申报人可能涉及联合申报，先不推断所有权。主样本限原筛选的单一注册人。

- 全档案的 2011、2021 年 `SCN` 分别有 40,412、55,911 行，10,564、12,454 个不同系列，两期共有 6,177 个系列。28,864、34,300 个不同的系列和份额组合中有 15,314 个两期都有。早期有 2,339 个组合没有出现在后档案，但系列仍在。最初 152、后来 383 个系列关联不止一个主申报人 CIK。不得以名称模糊配对。
- [严格衔接](audit/continuity_inputs.py)以早期选定份额为目标，查后一期该份额最早的合格申报。先确认一年回报，再查同份报告的十年回报。不递补到更晚报告，不自动承接另一个份额。反向从后期已披露十年回报的代表份额出发，核对早期同份额的一年回报。代表份额方向不同，覆盖数不要求相同。两边独立挑选的代表恰巧相同的集合应完全一致。
- 对成功衔接的字符串只做实体解码、大小写和空白标准化。空值单计。另用独立的表格连接和按字段透视，复核整个过程，包括不同起始组的缺失数、名称与标签变化和两方向的主样本交集。程序和主张都限于申报覆盖，未复原现金、销售渠道或可投资性。

原始衔接核查结束后[追加名册对照](spec/continuity_register.json)，范围是主清单中三个 CSV 旧快照。2019-07-09、2020-07-13 和 2021-07-12 更新，按 `CIK Number + Series ID + Class ID` 对照，分别有 44,894、43,194 和 42,209 条。另以历史非空代码试作连接，三期完整表中有 117、178、124 个代码对到多个标识。区分空白与 `[NULL]` 占位符后都按缺失处理。同一名册的 XML 版本更新时间可能不同，不替代历史 CSV。[交叉核对及限制](RESULTS.md#用另一种名册再查一次)。

### 行业基金与宽基的穿透核对

复用 10 份已核输入，约 383 MB。[历史名册](https://www.sec.gov/files/investment/data/other/investment-company-series-and-class-information/investment_company_series_class_2019.csv)中 CIK 1064641 的全部 11 个系列、[2020 年一季度的 N-PORT 汇编](https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets)、[SPY 原件](https://www.sec.gov/Archives/edgar/data/884394/000175272420042737/primary_doc.xml)和索引、三位管理人的 [13F 封面与明细](RESULTS.md#13f-每股估值能否用来复核历史价格)。限 2019 年末，一系列只认一份原报。行业基金 527 项中取 505 个普通股多头，其余 22 项不参与股票内部权重。股数、市值须为正，以美元计价。11 只基金中这一部分相当于净资产的 99.658%–99.950%，SPY 为 100.017%。每条持仓的市值占净值比例与填报值之差均不超过 0.005 个百分点。

- [原定方案](spec/sector_snapshot.json)失败。按格式筛选九位证券标识，两边都只有 474 / 505 行可用。按交易代码精确找持有行业 ETF 的其他基金，合格候选合计 13 条，只有 XLF 同时满足三个不同注册主体等要求。该路径不报告任何三只组合或全行业预算。
- [后续方案](spec/sector_identifiers.json)另列。底层股票要求 ISIN 唯一且校验位正确，双向检查与其他有效标识的冲突。505 对全部匹配，按原始小数交叉相乘检查每股价值。基金份额依据至少两家 13F 管理人按预定名称与类别指向同一标识，取同期 5,596 份合格原报中符合约束的持有人记录。先把一项持仓的多个标识合并，再按报告与证券去重和查冲突。204 条中一条 XLF 标签多了尾部空格，按原约定排除。
- 11 只行业基金留下 127 条，每只来自 4–18 个不同注册主体。SPY 另有 76 条、43 个主体。每份基金的估值中位数按申报市值除以份额计算，203 个比值均在各自中位数 1 美分内。以每行 500 美元的千元舍入区间核对管理人合计，行业基金 28 / 29 组、SPY 2 / 3 组在区间内。XLV 与 SPY 各有一组加上每份 1 美分容差也不符。保留异常。13F 已用于辨认证券，价格对账不构成独立的身份验证。

[读取](audit/sector_inputs.py)、[标识与对账](audit/sector_links.py)、[穿透及预算](audit/sector_snapshot.py)和[结果](evidence/sector_snapshot.json)分列。不公开原始持仓与证券标识。从基金持仓计算的行业划分只在这个截面有证据，不用于重建其他日期、计算成交价或评价未来风险。

### 行业变更和实物分配

- 根据 [SEC 信托申报索引](https://data.sec.gov/submissions/CIK0001064641.json)定位 20 个固定档号，在[计划](spec/sector_transition.json)内取 20 份索引和 20 份主文件，共 14,607,690 字节。包括 2016、2018 年六月 N-Q 和九月 N-CSR、两个 8-A12B、一个 25-NSE、13 个 497。后者有 5 份仅列附件，未将同文件名视为相同内容。2015-10-08、2016-09-02、2018-03-09、2018-09-24 四份 497 的[接收日期](https://www.sec.gov/Archives/edgar/data/1064641/000119312518280145/0001193125-18-280145-index.html)早于申报日期，逐项保留两种时间。另复用主清单一份[发行人分配表](https://www.ssga.com/library-content/products/fund-data/etfs/us/spdr-etf-historical-distributions.xlsx)。在线申报索引只用于定位，重放使用固定网址和档号。
- 查过布局和若干示例后，[冻结表格处理](spec/sector_transition_rows.json)。用当期报告标题和代码映射，跨栏续表、断行名称和尾注分开处理，保留 REIT 标记和股类。只读普通股起止行，不纳入短期投资等其他资产。44 张明细逐行相加均等于印刷总额。原名规则只做字符标准化、大小写、空白和尾注处理。另作剔除标点和空白的敏感性核对。
- 原名相同的 181 组跨基金重复中，168 组在各自 `(估值 ± 0.50 美元) / 股数` 闭区间内能找到同一单价。其余 13 组保留为未通过，不能擅改阈值。不同名称的两只基金持仓也有 12、3、6、7 对价格区间相交，故不用价格认定证券。事后检查全部原名重复的估值差幅度，单价最大相差约 0.000787 美元。尚不能证明差异来自何种分摊或舍入。
- [解析与对账](audit/sector_reports.py) · [原件、时间与权益](audit/sector_transition.py) · [四期和全部指纹](evidence/sector_transition.json)。用独立 HTML 事件解析器、报告顺序、十进制和交叉相乘重算 2,204 行、两组名称规则、每对与每只基金的覆盖、估价差异。另直接读工作簿内 XML 确认栏名和数值。40 个外加文件复取均与原指纹相同。只保留汇总。[账户含义](RESULTS.md#行业调整时旧基金和新基金会同时持有相同股票吗)。

### 加拿大与美国持仓复核的独立清单

[21 个额外对象与汇总结果](evidence/fund_marks.json)共 346,853,210 字节。使用 [SEC 基金申报数据集](https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets)的 2020 年一季度文件，仅作事后核对。按[字段说明](https://www.sec.gov/files/nport_readme.pdf)取 5 张表。按[表单 C.2](https://www.sec.gov/files/formn-port.pdf)，份额单位、计价货币、以美元列报的价值和汇率是四个不同字段。取同一基金系列、注册主体及报告日的唯一原始表，排除更正。不能把不同版本合并成最初披露。

- [范围与统计事前登记](https://github.com/codersusu/ai-equity-trade/commit/150e2f845a4ee3644c6a8869cbefab32eab2d374)。11,260 份申报中去掉 178 份更正、286 份其他日期、542 份缺有效注册人或系列的表，以及 6 份不能唯一确定的原表，剩余 10,248 份。3 个报告日分别为 2019 年 11、12 月末和 2020 年 1 月末。11 月 29 日的 284 份没有并入 30 日。依次检索 5,371,741 行标识和 4,355,921 行持仓。以报告季为边界，有迟报、其他披露节奏或未被覆盖的资产。
- [加拿大部分](RESULTS.md#加拿大同一证券的两种计价有多接近)。[EWC 原表](https://www.sec.gov/Archives/edgar/data/930667/000175272420015279/primary_doc.xml) 86 条均与归档的数量、市值、币种和汇率吻合，只有 3 条有额外可用的 CUSIP。以同一 ISIN 定位，其他可用键冲突时不收，剔除同注册人。限同一天、普通股类 EC、公司类 CORP、股数 NS、非受限、正持仓多头、无衍生品、第一层公允价值。CAD 组 1,307 条来自 160 表和 65 个注册人，USD 组 235 条来自 141 表和 62 个注册人。各有 84 和 28 只证券至少获 3 个其他注册人覆盖。
- [美国部分](RESULTS.md#每股价格差了九成以上为什么市值和权重仍能对上)。只核对两家机构都能确认的三个标识。ETF 的类别可能报作 EC 或 OTHER，此处保留原类别，要求美元、股数、非受限多头、第一层和正值等条件。1,663 行合并为 1,649 组，同表分行先汇总数量和市值再相除。按 AAPL、QQQ、SPY 分别得到 1,514、22、113 组。11 月末用 29 日的参考价，其余用报告日。没有扩展到更多证券或填补日线空缺。
- **发现疑点后的追查。** 看到异常后追加[汇率和美国极值](https://github.com/codersusu/ai-equity-trade/commit/1f595b1010991d9ff8bd9865d2fa814a9600a67a)，再加[股数对照年报](https://github.com/codersusu/ai-equity-trade/commit/c13836ea122d27d731aef4826c6d1bf221b7211b)。9 个原件及索引中的 50 组入选持仓与归档一致。合并年报及索引用于复核两只基金，逐名称配对时有 12 个显式别名，仅用于这两张表。无填补、无收益观察。另查的发行人资料和更正索引列为人工证据，不在上述自动复算的 21 份内。重取日期、上市资格和原始交易时钟仍须分别核验。

### 退市文件的类别与时钟

**问题。** 2019 年第四季度，公开申报能否定位原股票、及时发出退出指令？先前已核查季度总数、GCI、NEWM、CELG 等案例。另做[限定季度登记](spec/removal.json)、[格式补充](spec/removal_formats.json)和[筛选登记](spec/removal_screen.json)。先定 24 个位置，后读各主体的早期申报，再锁定代码，最后才查该代码逐日出现情况。没有使用现在的证券名单、交易价格或策略。

- **法律上至少有三条时间线。** [2019 年 17 CFR 240.12d2-1](https://www.govinfo.gov/content/pkg/CFR-2019-title17-vol4/xml/CFR-2019-title17-vol4-sec240-12d2-1.xml)允许交易所按规则暂停交易，停牌不终止注册。[同年 12d2-2](https://www.govinfo.gov/content/pkg/CFR-2019-title17-vol4/pdf/CFR-2019-title17-vol4-sec240-12d2-2.pdf)及[法规原文](https://www.govinfo.gov/content/pkg/CFR-2019-title17-vol4/xml/CFR-2019-title17-vol4-sec240-12d2-2.xml)规定 Form 25 撤销上市通常在申报后十日生效，撤出 12(b) 注册一般为九十日，须检查例外及延期。自愿撤出时，发行人通常至少提前十天通知交易所并同步发布信息。停牌、合并生效、旧股换权、法律退市和资金到达可在不同日期。[2005 年终稿](https://www.govinfo.gov/content/pkg/FR-2005-07-22/pdf/05-14229.pdf)可查修订背景。不能把表单日期平移十天就当成最后可成交日。
- **类别。** [全季原件索引与筛选结果](evidence/removal_frame.json)含 305 个输入，1,050,351 字节，另依赖主清单美国日历、2019Q4 EDGAR 索引和 MIDAS。交易所原件 222 份，修订件 1 份。逐一比对原件所列发行人和交易所 CIK，检查证券描述、条款和签署日。`(a)(1)` 赎回或到期处理已安排，`(a)(2)` 已赎回或支付，`(a)(3)` 凭证改为代表替代证券等权利，`(a)(4)` 权利消灭，`(b)` 为其他交易所提出的情形。不由条款号推断回收率。
- **另一种格式。** 首个[发行人申报](https://www.sec.gov/Archives/edgar/data/49728/000004972819000106/0000049728-19-000106-index.html)主件是 [HTML](https://www.sec.gov/Archives/edgar/data/49728/000004972819000106/form25december2019.htm)，按索引重新登记读取方式。41 份自愿申报均为 HTML。单列[人工核查依据](audit/removal_voluntary.py)，复算时要求原表有相应日期、交易所和证券描述。38 份可以从符号查到 `(c)`，3 份勾选用外部图像或特殊字体，保留未知。一份文件可能包含多个股类、基金或债券，按件数统计。
- **早期身份。** [2019 年 FAST Act 终稿](https://www.govinfo.gov/content/pkg/FR-2019-04-02/pdf/2019-05695.pdf)及[4 月](https://www.govinfo.gov/content/pkg/FR-2019-04-08/pdf/C1-2019-05695.pdf)、[8 月更正](https://www.govinfo.gov/content/pkg/FR-2019-08-13/pdf/2019-17138.pdf)给出封面变更背景。封面列示交易代码与内嵌结构化标记须分开看。10-Q、10-K、8-K 等标记要求分批实施，美国会计准则下大型加速申报公司从 2019-06-15 及以后结束的报告期开始。机器没有读到代码的，先查原文和具体股类。只看退市申报日前、同 CIK 的最近原始单一申报主体 10-Q 或 10-K，从 2019 年二季度索引开始。代码和场所必须一致。`TradingSymbol` 可有多个，不能只取第一个。
- **事件文件。** 另取同 CIK 在申报日前后七个自然日内、距离最近且只含一个申报主体的原始 8-K。先比日距，同距离取较早日，再按申报号。可能与退出无关或落后于更早公告，不能认定该件是最早预警。本轮没有系统搜索新闻稿、交易所公告或所有历史交易状态。
- **时间比较。** [MIDAS 方法](https://www.sec.gov/marketstructure/mar_methodology.html)不提供开盘竞价证据。只用已封存的历史封面代码，仅检查 `Stock` 的两个成交笔数字段（`TradesForHidden`、`TradesForOddLots`）任一个大于零的记录，同一键交易字段一致才允许折叠。分别保留最后出现代码和最后记录到成交的日期。季度最后一日仍有成交的，按右删失处理。按 EDGAR 接收时刻与纽约时间 23:30 的检查截点，计算下一次计划机会，另分开盘前、盘中和收盘后。忽略资料分发和读取延迟，结论只适用于这个日终流程。盘前紧急处置需要另一套时钟。

[抽样提交](https://github.com/codersusu/ai-equity-trade/commit/bc806e39ac0c84299cbeefb37141b58b904b5067)与[代码对应表提交](https://github.com/codersusu/ai-equity-trade/commit/f0756a68b8e7644a5184b9acdb175483a2ff7682)先于核对逐日活动。[封面和 8-K 记录](evidence/removal_links.json)增加 99 个输入，61,133,943 字节，含前后季度 EDGAR 索引。两份清单共 404 项，其中 5 项也出现在主清单，不视为独立信息源。[8-K 分类](audit/removal_events.py)在查看逐日记录前单独提交。按表格编号、旧代码、报告日和关键措辞复核原文，不通过附近的公告反向补充缺失的股票身份。[核验输出](evidence/removal.json)保留全部 24 件。原始文件不入库。

### 董事和高管买入的公开记录

[SEC 季度包说明](https://www.sec.gov/data-research/sec-markets-data/insider-transactions-data-sets)与[字段字典](https://www.sec.gov/files/insider_transactions_readme.pdf)记载数据取自申报 XML，季度包可能移入相邻申报，且不含完整元数据。核对[2019 年第四季](https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/2019q4_form345.zip)，另取[2020 年第一季](https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/2020q1_form345.zip)检查边界与后续修订。只按申报日取 2019 年第四季原始 Form 4。34,311 个文件编号与[独立总索引](https://www.sec.gov/Archives/edgar/full-index/2019/QTR4/master.zip)完全匹配，日期和发行人也吻合。总索引有 71,861 行，不能把发行人和申报人各算一次。实际没有从第二个包增加原始申报。

| 依次筛选 Table I | 行 | 文件 | 发行人 | 发行人与申报日组合 |
|---|---:|---:|---:|---:|
| 原始 Form 4 全部非衍生品交易 | 56,406 | 28,467 | 3,682 | 14,289 |
| 交易表单 4、P、取得 A | 5,671 | 3,419 | 1,081 | 2,553 |
| 股数和价格为正，排除互换 | 5,426 | 3,340 | 1,057 | 2,511 |
| 直接持有 | 3,823 | 2,551 | 893 | 1,926 |
| 仅六种预先列明的普通股标题 | 2,886 | 1,900 | 687 | 1,484 |
| 单一申报人 | 2,750 | 1,820 | 671 | 1,423 |
| 职务含董事或高管 | 2,375 | 1,615 | 639 | 1,245 |

- 124 份同时标为大额持有人。严格名称会漏掉含面值、其他类别或拼法的标题。申报人身份和证券标题不能保证是本项目的美股普通股池。[SEC 市场结构季度表](https://www.sec.gov/files/node/add/data_distribution/individual_security_2019_q4.zip)中按申报日原代码查 Stock，1,165 份有一条，450 份未匹配。这可能涉及 OTC、基金、代码别名或统计范围。查到也没有确认证券身份、流动性与可交易性。
- 交易日与申报日分开，13 份至少一笔交易日不在所用交易日历。没有一份的最后一笔晚于申报日。以发行人、申报人和原始申报日期匹配截至次年 3 月底两个包中的 1,877 份 4/A，30 份可能对应入选的 29 份原件。另有 2 份标注的原始日期晚于修订日，不强行连接。原选样不作追溯替换。
- [2002 年规则](https://www.sec.gov/rules-regulations/2002/08/ownership-reports-trading-officers-directors-principal-security-holders)对典型交易一般要求其后第二个工作日结束前报告，存在特别规定。[2003 年规则](https://www.sec.gov/files/rules/final/33-8230.htm)对这些电子表格的当日提交规定延至美东 22:00。季度包的 17:30 提示不能取代提交规则。交易日与工作日也不同。[2022 年修订](https://www.sec.gov/files/rules/final/2022/33-11138.pdf)对 2023-04-01 起的 Form 4 和 Form 5 增加相关计划披露，2019 年没有这项新字段的等价保证。不得用计划文字缺失断定没有预定安排。
- 五组词仅用于标记核查。整份附注或备注有 177 份命中私下交易或融资字样，只查合格交易行链接的附注则有 157 份。整份未出现任一组词的有 978 份。存在附注的 894 份中，778 份的合格交易行有链接，链接均可找到。链接到持有余额与交易价格或数量含义不同。
- 复核 120 个原报的 SEC 受理表头和 XML，使用交易行多重集合核对日期、标题、代码、方向、直接持有、互换标志、价格及数量。对合格交易行，按月抽样与定向补样的原始精度吻合数为 54、11。事后拆开检查，单价吻合 56、17，数量吻合 92、15。差异可同时出现。只在两位小数上重算不改变原始判定。人工归类以一条可查的附注或备注作为证据，标签是判断，程序只核其位置及汇总。
- [固定样本和两个季度包](evidence/ownership_frame.json) · [附注判断](evidence/ownership_readings.json) · [时间与核对](evidence/ownership.json)。新增 122 个公开文件共 23,075,436 字节，另复用主清单三份材料。只打开需要的表，公开结果不列申报人姓名、地址、交易价格或持股。用独立数据框实现核对筛选、附注、选样、修订、代码和六个决策时钟，另用 XML 解析器逐件复算 120 份的时刻和精度。核对[筛选](audit/ownership_frame.py)、[日历](audit/ownership_clock.py)、[原件](audit/ownership_reports.py)与[结果](RESULTS.md#公开披露的高管买入能否直接跟随)。

### 公告阅读实验单独留存的 178 个输入

- [框架与原文指纹](evidence/reading_sample.json)共 103 项。2019 年第三季度 EDGAR 主索引 1 份，64 份原始 8-K 的索引页和 38 份业绩附件。案件号由登记顺序确定，缺附件或不符合要求都不递补。按 `8-K 原始 filed` 日期分组，不把申报日当成新闻首发日。正文只做离线 HTML 可见文字近似，去脚本，应用固定窗口。保留公司、部分日期和单位线索，候选金额换成编号。没有匿名化保证。
- [首次评分](evidence/reading_results.json)含 1 份 [SEC 财报数据集](https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets) 2019Q3 压缩包指纹。它与一季度包的 `readme.htm` 都注明 `period` 和 `ddate` 会就近取月末，`qtrs` 会取整。季包的 `USD` 用在 EPS 上省略了每股这一层，不能据此比较其他概念。季包是事后整理资料，绝不能作为当日输入。基准按预登记只认单一 `EarningsPerShareDiluted`，不合并修订、股类或多主体事实。
- [时钟](evidence/reading_clock.json)含 29 份有标签的季报索引。另在[事后核对](evidence/reading_crosscheck.json)中存 8 份其他季报索引和 37 份 SEC 申报所列 XBRL 实例。联合申报可能在共同申报人的目录，按索引共同主体、申报号、XML 主 CIK、表单及期末核对。只接受单位为美元除以股、原始期限为含首尾 80–100 天、截止于该报告期末的当期值。该期限只用于这批原件诊断。分维度、全年累计和自定义口径不并入实体值。相同重复事实去重，不同值冲突则停止。联合字段只查漏样，不替换标签。
- 以上 178 个不同对象合计 215,010,025 字节，统一见 [复算命令](README.md)。保留原始 URL、UTC 采集时间、字节数、SHA-256、遮挡后文本指纹与[所选位置](evidence/reading_picks.json)。原文不上传。已有 [2019 年交易日历](https://raw.githubusercontent.com/gerrymanoim/exchange_calendars/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources/xnys.csv)不重复计入。两份文件可源自同一发行人，不能当作两个独立事实来源。首轮选取位置用当前会话，没有第二位独立复核者。

### 另两个财报季与引用核对

在已知 2019 年结果后[另行登记](spec/reading_replication.json)。2017 和 2020 年第三季度的 EDGAR `master.zip` 先只按 8-K 抽样。7 月底、8 月初各一天。四天单 CIK 的原始申报数依次 324、623、376、289，按各公告号加固定字串后排序。每天取 24 家，剔除首轮已抽的主体及本次前面选过的公司。取够前分别跳过了 1、1、0、2 个首轮主体。

- [样本](evidence/replication_sample.json)有 2 个目录包、95 份 8-K 索引和 50 份附件，43,430,237 字节。另有 C21 索引相同请求三次返回 502，记为缺失，不替换。用原来的首个合资格附件、16 个术语和 3,600 字符语境预算。保留公司及日期线索，遮挡金额。上下文规则机械平移日历年份，其他打分和阈值不变。[预先答案](evidence/replication_picks.json)对 50 份各读一次，42 份选位置，另 8 份放弃，分别因 2 份没有片段、3 份未见稀释口径、2 份限特定类别或合伙单位、1 份只有估计范围。
- [评分输入](evidence/replication_results.json)含 49 个 10-Q 索引、48 个原始实例，151,536,768 字节。限定唯一当季原报、主 CIK 对应、真实期末在当年 6 月 30 日前后七天内、含首尾 80–100 天、美元除以股、无分部或情景维度。接受单独稀释或基本与稀释合并字段。两者同时有时要求起点与数值一致。43 个标签含 37 个单独、4 个仅合并、2 个两者都有。5 份真实期末不在 6 月 30 日。这次没有拿季包简化日期当标签。
- 两组新增合计 244 个对象、194,967,005 字节。另用同一 [XNYS 日历](https://raw.githubusercontent.com/gerrymanoim/exchange_calendars/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources/xnys.csv)。比较可能进入下一交易日的机会，以受理和申报日期美东零时两者中较晚时刻为准。主截止在当地最后一个复核交易日 23:30，另只对 8-K 加 60 分钟。原始接收、网络传输、真实公示、新闻先发、文字处理时间和实际可下单时间未观测。
- [事后引用复核](spec/reading_provenance.json)只用 72 份已评分原始附件。`P` 前缀为 2019 年，`R` 为另两季。每份的标号独立。恢复遮挡前后文本位置，编号从 1 起，偏移从 0 起。表格编号、行号及单元格都是清理后文档结构的位置，含空白占位。遇合并单元格还须核实表头。位置编号并非报表金额列号。
- [139 处人工判读](evidence/citation_judgments.json)检查期间、合并范围、基本与稀释、估计与实报、持续与全部业务。可以看原附件里限定整份文件的说明。没有全局定义时，只有 EPS 二字的标题按不确定处理。不得用“数值相同”推定口径。含在一条完整句子中的项目符号算正文，按行标题加列头取数才算表格。金额和正负另由程序对原得分复核。同一会话看过结果后判读，未独立盲评。复查不能补答、换列或重写旧评分。

### 只补读规则放弃的公告

[抽样与语法约定](https://github.com/codersusu/ai-equity-trade/commit/465e6642c8ee9b9463c26d6be01e3afa6d67ccf3)和[运行代码](https://github.com/codersusu/ai-equity-trade/commit/431b853be73f71e717d07e4384ae6f6cd6ea647b)早于这批公告的获取。[位置方案](spec/route_support.json)在获取期间、查看遮蔽正文前订立。2016 年 7 月 27 日、8 月 3 日及 2018 年 7 月 26 日、8 月 2 日分别有 428、479、494、560 份合格单一注册人索引记录。固定盐值与受理编号排序，各取 16 份。跳过前期研究发行人和同批重复各一次，不用业绩、股价、是否有附件来补位。

- [公告清单](evidence/route_sample.json)含 2 个季度索引、64 个申报目录和 31 份附件。31 份无 Item 2.02，2 份无合格附件。即使片段为空也保留。使用同一截取、金额遮蔽和原提示，另加[明确语法](audit/eps_grammar.py)。规则与助手的[签名和编号](https://github.com/codersusu/ai-equity-trade/commit/106b0e43ecf2876bdc55d2158cbe9a57dff9c0d2)先提交。再按[单独判断](https://github.com/codersusu/ai-equity-trade/commit/2d8f403a01bec459c0c7a1dcc9ac926b466798d8)登记所有被选位置的表格坐标或字符偏移、期间和口径。未在位置判断时标明哪种方法选择，仍可能记得自己读过的材料。
- 完成这两步才获取[季报参照与分数](evidence/route_results.json)所列 61 份文件。1 份仅分部值，1 份索引不符合取数条件，不补值。29 份对应 48 处不同选择，含未评分的 2 份共 51 处。签名、金额、时间和位置分别核验。[复核程序](audit/route_support.py)重新提取每处位置，不能独立裁决语义。独立脚本重读原始 XBRL、分别核对带符号金额、位置结论与三档复核时钟。
- 158 份新对象共 108,668,983 字节，另复用交易日历。位置检查与六种阅读方式只需这 159 份输入。[结果](RESULTS.md#只让-ai-补读规则放弃的公告代价是什么)保留完整分母、错答与未答，并把理论请求与实际模型费用分开。

### 同期比较值和原始版本

[SEC 财务报表汇编](https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets)于 2024 年 12 月重处理，按[字段说明](https://www.sec.gov/files/financial-statement-data-sets.pdf)取 2018 至 2021 年第三季度各一包。档案用于定位已披露事实。它不能证明历史某一时刻已有这个批量文件，也不能证明首次接收时间等于市场公开时间。2019 年包直接复用公告实验同一指纹。

- [方案](spec/eps_vintages.json)和[逐级筛选数](evidence/eps_vintages.json)保留全部缺失和冲突计数。只取主申报人唯一的非修订版 [10-Q](https://www.sec.gov/files/form10-q.pdf)，不使用事后修订标记筛选。剔除非合并、分部、非 US GAAP 和同期间多值冲突。仅取 `EarningsPerShareDiluted`，不补基本、基本稀释合并、调整后或持续经营 EPS。表中 `qtrs=1` 和 `ddate` 是舍入的标签。回原件时要求 SEC CIK、单位美元每股、无分部、季度 80 至 100 天且止于 6 月 30 日前后 15 天内，核对当期及上期起止日。
- 以选定 30 份申报查 89 个文件。29 页索引、29 份直接正文、28 份直连实例、3 份完整提交包。TEAM [实例链接所在页](https://www.sec.gov/Archives/edgar/data/318833/000031883319000041/0000318833-19-000041-index.html)的 XML 两次返回 502，使用[同一提交包](https://www.sec.gov/Archives/edgar/data/318833/000031883319000041/0000318833-19-000041.txt)的 EX-101.INS。Odyssey 两种索引后缀均返回 504，仅取[同编号整包](https://www.sec.gov/Archives/edgar/data/1781405/000173112220000836/0001731122-20-000836.txt)内接收时间、文件头、10-Q 和实例。未替换案例。主表、金额、单位和原文位置可重算，成因说明为查看结果后逐份判断。
- 接收时间方面，批量表比逐秒原件早 28 秒到晚 30 秒，30 份均有秒差。Acorda 的[索引](https://www.sec.gov/Archives/edgar/data/1008848/000156459020038393/0001564590-20-038393-index.html)和[提交包](https://www.sec.gov/Archives/edgar/data/1008848/000156459020038393/0001564590-20-038393.txt)列 2020 年 8 月 7 日周五 18:37:10 美东接收，申报日为当天，文件头另有 8 月 26 日标记。批量表列 8 月 10 日申报。保留三种字段，不能据此认定周一开盘前可得。若按申报日设下界并仅在夜间运行，周五到周一的日期差足以推迟一轮日检查。历史更正原因、实际传播时刻与可交易性均未查实。
- [原文定位记录](evidence/eps_readings.json)存零起始行号、金额、表格行指纹及短锚点。定位按 NFKC、单空格、忽略隐藏首部和脚本后还原。[原件核对](evidence/eps_review.json)保留每个 XBRL 上下文、精度和判定。数值冲突如包含精确值且其他值均在各自最末有效位半单位内，只注明精度相容，不自动合并。独立用另一套解析检查 30 个索引或头部时刻、80 条 EPS 标签和 80 条股数标签，主表上的当季及比较期数字排列全部能再次定位。

### 等额预算与整股的静态核查

[事前范围](spec/basket_budget.json)只用主清单中 11 份原始 N-PORT 和对应索引，约 1.13 MB。复算身份、报告日、单位、金额与原始汇总，按美元市值降序，遇到同值时按表内标识升序排列。每个股类一行，未按发行人合并。QMOM 的股票比例字段与金额不一致，始终只用股数和金额。没有把以往核过的少量交叉价格外推到所有行。

- [计算](audit/basket_budget.py)以有理数保存每股名义估值 `P = valUSD / balance`。等额上限为 `C / k`。三种数量都各自取满足该上限的最大非负整数。一种只用参考值，一种按 `L = floor(102 × P) / 100` 的保护价加 5 bp 预留，第三种再加示例佣金。正数量 `q` 的佣金是 `min(0.01 × qL, max(1, 0.005 × q))` 美元，零股数免收。保护价只为预算，未核真实报价档位和成交条件。
- 每项名义持股金额为 `qP`，在 `P` 上重新计算假设开销。2% 的预留不会再扣作交易成本。无股票时，按可持股市值计算的费率和等效持股数均无定义，不能填零。每个仓位至少可容纳一股的总预算下限按 `k × 最贵单股含费预留` 向上取至分。
- 等概率核对只用期望的可加性，每项被纳入的概率为 `k / 原表有效行数`，乘以对应的可买标记或名义金额后求和。未随机选股、未做收益计算。11 份取 30 项，10 份可取 50 项，三档本金、三种费用与数量口径，共 189 个**静态算例**。各报告期重复持有同一证券，不具备独立性。另以十进制和逐股递减法复算全部 189 组和汇总。

**余款分配的追加检查。** [方案](spec/basket_rounding.json)和[计算](audit/basket_rounding.py)再用相同 22 份文件。令 `B = C / 30`，`s(q)` 为一张 q 股委托按保护价的完整预留。每轮假设分别多一股，剔除单项预留越界、总预留超过本金或无法严格缩小与目标距离的项目。按 `[(qP−B)² − ((q+1)P−B)²] / [s(q+1)−s(q)]` 最大者补一股，同分按原排序。直到不能再改善。增量用于算股数，收费仍按每项一单。这个方法对缩小误差有明确方向，未按收益或风险协方差优化。

若每项最多预留 `mB`，想要每项至少一股，总本金的下界为 `max(Σsᵢ(1), 30 × max sᵢ(1) / m)`，向上取到分。只要求覆盖最多名字时，把符合单项上限的首股预留额从小到大相加，到总资金用尽为止。这只是上界核对。[三股反例测试](tests/test_basket_rounding.py)说明分配法未必达到它。目标缺口为股票与剩余资金共 31 项的绝对权重差总和的一半，在扣费前计量。这里的剩余包含待支付成本，费用另列。

**碎股的追加检查。** [预设表](spec/fractional_budget.json)和[计算](audit/fractional_budget.py)继续使用相同 22 份文件。30 项预算，33 个免佣整股对照，99 个新增算例。步长 `h`，限价 `L`，费率 `c`。以 `h × floor(B / (h L (1+c)))` 确定数量。碎股条件下，在标记价格或限价核算任一不足一美元即不下单。费率在限价上预留，在原估值上计算示例开销。没有模拟实际最小价格档位、券商费用取整、分批成交或准入资格。

- [Fidelity](https://www.fidelity.com/trading/fractional-shares)的股数订单可用三位小数、至少一美元，成交数量有向下取整规则。符合条件的线上美股交易可以免佣，但专业交易者等有不同规定。混合订单的整股和碎股部分还涉及代理与自营两种身份。[Alpaca](https://docs.alpaca.markets/docs/fractional-trading)允许股数参数最多九位小数，金额参数另有精度。逐股检查 `fractionable`，不可用当前标记倒推历史。[IBKR 费表](https://www.interactivebrokers.com/en/pricing/commissions-stocks.php)美股注释中的碎股算例为 5 美元收 0.05、0.75 美元收 0.01。示例不能解决整股与碎股混合、账户计划、不同地区和每次成交的全部费率问题。统一加收 1% 的情景只用于看开销数量级。
- 缺省名义金额 `aᵢ` 取整股或零，允许碎股时为 `bᵢ`。恰有 `m` 项可用时，在 `Σaᵢ` 上分别加上最小和最大的 `m` 个差额 `bᵢ−aᵢ`。各项不共用预算，交换任意两个选择即可证明界限。先以精确有理数比较阈值，再做显示舍入。结果按原排名、对应数量步长的**整数倍数**保存。独立读取 XML，以十进制二分确定股数，再用动态规划逐项取极值，3,960 个数量和 4,092 个端点均一致。

### 三十个等额仓位的成交量

[输入和连接规则](audit/basket_links.py)复用 45 份固定文件，110,255,242 字节。包括原 11 份动量基金持仓及索引、一个交易日历、17 个 [SEC 交割文件](https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data)和 5 个 [MIDAS 季度包](https://www.sec.gov/data-research/sec-markets-data/marketstructuredata-security)。每份取截至报告日的最后 20 个 XNYS 交易日，最后一天可与报告日相同。事后核对披露、资金和成交股数的量级，未把申报时间回填。PMOM 2019 年 9 月末早于这批活动资料，只核股数。

- [原预算](spec/basket_budget.json)按整份报告的持仓市值和内部分组键排序。保持原价和样本，取各 30 项。基金表内 ISIN、SEDOL 只用于原排序，不从中倒推 CUSIP。接受原件中的九位字母数字标识，拒绝全零。用 20 日窗口内交割标签回指的前一交易日建立标识和历史代码之间的暂时联系。要求双向唯一、非空、同一标识同日不重复，若末日有可用参考价，要求相差不超过一美分。未要求每一天都有交割记录。
- 按完全相同的历史代码仅取 `Stock`。逐日须有且只有一行，核对零股笔数、总笔数、零股量和对应总量四栏。用 `TradeVolForOddLots('000)` 乘千还原股数，要求 20 天都为正且字段有效。260 个连接中 133 个可核末日价，其中 126 个也有完整成交记录。[方法页](https://www.sec.gov/marketstructure/mar_methodology.html)限制股票范围为 CRSP 股类代码 10、11，名册延迟更新。订单统计窗口从美东 9:35 开始，无法还原竞价。代码匹配和单日价格相符都不能担保中间没有公司行为。
- [数量与比例](audit/basket_activity.py)用有理数计算。每项独立预算、全额保护价及费用沿用 C0。给定正数股数 `q`，若要求不超过总量千分之一，所需总量至少 `1,000q`。按股数比较的情景、按预期美元成交额的主约束和竞价限制分别登记。另以 [重复观察方案](https://github.com/codersusu/ai-equity-trade/commit/b8fc4923f72134396238d5fc39b5207e10a78ce3)核查交叠。用独立解析和整数费用核算复查 800 项计数、预算及比例。[结果及五家公司的原件](RESULTS.md#十万美元买齐三十只股票开盘单会有多大)中，主体类别为事后人工核查，不属于 45 份数值输入。

### 同一基金在三种披露间隔下的持仓差异

[预定范围](spec/holdings_frequency.json)覆盖 AMOM 和 MTUM 2020 年 4 月至 2021 年 7 月的六个季度端点。按 [AMOM 系列检索](https://efts.sec.gov/LATEST/search-index?q=%22S000065358%22&category=custom&forms=NPORT-P&dateRange=custom&startdt=2019-04-01&enddt=2021-12-31)、[MTUM 系列检索](https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=S000040316&type=NPORT-P&dateb=20211231&owner=exclude&count=40&output=atom)及[两只](https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=S000065358&type=N-CSR&dateb=20211231&owner=exclude&count=40&output=atom)[年报目录](https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=S000040316&type=N-CSR&dateb=20211231&owner=exclude&count=40&output=atom)定位，截至 2021 年末，在这段持仓中仅查见 AMOM 已核过的两份更正。AMOM 另一目录请求超时，使用 SEC 全文索引并回到逐份申报确认，动态检索结果可能改变。固定清单使用原始申报编号。

- [原始持仓处理](audit/holdings_snapshots.py)复用主清单 22 个输入，包括八张原始持仓、两张更正及相应索引、两份 N-CEN。另补 AMOM [4 月](https://www.sec.gov/Archives/edgar/data/1547950/000175272421133389/primary_doc.xml)、[7 月](https://www.sec.gov/Archives/edgar/data/1547950/000175272421206556/primary_doc.xml)，MTUM [4 月](https://www.sec.gov/Archives/edgar/data/1100663/000175272421141244/primary_doc.xml)、[7 月](https://www.sec.gov/Archives/edgar/data/1100663/000175272421210962/primary_doc.xml)，以及各自截至 [4 月](https://www.sec.gov/Archives/edgar/data/1547950/000121390021035250/0001213900-21-035250-index.html)和 [7 月](https://www.sec.gov/Archives/edgar/data/1100663/000119312521288828/0001193125-21-288828-index.html)的 2021 财年报告，计入相应索引共 12 个新增输入。全部 34 个文件约 48 MB，接受时间晚于持仓日 49–60 个日历日的范围只指 12 份原始 N-PORT。
- 分别保留 299、748 条以股为单位的非受限普通股美元多头。验证 ISIN 校验位、同表唯一、净资产恒等式、估值级别和披露日。在每张 AMOM 表排除 1 条短期工具，MTUM 每张排除 2 条短期工具和 1 条衍生品。法人编号按长度和格式仅作提醒，前者 19 行、后者 59 行未取得可用值。只对消失与新出现的代码作同名同法人提示，不以名称合并。缺失和改名仍会漏检。
- [权重路径](audit/weight_path.py)用有理数精算，每段核对正向增加、负向减少、半绝对值和以及一减重合度四种算法。各财年取五个时点，从中选两端、首中尾及全部。用另一套解析与矩阵算法复算 1,047 行的进入、退出、权重与各段距离。首次取得或最后消失不表示对应交易日期。
- [年报核对](audit/holdings_accounting.py)以原文第一行表格为 1，取数位置见[结果文件](evidence/holdings_frequency.json)。AMOM 的 Note 4、MTUM 的 Note 7 分开报告实物和剔除实物及短期投资的证券买卖。财务摘要另有排除实物交易的脚注。按 [Form N-1A](https://www.sec.gov/files/form-n-1a.pdf)取规定证券买入和卖出的较小额，分母为首月月初和各月末共 13 次估值的平均。假定年报换手率就近舍入为整数百分数，按两端向外取整反推平均组合金额。AMOM 约 5,872,126 至 5,889,123 美元，MTUM 约 13,342,712,579 至 13,467,996,266 美元。月均净资产均落在各自区间，仍不能代替原始 13 个估值。未独立复原年报换手率。

发行和赎回按基金份额、对应资本金额两条线各自核实净变化，期初份数从期末减去净变化推得。申赎活动、单位价格、证券转移与经理决策分开处理。仅从上述报表不能知道每天实际换手和费用。

### 趋势产品的规则和持仓

- 先按 [PTLC 成交与成本问题](spec/trend_fund.json)的 SEC 系列检索确认 `S000048689 / C000153418`。归档八份 497K、一份特别指示补充、七份年报及更正、九份季末 N-PORT 和四份 N-CEN 系列文件。再加三份 485BPOS 说明书核对佣金，[追加检查](spec/trend_fund_recheck.json)取三份半年报。上述 35 份各有受理索引。[文件核对](audit/trend_fund.py)与[持仓和费用](audit/trend_positions.py)用当时文件的身份、金额和字段定义，不提取业绩作为结果。
- [2019 年索引](https://www.sec.gov/Archives/edgar/data/1616668/000114554919021172/0001145549-19-021172-index.html)显示美东 7 月 15 日 17:40:57 受理，申报日 16 日，表头为 `NT N-CEN`，原文 XML 内为 `N-CEN`。若只看一个标签可能漏掉整份。申报时间不能当投资者的接收时刻。按[表单 N-CEN](https://www.sec.gov/files/formn-cen.pdf)的总额核算，并保留列名经纪商之和与其他报表的差异。35 份文件都不提供个人成交保证。
- 另取五份文件核对易混的 `TRND`。[2010 年定价文件](https://www.sec.gov/Archives/edgar/data/897878/000095010310003659/dp20231_424b5.htm)是 RBS N.V. 的无担保票据。[后续定价文件](https://www.sec.gov/Archives/edgar/data/729153/000095010312006665/dp34799_424b5-trnd.htm)记载 2012 年 12 月 10 日由 RBS plc 承接义务。[2015 年 6 月 23 日公告](https://www.sec.gov/Archives/edgar/data/844150/000095010315004947/dp57252_6k.htm)称已决定在 7 月 7 日前后赎回。[7 月 9 日的交易所表单](https://www.sec.gov/Archives/edgar/data/897878/000114336215000162/primary_doc.xml)仍列旧发行人，不能证明实际付款日期或金额。[2019 年使用相同代码的产品](https://www.sec.gov/Archives/edgar/data/1616668/000089418919002627/pft-fof_497k.htm)是 Pacer 的基金中基金 `S000064824`，与旧票据和 PTLC 都是不同证券。
- 交易附注里的括号表示方向，跨期核对单列不同栏的绝对金额。政府证券若明示无该项则填零，单独表格没有该基金时记空值。半年报的税项注释提到上一财年，检查本期实物赎回时改用本期经营表。保留会计表单原值和疑点，避免倒推交易次数。[核验结果](RESULTS.md#现成的趋势基金能替个人账户估算换手吗)只描述这个案例。

### 同一报告日的两个口径

[Form N-PORT 要求的原始说明，第 32–34 页和注 76](https://www.sec.gov/files/rules/final/2016/33-10231.pdf)明确区分日常净值和财务报告。表内证券组合采用基金算期末净值的口径，常见为成交后第一个营业日反映变动。[2019 年有效的 17 CFR 270.2a-4(a)(2)–(3)](https://www.govinfo.gov/content/pkg/CFR-2019-title17-vol4/pdf/CFR-2019-title17-vol4-sec270-2a-4.pdf)明确了最迟反映时点。[SEC 工作人员问答](https://www.sec.gov/investment/investment-company-reporting-modernization-faq)还讨论持仓与风险指标能否采用不同时间。[SPY 2019 年报注 2](https://www.sec.gov/Archives/edgar/data/884394/000119312519302203/d818891dn30d.htm)写明投资交易在财务报表中以交易日记账。此处的记账日与证券交收周期是两个概念。

新增 `valuation_basis`、`position_as_of`、`price_as_of`、`quantity_unit`、`currency`、`filing_accepted_at`、`filing_date`、`public_at` 和 `received_at`。同一报告日的数量与估值先在源内对总额，再跨源比。不同口径不可拼接股数和总金额求股价。重复行即使字面相同，也需总额、文档结构和外部记录三方支持，保留原始行。下一期净值只能用于事后对账，不能提前生成基金份额流量信号。

### 基金口径和投资者口径

[已登记的财年比较](spec/benchmark_reports.json)另用 QQQ 的 8 份 N-30B-2 及 8 份索引，含较早的 [Nasdaq-100 Trust](https://www.sec.gov/Archives/edgar/data/1067839/000093041305003631/c36210.txt) 和后来的 [PowerShares QQQ Trust](https://www.sec.gov/Archives/edgar/data/1067839/000110465912003105/a11-28102_1n30b2.htm)，同一 CIK 1067839。[2004 财年索引](https://www.sec.gov/Archives/edgar/data/1067839/000093041305003631/0000930413-05-003631-index.html)到次年 5 月才受理。[2011 财年索引](https://www.sec.gov/Archives/edgar/data/1067839/000110465912003105/0001104659-12-003105-index.html)受理时已是 2012 年 1 月。可核对历史，不能当作财年末已知信息。前两份补充比较表截至 12 月而非 9 月，2006 年起为 9 月，一年、五年、成立以来三列。财务摘要有再投资假设，基金本身声明当时不提供红利再投资计划。不能直接等价于经纪账户现金复投。

[逐份核对](audit/benchmark_reports.py)两只基金，SPY 在 13 份文本读取 54 个观测列，QQQ 在 8 份文本读取 39 列，含修订前的重复年份。覆盖 2001–2011 财年。检查受理日期、基金身份、表头、年末年初每份净值连续性、正文拆分字样和重复值。没有单独重建份额事件账。SPY 早期比较表未逐行印期末日，按 9 月年报上下文对齐，只作条件性检验。详见[无法直接拼接的例子](RESULTS.md#十年区间只错开一年影响有多大)。

[2007 报表](https://www.sec.gov/Archives/edgar/data/884394/000095013507007280/b67147a1nv30d.txt)财务摘要注 5 和 [2010 年报](https://www.sec.gov/Archives/edgar/data/884394/000095012310109631/b82994a1nv30d.htm)第 2 条写明按付款日净值再投资，未扣个人佣金。比较列包括 2005 和 2006 财年，早期当年文件同一处未找到这句假设。期末应收、跨期权利和四舍五入的全部细节未说明。选有完整日表的 2005 至 2011 财年，保留 [2011 原件](https://www.sec.gov/Archives/edgar/data/884394/000095012311100622/b88694a1nv30d.htm)与[更正](https://www.sec.gov/Archives/edgar/data/884394/000095012311100681/b88694a2nv30dza.htm)。财年净值与日表以不同分支处理。投资者在二级市场无法直接假定按基金净值再投资，须单独验证到账和下单。

另核对 [2005 年 1 月](https://www.sec.gov/Archives/edgar/data/884394/000095013605000453/file001.htm)到 [2012 年 1 月](https://www.sec.gov/Archives/edgar/data/884394/000095012312001295/y93840be485bpos.htm)每年一份 485BPOS，含 [2009 年 2 月](https://www.sec.gov/Archives/edgar/data/884394/000095012309003326/y01192be485bpos.htm)另一版共九份。只比较 2004–2011 自然年税前数字。再查 [2017](https://www.sec.gov/Archives/edgar/data/884394/000119312517013300/d296550d485bpos.htm)、[2018](https://www.sec.gov/Archives/edgar/data/884394/000119312518013487/d469152d485bpos.htm)、[2021](https://www.sec.gov/Archives/edgar/data/884394/000119312521008848/d100787d485bpos.htm)三份的条款与时钟，不参与业绩计算。共 12 份正文、12 份受理索引。以原报告给出的日期为待检验字段。未逐年取得全部政策变更，也没有经纪账户的入账证据。

溢折价表在截至 9 月 30 日的年报中按年份列数。2005–2006 年列头写 closing price，表题与注释指向 bid/ask。[2008 年报](https://www.sec.gov/Archives/edgar/data/884394/000095013508007648/b72623a1nv30d.txt)注称当时依据 NYSE Alternext 16 时最优买卖价。[2009](https://www.sec.gov/Archives/edgar/data/884394/000095012309066888/b77788a1nv30d.txt)和 2010 年称净值计算时的综合买卖中间价，并列出历史市场变更，2011 年写 NYSE Arca。没有据此假定每年所有取价方法相同。表没有逐日明细或每行起始日，只把对应年份与截至 9 月的日线计数并列排查。**不把两个口径之差当作错价率。**

### 分派后能多买的股数

[方案](spec/distribution_budget.json)和[复核](audit/distribution_budget.py)只复用[交易日历](https://raw.githubusercontent.com/gerrymanoim/exchange_calendars/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources/xnys.csv)、[SPY 原始样例](https://raw.githubusercontent.com/QuantConnect/Lean/ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827/Data/equity/usa/daily/spy.zip)、[公司行为因子](https://raw.githubusercontent.com/QuantConnect/Lean/ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827/Data/equity/usa/factor_files/spy.csv)和[发行人分派表](https://www.ssga.com/library-content/products/fund-data/etfs/us/spdr-etf-historical-distributions.xlsx)。日期取美国本地，价格使用未复权口径。分别用除息前一交易日、预计到账后首个日末、周末或月末收盘作限价基准。2002 至 2010 年有 36 条可用记录和 1 条日期异常，2011 年只留作缓冲。所涉区间无拆股，所需收盘价齐全。

[结果](RESULTS.md#收到一次分红能多买一股吗)假设享有分派权，不验证持仓取得或交收。可用现金按全额、七成分别乘股数和分派再向下取到美分。按计划付款日与后一交易日、无余款与有预算余款分别计算。每笔独立重置预算，含额外分派。日期和金额来自发行人历史表，不能推断投资者实际入账，更不能把跨期应收当作随时可用的现金。

### 再投资计划的份额与金额

[份额变化核查](RESULTS.md#能否从新增份额识别分红付款日)复用主清单 11 项。读取 [2006](https://www.sec.gov/Archives/edgar/data/884394/000095013506007169/b62738ssnv30d.txt)、[2007](https://www.sec.gov/Archives/edgar/data/884394/000095013507007280/b67147a1nv30d.txt)、[2008](https://www.sec.gov/Archives/edgar/data/884394/000095013508007648/b72623a1nv30d.txt)、[2009](https://www.sec.gov/Archives/edgar/data/884394/000095012309066888/b77788a1nv30d.txt)、[2010](https://www.sec.gov/Archives/edgar/data/884394/000095012310109631/b82994a1nv30d.htm)、[2011](https://www.sec.gov/Archives/edgar/data/884394/000095012311100622/b88694a1nv30d.htm) 和[修订件](https://www.sec.gov/Archives/edgar/data/884394/000095012311100681/b88694a2nv30dza.htm)。早期取附注的再投资增发份额与金额，后期取净资产变动表，和同份文件中前两个财年重复列交叉核对。其余为 2006 年招股书、美国交易日历、SPY 净值日表和分派表。

[对照程序](audit/reinvestment.py)只在相邻交易日的流通份额都有正整数时取差，不跨缺行。金额列示误差用年报 0.50 美元加每份净值最后一位的一半乘对应份额，仅为示意，原表尾零可能省略。固定偏移外，追加了将同一付款前后三个交易日内的余数归集后比较金额的诊断，不改变原判据。2006 年 9 月除息与登记未进入对照期，留到[争议期程序](audit/reinvestment_target.py)。整组增发不会留下余数，其他操作也可能产生余数。不能从份额推断个人再投资价格、税费或到账日。

### 公开交割记录怎样用于对账

[SEC 交割失败文件说明](https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data)列明这是 NSCC 连续净额交收系统中未交割的余额。2008 年 9 月 16 日以前还有 10,000 股的披露下限。2009 年 7 月起改为半月包，通常上半月数据在当月末可见，下半月约在次月 15 日可见。没有准时承诺。余额不是每日新增，不能跨日相加当成新事件。失败可能来自多种原因，不能解释成卖空或可借库存。

- 第一批取 22 个包，仅用于[日历、代码与价格抽查](RESULTS.md#交易日利率报价日和结算标签不能互换)。覆盖 2004 年第四季度、2011 年 3 月、2012 年 1 月下半月与 2 月上半月、2012–2020 各年 11 月上半月，以及休市、交收变化和补充对照窗口。完整清单及每包行数见 [settlement_labels](evidence/round1.json)。这些是基于已知事件挑选的质检窗口。
- [解析器](audit/settlement.py)校验压缩成员、日期、文件尾记录数和数量校验值。首个半月包对应当月 1–14 日，后半包从 15 日起，限于所查文件。2004 年三个文本里 92 条多出分隔符，只作日期与数量核对。证券标识只在本地比较，不上传原始行。持仓现金不使用这里的价格或日期自动解冻。
- [财政部 13 周票据](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_bill_rates&field_tdr_date_value=2019)逐年读取 2012 年至 2021 年一季度。报价缺失只说明该档案没有观测。现金利息需要另行验证券商付息安排、报价到达、票据实际买卖和到期日期。

### 两只宽基基金的价格与成交量

[补充观察](spec/etf_scale.json)复用主清单 11 项、[交收日历检查](evidence/settlement_clock.json)的 27 份文件，新增 [SEC 证券统计](https://www.sec.gov/data-research/sec-markets-data/marketstructuredata-security)的 2020 年四季和 2021 年第一季，五份 ZIP 共 90,110,673 字节。仅考察 2020 年 1 月 24 日至 2021 年 3 月 31 日两只基金同指数的 299 个交易日。

1. 30 个 [SEC 交割失败包](https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data)从 2020 年 1 月下半月到 2021 年 4 月上半月，逐包对上 1,576,127 行及数量校验值。每个代码在目标区间内只见一个稳定标识。不能据此推出其他年份的身份。用完整日历将每条结算日期映射至严格早于该日的最后一个交易日，再限制研究窗口。两天缺结算标签，SPY 另有七天、SPLG 另有 67 天缺对应行。不以缺失代表零、不按最近价格填补。保留相隔一个自然日的独立统计。
2. 五份 MIDAS 文件按 `Date / Security=ETF / Ticker` 定位 598 条记录。[方法页](https://www.sec.gov/marketstructure/mar_methodology.html)与包内说明列明成交范围。零股笔数、股数各自先加总，再除以 `TradesForOddLots` 和 `TradeVolForOddLots('000)` 总和，股数列先乘 1,000。缺项不补，前 20 个交易日不够便不算相对量。所含交易所会变动，2021 年第一季说明含 MEMX 和 MIAX。覆盖范围内的交易量不等于全市场数量。日内首五分钟不在统计窗口，交易消息也不同于订单。
3. 单笔委托用相同整股保护价公式。按金额计算的日均成交额约束、按股数计算的历史成交量比例、开盘竞价参与率需分列。[输入核验](audit/etf_observations.py)和[试算](audit/etf_scale.py)不输出逐日价格、证券标识码或原始交易记录。[完整汇总](evidence/etf_scale.json) · [实际影响](RESULTS.md#低单价基金更适合多大的账户)

### 监管记录的个股价格覆盖

[先登记覆盖检验](https://github.com/codersusu/ai-equity-trade/commit/343e82970471b26a9177104933836b4581d9c249)时已知两只 ETF 的参考价表现。固定用既有 53 个输入，共 156,449,685 字节。包括交易日历、[SEC MIDAS 个股指标](https://www.sec.gov/data-research/sec-markets-data/marketstructuredata-security)六季、[交割失败文件](https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data)40 份与三组 2019 年末 N-PORT 原件和索引，见 [SPY](https://www.sec.gov/Archives/edgar/data/884394/000175272420042737/0001752724-20-042737-index.html)、[VOO](https://www.sec.gov/Archives/edgar/data/36405/000175272420043551/0001752724-20-043551-index.html)、[VTI](https://www.sec.gov/Archives/edgar/data/36405/000175272420043566/0001752724-20-043566-index.html)。40 份为 2019 年 10 月上半月至 2021 年 4 月上半月及 2019 年 1、4、7 月各上半月，共 1,969,128 行，含范围外记录。[输入选择](audit/panel_inputs.py)与[汇总](audit/panel_coverage.py)不查当前名称表。

1. 2019 年末至 2021 年 3 月末每季各取最后 60 个 XNYS 交易日，含末日。按 [MIDAS 方法](https://www.sec.gov/marketstructure/mar_methodology.html)里的两项交易计数，Stock 同代码同日任一行的 TradesForHidden 或 TradesForOddLots 为正就算一天。末日也活跃且累计至少 55 天才列入分母。不能由缺行推断未交易，也不能把此标记当作报价或成交量。
2. 交割标签回指严格早于标签日的最后一个 XNYS 交易日，近似前日参考价。只记非缺失且为正的价格，保留原始大小写，不改拼写，不补值。记录取决于未完成交割，事后发布。另查上月末和去年同月末两天，例如 2019 年末查 2019-11-29 和 2018-12-31，对应次月建仓、跳过最近一月所需的两个端点。没有计算端点收益，也没有复权。
3. 宽松口径同一代码当日见到任一价格即算，再按交易指标做交集。较严口径按顺序剔除 MIDAS 重复代码日、同日多条交割记录、无标识、多个标识、标识格式不合格、同标识还指向其他代码。原因互斥，只检查窗口和端点内可见的记录，不保证证券在此期间连续。基金反查改用九位字母数字且非全零的唯一历史标识，不要求代码相同。只对末日唯一参考价且有可用持仓估值的行做每股比较。

[六个截面与反查结果](RESULTS.md#免费的交割参考价能覆盖个股池吗)仅适用于上述映射和文件。两个日期存在价格也不足以还原分红、拆股、退市或当时可得时间。

### 卖出到买入的日期检验

[范围与停止条件](spec/settlement_clock.json)和[开头缺失与重叠处理](spec/settlement_coverage.json)均在汇总前固定。[文件读取](audit/funding_inputs.py)与[日历比较](audit/settlement_clock.py)使用 83 个主清单键及 [241 个补充输入](evidence/settlement_clock.json)。只核对日期和文件结构。无需证券价格、利率水平、交易信号或持仓。所有时间均为美国东部当地日期。

- [SEC 交割失败档案](https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data)用的是结算日。2008-09-16 前有累计未交付数量至少 10,000 股的报告门槛，之后才包括所有正余额。前半月约在月底发布，后半月约在下月 15 日。缺行不能解释成停结算。既有行也不能证明某账户的某笔卖出已交付。
- 2004 年一季度至 2009 年二季度共 22 包，接续至 2021 年底 300 个半月包，合计 364 份文本。网页标题从 2004 年 2 月开始，第一包实际从 3 月 22 日开始。4 月 1 日在两包各出现 2,826 行。仅移除换行符后按原序逐行验证相同，分别核文件尾后再去重。2013 年 5 月两个半月及 6 月下半月压缩包内的 `cnsfail` 少一个 `s`，按原名验证。
- 原始行数 21,605,162，去掉季度重叠后 21,602,336。2004、2005、2021 年有 181 行含额外分隔符，仅用日期和数量。2008 年 9 月至 2009 年 6 月十个文本无尾部汇总，其余均核对行数和总数量。校验下载指纹、压缩包成员、解压完整性及月份边界。没有以另一个日历填充档案。
- 交易日用[同版 XNYS 时钟](https://raw.githubusercontent.com/gerrymanoim/exchange_calendars/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources/xnys.csv)。[2017 年最终规则](https://www.sec.gov/files/rules/final/2017/34-80295.pdf)与[纳斯达克当年文件](https://www.govinfo.gov/content/pkg/FR-2017-08-25/pdf/2017-17999.pdf)确定 T+2 的交易日边界。[2016 年 NSCC 规则提案](https://www.govinfo.gov/content/pkg/FR-2016-09-15/pdf/2016-22157.pdf)说明银行假日存在额外敞口，[2024 年文件脚注 33](https://www.govinfo.gov/content/pkg/FR-2024-03-20/pdf/2024-05834.pdf)讨论十月、十一月两类假期。当前[联储假期安排](https://www.federalreserve.gov/aboutthefed/k8.htm)可供理解周六、周日的差别，不能倒推每个历史年份。飓风期间另见[停市记录](https://www.govinfo.gov/content/pkg/FR-2012-11-07/pdf/2012-27220.pdf)。

- 再用纽约联储[接口说明](https://markets.newyorkfed.org/static/docs/markets-api.yml)和[查询](https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json?startDate=2004-01-01&endDate=2021-12-31&type=rate)检查有效联邦基金利率（EFFR）的有效日期。2004 年初至 2021 年底共 4,527 行，有效日期落在 3 月 22 日起的范围内有 4,473 行，4,445 个结算标签日期都能在其中找到。多出的 28 天中有 24 天没有股票交易，另四天为下列未解日期。先取股票交易日与有效日期的交集，仍有四天只在交集内、五天只在交割记录中。[方法与发布说明](https://www.newyorkfed.org/markets/reference-rates/additional-information-about-reference-rates)注明 2016 年 3 月 1 日起更换数据与计算方法。当前通常次一银行业务日发布。这里只看有效日期，不能把它视为发布时间、现金利率或放款信号。

> © 2026 Federal Reserve Bank of New York. Content from the New York Fed subject to the Terms of Use at newyorkfed.org. The Effective Federal Funds Rate is subject to the Terms of Use posted at newyorkfed.org. The New York Fed is not responsible for publication of the Effective Federal Funds Rate by AI Equity Trade, does not sanction or endorse any particular republication, and has no liability for your use. Only the effective dates are used here. All comparisons are the project's own.

[联储使用条件](https://www.newyorkfed.org/privacy/termsofuse)。以上核查仅为本项目作出的日期比较。

**四个未解日期。** 以股票交易日为起点，按事先写下的十月第二个周一和退伍军人节规则剔除 34 个日期，再加入 2004-06-11、2007-01-02、2012-10-29、2012-10-30、2018-12-05 五个特殊休市日。五日均有结算标签。该检查仍多出 2004-08-09、2004-11-03、2004-11-04、2006-12-26。最后一次处于唯一相隔超过四个自然日的标签之间，前一个是 12 月 22 日，后一个是 27 日。**按[补记的缺口规则](spec/settlement_gaps.json)分段**。保留差异，卖出日落在缺口或后续步骤触及缺口都不能继续往后数。只用于[历史时钟检验](RESULTS.md#卖出以后还有几次开盘可以买入)，不能用于实时决策。

### 历史版本和交割报价的范围

- [LEAN 的数据说明](https://github.com/QuantConnect/Lean/blob/ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827/Data/equity/usa/readme.md)标明 Algoseek 保留权利。本轮仅核查开源代码库附带示例，未取得完整历史库或行情再分发权。不上传原始价格或逐日差异序列，生产研究和转交另核许可。[路径版本表](spec/vintage_prices.json)记录 GitHub 路径历史查询和完整提交号。只涵盖此次查询返回的主线版本，不保证含改名文件、未合并分支及机构源文件。固定提交的[小时目录](https://github.com/QuantConnect/Lean/tree/ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827/Data/equity/usa/hour)没有 QQQ。另查的 `daily/qqqq.zip` 无修改历史。
- [对照程序](audit/vintage_prices.py)读取 23 个日线路径版本、4 个 QQQ 因子版本与 2 个映射版本。日线按文件指纹去重为 17 个，包含与既有固定版相同的文件。按原名义股价单位比较，分数报价保留输入精度。遇缺口不向前找更早观测，拆合股或单位不相容时先核对。所有日期、重复和价格检查仅限本项目窗口。
- [交割核查](audit/archive_closes.py)沿用已验的三个首尾包，增加 [2005 年第一季度](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsp_sec_fails_2005q1.zip)至 [2011 年 2 月下半月](https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/cnsfails201102b.zip)的 58 个包。61 包内 2008-09 至 2009-06 的十个月文件无数量校验尾行，其余均核对行数与总量。逐包检查结构、日期和压缩成员。110 条多出分隔符的行不涉及选定代码。缺失价格记为未知，不以其他日代替。只比对声明与申报匹配的身份及可解释的前收栏，不外发受限标识。
- 另外核对 2007 年四份受理索引（[1 月](https://www.sec.gov/Archives/edgar/data/1067839/000120677407000279/0001206774-07-000279-index.html)、[3 月 21 日](https://www.sec.gov/Archives/edgar/data/1067839/000120677407000733/0001206774-07-000733-index.html)、[3 月 23 日](https://www.sec.gov/Archives/edgar/data/1067839/000120677407000760/0001206774-07-000760-index.html)、[4 月](https://www.sec.gov/Archives/edgar/data/1067839/000120677407001154/0001206774-07-001154-index.html)）及各自的正文，再查[两份按已知问题另选的档案](spec/vintage_checks.json)。固定版、旧版与交割记录可能共享供应链。独立复取和独立实现只验证可重算程度。版本差别不能直接定性为数据错误。[结果及分组](RESULTS.md#换一个历史文件会发生什么)保留每次比较的范围和不一致。

### 短期国库券怎样成为真实的对照

- [财政部 Fiscal Data 拍卖数据](https://fiscaldata.treasury.gov/datasets/treasury-securities-auctions-data/treasury-securities-auctions-data)按拍卖日逐年查询 2012–2020 全部国库券，另取 2021 年 1 月处理年末边界。[2019 年查询](https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query?filter=security_type:eq:Bill,auction_date:gte:2019-01-01,auction_date:lte:2019-12-31&page%5Bsize%5D=1000)展示筛选语法。按当期 `security_term` 选择常规四周和十三周票据，核对当期发行日、实际到期日、票面金额单位、高贴现率及每百美元价格。同一证券可在不同拍卖中[增发](https://www.treasurydirect.gov/marketable-securities/buying-a-marketable-security/)，不能按长期标识只留一行。
- [银行贴现率和等效收益率](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_bill_rates&field_tdr_date_value=2019)口径不同。二级市场年化贴现报价约在下午 3:30 采集，资料的入库时间另记。[面额贴现定价](https://www.treasurydirect.gov/marketable-securities/understanding-pricing/)采用 360 日年。本轮对照拍卖日同期限二级市场报价。比较原始报价差，不把它当作交易成本、实际收益或可套取利差。
- [国库券条款](https://www.treasurydirect.gov/marketable-securities/treasury-bills/)、[竞价流程](https://www.treasurydirect.gov/auctions/how-auctions-work/)与[投标说明](https://www.treasurydirect.gov/marketable-securities/buying-a-marketable-security/)区分公告、投标、公布、发行付款、到期。现行个人非竞争投标最低面额和增量均为 100 美元，接受拍卖决定的价格。历史限额另查。2019 年 [1 月公告](https://www.treasurydirect.gov/instit/annceresult/press/preanre/2019/A_20190110_3.pdf)最高非竞争金额为 500 万美元，和核查时的 1,000 万美元不同。当前 TreasuryDirect 指南提示拍卖日美东 17 时后可在账户查看，不能当作历史第一笔对外消息的时间。以适用的公告、平台和券商截止中最早者为准。
- 在 TreasuryDirect，[先持有 45 天的限制](https://www.treasurydirect.gov/marketable-securities/selling-marketable-securities/)使直接买入的四周票据无法在到期前转出出售。其他银行或券商渠道另验，不能将这项限制推广到二级市场。个人[开户条件](https://www.treasurydirect.gov/indiv/help/treasurydirect-help/faq/)包括有效 SSN、美国登记地址和支持 ACH 的美国存款机构账户，不假定用户具备条件。支付来源、银行到账和转入交易账户都存在时差。[再投资](https://www.treasurydirect.gov/marketable-securities/reinvesting-a-marketable-security/)须按指示和规则办理。
- [本轮计算](audit/bills.py)只问下一次调仓时本金是否到期。20 组原始公告与结果按特殊期限、临时时点、大报价差和常规对照挑选，不能用于估计全体公告错误率。预设持有到期，不假装在拍卖前一刻可获得下午报价。提前出售需历史买卖价、时刻、最小面额、佣金与交割。真正的利息对照须以具体账户及合规准入为准。

### 可用的免费补充资料

- [Ken French Data Library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html) 有市场、规模、价值、盈利、投资、[动量](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_mom_factor.html)和[国际因子](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_developed_mom.html)。用于归因和复核方向。记清地区、币种、月末持仓和再投资假设。不得把研究组合的多空收益直接当作个人账户收益。
- [Open Source Asset Pricing](https://www.openassetpricing.com/data/) 2026 年 10 月版提示 212 个预测变量中 26 个有实质修订。[JKP](https://jkpfactors.com/) 以 93 个国家、153 个特征和 13 个主题组织研究，[方法说明](https://data.jkpfactors.com/documents/Documentation.pdf)有助于按经济机制去重。二者适合做可证伪假设的来源，不生成 365 组配置择优。
- [SEC 13(f) 证券名单](https://www.sec.gov/rules-regulations/staff-guidance/official-list-section-13f-securities)覆盖应申报证券，含期权等，不能视为完整普通股名册。[2019 四季度原件](https://www.sec.gov/divisions/investment/13f/13flist2019q4.pdf)说明截至 12 月 15 日，表头运行日为 2020 年 1 月 3 日，末页总数 17,918。正文还将季度末写作 12 月 30 日。实际三份申报和持仓期间均核为 12 月 31 日。原件含不得擅自再分发的标识与描述，不转载。
- [Nasdaq 当日目录](https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs)可查产品及状态。[历史停牌查询](https://www.nasdaqtrader.com/Trader.aspx?id=TradingHaltSearch)页面说明只展示最近一年，空结果也可能是输入错误。完整旧档另找来源。缺日线分休市、未上市、无成交、暂停、退市和供应商漏数，禁止统一补成零收益且可成交。
- [NYSE Daily TAQ](https://www.nyse.com/market-data/historical/daily-taq)可考虑用于开盘成交条件、分时量与 NBBO 校验，本轮未购买。[SEC 按证券的点差深度页](https://www.sec.gov/data-research/sec-markets-data/spreads-depth-individual-security)的这批档案仅为 2013 年。公开报告无法还原个人订单在开盘队列中的位置。
- [QuantRocket](https://www.quantrocket.com/pricing/)列有 2007–2011 年美股价格免费样本，可用于金融危机时期的工程验收，需注册并另核使用权、退市与公司行为。未登录。[Alpha Vantage LISTING_STATUS](https://www.alphavantage.co/documentation/)文档支持 2010-01-01 之后的指定日期，需密钥。演示请求未给出有效历史证券表。
- 本次 Nasdaq 历史报价网页接口的 2019 年 SPY 试取返回空行，Stooq 探测返回网页内容。它们没有通过本次可重建性检查。单次试取失败不能证明供应商整体无数据。公开价格只有在交叉核对后才能进入正式样本。

SEC 采集遵循 [EDGAR 访问说明](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)和[开发者资源](https://www.sec.gov/developer)。脚本单进程串行、SEC 请求间至少 1.05 秒，优先使用季度包和内容缓存。机构或个人的合规联系标识可在运行时设置，禁止提交个人邮箱、API 凭据、付费文件和签名下载地址。遇限流停止，遵从服务器要求。公开网页和免费下载都不等同于允许再分发。日本公开行情遵循 [JPX 条款](https://www.jpx.co.jp/english/term-of-use/index.html)。

### 免费账户能否支持收盘后决策

**优先验收 Alpaca Basic 的已有历史区间。** 这是基于公开接口说明的选择。本轮没有登录、申请密钥、改变订阅或取得受限行情。先核对个人研究、程序调用、存储和共享权限，相关[使用条款](https://files.alpaca.markets/disclosures/library/TermsAndConditions.pdf)与[交易所订户协议](https://files.alpaca.markets/disclosures/library/NASDAQ+OMX+Global+Subscriber+Agreement.pdf)不能靠“免费”推定。原始明细不进入公有仓库。

- [方案说明](https://docs.alpaca.markets/docs/about-market-data-api)列出美股和 ETF 数据自 2016 年开始，Basic 免费、历史上限每分钟 200 次，实时股票流仅 IEX。[FAQ](https://docs.alpaca.markets/docs/market-data-faq)明确历史综合行情查询的 `end` 需至少落后当前时钟 15 分钟。收盘后可以等数据，先验证延迟的 `feed=sip`。实时全市场的月费方案没有优先购买理由。不能假设 2016 年初每个标的、每个端点皆有数据。
- [历史日线](https://docs.alpaca.markets/reference/stockbars)显式传 `adjustment=raw`，按纽约日分桶。时间戳是区间标签。成交条件可能只影响量、不更新价，无合格价格可能缺整根。按 `next_page_token` 取尽所有页，不能凭每页返回不足上限判断结束。综合日线开盘、IEX 第一笔与主上市地开盘竞价应分别存放。
- [历史竞价](https://docs.alpaca.markets/us/reference/stockauctions-1)只接受 SIP。[公开接口示例和字段约束](https://docs.alpaca.markets/us/reference/stockauctions-1.md)里，同一股票同日开盘数组中有两个交易所、不同价格，单家还可能有多个标志。价格、时戳、交易所、成交条件必填，成交股数并非必填。须用当日主上市地和当时有效的条件字典选记录，保留原始精度。多条冲突、无主场、停牌或改期须人工核对。没有股数不得推算参与率或容量。示例仅说明格式，未计入历史行情样本。
- [更名规则](https://docs.alpaca.markets/docs/market-data-faq)会按查询日标识把旧代码历史标为新名。`asof=-` 关闭映射。文档中的 FB 更名例子里，历史映射在变更次日才出现。`asof` 不是名册的历史发布日期。[资产列表](https://docs.alpaca.markets/us/reference/get-v2-assets-1)没有给出任意历史日完整普通股名册的保证。[公司行为](https://docs.alpaca.markets/reference/corporateactions-1)默认可能漏掉未处理的不完整记录，未承诺首次到达时间。两者都不能独自解决幸存者偏差。
- **拟验收顺序。** 有合法访问条件时，仅在开发与滚动数据质检区抽取 SPY、QQQ、AAPL 的 2019–2020 月末及下一交易日，另查 2019 年 GCI 换主体、CELG 最后交易和 2020 年 AAPL 拆股。保存原始代码、映射对照、查询上下界、接收时间、缺行原因和竞价标志。先比日线与主场竞价，再对发行人事件、独立来源和现金账。任何不能解释的时钟、主体、币种或价格口径冲突均隔离。通过抽样仍不能把 2016 年前的数据缺口消掉。

**来源排除。** [FINRA 使用条款](https://www.finra.org/terms-of-use)限制自动采集、数据库、软件和 AI 用途。复核后排除该网站的内容和有关的探索性统计，不用作日历、借券、模型或验证证据。此处仅指向许可说明。历史交收时间仍需从许可明确的来源另验。加拿大 CIRO 页面限制采集，删除先前对其交易单位分档的引用和临时缓存。加拿大 1 股和 100 股始终为假设对照，不以此断定历史下单资格。

### 如何核对论文、市场规则和数据说明

[文档出处索引](evidence/references.jsonl)每个地址一行。`audit_input` 转到计算清单，`git_revision` 指向固定提交，`doi_metadata` 保留对应 Crossref 元数据的指纹，`public_document` 记录所查公开文件或网页的指纹与下载时间。DOI 的指纹不代表全文。原件可能随时间变化，动态网页指纹也不代表其加载的所有外部内容。网页数不等于论文数、实测数据数或独立证据数。文献所用版本与阅读程度以 [RESEARCH.md](RESEARCH.md) 为准。

使用 `python -m audit.references` 检查新增引用是否入表。对公开页面记录所取文件的 SHA-256、字节数和 UTC 下载时间。不得把页面内的临时链接、签名参数或含凭据的地址存入索引。更新同一路径的版本时用 Git 历史保留旧记录，并重审受影响的论断。表格只存来源，不提供整页转载或自动获取受限数据的功能。

## 2. 美股数据采购的实际取舍

优先对比「能否用得到的历史信息重建下一笔交易」。下表为文档核验，商业数据库尚未做覆盖验收。

| 候选 | 用途与关键缺口 | 当前决定 |
|---|---|---|
| [Sharadar 直订](https://www.sharadar.com/subscribe) | [Stocks](https://www.sharadar.com/docs/stocks) 与 [Funds](https://www.sharadar.com/docs/funds) 从 1997-12 起，含活跃和已退市标的。[Actions](https://www.sharadar.com/docs/actions)、[股类主表](https://www.sharadar.com/docs/tickers)、[标普成分](https://www.sharadar.com/docs/sp500) 可联查 | 美股最值得先审的小额商业候选。先验 ETF、并购和退市样本，不预付年费 |
| [Norgate 套餐](https://norgatedata.com/prices.php) | Platinum 美、加可追溯至 1990，澳至 1992，含退市和历史成分。[FAQ](https://norgatedata.com/data-package-faq.php)列明缺退市收益、合并对价和成分公告日期等。长期标识为 assetid，历史交易所、当时 ticker 和基本面需另核 | [试用](https://norgatedata.com/freetrial.php)三周、历史两年。[Python 接口](https://pypi.org/project/norgatedata/)依赖 Windows 更新程序。[许可第 2 条 (vi)](https://norgatedata.com/subscribe/eula.php)限制个人账户下的公开 AI 服务，即使关闭训练。自用统计交易模型有单独条件。当前不接入，价格未确认 |
| [EODHD](https://eodhd.com/pricing) | 核查时 EOD All-World 展示 €19.99/月或 €199.90/年。[清单](https://eodhd.com/financial-apis/exchanges-api-list-of-tickers-and-trading-hours)要分别取得活跃与已退市。[退市说明](https://eodhd.com/financial-apis/delisted-stock-companies-data-2)将 2018 以前列为仅 EOD，2018 之后增加财务、分红及拆股，2021 之后增加盘中数据 | 便于多国抽样。边界年份、授权套餐、历史主体、退市完整性和本地货币仍须逐市场验收。不能由价格页推断所有数据均已包含 |
| [Massive 证券表](https://massive.com/docs/rest/stocks/tickers/all-tickers) | 可传历史日期和 active 状态。[K 线](https://massive.com/docs/rest/stocks/aggregates/custom-bars)默认考虑拆股，缺少符合条件的成交可缺一根。[分红](https://massive.com/docs/rest/stocks/corporate-actions/dividends)单独查询 | 可作交叉核对，问清时间戳、历史权益、竞价标志与[价格](https://massive.com/pricing)，未确认实际报价 |
| [QuantConnect Security Master](https://www.quantconnect.com/docs/v2/writing-algorithms/datasets/quantconnect/us-equity-security-master) ＋ [AlgoSeek](https://www.quantconnect.com/docs/v2/writing-algorithms/datasets/algoseek/us-equities) | 1998 年起的美股数据选项，有映射、退市、拆股、分红等。应核对退市现金处理和平台模型默认值 | 可作第二实现。平台访问、离线导出权和本地研究成本需分开询价 |
| [CRSP](https://www.crsp.org/research/crsp-us-stock-databases/)及机构授权财务库 | PERMNO 与历史关联表适合学术复现。新版 CIZ 和旧版 FIZ 的收益定义不同 | 现无许可。不要把 CIZ 已含的退市收益再加一遍。即便有 CRSP 也要读缺失退出的文献 |

### Sharadar 的具体核验卡

以其自营网站普通个人条款为准，其他分销渠道重新核价和核权。表内每格为美元月费 / 年费。研究期超过十年时，短套餐不能代替全期验证。

| [历史范围](https://www.sharadar.com/subscribe) | Prices | Bundle |
|---|---:|---:|
| 5 年 | 9 / 99 | 29 / 299 |
| 10 年 | 19 / 199 | 49 / 399 |
| 全历史 | 39 / 299 | 69 / 499 |

- [免费样例](https://www.sharadar.com/sample)只开放特定股票、SPY 等近五年内容，元数据范围较宽。可测字段，不可由今天的道指名单推断过去的股票池。本轮只核对文档。若后续获授权，ETF 研究先看 Prices，基本面分支证据充分后再考虑 Bundle。
- [历史价格](https://www.sharadar.com/docs/stocks)的 OHLCV 已做拆股等调整。`closeunadj` 是原始收盘，`closeadj` 还包括现金分红和分拆。`open × closeunadj / close` 至多是原始开盘估算，需核对舍入、单位与开盘成交条件。交易数量、5 美元门槛和成交额均使用当时名义口径。不得将总回报序列当作成交价。
- [标识](https://www.sharadar.com/docs/tickers)用 permaticker 区分股类，另建同一发行人的历史关联。`scalemarketcap`、`scalerevenue` 使用历史所见最大值，禁止用于历史股票池。`lastupdated` 不等于当日第一次可见时间。[FAQ](https://www.sharadar.com/docs/faqs)关于退市覆盖的自评仍需独立验证。
- [Actions](https://www.sharadar.com/docs/actions)的 `delisted.value` 在适用时是最后市值，不能除以股数当作清算回收。分别查 `acquisitioncash`、`acquisitionstock`。供应商以 [Celgene 为例](https://www.sharadar.com/blog/posts/corporate-actions-data)说明附条件权利未进入标准对价。交易所变更日期可能是估计值。股息除息记录还需配付款日和实际股数口径。
- [历史成分](https://www.sharadar.com/docs/sp500)包含季度快照与变动生效日期。若缺公告时点和开闭市边界，不能回填为事前已知。[财务](https://www.sharadar.com/docs/fundamentals)优先核对 ARQ、ARY、ART 与当时申报，MRQ、MRY、MRT 含后来的版本。[时点说明](https://www.sharadar.com/blog/posts/point-in-time-fundamentals-data)不能替代源文件秒级检查。
- [个人许可](https://www.sharadar.com/terms)限定个人非职业用途。受控机器和托管 AI 有不同条件，托管 AI 只允许有限摘录，禁止整张表、单一证券全历史或批量文件，并要求不训练且在 30 天内删除。无法确认条件时只让 AI 处理代码、合成样本和不可逆统计量。短订结束通常须在 30 天内清除含备份的原数据，完整付费年度或 12 个付费月有附条件留存例外。公开仓库仅放来源、版本、代码与获准发布且无法反推源数据的结论。购买前复核条款与执行环境。

**经济性。** 即便只算 299 美元年费，单个账户要把成本摊到资金的 1% 以下，期初资金也须超过 29,900 美元。研究预算可由多个实验共享。长期实盘必需的数据、推理与基础设施应按实际支付日扣除，和交易摩擦分列。[年费压力测算](RESULTS.md#付十年数据费要多赚多少才能追平)将一次费用和持续采购分开。尚未授权任何购买。

### 代码目录、分钟线和开盘成交

[FirstRate Data](https://firstratedata.com/b/22/stock-complete-historical-intraday) 的[公开目录抽查](RESULTS.md#退市代码在商业目录里能否查到)把 17 个旧代码和 8 个诊断代码与两张产品说明对照，保留重复项和找不到的名称。目录来自 2026 年 12 月 31 日的网页，仅用于判断能否找到历史样本。没有用这些公司构造股票池。

- [SPY](https://firstratedata.com/i/etf/SPY) 和 [QQQ](https://firstratedata.com/i/etf/QQQ) 个别页面列出的起点均为 2000-01-03，不能独自覆盖 1998–1999 预热。[字段说明](https://firstratedata.com/llms.txt)列明交易时段覆盖盘前盘后，原始口径仅 1 分钟与日线可选。示意字段只有时间、OHLCV，无法核对成交场所及竞价条件。必须另取开盘资料，验证 QQQQ 映射、缺失交易日和独立现金分派。样本起点和持续更新费不代表购买总价。
- [标普成分字段](https://firstratedata.com/fundamental-data/sp500-index-components/)区分公告日与生效日，历史标称从 2000 年 1 月起。演示限近 365 天。若采用，须另核消息的盘前或盘后时刻、生效边界和历史退出。它不能定义全市场流动性前 500 名。[许可](https://firstratedata.com/about/license)要求标注来源，并限制原数据分发。购买、托管和公开结果前再核具体产品授权。
- 需要查真实成交时，[Tick Data 的美股覆盖说明](https://www.tickdata.com/equity-data/)列至 1993 年。[逐笔文件 v4.7](https://s3-us-west-2.amazonaws.com/tick-data-s3/pdf/TickData_File_Format_Overview_US_Equities.pdf)包含交易场所、可组合的成交条件和更正信息。附录 D 的 O 指场所单一价格开盘交易，Q 为官方开盘参考信息。两者不宜相加统计成交股数。逐年核查编码适用条件，匹配历史主场和实际开盘时间，区分更正、首报、延迟开盘与重新开市。[FAQ](https://www.tickdata.com/equities-faq/)明确由第一、最后一笔构造的日线可能不同于官方开收盘。[另购代码映射](https://www.tickdata.com/product/corporate-symbol-maps/)提供换名和换场等事件，部分标识需要额外许可。完整交易细节、样本价格和使用许可待核实。

**采购顺序。** 先核已许可的免费通道和发行人原件，再向候选商核实能否提供小段旧代码、换主体和压力日的合规样本。样本应允许按当时已知的身份取数，并保留修订前的记录。只有当它减少关键缺口，才有理由考虑全期费用。没有订阅或联系任何供应商。

## 3. 美国以外的股票市场

先把当地股票、本地 ETF 和美国上市的海外 ETF 分成三种工具。用美元统一比较净值，同时保留当地币种、汇兑贡献、交易时段、预扣税和基金跟踪误差。美股时段交易一只日本 ETF，只能检验该基金的可交易表现。不能据此宣称日股选股已得到验证。

| 市场与顺序 | 地方规则和证据 | 进入正式研究前需要解决 |
|---|---|---|
| 日本，先做独立检验 | [JPX](https://www.jpx.co.jp/english/markets/other-data-services/j-quants-api/index.html)提供历史名册与日线。2018-10-01 起国内股票[原则上每手 100 股](https://www.jpx.co.jp/english/equities/trading/domestic/03.html)，当时尚有[一家例外](#日本交易单位的历史变更)，2019-07-16 起[T+2](https://www.jpx.co.jp/english/equities/clearing-settlement/tplus2-settlement-cycle/index.html)。本轮实际核了月末持仓容量和当月退市 | 零股交易渠道、现金股息、跨期证券关联和退市结算。最先检验机制能否迁移，小额实施单独评估 |
| 加拿大，优先评估落地 | [CDS](https://www.cds.ca/solutions/cds-key-initiatives/t-1)从 2024-05-27 起采用 T+1。按证券、币价和生效日期核验标准交易单位。[TSX 零股机制](https://www.tsx.com/en/trading/toronto-stock-exchange/order-types-and-features)另计 | 北美时段相近，需处理交叉上市、重复敞口和 CAD。区分标准交易单位和最低可委托股数。未验全历史本地个股数据 |
| 英国、欧洲主要交易所 | 适用的电子购买英国股票通常有 [0.5% 税费](https://www.gov.uk/tax-buy-shares)，豁免须查具体工具。英国[计划](https://www.gov.uk/government/publications/accelerated-settlement-t1)与[欧盟](https://www.esma.europa.eu/press-news/esma-news/one-year-go-t1-settlement-regulatory-framework-complete-now-lets-make-it)面向 2027-10-11 的 T+1 转换分别建表 | 先做低换手研究。区分英镑与便士、各国金融交易税、公司注册地、UCITS 可得性、汇率与净分红。不得对所有 ETF 或欧洲股票统一扣英国税 |
| 澳大利亚 | [ASIC Moneysmart](https://moneysmart.gov.au/shares/how-to-buy-and-sell-shares)说明常规股票结算 T+2。首批美股日线到悉尼开盘最短只有约半小时余量，见[时钟检查](RESULTS.md) | [Selfwealth 新持仓](https://help.selfwealth.com.au/hc/en-au/articles/360031496691-What-is-the-minimum-trade-value-I-can-buy)要求至少 500 澳元，佣金另计，[账户资格](https://help.selfwealth.com.au/hc/en-au/articles/360040402972-Am-I-an-Australian-Resident-for-tax-purposes)要求澳大利亚税务居民。仅作为该渠道的条件示例。另查配售、抵税、退市和 AUD |
| 香港 | 普通应税证券[买卖双方各 0.1%，向上取整至港币整数](https://www.hkex.com.hk/Services/Rules-and-Forms-and-Fees/Fees/Securities-%28Hong-Kong%29/Trading/Transaction?sc_lang=en)，豁免和历次调税分段。[整手与碎股](https://www.hkex.com.hk/Services/Trading/Securities/Overview/Trading-Mechanism?sc_lang=en)、[结算](https://www.hkex.com.hk/Services/Settlement-and-Depository/Settlement?sc_lang=en)分开查 | 每股每期手数、除权、配股、停牌、台风交易制度与固定征费。未经核验不外推日线成交 |

这是数据和执行的优先顺序，地区收益尚未排名。各地做了样例日历、规则和基金申报估值核查。海外基金不是交易所名册。除另行列出的东证月报外，尚未导入当地逐股交易所价格。券商、税收居住地、可交易产品未指定，不假定任何地区一定可开户、可买美国 ETF 或适用某个税率。

### 澳洲新仓门槛与汇率

- **渠道条件。** [Selfwealth 开仓与补仓说明，2026 年 5 月更新](https://help.selfwealth.com.au/hc/en-au/articles/360031496691-What-is-the-minimum-trade-value-I-can-buy)要求以参考收盘价计，不含佣金至少 500 澳元。市价委托另加随价格变化的余量，限价委托不加该项。[限价与市转限价](https://help.selfwealth.com.au/hc/en-au/articles/6479992466317-What-order-types-does-Selfwealth-offer-for-Australian-markets)的执行条件不同。[每笔 9.50 澳元](https://www.selfwealth.com.au/pricing)为核查时标准示例。研究另设的 2% 保护价、5 bp 开销及 1% 汇兑压力均为假设。未核实[客户资格](https://help.selfwealth.com.au/hc/en-au/articles/360040402972-Am-I-an-Australian-Resident-for-tax-purposes)、账户可用资金或[卖款提取](https://help.selfwealth.com.au/hc/en-au/articles/360060071111-Why-are-my-funds-not-available-for-withdrawal)以外的实时购买力。不使用交易所网页构建本项数据。
- **时间。** 用[悉尼测试日历](https://raw.githubusercontent.com/gerrymanoim/exchange_calendars/eb6e13dbd430ab3dfc9770d19a419defa99b626f/tests/resources/xasx.csv)每月最后交易日当地 23:30。截至该时点按[美联储发布安排](https://www.federalreserve.gov/releases/h10/default.htm)和[日期表](https://www.federalreserve.gov/releases/h10/releaseDates.json)取纽约 16:15 已过的最近周报。日期表在 2010–2021 年有 626 期，挑出 144 期，不在美国假日自行补数。读取前一周五列及最后一个非缺失的每澳元美元数。较旧的等宽文本在假日留空，如 [2010 年 12 月](https://www.federalreserve.gov/releases/h10/20101227/)最后一列，不能拆空格后向前压缩。
- **版本。** 在 144 期中，9 期目录日期和正文不同，单列，例见 [2010 年 5 月](https://www.federalreserve.gov/releases/h10/20100524/)、[2018 年 7 月](https://www.federalreserve.gov/releases/h10/20180730/)。另有 4 期更新日迟于发布日，其中 [2012 年 10 月 29 日](https://www.federalreserve.gov/releases/h10/20121029/)更新于 11 月 1 日，晚于悉尼 10 月末。135 期按署名日期的情景保留后四期，134 期再要求更新日期早于检查时点的纽约日期。更新也可能只涉及其他内容。两者都没有证明原版何时送达。
- **事后对照。** [H.10 日值](https://www.federalreserve.gov/releases/h10/hist/dat00_al.htm)在期内有 3,131 个工作日标签，包括 ND。按[定义](https://www.federalreserve.gov/releases/h10/about.htm)在纽约中午记录，取截止时已发生的最近非空日值，和周刊值相除再减一。此为事后比较，不作为当时输入。核对周报本身的末次日期也有 1 处不同。[2010 年 10 月 25 日周报](https://www.federalreserve.gov/releases/h10/20101025/)所载 22 日为 0.9813，日值表为 0.9784，保留差异。
- **数量。** 持仓标记 `P` 为 [EWA 申报](https://www.sec.gov/Archives/edgar/data/930667/000175272420015309/primary_doc.xml)的美元估值除以股数，再乘表内每美元 1.478415 澳元。62 个股类沿用原有普通股多头及公司等筛选条件。每项的最低股数为 `ceil(500 / P)`，代入 `股数 × P × 1.02 × 1.0005 + 9.50` 澳元。按已发布的 11 月 22 日参考值折美元。基金在次年 1 月 28 日申报，以上只描述价格单位。没有假定估值等于交易所收盘价或真实限价符合跳动档位。
- [汇率解析](audit/australia_fx.py)与[输入核对](audit/australia_inputs.py)区分原版字节和本次实际使用的字段。[结果](RESULTS.md#澳洲股价买得起一股能建立新仓吗)按两种日期范围报告。另用独立的日期计算、文本读取与逐股累加方法核对月末日期、汇率、整股数和资金门槛。

### 欧洲监管数据的三个时钟

这项[实测](RESULTS.md#欧洲监管名册能否重建当时可交易的股票)来自 [ESMA Registers](https://www.esma.europa.eu/publications-and-data/databases-and-registers)，原始监管资料可以免费获得。按[使用说明](https://registers.esma.europa.eu/publication/legalNoticePage)披露，本项目自行完成筛选、聚合、计算变化及与 SEC 持仓的交叉核对。ESMA 未对研究、产品或结论作背书。仓库只给出程序、来源、指纹与汇总。三个时钟分别记录文件生成、实际公开或收到、监管规则起效。另存统计所属期。`CreDt` 是报文生成时间，历史下载完成时间无法由它推断。

- **FIRDS 证券资料。** [11 月 30 日目录](https://registers.esma.europa.eu/solr/esma_registers_firds_files/select?q=*&fq=publication_date:%5B2019-11-30T00:00:00Z+TO+2019-11-30T23:59:59Z%5D&wt=xml&indent=true&start=0&rows=100)和[12 月 7 日目录](https://registers.esma.europa.eu/solr/esma_registers_firds_files/select?q=*&fq=publication_date:%5B2019-12-07T00:00:00Z+TO+2019-12-07T23:59:59Z%5D&wt=xml&indent=true&start=0&rows=100)各取两部分 `FULINS_E`。按 ISIN 加交易场所 MIC 识别，按原报文字段比较。[2020 年字段说明](https://www.esma.europa.eu/sites/default/files/library/esma65-11-1193_firds_reference_data_reporting_instructions_v2.1.pdf)第 2.3.4.2.11–13、54 和 57 项及第 2.4.3 节用于解读。`FrstTradDt` 可指获准交易、首次成交、首次委托或报价，老工具还可能是近似值。`TermntnDt` 的最后一天在日期跨度内。`NtnlCcy` 指名义币种。`PblctnPrd/FrDt` 对应此版详情开始发布的日期。`RlvntTradgVn` 也不能直接代表客户下单路径。担心回填时应从每份完整文件、增量与失效记录按时复建，不能将周六生成的文件视为周五已见。
- **二级场所。** [ISO 10383 常见问题第 3 页](https://www.iso20022.org/sites/default/files/media/file/FAQ_ISO_10383_January2023.pdf)说明运营与板块的层级。[当前表](https://www.iso20022.org/sites/default/files/ISO10383_MIC/ISO10383_MIC.csv)只解释德国查询失配，不能据此补齐历史。按[条款](https://www.iso20022.org/sites/default/files/2020-02/ISO10383_Terms_of_use.pdf)不在仓库发布代码表。当地交易所须另查历史开盘方式、暂停时段、结算币种、报价单位、最小价差和委托量。
- **FITRS 透明度资料。** 按[目录](https://registers.esma.europa.eu/solr/esma_registers_fitrs_files/select?q=*&fq=creation_date:%5B2019-11-30T00:00:00Z+TO+2019-11-30T23:59:59Z%5D&wt=xml&indent=true&start=0&rows=100)取得 11 份完整文件和[6 月](https://fitrs.esma.europa.eu/fitrs/DLTECR_20190621_1of1.zip)、[9 月](https://fitrs.esma.europa.eu/fitrs/DLTECR_20190923_1of1.zip)两次增量文件。旧版 XML 格式与新版分开解析。[后续下载说明](https://www.esma.europa.eu/sites/default/files/2023-12/ESMA65-8-5240_FIRDS_Transparency_Download_Instructions.pdf)说明完整文件的记录保留范围，ISIN 级历史结果有 18 个月限制。仅比较报告期恰为 2018 全年的 `YEAR`，不将 `ESTM`、`FFWK` 当成年度值。日均成交额以原报文欧元计。所有同键重复行整组隔离。
- **生效期另查。** 最早的测试档案已在 3 月 2 日生成。[3 月 6 日公告](https://www.esma.europa.eu/press-news/esma-news/mifid-ii-esma-makes-available-results-annual-transparency-calculations-equity)列明 4 月 1 日起适用。[6 月 21 日更正](https://www.esma.europa.eu/press-news/esma-news/mifid-ii-esma-makes-available-updated-results-annual-transparency-calculations)拟于 7 月 8 日起适用。[7 月 7 日说明](https://www.esma.europa.eu/press-news/esma-news/update-annual-equity-transparency-calculations-%E2%80%93-application-tick-size-regime)暂缓对主流动性池位于第三国、在欧盟最相关市场日均不足一笔的特定股票强制执行新最小价差。[9 月 23 日更新](https://www.esma.europa.eu/press-news/esma-news/esma-publishes-updated-results-annual-transparency-calculations-equity-and)自 9 月 30 日起适用至 2020 年 3 月 31 日。例外针对最小价差，不能扩大为全部成交额作废。
- **SARIS 监管措施。** [MiFID II 第 32 条](https://www.esma.europa.eu/publications-and-data/interactive-single-rulebook/mifid-ii/article-32-suspension-and-removal)与[第 52 条](https://www.esma.europa.eu/publications-and-data/interactive-single-rulebook/mifid-ii/article-52-suspension-and-removal)涉及不同场所。[查询帮助](https://registers.esma.europa.eu/publication/helpApp)旧例使用 `startDate`，本次试取返回 400。改用 XML 实际返回的 `effectiveFrom`，筛选 2019 年第 4 季 UTC 生效的母记录。核对 `numFound`、唯一键、状态与时段。所有 `timestamp` 的日期均与生效日不同，不拿当前索引时间作历史首次公告时间。查询结果可能随网站重建索引而变化。

源文件见[主清单](evidence/round1.json)中 `firds_`、`fitrs_` 和 `saris_` 项，[程序](audit/europe.py)检查分卷名、业务标识、UTC 日期、格式和重复情况。[范围说明](spec/europe.json)将预先指定的核对与看到数据之后的追查分开。

### 汇率的来源与时钟

- [欧洲央行 API](https://data.ecb.europa.eu/help/api/data)取得[六种货币对欧元日值](https://data-api.ecb.europa.eu/service/data/EXR/D.AUD+CAD+GBP+HKD+JPY+USD.EUR.SP00.A?startPeriod=2019-11-25&endPeriod=2019-12-03&format=csvdata)。2019-11-25 至 12-03 共七个观测日，42 个数。取同日每欧元相应币种数除以每欧元美元数，欧元自身分子为 1。[公布说明](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html)通常约中欧 16 时更新。不能把参考时刻当发布时间。按[版权说明](https://www.ecb.europa.eu/services/disclaimer/html/index.en.html)注明，交叉汇率、基点差和购买力变化均为本研究重新计算。
- [加拿大央行](https://www.bankofcanada.ca/rates/exchange/daily-exchange-rates/)的[同窗日均汇率](https://www.bankofcanada.ca/valet/observations/FXUSDCAD/json?start_date=2019-11-25&end_date=2019-12-03)单位是每美元加元数。[计算说明](https://www.bankofcanada.ca/rates/exchange/background-information-on-foreign-exchange-rates/)中通常取美东 8 时至 16 时的分钟中间报价截尾平均，假期前另有规定。发布可延迟。[使用说明](https://www.bankofcanada.ca/terms/)限定统计分析用途。本研究用来做估值敏感性分析，结果为自行换算。
- [美联储 H.10 说明](https://www.federalreserve.gov/releases/h10/about.htm)给出纽约中午参考值，部分币种以相反方向报价。[发布安排](https://www.federalreserve.gov/releases/h10/)通常是下一周周一 16:15，联邦假期顺延。以具体历史发布页核对日期。以上三种参考都不能代表可成交的买卖价，不能假定基金按同一时点换算。
- [核查代码](audit/currency.py)利用每份申报只有一个所选货币汇率的特点，与同日后发的 H.10 对方向和量级进行交叉核对。估值与交易汇率分表，禁止把换汇费与已经含加价的成交汇率重复相加。美股上市的海外 ETF 投资者直接以美元交易，其基金层面的汇兑与个人直接投资当地股票不同。

### 证券交易税按工具和日期判断

[交易税试算](RESULTS.md#相同换仓次数的交易税)用人工核读的法律和申报示例。[取值表](spec/tax_cases.json)记录版本和原文指纹。只让同一组假定成交经过不同计税规则，未把八个市场的基金持仓强行贴上应税标签。

- **英国。** 以 2019-11-30 的 [Finance Act 1986 第 87 条](https://www.legislation.gov.uk/ukpga/1986/41/section/87/2019-11-30)和[第 99 条](https://www.legislation.gov.uk/ukpga/1986/41/section/99/2019-11-30)为准。普通应税电子购股协议按对价 0.5% 计 SDRT，每笔税额四舍五入到便士，半便士进一。不要沿用[纸质转让的门槛](https://www.gov.uk/tax-buy-shares)。外国公司也可能因英国登记册或股票配对等条件落入范围。获认可成长市场交易且未在其他市场正式上市等情形另判。对照 [BT](https://www.sec.gov/Archives/edgar/data/756620/000119312519154789/d738563d20f.htm)普通股和 [Motif](https://www.sec.gov/Archives/edgar/data/1674657/000110465919021186/a19-2933_120f.htm)关于 AIM、其他上市与认证条件的说明。按[同期 SI 2014/911 第 3、5 条](https://www.legislation.gov.uk/uksi/2014/911/2019-11-30)，符合定义的开放式 UCITS 投资公司且份额在受监管市场或多边交易设施交易等条件满足时，转让该类 ETF 份额豁免。基金自己买英国股票仍要单独判断。英国法规资料属 Crown copyright，依 Open Government Licence v3.0 使用。
- **法国。** [BOI-TCA-FIN-10-10，2015-12-21](https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/bofip-vigueur/records?where=identifiant_juridique%20%3D%20'BOI-TCA-FIN-10-10'&limit=1)说明有偿取得、所有权转移、合资格市场、法国总部、前一年 12 月 1 日市值超过 10 亿欧元等条件。部分境外代表凭证也涉及此税。FCP、SICAV 等集合投资份额含所述 ETF 不在这一范围。[2018-12-17 公告](https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/bofip-vigueur/records?where=identifiant_juridique%20%3D%20'ACTU-2018-00144'&limit=1)更新 2019 年名单。[TOTAL](https://www.sec.gov/Archives/edgar/data/879764/000163462119000019/total-form20f.htm)和 [EDAP](https://www.sec.gov/Archives/edgar/data/1041934/000117184319002377/f20f_041219p.htm)分别报告列入、未列入该版。未取得完整历史名单及所有修订，不能用今日名单倒推。[TotalEnergies 后续年报脚注 19](https://www.sec.gov/Archives/edgar/data/879764/000110465925029751/tot-20241231x20f.htm)与[BOI-TCA-FIN-10-30，2025-05-28](https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/bofip-vigueur/records?where=identifiant_juridique%20%3D%20'BOI-TCA-FIN-10-30'&limit=1)对读，2019 情景按 0.3%，自 2025-04-01 起的情景按 0.4%，不把新费率套到 2025 年第一季度。净额示例仅核算已指定交收组，选择理论交收日、延期结算等选项需另核。来源为法国 Ministères économiques et financiers / DGFiP，[BOFiP-Impôts 在行资料](https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets?where=search%28%22bofip%22%29)，数据集更新至 2026-12-24，依 [Licence Ouverte v2.0](https://www.etalab.gouv.fr/wp-content/uploads/2017/04/ETALAB-Licence-Ouverte-v2.0.pdf)使用。
- **香港。** 交叉阅读在 2019 年提交的[中国移动](https://www.sec.gov/Archives/edgar/data/1117795/000119312519123895/d657194d20f.htm)、[中国联通](https://www.sec.gov/Archives/edgar/data/1113866/000119312519114225/d638738d20f.htm)与[保诚](https://www.sec.gov/Archives/edgar/data/1116578/000104746919001527/a2238062z20-f.htm) 20-F 印花税说明。对适用的普通股，以对价和价值孰高计算，假定两者相等，买入和卖出均按每满或不足 1,000 港元收 1 港元。独立单据逐张向上取整。须查登记地、当时适用税率及是否涉及另付 5 港元的转让文书。这里只评估 2019 所述的从价部分，不认定所有年份、所有香港相关证券均适用。

历史主表至少需要法律依据、发布时间、生效与终止时间、登记及注册地、应税清单版本、证券和凭证映射、豁免文件、交易与交收日期、币种、收费方向、归集键、舍入规则、中介实扣和更正时间。未知时标作待核，一律禁止默认零税。

### 个人账户要按身份与产品逐层核实

以下为条件分支，使用查阅时版本说明要保存的资料。未确认居住地、身份、账户性质与税务年度之前，不给个人套用税率，也不用同一条规则倒推整段历史。基准与策略给相同账户条件。

- **可买性。** 区分交易所挂牌、产品法律结构和注册地、经纪商签约主体、客户地区与零售或专业身份。[欧委会 PRIIPs 说明](https://finance.ec.europa.eu/consumer-finance-and-payments/retail-financial-services/key-information-documents-packaged-retail-and-insurance-based-investment-products-priips_en)列出有关投资产品的关键信息文件要求。须逐个核实投资者能否买入、增持或仅可平仓。不能假设美国挂牌产品能在任何渠道开户交易。若改用 UCITS 产品，保留各自成立时间、计价与资产货币、基金内扣税、实际分派或累积、交易时段和跟踪误差。
- **股息到手金额。** 对符合条件的非美国税务居民个人，美国来源且与在美经营无实际联系的普通股息通常按毛额适用 30% 预扣，符合协定才可能降低。[IRS 一般规则](https://www.irs.gov/individuals/international-taxpayers/taxation-of-nonresident-aliens)、[预扣时间](https://www.irs.gov/individuals/international-taxpayers/withholding-on-specific-income)、[Publication 515](https://www.irs.gov/publications/p515)、[协定表](https://www.irs.gov/individuals/international-taxpayers/tax-treaty-tables)、[W-8BEN 说明](https://www.irs.gov/forms-pubs/about-form-w-8-ben)。须核实受益人、凭证有效期和收入类别。基金资本利得分配、利息类或其他分配可能另有处理。分列来源地预扣、税收抵免、当地应纳与实际退税日，不将同一层税二次扣减，也不把股息税率套在价格涨幅上。
- **同一证券的短期回补。** 对适用的美国应税个人账户，[IRS Publication 550](https://www.irs.gov/publications/p550)说明亏损卖出前后各 30 天购入实质相同证券等情形，亏损抵扣可能递延，通常需要调整替代批次成本和持有期。[Rev. Rul. 2008-5](https://www.irs.gov/pub/irs-drop/rr-08-05.pdf)中的 IRA 或 Roth IRA 回补例外不可照搬一般处理。还需按除息日附近符合条件的持有天数核验合格股息。加拿大 [CRA T4037](https://www.canada.ca/en/revenue-agency/services/forms-publications/publications/t4037/capital-gains.html)的表面亏损还检查交易后第 30 天本人或关联人是否仍拥有或有权买入替代财产。英国 [HMRC CG51560](https://www.gov.uk/hmrc-internal-manuals/capital-gains-manual/cg51560)的同日和随后 30 天匹配有同类、身份和居住条件，影响成本识别。三套规则分开建模。不能简单将跨月当作超过 30 天，或把每次快速回补都记成永久损失。
- **大账户的非交易风险。** [Form 706-NA 说明](https://www.irs.gov/instructions/i706na)对去世时无美国住所且非美国公民的人适用专门定义，该住所判断可能不同于所得税居民身份。按美国法律设立的公司股票一般属于美国境内财产。死亡时美国境内财产价值连同规定的赠与税特定豁免和调整后应税赠与额合计超过 60,000 美元，通常触及执行人的申报义务。该数额是申报门槛，不能据此计算应纳税额或设定单个券商账户上限。10 万美元方案需按全部资产、产品结构和[遗产税协定](https://www.irs.gov/businesses/small-businesses-self-employed/estate-gift-tax-treaties-international)核实，不能由上市地直接判断。此类风险单独记录，不从历史日收益中任意减一笔。

在获得足够信息前，先给出扣交易及必要运行成本、未扣个人所得税的共同口径，另列情景。未来只需法域、身份类别、账户类型、经纪商和产品资格等最少资料。研究仓库不存身份证件、税号、表格原件或账户明细。

### 日本交易单位的历史变更

[JPX 英文索引](https://www.jpx.co.jp/english/equities/improvements/unit/03.html) · [日文统计和例外](https://www.jpx.co.jp/equities/improvements/unit/03.html) · [拆并股说明](https://www.jpx.co.jp/english/equities/improvements/unit/02.html) · [变更明细 XLS](https://www.jpx.co.jp/english/equities/improvements/unit/p6b22i00000036ja-att/nlsgeu000001nx7a.xls) · [2018 年月报索引](https://www.jpx.co.jp/english/markets/statistics-equities/price/00-archives-08.html) · [九份中的第一份](https://www.jpx.co.jp/english/markets/statistics-equities/price/b5b4pj000002ijta-att/st1_201809.pdf) · [退出日期](https://www.jpx.co.jp/english/listing/stocks/delisted/archives-08.html) · [事前约定](spec/japan_transition.json) · [文件清单](evidence/japan_transition.json)。

- 变更表截至 2018-10-01，1,539 项历史代码不重复，有 101 个生效日期、147 个交易单位变更日期。原单位为 1、10、50、500、1,000、2,000 股的分别有 334、23、9、39、1,133、1 条，均改为 100 股。1,147 条有同时拆并股备注且交易单位先于法定日期变化。备注横线仅视为该表未列同时操作，不能排除别的公司行为。独立保留两列日期，不能拿后来的汇编当实时可见的预告。
- [单位换算](audit/japan_units.py)按备注把旧股数除以新股数，记为 `r`。新整手金额除以旧整手金额，得到 `r × 新单位 ÷ 旧单位`。保留精确分数，未知文本停止。极端的两项上升来自表列 20 合 1 与 100 合 1，未逐项取得独立公告。新单位价格只按旧收盘价乘 `r` 做机械换算，未用前后行情之比推断股数。
- [月表核对](audit/japan_transition.py)读取 2018 年 9 月九份股票行情表、18 个交易日。3,649 个代码剔除 1 个优先股、2 个出资证券、6 个外股及 28 个专业市场标的。3,612 个境内记录中 138 个有两段报价，115 个标注合股，其中 110 个属于目标批次。逐行核对开高低收日期与价格范围，月报能印证两段价格及合股标记，不能独立确认合股倍数。合股前最后报价早于 9 月 25 日的两家按各自最后报价取价，仅作机械换算。
- 以历史代码唯一匹配 133 家。日文名称经全半角、空格及公司后缀处理后 123 家相符，9 家普通股字样被截短，1 家名称短最后一个字符。剔除后者时，三个预算的误判由 86、37、8 变为 85、37、8。发行人层面的独立核验未完成。只检验交易所资料在这一事件中的相容性。
- 9 月名册 21 起退市，报价表能找到其中 20 起且日期相符，缺 9 月 3 日退市的一起。月报有 27 个境内代码印 1,000 股，23 个到 10 月 1 日改制，3 个当月已退市，余下 1 个与交易所明确列出的例外日期相符。10 月 12 日有两起现金收购退市，另一只 9 月已印 100 股，变更记录也早于 9 月。归档网页编号每年变动，按年份选择并校验指纹。
- 独立以 Calamine 读取 XLS，Poppler 按版面抽取 9 份 PDF。对照 133 行的换算倍数、首行印刷单位、旧段首尾日及收盘价、可见的新段首日，全部相同。第二套解析器只能排查读取错误，两者共用来源。11 份输入共 3,740,893 字节，第二目录复取全部与原文件相同。[JPX 使用条件](https://www.jpx.co.jp/english/term-of-use/index.html)适用于个人非商业核验，不再发布原表、逐行报价或名单。

### 日本按一股交易的例子

只作条件分析，不假定能以用户的居住地、税务身份或账户开通，也不把现有产品倒推到 2019 年。日本单元未满股为小于一个交易单位的整数股，与可买 0.1 股的服务有别。未登录、未申请服务、未查询个人资格。

- Monex [ワン株交易规则](https://info.monex.co.jp/wankabu/rule.html)允许 1 股起、单笔少于一手。若已累积到整手，整手部分要转回普通股票渠道卖出。原本就以一股为交易单位的品种、ETF、REIT、外国股、优先股、整理股和专业市场等不适用。[可交易范围](https://info.monex.co.jp/wankabu/meigara.html)和[柜台成交说明](https://info.monex.co.jp/wankabu-otc/about.html)区分券商作对手方和转交执行，两者由券商按证券指定。一般资料见[使用条款](https://info.monex.co.jp/policy/sitepolicy.html)。上次东京截面没有历史产品资格，不能据规则倒推出实际可买股票数。
- [普通账户网上费率示例](https://info.monex.co.jp/wankabu/tesuryou.html)的买入费为零，卖出 0.55%，最低 52 日元，佣金不超过卖出金额。NISA 条件另列，不能默认适用。买单仅市价，按涨停价做资金检查。触及[交易所基准价和涨跌幅上限](https://www.jpx.co.jp/english/equities/trading/domestic/06.html)的特殊报价、公司行为和扩大限制等需逐日查，不能固定用昨收加 2%。示例只对普通档位按日元计算，不作实际委托。
- [服务时段](https://info.monex.co.jp/wankabu/index.html)与[交易规则](https://info.monex.co.jp/wankabu/rule.html)给出日本时间当日 11:30 截止，约 17:30 后收下一交易日的委托。通常按[午后开盘](https://www.jpx.co.jp/english/equities/trading/domestic/01.html)成交，可能无价格或量不足而失败。一般约 16:10 后反映结果。改量须撤单重报，只有当日有效。以交易日算第一营业日，第三营业日交收。另核订单类别、撤单状态和身份切换。
- [J-Quants V2](https://jpx-jquants.com/en/spec/eq-bars-daily)当日未复权午后开盘字段 `AO` 只在 Premium 的分时段字段中，其他方案直接省略键。缺键、空值、停牌和未成交分开。不能按普通日线首笔、午后最低价或收盘价成交。即便有 `AO`，它也不是经纪商的成交回报。开盘时刻、合格资产与实际资金预留比每笔买入费是否为零更先决定能否实施。

### 日本数据的关键陷阱

1. [J-Quants V2](https://jpx-jquants.com/en/spec/) 需要[注册和访问凭据](https://jpx-jquants.com/en/spec/quickstart)。[方案表](https://jpx-jquants.com/en/spec/data-spec)列出 Free 两年且延迟 12 周、Light 五年、Standard 十年、Premium 二十年。名册和 OHLC 的数据起点为 2008-05-07，各字段可用年限还受数据起点限制。
2. [历史名册](https://jpx-jquants.com/en/spec/eq-master)对非营业日返回下一个营业日。请求早于覆盖起点的日期也可能返回起点快照。必须核对响应的日期和预期，否则中止。历史退市证券可在当时的名册中查找，但不含完整前身后继和上市退市时间线。与[新上市](https://www.jpx.co.jp/english/listing/stocks/new/index.html)、[退市](https://www.jpx.co.jp/english/listing/stocks/delisted/index.html)和公司公告交叉。
3. [日线](https://jpx-jquants.com/en/spec/eq-bars-daily)限东证常规竞价，复权涵盖拆合股与部分配股，不含现金分红。配股假定全部行权。下载文件须按[调整说明](https://jpx-jquants.com/en/spec/eq-bars-daily/adj)处理。[股息接口](https://jpx-jquants.com/en/spec/fin-dividend)在方案表属 Premium，通知历史始于 2013-02-20，更早已公告的股息没有自动承接。分预测、决定、修订、除息和预计支付日。
4. [更新时间](https://jpx-jquants.com/en/spec/data-update)约为日本时间 16:30 行情、17:30 次日名册，次日上午 8 时可能再更新。以实际到达时间入库。[更正记录](https://jpx-jquants.com/en/spec/fix-data-info)显示历史文件会替换，包含名册、配股调整及财报计划，保存版本差异。[JPX 公开日报](https://www.jpx.co.jp/english/markets/statistics-equities/daily/01.html)仅覆盖近期，月度资料会滚动下线。
5. [2023 年推出时官方价目](https://www.jpx.co.jp/english/corporate/news/news-releases/6020/20230403-01.html)为每月 0、1,650、3,300、16,500 日元。此次当前公开定价入口受限，这些数字只作历史参照，不能作为采购报价。未注册、未付费、未下载受限数据。

## 4. 应怎样保存历史信息

以下是下一阶段的数据规范。现有代码只实现了用于首轮核查的子集。

| 记录 | 最低字段和约束 |
|---|---|
| 证券身份 | 不变的证券 ID 和独立发行人 ID，股类、当时交易所 MIC、交易币种、单位、ticker 的起止有效区间和获知时间。CIK、ISIN、供应商 ID 只作可核对的桥接，容许一对多。区间重叠、反向或标识重用须隔离 |
| 名册与状态 | 上市、首日可交易、暂停、恢复、转板、转 OTC、注销、最后交易和后继证券分开。未来知道的最后交易日不能作预测信号。记录请求日期、实际返回日期、记录来源和完整性 |
| 日线与报价 | 本地交易日，UTC 开闭市、缩短交易、竞价和常规时段，原始 OHLCV、报价单位、货币、价格类型、交易条件、发布时间及数据版本。总回报序列和原始现金账双轨保存 |
| 公司行为 | 公告、有效、除权、登记、付款、实际入账时间，原始股本单位、现金、换股比例、权利价值、税和可选方案。拆股改变持有数量及待成交订单，分红应收与可动用现金分开。禁止复权后再次记分红 |
| 财务与文字 | 期间起止、币种、单位、维度、合并范围、标准标签与自定义标签、原文 URL、文档哈希、接收、首次公开、修订、抓取时间及历史版本。单季数与年内累计值先分清。计算差分时只用当时已发布的两个版本 |
| 实验输入 | 提取脚本提交号、供应商版本、文件 SHA-256、交易日历和时区版本、参数、失配样本及排除原因。写入新快照，禁止覆盖旧原件。只在许可期限内保留 |

**时点规则。** 有效时间回答“这条记录描述哪一天”，可用时间回答“那时能否知道”。原始 SEC 文件先从受理时间、实际公开时间和可证实的发布延迟中取保守的可用时点。供应商加工数据还要加入首版交付和运算完成时间。历史重建依赖有证据的公布时钟，不能把今天下载时间当成当年的发布时间。前瞻采集以真实首次取得时间为准。

**首轮已实现的边界。** [披露核查](audit/disclosures.py)对单一公司、期间和概念核对三份原始 XBRL 实例、两次 8-K 附件和准则转换表。另用[合成事件](tests/test_disclosures.py)验证严格的 `as_of` 查询。只有同一个会计含义的记录才可比较版本。以受理、公开、收到、处理完成四个时刻的最大值为门槛，缺时钟不放行，通过后按原始受理先后取版本，避免迟到的旧文档撤销修订。同一受理时刻冲突时停止。该示例不处理撤稿或多证据源合并，不能把受理日赋给所有时钟。SEC [索引说明](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)还指出部分晚间文件次工作日传播，季度索引可在事后更正。[接口延迟](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)是传播之后的典型处理时长，不是上限。

若只有公告日期，至少按该日当地结束后才可见处理，并附加延迟压力。若连首次公开日期也无法证明，移出主试验。`as_of(cutoff)` 只能访问可用时间不晚于截止时刻的记录，选当时最后版本。加入未来的修订、退市、股价和拆股后，旧时点的信号、持股数量和委托必须保持不变。

重整和并购另存旧证券数量、事件前及生效后的发行主体、可选择的最小单位、持有人资格、文件版本、指令截止、未指示时的默认条款、资金预留、可获证券、零碎股规则、应收现金、到账和可转让时刻。若总回报字段已经包含退出价值，另列一致性检查，不能再加一遍入账。按案例保存[冲突原件和处理依据](RESULTS.md#破产重整中选择和取整的影响)。先查官方分配通知、合同修订件和对应券商的事件单，做不到时明确标注未核并保留敞口。

## 5. 成交与资金账的最低要求

- **时钟。** 当日收盘信息全部可用后生成目标，最早到有资格参加的下一次正常交易时段成交。记录发单、进入经纪商、转发、交易所截止、开盘和实际回报时间。纽约、[Arca](https://www.nyse.com/trade/auctions) 与 [Nasdaq](https://www.nasdaqtrader.com/content/productsservices/trading/crosses/openclose_faqs.pdf)的机制及历史版本不同。券商截止可以更早。开盘时点延后、未开盘、无有效交易、熔断和部分成交均须支持。
- **异常日。** [七个异常日复核](RESULTS.md#日线开盘价能证明可以调仓吗)表明，要把证券状态、全市场暂停、单个交易场所中断以及经纪商路由分别记录。逐笔留原成交与后续撤销、更正和复牌顺序。没有证据时，禁止用次日新增的现金填回上一开盘，也不将当日高低点作为限价单成交依据。
- **数量与跳空。** 按下单前已知的可用现金、参考价和费用确定整股数量。不能先看开盘价再回填数量。现金上限严格的买单可用带保护价的开盘限价单，成交假设单列。没有竞价明细时，价格触及限价不自动认定成交。持有至翌日的跳空全额计入。
- **费用和流动性。** 按实际券商与历史版本拆出佣金、平台和监管费用、税费、半点差、滑点、影响、外汇与整股余款。若以真实成交偏差计价，不再叠加已包含的点差。成交上限先用滞后成交额，开盘容量另需竞价量，全天成交量不能证明开盘能全部成交。按交易金额分桶检查撤单、延迟、部分成交及清仓天数。
- **低流动性。** [SEC 2018 备忘录](https://www.sec.gov/files/thinly_traded_eqs_data_summary.pdf)表 1 的 2017 年第四季度样本中，日均股数不超过十万的占全 NMS 证券数量一半、股数成交量 1.78%。单看普通股，符合该条件的为 1,301 / 4,656，不能照搬全体比例，也不能用股数替代成交金额。个股池先限定流动性，单列小盘股的点差、拍卖容量与无法退出率。
- **账户与结算。** 美股常规股票从 T+3 到 [2017-09-05 起 T+2](https://www.sec.gov/newsroom/press-releases/2017-68-0)，再到 [2024-05-28 起 T+1](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins/new-t1-settlement-cycle-what-investors-need-know-investor-bulletin)。按成交时适用规则和结算日历计算。主情景只动用已结算现金。允许使用未结算卖款的情景须核实[现金账户规则](https://www.federalreserve.gov/frrs/regulations/section-2208-cash-account.htm)和[经纪商限制](https://www.fidelity.com/learning-center/trading-investing/trading/avoiding-cash-trading-violations)，逐笔追踪资金来源、防止善意违规与搭便车。不能将主情景的保守自限写成所有账户的法律要求。
- **经纪商只作示例。** [IBKR 美股收费](https://www.interactivebrokers.com/en/pricing/commissions-stocks.php)区分 Fixed、Tiered、Lite。Lite 有居民与账户条件，特定开闭盘、盘外、低于一美元等订单的月度股数占比超过 10% 涉及另行计费。不能把每天开盘换仓默认成免费。[碎股](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins/fractional-share-investing-buying-slice-instead-whole-share)的成交时段、订单类型、合并路由和转出都要核实。[经纪商说明](https://www.interactivebrokers.com/en/trading/fractional-trading.php)还提示资格可能改变。
- **利息与外汇。** [IBKR 利息](https://www.interactivebrokers.com/en/accounts/fees/pricing-interest-rates.php)示例中，美元首 10,000 不计息，净资产低于 100,000 还会按比例影响适用利率。当前规则不回填过去。基线闲置现金按零，另比真实分层计息与可购买的短债。后者需要最小面额、买入、到期、结算和再投资。[SOFR](https://www.newyorkfed.org/markets/reference-rates/additional-information-about-reference-rates)和 DTB3 只能作为参照。[示例外汇费表](https://www.interactivebrokers.com/en/pricing/commissions-spot-currencies.php)的低档手动换汇有最低费用，自动换汇通常含约 0.03% 调整，二者分开建模。
- **借券与杠杆推迟。** [Reg SHO](https://www.sec.gov/investor/pubs/regsho.htm)的 locate、逐日借券可用量、[借费和抵押金](https://www.interactivebrokers.com/en/pricing/short-sale-cost.php)、召回、强制回补、股息补偿、保证金变化及隔夜缺口须独立验证。卖空成交量、存量空头头寸和[交割失败](https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data)都不能代替当时的可借库存。[每日重置杠杆基金](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-alerts/sec)也不能用现货累计收益乘倍数代替。

### 哪个时间控制一条记录能否读取

[历史时点检查](audit/asof.py)把数据源、稳定证券标识、具体字段和经济生效时刻合成一个键。保留源版本序号、带时区的发布时间、接收时间、核验完成时间和载荷指纹。同号冲突、时间倒置和载荷变化报错。按纽约市场年界划分研究期，在使用前先检查时间和版本，仅命中有效记录才调用内容读取函数。事件公告和实际生效分开建键。缺测、待核、撤回和已完成分别处理。只含日期而没有时点的真实记录，不能未经考证填入当地零点。

**恰好卡在截止时刻怎么办。** 发行人公告、退市文件、持股披露的“最早可能”统计允许恰在截止时刻受理。日线质量检查也把端点计入供应商覆盖。拟用于决定持仓时，[读取程序](audit/asof.py)要求信息在截点之前已完成校验，等于截点要等下一次复核。[边界回查](tests/test_reading_clock.py)遍历三批公告、持股与退市相关六份清单的 440 个受理时间字段，分别加 0 和 60 分钟，均无恰好落在美东 17:30、22:00 或 23:30 的记录。这里扩大组合范围只为排查相等情形，字段可能重复，不能视为独立公告或真实收件时间。未来应以接收日志重查，尤其注意按整点记时的批量文件。

[合成示例](audit/asof_fixture.py)不要求市场原件。[七个检查时点](RESULTS.md#更正一到历史决策应该读哪个版本)覆盖纽约夏令时切换。训练标签要求终点严格早于隔离边界，按拟合时点限定可见信息。标签跨度和交易所日历决定真实隔离长度，示例日期仅用来检验边界。调用方仍须保留不可改写的到达日志、真实版本顺序、分开的终检目录和访问权限。这个读取示例只对经由它调用的内容生效，不能替代物理隔离。

### 虚构回执的账务验收

[单证券样例](audit/cash_fixture.py)用虚构交易日及日内分钟表示先后，明确指定一张终态确认。[记账检查](audit/cash_identity.py)和[自动测试](tests/test_cash_fixture.py)只处理一笔买入、一次拆股、一次除息和一笔卖出。仅在该样例里限定先完成买款交收，再发生公司行为。没有多标的撮合、真实交易日历、实际竞价、排队、交收风险或经纪商连接。

- 可用现金等于已结算现金减挂单预留、减已确认待支付买款。账户权益等于已结算现金减应付买款，加应收卖款、应收净分派以及按未复权价计算的持股价值。预留只占用现金，不能再从权益扣一次。逐项验证费用、预扣和标记价格变化能否解释权益变化。
- 缺时间、同场次、错过截止、外部未确认、停牌、超出事前数量或已证实数量上限、保护价边界、冲突或重复入账均拒绝。买单已确认终止才能释放未用预留，卖款和股息各自取得可用确认才增加购买力。到达预计日期不能触发解冻。
- 中间值使用精确分数，另用十进制和枚举 0 至 11 股的方法检查四个情景、两种到账顺序。这个小测试只验证指定路径中的核算约束。实际账户若将佣金、分派或外汇逐笔取整，需带上券商规则和精度重新检查，不能直接使用示例阈值。

### 分层利息的复核口径

按[美国 IBKR 利息页](https://www.interactivebrokers.com/en/accounts/fees/pricing-interest-rates.php)美国 Pro 美元档和[计算页](https://www.interactivebrokers.com/en/pricing/pricing-calculations-int.php)核价，仅作假设示例。选单一证券账户，美元、可计息、无融资与卖空抵押、无其他账户分区、不参加存款划转计划。3.64% 为所查费率页的门槛以上示例。[计算程序](audit/interest.py)分别复核该页标注 2026-12-11、Greenwich 地区的三例余额。当净值与现金分别为 2 万与 5 千、8 万与 2 万、32 万与 8 万美元时，以现金为分母的混合年利率依次为 0%、1.456%、3.185%，全部吻合。没有查询用户账户。

1. 令 `N` 为账户美元净值、`C` 为期末已交收的计息口径现金。此范围的日计提额为 `max(C−10,000,0) × r × min(N/100,000,1) / 360`，每档取至近一美分。刚好半美分时官方示例不足以确认舍入方向，代码停止。美元存款划转计划所列分母为 365，未并入。币种门槛、保证金和不同主体要另核。
2. 成交日至交收期间，计息余额、可以买入的资金和可提取现金分别处理。按计算页，买方计息到交收，卖方从交收起才有资格。日计提会影响交易余额，未计入已交收现金，月结时冲回计提并转正式余额，金额可能修订。费率页写次月第三个工作日过账。须按账户核实过账与可用时钟，保守方案只动用已入账、可用且未预留的钱。
3. **两处文件内的冲突。** 费率页尾段的简例直接对 10,000 美元计算 383 美元，和同页零息首档不相容。它也没有采用本次所见的 3.64%。保留分层表与可交叉检查的对照，排除该简例。计算页下方仍用美股 T+2 说明交收时间，不能用它确定今日的周期。历史交收另依据规则日期和[日历验证](#卖出到买入的日期检验)。

[固定余额试算](RESULTS.md#平均现金一样为什么利息会不同)用于判别收益归因。日净值、利率、门槛和账户所属主体都须按实际日期另取。没有可靠历史费表时，无息敏感性不能冒充已还原的客户净收益。

### 早期股数与开盘规则的证据

[重新核价](RESULTS.md#越过买入上限以后重试还能买原来的股数吗)只复用[主清单](evidence/round1.json)中的 XNYS 日历、SPY 因子和五个价格路径。其中两个文件相同，七个地址去重后 911,662 字节。取 2000–2011 年内的首次潜在开盘，以前一交易日作数量依据。下一次观察超出 2011 年或缺失时单列，绝不借用未来窗口。沿用到 2001-04-09 的早期档位核查区间。四份不同内容来自同一项目，不能视为四家独立券商。以另一实现直接读取价格整数，用百万分之一美元计费用，对照 1,077 项计数、预算和日期，全部一致。

[委托大小核查](RESULTS.md#一万美元的开盘委托有多大)只用前一日价格估算预算。标准单位、最小下单量、能否进入竞价、是否参与定价和能否按开盘价成交分别留证。一个符号可以在多个交易中心交易。非主场的首笔成交不自动成为主场开盘价。

| 时间和证据 | 目前能确认的结论 | 还要证明什么 |
|---|---|---|
| SPY [2000 年](https://www.sec.gov/Archives/edgar/data/884394/000095013000000237/0000950130-00-000237.txt)、[2001 年](https://www.sec.gov/Archives/edgar/data/884394/000095013001000372/0000950130-01-000372-0001.txt)、[2009 年初](https://www.sec.gov/Archives/edgar/data/884394/000095012309001718/y0087897e497.htm)说明书 | 在 Amex 及其后继交易所，100 份为一手，最低 1 份。早在样本初期就有不足一手的交易 | 券商、账户、下单时段与特定订单的接收要求 |
| SPY [2009-02-13 通知](https://www.sec.gov/Archives/edgar/data/884394/000095012309002800/y01127e497.htm)、[撤原上市](https://www.sec.gov/Archives/edgar/data/884394/000095012309003253/y00878e25.htm)、[新注册](https://www.sec.gov/Archives/edgar/data/884394/000095012309003255/y008788ae8va12b.htm)、[最终说明书](https://www.sec.gov/Archives/edgar/data/884394/000095012309003975/y0117097e497.htm) | 2008-10-01 原美国证券交易所更名为 NYSE Alternext US。迁往 Arca 的预告写约 2 月 24 日，2 月 23 日报两份表，后续说明书才明确自 **2009-02-24** 在 Arca 上市，仍可一份交易 | 两张表同日出现不表示基金清算。逐日查询必须选当时主场 |
| QQQ [2001 年](https://www.sec.gov/Archives/edgar/data/1067839/000091205701003392/a2036273z485bpos.txt)、[2004 年](https://www.sec.gov/Archives/edgar/data/1067839/000120677404000023/d13831.txt)、[转场后](https://www.sec.gov/Archives/edgar/data/1067839/000120677405000077/d16120_s-6.txt)及[原交易所说明](https://www.govinfo.gov/content/pkg/FR-2004-12-14/pdf/E4-3610.pdf) | 2004-12-01 由 Amex 迁至 Nasdaq，当时使用 QQQQ。Amex 此后仍可以非上市交易特权交易该标的。两地说明书均列最小 1 份，通常 100 份一手 | [2004 年的 Nasdaq 开盘交叉批准令](https://www.govinfo.gov/content/pkg/FR-2004-09-23/pdf/E4-2349.pdf)有阶段范围，不能证明所有证券同日接入。核实 QQQQ 自身的实际开盘记录 |
| Amex [1995 年规则批准](https://www.govinfo.gov/content/pkg/FR-1995-09-11/html/95-22392.htm)、[2006 年 AEMI 提案](https://www.govinfo.gov/content/pkg/FR-2006-07-21/pdf/06-6357.pdf)与[批准](https://www.govinfo.gov/content/pkg/FR-2006-10-10/pdf/E6-16628.pdf) | 早期规则说明，开盘前收到的不足一手市价单通常按开盘价执行，另有例外，并提及可以执行的限价单。后来的电子化方案写明，在开盘撮合时合条件的不足一手市价与限价单按开盘价对专营商执行 | 普通限价单与只在开盘有效的订单分开。不能因方案获批就给每只股票指定实施日，也不能从成交价推断订单参与定价 |
| Arca [7.38P 提案](https://www.govinfo.gov/content/pkg/FR-2015-07-22/pdf/2015-17895.pdf)与[批准及修订](https://www.govinfo.gov/content/pkg/FR-2015-10-26/pdf/2015-27069.pdf)、[竞价提案](https://www.govinfo.gov/content/pkg/FR-2015-10-13/pdf/2015-25864.pdf)与[批准](https://www.govinfo.gov/content/pkg/FR-2016-01-15/pdf/2016-00645.pdf) | 对整手、混合和不足一手有一般处理原则及订单类型、工作价等例外。Pillar 常规开盘竞价冻结由 1 分钟缩短至 5 秒，冻结期拒收新 MOO 和 LOO，撤改限制在开盘前 1 分钟开始 | [2016 年 7 月文件](https://www.govinfo.gov/content/pkg/FR-2016-07-26/pdf/2016-17585.pdf)和[10 月清理旧规则](https://www.govinfo.gov/content/pkg/FR-2016-10-17/pdf/2016-24981.pdf)证明届时已完成迁移。仍缺 SPY 的逐日启用状态及可用路由，不将 5 秒外推到 2009 年 |

[Amex 1994 年公告](https://www.govinfo.gov/content/pkg/FR-1994-04-19/html/94-9398.htm)说明 SPDR 报价档位向 1/64 美元调整，当时跨市场系统尚无法表示这个档位。[2000 年规则说明第 54576 页](https://www.govinfo.gov/content/pkg/FR-2000-09-08/pdf/00-23077.pdf)也列出 1/64。[2002 年回顾](https://www.govinfo.gov/content/pkg/FR-2002-05-08/pdf/02-11338.pdf)称 2000-08-28 起分批改用小数，至 2001-01-29 已覆盖本所股票。4 月 9 日是[全行业计划期限](https://www.govinfo.gov/content/pkg/FR-2000-06-19/pdf/00-15361.pdf)，不是 SPY 的个别切换日。未证实 SPY 在过渡期的具体批次，亦未找回可能已被舍去的精度。用真实历史档位前必须先核成交定义及经纪商的最小报价增量。

[现行 Nasdaq 第 4703(b) 条](https://listingcenter.nasdaq.com/rulebook/nasdaq/rules/Nasdaq%20Equity%204)的一般范围为 1 至 999,999 整股，另有例外，特定属性可能要求整手。券商提供的不足一股委托与交易所收到的订单不是同一层。正式执行数据至少要区分客户委托、券商合并处理、场内有效数量和成交分配。仅取得逐日价格不能补齐这些字段。

### 为什么碎股和竞价需要两套成交假设

- 在[现行 Nasdaq Equity 4 第 4702 条](https://listingcenter.nasdaq.com/rulebook/nasdaq/rules/Nasdaq%20Equity%204)中，开盘市价单通常要在美东 9:28 前进入，9:25 起不得撤改。较晚进入的开盘限价单直到 9:29:30 有额外条件，可能拒单或限价调整。不能由通常 9:30 开盘反推可以在 9:29:59 再决定。[Arca](https://www.nyse.com/trade/auctions)另分早段和常规竞价，常规 MOO / LOO 的撤单与新单冻结时间为 9:29 和 9:29:55。规则按历史生效日重建。
- [IBKR 订单说明](https://www.interactivebrokers.com/en/trading/ordertypes.php)指出，LOO 结合限价与 OPG 有效期。智能路由以主上市市场开盘为目标，官方开盘价可能不同于 9:30:00 的第一笔，甚至可能延后。[LEAN 模型文档](https://www.quantconnect.com/docs/v2/writing-algorithms/reality-modeling/trade-fills/supported-models/equity-model)对逐笔与日线数据也有不同处理。核查原始竞价标志、主市场和时间之前，日线开盘只作代理。
- [Alpaca 的碎股说明](https://docs.alpaca.markets/docs/fractional-trading)和[订单类型矩阵](https://docs.alpaca.markets/docs/orders-at-alpaca)中，美元碎股允许 DAY，OPG 对市价和限价均不支持。整股 OPG 有单独的接收时窗。不能把允许按金额下单推断为能以官方开盘价买入碎股。[Fidelity](https://www.fidelity.com/trading/fractional-shares)的碎股与按金额委托列出市价、限价、当日有效及正常交易时段执行，仍需确认渠道与实际成交方式。
- 后续若允许碎股，单设常规时段延后成交的情景，用同时间的整股策略作对照，再区分成交时点与取整的影响。不能把现有经纪商的产品、支持名单和费表回填至整个历史。当前没有选定券商、开通账号或提交订单。

### 替换数据源时先检查哪些样本

[事前范围](spec/source_probe.json)在已经知道历史缺口的情况下写定。[本地命令](README.md#新数据的最小验收样本)只接受标准化后的三只证券和 17 个具名事件。原始供应商文件、字段来源、接收时间、版本、清洗脚本与纠错工单应留在许可允许的位置。未买入或评价新的商业数据。不得把已知正确的对照答案当作供应商观测值。

**价格。** [CSV 检查](audit/probe_prices.py)每个证券每天至多一行。只取 1998-01-02 至 2021-12-31，QQQ 从 1999-03-10 开始。以纽约日期及固定日历为准，超范围、重复或非交易日拒收。休市、个股暂停、场所例外和供应商漏数仍需逐个追查。不能直接把缺行改成零收益。

| 表头分组 | 样本定义 |
|---|---|
| `asset,date,symbol` | `asset` 为这次的固定个案名 SPY、QQQ 或 AAPL。`date` 为 YYYY-MM-DD。`symbol` 为当时使用的代码，QQQ 与[旧称](https://raw.githubusercontent.com/QuantConnect/Lean/ea76fb1daa8687c7ea61be6a4dbef8e83d1b4827/Data/equity/usa/map_files/qqq.csv)的边界冲突必须查原始文件。历史普通股主键要另用永久证券标识 |
| `basis,currency,open,high,low,close,shares` | 普通时段未经复权的美元日线标作 `REGULAR_RAW,USD`。开高低收均为正的十进制数，成交量以正整数股表示。不接受金额、手、缩放整数价格或回填调整数据冒充原价 |
| `available_utc` | 该版本日线真实可用的 UTC 时刻。格式如 `2019-07-03T17:05:00Z`，可有至多六位小数秒，允许 `+00:00`。单独检查时间落在计划收市至当地当日 23:30 含端点的行。日标签、下载日或事后修订时间不能代填 |
| `primary_mic,auction_mic,auction_utc,auction_price,auction_shares,condition` | 当日主上市地与竞价记录的四位 MIC、实际开盘竞价 UTC 时刻、价格、股数、非空原始成交条件。未知留空，多个冲突候选隔离。这里只查字段存在、场所码格式和相等、正值及开收市时间边界。无权假定竞价成交条件有效或券商可参与 |

**事件。** [JSON 检查](audit/probe_events.py)每个键对应指定事件和原始文件，只允许字符串或空值。未知字段可留空或省略。严格核对 ISO 日期、美东时间含偏移、单位和事件类型。小数比率可有等值尾零，不近似匹配。按每一份符合条件的原证券计算。`fixed_cents` 为固定美分，`conditional_cents` 为条件美分，`units_per_old` 为应收新证券数量，`usd_per_share` 为每份美元数额。`pay` 表示发行人列示付款日，不能当作账户可用时间。

- [SPY](#基金口径和投资者口径) 2019 年四笔按除息日顺序编号，2006 年 6 月付款异常只接受标记人工复核，不据此判断付款日。另有 [AAPL 拆股](RESULTS.md#4-价格现金与数据版本)、[XLF 实物分配与 XLFS 退出](#行业变更和实物分配)。
- [GCI 身份、并购和注销](RESULTS.md#注销日和资金可用日相距多远)六项，区分旧股新股、附条件权利、零回收与可选择条款。申报时间指上述原文件，不假定这是全市场首次可见的时刻。[微软同一财年](RESULTS.md#相同财年出现不同历史版本)按三个 10-K 档号分别核实受理时间和净利润。
- 缺项、冲突、相符三类分列。程序不联网读取个人样本，不回显输入值。仅输出结构检查及汇总，禁止据此自动批准供应商。候选产品可分工，须解释缺项由何处补全。即使各字段吻合，也要另外验证可用性记录、原始历史单位、名册、公司行动、许可和回收条款。

[示例负对照](RESULTS.md#只按月检查能绕过缺日线吗)把三份 LEAN 日线暂按普通时段原价看待，仅用于记录形状和日期覆盖。代码来自同版映射。采用独立数据框实现，按周、月分组及滚动计数重新计算两个时段的 18 组结果。另用虚构市场代码和条件字段试送完整样本，结构可以全通过，仍然没有真实成交证据。

## 6. 进入正式回测的条件

| 验收对象 | 通过条件 | 当前状态 |
|---|---|---|
| ETF 价格和现金账 | 完整期逐日与日历对账，每个缺口可归因。按年覆盖分红、拆合股及特殊分派。两来源样本吻合，差异突破相应最小报价单位或分派精度即查原件。独立复核日线开盘是否可作竞价代理 | SPY 22 个财年金额对上年报，94 项分派中一项付款日期隔离，QQQ 旧代码缺 1,588 日。五个不同旧版也未补齐，SPY 早期交割参考价有系统差异。缺完整长窗、独立成交价和开盘验证 |
| 个股名册和退出 | 每个出生、代码变化和退出可定位。历史名册不能由当前存活者生成。月末分市场、年份、规模与独立总量和历史样本对账。所有持仓退出有条款和资金处理，未知退出不得静默删去 | 16 份 N-PORT 查跨市场和宽基持仓，5 份查净资产，13 份查动量基金及更正，9 份查趋势产品。21 期 SPY 历史年报、四种退出案例、GCI 代码交接、季度交易与退市逐案核对和东证截面仅用于发现问题。美股全市场未通过 |
| 财报与事件 | 抽样覆盖年报、季报、更正件、同日不同公告、盘后和周末。能从原始申报与版本重算，不用后来的重列值 | 核了 29 份季报原始数据和 18 份年报，存在时间取整与后期重列。尚无系统化公开时点档案 |
| 资金与成交 | 现金、应收、待交收、持股、权益日终守恒。拒绝不可能的数量、用未来价格倒推的委托、无依据的停牌成交和重复分红。至少复验一次跳空、未成交和费用翻倍情景 | 已证实股票、票据和结算标签存在差异。核了费用、整股预算、隔夜跳空与订单限制，另用虚构回执检查现金和应收。已发现异常日振幅与成交量跨源差异。尚缺获准使用的完整交收日历和实际到账时钟，未建立成交引擎 |
| 可重建性与授权 | 数据有日期、版本、指纹、处理权限和退出订阅后的保留方案。复核人员能用许可范围内的同版文件重建结论 | 公开样本和本地执行报告已分别建索引。商业数据未验收 |

验收失败时先缩小可辩护的结论，不能改用今日股票名单、假定零成本或凭最后报价把退出抹平。若关键缺失无法修补，保留失败记录并停止对应分支。
