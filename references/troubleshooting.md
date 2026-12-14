# 故障排查与 FAQ

运行异常时的第一落点。按「症状 → 原因 → 处理」查表。

---

## 一、环境与依赖

| 症状 | 原因 | 处理 |
|---|---|---|
| `python --version` 显示 3.x 但 `import akshare` 失败 | 解释器不是装了依赖的那个 | 用 `py -3.11` 或完整路径 `C:\Users\<you>\AppData\Local\Programs\Python\Python311\python.exe` |
| `python` 指向 `C:\Program Files\LibreOffice\program\python.exe` | LibreOffice 自带解释器抢占了 PATH | 同上，改用 `py -3.11` |
| `ModuleNotFoundError: No module named 'akshare'` | 真实模式依赖未装 | `pip install akshare`；不装则自动降级 mock，功能不受损 |
| `ModuleNotFoundError: No module named 'docx' / 'pptx' / 'matplotlib'` | Word/PPT/图表依赖未装 | `pip install python-docx python-pptx matplotlib numpy` |
| Excel 只剩 11 个旧命名 sheet | matplotlib/numpy 缺失导致 v1.x 回退 | 同上（`--no-charts` 无法规避）|
| `ModuleNotFoundError: No module named 'yaml'` | PyYAML 未装 | `pip install pyyaml` |
| `ModuleNotFoundError: No module named 'utils'` | 使用了旧版包式导入 | 模块已扁平化，改用 `from utils_valuation_analyzer import ...`（见 `references/python-api.md`）|

---

## 二、打包与上传

| 症状 | 原因 | 处理 |
|---|---|---|
| `不支持的文件类型: expert.png（禁止上传二进制文件）` | skill 源目录里放了二进制文件（头像 PNG / 报告产物 / `.pyc`）| 删除该文件；报告产物应落在 `~/.stock-valuation-screener/`，头像由 `build_expert_package.py` 在打包时生成到 `staging/avatars/`，**不要**放进 skill 源目录 |
| 打包后缺 `avatars/expert.png` | `build_expert_package.py` 未执行或 `generate_avatar` 缺失 | 跑 `python build_expert_package.py`；它会生成 512×512 PNG（≤500KB）|
| `plugin.json` 版本与 `SKILL.md` 不一致 | 两处版本号未同步，构建自检会失败 | 统一后重跑构建 |
| skill 源目录体积异常增大 | 报告 / 图表 / 数据库写进了包内 | 报告输出到 `~/.stock-valuation-screener/outputs/`；图表在 `%TEMP%`；跑 `python scripts/clean_pyc.py` 清 `.pyc` |

> 源目录禁止二进制文件，可用 `python scripts/validate_skill.py` 自检
> （第 6 项「BINARY FILE GUARD」），上传前跑一次即可。

---

## 二、扫描与报告

| 症状 | 原因 | 处理 |
|---|---|---|
| `RuntimeError: akshare 未安装` | 真实模式依赖缺失 | 已自动降级 mock；需真实数据则 `pip install akshare` |
| Excel 只有 11 个 sheet，且 sheet 名是 `①机会汇总/②绝对低估/…` 旧命名 | **matplotlib 或 numpy 未安装** → `reports_excel_reporter` 模块级 import 失败 → 静默回退 v1.x `export_excel` | `pip install matplotlib numpy`；`--no-charts` 无效（import 在模块级）|
| Excel 缺 `封面`/`执行摘要`/`⑬热门板块`/`⑭净值便宜板块`/`⑮组合摘要`/`⑯数据质量`/`免责声明` sheet | 同上（v1.x 回退版不含这些）| 同上 |
| 报告只有 3 种格式，没有 HTML | `all` = Excel+Word+PPT 三件套 | 加 `--html-report` 才是完整四件套 |
| 命中数为 0 | 可能是策略阈值未触发，而非故障 | 检查日志 `启用策略:` 行；用 `--demo` 验证工具本身正常 |
| 某策略 sheet 是空的（只有表头） | 该策略本次无命中 | 正常表现，不是报错 |
| `⑭净值便宜板块` sheet 不存在 | 本次 ETF 样本未触发折价阈值 | 正常；真实模式或 ETF 样本扩大后会出现 |
| 报告里大量 `N/A` | 亏损公司（ROE 为负）、停牌股无最新价 | 正常；已区分"无数据"与"亏损" |
| Word/PPT 打开字体乱码 | 目标机缺中文字体 | 已内置 Windows/Mac/Linux 字体 fallback 链；仍有异常时安装对应字体 |
| PPT 内容超出边框 | 文本过长 | 已内置安全边距 0.4" + 长文本截断 + 字号自适应 |
| 图表缺失 | 传了 `--no-charts`，或数据为空 | 去掉 `--no-charts`；空数据会生成占位图 |
| 输出文件名日期格式异常 | Windows 区域设置非中文 | 已用 PowerShell 取日期规避 |
| `KeyError: 'absolute_value'` | `config.yaml` 缺键 | 已用 `_DEFAULT_CONFIG` 自动补全；改过 config 后可对照 `config.yaml` 检查拼写 |

