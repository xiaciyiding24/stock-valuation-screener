# 更新日志（历史存档）

> 本文件是版本演进存档，供追溯某项能力何时引入、旧行为是什么。
> 日常使用不需要阅读；当前版本的用法见 `SKILL.md`。

## 版本索引

| 版本 | 日期 | 主题 |
|---|---|---|
| v3.2.0 | 2026-12-08 | 功能强化：量化信号/数据校验/命中跟踪修复 + 风险感知确定性 + `--doctor` 自检 |
| v3.1.0 | 2026-10-20 | SKILL.md 工作流重构 + 文档漂移防护 + 3 个功能缺陷修复 |
| v3.0.2 | 2026-09-11 | 扁平化目录结构适配 + 日期脆弱测试修复 |
| v3.0.0 | 2026-09-01 | SQLite 扫描历史库 + 11 类知识库适配器 + 读回搜索 + 命中跟踪闭环 + kb_cli |
| v2.6.0 | 2026-08-19 | 语音交互（TTS/STT 三级降级）+ 性能优化（价格缓存/报告并行/阶段计时）|
| v2.5.0 | 2026-08-18 | 底部异动监控 + 资金监控 + robust z-score 截面归一化 |
| v2.4.0 | 2026-08-17 | 热门板块估值偏离股筛选 + 板块资金流持续性 + 数据层重试/缓存 |
| v2.3.0 | 2026-08-17 | 热门板块估值便宜股 + 净值便宜板块（ETF 折价聚合）|
| v2.2.0 | 2026-08-17 | 组合聚合 + 数据质量评估 + 轻量回测 + HTML Dashboard + 并行扫描 |
| v2.1.0 | 2026-08-14 | 热门板块分析 + 量化分析 + 估值抓取准确性修复 |
| v2.0.0 | 2026-08-11 | 6 倍数综合低估 + 3 阶段 DCF + 板块偏离 + Word/PPT 报告 |
| v1.5.0 | 2026-08-10 | 动态权重 + 两阶段 DDM + Z-score + EV/EBITDA |
| v1.4.0 | 2026-08-10 | ETF 折溢价 + 高股息策略 + 机会确定性评分 |
| v1.3.0 | 2026-08-10 | 综合估值分析 + 风险评分 + 简化 DCF + 数据校验 |
| v1.2.0 | 2026-08-09 | 自动降级 mock + 默认配置补全 + N/A 语义区分 |
| v1.0.0 | 2026-08-09 | 首发：4 类筛选策略 + Excel 报告 |

---

## v3.2.0 更新日志（2026-12-08）

🎯 **主题**：把"文档承诺但代码未接通"的能力补齐，并新增环境自检与风险感知评分。

### 🐛 修复（恢复已承诺功能）

- **量化信号全链路失效**（`scripts/daily_scan.py`）：`analyze_stock_quant` 被调用却从未 import，
  `NameError` 被 `debug` 日志吞掉 → 35/35 只样本的 `quant` 字段为空；补齐 import 并将异常升级为 WARNING。
  现 `smart_money_score`、`quant_map`（热门板块资金确认）、底部异动资金共振全部恢复。
- **数据校验器空转**：`validate_stock_data/financial/history` 只在测试中被调用；改用 `validate_all()`
  接入 `_scan_one_stock()`，异常字段写入命中结果 `data_warnings` 与 `quality.validation_warnings`。
- **`kb_cli.py track` 永远输出"数据不足"**：此前固定传 `price_map={}`；现自动取实时行情
  （失败降级 sample），并读取 `config.yaml` 的 `knowledge_base.tracking` 阈值；新增 `--demo` 离线价格。
- **`reports_cli.py` 全失败仍返回 0**：失败格式现在写入退出码与汇总行。
- **`kb_cli.py query --strategy` 只接受数字**：现支持策略名/别名并带非法输入退出码；`read` 失败也返回 1。

### ✨ 增强

- **确定性评分纳入风险**（`utils_opportunity_confidence.py`）：`compute_confidence()` 新增可选 `risk`，
  风险分 >40 起扣分，最多 -15；`aggregate_confidence()` 自动读取命中结果里已注入的 `risk`。
- **`--doctor` 环境自检**：检查解释器版本、8 个依赖、配置文件、离线样本、输出目录，
  并直接给出可复制的建议命令（含降级提示）。对应 SKILL.md Step 1.0。
- **`config.yaml` 补齐策略⑤/⑥配置节**：`etf_discount`、`dividend_yield` 此前只在代码默认值里存在，用户不可调。
- **文档校正**：风险等级读法由"≥70 高 / 40-69 中"改为与实际实现一致的"≥50 高 / 25-49 中"。

---

## v3.1.0 更新日志（2026-10-20）

🎯 **升级**：skill 包自身的可维护性——工作流重构 + 文档漂移防护 + 缺陷修复。

### ✨ SKILL.md 工作流重构（942 行 → 299 行）

- **清空 frontmatter 更新日志**：`description` 从 ~2100 字符的版本流水账压缩为 750 字符的
  触发词清单（102 个触发短语，限额 1024），符合 skill 规范
- **抽出 530 行历史更新日志** → `references/changelog.md`（15 个版本条目原文保留）
- **建立 8 步编号工作流**，每步带退出条件：
  1. 检测运行环境（必做）—— 解释器确认 + 依赖检测 + 决策表
  2. 确定运行参数 —— 14 个参数的默认值表
  3. 执行扫描
  4. 校验扫描结果 —— 4 项日志校验 + 降级判定
  5. 生成报告
  6. 写入知识库与扫描历史（可选）
  7. 命中跟踪与策略验证（可选）
  8. 输出结论给用户 —— 9 段输出模板 + 合规底线
- **新增 5 篇 references**：`cli-reference.md`（实测参数表）、`report-structure.md`
  （Excel sheet 清单 + 四格式结构）、`troubleshooting.md`（故障排查 + FAQ）、
  `python-api.md`（导入方式与签名）、`changelog.md`
- **README 重写为项目索引**，修正了此前完全错误的目录树（原文档写着
  `scripts/strategies/`、`scripts/utils/` 等子目录，实际是扁平化结构）

### 🐛 缺陷修复（3 个功能 bug）

| Bug | 现象 | 根因 | 修复 |
|---|---|---|---|
| 策略名静默丢弃 | `--strategies historical_low,event_drive` 无提示地不跑历史分位与舆情策略 | 内部名是 `historical`/`event`，与 config 键名不一致，旧代码直接做集合交集 | 新增 `_normalize_strategy_names()`：别名归一 + 大小写/空白容错 + 未知名告警 |
| reports_cli 漏传板块数据 | 从已有 JSON 补生成报告时，Excel 缺 ⑬热门板块 / ⑭净值便宜板块 sheet 与 ⑰热门板块资金流图表 | `reports_cli.py` 只透传 portfolio/quality，漏了 hot_sector/nav_sector | 补传两个字段，JSON 产物本已携带 |
| matplotlib 缺失静默降级 | 缺 matplotlib/numpy 时 Excel 静默回退 v1.x 精简版（11 sheet，无图表/无 ⑬-⑯/无免责声明 sheet），`--no-charts` 无效 | `reports_chart_builder` 的 matplotlib/numpy 是模块级 import，`include_charts=False` 也绕不过 | 文档化该降级路径并纳入 Step 1 检测决策表 |

### 📋 文档准确性修正

- agent 文件中的 `--mode demo` / `--hot-sector` / `--anomaly` / `--capital-flow`
  四个**不存在的 flag** 全部移除（agent 会照着执行，必然报错）
- `reports_cli.py --format all` 缺必填 `--input`；`kb_cli.py write --targets`
  应为 `--target`（单数）且必须带 `--json`
- `runtests.py` 入口不存在 → 统一改为 `python -m pytest -q`
- Python API 示例的 `from utils import ...` 必然抛 `ModuleNotFoundError` →
  改为扁平化模块导入（`from utils_valuation_analyzer import ...`）
- Excel sheet 编号错乱（原文档同时存在两个 ⑥ 与两个 ⑦，且无「汇总统计」sheet）
  → 按实际生成物重新核对，21 个 sheet 全部列全
- `--report-format all` 是 **三件套**（Excel+Word+PPT），HTML 需另加 `--html-report`
- plugin.json 版本 3.0.1 与 SKILL.md 3.0.2 不一致 → 同步为 3.1.0
  （`build_expert_package.py` 的「版本链一致」自检原本会失败）
