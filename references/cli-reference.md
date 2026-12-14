# CLI 参考

三个命令行入口的**实测**参数与用法。所有命令均已实际执行验证。

> Windows PowerShell 下若 `python` 指向非预期解释器（例如 LibreOffice 自带的
> `C:\Program Files\LibreOffice\program\python.exe`），改用 `py -3.11` 或完整路径。
> 详见 `SKILL.md` 的 Step 1 环境检测。

---

## 一、`scripts/daily_scan.py` — 扫描主入口

```bash
python scripts/daily_scan.py [options]
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--demo` | 关 | Demo 模式：使用 `sample/` 内置数据，完全离线 |
| `--strategies STRATEGIES` | 全部 | 逗号分隔策略名，见下方合法值 |
| `--output OUTPUT` / `-o` | `~/.stock-valuation-screener/outputs/` | Excel 输出路径 |
| `--report-format {excel,word,ppt,html,all}` | `excel` | 报告格式；`all` = Excel+Word+PPT **三件套**，HTML 需另加 `--html-report` |
| `--no-charts` | 关 | 不生成图表（加速报告生成） |
| `--workers N` | `1` | 并行扫描线程数；akshare 真实模式推荐 4-8 |
| `--html-report` | 关 | 在指定格式之外**额外**生成 HTML Dashboard |
| `--save-json` | 关 | 结果落盘 `valuation_screen_<date>.json` |
| `--save-csv` | 关 | 导出命中结果 CSV 摘要 |
| `--backtest` | 关 | 对命中股历史序列做轻量回测 |
| `--benchmark` | 关 | 打印各阶段耗时分解（结果同时含 `timings` 字段）|
| `--voice` | 关 | 语音交互模式（无麦克风自动降级为文本输入）|
| `--kb` | 关 | 扫描后把结果写入已登记的知识库目标 |
| `--kb-only JSON` | — | 不重扫，直接把已有扫描 JSON 写入知识库 |
| `--no-db` | 关 | 跳过 SQLite 扫描历史入库 |
| `--doctor` | 关 | v3.2：只做环境自检（解释器/依赖/样本/输出目录），不扫描，输出建议命令 |
| `--verbose` / `-v` | 关 | 详细日志 |

### `--strategies` 合法值

内部名（推荐）：

| 值 | 策略 | 可用别名 |
|---|---|---|
| `absolute` | ① 绝对估值低估 | `absolute_value` |
| `relative` | ② 相对估值低估 | `relative_value` |
| `historical` | ③ 历史分位低估 | `historical_low` |
| `event` | ④ 舆情事件机会 | `event_drive` |
| `dividend` | ⑥ 高股息红利 | `dividend_yield` |
| `etf` | ⑤ ETF 折溢价 | `etf_discount` |
| `nav` | 净值便宜板块（ETF 折价按板块聚合）| `nav_sector` |

> 别名与内部名均可直接使用。**未知策略名会打印 WARNING 并被忽略**，不会静默丢弃。

### 常用组合

```bash
# Demo 全流程（离线，最安全）
python scripts/daily_scan.py --demo --report-format all

# 真实模式：四件套 + 并行 + 结构化落盘 + 回测
python scripts/daily_scan.py --report-format all --html-report \
    --workers 4 --save-json --save-csv --backtest

# 只跑策略 ①②
python scripts/daily_scan.py --strategies absolute,relative

# 扫描 + 入库 + 写知识库（一步到位）
python scripts/daily_scan.py --report-format all --save-json --kb

# 不重扫，回放已有 JSON 到知识库
python scripts/daily_scan.py --kb-only outputs/valuation_screen_2026-09-01.json

# 性能基准
python scripts/daily_scan.py --demo --benchmark

# 语音交互
python scripts/daily_scan.py --voice --demo
```

---

## 二、`scripts/reports_cli.py` — 报告生成入口

从**已有扫描 JSON** 生成报告，不重新扫描。

```bash
python scripts/reports_cli.py --input <JSON> [options]
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--input INPUT` / `-i` | **必填** | 扫描结果 JSON 路径 |
| `--output OUTPUT` / `-o` | 与输入同目录 | 输出目录 |
| `--format {excel,word,ppt,html,all}` / `-f` | `all` | 输出格式；`all` = Excel+Word+PPT **三件套**，HTML 需另加 `--html-report` |
| `--html-report` | 关 | 额外生成 HTML Dashboard |
| `--title TITLE` / `-t` | 默认标题 | 报告标题 |
| `--no-charts` | 关 | 不生成图表 |
| `--verbose` / `-v` | 关 | 详细日志 |

```bash
python scripts/reports_cli.py --input outputs/valuation_screen_2026-09-01.json --format all
```

> `--input` 是必填项，缺省会直接报错退出。

---

## 三、`scripts/kb_cli.py` — 知识库 / 数据库交互

单命令 + 全局参数结构（所有子命令共用同一套参数）。

