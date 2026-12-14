# 知识库 / 数据库交互配置指南（v3.0）

扫描结果可以通过 `kb_cli.py` 写入 **十一类知识库/数据库**，并支持读回与搜索。
本文档说明每类目标的凭证获取、登记命令与常见问题。

## 总览

| 类型 | 联网 | 写入 | 读回 | 搜索 | 需要的凭证/参数 |
|---|---|---|---|---|---|
| markdown | 否 | ✅ | ✅ | ✅ | `--path` 目录 |
| obsidian | 否 | ✅ | ✅ | ✅ | `--path` vault 目录（frontmatter+双链 MOC） |
| sqlite | 否 | ✅ | ✅ | ✅ | `--path` .db 文件（= scan_store 结构化历史） |
| json | 否 | ✅ | ✅ | ✅ | `--path` 目录（scan_bundle.json） |
| csv | 否 | ✅ | ✅ | ✅ | `--path` 目录（hits/sectors/anomalies.csv） |
| **ima** | 是 | ✅ | ✅ | ✅ | `IMA_OPENAPI_CLIENTID` + `IMA_OPENAPI_APIKEY` |
| **dify** | 是 | ✅ | ✅ | ✅ | `DIFY_API_KEY` + `--option dataset_id=` |
| notion | 是 | ✅ | ❌ | ❌ | `NOTION_TOKEN` + `--option database_id=` |
| yuque | 是 | ✅ | ✅ | ❌ | `YUQUE_TOKEN` + `--option repo=用户名/知识库` |
| siyuan | 本地 | ✅ | ✅ | ❌ | `--option notebook=笔记本ID`（思源需在运行） |
| flomo | 是 | ✅ | ❌ | ❌ | `FLOMO_WEBHOOK`（只推日报摘要，防刷屏） |

> 凭证一律走环境变量，**不要**写进 config.yaml 或任何入库文件。
> 幂等映射（哪篇笔记对应哪个 key、内容哈希）保存在
> `~/.stock-valuation-screener/kb_state.json`，删除后重写会新建而非更新。

## 每次写入的内容（5 类笔记）

```
股票卡 <代码> <名称>       逐股：估值指标表 + 触发理由 + 触发逻辑链 + 量化信号 + 风险
扫描日报 <日期>            TOP 命中表 + 组合摘要 + 新增/消失/连续命中 + 命中跟踪回顾
板块扫描笔记 <日期>        热门板块榜 + 估值偏离股 + 净值便宜板块 + 双重信号
底部异动监控笔记 <日期>    异动告警表 + 资金监控
估值扫描MOC                索引（最近扫描日期 + 当前命中；obsidian 双链）
```

只写子集：`write --json xxx.json --what stocks,digest`（可选 stocks/digest/sectors/anomaly/moc）。

## 腾讯 ima

1. 到 ima.qq.com/agent-interface 申请 OpenAPI 凭证（client_id + api_key）。
2. 设置环境变量（或放 `~/.config/ima/{client_id,api_key}`）：

```bash
export IMA_OPENAPI_CLIENTID=xxx
export IMA_OPENAPI_APIKEY=xxx
```

3. 登记并写入：

```bash
python scripts/kb_cli.py add-target --name ima笔记 --type ima
# 可选：--option notebook_id=xxx 指定笔记夹；--option kb_id=xxx 写入后自动挂到知识库
python scripts/kb_cli.py write --json outputs/scan_2026-09-01.json --target ima笔记
```

行为细节（与官方 ima-skill 对齐）：
- 笔记只有「新建/追加」接口，没有覆盖更新 → 内容变化时自动**追加「🔄 更新」段**（历史保留可追溯），内容未变时跳过（不刷屏）；
- 单次写入超限（错误码 100009）自动分块；限频（20002）按 0.35s/次节流，可用 `STOCK_SCREENER_IMA_PACE` 调整；
- 读回优先走幂等映射取正文，退化到标题搜索（**订阅库正文不可拉取**，个人笔记可读）。

连通性探针：`python scripts/knowledge_base/ima_client.py probe 茅台`

## Dify（云端 / 私有化）

1. Dify 控制台 → 知识库 → 先**创建一个空数据集**（如「A股估值扫描」）；
2. 知识库 → API → 创建**数据集 API Key**（注意是知识库 API Key，不是应用 Key）；
3. 设置环境变量并登记：

