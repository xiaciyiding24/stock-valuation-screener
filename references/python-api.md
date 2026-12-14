# Python API 参考

在脚本中复用估值分析能力时的导入方式与函数签名。**全部签名经实测核对。**

> ⚠️ **模块是扁平化的**（`scripts/utils_*.py`，无 `utils/` 包目录）。
> 旧文档中的 `from utils import ...` 会抛 `ModuleNotFoundError: No module named 'utils'`。
> 正确写法是按模块分别导入。

---

## 一、导入路径对照

| 能力 | 正确导入 | 错误写法 |
|---|---|---|
| 综合估值偏离度 | `from utils_valuation_analyzer import compute_valuation_deviation` | ~~`from utils import ...`~~ |
| 风险评分 | `from utils_risk_analyzer import compute_risk_score` | 同上 |
| DCF / DDM | `from utils_dcf_simplified import estimate_intrinsic_value, estimate_intrinsic_ddm` | 同上 |
| 机会确定性 | `from utils_opportunity_confidence import aggregate_confidence` | 同上 |
| 数据校验 | `from utils_data_validator import validate_all` | 同上 |

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))

from utils_valuation_analyzer import compute_valuation_deviation
from utils_risk_analyzer import compute_risk_score
from utils_dcf_simplified import estimate_intrinsic_value, estimate_intrinsic_ddm
from utils_opportunity_confidence import aggregate_confidence
from utils_data_validator import validate_all
```

---

## 二、函数签名

```python
compute_valuation_deviation(
    stock: dict, fin: dict, history: Any,
    peers: list[dict] | None = None, quant: Any = None,
) -> ValuationDeviation

compute_risk_score(
    stock: dict, fin: dict, notices: list | None = None,
) -> RiskScore

estimate_intrinsic_value(
    stock: dict, fin: dict, history: list | dict,
) -> IntrinsicValueEstimate

estimate_intrinsic_ddm(
    stock: dict, fin: dict,
    high_growth_years: int = 5, terminal_growth: float = 0.03, discount_rate: float = 0.1,
) -> IntrinsicValueEstimate

aggregate_confidence(results: list[dict]) -> dict

validate_all(stock: dict, fin: dict, history: Any) -> DataQualityReport
```

---

## 三、返回结构

### `ValuationDeviation`

| 字段 | 含义 |
|---|---|
| `code` / `name` / `industry` | 基础标识 |
| `dcf_deviation` | DCF 内在价值偏离度 |
| `peg_deviation` | PEG 偏离度 |
| `relative_pe_deviation` / `relative_pb_deviation` | 板块内 PE / PB 偏离度 |
| `historical_pe_deviation` / `historical_pb_deviation` / `historical_mcap_deviation` | 历史分位偏离度 |
| `pe_zscore` / `pb_zscore` | PE / PB 的 Z-score（σ）|
| `pe_zscore_deviation` / `pb_zscore_deviation` | Z-score 归一化偏离度 |
| `ev_ebitda_deviation` | EV/EBITDA 相对 peers 偏离度 |
| `composite_score` | **综合偏离度评分（0-100）** |
| `smart_money_score` | 聪明钱综合分 |
| `fund_flow_signal` | 资金流向信号 |
| `quant_suspect` | 资金存疑标记 |
| `trigger_chain` | **触发逻辑链**（自然语言）|
| `risk_flags` | 命中的风险标记 |

### `RiskScore`

| 字段 | 含义 |
|---|---|
| `code` / `name` | 基础标识 |
| `total_risk` | **风险评分（0-100）** |
| `valuation_risk` / `financial_risk` / `liquidity_risk` / `governance_risk` | 估值 / 财务 / 流动性 / 治理四维风险 |
| `risk_factors` | 风险因素列表 |
| `risk_level` | 风险等级 `low` / `medium` / `high` |

### `IntrinsicValueEstimate`

| 字段 | 含义 |
|---|---|
| `code` / `name` | 基础标识 |
| `intrinsic_value` | 内在价值（每股，元）|
| `intrinsic_mcap` | 估算内在市值（元）|
| `current_mcap` | 当前市值（元）|
| `margin_pct` | **内在价值相对当前市值的偏离度（%）** |
| `method` | 估算方法：`"历史PE中位数法"` 或 `"两阶段DDM"` |
| `confidence` | 置信度 `low` / `medium` / `high` |
| `notes` | 计算说明列表 |

---

## 四、用法示例

```python
from utils_valuation_analyzer import compute_valuation_deviation
from utils_risk_analyzer import compute_risk_score
from utils_dcf_simplified import estimate_intrinsic_value, estimate_intrinsic_ddm
from utils_opportunity_confidence import aggregate_confidence
from utils_data_validator import validate_all

