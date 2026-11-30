# LH 本地回测实验 001

问题：做多生猪期货时，增加「河南生猪现货较上周确认上涨」条件，避开多少亏损、错过多少盈利？

首版为命令行研究实验，与 Streamlit 看板、日终采集和个人持仓独立。**当前 A 版已跑完；B 版待补可靠、带历史发布时间的河南同口径报价，尚不能回答避亏／错盈金额。** 研究命令不执行 Git 提交或推送，不连接账户、不下实盘单。

## 从仓库根目录运行（Windows / Python 3.11）

```powershell
# 首次建立独立环境；使用仓库已有 .venv 的 Python 创建，不修改它的依赖
.\research\setup.ps1

# 本机已有历史缓存时，离线重跑两组实验
.\research\.venv\Scripts\python.exe research\run_lh.py

# 新环境没有数据时，显式下载缺少的公开日线；已有缓存不覆盖
.\research\.venv\Scripts\python.exe research\run_lh.py --fetch
```

如 PowerShell 禁止执行脚本，可依次运行：

```powershell
.\.venv\Scripts\python.exe -m venv research\.venv
.\research\.venv\Scripts\python.exe -m pip --isolated install -r research\requirements.lock.txt --index-url https://pypi.org/simple
.\research\.venv\Scripts\python.exe research\run_lh.py --fetch
```

每次写入新的 `research/results/<运行时间>/`，拒绝覆盖已有结果；`research/results/latest.json` 指向最近一次成功实验。双击该目录的 `index.html`，在浏览器本地查看，不必启动看板服务。报告包含离线 Plotly 图、静态 PNG 和 CSV；没有外部 CDN 依赖。`--output <新目录>` 可指定结果位置。

依赖声明是 `requirements.txt`，本次实际安装的完整版本锁是 `requirements.lock.txt`；RQAlpha 6.5.0，Python 3.11。`setup.ps1` 使用版本锁。独立环境、公开数据缓存和生成结果已加入 Git 忽略。

## 复用及数据来源