```bash
export DIFY_API_KEY=dataset-xxxx
# 私有化部署另需：export DIFY_BASE_URL=https://your-dify/v1
python scripts/kb_cli.py add-target --name dify库 --type dify --option dataset_id=xxx
# 或按名称匹配：--option dataset=A股估值扫描
python scripts/kb_cli.py write --json outputs/scan_2026-09-01.json --target dify库
```

行为细节：
- 每篇笔记 = 数据集里一个文档；未变跳过（零请求）、变更 `update-by-text` 原地更新（自动重新分段/嵌入）；
- 读回/搜索走 `retrieve` 检索接口（默认 hybrid_search），返回相关段落；
- 写入用 `high_quality` 索引，可 `--option indexing_technique=economy` 省额度。

## Notion / 语雀 / 思源 / flomo

```bash
# Notion：集成授权一个 database，凭证 NOTION_TOKEN
python scripts/kb_cli.py add-target --name notion库 --type notion --option database_id=xxx

# 语雀：token 需「知识库读写」权限
python scripts/kb_cli.py add-target --name 语雀库 --type yuque --option repo=用户名/知识库slug

# 思源：本地 127.0.0.1:6806，笔记本 ID 在左栏笔记本图标右键复制
python scripts/kb_cli.py add-target --name 思源库 --type siyuan --option notebook=xxx

# flomo：只推「扫描日报 + MOC」两张摘要卡
python scripts/kb_cli.py add-target --name flomo --type flomo
```

## SQLite / 本地目录

```bash
python scripts/kb_cli.py add-target --name 历史库 --type sqlite --path "D:/kb/scan_history.db"
python scripts/kb_cli.py add-target --name 我的库 --type obsidian --path "D:/ObsidianVault/估值扫描"
```

> 路径建议放在 skill 目录**之外**（.db 是二进制文件，历史上有上传被拒问题）。

## 数据库（扫描历史）独立用法

SQLite 历史库默认**每次扫描自动入库**（`--no-db` 临时关闭），
路径 `~/.stock-valuation-screener/db/scan_history.db`，环境变量 `STOCK_SCREENER_DB_PATH` 可覆盖。

```bash
python scripts/kb_cli.py query --code 600519              # 单股全部命中历史（趋势）
python scripts/kb_cli.py query --date 2026-09-01          # 某日全部命中
python scripts/kb_cli.py query --strategy 1 --min-score 70
python scripts/kb_cli.py compare                          # vs 上一期：新增/消失/连续
python scripts/kb_cli.py track                            # 命中跟踪回顾（验证通过率）
python scripts/kb_cli.py stats                            # 总览（策略分布/常客股）
python scripts/kb_cli.py purge --days 180                 # 清理 180 天前
```

直接用 SQL 也行（表结构见 `scan_store.py` docstring）：
`sqlite3 ~/.stock-valuation-screener/db/scan_history.db "SELECT * FROM stock_hits LIMIT 5"`

## 命中跟踪闭环口径

- 区间收益 = 现价 / 首次命中价 − 1（首次命中价取**第一次**命中日的价格）；
- 距首次命中 ≥ 5 个交易日才下结论（太短不算账）；
- ≥ +5% → 验证达标；≤ −10% → 验证失败（关注是否价值陷阱）；其余 → 观察中；
- ETF（策略⑤）为套利线索，默认排除在统计外（config `knowledge_base.tracking` 三阈值可调）；
- 阈值均可在 `config.yaml → knowledge_base.tracking` 调整。

## 失败隔离与续传

多目标写入时单个目标失败（网络断/凭证过期）只标记该目标，其余照常入库；
控制台/日志会列出失败原因，**修好后重跑 write 即可续传**（已成功的目标因幂等映射不会重复写入）。

## 常见问题

**Q: 重跑 write 会重复写入吗？**
A: 不会。本地类型整文件覆写天然幂等；联网类型按 md5 三态处理（跳过/更新/新建）。

**Q: demo 模式能用知识库吗？**
A: 本地五类（markdown/obsidian/sqlite/json/csv）完全可用；联网类型需要凭证与网络。

**Q: 凭证放哪最安全？**
A: 环境变量（推荐系统级设置）或 `~/.config/ima/` 文件；不要入 git、不要写进 config.yaml。
