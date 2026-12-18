---
name: stock-valuation-screener
display_name: A股估值偏离扫描器
display_name_en: A-Share Valuation Deviation Scanner
version: 3.2.0
description: >-
  A 股每日估值偏离扫描器。收盘后扫描全市场，从 6 类维度筛选"估值偏离机会"，生成 Excel/Word/PPT/HTML 四件套研究报告。
  覆盖绝对低估（多倍数 + 3 阶段 DCF + 价值陷阱过滤）、相对低估、历史分位、舆情事件、ETF 折溢价、高股息红利；
  附带热门板块估值与资金流、底部异动监控、主力资金监控、组合健康度(HHI)、数据质量评估、轻量回测。
  扫描结果自动入库 SQLite 扫描历史，可写入 ima/dify/Obsidian/语雀/Notion/思源 等 11 类知识库（可读回、可搜索），
  并用命中跟踪闭环回看历史命中收益、验证策略通过率。
  触发场景：估值偏离、股票筛选、低估扫描、估值修复、超跌机会、事件驱动、每日复盘、收盘后扫描、PEG、DCF估值、
  相对估值、历史分位、管理层舆情、估值分析、风险评分、综合偏离度、ETF折价、套利、高股息、红利低洼、QDII、
  机会确定性、多步DCF、敏感性分析、板块偏离、板块Z-Score、Word报告、PPT报告、研究报告、分析报告、板块热力图、
  板块轮动、热门板块、板块资金流、龙头股、资金流向、主力净流入、聪明钱、量化信号、动量、融资融券、HTML报告、
  组合分析、数据质量、回测、HHI、行业集中度、并行扫描、热门板块便宜股、补涨候选、净值便宜板块、双重信号、
  热度估值象限、资金流持续性、量比、换手率、放量活跃、底部异动、异动监控、资金监控、底部吸筹、放量异动、
  robust z-score、连续流入、大额流入、语音交互、语音助手、TTS、STT、口语指令、知识库、数据库、ima、dify、
  Obsidian、语雀、Notion、思源、flomo、SQLite、扫描历史、命中跟踪、策略验证、股票卡、扫描日报、
  环境自检、依赖检查、doctor、数据校验、异常字段、风险扣分、确定性评分。
description_zh: "A 股每日估值偏离扫描器：收盘后扫描全市场，从 6 类估值偏离维度筛选低估机会，生成 Excel/Word/PPT/HTML 四件套报告，含热门板块、底部异动、资金监控、组合健康度、SQLite 扫描历史与 11 类知识库双向同步。"
description_en: "A-share daily valuation deviation scanner: scans the whole market after close, screens 6 dimensions of valuation deviation, and generates Excel/Word/PPT/HTML research reports, with hot-sector analysis, bottom-anomaly monitoring, capital-flow tracking, SQLite scan history, and 11-adapter knowledge-base sync."
tags: [股票筛选, 估值, DCF, PEG, 相对估值, 历史分位, 事件驱动, 每日扫描, Excel, Word, PPT, A股, 估值分析, 风险评分, ETF折溢价, 高股息, 红利低洼, Z-score, EV/EBITDA, DDM, 多步DCF, 情景分析, 敏感性测试, 板块偏离, 板块热力图, 板块轮动, 价值陷阱, 量化分析, 研究报告, 热门板块, 板块资金流, 龙头股, 资金流向, 主力净流入, 聪明钱, 动量信号, 融资融券, HTML报告, 组合分析, 数据质量, 回测, HHI, 行业集中度, 并行扫描, 便宜度评分, 补涨候选, 净值便宜板块, 双重信号, 偏离度评分, 热度估值象限, 资金流持续性, 量比, 换手率, 底部异动, 异动监控, 资金监控, 底部吸筹, robust z-score, 大额流入, 语音交互, TTS, STT, 知识库, 数据库, ima, dify, Obsidian, 语雀, Notion, 思源, flomo, SQLite, 扫描历史, 命中跟踪, 策略验证, 股票卡, 扫描日报]
license: MIT
author: "Skill of Me"
allowed-tools: Bash, Read, Write, Edit, Glob, Grep, WebFetch, WebSearch
---

# A股估值偏离捕捉 v3.2

收盘后扫描全 A 股，捕捉 6 类**估值偏离机会**，自动生成 **Excel + Word + PPT + HTML** 四件套报告
（`--report-format all` 出三件套，加 `--html-report` 才是完整四件套）；
附热门板块估值、底部异动与主力资金监控；扫描结果自动入库（SQLite 扫描历史）并可一键写入 11 类知识库，
形成「筛选 → 入库 → 知识沉淀 → 命中跟踪验证」的研究闭环。