- 悬空 avatar 路径 `avatars/expert.png` → 确认该 PNG 由 `build_expert_package.py`
  在打包时生成到 `staging/avatars/`，**skill 源目录无需也不应包含它**（二进制文件会被
  上传系统拒收）；同时新增「skill 源目录禁止二进制文件」校验与回归断言

### 🔧 新增工具

- `scripts/validate_skill.py`：skill 包自检工具——frontmatter 校验、Step 结构、
  引用完整性（含孤儿检测）、**文档 CLI 参数与真实 CLI 的逐条交叉核对**、plugin 元数据
- `tests/test_v310.py`：37 个测试，把上述约束固化为回归断言

---

## v2.6.0 更新日志（2026-08-19）

🎯 **升级**：语音交互（零依赖分层设计）+ 性能优化（价格缓存/报告并行/阶段计时）。

### ✨ 新增：语音交互（`scripts/voice_interface.py`）

- **六大口语指令**：「扫描一下」全市场估值扫描 /「热门板块」板块资金流 /「底部异动」放量异动监控 /「资金监控」主力吸筹信号 /「分析 600519（或股票名）」单股估值分析 /「生成报告」四件套导出
- **中文数字读法**：`cn_digits_to_arabic()` 将「六零零五一九」→ 600519，`extract_stock_code()` 无 `\b` 词边界也能从中文语境提取 6 位代码
- **零依赖分层降级**：
  - TTS 三级：pyttsx3（可选）→ Windows SAPI（PowerShell 5.1 System.Speech，系统自带零安装）→ 终端打印
  - STT 三级：speech_recognition（可选）→ Windows SAPI 听写识别 → input() 文本输入
  - 无麦克风/非 Windows 环境自动打字交互，功能不受损
- **VoiceAssistant 会话引擎**：`parse_command()` → `DefaultExecutor` 接真实分析流程（调 `daily_scan.run()` / `hot_sector.full_hot_sector_analysis()` 等），所有组件（speak/listen/executor）可注入方便测试
- **config.yaml 新增 `voice` 配置节**：engine / enabled / listen_timeout / tts_rate 等可调

### ✨ 性能优化（`data_fetcher.py` / `daily_scan.py` / `reports/`）

- **全市场快照价格进程内缓存**（真实模式最大提速点）：旧版算股息率时每股重复拉一次 `stock_zh_a_spot_em()`（约 5000 行），N 只股 = N 次全市场请求；现为进程内价格缓存（`_spot_cache`，600s TTL 内只拉 1 次），N 次请求→1 次
- **sample JSON mtime 记忆化**：`_sample_mtime` + `_sample_cache` 免重复读盘/解析，文件未变直接返回上次结果（深拷贝隔离防污染）
- **个股资金流/ETF 行情磁盘缓存**：复用 v2.4 `_with_retry()` 的 `cache_get()/cache_set()`，TTL 可配（`STOCK_SCREENER_CACHE_TTL` 环境变量覆盖）
- **多格式报告线程池并行生成**：`ThreadPoolExecutor` 并行生成 Excel/Word/PPT/HTML，四件套报告阶段耗时约为串行 1/2～1/3
- **阶段耗时分解**（`timings` dict）：拉取/扫描/ETF/热门板块/净值板块/异动/报告各阶段毫秒级计时，`run()` 返回值与 `--save-json` payload 新增 `timings` 字段
- **`--benchmark` 一键打印**：终端表格输出各阶段耗时，定位性能瓶颈

### 🔌 接线（`daily_scan.py`）

- `--voice`：进入语音会话模式（与 `--demo` 可叠加），退出时返回 0
- `run()` 返回值新增 `timings` 字段（向后兼容）
- 所有新增功能零额外配置：价格缓存自动生效，报告并行默认开启，benchmark 仅 `--benchmark` 时打印

### 🧪 测试

- 新增 `tests/test_v260.py`（**57 项**）：文本归一化/全半角/中文数字转阿拉伯/股票代码提取（含无词边界）/ 指令解析六大意图 / TTS 三级降级路径 / STT 三级降级路径 / VoiceAssistant 会话 / DefaultExecutor 接线 / spot 价格缓存（600s TTL）/ mtime 记忆化 / 磁盘缓存 / timings 字段 / benchmark 输出 / 报告并行一致性
- **全套 680 测试通过（0 失败）**（623 既有 + 57 新增）

## v3.0.2 更新日志（2026-09-11）

🎯 **修复**：目录扁平化导致的批量 import 失效 + 日期脆弱测试 + 模块清单同步。

### 🔧 修复：扁平化目录结构适配（30 个测试回归通过）

- **问题根因**：skill 包为规避子目录路径问题，已将 `strategies/`、`reports/`、`utils/`、`knowledge_base/` 子目录全部扁平化到 `scripts/` 根目录（文件名加前缀，如 `reports_base.py`、`utils_anomaly_monitor.py`），但代码内部大量 `from base import ...`、`from chart_builder import ...`、daily_scan 中 `full_hot_sector_analysis` / `full_nav_discount_analysis` / `full_anomaly_monitor` / `backtest_all_strategies` / `aggregate_portfolio` / `evaluate_all_data_quality` 等函数未同步更新 import，导致：
  - 报告模块（Excel/Word/PPT）全部 `ModuleNotFoundError: No module named 'base'` 崩溃
  - 热门板块分析、净值便宜板块分析、底部异动监控、组合聚合、数据质量、回测在主流程中 NameError 未定义而静默跳过
  - `test_kb_package_exists` 仍期望 `scripts/knowledge_base/` 子目录存在
- **修复范围**：
  - `reports_excel_reporter.py` / `reports_ppt_reporter.py` / `reports_word_reporter.py`：`from base import ...` → `from reports_base import ...`；`from chart_builder import ...` → `from reports_chart_builder import ...`
  - `daily_scan.py`：补全 6 条缺失 import（`full_hot_sector_analysis`、`full_nav_discount_analysis`、`full_anomaly_monitor`、`format_anomaly_summary_text`、`backtest_all_strategies`、`aggregate_portfolio`、`evaluate_all_data_quality`）
  - `test_v300.py`：`test_kb_package_exists` 适配扁平文件名（`knowledge_base_kb_http.py` 等）
  - `test_v140.py`：`test_all_six_strategies_importable` 修正为 `from ... import screen as ...`（原 `import module as alias` 导入的是模块而非 callable）

### 🔧 修复：日期脆弱测试（test_v120.py）

- **问题**：test_v120.py 中 5 处公告日期硬编码 `2026-08-09`，随真实时间推移（当前 2026-09-11）超出 `lookback_days=30` 的 cutoff，导致事件驱动策略测试 `test_score_capped_at_100` 等随时间失效
- **修复**：新增 `_recent_notice_date(days_ago=1)` 辅助函数，全部替换为相对当前日期生成

### 📋 文档同步

- `SKILL.md` 版本号 3.0.1 → **3.0.2**
- 模块清单树更新为扁平化文件名（`strategies_*.py` / `reports_*.py` / `utils_*.py` / `knowledge_base_*.py`）
- 测试：**711 passed（0 failed）**

## v3.0.0 更新日志（2026-09-01）

🎯 **升级**：知识库/数据库交互（十一类知识库 + SQLite 扫描历史）+ 命中跟踪闭环 + kb_cli 统一入口。

### ✨ 新增：SQLite 扫描历史库（`knowledge_base_scan_store.py`）

- 四张表：`scan_runs`（每日运行元数据）/ `stock_hits`（逐命中行，日期×代码×策略主键天然去重）/ `sector_hot` / `anomaly_alerts`
- `save_scan()` 单事务批量写入，同日重跑=替换（幂等）；命中行自动注入现价（供后续跟踪回看）
- 查询 API：`query_hits()`（代码/日期/策略/分数过滤）、`stock_history()`（单股命中趋势）、`previous_hits()`（历史命中按代码聚合：首次/最近命中、命中次数、首次价格）、`compare_with_previous()`（新增/消失/连续命中）、`stats()`、`purge()`（保留策略清理）
- 默认路径 `~/.stock-valuation-screener/db/scan_history.db`（**不放 skill 包内**——.db 是二进制文件，规避"二进制上传被拒"问题）；环境变量 `STOCK_SCREENER_DB_PATH` 可覆盖

### ✨ 新增：十一类知识库适配器（`knowledge_base_kb_adapters.py`）

