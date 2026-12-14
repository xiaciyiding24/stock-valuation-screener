# 数据源对比

## 推荐：akshare（默认）

**优势**：
- ✅ 免费，无需 API Key
- ✅ A 股数据最全（行情/财务/公告/股东/行业）
- ✅ 持续更新，社区活跃
- ✅ 单 Python 包即可搞定

**常用接口**：

| 接口 | 用途 |
|---|---|
| `stock_zh_a_spot_em()` | 全市场实时行情（含 PE/PB/市值） |
| `stock_financial_abstract(symbol)` | 财务摘要（ROE/增速/净利/毛利率/经营现金流/负债率等，v2.1 补全提取） |
| `stock_financial_analysis_indicator(symbol)` | 财务分析指标（v2.1：EV/EBITDA 等） |
| `stock_dividend_history_em(symbol)` | 分红历史 |
| `stock_a_indicator_lg(symbol)` | 历史 PE/PB 序列 |
| `stock_notice_report(symbol)` | 公告列表 |
| `stock_board_industry_name_em()` | 行业列表（v2.1 起同时提取 涨跌幅/换手率/涨跌家数/领涨股 热度字段） |
| `stock_board_industry_cons_em(symbol)` | 行业成分股 |
| `stock_sector_fund_flow_rank(indicator="今日", sector_type="行业资金流")` | 行业资金流向（v2.1：主力/超大单/大单净流入） |
| `stock_individual_fund_flow(stock=code)` | 个股资金流向（v2.1：近 100 交易日主力/超大单/大单净流入） |

**安装**：
```bash
pip install akshare
```

## 备选 1：baostock

**优势**：
- 免费，历史 K 线数据稳定
- 通过 `baostock` 包调用

**劣势**：
- ❌ 财务数据较少
- ❌ 公告数据缺失

**适合**：仅需历史 K 线和基础行情时

## 备选 2：tushare pro

**优势**：
- 数据质量最高
- 财务数据完整

**劣势**：
- ❌ 需注册 + token（每日限制）
- ❌ 部分接口按积分收费

**适合**：有 token 的专业用户

## 备选 3：东方财富 / 同花顺 爬虫

**优势**：
- 实时性最强
- 数据最全

**劣势**：
- ❌ 违反 ToS（用户协议）
- ❌ 反爬措施严格
- ❌ 维护成本高

**不推荐**：合规风险高

## 数据延迟与可靠性

| 数据类型 | 延迟 | 可靠性 |
|---|---|---|
| 实时行情 | 15:00 收盘 | ✅ 高 |
| 日 K 线 | T+1 | ✅ 高 |
| 季报/年报 | 公告后 1-2 天 | ✅ 高（已审计） |
| 历史 PE/PB | T+1 | �️ 中（按收盘价计算） |
| 公告原文 | T+0 | �️ 中（偶发延迟） |
| 行业分类 | 季度更新 | ⚠️ 中（边界模糊） |

## 数据质量保证

本 skill 的容错策略：
1. **单股失败不影响其他**：每只股票的财务/历史/公告单独 try/except
2. **数据缺失跳过**：样本不足（< min_samples）的股票不参与历史分位判定
3. **降级返回空**：网络异常时返回空数据，由上层判断是否继续
4. **多次重试**：akshare 偶发超时，配置 retry: 3
5. **候选键容错**（v1.3+）：所有字段名用 `_pick()` 候选键策略，兼容 akshare 多版本字段差异
6. **板块热度缓存**（v2.1）：`stock_board_industry_name_em()` 结果缓存，避免重复请求
7. **统计精度**（v2.1）：Z-Score 用样本标准差（÷(n-1)），小样本板块更准确

> ⚠️ **北向资金**：沪深港通（北向）净流入数据自 2024 年起交易所停止实时披露，
> 本工具不依赖该数据源。资金面信号以「主力/超大单/大单净流入」为主。

## 真实模式配置

`config.yaml`：
```yaml
data_source:
  backend: akshare  # 切换数据源
  retry: 3
  timeout: 10
```

切换数据源只需修改 `scripts/data_fetcher.py` 的 `fetch_*_akshare` 方法，实现相同接口即可。