**本工具输出的是"机会提示"，不是买入推荐。** 详见下方重要限制与 `references/disclaimer.md`。

---

## 重要限制（先读）

| 限制 | 说明 |
|------|------|
| 🔴 **DCF 是简化版** | 历史 PE 中位数法 + 两阶段 DDM + 3 阶段情景/敏感性框架，**不是专业 DCF 模型**（不预测未来现金流），仅作辅助参考 |
| 🔴 **公告检测基于关键词** | 关键词匹配判断"治理负面"，正常公告可能被误标 |
| 🔴 **次新股/冷门股支持不足** | 历史不足 5 年时历史分位策略不触发；冷门股财务数据可能缺失 |
| 🟡 **评分 ≠ 买入推荐** | 综合偏离度 70 分不代表一定上涨；必须结合风险评分与触发逻辑链 |
| 🟡 **数据延迟** | akshare 为收盘后快照，非盘中实时 |
| 🟡 **依赖 akshare** | 真实模式需 `pip install akshare`，未装时自动降级到 mock/demo，功能不受损 |
| 🟡 **Word/PPT/图表依赖** | 需 `pip install python-docx python-pptx matplotlib numpy`；缺 docx/pptx → 该格式跳过并告警；缺 matplotlib/numpy → Excel 静默回退 v1.x 精简版（无图表/无 ⑬-⑯/无免责声明 sheet）|
| 🟡 **回测仅供参考** | 用历史市值变化代理收益，非实盘验证 |

> 💡 **定位**：辅助研究分析的估值偏离扫描器，帮用户快速筛出值得关注的标的，
> **不替代深度研究和专业判断**。任何对外输出必须附免责声明。

> ⚖️ **合规底线**：本工具输出的一切内容**仅供学习与研究参考，不构成任何投资建议或买卖推荐**。
> 不出现"必须买""全仓""稳赚""建议买入"等指令性措辞；必须标注数据模式与数据质量等级；
> 报告文件须包含 `references/disclaimer.md` 全文。

---

## Step 1：检测运行环境（必做，决定后续路径）

**不要跳过这一步。** 不同环境的可用路径不同，跳过会导致命令失败或静默降级。

**1.0 一键自检（v3.2）**：`python scripts/daily_scan.py --doctor` — 检查解释器/依赖/样本/输出目录并给出建议命令。

**1.1 确认解释器**（`sys.executable` 不是预期解释器时，如指向 LibreOffice 自带的
`C:\Program Files\LibreOffice\program\python.exe` 或没有装依赖的虚拟环境，
改用 `py -3.11` 或完整路径调用）：

```bash
python -c "import sys; print(sys.executable); print(sys.version.split()[0])"
```

Python **< 3.9** → 停止，工具不兼容。

**1.2 检测依赖**：

```bash
python -c "import sys,importlib.util as u;n=['akshare','docx','pptx','matplotlib','yaml','openpyxl'];print('python',sys.version.split()[0]);[print(x,'OK' if u.find_spec(x) else 'MISSING') for x in n]"
```

**1.3 检测结果 → 路径决策**：

| 检测结果 | 判定 | 后续路径 |
|---|---|---|
| `yaml` MISSING | 🔴 致命 | 停止执行，`pip install pyyaml` |
| `akshare` MISSING | 🟡 降级 | 只能用 `--demo`；真实模式不可用，提示 `pip install akshare` |
| `docx` / `pptx` MISSING | 🟡 降级 | Word/PPT 跳过并告警，其余格式照常；需要则 `pip install python-docx python-pptx` |
| `matplotlib` / `numpy` MISSING | 🔴 报告降级 | Excel **静默回退 v1.x 精简版**（缺 封面/执行摘要/⑬-⑯ 与全部图表/免责声明 sheet）；`--no-charts` 无效（模块级 import）。需完整报告 → `pip install matplotlib numpy` |
| 其余 OK | 🟢 全功能 | 走完整路径（真实模式可用）|

**退出条件**：拿到依赖表，并据此确定 Step 2 的 `--report-format` / `--no-charts` / 运行模式。

> **不确定时优先 `--demo`**：demo 离线、秒级完成、结果可复现，适合验证链路；
> 确认流程通再切真实模式。

---

## Step 2：确定运行参数

**参数默认值表**（完整参数表见 `references/cli-reference.md`）：