| 子命令 | 作用 |
|---|---|
| `add-target` | 登记一个知识库目标 |
| `list-targets` | 列出已登记目标 |
| `remove-target` | 删除目标（按 `--name`）|
| `write` | 把扫描 JSON 写入知识库 |
| `read` | 读回股票卡（`--code`）或扫描日报（`--date`）|
| `search` | 全类型搜索（`--query`）|
| `query` | 查询 SQLite 扫描历史（`--code` / `--date` / `--strategy`）|
| `compare` | 与上一期对比：新增 / 消失 / 连续命中 |
| `track` | 命中跟踪回顾 + 策略通过率 |
| `stats` | 数据库总览统计 |
| `purge` | 清理历史（`--days` 保留天数）|

| 参数 | 说明 |
|---|---|
| `--name` | 目标名称（`add-target` / `remove-target` 必填）|
| `--type` | 目标类型：`markdown`/`obsidian`/`sqlite`/`json`/`csv`/`ima`/`dify`/`notion`/`yuque`/`siyuan`/`flomo` |
| `--path` | 目标路径（目录或 sqlite 文件）|
| `--option K=V` | 附加选项，可重复（如 `dataset_id=xxx`）|
| `--target` | **只操作指定名称的目标**（单数，不是 `--targets`）|
| `--json` | 扫描结果 JSON（`write` 必填）|
| `--what` | 写入子集：`stocks`/`digest`/`sectors`/`anomaly`/`moc` |
| `--code` | 股票代码 |
| `--date` | 日期 |
| `--strategy` | 策略名/别名（v3.2 起支持，如 `absolute`、`dividend`）或 ID 1-6 |
| `--query` | 搜索关键词 |
| `--days` | `purge` 保留天数 |
| `--demo` | v3.2：`track` 用 sample 内置价格（离线可跑，结果非实时）|
| `--db` | SQLite 历史库路径（默认 `~/.stock-valuation-screener`）|
| `--min-score` | 最低分过滤 |
| `--limit` | 结果条数上限 |

### 常用命令

```bash
# 登记目标
python scripts/kb_cli.py add-target --name 本地库 --type markdown --path "D:/kb/估值扫描"
python scripts/kb_cli.py add-target --name ima笔记 --type ima
python scripts/kb_cli.py add-target --name dify库 --type dify --option dataset_id=xxx
python scripts/kb_cli.py add-target --name 我的库 --type obsidian --path "D:/ObsidianVault/估值扫描"

# 写入（需先有扫描 JSON）
python scripts/kb_cli.py write --json outputs/valuation_screen_2026-09-01.json --target 本地库

# 读回 / 搜索
python scripts/kb_cli.py read --code 600519      # 股票卡
python scripts/kb_cli.py read --date 2026-09-01  # 扫描日报
python scripts/kb_cli.py search --query 茅台      # 全类型搜索

# 数据库查询
python scripts/kb_cli.py query --code 600519     # 单股命中历史
python scripts/kb_cli.py query --strategy absolute  # 按策略名过滤（v3.2）
python scripts/kb_cli.py compare                 # 与上一期对比
python scripts/kb_cli.py track                   # 命中跟踪（实时现价）
python scripts/kb_cli.py track --demo            # 命中跟踪（离线内置价格）
python scripts/kb_cli.py stats                   # 数据库总览
python scripts/kb_cli.py purge --days 180        # 清理 180 天前历史
```

> **联网知识库凭证一律走环境变量**，不写入 `config.yaml`、不入知识库。
> 变量清单见 `references/knowledge-base.md`。

---

## 四、`scripts/voice_interface.py` — 语音交互

```bash
python scripts/voice_interface.py [--demo]
```

| 参数 | 说明 |
|---|---|
| `--demo` | 使用 `sample/` 内置数据 |

口语指令：扫描一下 / 热门板块 / 底部异动 / 资金监控 / 分析 600519 / 生成报告。
中文数字读法自动转代码（「六零零五一九」→ 600519）。
TTS 三级降级：`pyttsx3` → Windows SAPI（零依赖）→ 终端打印。
STT 三级降级：`speech_recognition` → SAPI 听写 → 文本输入。

---

## 五、测试

```bash
python -m pytest -q
```

无 `runtests.py` 这个入口——测试统一走 pytest（配置见 `pytest.ini`）。
基线：**759 passed**（Python 3.11）。

---

## 六、输出位置

| 内容 | 路径 |
|---|---|
| 报告四件套 | `~/.stock-valuation-screener/outputs/` |
| 扫描 JSON / CSV | 同上 |
| SQLite 扫描历史 | `~/.stock-valuation-screener/db/scan_history.db` |
| 图表 PNG（临时） | `%TEMP%/stock-valuation-screener/charts/` |
| 知识库目标登记 | `~/.stock-valuation-screener/` 下的目标配置 |

**禁止写入 skill 包内**（skill 包不应包含二进制文件与运行时产物）。
打包前可运行 `python scripts/clean_pyc.py` 清理 `.pyc` 缓存。