---

## 三、CLI 参数

| 症状 | 原因 | 处理 |
|---|---|---|
| `error: unrecognized arguments: --mode demo` | 旧参数名 | 正确参数是 `--demo`（无 `--mode`）|
| `error: unrecognized arguments: --hot-sector` | 该 flag 不存在 | 热门板块分析随主扫描自动执行，无需单独 flag |
| `error: unrecognized arguments: --anomaly` | 该 flag 不存在 | 底部异动随主扫描自动执行 |
| `error: unrecognized arguments: --capital-flow` | 该 flag 不存在 | 资金监控随主扫描自动执行 |
| `error: unrecognized arguments: --targets` | 参数名错误 | 正确是 `--target`（单数，指定目标名称）|
| `reports_cli.py` 报错缺少输入 | `--input` 必填 | `python scripts/reports_cli.py --input <JSON> --format all` |
| `write` 提示需要 `--json` | 未提供扫描结果 JSON | 先 `--save-json` 生成，或用 `daily_scan.py --kb` 一步写入 |
| `--strategies` 拼错策略名 | 未知名称被忽略 | 现在会打印 WARNING；合法值见 `references/cli-reference.md` |
| `--strategies historical_low` 没跑历史分位 | 内部名是 `historical` | 已支持别名归一，`historical_low` 与 `historical` 等价 |

---

## 四、知识库与数据库

| 症状 | 原因 | 处理 |
|---|---|---|
| `❌ 未找到可读回的知识库目标（先 add-target）` | 没有登记任何目标 | `kb_cli.py add-target --name X --type markdown --path ...` |
| 联网知识库认证失败 | 凭证环境变量未设置 | 按 `references/knowledge-base.md` 设置对应环境变量；凭证不入 config |
| 写入部分目标失败 | 单目标失败已隔离，不影响其它目标 | 查看日志中该目标的具体报错，单独重试该目标 |
| `compare` 无输出 | 库里只有一天数据 | 至少需要两次扫描记录 |
| `track` 显示"观察中" | 距上次命中不足 5 个交易日 | 需 ≥5 个交易日才下"达标/失败"结论 |

---

## 五、FAQ

### Q1：DCF 估值偏差很大，和专业估值差很多？

本工具的 DCF 是**简化版**（历史 PE 中位数法 + 两阶段 Gordon DDM + 3 阶段情景/敏感性框架），
**不是专业 DCF 模型**（不预测未来现金流）。它用于快速判断当前估值是否偏离历史中枢，
不能替代 Wind/Bloomberg 等专业终端的模型。

### Q2：策略④舆情事件机会总是 0 条？

舆情策略靠公告关键词匹配"治理负面"。近期没有负面公告、或负面表述未被关键词覆盖时，
该策略不触发——这是正常表现，不代表工具出错。

### Q3：次新股分析结果为空？

历史分位策略需要近 5 年数据，历史不足会跳过。次新股仍可能被绝对估值、相对估值策略命中。

### Q4：如何只跑某一个策略？

```bash
python scripts/daily_scan.py --strategies absolute,relative   # 只跑策略①②
python scripts/daily_scan.py --strategies etf,dividend         # 只跑策略⑤⑥
python scripts/daily_scan.py --strategies nav                  # 只跑净值便宜板块
```

### Q5：综合偏离度评分多少算"低估"？

评分是相对值，没有绝对标准。经验参考：≥70 高度关注、50-70 适度关注、<50 暂时观望。
**必须结合风险评分与触发逻辑链综合判断**，高偏离 + 高风险 ≠ 好机会。

### Q6：如何自定义扫描阈值？

编辑 `config.yaml`，全部阈值可调（`data_source`/`universe`/`absolute_value`/`relative_value`/
`historical_low`/`event_drive`/`hot_sector`/`nav_sector`/`quant`/`anomaly`/`backtest`/
`voice`/`knowledge_base`/`output`/`logging` 共 15 个配置节）。缺键时自动使用默认值。

### Q7：demo 模式和真实模式有什么区别？

demo 使用 `sample/` 内置离线数据（约 35 只标的），完全离线、结果可复现，适合验证流程；
真实模式连 akshare 拉全市场数据，耗时长得多且受网络影响。**对外输出时必须标明数据模式**。

### Q8：报告可以发给别人吗？

可以，但必须附带免责声明。`references/disclaimer.md` 是强制内容，任何报告输出都要包含。