| 参数 | 默认值 | 何时改 |
|---|---|---|
| `--demo` | 关（真实模式） | 首次运行、离线环境、验证流程时加 |
| `--strategies` | 全部 7 个 | 用户只要某一类时（取值见下）|
| `--report-format` | `excel` | 需要完整报告用 `all`；只要看板用 `html` |
| `--html-report` | 关 | 需要在指定格式**之外**再出一份 HTML 时加 |
| `--no-charts` | 关 | Step 1 检测到 matplotlib 缺失时**必须**加 |
| `--workers` | `1` | 真实模式推荐 `4`-`8`（akshare 是 I/O 密集）|
| `--save-json` | 关 | 后续要写知识库或做跨期对比时**必须**加 |
| `--save-csv` | 关 | 需要表格化摘要时加 |
| `--backtest` | 关 | 用户问"这个策略灵不灵"时加 |
| `--benchmark` | 关 | 排查性能问题时加 |
| `--voice` | 关 | 用户明确要语音交互时加 |
| `--kb` | 关 | 需写入已登记的知识库目标时加 |
| `--no-db` | 关 | 不想污染扫描历史库时加 |
| `--output` | `~/.stock-valuation-screener/outputs/` | 用户指定路径时 |

**策略取值**：`absolute` `relative` `historical` `event` `dividend` `etf` `nav`
（别名 `absolute_value` / `relative_value` / `historical_low` / `event_drive` / `dividend_yield` /
`etf_discount` / `nav_sector` 同样有效；未知名称会打印 WARNING 并被忽略。）

**默认组合**（用户未给任何细节时）：`--report-format all --html-report --save-json --workers 4`。
真实模式耗时较长，若无明确要求，**先跑 `--demo` 验证链路**。

**退出条件**：确定运行模式（demo/真实）+ 完整命令串。

---

## Step 3：执行扫描

在 skill 根目录下执行：

```bash
python scripts/daily_scan.py --demo --report-format all --save-json
```

- **必须带 `--save-json`**：Step 6 的知识库写入、Step 7 的跟踪对比都依赖扫描 JSON。
- 命令耗时较长（真实模式全市场），**用后台任务执行并轮询**，不要前台长阻塞。
- 日志出现 `WARNING 未知策略名被忽略` → 用户指定的策略名有误，修正后重跑。

**退出条件**：进程退出码为 0，且产出 JSON（`~/.stock-valuation-screener/outputs/valuation_screen_<date>.json`）。

---

## Step 4：校验扫描结果（不要只看"完成"）

从日志逐行确认**这四项**，任一不达标就要在最终输出中如实说明：

| 日志关键字 | 期望 | 不达标时 |
|---|---|---|
| `启用策略: ...` | 列出用户要的策略 | 策略被 config 或 `--strategies` 过滤掉了 |
| `过滤后股票数: N` | N > 0（真实模式应达千级）| N 过小 → 股票池过滤过严或数据源异常 |
| `命中: N` + `命中率` | N ≥ 0 且合理 | N=0 → 阈值未触发，不等于工具故障，但必须告知用户 |
| `数据质量: ... 等级={...}` / `数据校验异常`（v3.2）| A/B 为主，校验异常少 | 大量 C/D 或异常多 → 查 `quality.validation_warnings`，下调结论强度 |

其它必看项：`底部异动: 检出 N 只`、`组合摘要: HHI=... 健康度=...`、`命中跟踪: 回看 N 只历史命中`。

**降级判定**：日志出现 `source=sample` / `mock` / `使用内置数据` → 本次是 **demo/mock 数据**，
最终输出**必须标注"数据非实时，离线 mock 兜底"**。

**退出条件**：四项校验完成，知道本次结果能支撑到什么结论强度。

---

## Step 5：生成报告

`--report-format all` = Excel + Word + PPT **三件套**；要 HTML 看板需**另加 `--html-report`**
（那才是完整四件套）。**只有 Excel**（默认）时可从已有 JSON 补生成：

```bash
# 从已有 JSON 补生成其它格式（不重扫）
python scripts/reports_cli.py --input outputs/valuation_screen_<date>.json --format all
```

| 格式 | 适用场景 | 依赖 |
|---|---|---|
| Excel | 详细数据分析（多 sheet + 图表）| `openpyxl` |
| Word / PPT | 研究报告 / 会议演示 | `python-docx` / `python-pptx` |
| HTML | 交互式看板（Chart.js，单文件自包含）| 无 |

**退出条件**：拿到报告文件路径（Excel/Word/PPT/HTML），能报给用户。
sheet 清单与图表说明见 `references/report-structure.md`。

