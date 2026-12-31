# AI 股票量化研究 ｜ 日频决策与跨日持仓

**第一轮 · 2026-12-31 · 方向讨论稿**　研究个人投资者如何在真实交易约束下提高长期复合收益。常规决策每天至多一次，允许每周、月末或条件触发才换仓。持有期由信号决定。初始资金按 1,000、10,000、100,000 美元分开建模。

[第一轮简报（PDF）](BRIEF.pdf) · [候选规则](RESEARCH.md#3-两条首选路线的可执行草案) · [研究论文](RESEARCH.md#2-文献如何改变方案) · [核查结果](RESULTS.md) · [数据与许可](DATA.md) · [拟议参数](spec/round2.json) · [数据验收](DATA.md#6-进入正式回测的条件) · [快速自检](#本地复核) · [批量复核](#一次复核多项研究)

## 现在的判断

**建议按月检查宽基 ETF 趋势，把个股动量留作第二项独立检验。** 每日、每周检查作为同信号对照。日频是决策上限，打开账户、检查信号、发单和成交是四件不同的事。此次没有运行策略收益回测，没有动用最终测试期计算策略绩效，没有购买数据或进行交易。

| 本金 | 先回答的问题 | 第一项有用的证据 |
|---|---|---|
| 1,000 美元 | 一只宽基 ETF 能否表达目标仓位 | 226 对相同基准时期的参考价中，单次尽量买足时，SPY 的整股名义仓位中位数为 77.06%，当时更低单价的 SPLG 为 95.81%。还要检查[成本和竞价量](RESULTS.md#低单价基金更适合多大的账户) |
| 10,000 美元 | 月末择时能否优于风险相近的固定配置 | 优先检验 [SPY 和现金](RESEARCH.md#a0-宽基-etf-趋势与现金)。用 11 份历史持仓试算，严格限制单股预算时，30 项中位只能买到 22 项，名义持股 59.43% |
| 100,000 美元 | 单独选股能否抵偿数据费、换仓与集中风险 | [同一试算](RESULTS.md#真实动量基金里的股价能放进三十个等额仓位吗)下 11 次均买齐 30 项，名义持股中位数 94.46%。只有历史股票池和退市回收合格后，才检验[个股动量](RESEARCH.md#b0-可交易美股的相对动量) |

每行只说明历史价格下的数量约束。使用 2% 保护幅度、示例固定佣金及单边 5 bp 预留。基金持仓在观察日后才公开，未把它们作为选股信号。若账户每年独自负担 [299 美元的数据费](DATA.md#sharadar-的具体核验卡)，三档本金的首年费用占比分别为 29.90%、2.99%、0.299%。若只在开始付一次和持续支付十年，[收支平衡门槛](RESULTS.md#付十年数据费要多赚多少才能追平)不同。目前建议先用免费来源验收，暂不购买。

**收益预期。** 没有证据支持把年化 50%–100% 当作长期预算。在[同时披露三个期限的 4,465 个基金系列](RESULTS.md#单年赚五成与十年年化五成有多远)里，2020 年有 149 个单年达到 50%，同期结束的十年年化达到 50% 的只有 1 个，使用每日三倍杠杆。样本混合多种资产且偏向幸存者，不能推算个人成功概率。

**下一步需要确认研究方向。** 美国先做现金账户与不加杠杆的两个比较。日本承担市场迁移检验。AI 先做资料核对和受约束的阅读，风险预测需要额外验证。若数据或[预设比较](RESEARCH.md#晋级与停止)未通过，保留简单基准，并记录失败原因。

<details>
<summary>展开资金、海外市场、风险和 AI 的实测摘要</summary>

| 问题 | 初步结论 |
|---|---|
| [先做什么](RESEARCH.md#3-两条首选路线的可执行草案) | 先核验 SPY 对现金的月末趋势规则，对照买入持有和固定股票比例。美股个股池通过历史数据验收后，检验只买赢家的中期动量 |
| [低单价的宽基基金有多大帮助](RESULTS.md#低单价基金更适合多大的账户) | 1,000 美元全额静态预算中，按 226 对参考价格，SPY 中位名义仓位 77.06%，SPLG 为 95.81%。到 10 万美元两者只差约 0.15 个百分点，按股费用和成交量的影响更突出 |
| [30 只股票需要多大账户](RESULTS.md#真实动量基金里的股价能放进三十个等额仓位吗) | 用 11 份动量基金历史持仓中的 30 种股价试算。固定等额上限和整股，1 万美元能覆盖的仓位中位数为 22 个，名义股票仓位中位为 59.43%。[允许共用余款](RESULTS.md#如果允许仓位之间共用余款)并把单项预留上限放到 5%，中位数升到 25 个、81.91%。1,000 美元即使取消该上限也没有一份能全部覆盖 |
| [碎股能改变结论吗](RESULTS.md#碎股能使一千美元分散到三十个仓位吗) | 同样预留保护价，假设全部支持 0.001 股和免佣，1,000 美元的名义持股中位数为 97.43%。需另查逐只资格和时段，不能套用开盘价 |
| [美国跌得最重时能分散多少](RESULTS.md#美国跌得最重时其他市场能提供多少保护) | 1991–2011 年美元市场组合里，美国最差的 13 个月中有 12 个四地全跌。保留海外作独立检验，避险价值要另证。 |
| [日本股票还是日元在涨](RESULTS.md#如果把日本市场的表现折成日元) | 2008 年 11 月日本组合按美元微涨 0.08%，用美联储的月末参考汇率折成日元跌 2.79%，换用欧洲央行也跌 2.50% |
| [为什么保留海外](RESULTS.md#跨市场信号究竟赶得上哪一次开盘) | 在日本，1 万美元按同样方式配置，年末样本约 92% 的股票一手超过单个仓位预算。零股要另查预留资金、卖出费、午后开盘价和账户资格。若跨时区使用美股收盘数据，应单列周频 |
| [澳洲股票能买一股就能建仓吗](RESULTS.md#澳洲股价买得起一股能建立新仓吗) | 把澳洲一条仅对当地税务居民开放的渠道规则套入 134 个月末的汇率，1 万美元等分 30 份有 130 个月达不到新仓最低金额 |
| [要不要每天看风险](RESULTS.md#需要每天更新风险估计吗) | 2006–2011 开发样本中，日更风险刻度有 5 年优于月更、4 年优于周更。小模型的平均误差更低，却只在 3 年胜过同延迟的简单方法。支持日常监测，不能据此调整持仓 |
| [AI 先承担哪一环](RESULTS.md#换两个财报季ai-的增量还在吗) | 用于查证和阅读原文。首轮 AI 摘对 27/29 份。另两个财报季 38/43，5 份弃答。两条规则同意时仍有 6 / 15 次共同错答。按月末检查，新增样本仅 1 次由 AI 独自摘对且可比季报提前使用，尚未验证收益 |
| [目标有多难](RESEARCH.md#1-先决定值得检验的问题) | 50% 和 100% 的十年年化复合回报分别意味着资产达到约 57.7 和 1,024 倍。[截至 2020 年底的 4,479 个十年记录](RESULTS.md#单年赚五成与十年年化五成有多远)中只有单日三倍的 TQQQ 达到 50%。不据此设定个人预期。[QQQ 两个财年累计损失约 76.76% 后，需涨约 330% 才能恢复](RESULTS.md#十年区间只错开一年影响有多大) |

</details>

<details>
<summary>展开其他证据，包括动量来源、税费、退市与数据错漏</summary>

| 问题 | 初步结论 |
|---|---|
| [十万美元够买整股，还要核对什么](RESULTS.md#十万美元买齐三十只股票开盘单会有多大) | 330 项中仍有 324 项只有 1–99 股。成交量可核的 250 项缺少真实竞价量，日间均量不能证明开盘可成交。 |
| [为何派息栏中的数字不能直接当现金](RESULTS.md#行业调整时旧基金和新基金会同时持有相同股票吗) | XLF 曾向合资格股东分派另一只基金。2018 年中，新通信基金的 26 个股类还在旧行业基金里，季末已无重合。按当时的行业划分、基金和权益分别核对 |
| [三只行业 ETF 够分散吗](RESULTS.md#三只行业基金能分散多少持仓) | 2019 年末 11 只行业 ETF 任取三只等配，1,000 美元都能容纳整份。165 组中有 155 组在精确等配时单一股类占比超过 5%。设行业限额时还要计入底层股票 |
| [价值和动量能分散多少风险](RESULTS.md#价值和动量能分散多少风险) | 美国多空因子相关 −0.12，两组大盘股票收益相关 0.71。2000–2011 年市场下跌的 60 个月中有 45 个月两组都亏钱。相对收益的互补并不能代替账户风险控制 |
| [免费交割数据能补齐股价吗](RESULTS.md#免费的交割参考价能覆盖个股池吗) | SPY 2019 年末 163 个可比标识的单价全在一美分以内，474 个历史标识中没有一个能补足 60 天中的 55 天。保留对账用途。 |
| [大盘赢家跑赢市场就是独立超额吗](RESULTS.md#跑赢市场的部分有多少是独立收益) | 2000–2011 年美国公开组合月均领先市场约 7.5 bp，五因子加动量的截距为 −8.5 bp，误差范围覆盖零 |
| [多空动量值得直接照搬吗](RESULTS.md#只买大盘赢家能得到论文里的动量差吗) | 2000–2011 年的美国公开研究组合里，大盘赢家月均比市场高约 7.5 个基点，却比同规模的中间组低约 9.3 个基点。误差较大。只买赢家能带来的增益须独立验证 |
| [为什么从小账户开始](RESULTS.md#把整股约束放回-21-个历史截面) | 若本金为 1,000 美元，分 30 份且每份不超配，在 2000–2020 年 SPY 的 21 个 9 月底持仓截面中，35.8% 到 87.7% 的记录连一股也放不下。选股规则与账户可实现性需要分开评估 |
| [欧洲能用免费名册建股票池吗](RESULTS.md#欧洲监管名册能否重建当时可交易的股票) | 适合检查证券身份。英、法、德的 221 只证券会对应 10,019 行场所记录。212 个可配对的 2018 年日均成交额全都出现过修订。需保留每个历史版本，另找当地成交资料 |
| [换仓在海外多花多少税](RESULTS.md#相同换仓次数的交易税) | 固定每次换掉本金的 16%，英国应税电子购股、1 万美元本金，按 2019 规则每年 4 次约扣本金 0.32%，52 次约扣 4.16%。合资格 ETF 份额有不同待遇 |
| [花卖款买新股能赶在下次检查前吗](RESULTS.md#卖出以后还有几次开盘可以买入) | 假设卖出后等交收日结束才用钱。922 个历史周区间中有 125 个来不及，都在 T+3 时期。209 个月区间都有至少 3 次机会。不能照搬到今天的 T+1 |
| [看持仓能知道买卖几次吗](RESULTS.md#只看年初年末会漏掉多少持仓变化) | AMOM 2021 财年 126 个不同股类中，44 个只在中间的季度出现。持仓差异和实际换手分列 |
| [每天观察会不会经常换仓](RESULTS.md#现成的趋势基金能替个人账户估算换手吗) | 日均线基金 PTLC 曾连续两个财年报告保持股票配置。另一年虽转到全短债，报告换手率却只有 5%。须查实际买卖和计量口径 |
| [一天检查一次能避开数据错漏吗](RESULTS.md#换一个历史文件会发生什么) | 即使只在月末复核，SPY 两版样例中也有 37 / 241 组收盘或次日开盘相差至少 5 bp。缺失的 QQQQ 日线在五个不同历史版本中都没找到 |
| [整股也要核对零股规则吗](RESULTS.md#一万美元的开盘委托有多大) | 以 1 万美元全额买入 SPY 的静态预算为例，256 次有前收盘的月度检查中有 235 次只能买到 1–99 股。早期即可交易一股，能否按开盘价买到另需核查 |
| [日线开盘够用吗](RESULTS.md#日线开盘价能证明可以调仓吗) | 2015 年 8 月 24 日，SPY 的示例开盘跌幅与监管报告一致，成交股数却少约 17%。纽交所 385 只标普成分股中，54 只到 9:45 或更晚才在主市场开盘 |
| [市值对得上就能还原股价吗](RESULTS.md#每股价格差了九成以上为什么市值和权重仍能对上) | 用三只美国证券查 1,649 组基金估值，1,647 组在 1 美分内。追查两笔异常后，同一家族两只基金的 69 笔权重均可复算，申报股数却全与同期年报不符 |
| [等退市通知能否卖出](RESULTS.md#等退市通知再卖出还来得及吗) | 对应上原股票代码的 17 例中，14 份交易所通知在最后有成交笔数的日期之后被接收，3 份在当天收市后。申报日期不能直接用于卖出 |
| [日本改成一手百股会便宜多少](RESULTS.md#每手一千股改成一百股要少花九成吗) | 1,133 家里 448 家整手金额不变。最后 133 家在变更前后同一价格基准下，若忽略合股，单只 10 万日元会把 29 家可买看成 115 家 |
| [董事买入就能跟着买入吗](RESULTS.md#公开披露的高管买入能否直接跟随) | 1,615 份中日、周、月滞后中位数为 2、4、12 个交易日。按月抽取的 96 份里，84 份无法从附注明确购买渠道 |
| [AI 只补读难题可行吗](RESULTS.md#只让-ai-补读规则放弃的公告代价是什么) | 只需 9 次理论请求，答对 22/29，但有 2 次错误。助手独有的正确答案均未早于季报。 |
| [EPS 都读对了，增长还会反向吗](RESULTS.md#eps-数字读对了同比增长就对了吗) | 对同一季度用上年原报或本期比较数，5,868 组中 68 组严格反向。需保留两份原报和会计范围 |
| [增长是扩张还是上表](RESULTS.md#资产增加是扩张还是年报改了列报方式) | AdvanSix 两个年末的资产相差 19.46%，以新规生效后年初余额为起点则差 7.24%。额外抽取 20 份上期租赁余额为正的年报，18 份与上年总资产日期不一致 |
| [为何暂缓用毛利选股](RESULTS.md#毛利和资产能否直接拿来选股) | 2,451 份年报中只有 40.4% 能直接构造指定指标。行业选择偏差、漏计费用及后来重分类都可能影响结论 |
| [回本要等多久](RESULTS.md#账户回本时购买力也回来了吗) | 美国研究市场组合 1929 年高点后，名义回本用了 185 个月。1991–2011 年间四个市场同时低于各自峰值至少两成的有 39 个月。即使按月交易也要每天估值 |
| [进度](RESEARCH.md#6-研究日志与下一步) | 核验 637 个主输入、178、244 和 158 个公告实验输入、21 个持仓核对输入、95 个基金业绩核对输入、404 个退市核对输入、2 个物价指数输入、241 个日历补充输入、11 个日本单位变更输入、1 个日风险输入、40 个行业变更输入、122 个持股申报输入、145 个澳元核对输入、3 份额外财报汇编、89 个原件核对输入、12 个持仓频率补充输入、29 份公开组合补充文件、126 个资产增长补充输入、5 个成交量输入、2 个日元换算输入和 11 份本地成交报告，测算 9 个美股费用和 48 个海外交易税静态情景，另用六种基础及四种不利合成情景检验误报风险。**策略收益配置 0 个，终检 0 次，采购 0，实盘交易 0。** 等待总体方向确认后再启动大规模回测 |

</details>

本轮回答的是“哪些问题值得花钱和时间验证”。示例月、历史截面和费用算术不能用于推算收益。长窗复核发现 QQQ 样本缺 1,588 日，SPY 有一笔付款日早于登记日，两者均阻止[相应正式核算](RESULTS.md#复核长窗口后单年通过的检查暴露了什么)。没有推荐仓位或实时信号。项目不读取其他市场的个人研究，不连接经纪商，不自动交易。

**确认后先检查三件事。** 逐日核实 ETF 可交易价格和分派，按真实交收时间做现金守恒测试，用已知[退出事件](RESULTS.md#注销日和资金可用日相距多远)复核历史证券身份。达到[数据验收条件](DATA.md#6-进入正式回测的条件)后才打开对应分支的绩效计算。若只有 ETF 通过，先报告 ETF 分支，保留选股检验名额。

### 检查频率与成本

[论文里固定信号窗口的 31 组比较](RESULTS.md#论文中月末复核的收益和风险都更好吗)显示，月末版简单均线的夏普较高，但双均线交叉结论不同。

按下一交易时段落在 2000–2021 年计，日、周、月分别有 5,536、1,148、264 次复核机会。固定 231 日形成期时，相邻两日的窗口共享 230 个涨跌区间，不能当成独立机会。周末和月末日历并不嵌套。比较频率时固定信号口径，再看成交、延误、实际持有期和净增益。见[日历核查](RESULTS.md#每日复核会带来多少次机会)。

下载仓库后，直接在浏览器打开 [tools/costs.html](tools/costs.html)。无需联网、行情或账户。可以分别变动检查次数、实际换仓次数、交易费、年数据费和每次分析的开销。佣金按美元计算，分母为期初本金。对应[结果第 5 节](RESULTS.md#5-成交质量与换仓成本)。若安装 Node.js，可在 `daily` 下运行 `node tests/calculator.mjs`，对照九行 Python 结果并检查所有输入组合。无需 Node.js 即可做下方的 Python 核查。

## 本地复核

在仓库根目录执行。测试环境为 Linux、Python 3.12，需有 IANA 时区资料库。依赖版本见 [requirements.txt](requirements.txt)。不要求经纪商账号、付费 API 或下载原始行情即可运行单元测试和设计计算。

```bash
cd daily
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover
.venv/bin/python -m audit --costs
.venv/bin/python -m audit.design
.venv/bin/python -m audit.attribution
.venv/bin/python -m audit.references
```

`audit.design` 只检查提案，列出两个主比较、总规格数、资金与费用组合数及独立正态示例下的检验精度。它不运行任何交易规则。`audit.attribution` 用四期手算和一个两点分布说明[为何相同平均仓位未必同风险](RESULTS.md#平均仓位相同承担的风险也相同吗)，并用除息拆股演示[隔夜收益归谁](RESULTS.md#收盘后才决定调仓谁取得了隔夜收益)。

`audit.references` 离线检查四份核心文档的链接和[出处索引](evidence/references.jsonl)，区分引用、带版本的输入和实际运行。它不访问外部网址，无法保证网站今后仍可访问。具有完整 Git 历史时可另用 `.venv/bin/python -m audit.references --history` 核对四份文档引用的本项目提交是否属于当前历史，`.venv/bin/python -m audit.protocols --history` 核对方案历次提交。离线文件包和浅克隆仍可运行默认检查。

如需核对频率研究，按[出处与使用条件](RESEARCH.md#每天和月末检查同一个信号有多大差别)自行取得指定录用稿，保存在 `.cache/clare.pdf`，运行 `.venv/bin/python -m audit.paper_frequency .cache/clare.pdf`。仅解析本地原版表格并比较公开差值。

### 一次复核多项研究

进入 `daily` 并按上面安装依赖后，推荐从第一个命令开始。整个入口离线运行，没有授权数据的电脑也能检查设计与手算。

```bash
.venv/bin/python -m audit.replay
.venv/bin/python -m audit.replay --list
.venv/bin/python -m audit.replay --only basket_budget --only risk_refresh
mkdir -p .cache
.venv/bin/python -m audit.replay --public --simulations --json > .cache/replay.json
```

- 无参数检查单元测试、费用、方案及记录、归因、利息、[固定费用门槛](audit/fixed_fee.py)、虚构现金账、信息时点和文档出处。`--list` 仅列命令。`--only` 可重复，`basket_budget` 还会核对调拨余款与碎股，`risk_refresh` 包含延迟诊断，`reading_routes` 同时核对引用位置。只运行一次同名组。
- `--public` 在基础检查之外，按[清单](audit/inventory.py)复算所有 37 组有固定输入的 Python 检查。`--simulations` 另外启动两项耗时较长的合成实验。同时启用两项时共 55 条命令。首次下载须按各节的来源、许可和版本要求另行完成。既有文件保存在 `.cache/objects`，中间结果也在 `.cache`。最后一个示例要求已有该目录。
- [复核入口](audit/replay.py)先按内容指纹去重验收。输入缺失或同名内容被改，记为 `blocked` 并跳过该组。单项出错或超时，停止同组后续命令，继续其他组。默认每条最多 1,800 秒，可用 `--timeout` 调整。只有所选组全部成功才返回 0。`--json` 输出状态、进度、时长、分组和去重计数，不包含原始行情。
- 纸面研究、另取的论文、目录快照、本地成交报告与 JavaScript 计算器各有独立来源或运行环境，不在这 55 条命令中。程序复核通过只说明在规定输入上重现结果。

### 复核第一轮简报

[50 页 PDF](BRIEF.pdf)是首轮研究快照。第 2 页可点题目跳转，其余页面左上角返回目录。先看第 9 页的两条路线、第 13 页的复核频率、第 23 页的整股预算和第 50 页的验证边界。页脚链接固定到[研究版本](https://github.com/codersusu/ai-equity-trade/commit/8ffa962f42f9d54f9b1fb2a79c34473a18f55c7d)或原始来源。文字是研究摘要，表格和图形结合已公布结果与人工核对的数字。PDF 不包含第三方论文或行情文件。

使用现有测试依赖，`.venv/bin/python -m unittest tests.test_brief` 会核对 50 页书签、102 个内部跳转、133 个仓库路径与 122 个来源链接。这里验证引用记录和位置，外部网站以后仍可能更新。若要重建 PDF，在 `daily/` 目录另行运行以下可选命令。

```bash
uv run tools/brief.py
uv run tools/brief.py --check
```

[生成程序](tools/brief.py)只读仓库中的 39 个证据文件、利息算法及引用清单。首次由 uv 按脚本开头登记的版本准备 Python 3.12 依赖，也可在独立环境按同版本安装后直接用 Python。输出写到 `.cache/BRIEF.pdf`，不修改已发布文件。`--check` 在内存重建并比较每个字节。测试系统字体为 Debian 的 `fonts-noto-cjk` 版本 `1:20240730+repack1-1` 以及 `fonts-noto-core`、`fonts-noto-mono` 版本 `20201225-2`，位于 `/usr/share/fonts`。脚本临时抽取简体中文所需字形。字体或依赖不同可能导致页面或字节差异。常规数据核验无需这些字体或制作用依赖。

### 按问题运行独立检查

| 问题 | 复核步骤 |
|---|---|
| 研究是否按计划做 | [方案与版本](#区分研究记录和交易试验) · [误报](#统计方法能否分辨运气) · [原件清点](#先检查所需的原文件) · [固定输入](#公开输入) |
| 数据能否支撑账户 | [验收模板](#新数据的最小验收样本) · [历史时点](#历史时点和更正) · [现金账](#账上资金和可用现金) · [交收](#卖款能否赶上下次检查) · [分派](#基金份额和分派时间) |
| 资金规模和成本 | [整股预算](#三档本金对照实际股价) · [单只宽基](#同一宽基指数的两种整股预算) · [利息](#分层利息会影响择时归因吗) · [本地执行报告](#有使用限制的本地成交报告) |
| 市场、风险与动量 | [地区风险和汇率](#四地市场的风险与收益口径) · [基金披露](#基金披露的回报与挑战目标) · [因子归因](#公开组合与文件差异) · [风险更新](#风险估计与更新频率) |
| 个股和披露 | [价格覆盖](#公开股票价格的覆盖) · [退市](#退市通知与实际检查日) · [高管](#董事和高管买入申报) · [AI 读公告](#公告阅读实验) · [比较期 EPS](#比较不同版本的每股收益) |

### 区分研究记录和交易试验

`.venv/bin/python -m audit.protocols` 检查[研究方案索引](evidence/protocols.jsonl)、每个文件的内容指纹、对应结果和复核入口。项目压缩包也可运行。完整克隆另加 `--history`，对照本地 Git 中每份方案的全部提交。`--pending` 可列出拟议的 210 个账户和执行组合，每行均标为 `proposal_only`。它不会读行情或运行策略。

### 统计方法能否分辨运气

[事前方案](spec/inference_audit.json) · [实现](audit/inference.py) · [结果](evidence/inference.json)。仅用人造数据，检验十年样本中两项主比较会不会误报。在正相关较强的例子里，原拟的平均六个月分块法误报率为 11.4%。随后[另行登记](spec/inference_challenge.json)了四个反例，发现即使六种方法都同意，在刻意设计的罕见损失情景里也会有 34.72% 的样本误报。不得把检验通过视为本金安全的证明。详见 [RESULTS.md 第 6 节](RESULTS.md#6-只有十年时能区分运气和真实优势吗)。

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 .venv/bin/python -m audit.inference --workers 2
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 .venv/bin/python -m audit.challenge --workers 2
```

每种情景 20,000 对，单次完整复算包括三种长度、每种 10,000 次重抽。输出 `.cache/inference.json` 与 `.cache/inference_challenge.json`，分别与公布版本逐项比较。固定代码和配置指纹，不依赖网络或行情。

### 先检查所需的原文件

在 `daily` 下运行 `python3 -m audit.inventory`。普通核对只用 Python 标准库，零下载，不写入文件。即使没有缓存，也能看到每个模块需要的文件数和待补字节数。按 SHA-256 去重，一份文件可供多项核对共用，[计数说明](DATA.md#原始文件如何去重和复核)。这一步不检查统计结果，另取的执行报告、产品目录与论文不在其中。

- 例如 `python3 -m audit.inventory --only removal --require` 单查退市实验，缺文件返回非零。增加 `--json` 列出缺失或损坏的指纹。大小或内容不符时即使未指定 `--require` 也会失败。
- 若只想核对一个主题，不必取得全部文件。安装依赖并遵守下方来源的访问条件。例示的两步先补 3 份主清单材料，再补 404 项独立记录。仅显式使用 `--fetch-shared` 或相应程序的 `--fetch` 才会发出请求。旧版不可得时保留缺项。
- `fund_marks`、`market_horizons` 与 `reinvestment_target` 也可先用 `--only 模块名 --fetch-shared`。最后一个只需这一步和离线复核。公告阅读的三个程序按顺序运行，首次可各加 `--fetch` 自动补齐依赖。其他模块的用法见下文。

```bash
.venv/bin/python -m audit.inventory --only removal --fetch-shared
.venv/bin/python -m audit.removal --fetch
.venv/bin/python -m audit.inventory --only removal --require
.venv/bin/python -m audit.removal
```

### 新数据的最小验收样本

[本地检查程序](audit/source_probe.py)复用主清单的 6 份文件，约 1.4 MB。无参数时离线复核[三只证券的日期覆盖和人工事件样本](RESULTS.md#只按月检查能绕过缺日线吗)，加 `--fetch` 只补缺失的固定公开文件。空模板不依赖缓存。

```bash
.venv/bin/python -m audit.source_probe --template bars
.venv/bin/python -m audit.source_probe --template events
.venv/bin/python -m audit.source_probe --fetch
.venv/bin/python -m audit.source_probe
```

取得许可后，在受控机器按[字段说明](DATA.md#替换数据源时先检查哪些样本)生成本地样本，可选 `--bars data/bars.csv --require` 或 `--events data/events.json --require`。两者各自单独运行，不与 `--fetch` 混用。要求严格检查时，退出码 1 表示字段不全或不符，2 表示本地样本格式等输入错误。即使结构全对，也需复核可用时点、单位、事件和实际成交条件。个人样本不进入 Git。

### 公开输入

[主清单与检查结果](evidence/round1.json)包含来源、获取时间、字节数和指纹。只在显式传入 `--fetch` 时联网。按网站条款和 [SEC 访问规范](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)使用，建议在本地进程设置符合要求的 `SEC_USER_AGENT` 联系标识，不要提交该值。首次下载约 807 MB，建议留足额外缓存和解压空间。

```bash
.venv/bin/python -m audit --fetch
.venv/bin/python -m audit
.venv/bin/python -m audit --frozen --strict
```

- `--fetch` 读取固定名单并缓存到 `.cache/objects/`。若网络中断，再运行同一命令会续接已完成的文件。先确认服务器允许重试，确需另起一次获取才用 `--fetch --restart`。
- 不带参数时校验上一次完整下载的内容并离线重算。输出为 `.cache/round1.json`，不会覆盖公开清单。源文件指纹变化会提示，即使统计对上也保留差异。统计不符或校验失败时返回非零。
- `--strict` 将源文件变更也视为失败。`--frozen` 只按仓库公布的指纹读取本地留存的原版。**新克隆没有原文件。** 官网更新过的文件即使同名也未必匹配。找不到旧版时明确标为新版复核，不能伪造一致。不要为消除差异直接改写清单。
- [市场时钟](audit/calendars.py)、[复核频率](audit/cadence.py)、[跨市场开盘](audit/overseas.py)、[行情与分派](audit/markets.py)、[长窗检查](audit/history.py)、[日线版本](audit/vintage_prices.py)、[旧代码与交割前收](audit/archive_closes.py)、[异常时段](audit/stress.py)、[趋势产品](audit/trend_fund.py)、[基金财年与分红应收](audit/distributions.py)、[净值核算](audit/nav_check.py)、[两只基准的年度回报](audit/benchmark_reports.py)与[独立应收账](audit/nav_boundary.py)、[自然年复核](audit/calendar_nav.py)、[交易和结算日期](audit/settlement.py)、[短债报价与到期](audit/bills.py)、[财报与退市](audit/filings.py)、[盈利字段](audit/profitability.py)及[原报复查](audit/profit_review.py)、[原始报表和可用时钟](audit/disclosures.py)、[历史代码和退市通知](audit/identity.py)、[退出条款](audit/exit_terms.py)与[重整核对](audit/reorganization.py)、[基金持仓](audit/holdings.py)、[年报、份额及同日估值](audit/fund_accounts.py)、[季度估值对账](audit/valuation.py)、[美国整股与跳空](audit/affordability.py)、[两只同指数 ETF 的单位对照](audit/fund_units.py)、[动量基金历史与佣金](audit/fund_benchmarks.py)、[动量与 AI 基金持仓](audit/momentum_holdings.py)、[八市场申报比较](audit/international.py)、[欧洲市场代码与修订](audit/europe.py)、[汇率与委托](audit/currency.py)、[交易税算例](audit/purchase_tax.py)、[日本整手](audit/japan.py)与[零股](audit/odd_lots.py)、[动量研究组合分解](audit/factor_audit.py)和[费用](audit/costs.py)分模块核算。原始文件不入库。JPX 退市页的归档编号会滚动，按年份解析并校验。

**独立复取记录。** 对[初版](https://github.com/codersusu/ai-equity-trade/commit/1fda0cc6fee3d614e9413c67dfa4e4f5985182cc)在全新虚拟环境执行 `--fetch`，再续取本轮新增的 572 项。合计 637 项中 634 项逐字节相同。美联储 2019-11-25、2019-12-02 与 2019-12-23 三份 H.10 网页的样式和脚本引用标记变化，表格文本相同，所有统计和费用计算一致。保留首次指纹。此类复取通过数值核查，但在没有原始缓存时不能通过 `--frozen --strict`。

### 同一宽基指数的两种整股预算

`.venv/bin/python -m audit.etf_scale --fetch` 需要 43 个对象，复用 30 个交割文件及日期、基金身份、价格与净值档案。离线时去掉 `--fetch`。输出为资金和流动性敏感性检查，无交易收益。

`.venv/bin/python -m audit.limit_clock --fetch` 另用约 0.91 MB 的历史资料核对[首次开盘和次日重试预算](RESULTS.md#越过买入上限以后重试还能买原来的股数吗)。不生成买卖信号。

### 公开股票价格的覆盖

`.venv/bin/python -m audit.panel_coverage --fetch` 复用 53 个已登记文件，约 156 MB。已有输入时去掉 `--fetch` 即可离线复核[六个季末与三只基金](RESULTS.md#免费的交割参考价能覆盖个股池吗)。

### 公开组合与文件差异

`.venv/bin/python -m audit.published_styles --fetch` 固定 28 个对象，比较四地市值加权研究组合。`.venv/bin/python -m audit.style_discrepancies --fetch` 用含上一步的 45 个对象对照格式和历史版本。已缓存时去掉 `--fetch`。仅解析截至 2011 年 12 月的月度分组和因子，不生成交易组合。

`.venv/bin/python -m audit.style_loadings --fetch` 用 16 个原件，约 285 KB。复核[大盘赢家的市场与风格归因](RESULTS.md#跑赢市场的部分有多少是独立收益)，保留各个模型的截距、误差与分期。复跑时删去 `--fetch`。

### 风险估计与更新频率

`.venv/bin/python -m audit.risk_refresh --fetch` 只需[两份文件](DATA.md#市场风险预测的输入与损失)，约 720 KB。[预先登记](spec/risk_refresh.json)的九组估计都不生成持仓。去掉 `--fetch` 后离线核对。再用 `.venv/bin/python -m audit.risk_delay` 复算[延迟检查](evidence/risk_delay.json)。日汇总可能更新，指纹变化会中止。

### 分层利息会影响择时归因吗

可选。运行 `.venv/bin/python -m audit.interest`，复算[相同平均现金、不同每日余额与账户划分](RESULTS.md#平均现金一样为什么利息会不同)。无需下载。使用公开的费率示例，禁止回填历史。

### 历史时点和更正

`.venv/bin/python -m audit.asof_fixture` 核对[虚构的公告、收件、更正与撤回](RESULTS.md#更正一到历史决策应该读哪个版本)。只读合成示例，完整测试还会验证打乱到达次序、夏令时、重复传送和训练窗口边界。

### 账上资金和可用现金

`.venv/bin/python -m audit.cash_fixture` 只检查[虚构的账务样例](RESULTS.md#权益接近一千美元为什么一股也买不了)。固定回执后，分别核对完整、部分、未成交、待确认及不同到账顺序。不读行情，不连接账户。

### 卖款能否赶上下次检查

可选。使用[同一日历与交割文件](DATA.md#卖出到买入的日期检验)，另取约 313 MB。首次可仅用下面两条命令获得这项检查所需的资料。先核对来源的使用条件，保留出处和声明。全程串行，不与其他下载任务并行。后续只运行第三条命令。

```bash
.venv/bin/python -m audit.inventory --only settlement_clock --fetch-shared
.venv/bin/python -m audit.settlement_clock --fetch
.venv/bin/python -m audit.settlement_clock
```

在独立下载目录补取了全部 241 份文件，逐字节相同，重算三种时钟均通过。[结果与限定](RESULTS.md#卖出以后还有几次开盘可以买入)仅用于说明日、周、月检查之间的时间差。账户实际到账、下单截止和个股能否成交都要另行验证。

### 单笔分派与整股

`.venv/bin/python -m audit.distribution_budget --fetch` 只依赖主清单中的 4 份输入，约 1.24 MB。[股数与到账结果](RESULTS.md#收到一次分红能多买一股吗)按不同账户、余额和复核日分别算购买力差。去掉 `--fetch` 只复核本地文件。

### 基金份额和分派时间

可选。`.venv/bin/python -m audit.reinvestment_target` 用主清单中的 11 份文件，先复核已封存的基金再投资对照，再查 [SPY 分派日期争议](RESULTS.md#能否从新增份额识别分红付款日)。不会修改付款日或推定个人现金到账。

### 四地市场的风险与收益口径

`.venv/bin/python -m audit.market_score --fetch` 只取四个已有的公开研究文件，原固定版本约 28 KB。文件更新时会提示差异，已有输入时去掉 `--fetch` 即可复核[四地同月比较](RESULTS.md#美国跌得最重时其他市场能提供多少保护)。

`.venv/bin/python -m audit.yen_translation --fetch` 只取 4 份固定输入，约 1.54 MB。用两家央行的[参考汇率](DATA.md#日本股票与日元的换算)核查日本市场跨币种的差异。复跑时删去 `--fetch`。

### 美元亏损与购买力

可选。需主清单中八份市场文件。另用 [BLS 和 FRED 两个通道](DATA.md#市场长期亏损与购买力)核查 CPI，约 2.7 MB。先运行 `.venv/bin/python -m audit.market_horizons --fetch` 续取缺少的 CPI 文件，之后去掉 `--fetch` 离线复算。两份文件已在独立下载目录复核。源站更新后如指纹变化，程序会停止。

### 基金披露的回报与挑战目标

可选。[两个申报年份](DATA.md#基金历史回报的两个披露年度)单独复算，不需要先取主清单。首次约 447 MB，后续可离线。独立复取的全部 95 个对象与最初版本指纹一致。按冻结规则重选份额，核对表格、XML 和历史申报索引。两次回报截止日分别为 2010、2020 年末。[清单和核查结果](evidence/fund_horizons.json)。

```bash
.venv/bin/python -m audit.fund_horizons --fetch
.venv/bin/python -m audit.fund_horizons
.venv/bin/python -m audit.fund_continuity
```

`audit.fund_continuity` 的[双向核查](RESULTS.md#站在十年前还能找到多少相同份额)仅用两份年度档案。单独加 `--fetch` 时只需约 143 MB。从 4,556 个早期代表份额出发，只找到 1,959 个注册人、系列和份额都相同的后续十年业绩记录。缺失不等于清盘。另可运行 `.venv/bin/python -m audit.continuity_register`，它也复算双向核查，另需主清单中 2019–2021 三个 SEC 目录。加 `--fetch` 时可以只取这五份输入。

### 按年度和季度看同一只动量基金

`.venv/bin/python -m audit.holdings_frequency --fetch` 单独验证 [12 张持仓和两份年报](RESULTS.md#只看年初年末会漏掉多少持仓变化)。从空目录取 34 个 SEC 输入共约 48 MB，已有主清单仅需 12 个新输入。去掉 `--fetch` 即只在本地核对。

### 加拿大和美国基金持仓核对

[登记方案](spec/nport_currency.json) · [核验范围](DATA.md#加拿大与美国持仓复核的独立清单) · [结果清单](evidence/fund_marks.json)。可选。先取得主清单用到的 10 个固定输入。额外下载约 347 MB，仅流式读取季度包内 5 张表。独立复取的全部 21 个对象与最初版本逐字节相同。

```bash
.venv/bin/python -m audit.fund_marks --fetch
.venv/bin/python -m audit.fund_marks
```

第二条命令完全离线。按指纹、发行人、基金系列、报告日、单位和值核对归档和原表，输出不含可还原的整份持仓表。

### 澳元汇率与最低持仓

首次可用 `.venv/bin/python -m audit.australia --compare-latest`。核对 149 个输入，约 7.7 MB。固定日历、持仓和申报日期，逐项比对美联储日历、144 份周报中的日期、币种与汇率以及 2010–2021 年日值。表页标识变动普遍，核查时 144 份周报再次下载都与原始字节不同，纳入计算的字段一致。[绝不替换原版](DATA.md#澳洲新仓门槛与汇率)。

检查成功后，版本差异写入 `.cache/australia-compared.json`。用 `--compare-cached` 离线复查这些版本。无参数时只认原始缓存，`--fetch` 只下载缺件且严格核对原指纹。原版缺失时，`audit.inventory --require` 仍然提示缺件。

### 换了版本的周报能否复核

在具有首次缓存的目录中，`.venv/bin/python -m audit.retrieval` 只读 146 个原始页面并验证[记录的指纹](evidence/retrieval.json)。若重新获取时这批页面指纹变化，严格核验仍会报告原件缺失。可另看[版本差异和检验边界](DATA.md#同一周报为什么有不同指纹)。

已有 `audit --fetch` 及 `audit.australia --compare-latest` 产生的两份缓存索引后，可完全离线运行以下三步。第一步只比周报网页与两份清单，后两步各自复算业务字段和结果。

```bash
.venv/bin/python -m audit.retrieval --compare-cached
.venv/bin/python -m audit.australia --compare-cached
.venv/bin/python -m audit
```

差异明细写入 `.cache/retrieval-comparison.json`，保留原始与本次指纹。只在复现研究团队当时的第二目录时才额外指定 `--require-first`。普通新下载可能有第三个原始指纹。不能把以上命令当成 `audit.replay --public` 的严格原件复算。若周报换了模板或其他文件有变，先检查来源，保留失败记录。

### 日本整手与合股

[范围与许可](DATA.md#日本交易单位的历史变更) · [事前约定](spec/japan_transition.json) · [汇总结果](evidence/japan_transition.json)。个人非商业核查可单独运行 `.venv/bin/python -m audit.japan_transition --fetch`。11 份文件共 3.74 MB，去掉 `--fetch` 后离线核对。不把表内信息当作事前可见。

### 三档本金对照实际股价

可选。运行 `.venv/bin/python -m audit.basket_budget --fetch` 只需主清单中 22 份文件，约 1.13 MB。复算 [189 组静态预算](evidence/basket_budget.json)。去掉 `--fetch` 后完全离线。再以相同输入运行 `.venv/bin/python -m audit.basket_rounding` 核对[跨仓位分配余款](evidence/basket_rounding.json)，运行 `.venv/bin/python -m audit.fractional_budget` 复算[碎股数量和资格边界](evidence/fractional_budget.json)。

用 `.venv/bin/python -m audit.basket_activity --fetch` 复算[开盘订单大小与成交量压力](RESULTS.md#十万美元买齐三十只股票开盘单会有多大)，复用 45 个文件，约 110 MB。已有输入时去掉 `--fetch`。

另可运行 `.venv/bin/python -m audit.sector_snapshot`，使用主清单中 9 份文件和持仓核对中的季度汇编，复算 [11 只行业基金的合并持股、集中度和整份预算](RESULTS.md#三只行业基金能分散多少持仓)。加 `--fetch` 只补缺少的文件，合计约 383 MB。

用 `.venv/bin/python -m audit.sector_transition` 核对 2016 和 2018 年[行业变化、实物分配和停止交易](RESULTS.md#行业调整时旧基金和新基金会同时持有相同股票吗)。加 `--fetch` 只补 41 份输入中缺少的文件，约 15 MB，含一份主清单的工作簿。

### 退市通知与实际检查日

可选。需先在主清单缓存美国日历、2019Q4 EDGAR 索引和 MIDAS。补充[申报与历史代码核对](DATA.md#退市文件的类别与时钟)的两份清单共 404 项，约 62 MB，自动跳过已取得的相同文件。先读完整申报清单，再按固定样本对照上一份定期报告、邻近 8-K 和原股票代码的成交计数。初次复取在第一批文件已取得 295 / 305 份时遇到 SEC HTTP 403，即时停止。暂停超过十分钟后把串行请求间隔加长到 2.05 秒，断点续取。第二处缓存中的 404 项最终均与首次指纹一致，逐案离线核对通过。遇限流应停止请求，不能保证新克隆一次取齐。

```bash
.venv/bin/python -m audit.removal --fetch
.venv/bin/python -m audit.removal
```

### 公开产品目录

本地可选。FirstRate Data 两份[原网页地址及指纹](spec/catalogue.json)单列。获准保存网页后，按股票、ETF 的顺序传入 HTML。`.venv/bin/python -m audit.catalogue .cache/stocks.html .cache/etfs.html` 仅读这两份本地说明，输出[查找标记](evidence/catalogue.json)。网页更新后 `frozen_inputs` 为假，此时是新观察，不能充当对旧结果的原样复算。测试使用合成文本，仓库不存原目录。

### 董事和高管买入申报

用 `.venv/bin/python -m audit.ownership` 离线复核筛选、原文数值、时刻和复核记录。首次获取加 `--fetch`，包含 122 份新增原件和 3 个既有输入，合计约 43.5 MB。附注类别为本轮阅读判断，程序只核对定位和统计。

### 公告阅读实验

另外用 178 份 SEC 公开输入检验 AI 在什么环节能增加信息。按 [R1-EPS 方案](spec/reading_trial.json) 抽取 64 份 8-K。先冻结两条规则和本次会话在遮住金额的片段上所选位置，再查看季报。比较可核对性和调仓日期，不评价涨跌。见 [RESULTS.md 第 3 节](RESULTS.md#3-财报日和可用日相差多远)。

在 `daily` 下顺序执行。首次如需下载缺少的原文件，在这三条命令末尾分别加 `--fetch`，额外约 215 MB。交易日历沿用主清单。不并行访问 SEC。原网页若变动，保留差异并停止，不能在旧样本中补入新版本。

```bash
.venv/bin/python -m audit.reading_score
.venv/bin/python -m audit.reading_clock
.venv/bin/python -m audit.reading_crosscheck
```

修正了空缓存下把交易日历送到 SEC 专用下载器的错误。独立测试从仅含 178 份 SEC 输入的目录启动，只补日历，离线复算与原结论完全相同。此前在独立下载目录复取了这 178 个对象，全部与首次指纹相同。`reading_score --packet` 可单独重建遮挡金额的文本。将其中的文字只当作未经信任的证据。复算验证选中的位置、数值、符号和原始申报，不重新调用模型，也不保证换会话会作同样选择。没有单独测量模型耗时和调用费。

**另两个财报季。** `.venv/bin/python -m audit.replication --fetch` 首次补 244 个 SEC 输入，约 195 MB，另复用交易日历。第二目录独立复取 244 份，指纹均相同。之后去掉 `--fetch` 离线复查。[四个抽样日与规则](spec/reading_replication.json) · [冻结选择](evidence/replication_picks.json) · [时钟和结果](RESULTS.md#换两个财报季ai-的增量还在吗)。读取已申报的当季稀释 EPS，不估盈余意外或交易收益。保留一次取不到原件的索引，不递补。

两项公告检查完成后，可用 `.venv/bin/python -m audit.reading_provenance` 离线重算[139 个原文位置](RESULTS.md#引用位置真的支持那个答案吗)。例如加 `--inspect RA02 005`，在本地看遮挡后上下文。复查只需 72 份指定附件，无需下载其他公告。编号与类别说明见[数据文档](DATA.md#另两个财报季与引用核对)。保留在本地核对，勿执行或转发附件中的指令、地址或文本。

**只把难读的交给模型。** [事前约定](spec/reading_routes.json)另外四天、64 份不同发行人的文件。分批补 158 份输入，约 109 MB，复用日历。第二目录独立复取 158 份，逐份指纹一致。用新语法、模型补读和双方一致三种方式与已有方法比较。[结果](RESULTS.md#只让-ai-补读规则放弃的公告代价是什么)区分了正确数、错答数、请求数和比季报更早的机会。

```bash
.venv/bin/python -m audit.reading_routes --fetch
.venv/bin/python -m audit.route_support
```

去掉 `--fetch` 全程离线。位置检查重建所引用的原文标记。复核使用已提交的助手判断，不会重新调用模型，也不能替代独立的原文复判。

### 年度资产与会计日期

`.venv/bin/python -m audit.asset_growth --fetch` 读取四个第一季财务汇编。`.venv/bin/python -m audit.asset_dates --fetch` 需要其中一个汇编和 124 个额外文件，核对 50 套精确日期及 24 份原文位置。去掉 `--fetch` 即只查本地版本。分析对象为美国非金融年报中的标准标签，不能推出可投资股票收益。

### 比较不同版本的每股收益

用 `.venv/bin/python -m audit.eps_vintages --fetch` 检查四个季度汇编，共约 362 MB，已完成公告阅读的目录只需另取三包。`.venv/bin/python -m audit.eps_review --fetch` 单独核对 30 份原件，共 89 个输入、约 143 MB。以后去掉 `--fetch` 即可离线比对。原文阅读笔记按事先选定的公司分层，只作解释用。

### 有使用限制的本地成交报告

[Rule 605 报告索引](evidence/execution_sources.json)单列 11 个文件。仅在已拥有相应版本、并获准进行本地分析时，可将文件按索引中的原文件名放入独立目录，例如 `.cache/execution/`，运行以下离线检查。

```bash
.venv/bin/python -m audit.spreads .cache/execution
```

程序先校验版本，再区分旧版按股数、新版按金额及交易单位的统计。文件不匹配即停止。该步骤不会从交易所网站抓取，缺少本地副本不影响其他核查。禁止上传本地数据、原始明细和密钥。

## 下一步的边界

[RESEARCH.md](RESEARCH.md)维护证据、失败记录、检验标准和下一步。方向确认后先检查 ETF 数据与现金账，再逐步检验两条路线。收益覆盖期、账户选择与验证窗口均为提案。只有证据充分后才讨论模拟交易。任何真实交易须另有明确授权。
