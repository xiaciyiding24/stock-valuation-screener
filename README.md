# stock-valuation-screener

<a id="top"></a>

![封面：A 股估值 偏离扫描 — A-Share Valuation Screener](assets/cover.png)

> **中文** · A 股估值偏离扫描器：6 类维度每日扫描全市场，输出 Excel / Word / PPT / HTML 四件套研报与轻量回测
>
> **English** · A-share valuation-deviation screener: 6 daily full-market screens, Excel / Word / PPT / HTML report suites and light backtesting

**Start here / 从这里开始** · [⚡ Quickstart / 30 秒上手](#quickstart) · [English](#english) · [Download ZIP / 下载](https://github.com/xiaciyiding24/stock-valuation-screener/releases/latest/download/stock-valuation-screener.zip) · [All 30 Skills / 全部合集](https://github.com/xiaciyiding24/xiaciyiding24)

**中文** · [English](#english)

---

<!-- quickstart:start -->
## ⚡ 30 秒上手 · 30-second quickstart

**1. 让 Agent 自己装（推荐）**：把本仓库链接发给支持 `SKILL.md` 的 Agent（Claude Code / Codex / WorkBuddy 等），直接说：

> 帮我安装这个 Skill：https://github.com/xiaciyiding24/stock-valuation-screener。阅读 SKILL.md 后，用 stock-valuation-screener 扫描今天 A 股的估值偏离机会。

**Let your Agent install it (English)**: send this repo URL to a `SKILL.md`-compatible Agent and say:

> Install this skill: https://github.com/xiaciyiding24/stock-valuation-screener. Read SKILL.md and help me with my first task.

**2. 下载 ZIP / Download ZIP**

[![Download ZIP](https://img.shields.io/badge/Download_ZIP-2ea44f?style=for-the-badge&logo=github&logoColor=white)](https://github.com/xiaciyiding24/stock-valuation-screener/releases/latest/download/stock-valuation-screener.zip) [![All 30 Skills](https://img.shields.io/badge/All_30_Skills-0969da?style=for-the-badge&logo=github&logoColor=white)](https://github.com/xiaciyiding24/xiaciyiding24)

⭐ [喜欢就点个 Star / Star this repo](https://github.com/xiaciyiding24/stock-valuation-screener/stargazers) — 你的 Star 会帮助更多人发现这个 Skill。/ Your star helps more people discover it.

解压后，把仓库根目录（`SKILL.md` 所在处）放进 Agent 的 Skills 目录；也可以从命令行安装：

```bash
# 一条命令安装（推荐，自动识别 SKILL.md）/ one-command install via skills CLI
npx skills@latest add xiaciyiding24/stock-valuation-screener
# 或者 / or clone the repo
git clone https://github.com/xiaciyiding24/stock-valuation-screener.git
```

**English**: unzip the download and put the repository root (where `SKILL.md` lives) into your Agent’s skills directory, or run the git clone command above.

**环境 / Requires**：Python · see requirements.txt · [完整说明 / Docs ↓](#english) · [回到顶部 / Top ↑](#top)
<!-- quickstart:end -->

---
> A 股每日估值偏离扫描器 v3.2：收盘后扫描全市场，从 6 类维度筛选"估值偏离机会"，
> 生成 Excel / Word / PPT / HTML 四件套报告；附热门板块估值、底部异动、主力资金监控、
> 组合健康度、数据质量评估与轻量回测；扫描结果自动入库 SQLite 并可写入 11 类知识库，
> 形成「筛选 → 入库 → 知识沉淀 → 命中跟踪验证」的研究闭环。

**Agent 执行手册见 [`SKILL.md`](SKILL.md)。** 本文件只做项目索引与上手说明。

---

## ⚠️ 重要限制（先读）

| 限制 | 说明 |
|---|---|
| 🔴 **DCF 是简化版** | 历史 PE 中位数法 + 两阶段 DDM + 3 阶段情景/敏感性框架，**不是专业 DCF 模型**，仅作辅助参考 |
| 🔴 **公告检测基于关键词** | 关键词匹配判断"治理负面"，正常公告可能被误标 |
| 🔴 **次新股/冷门股支持不足** | 历史不足 5 年时历史分位策略不触发；冷门股财务数据可能缺失 |
| 🟡 **评分 ≠ 买入推荐** | 综合偏离度 70 分不代表一定上涨；必须结合风险评分与触发逻辑链 |
| 🟡 **数据延迟** | akshare 为收盘后快照，非盘中实时 |
| 🟡 **依赖 akshare** | 真实模式需 `pip install akshare`，未装时自动降级到 demo/mock |
| 🟡 **Word/PPT 依赖** | 需 `pip install python-docx python-pptx`；缺失时该格式被跳过并告警 |
| 🟡 **图表依赖** | 需 `pip install matplotlib numpy`；缺失时 Excel 静默回退 v1.x 精简版（无图表/无 ⑬-⑯ sheet/无免责声明 sheet）|
| 🟡 **回测仅供参考** | 用历史市值变化代理收益，非实盘验证 |

> 本工具仅供研究分析使用，**不构成任何投资建议**。详见 `references/disclaimer.md`。

---

## 30 秒上手

```bash
# 0. 环境自检（v3.2 新增：检查解释器/依赖/样本，给出建议命令）
python scripts/daily_scan.py --doctor

# 1. 安装依赖
pip install -r requirements.txt

# 2. Demo 模式（离线，使用 sample/ 内置数据）——先跑这个验证链路
python scripts/daily_scan.py --demo --report-format all --html-report --save-json

# 3. 真实模式（连 akshare 拉全市场数据）
python scripts/daily_scan.py --report-format all --html-report --workers 4 --save-json

# 4. 只要某个策略
python scripts/daily_scan.py --strategies absolute,relative
python scripts/daily_scan.py --strategies etf,dividend

# 5. 扫描 + 入库 + 写知识库（一步到位）
python scripts/daily_scan.py --report-format all --save-json --kb

# 6. 从已有 JSON 补生成其它格式（不重扫）
python scripts/reports_cli.py --input outputs/valuation_screen_<date>.json --format all

# 7. 知识库：登记目标 / 读回 / 搜索 / 跟踪
python scripts/kb_cli.py add-target --name 本地库 --type markdown --path "D:/kb/估值扫描"
python scripts/kb_cli.py read --code 600519    # 读回股票卡
python scripts/kb_cli.py search --query 茅台   # 全类型搜索
python scripts/kb_cli.py track --demo         # 命中跟踪 + 策略通过率（离线用内置价格）
```

> 完整参数表见 `references/cli-reference.md`；报错查 `references/troubleshooting.md`。

---

## 六类筛选策略

| # | 策略 | 核心指标 |
|---|---|---|
| ① | **绝对估值低估** | 内在价值 vs 市值（>20%）/ PEG<0.8；6 倍数 + 3 阶段 DCF + 价值陷阱过滤 |
| ② | **相对估值低估** | 同板块内 PE/PB 百分位 < 20% 且 ROE > 10% |
| ③ | **历史分位低估** | 当前 PE/PB/市值跌破近 5 年最低 10% 分位 |
| ④ | **舆情事件机会** | 治理负面 + 业务面正常 + 短期跌幅 > 10% |
| ⑤ | **ETF 折溢价机会** | 折价率 < -1% 或溢价率 > 1.5% |
| ⑥ | **高股息红利机会** | 股息率 > 5% + ROE > 8% + PB ≤ 5 |

扩展分析模块（热门板块 / 净值便宜板块 / 底部异动 / 资金监控 / 组合聚合 / 数据质量 / 轻量回测）
随主扫描自动产出，明细见 `references/report-structure.md`。

---

## 目录结构

**模块是扁平化的**（`scripts/` 下平铺，无子包目录）——这是 v3.0.2 的有意设计，
避免子目录 import 路径问题。

```
stock-valuation-screener/
├── SKILL.md                     # Agent 执行手册（8 步工作流）
├── README.md                    # 本文件
├── config.yaml                  # 全部可调参数（15 个配置节）
├── requirements.txt
├── pytest.ini
├── agents/
│   └── stock-valuation-screener.md    # CodeBuddy 专家定义
├── scripts/
│   ├── daily_scan.py            # 扫描主入口（CLI 解析 + 全流程编排）
│   ├── data_fetcher.py          # 数据获取（akshare/mock + 重试 + 磁盘缓存）
│   ├── export_excel.py          # Excel 导出（v1.x 兼容路径）
│   ├── reports_cli.py           # 报告 CLI（从已有 JSON 生成四件套）
│   ├── kb_cli.py                # 知识库 / 数据库交互 CLI
│   ├── voice_interface.py       # 语音交互（TTS/STT 分层降级）
│   ├── clean_pyc.py             # .pyc 清理工具
│   │
│   ├── strategies_*.py          # 11 个筛选策略 + 板块分析 + 回测
│   ├── reports_*.py             # 7 个报告生成模块
│   ├── utils_*.py               # 11 个工具模块（估值/风险/量化/组合/异动/跟踪）
│   └── knowledge_base_*.py      # 7 个知识库模块（SQLite/适配器/读回/渲染/同步）
├── tests/                       # 759 个测试用例
├── sample/                      # 内置离线数据（demo 模式用）
└── references/                  # 参考文档（10 篇）
    ├── cli-reference.md         # 三个 CLI 的实测参数表
    ├── report-structure.md      # Excel sheet 清单 / 四格式结构 / 图表清单
    ├── troubleshooting.md       # 故障排查 + FAQ
    ├── python-api.md            # Python API 导入与签名
    ├── valuation-methods.md     # 估值方法论
    ├── knowledge-base.md        # 11 类适配器 + 凭证环境变量
    ├── data-sources.md          # 数据源对比
    ├── disclaimer.md            # 免责声明全文
    ├── scheduling.md            # 定时任务配置
    └── changelog.md             # 版本演进存档
```

---

## 输出位置

| 内容 | 路径 |
|---|---|
| 报告四件套 / JSON / CSV | `~/.stock-valuation-screener/outputs/` |
| SQLite 扫描历史 | `~/.stock-valuation-screener/db/scan_history.db` |
| 图表 PNG（临时） | `%TEMP%/stock-valuation-screener/charts/` |

> **运行产物一律不写入 skill 包内**——包内出现二进制文件会被上传系统拒收。
> 打包前可运行 `python scripts/clean_pyc.py` 清理 `.pyc`；
> 或设置 `PYTHONDONTWRITEBYTECODE=1` 从源头避免生成。

---

## 测试

```bash
python -m pytest -q
```

基线 **759 passed**（Python 3.11）。测试统一走 pytest，没有 `runtests.py` 入口。

---

## 定时任务

```cmd
schtasks /create /tn "StockScreenerDaily" ^
  /tr "cmd /c cd /d <skill目录> && python scripts\daily_scan.py" ^
  /sc weekly /d MON,TUE,WED,THU,FRI /st 15:30:00
```

配置详解见 `references/scheduling.md`。

---

## 更新日志

版本演进见 `references/changelog.md`（v1.0.0 → v3.2.0）。

| 版本 | 日期 | 主题 |
|---|---|---|
| v3.2.0 | 2026-12-08 | 功能强化：修复量化信号失效（缺少 import）、接入数据校验器、命中跟踪接通现价、CLI 失败退出码、确定性评分风险扣分、新增 `--doctor` 环境自检、补齐 ETF/红利配置节 |
| v3.1.0 | 2026-10-20 | SKILL.md 重构：Step 化工作流 + 环境检测流 + 参数默认值表 + 输出模板；更新日志/FAQ/CLI/报告结构/Python API 拆分为独立 references；修正 agent 与文档中的失效命令；`--strategies` 别名归一与未知名告警 |
| v3.0.2 | 2026-09-11 | 扁平化目录结构适配 + 日期脆弱测试修复 |
| v3.0.0 | 2026-09-01 | SQLite 扫描历史库 + 11 类知识库适配器 + 读回搜索 + 命中跟踪闭环 + kb_cli |
| v2.6.0 | 2026-08-19 | 语音交互 + 性能优化（价格缓存 / 报告并行 / 阶段计时）|
| v2.5.0 | 2026-08-18 | 底部异动监控 + 资金监控 + robust z-score |
| v2.0.0 | 2026-08-11 | 6 倍数综合低估 + 3 阶段 DCF + 板块偏离 + Word/PPT 报告 |

---

## ⚠️ 免责声明

本工具输出的一切内容**仅供学习与研究参考，不构成任何投资建议或买卖推荐**。
筛选结果不代表未来收益；数据可能滞后；估值模型基于历史数据与假设，实际价值可能偏离。
投资有风险，包括可能损失本金。详见 `references/disclaimer.md`。
## English

**Daily A-share valuation-deviation screener.** After market close, scans the whole market across 6 dimensions: absolute undervaluation (multiples + 3-stage DCF with value-trap filter), relative undervaluation, historical percentile, sentiment events, ETF premium/discount and high-dividend. Ships Excel/Word/PPT/HTML report suites, sector valuation & fund-flow views, portfolio health (HHI), data-quality scoring and light backtesting.

<p align="right"><sub><a href="#top">↑ 中文 / Back to top</a></sub></p>

---



## 使用边界 / Usage boundaries

- **中文**：请先阅读 `SKILL.md` 与仓库内的 `references/`；核验输入、来源、假设与输出，再用于实际决策。涉及外部发送、提交、付款、投资或隐私数据时，最终操作由用户确认。
- **English**: Read `SKILL.md` and the repository references first. Verify inputs, sources, assumptions and outputs before acting. For external messages, submissions, payments, investments or private data, the user should make the final decision.

## License / 许可

MIT License © 2026 xiaciyiding24 · 可自由使用、复制、修改、合并、发布、分发、再许可及销售，须保留版权与许可声明。见 [LICENSE](LICENSE)。

<p align="right"><sub><a href="#top">↑ 中文 / Back to top</a></sub></p>