---

## Step 6：写入知识库与扫描历史（可选，用户要求时）

**6.1 扫描历史（默认自动）** — 结果自动入库 `~/.stock-valuation-screener/db/scan_history.db`
（`--no-db` 可关），同日重跑幂等替换。`kb_cli.py query --code 600519`（单股命中历史）/
`compare`（与上一期对比：新增/消失/连续命中）/ `stats`（数据库总览）。

**6.2 知识库（需先登记目标）** — 完整参数见 `references/cli-reference.md`。

```bash
# 登记（类型：markdown/obsidian/sqlite/json/csv/ima/dify/notion/yuque/siyuan/flomo）
python scripts/kb_cli.py add-target --name 本地库 --type markdown --path "D:/kb/估值扫描"
python scripts/kb_cli.py add-target --name ima笔记 --type ima

# 写入（扫描时加 --kb 可一步完成）/ 读回 / 搜索
python scripts/kb_cli.py write --json outputs/valuation_screen_<date>.json --target 本地库
python scripts/kb_cli.py read --code 600519      # 股票卡
python scripts/kb_cli.py search --query 茅台      # 全类型搜索
```

- **凭证一律走环境变量**，不写入 `config.yaml`、不入库。变量清单见 `references/knowledge-base.md`。
- 单目标失败会被隔离，不影响其它目标；**要如实报告哪些目标写成功、哪些失败**。
- 不重扫、直接补投：`python scripts/daily_scan.py --kb-only outputs/valuation_screen_<date>.json`
- **退出条件**：知道写入了哪些目标、哪些笔记类型（股票卡/扫描日报/板块/异动/MOC）、哪些失败。

---

## Step 7：命中跟踪与策略验证（可选）

回答"这个策略到底灵不灵"时使用（v3.2 起自动取现价与 `config.yaml` 阈值，不再全是"数据不足"）：

```bash
python scripts/kb_cli.py track [--demo]   # 实时行情；离线加 --demo 用内置价格（非实时）
```
- 区间收益 + 验证结论三态：**达标 / 失败 / 观察**
- 距上次命中 **≥5 个交易日**才下"达标/失败"结论，否则记为"观察中"
- 输出策略通过率横向对比（哪种策略有效、哪种常年空转）

**退出条件**：拿到策略通过率结论；若样本不足（多为"观察中"），如实说明样本不足而非强行下结论。

---

## Step 8：输出结论给用户

按需裁剪以下结构，**报告文件路径必须以可点击形式给出**：

```
1. 📊 扫描概览 — 标的数 / 命中数 / 命中率 / 扫描日期 / 数据模式（demo 或真实）
2. 🎯 估值偏离机会 — 代码 / 名称 / 现价 / 综合偏离度 / 风险评分 / 确定性评分 / 触发逻辑链
3. 📈 热门板块（本次有数据时）— 板块 / 热度评分 / 资金流向 / 龙头股 / 估值便宜股
4. 🔔 底部异动（本次有数据时）— 异动股 / 异动分 / 量比 / 换手率 / 底部得分
5. 💰 资金监控（本次有数据时）— 主力净流入 / 连续天数 / 方向反转 / 大额流入
6. 📄 报告路径 — Excel / Word / PPT / HTML 的实际文件路径
7. 📚 知识库与跟踪（本次执行了才写）— 同步目标 / 写入状态 / 命中跟踪结论
8. ⚠️ 风险提示 — 数据质量等级 / demo 模式标注 / 估值模型局限 / 样本不足说明
9. ⚠️ 免责声明（强制，不可省略）
   "以上为估值偏离机会筛选结果，基于公开数据与量化模型，非投资建议。数据可能滞后，筛选仅供参考，投资有风险。"
```

**合规底线**（每次给投资相关结论都要满足）：

- 不出现"必须买""全仓""稳赚""建议买入"等指令性措辞
- 一定标注数据模式（demo/真实）与数据质量等级
- 一定附免责声明；报告文件须包含 `references/disclaimer.md` 内容

---

## 六类筛选策略