# 综合估值偏离度（10 维度动态加权）
deviation = compute_valuation_deviation(stock, fin, history, peers=peers)
print(deviation.composite_score, deviation.trigger_chain)
print(deviation.pe_zscore, deviation.pb_zscore)
print(deviation.ev_ebitda_deviation)

# 风险评分（4 维度）
risk = compute_risk_score(stock, fin, notices)
print(risk.total_risk, risk.risk_level, risk.risk_factors)

# 简化 DCF（历史 PE 中位数法）
iv = estimate_intrinsic_value(stock, fin, history)
print(iv.intrinsic_value, iv.margin_pct, iv.method)   # method == "历史PE中位数法"

# 两阶段 Gordon DDM（适合稳定分红股）
iv_ddm = estimate_intrinsic_ddm(stock, fin)
print(iv_ddm.intrinsic_value, iv_ddm.method)           # method == "两阶段DDM"

# 机会确定性汇总
confidence = aggregate_confidence(results)
print(confidence["by_level"])   # {"very_high": N, "high": N, "medium": N, "low": N}

# 数据校验
report = validate_all(stock, fin, history)
print(report.warnings, report.abnormal_values)
```

---

## 五、综合偏离度动态权重（v1.5）

缺失维度（无数据 → deviation=0）的权重按比例分摊到有信号维度：

| 维度 | 基础权重 | 说明 |
|---|---|---|
| DCF 内在价值 | 0.17 | 历史 PE 中位数法 / 两阶段 DDM |
| PEG | 0.07 | PE / 增长率 |
| 板块内 PE 百分位 | 0.11 | 相对估值 |
| 板块内 PB 百分位 | 0.07 | 相对估值 |
| 历史 PE 百分位 | 0.17 | 历史分位 |
| 历史 PB 百分位 | 0.11 | 历史分位 |
| 历史市值百分位 | 0.08 | 历史分位 |
| PE Z-score | 0.09 | 统计偏离（σ）|
| PB Z-score | 0.06 | 统计偏离（σ）|
| EV/EBITDA | 0.07 | 相对 peers（有数据才计入）|

样例输出：

```
| 代码  | 名称    | 综合偏离度 | 风险等级 | 触发逻辑链 |
|-------|---------|-----------|---------|-----------|
| 000001 | 测试银行 | 65.5      | low     | DCF 内在价值高于市值 30.0% | 历史 PE 百分位 5% |
```

---

## 六、相关文件

- `scripts/utils_valuation_analyzer.py`
- `scripts/utils_risk_analyzer.py`
- `scripts/utils_dcf_simplified.py`
- `scripts/utils_opportunity_confidence.py`
- `scripts/utils_data_validator.py`
- `scripts/utils_quant_analyzer.py` — 量化信号（资金流/动量/聪明钱/融资融券）
- `scripts/utils_portfolio_aggregator.py` — 组合聚合（HHI/加权偏离/健康度）
- `scripts/utils_data_quality.py` — 数据质量评估（A/B/C/D 等级）
- `scripts/utils_anomaly_monitor.py` — 底部异动 + 资金监控
- `scripts/utils_signal_tracker.py` — 命中跟踪闭环