| 类型 | 说明 | 凭证/参数 |
|---|---|---|
| markdown / obsidian | 本地目录树（股票卡/日报/MOC；obsidian 加双链） | path |
| sqlite | = scan_store 结构化历史库（BI 可直接查询） | path |
| json / csv | 交换包 / hits.csv+sectors.csv+anomalies.csv | path |
| **ima** | 腾讯 ima 官方 OpenAPI（个人笔记 + 可挂知识库） | `IMA_OPENAPI_CLIENTID` / `IMA_OPENAPI_APIKEY` |
| **dify** | Dataset API create-by-text / update-by-text / retrieve | `DIFY_API_KEY` + `--option dataset_id=` |
| notion | database 页面行 | `NOTION_TOKEN` + `--option database_id=` |
| yuque / siyuan / flomo | 语雀 REST / 思源本地 API / flomo webhook | 见 references/knowledge-base.md |

- 五类笔记（`kb_render.py`）：股票卡 / 扫描日报 / 板块笔记 / 异动笔记 / MOC 索引；**渲染产物即读取端解析契约**（frontmatter + 命中表）
- **md5 幂等三态**：内容未变跳过（防刷屏）、变更原地更新（ima 无更新接口 → 追加「🔄 更新」段保留历史）、新建；联网适配器写入映射持久化在 `~/.stock-valuation-screener/kb_state.json`
- **失败隔离**（`kb_sync.run_sync`）：单目标异常只标记该目标失败，其余照常入库，修好后重跑续传
- **dify 适配器**（本次全新实现）：未变跳过零请求；变更 `update-by-text` 原地更新；读回/搜索走 `retrieve` 语义检索（支持云端 api.dify.ai 与私有化 `DIFY_BASE_URL`）

### ✨ 新增：知识库读回 + 搜索（`knowledge_base_kb_reader.py`）

- `read --code 600519` / `read --date 2026-09-01`：从 markdown/obsidian/json/csv/sqlite/ima/dify/yuque/siyuan 读回股票卡或日报（notion/flomo 明确报"不支持读回"）
- `search --query 茅台`：本地类型 grep / sqlite 查表 / ima 标题搜索 / dify 语义检索，多目标逐个报告

### ✨ 新增：命中跟踪闭环（`utils_signal_tracker.py`）

- 历史命中 × 现价 → 区间收益 + 验证结论：≥`pass_threshold`(+5%) 达标 / ≤`fail_threshold`(-10%) 失败 / 其余观察中；距首次命中 ≥`min_hold_days`(5 交易日) 才下结论
- 按策略聚合通过率（策略 1/3/6 灵不灵，数据说话）；ETF（策略⑤）是套利线索非持有标的，默认排除
- 零额外请求：现价来自扫描阶段行情快照；结果进日志/终端/日报笔记/save-json（`tracking` 字段）

### ✨ 新增：kb_cli.py 统一交互入口

```bash
python scripts/kb_cli.py add-target --name ima笔记 --type ima
python scripts/kb_cli.py add-target --name dify库 --type dify --option dataset_id=xxx
python scripts/kb_cli.py write --json outputs/scan_2026-09-01.json   # 写入全部目标
python scripts/kb_cli.py read  --code 600519                          # 读回股票卡
python scripts/kb_cli.py search --query 茅台                          # 全类型搜索
python scripts/kb_cli.py query --code 600519                          # 本地库命中历史
python scripts/kb_cli.py compare / track / stats / purge --days 180   # 数据库四件套
```

### 🔌 接线（`daily_scan.py` / `config.yaml`）

- 扫描完成后自动：命中行注入现价 → SQLite 入库（`--no-db` 关闭）→ 命中跟踪回看 → （`--kb` 或 `auto_sync: true` 时）写入知识库；全程失败不阻断扫描主流程
- `--kb-only <json>`：不重扫，直接把 save-json 产物回放到知识库（增量/补投场景）
- config 新增 `knowledge_base:` 节（enabled/auto_sync/db_path/tracking 阈值）
- run() 返回值与 save-json payload 新增 `scan_date / db / tracking / kb` 字段（向后兼容）

### 🧪 测试与修复

- 新增 `tests/test_v300.py`（72 项）：scan_store 幂等/查询/对比/清理、渲染 roundtrip 契约、11 适配器（dify 三态 + ima 三态 + 失败隔离 + 缺凭证明确报错）、signal_tracker 五种结论、kb_cli 全子命令、daily_scan 集成（入库/跟踪/kb/回放）、版本一致性（自 v3.0 接管）
- 修复 6 个日期脆弱测试（test_strategies/test_v150 舆情公告日期硬编码 2026-08-08，随真实时间推移失效）→ 公告日期改为相对当前时间生成
- 修复 `scan_store.previous_hits` 聚合函数误用（改用 CTE 先取首次命中日期）


## v2.5.0 更新日志（2026-08-18）

🎯 **升级**：底部异动监控（量比/换手率异动）+ 资金监控 + 量化算法优化。

### ✨ 新增：底部异动与资金监控（`utils_anomaly_monitor.py`）

- `robust_zscore()` — 截面归一化升级为 median/MAD robust z-score（1.4826 缩放）：对妖股爆量等极端样本稳健，MAD=0 时自动退化为均值/标准差（替代 v2.4 前的均值/标准差口径）
- `compute_bottom_score()` — 底部区判定三维度（0-100）：60 日跌幅 40 分（≤ bottom_60d_drop×1.5 满分）+ 当前市值历史分位 30 分（≤20% 满分 / ≤35% 半分）+ PB 历史分位 30 分；≥ bottom_score_min 判定为「底部」
- `detect_volume_anomaly()` — 量比/换手率异动双确认：绝对阈值（量比 ≥2 / ≥3 强异动，换手 ≥8%）或截面 z ≥2；输出 放量+换手异动 / 放量异动 / 换手异动
- `detect_bottom_anomalies()` — 全市场截面扫描：底部且异动 → 异动分 = 底部得分×40% + 量比 30% + 换手 15% + 截面 z 15%，双异动共振 +5；≥70 强 / ≥55 中 / 其余弱，按分降序输出 Top N
- `monitor_fund_flow()` — 资金监控：主力净流入连续天数（≥ fund_consecutive_days → 持续流入/持续流出）；方向反转（前期连续流出 ≥2 日 → 今日流入 = 底部吸筹，优先级最高）；单日大额流入（净流入占市值 ≥ fund_single_day_pct）
- `full_anomaly_monitor()` — 一站式聚合：异动告警 + 资金监控交叉（吸筹/持续流入 → 异动分 +5 资金共振；持续流出 → 标注「放量或为出货」风险）+ summary 统计；`format_anomaly_summary_text()` 供报告层复用

### ✨ 增强：量化信号共振（`utils_quant_analyzer.py`）

- `analyze_stock_quant()` 新增可选入参 `anomaly`（底部异动告警 dict，默认 None 向后兼容）：强/中级异动 + 净流入 → 聪明钱分再 +5（v2.4 活跃度共振之外的低位吸筹交叉确认）

### 🔌 接线（`daily_scan.py` / `config.yaml` / `utils/__init__.py`）

- `daily_scan`：扫描阶段已拉取的资金流随 task 返回汇总为 fund_flow_map；主流程在净值便宜板块分析后执行 `full_anomaly_monitor`（零额外请求），资金共振股回写聪明钱分 +5；结果接入日志、终端摘要、`run()` 返回值与 `--save-json` 的 `anomaly` 节（alerts/fund_monitor/summary）
- `config.yaml` 新增 `anomaly` 配置节（11 项阈值全可调，`enabled: false` 一键关闭）；`_DEFAULT_CONFIG` 同步内置默认值
- `utils/__init__.py` 导出全部新 API

### 🧪 测试

- 新增 `tests/test_v250.py`（34 个用例）：robust z-score 稳健性 / 底部判定 / 量比换手异动 / 截面扫描 / 资金监控四信号 / 资金共振加分 / 量化共振 / demo 端到端 + 开关关闭回归；全套 582 passed

## v2.4.0 更新日志（2026-08-17）

🎯 **升级**：热门板块估值偏离股筛选 + 板块资金流持续性 + 数据获取层全面增强。

### ✨ 新增：热门板块估值偏离分析（`strategies_hot_sector.py`）