- 原项目是 Python、Streamlit、Pandas、Plotly、DuckDB；主源 `AkshareSinaAdapter.futures_zh_daily_sina`，备源东方财富。日线存于 `futures_daily`，合约存于 `instrument`，原响应另存 Parquet。正常看板入口是 `scripts/start_ui.ps1` / `python -m quantview ui`。
- 复用 `Repository.query` 只读查询、`parse_contract_code` 的 `DCE.LH.YYMM` 身份和 `TradingCalendar.trading_days`。没有调用 initialize/upsert 或加载会创建应用路径的配置，不修改看板库。
- 初次检查本地库只保留 LH2611、LH2701…LH2709 的近期记录（最早 2026-07-22），没有 LH2505。仓库已核验日历只有 2026 年，不适用本次历史样本。没有找到适用的 AGENTS.md 或已有 research 目录。
- RQAlpha 官方[介绍](https://rqalpha.readthedocs.io/zh-cn/latest/intro/overview.html)将免费数据描述为 A 股日线，不能假设含所有到期 LH。因此在先查本地库之后，复用现有新浪 adapter 的**同一公开 API**，用有界超时请求原始 JSONP。引擎通过本实验 `LocalDailySource` 读取这些真实日线，不需要 RQData 账号或付费接口，也未下载股票全量 bundle。
- 新浪入口：`https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_V21052021_4_12=/InnerFuturesNewService.getDailyKLine`，参数 `symbol=LH2505&type=2021_04_12`（后者沿用 AKShare 的接口参数，不是行情所属年）。逐字节响应按 SHA256 归档，`latest.json` 保留 URL、合约、抓取时间、格式、哈希。再次运行校验哈希；不复权、不拼连续合约、不用收盘替代结算。
- 2024/2025 的 Markets Open 地址实测返回 404，未使用 2026 日历倒推。`calendar_holidays.json` 按大商所年度公告原文整理休市区间、补足周末；[2024 公告](https://m.hicend.com.cn/h5/CommonArticleDetail/10937)、[2025 公告](https://oa.hicend.com.cn/h5/CommonArticleDetail/12808)为海证期货转载，明确不是交易所直连接口。HTML 备份在本机 `research/data/calendar/`，哈希在运行清单中。逐自然日表随结果导出。历史日历不写回应用。
- 所有合约均对照日历列出缺失／意外交易日。数据中有部分交割月缺口，报告明确列出，既不前向填充也不插造行情；当前开仓规则要求在交割月前退出。持仓日缺少 bar 或真实结算价会报错，不生成假完整净值。
- 新浪 LH2503、LH2505、LH2507 的 2024-09-25 结算价为 0；原始文件保留 0，标准视图置缺失，仅有效收盘参与预热。正式样本从 2025 年开始，这一天没有回测持仓。若把回测区间改到该日且持仓，拒绝估值。

公开行情只作本地个人研究；没有把下载数据加入版本控制或重新发布。首次下载和安装需要网络，失败会打印到具体合约；已取得合约仍可完成单合约流程验证。`--fetch` 只允许下载缺少的缓存，不会更新或覆盖既有来源版本。

## 两版规则：只改变入场条件

默认对比 LH2503、LH2505、LH2507、LH2509、LH2511 五个真实合约；同时单独运行 LH2505 作流程验证。选择规则事先固定，不按回测结果选择主力或合约。2025-01-02—2025-10-31 为统一账户观察区间；MACD 预热使用每个合约自首条真实记录起的历史收盘。逐合约原始区间、实际首笔入场／最后平仓、交易数列在 `sample_coverage.csv`。

1. `DIF=EMA12(close)-EMA26(close)`；`DEA=EMA9(DIF)`。EMA 为递推式 `adjust=False`，首条真实收盘初始化，前 59 条不发信号，第 60 条起可用。前一日 DIF≤DEA 且当日 DIF>DEA 为金叉。不是 TA-Lib 的 SMA 初值实现，需按本口径复核。
2. 信号时点为当日上海时间 15:00。A 于**下一个 DCE 交易日开盘**尝试做多一手。B 仅再要求该时点可见的河南同口径现货报价严格高于七天前报价。
3. 每个金叉独立一手，允许同合约多个信号的持有期重叠；B 不因为跳过旧信号而获得 A 没有的新信号。平仓按信号批次记录，与引擎聚合持仓逐日对账。
4. 入场日记第 0 日，**再过 10 个交易日**开盘尝试平仓；例如 2025-01-15 入场，第 10 日为春节后的 2025-02-06。开仓失败不追单；平仓失败在后续交易日开盘重试，延迟及原因保留。预定第10日进入交割月，或超出实验末日，两版共同排除；没有用未来盈亏筛选。
5. 两版均使用初始资金 1,000,000 元、乘数 16 吨／手、最小变动 5 元／吨，保证金比例固定 20%；开／平各按成交名义金额的 0.0002 收费（万分之二），各有不利 1 跳滑点。**这些是可复跑研究假设，未重建逐日交易所临时费率或个人券商费率。** CLI 支持 `--capital`、`--fee-rate`、`--slippage-ticks`、`--margin-rate`；持有期本实验固定 10 日。
6. RQAlpha 的日线 open_auction 阶段采用真实日开盘；6.5 版默认竞价撮合跳过滑点，因此 `OpeningMatcher` 专门施加声明的一跳成本。策略只在 open_auction 发单，每笔成交检查阶段及 `原开盘±滑点`，不让日线默认收盘撮合混进来。`engine_time=00:00` 是 RQAlpha 日频事件的占位时间，不能解读为交易所午夜成交。
7. 缺 bar、无当日成交、一字行情保守拒绝；RQAlpha 的资金／保证金拒单也导出原因。**日线没有历史涨跌停价、竞价量和盘口，普通开盘是否存在涨跌停排队无法核验**，成交都是明确假设下的引擎模拟成交，不能称为历史真实可成交。全日 OHLC／零成交检查只用于事后排除明显不可成交日，不参与 MACD 或现货条件。未按未来全天成交量推算开盘成交比例。

## 河南现货 CSV

`henan_spot_template.csv` 只有表头，未填任何虚构报价。复制到本地 `research/data/henan_spot.csv` 后填入可靠历史数据：

| 字段 | 必填口径 |
|---|---|
| quote_date | 报价所属日期，YYYY-MM-DD |
| published_at | 历史首次公布／本次修订的真实时间，含时区，例如格式 `2025-03-07T10:00:00+08:00`；这是格式示例，不是已核验发布时间 |
| region | 固定填 `河南` |
| price | 正数；生猪现货而非猪肉零售、仔猪或期货 |
| unit | 固定一种 `元/公斤`、`元/千克`、`元/吨`、`CNY/kg`、`CNY/tonne` |
| series_id | 默认 `henan_live_hog`；同一品级／采价市场／统计方式构成一个序列，换口径另起ID |
| source | 同一来源及可复核资料标识；一条序列中保持一致 |

```powershell
.\research\.venv\Scripts\python.exe research\run_lh.py --spot-csv research\data\henan_spot.csv --spot-series henan_live_hog
```

仅使用 `published_at <= signal_date 15:00+08:00` 的数据；先选最近报价日，再选该日当时可见的最后一次修订，与**报价日期恰好早7个自然日**、当时已公布的同序列报价比较。不会把下一周发布的周均价倒填到上周，也不把事后修订覆盖到历史信号。报价超过7天、上周同日报价缺失均标记 missing。周度序列须保证每周同一统计周期和 quote_date 定义。

本轮没有可靠的河南带发布时间历史文件；公开的无发布时间曲线、全国生猪均价或猪肉价不能替代。缺数据时 `B=pending_spot_data`（待补数据），B 净值 CSV 只保留表头、图上标明待补，绩效和避亏／错盈留空。补入部分报价可运行 B，但显示 `partial_spot_coverage`；缺报价信号暂不入场、单列，不能把账户差额全部解释成有效过滤收益。

## 输出及绩效口径

每个实验目录包含：

- `trades_A/B.csv`：逐信号配对交易、真实合约、计划／实际日期、撮合价、双边费用、净盈亏及未成交／未平仓状态。
- `fills_A/B.csv`、`orders_A/B.csv`：RQAlpha 成交 ID、订单 ID、数量、费用、拒绝／延期原因。
- `equity_A/B.csv`、`equity.png`、`report.html`：两版净值（B 有数据才绘制）。每天用成交重建的净值须与引擎期货账户相等，误差上限 1e-6 元，否则报错。
- `summary.csv`：完成交易次数、扣费后每手均值、期末净盈亏、收益、最大回撤、年化收益和夏普，未平仓与入场失败数另列。
- `filtered_signals.csv`：已知报价不高于上周的信号，两期报价日期、发布时间、单位、来源、A 的模拟成交价、平仓和最终净盈亏；`filter_totals.json` 分别汇总避开的负盈亏绝对值、错过的正盈亏及净差。
- `missing_spot_signals.csv`：缺报价单列，保留对应 A 交易结果；`signals.csv` 是完整联表，`ineligible_signals.csv` 单列共同入场规则排除项。
- `sample_coverage.csv`、`manifest.json`：实际样本、来源／数据／代码哈希、成本参数、环境版本、日历及数据质量缺口。

账户净值按**结算价**盯市、扣除实际引擎费用，分母为全部初始资金，包含闲置现金，非期货价格涨幅或保证金回报。每日简单收益 `E(t)/E(t-1)-1`，首日前值为初始资金，包括空仓交易日。最大回撤包括初始资金这个起点。夏普采用日收益均值／样本标准差（ddof=1）×√252，无风险利率0，零波动留空。年化收益 `(期末净值)^(252/交易日数)-1`。每手均值仅统计已完成的一手往返交易，未平仓另列。

顶层结果目录另保存 LH2505 的 `bar_check.json`（期望值与实际值）、输入日线 CSV、逐日 `calendar.csv`、`calendar_audit.json` 和完整环境版本。`--contracts` 可以指定可取得的真实 LH YYMM 合约；当前日历仅覆盖 2024/2025，其他年份明确报错，需要补充已核验日历，不按普通工作日猜测。

## 验证

```powershell
.\research\.venv\Scripts\python.exe -m pytest research\tests -q -o cache_dir=research/data/pytest_cache
.\research\.venv\Scripts\python.exe -m pip check
```

测试的合成行情和报价只验证机制，不会写入或冒充真实实验的 B 绩效。覆盖因果 EMA、发布时间／事后修订、同口径周比较、缺数据不记避亏、节假日跨越、下一开盘、一跳成本、10日退出、重叠批次、拒单与延期、保证金不足和逐日账户对账。