| 策略 | 触发条件 | 核心指标 |
|---|---|---|
| ① 绝对估值低估 | DCF / DDM / PEG 综合判断内在价值高于市值 | 内在价值 vs 市值（>20%）/ PEG<0.8 |
| ② 相对估值低估 | 同板块同类型公司中 PE/PB 显著低于中位数且业务良好 | 板块内 PE 百分位<20% + ROE>10% |
| ③ 历史分位低估 | 当前 PE/PB/市值跌破近 5 年最低 10% 分位 | 5 年 PE 分位<10% |
| ④ 舆情事件机会 | 治理负面公告 + 业务面正常 + 短期跌幅 > 10% | 舆情严重度中/低 + 业务正常 |
| ⑤ ETF 折溢价机会 | ETF 二级市场相对 IOPV 偏离 | 折价率 < -1% 或 溢价率 > 1.5% |
| ⑥ 高股息红利机会 | 高股息 + 良好 ROE + 合理 PB + 稳定分红 | 股息率>5% + ROE>8% + PB≤5 |

**扩展分析模块**（随主扫描自动产出，明细见 `references/report-structure.md`）：热门板块（热度/资金流持续性/估值象限/偏离股）、净值便宜板块（ETF 折价聚合 + 双重信号）、
底部异动（底部得分 + 量比/换手率 robust z-score）、资金监控（连续净流入/反转/大额）、组合聚合（HHI/健康度）、数据质量（A-D 等级）、轻量回测。

---

## 评分读法

| 评分 | 区间 |
|---|---|
| 综合偏离度（0-100）| 强 ≥80 / 中度 60-79 / 轻度 40-59 / 弱 <40 |
| 风险评分（0-100）| 高风险 ≥50 / 中风险 25-49 / 低风险 <25（与 `utils_risk_analyzer` 实现一致）|
| 确定性评分（0-100）| 高 ≥80 / 中 60-79 / 低 <60 |

综合偏离度是**相对值**：≥70 高度关注、50-70 适度关注、<50 暂时观望；必须结合风险评分判断。v3.2 起确定性评分对风险分 >40 的标的扣分（最多 -15），异常字段写入 `quality.validation_warnings`，C/D 等级须下调结论强度。

---

## 场景 → 命令速查

| 用户说 | 执行 |
|---|---|
| "扫描一下/每日复盘/收盘后扫描" | `daily_scan.py --demo`（首次）或不加 `--demo`（真实）|
| "帮我筛选低估的股票" | `daily_scan.py --report-format all --save-json` |
| "只找 ETF 折价的 / 只找高股息的" | `daily_scan.py --strategies etf` / `--strategies dividend` |
| "热门板块 / 底部异动 / 主力资金" | 随主扫描自动产出，读取日志对应段落 |
| "分析一下 600519" | `kb_cli.py read --code 600519`（已有卡）或对该股单跑扫描 |
| "生成报告/给我 Excel" | `reports_cli.py --input <JSON> --format all` |
| "存到知识库/Obsidian" | `add-target` 登记 → `daily_scan.py --kb` 或 `kb_cli.py write --json <JSON>` |
| "这个策略灵不灵/胜率如何" | `kb_cli.py track`（需历史库有 ≥2 期数据）|
| "和上次比有什么变化" | `kb_cli.py compare` |
| "每天自动跑/定时扫描" | 见 `references/scheduling.md`（schtasks / cron）|
| "环境正常吗/为什么跑不出结果/确定性为何变低" | `daily_scan.py --doctor`；风险扣分查 `risk.total_risk` |

---

## 时间预算（真实模式）

`15:30` 拉数据 → `15:35` 策略扫描（`--workers` 并行）→ `15:40` 量化/热门板块/净值板块 → `15:44` 组合与质量 → `15:45` 四件套报告 → `15:50` 落盘 + 入库 + 跟踪回看。

---

## 参考文件

| 文件 | 用途 |
|---|---|
| `references/cli-reference.md` | 三个 CLI 的**实测**参数表、策略名、输出位置 |
| `references/report-structure.md` | Excel sheet 清单、四格式结构、图表清单、评分读法 |
| `references/troubleshooting.md` | 故障排查速查 + FAQ + 环境问题 |
| `references/python-api.md` | Python API 导入方式与函数签名 |
| `references/valuation-methods.md` | 估值方法论（DCF/DDM/PEG/相对/历史分位）|
| `references/knowledge-base.md` | 11 类知识库适配器与凭证环境变量 |
| `references/data-sources.md` | 数据源对比与备选方案 |
| `references/disclaimer.md` | 免责声明全文（报告必须附带）|
| `references/scheduling.md` | 定时任务配置（Windows 任务计划 / cron）|
| `references/changelog.md` | 版本演进存档（历史查阅用）|
| `config.yaml` | 全部可调参数（15 个配置节）|
| `scripts/daily_scan.py` / `reports_cli.py` / `kb_cli.py` | 扫描 / 报告 / 知识库三个入口 |