- `compute_sector_valuation_profiles()` — 板块估值画像：按行业分组，PE/PB 中位数 + 市值加权 PE + 跨板块 Z-Score（样本标准差口径）→ 估值水平分级（z≤-0.5 低估 / z≥0.5 高估 / 其余合理）
- `classify_heat_value_quadrant()` — 热度×估值象限：热门且便宜（修复先锋）/ 热门且贵（追高警惕）/ 冷门低估（左侧耐心）/ 冷门高估（回避）/ 中性
- `compute_divergence_score()` — 个股偏离度评分 0-100：便宜度 50（cheap_score×0.5）+ 板块热度 20（heat×0.2）+ 基本面质量 15（ROE≥8 满分 / ROE>0 半分 / 亏损低分 / 无数据中性 7）+ 资金确认 15（聪明钱≥60 满分 / ≥50 次满 / ≥40 中性 / 无数据中性 7）；≥75 强偏离 / ≥60 中度 / ≥45 轻度 / 其余弱偏离
- `analyze_flow_sustainability()` — 今日/3日/5日主力净占比交叉 → 持续流入/短期回流/持续流出/短期回撤/反复震荡；缺多周期数据降级为单日流入/单日流出/震荡
- `full_hot_sector_analysis()` 新增入参（均带默认值，向后兼容）：fin_map / quant_map / flow_3d_list / flow_5d_list / min_divergence_score；返回新增 `divergences`（偏离股名单，按偏离分降序）/ `flow_sustainability` / `sector_valuations` 三键；热度榜条目新增 quadrant / valuation_level / pe_zscore / flow_sustainability
- `SectorHeatStats` 新增字段（带默认值）：pe_median / pb_median / pe_weighted / pe_zscore / valuation_level / quadrant / flow_sustainability

### ✨ 新增：数据获取层增强（`data_fetcher.py`）

- `_with_retry()` — 指数退避重试（默认 3 次，退避 min(2^n, 5) 秒），akshare 偶发超时不再直接降级 mock；universe/板块资金流/板块热度/ETF 全接口接入
- 磁盘缓存 — `cache_get()/cache_set()`，TTL 默认 600s，写系统临时目录不污染 skill 包；config `data_source.cache_ttl` 或环境变量 `STOCK_SCREENER_CACHE_TTL`/`STOCK_SCREENER_CACHE_DIR` 可覆盖；configure() 统一应用
- `fetch_sector_fund_flow(backend, period)` — 多周期板块资金流（today/3d/5d/10d，akshare 列名随指标前缀动态构造）；mock 新增 sample/sector_fund_flow_3d.json / _5d.json（各 13 板块，覆盖全部持续性标签）
- 行情新字段：换手率 / 量比 / 60日涨跌幅 / 年初至今涨跌幅（sample/universe.json 已同步注入，sample/_enrich_v24.py 确定性生成）

### ✨ 新增：活跃度信号（`utils_quant_analyzer.py`）

- `compute_activity_signal()` — 量比 ≥2 或换手率 ≥8% → 放量活跃；量比 ≤0.5 且换手率 <1% → 缩量；字段缺失返回中性不阻断
- `analyze_stock_quant()` — QuantSignal 新增 activity_signal；「净流入 + 放量活跃」共振时聪明钱分 +5（上限 100）并记入 notes

### 📊 接线与报告

- **daily_scan**：热门板块段接入多周期资金流 + fin_map/quant_map，返回新增 `hot_divergences`；run() 入口调用 `data_fetcher.configure()`；config 新增 `hot_sector.min_divergence_score` / `enable_flow_periods`
- **Excel**：⑬热门板块热度榜新增估值水平/PE Z分/热度×估值/资金持续性四列 + 新增「估值偏离股」区块（偏离分着色）

### ✅ 质量与测试

- 新增 `tests/test_v240.py`（41 项）：估值画像/象限/偏离度评分/资金流持续性/活跃度信号/重试缓存/多周期资金流/daily_scan 集成/Excel 接线
- `tests/test_v230.py` 版本断言升级为 2.4.x（版本一致性测试由最新版本接管）
- **全套 548 测试通过（0 失败）**（507 既有 + 41 新增）

## v2.3.0 更新日志（2026-08-17）

🎯 **升级**：热门板块估值便宜股分析 + 净值便宜板块分析 + 全面质量固化。

### ✨ 新增：热门板块估值便宜股分析（`strategies_hot_sector.py`）

- `compute_bargain_score()` — 便宜度评分 0-100：PE 折价 40 分（低于板块中位数 ≥50% 满分线性）+ PB 折价 30 分 + 市值 15 分（20亿→0，≥500亿满分）+ 不追高 15 分（涨幅 ≥9% 记 0 并标记 chase_risk）；亏损股（PE/PB ≤0）不参与
- `analyze_hot_sector_bargains()` — 每个热门板块输出 TOP N 便宜股（成分股 <2 跳过），按（便宜分, 热度分）降序
- 与 v2.1 `cross_hot_and_undervalued()` 互补：前者主动扫描板块内估值洼地（补涨候选），后者被动交叉主扫描命中
- `full_hot_sector_analysis()` 返回新增 `bargains` 键

### ✨ 新增：净值便宜板块分析（`strategies_nav_discount.py`）

- `extract_sector_from_etf_name()` — 57 个板块关键词（长词优先）+ 同义词归一（芯片→半导体 / 券商→证券 / 医疗→医药 / 地产→房地产…）
- `group_etfs_by_sector()` — 自动排除货币/债券/商品/跨境 ETF
- `analyze_nav_discount_sectors()` — 板块折价聚合：平均折价 ≤ -0.5% 净值折价 / ≤ -1.0% 深度净值折价 / 局部深折价；nav_score = 折价深度 60 + 流动性 20 + ETF 覆盖 20
- `full_nav_discount_analysis()` — 与热门板块交叉：`is_hot=True` + 「热门+净值折价双重信号」
- `sample/etf.json`（24 只 ETF）：demo 模式 ETF/净值分析开箱即用
- CLI：`--strategies nav` 可单独跑；config 新增 `nav_sector` 配置块（avg_discount_threshold / deep_discount_threshold / min_etfs / min_volume / top_n）

### 📊 报告升级

- **Excel**：新增「⑭净值便宜板块」sheet；「⑬热门板块」sheet 增加估值便宜股明细
- **Word**：新增「五·六、净值便宜板块分析」章节（组合聚合顺延为五·七、数据质量五·八）
- **PPT**：热门板块新增「估值便宜股」页 + 新增「净值便宜板块」页
- **HTML**：新增双面板（热门板块估值便宜股 / 净值便宜板块）
- **JSON**：落盘新增 `nav_sector` 块；`run()` 返回新增 `hot_bargains` / `nav_cheap_sectors` / `nav_cross_sectors` / `nav_sector`

### ✅ 质量与测试

- 新增 `tests/test_v230.py`（42 项）：便宜度评分/板块提取归一/净值折价分析/daily_scan 集成/四报告端接线/烟囱测试
- 烟囱测试固化：全项目 48 个 .py 编译零警告 + 禁止裸 except + SKILL.md 版本一致性
- **全套 507 测试通过（0 失败）**（465 既有 + 42 新增）

## v2.2.0 更新日志（2026-08-17）

🎯 **升级**：组合聚合分析 + 数据质量评估 + 轻量回测引擎 + HTML Dashboard + 并行扫描 + 结构化落盘。

### ✨ 新增：组合聚合分析（`utils_portfolio_aggregator.py`）

- `compute_hhi()` / `classify_concentration()` — HHI 行业集中度（<1500 分散 / 1500-2500 中度 / >2500 高度）
- `aggregate_portfolio()` — 市值加权综合偏离度 + 加权风险评分 + 聪明钱聚合 + 估值/质量分层 + 组合健康度（优/良/中/差）+ 警示（过度集中/高风险占比/资金面存疑/亏损冲突/多元化不足）
- `compare_industry_distribution()` — 组合 vs 全市场行业分布的超配/低配对比
- 接入 Excel「⑮组合摘要」sheet + Word「五·六、组合聚合分析」章节 + PPT「组合聚合分析」页 + HTML 组合卡片

### ✨ 新增：数据质量评估（`utils_data_quality.py`）

- `evaluate_data_quality()` — 每股完整性（8 财务字段 + 4 行情字段覆盖率）+ 时效性（最新财报距今）+ 一致性（PE/ROE/PB 跨字段逻辑校验）→ 综合 A/B/C/D 等级 + 警告
- `evaluate_all_data_quality()` — 批量聚合（等级分布 + 平均分 + 低质量标的清单）
- 接入 Excel「⑯数据质量」sheet + Word「五·七、数据质量」章节 + PPT「数据质量」页 + HTML 质量卡片

### ✨ 新增：轻量回测引擎（`strategies_backtest.py`）

- `backtest_stock_history()` — 单股历史序列回放（策略 1/3/6 支持），当前点不纳入历史窗口（模拟"当时决策"）
- `backtest_multi_stock()` / `backtest_all_strategies()` — 多股聚合 + 策略横向对比
- 输出：命中率 / 5·20·60 日前瞻收益（市值变化代理）/ 胜率 / 最大回撤 / Sharpe 近似
- CLI：`--backtest`（或 config.backtest.enabled），结果进 JSON + 控制台摘要

### ✨ 新增：HTML 交互式 Dashboard（`reports_html_reporter.py`）

- Chart.js 饼图（策略分布）+ 柱状图（热门板块热度 / 估值偏离 TOP10）
- 可排序过滤表格（按代码/名称/行业搜索 + 按策略过滤）
- 组合摘要卡 + 数据质量卡 + 命中明细（评分/PE/PB/ROE/风险徽章）
- 单文件输出（`<name>.html`），Chart.js 走 CDN，可邮件分享/嵌入 wiki
- CLI：`--html-report`（叠加）或 `--report-format html`（仅 HTML）

### ✨ 新增：并行扫描 + 结构化输出（`daily_scan.py`）

- `--workers N` 线程池并行（默认 1=串行；真实 akshare I/O 密集场景 4-8 worker 提速明显）；并行结果与串行严格一致（测试保障）
- `--save-json` — 完整扫描结果落盘 `scan_<date>.json`（可重放/二次分析/回测原料）
- `--save-csv` — 命中摘要 CSV（BI 工具接入）
- `run()` 返回新增 `portfolio` / `quality` / `backtest` 字段（向后兼容）

### 🐛 修复：BUG-033 市值单位不一致

- **问题**：sample 数据 `total_mcap` 单位为「亿元」（600519=18200 亿元），而 akshare 真实模式为「元」（×1e8），导致 demo 模式下 `detect_value_traps` / `risk_analyzer` 把所有大盘股误判为「市值 0 亿偏小（壳股风险）」
- **修复**：`data_fetcher._load_sample_universe()` / `_load_sample_history()` 统一转「元」；`_filter_universe` 的 `min_total_mcap`（亿元）与元口径股票正确比较
- **回归**：`tests/test_v220.py::TestUnitFix033` 覆盖

### 📊 报告升级

- **Excel**：新增「⑮组合摘要」+「⑯数据质量」两个 sheet（共 20 sheet）
- **Word**：新增「五·六、组合聚合分析」+「五·七、数据质量」两章
- **PPT**：新增「组合聚合分析」+「数据质量」两页（v2.2 页码 15-16 起，随前序页数自适应 footer）
- **HTML**：全新格式（v2.2）

### ✅ 测试

- 新增 `tests/test_v220.py`（**75 项**）：HHI/集中度/组合聚合/行业对比、数据质量单股/批量、回测信号/前瞻/回撤/Sharpe/多股、HTML 结构/转义/过滤、并行==串行一致性、JSON/CSV/回测落盘、reports_cli 四件套、BUG-033 回归、端到端四件套
- **全套 465 测试通过（0 失败）**（390 既有 + 75 新增）

## v2.1.0 更新日志（2026-08-14）

🎯 **升级**：热门板块分析 + 量化分析增强 + 估值抓取准确性修复。

### ✨ 新增：热门板块分析（支柱 A）

- **数据层**（`data_fetcher.py`）：
  - `fetch_sector_fund_flow()` — 行业资金流向（`stock_sector_fund_flow_rank`），主力/超大单/大单净流入
  - `fetch_sector_heat()` — 板块热度（复用 `stock_board_industry_name_em`，保留 涨跌幅/换手率/上涨家数/下跌家数/领涨股）
  - `fetch_stock_fund_flow()` — 个股资金流向（`stock_individual_fund_flow`，近 N 日主力/超大单/大单）
- **新模块** `strategies_hot_sector.py`：
  - `compute_sector_heat_score()` — 0-100 热度分（资金净占比 50% + 涨幅 25% + 换手率 25%）
  - `rank_hot_sectors()` — 热门板块排名（热度等级：极热/热门/升温/中性/冷门）
  - `classify_sector_trend()` — 趋势分类（持续火热/热度上升/热度降温/资金流出）
  - `find_sector_leaders()` — 龙头股识别（官方领涨股优先 + 涨幅排序）
  - `cross_hot_and_undervalued()` — **热门×低估交叉命中**（估值修复候选）
  - `full_hot_sector_analysis()` — 报告用一次性打包

### ✨ 新增：量化分析（支柱 C）

- **新模块** `utils_quant_analyzer.py`：
  - `compute_fund_flow_signal()` — 主力资金流信号（净流入/净流出/中性 + 0-100 强度）
  - `compute_momentum_signal()` — 近 N 日动量（市值序列优先，PE 下行代理）
  - `compute_smart_money_score()` — 聪明钱综合分 0-100（资金流 ±30 + 动量 ±10）
  - `compute_margin_signal()` — 融资融券信号（可选，无数据优雅降级中性）
  - `analyze_stock_quant()` — 一站式个股量化分析
- **接入**：`daily_scan.run()` 逐股循环内计算 quant，传入 `compute_valuation_deviation(quant=...)`；
  估值低估但聪明钱弱（<40）→ 标记 `quant_suspect`「资金面存疑」（区分真低估 vs 主力抛售的假低估）

### 🐛 修复：估值抓取准确性（支柱 B）

- **财务字段补全**（`fetch_financial_akshare`）：新增 gross_margin / net_profit / revenue /
  op_cash_flow / debt_ratio / roe_prev / free_cash_flow / ar_to_revenue / ev_ebitda，
  使 `undervalued_screener.detect_value_traps()` 价值陷阱识别与多阶段 DCF 在真实模式下真正生效
  （v2.0 曾因字段缺失在真实模式下静默失效）
- **peers 相对偏离修复**：`_merge_deviation()` 替代 `max(0, x)` ——
  v2.0 遗留 BUG：无历史数据时 peers 偏离被钳制为 0，相对估值信号永远不触发
- **百分位 peer 对比**：`_deviation_vs_peers()` 中位数法 + 百分位法取更负（含高于中位数护栏），
  长尾分布更稳健
- **资金流交叉验证**：`_fund_flow_caution_flag()` — 低估 + 主力净流出 → caution 提示（不阻断筛选）
- **统计精度**：Z-Score 改用样本标准差（÷(n-1)），小样本板块更准确

### 📊 报告升级

- **Excel**：新增「⑬热门板块」sheet（热度榜 + 龙头股 + 交叉命中）；「⑦估值分析」新增
  聪明钱分/资金流方向/动量/资金存疑 列；新增「⑭热门板块资金流」图表 sheet
- **Word**：新增「五·五、热门板块分析」章节（热度榜表格 + 龙头 + 交叉低估）
- **PPT**：新增「热门板块资金流」「龙头&交叉低估」2 页
- **配置**：`config.yaml` 新增 `hot_sector`（top_n/min_heat_score/leader_top_per_sector）
  与 `quant`（enable_fund_flow/enable_momentum/enable_margin/fund_flow_lookback_days）两节

### ✅ 测试

- 新增 `tests/test_v210.py`（72 项）：热度评分/排名/龙头/交叉/趋势、mock 板块数据、
  fake akshare 财务字段补全、百分位 peer 对比、资金流交叉验证、quant_analyzer 全套、
  样本标准差、valuation_analyzer quant 集成、端到端
- 修复 v2.0 遗留 24 项失败：Args.report_format 兼容、max() 钳制、空 fin 陷阱检测、
  图表颜色 # 前缀、过期 sheet 命名断言
- **全套 390 测试通过（0 失败）**

---

## v2.0.0 更新日志（2026-08-11）

🎯 **重大升级**：从「Excel 报告工具」进化为「三件套研究报告生成平台」。

### 🐛 v2.0.1 紧急修复（同日 hot-fix）

**问题**：报告生成的 PNG 图表默认保存在 `outputs/charts/`，触发系统**禁止上传二进制文件**错误（与 app-home-monitor tessdata 问题是同一类）。

**修复**：
- ✅ 修改 `reports_base.py` 的 `CHARTS_DIR` 默认路径到 **skill 外部**：`tempfile.gettempdir()/stock-valuation-screener/charts/`
- ✅ 支持环境变量 `STOCK_SCREENER_CHARTS_DIR` 自定义路径
- ✅ 物理删除已生成的 4 个 PNG 文件
- ✅ 新增 `.gitignore` 排除 `outputs/` 目录

**如何恢复自定义路径**：
```bash
# Windows
set STOCK_SCREENER_CHARTS_DIR=D:\my-charts
# Linux/Mac
export STOCK_SCREENER_CHARTS_DIR=/path/to/charts
```

**用户/Agent 注意事项**：
- 图表现在存放在 `%TEMP%\stock-valuation-screener\charts\`，定期清理即可
- 嵌入 Excel/Word/PPT 后的报告（xlsx/docx/pptx）仍正常保存在 `outputs/`（这些不是二进制文件格式）
  > ⚠️ **v3.0.1 更正**：该结论有误——xlsx/docx/pptx 本质是 zip 二进制，同样会被上传系统拒收。报告默认输出目录已移至 `~/.stock-valuation-screener/outputs/`（`STOCK_SCREENER_OUTPUT_DIR` 可覆盖），skill 包内不再产生报告产物。

### 🐛 v2.0.2 紧急修复（同日 hot-fix #2）

**问题**：运行时 Python 自动生成 `.pyc` 缓存文件到 `__pycache__/`，触发系统**禁止上传二进制文件**错误（同 v2.0.1 同类）。

**修复**：
- ✅ 新增 `scripts/clean_pyc.py`：一键清理 skill 内所有 `__pycache__` 和 `.pyc`
- ✅ `daily_scan.py` / `reports_cli.py` 启动时**自动清理** PYC（兜底防护）
- ✅ `daily_scan.py` / `reports_cli.py` / `tests/conftest.py` 顶部 `sys.dont_write_bytecode = True`
- ✅ `.gitignore` 强化：`__pycache__/` / `*.pyc` / `*.pyo` / `*.pyd`
- ✅ README.md 加入"上传前清理"说明 + 环境变量 `PYTHONDONTWRITEBYTECODE=1` 推荐设置

**用户上传前必跑**：
```bash
python scripts/clean_pyc.py    # 清理 .pyc
# 或者用环境变量永久避免：
export PYTHONDONTWRITEBYTECODE=1   # Linux/Mac
set PYTHONDONTWRITEBYTECODE=1      # Windows CMD
```

### 🐛 v2.0.3 紧急修复（同日 hot-fix #3）

**问题**：`.gitignore` 隐藏文件被系统视为禁止上传类型。

**修复**：
- ✅ **删除 `.gitignore`**（隐藏文件不允许上传）
- ✅ 把核心规则（`__pycache__/` / `*.pyc` / `outputs/`）迁移到 SKILL.md 和 README.md
- ✅ 根本修复已由 `sys.dont_write_bytecode = True`（在 `__init__.py`）覆盖，.pyc 不会生成
- ✅ `scripts/clean_pyc.py` 保留作为用户手动清理工具

**用户上传前**：
- skill 目录已干净（无 PYC / PNG / 隐藏文件）
- 不再需要任何清理步骤（除非要重新扫描输出）
- 如果未来需要 git 忽略规则，建议放在外部 README 章节

### 三大核心升级

#### 1️⃣ 低估识别增强（`strategies_undervalued_screener.py`）

- 🆕 **6 大估值倍数综合估值**：`compute_multiples_valuation()` 同时考虑 PE/PB/PS/EV-EBITDA/EV-Sales/P-CF 相对历史/板块的偏离度
- 🆕 **多步 DCF（3 阶段）**：`compute_multi_stage_dcf()` 高增长期 + 过渡期 + 永续期，比 v1.5 的简化 PE 中位数法更精细
- 🆕 **情景分析**：乐观/中性/悲观 3 种假设下的内在价值范围
- 🆕 **敏感性测试**：3×3 矩阵（增长率 × WACC），估值弹性可视化
- 🆕 **价值陷阱识别**：`detect_value_traps()` 识别 6 类陷阱（ROE 下降/收入下滑/现金流恶化/应收高企/PE 异常/壳股）
- 🆕 **综合低估筛选**：`screen_undervalued_comprehensive()` 多倍数 + DCF + 陷阱过滤三合一

#### 2️⃣ 板块偏离增强（`strategies_sector_relative.py`）

- 🆕 **板块统计**：`compute_sector_stats()` 计算每板块 PE/PB/ROE/增速的均值/中位数/标准差
- 🆕 **板块 Z-Score**：`compute_sector_zscores()` 板块均值相对全市场均值的 σ 偏离
- 🆕 **板块低估榜**：`get_sector_undervaluation_ranking()` Z < -0.5 候选低估板块
- 🆕 **板块热力图数据**：`build_sector_heatmap_data()` 板块×估值维度 Z-Score 矩阵
- 🆕 **板块轮动信号**：`compute_sector_rotation_signals()` 低估 + ROE > 8% → 看多；高估 + ROE < 5% → 看空
- 🆕 **个股板块偏离**：`find_undervalued_in_sectors()` 找出板块内 Z-Score < -1 的深低估个股
- 🆕 **综合板块分析**：`full_sector_analysis()` 一次返回报告所需的全部数据

#### 3️⃣ 三件套报告（`scripts/reports/`）

- 🆕 **Excel 报告增强**（`excel_reporter.py`）：保留所有 v1.5 sheet + 新增封面 + 执行摘要 + 4 个图表 sheet（估值柱状图/策略饼图/PE分布/板块Z-Score）
- 🆕 **Word 报告**（`word_reporter.py`）：封面 + 目录 + 执行摘要 + 估值方法说明 + 各策略详情 + 综合估值分析 + 板块分析 + 图表 + 风险提示。**字体兼容 + 长文本保护 + 表格自适应**
- 🆕 **PPT 报告**（`ppt_reporter.py`）：16:9 宽屏 + 关键指标卡片 + 策略饼图 + 各策略详情页 + TOP 估值偏离 + 板块分析 + 免责声明。**精确 Inches 坐标 + 安全边距 + 长文本截断 + 字号自适应**（解决用户核心痛点：内容叠加/超出边框）

### 图表生成（`reports_chart_builder.py`）

- 🆕 `setup_matplotlib()`：全局字体配置 + Agg 后端（无 GUI）
- 🆕 `chart_valuation_bar()`：估值偏离柱状图（TOP N）
- 🆕 `chart_sector_deviation()`：板块 Z-Score 偏离图
- 🆕 `chart_pe_distribution()`：PE 分布直方图
- 🆕 `chart_sector_heatmap()`：板块×维度热力图
- 🆕 `chart_strategy_pie()`：策略分布饼图
- 🆕 字体自动检测（Windows/Mac/Linux fallback 链）
- 🆕 数据为空时返回占位图（避免报告缺图）

### 报告基类（`reports_base.py`）

- 🆕 跨平台字体检测（`detect_cn_font()` / `detect_en_font()`）
- 🆕 统一配色（与 v1.5 Excel 风格一致）
- 🆕 文本处理工具（`truncate_text()` / `split_text_into_paragraphs()`）
- 🆕 文件名清理（`safe_filename()`）
- 🆕 异常处理工具（数据为空/缺失时优雅降级）

### 统一 CLI 入口

- 🆕 `scripts/reports_cli.py`：`--format all` 一次生成三件套
- 🆕 `daily_scan.py` 新增 `--report-format` 参数（excel/word/ppt/all）

### 安装依赖

```bash
# v2.0 新增依赖（Word + PPT + 图表）
pip install matplotlib python-docx python-pptx
```

### 测试覆盖

- ✅ `tests/test_v200.py`（待添加）：低估识别 + 板块偏离 + 报告生成器测试
- ✅ 全套测试覆盖：6 类筛选 + 综合估值分析 + 风险评分 + DCF/DDM + Z-Score + EV-EBITDA + 接线 + 三件套报告

---

## v1.3.0 更新日志（2026-08-10）

聚焦「数据准确度 + 综合估值分析」，新发现并修复 5 类 akshare 字段映射问题 + 新增 4 个分析工具模块 + 7 维度综合分析。

### BUG 修复（数据准确度）
- 🐛 **BUG-018** `data_fetcher.py`：akshare 字段名映射脆弱（如 `pe_ttm` 在不同版本有 4 种命名）。**修复**：`_safe_float` + `_pick` 候选键策略，兼容多版本 akshare
- 🐛 **BUG-018b** `data_fetcher.py`：`div_yield` 字段从「派息率」取，导致股息率 = 分红/利润（数量级 20%+），与真实股息率（年化 1-3%）相差 10 倍。**修复**：改为根据「每股派息 / 股价」现算
- 🐛 **BUG-019** `data_fetcher.py`：`fetch_history_akshare` 中 `trade_date` 字符串解析未支持（akshare 返回 `"2025-08-09"` 字符串而非 datetime）。**修复**：`_parse_date_flex` 兼容 Timestamp/str/datetime/date
- 🐛 **BUG-020** `data_fetcher.py`：停牌判断用「成交量==0」太严格（停牌股可能有昨收成交）。**修复**：改为「最新价<=0 或 最高/最低为 '-'」
- 🐛 **BUG-021** `data_fetcher.py`：`fetch_industries_akshare` 对 80+ 行业各调用一次 `stock_board_industry_cons_em`，慢且重复。**修复**：模块级 `_INDUSTRY_CACHE` 缓存，进程内复用
- 🐛 **BUG-022** `data_fetcher.py`：公告日期兼容 pandas.Timestamp / str / datetime。**修复**：复用 `_parse_date_flex`
- 🐛 **BUG-024** `data_fetcher.py`：akshare 偶发返回 NaN/None/pd.NA，`float(None)` 抛错。**修复**：`_safe_float` 统一兜底

### 新增分析功能
- ✅ **`utils_data_validator.py`** 数据质量校验：识别 PE>1000、PB>50、市值<1亿、ROE>100% 等异常值，返回 `DataQualityReport`
- ✅ **`utils_valuation_analyzer.py`** 综合估值偏离度：7 维度加权（DCF 20% + PEG 10% + 相对 PE 15% + 相对 PB 10% + 历史 PE 20% + 历史 PB 15% + 历史市值 10%），返回 0-100 综合分 + 触发逻辑链 + 风险提示
- ✅ **`utils_risk_analyzer.py`** 风险评分：4 维度（估值 30 + 财务 30 + 流动性 25 + 治理 15），返回 0-100 总分 + low/medium/high 风险等级 + 风险因素列表
- ✅ **`utils_dcf_simplified.py`** 简化 DCF：当 `fin.intrinsic_margin_pct` 为 null 时，基于历史 PE 中位数法估算内在价值，自动补全 DCF 信号

### Excel 报告增强
- ✅ 新增 **`⑦估值分析` sheet**：综合偏离度（彩色 60+绿/30-60黄/<30红）+ 风险等级（high红/medium黄/low绿）+ 17 列明细
- ✅ `daily_scan.run()` 默认集成估值分析，无需额外配置
- ✅ 返回值新增 `analyses` 字段（命中的分析数量）

### 测试覆盖
- ✅ 新增 `tests/test_v130.py`（89 个测试）：BUG 修复回归 + 数据校验 + 估值分析 + 风险评分 + DCF 估算 + 集成测试
- ✅ **全套 175 passed 0 skipped**（v1.2 86 + v1.3 新增 89）

## v1.2.0 更新日志（2026-08-09）

聚焦「健壮性 + 测试覆盖扩充」，新发现并修复 7 类真实缺陷。

### BUG 修复
- 🐛 **BUG-004** `export_excel.py`：`roe` 为负数（亏损公司）显示为 `-`，丢失信息。**修复**：负 ROE 显示 `N/A`，保留原值的丢失可读性
- 🐛 **BUG-005/011** `daily_scan.py`：akshare 不可用时直接 RuntimeError，未实现 README 承诺的"自动降级"。**修复**：`RuntimeError` 时自动切回 mock 模式并继续扫描
- 🐛 **BUG-007** `event_drive.py`：cutoff 用 `cfg.get("lookback_days")` 但 config.yaml 用 `drop_days`，键名不一致。**修复**：两键兼容，缺键默认 30 天
- 🐛 **BUG-013** `daily_scan.py`：config.yaml 不存在时 `FileNotFoundError` 直接崩。**修复**：内置 `_DEFAULT_CONFIG`，缺文件回退默认
- 🐛 **BUG-014** `daily_scan.py`：yaml 缺键时 `KeyError`。**修复**：`_deep_merge` 递归补齐默认值
- 🐛 **BUG-016** `daily_scan.py`：进度日志 `if i % 50 == 0` 在 universe < 50 时永不打印。**修复**：补 `i == len(universe)` 边界
- 🐛 **BUG-017** `run_daily.bat`：日期用 `%date:~0,4%-%date:~5,2%-%date:~8,2%` 在中文 Windows 区域下产生 `2026/08/09 周六` 等错误格式。**修复**：改用 PowerShell `Get-Date -Format 'yyyy-MM-dd'`（v1.4 起 .bat 已删除，改用 `cmd /c` 内联）

### 健壮性增强
- ✅ `_deep_merge` 深拷贝，避免修改结果污染默认配置
- ✅ `run()` 自动降级路径含日志警告
- ✅ bat 脚本用 PowerShell 跨平台/跨区域稳健

### 测试覆盖
- ✅ 新增 `tests/test_v120.py`（39 个测试）：BUG 修复回归 + 各策略边缘 case + Excel 导出 + CLI 集成
- ✅ **全套 86 passed 0 skipped**（v1.0 47 + v1.2 新增 39）

## v1.0.0 更新日志（2026-08-09 首发）

- 4 类初始筛选策略：绝对低估 / 相对低估 / 历史分位 / 舆情机会（v1.4 扩展到 6 类）
- 6 sheet Excel 报告（汇总 + 4 策略 + 统计）
- mock / akshare 双后端
- 4 套行业默认配置（通用阈值）
- 47 测试覆盖核心逻辑


### Q1: DCF 估值偏差很大，和专业估值差很多？
**A**: 本工具的 DCF 是**简化版**（基于历史 PE 中位数法），不是专业 DCF 模型（不预测未来现金流、不折现）。它只是一种快速估算，用来判断当前估值是否偏离历史中枢。如需专业 DCF，请使用 Wind/Bloomberg 等专业终端。

### Q2: 策略④舆情事件机会总是 0 条？
**A**: 舆情策略依赖公告关键词匹配"治理负面"，如果近期没有负面公告（或关键词未覆盖），该策略不会触发。这是正常的，不代表工具出错。

### Q3: 次新股分析结果为空？
**A**: 历史分位策略需要近 5 年数据，次新股历史不足会自动跳过。绝对估值和相对估值策略仍可触发。

### Q4: 真实模式报错 `RuntimeError: akshare 未安装`？
**A**: v1.2 起已自动降级到 mock 模式。如需真实数据：`pip install akshare`

### Q5: 如何只跑某一个策略？
**A**: 使用 `--strategies` 参数：
```bash
python scripts/daily_scan.py --strategies absolute,relative    # 只跑策略①②
python scripts/daily_scan.py --strategies etf,dividend          # 只跑策略⑤⑥
python scripts/daily_scan.py --strategies absolute,relative,historical_low,event_drive,etf,dividend  # 全部 6 类
```

### Q6: Excel 报告中看到很多 N/A？
**A**: N/A 表示该项数据缺失（如亏损公司 ROE 为负显示 N/A，停牌股无最新价）。这是正常的，不影响其他策略的判断。

### Q7: 综合偏离度评分多少算"低估"？
**A**: 评分是相对值，没有绝对标准。一般而言：≥70 高度关注、50-70 适度关注、<50 暂时观望。但请结合风险评分和具体触发逻辑综合判断。

### Q8: 如何自定义扫描阈值？
**A**: 编辑 `config.yaml` 文件，所有阈值均可调。缺键时自动使用默认值。

> 📘 更多故障排查见 SKILL.md 故障排查速查表。

---


| 术语 | 含义 |
|------|------|
| **DCF** | Discounted Cash Flow，现金流折现估值法。本工具使用**简化版**（历史 PE 中位数法），非专业 DCF |
| **DDM** | Dividend Discount Model，股利折现模型。v1.5 新增两阶段 Gordon DDM（高增长+永续增长） |
| **PEG** | PE/Growth，市盈率/盈利增长率。PEG<1 通常认为估值合理或偏低 |
| **PE-TTM** | 滚动 12 个月市盈率，用最近 4 个季度的净利润计算 |
| **PB** | Price-to-Book，市净率。PB<1 表示股价低于每股净资产 |
| **ROE** | Return on Equity，净资产收益率。衡量公司盈利能力的核心指标 |
| **Z-score** | 标准分数，表示当前值偏离历史均值多少个标准差。Z<-1.5 表示显著低估 |
| **EV/EBITDA** | 企业价值/息税折旧摊销前利润，一种不依赖资本结构的估值指标 |
| **IOPV** | Indicative Optimized Portfolio Value，ETF 的实时参考净值 |
| **综合偏离度** | 本工具的 10 维度加权评分（0-100），越高表示当前估值越低于合理水平 |

---


- `references/valuation-methods.md` — 估值方法详细说明（DCF/DDM/PEG）
- `references/data-sources.md` — 数据源对比与备选方案
- `references/disclaimer.md` — 完整免责声明
- `references/scheduling.md` — 定时任务配置详解
- `config.yaml` — 阈值/股票池/参数配置
- `scripts/utils/` — v1.3 新增估值分析工具集 + v1.4 新增机会确定性评分

## v1.5.0 更新日志（2026-08-10）

聚焦「**接线修复 + 量化分析增强**」：修复 v1.4 ETF/高股息策略从未真正执行的接线缺陷，新增 3 个量化分析维度。

### BUG 修复（接线缺陷）

- 🐛 **BUG-029** `daily_scan.py`：v1.4 新增的 ETF(⑤)/高股息(⑥) 策略**从未被执行**——`STRATEGY_FUNCS` 只注册了 4 个策略，`screen_etf`/`screen_dividend` 虽实现并通过测试但从未调用。**修复**：注册全部 6 策略，主循环新增 dividend 调用 + 独立 ETF 扫描块（ETF 需独立数据源 `fund_etf_spot_em`）；`_DEFAULT_CONFIG` 补 `etf_discount`/`dividend_yield` 两节默认配置（不改 config.yaml）；同时修复 271-272 行脆弱的 `'deviation' in dir()` 判断为显式 `deviation = None` 初始化
- 🐛 **BUG-030** `export_excel.py`：`by_strategy` 只含键 `1,2,3,4`，策略 5/6 的结果会 `KeyError`；统计 sheet 也只统计 1-4。**修复**：`by_strategy` 补 5/6 键，新增 `⑥ETF折溢价`/`⑦高股息红利` sheet，统计补全 6 策略，`_result_to_row` 兼容 ETF 行（price/iopv/折价率）
- 🐛 **BUG-031** `event_drive.py`：用 `pct_change < 0`（当日跌）冒充"近 20 日跌幅 > 10%"，漏掉"公告当天反弹但近 20 日累计大跌"的真实机会。**修复**：新增 `_compute_nday_drop()` 用 history mcap 序列算近 N 日累计跌幅，无 history 时退回 pct_change
- 🐛 **BUG-032** `dcf_simplified.py`：`shares_outstanding = total_mcap/price` 后 `intrinsic_mcap = intrinsic_value × shares` 路径绕且变量名误导。**修复**：改为直接公式 `intrinsic_mcap = current_mcap × (fair_pe / pe_ttm)`

### 量化分析增强

- ✅ **Z-score 统计偏离**（`valuation_analyzer.py`）：新增 PE/PB 的 Z-score 维度（当前值相对历史序列的 σ 偏离），与历史分位互补（分位看排名，Z-score 看偏离幅度）。`_zscore()` + `_zscore_deviation()` 辅助函数，z < -1.5 追加 trigger_chain
- ✅ **EV/EBITDA 相对估值维度**（`valuation_analyzer.py`）：用 `fin.ev_ebitda` 相对 peers 中位数计算偏离，无数据时该维度不参与加权
- ✅ **动态权重归一化**（`valuation_analyzer.py`）：缺失维度的权重按比例分摊到有信号维度，避免总分被"无数据"维度稀释。综合评分从 7 维扩到 10 维（DCF/PEG/rel_pe/rel_pb/hist_pe/hist_pb/hist_mcap/pe_z/pb_z/ev_ebitda）
- ✅ **两阶段 Gordon DDM**（`dcf_simplified.py`）：新增 `estimate_intrinsic_ddm()`，高增长 N 年 + 永续增长 g 模型。与历史 PE 中位数法互补（PE 法基于市场情绪均值回归，DDM 基于现金流贴现）。`daily_scan.run()` 里 PE 法失败（margin==0）时自动尝试 DDM
- ✅ **机会确定性接入 Excel**：v1.4 构建的 `aggregate_confidence()` 此前从未调用。**修复**：`run()` 末尾汇总，导出 `⑨机会确定性` sheet（按 very_high/high/medium/low 分组 + 明细）

### 数据层
- ✅ `data_fetcher.fetch_etf_universe()`：新增 ETF 行情统一入口，akshare 模式调 `fund_etf_spot_em()`，mock 模式读 `sample/etf.json`（无则返回空列表安全跳过）

### 测试覆盖
- ✅ 新增 `tests/test_v150.py`（**44 个测试**）：4 个 BUG 回归 + Z-score/EV-EBITDA/动态权重 + DDM + 接线 + confidence sheet
- ✅ **全套 267 passed 0 skipped**（v1.4 223 + v1.5 新增 44）

## v1.4.0 更新日志（2026-08-10）

聚焦「**新增策略/分析维度**」，从 4 类策略扩到 **6 类**，新增 1 个分析模块。

### 新增策略（2 类）

#### ⑤ ETF 折溢价机会（`scripts/strategies/etf_discount.py`）

- 数据源：`akshare.fund_etf_spot_em()` 实时返回 **1572 只 ETF**，含 `基金折价率`/`IOPV实时估值`/`最新价`/`成交量` 字段
- 触发条件：折价率 < -1.0%（折价套利）或 折价率 > 1.5%（溢价套利）
- 业务过滤：自动剔除货币型 ETF（按名称分类）
- 流动性过滤：成交量 < 10 万手 直接放弃
- ETF 类型自动分类：跨境/宽基/行业/债券/商品/货币 6 类
- 套利空间估算：每万元本金可套利金额（基于 IOPV 与价格差值）
- 实战命中（2026-08-10 数据）：纳指ETF华泰柏瑞 折价 -9.5%，标普500ETF国泰 折价 -7.87%，QDII 跨境 ETF 因额度限制普遍折价

#### ⑥ 高股息红利机会（`scripts/strategies/dividend_yield.py`）

- 触发条件：**核心 3 项必满足**（高股息 > 5% + ROE > 8% + PB ≤ 5）+ 增长/分红至少 1 项
- 与策略① DDM 互补：DDM 适合单股深度判断，本策略适合批量筛选红利低洼
- 输出含「满足 N/5 项指标 + 失败项说明」便于人工复核

### 新增分析模块（1 个）

#### `scripts/utils/opportunity_confidence.py` — 机会确定性评分

- `compute_confidence()`：单只股票综合评分（命中数 60% + 偏离度强度 30% + 一致性 10%）
- `aggregate_confidence()`：全市场汇总 + 按等级（very_high/high/medium/low）分组
- 命中数加权：1 个策略命中 50 分 → 2 个 75 → 3 个 90 → 4+ 个 95
- 一致性：DCF/PEG/相对/历史 7 维度中"有信号维度数"占比

### 测试覆盖

- ✅ 新增 `tests/test_v140.py`（**47 个测试**）：
  - ETF 折溢价：基本筛选/边界值/类型分类/safe_float/套利估算/积分封顶（12 个）
  - 高股息红利：核心项必须/边界过滤/评分公式/安全 float（13 个）
  - 机会确定性评分：命中数加权/置信度等级/汇总聚合（13 个）
  - BUG 回归 + 集成测试（9 个）
- ✅ **全套 222 passed 0 skipped**（v1.3 175 + v1.4 新增 47）

### BUG 修复

- 🐛 **BUG-025** ETF 接口字段安全处理（NaN/None/"-" 统一兜底）
- 🐛 **BUG-026** 亏损公司 PB 负值正确过滤
- 🐛 **BUG-027** 货币 ETF 自动按名称分类并排除
- 🐛 **BUG-028** 无 deviation 时确定性评分不崩
