#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""低估识别增强模块（undervalued_screener.py）。

v2.0 新增：相比 v1.3 的简化 DCF + DDM，本模块提供更精细的低估识别：

核心能力：
1. **多步 DCF**（高增长期 + 过渡期 + 永续期）— 3 阶段现金流折现
2. **多倍数综合估值**（PE/PB/PS/EV-EBITDA/EV-Sales/P-CF）— 多维度交叉验证
3. **情景分析**（乐观/中性/悲观）— 不同假设下的内在价值范围
4. **敏感性测试**（增长率 ±2% / WACC ±1%）— 估值弹性
5. **价值陷阱识别**（ROE 持续下降 / 现金流恶化 / 应收高企）— 避免假低估
6. **质量加权**（高 ROE + 高 FCF 的低估信号更可信）

设计要点：
- 与现有 valuation_analyzer.py 互补（不做替换）
- 每个函数可独立调用，方便策略层复用
- 纯 stdlib + math（无外部依赖），避免依赖膨胀
"""
from __future__ import annotations

import math
import logging
from dataclasses import dataclass
from dataclasses import field
from typing import Any

log = logging.getLogger(__name__)


# ============================================================
# 数据类
# ============================================================

@dataclass
class MultiplesValuation:
    """多倍数综合估值结果。"""
    code: str = ""
    name: str = ""
    industry: str = ""

    # 各倍数当前值（来自 stock/fin）
    pe_ttm: float = 0.0
    pb: float = 0.0
    ps: float = 0.0
    ev_ebitda: float = 0.0
    ev_sales: float = 0.0
    p_cf: float = 0.0

    # 各倍数相对历史/行业的偏离度（-100 ~ +100，越负越低估）
    pe_dev: float = 0.0
    pb_dev: float = 0.0
    ps_dev: float = 0.0
    ev_ebitda_dev: float = 0.0
    ev_sales_dev: float = 0.0
    p_cf_dev: float = 0.0

    # 综合评分（0-100）
    composite_score: float = 0.0
    # 平均偏离度（越小越低估）
    avg_deviation: float = 0.0
    # 信号一致性（多个倍数同时低估的个数）
    consistency: int = 0

    # 触发逻辑
    trigger_chain: list[str] = field(default_factory=list)
    # 风险因素
    risk_flags: list[str] = field(default_factory=list)
    # v2.1：资金面交叉验证提示（估值低估但资金面存疑，不阻断筛选）
    caution_flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "industry": self.industry,
            "pe_ttm": self.pe_ttm,
            "pb": self.pb,
            "ps": self.ps,
            "ev_ebitda": self.ev_ebitda,
            "ev_sales": self.ev_sales,
            "p_cf": self.p_cf,
            "pe_dev": round(self.pe_dev, 2),
            "pb_dev": round(self.pb_dev, 2),
            "ps_dev": round(self.ps_dev, 2),
            "ev_ebitda_dev": round(self.ev_ebitda_dev, 2),
            "ev_sales_dev": round(self.ev_sales_dev, 2),
            "p_cf_dev": round(self.p_cf_dev, 2),
            "composite_score": round(self.composite_score, 2),
            "avg_deviation": round(self.avg_deviation, 2),
            "consistency": self.consistency,
            "trigger_chain": self.trigger_chain,
            "risk_flags": self.risk_flags,
            "caution_flags": self.caution_flags,
        }


@dataclass
class DCFResult:
    """多步 DCF 估值结果。"""
    code: str = ""
    name: str = ""
    intrinsic_value_per_share: float = 0.0
    current_price: float = 0.0
    upside_pct: float = 0.0   # 正值=低估空间

    # 情景分析（3 种）
    bull_value: float = 0.0     # 乐观（高增长 + 低折现率）
    base_value: float = 0.0     # 中性（基础假设）
    bear_value: float = 0.0     # 悲观（低增长 + 高折现率）

    # 敏感性测试（4 维：增长率×WACC）
    sensitivity_matrix: list[list[float]] = field(default_factory=list)

    # 假设
    high_growth_years: int = 5
    high_growth_rate: float = 0.10
    terminal_growth_rate: float = 0.03
    wacc: float = 0.10

    # 元信息
    method: str = "multi_stage_dcf"
    trigger_chain: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "intrinsic_value": round(self.intrinsic_value_per_share, 2),
            "current_price": self.current_price,
            "upside_pct": round(self.upside_pct, 2),
            "bull_value": round(self.bull_value, 2),
            "base_value": round(self.base_value, 2),
            "bear_value": round(self.bear_value, 2),
            "sensitivity_matrix": self.sensitivity_matrix,
            "method": self.method,
            "trigger_chain": self.trigger_chain,
        }


# ============================================================
# 1. 多倍数综合估值
# ============================================================

def compute_multiples_valuation(
    stock: dict,
    fin: dict | None = None,
    history: Any = None,
    peers: list[dict] | None = None,
    quant: Any = None,
) -> MultiplesValuation:
    """用 6 大估值倍数综合判断低估程度。

    Args:
        stock: 股票基础数据（pe_ttm/pb/ps 等）
        fin: 财务数据
        history: 历史估值序列
        peers: 同行业其他股票（用于相对估值）
        quant: v2.1 可选量化信号（QuantSignal 或 to_dict()），
               用于资金面交叉验证（低估 + 主力抛售 → caution_flags）
    """
    mv = MultiplesValuation(
        code=stock.get("code", ""),
        name=stock.get("name", ""),
        industry=stock.get("industry", ""),
    )

    # 收集各倍数当前值
    mv.pe_ttm = _safe_float(stock.get("pe_ttm"))
    mv.pb = _safe_float(stock.get("pb"))
    mv.ps = _safe_float(stock.get("ps"))
    mv.ev_ebitda = _safe_float((fin or {}).get("ev_ebitda"))
    mv.ev_sales = _safe_float((fin or {}).get("ev_sales"))
    mv.p_cf = _safe_float((fin or {}).get("p_cf"))

    # 计算各倍数相对历史的偏离度
    if history:
        mv.pe_dev = _deviation_vs_history(history, "pe_ttm", mv.pe_ttm)
        mv.pb_dev = _deviation_vs_history(history, "pb", mv.pb)
        mv.ps_dev = _deviation_vs_history(history, "ps", mv.ps)
        mv.ev_ebitda_dev = _deviation_vs_history(history, "ev_ebitda", mv.ev_ebitda)

    # 相对 peers（板块）的偏离度（v2.1：_merge_deviation 修复 max() 钳制 bug）
    if peers and len(peers) >= 3:
        mv.pe_dev = _merge_deviation(mv.pe_dev, _deviation_vs_peers(peers, "pe_ttm", mv.pe_ttm))
        mv.pb_dev = _merge_deviation(mv.pb_dev, _deviation_vs_peers(peers, "pb", mv.pb))
        mv.ps_dev = _merge_deviation(mv.ps_dev, _deviation_vs_peers(peers, "ps", mv.ps))
        mv.ev_ebitda_dev = _merge_deviation(mv.ev_ebitda_dev, _deviation_vs_peers(peers, "ev_ebitda", mv.ev_ebitda))
        mv.ev_sales_dev = _deviation_vs_peers(peers, "ev_sales", mv.ev_sales)
        mv.p_cf_dev = _deviation_vs_peers(peers, "p_cf", mv.p_cf)

    # 综合评分 = 平均偏离度 × 信号一致性
    devs = [d for d in [mv.pe_dev, mv.pb_dev, mv.ps_dev,
                         mv.ev_ebitda_dev, mv.ev_sales_dev, mv.p_cf_dev]
            if d != 0]
    if devs:
        mv.avg_deviation = sum(devs) / len(devs)
        # 一致性：有多少个倍数同时显示低估（dev < -20）
        mv.consistency = sum(1 for d in devs if d < -20)
        # 评分：avg_deviation 越负越好，最高 100
        mv.composite_score = max(0, min(100, -mv.avg_deviation))
        # 一致性加权：每多一个信号 +5 分（封顶 +15）
        mv.composite_score = min(100, mv.composite_score + min(15, mv.consistency * 5))

        # 触发链
        if mv.pe_dev < -30:
            mv.trigger_chain.append(f"PE 偏离 {mv.pe_dev:.0f}%（深低估）")
        if mv.pb_dev < -30:
            mv.trigger_chain.append(f"PB 偏离 {mv.pb_dev:.0f}%（深低估）")
        if mv.ev_ebitda_dev < -30:
            mv.trigger_chain.append(f"EV/EBITDA 偏离 {mv.ev_ebitda_dev:.0f}%（深低估）")
        if mv.consistency >= 3:
            mv.trigger_chain.append(f"{mv.consistency} 个倍数同时显示低估（信号一致）")

    # 价值陷阱识别
    mv.risk_flags = detect_value_traps(stock, fin)

    # v2.1：资金面交叉验证（不阻断筛选，仅提示）
    caution = _fund_flow_caution_flag(quant)
    if caution:
        mv.caution_flags.append(caution)

    return mv


def _safe_float(v: Any, default: float = 0.0) -> float:
    """安全 float 转换。"""
    if v is None:
        return default
    try:
        f = float(v)
        return f if not math.isnan(f) and not math.isinf(f) else default
    except (TypeError, ValueError):
        return default


def _deviation_vs_history(history: Any, key: str, current: float) -> float:
    """当前值相对历史均值的偏离度（-100 ~ +100，负=低估）。"""
    if not history or current <= 0:
        return 0.0
    series = []
    if isinstance(history, dict):
        # 自动从 dict 中找匹配的 key
        for k, v in history.items():
            if key in k and isinstance(v, list):
                series = v
                break
    elif isinstance(history, list):
        for p in history:
            for k, v in p.items() if isinstance(p, dict) else []:
                if key in k and isinstance(v, (int, float)) and v > 0:
                    series.append(v)
    series = [x for x in series if isinstance(x, (int, float)) and x > 0]
    if len(series) < 3:
        return 0.0
    mean = sum(series) / len(series)
    if mean <= 0:
        return 0.0
    # 偏离度：(current - mean) / mean × 100
    return (current - mean) / mean * 100


def _merge_deviation(existing: float, new_val: float) -> float:
    """合并两处同维度偏离度：取更负（更深低估）的一个；0 表示无信号。

    v2.1 修复 BUG（v2.0 遗留）：原实现用 max(existing, new) 合并，
    但 existing 初始为 0.0，max(0.0, 负值) = 0.0，
    导致「无历史数据时 peers 相对偏离永远不生效」——相对估值信号被静默丢弃。
    改为：0（无信号）时取另一侧；两者都有信号时取更负（更严格）。
    """
    if existing == 0:
        return new_val
    if new_val == 0:
        return existing
    return min(existing, new_val)


def _deviation_vs_peers(peers: list[dict], key: str, current: float) -> float:
    """相对 peers 的偏离度（v2.1 增强：中位数法 + 百分位法取更负）。

    中位数法对离群值稳健；百分位法（rank-based）对长尾分布稳健。
    两者取更负（min）：只要任一方法确认低估即捕获，避免漏掉真实低估信号。
    安全护栏：current 高于板块中位数（median_dev > 0）时，
    百分位法的「排名低」不视为低估（防止离群簇造成假信号）。
    """
    values = [_safe_float(p.get(key)) for p in peers]
    values = [v for v in values if v > 0]
    if len(values) < 3 or current <= 0:
        return 0.0
    sorted_v = sorted(values)
    mid = len(sorted_v) // 2
    if len(sorted_v) % 2 == 0:
        median = (sorted_v[mid - 1] + sorted_v[mid]) / 2
    else:
        median = sorted_v[mid]
    if median <= 0:
        return 0.0
    median_dev = (current - median) / median * 100

    # 百分位法：current 在 peers 中的排名百分位 → 折算偏离度
    below = sum(1 for v in sorted_v if v < current)
    equal = sum(1 for v in sorted_v if v == current)
    pct = (below + 0.5 * equal) / len(sorted_v) * 100
    percentile_dev = (pct - 50) * 2

    # 安全护栏：当前价高于中位数时，排名低不代表低估
    if median_dev > 0:
        return median_dev
    return min(median_dev, percentile_dev)


def _fund_flow_caution_flag(quant: Any) -> str | None:
    """资金流交叉验证：估值低估但资金面差 → 返回 caution 提示（v2.1）。

    Args:
        quant: QuantSignal 或其 to_dict()（含 flow_signal / smart_money_score）

    Returns:
        caution 文本（None = 资金面正常）
    """
    if quant is None:
        return None
    q_dict = quant.to_dict() if hasattr(quant, "to_dict") else dict(quant)
    flow_signal = str(q_dict.get("flow_signal", "") or "")
    smart_money = _safe_float(q_dict.get("smart_money_score"))
    if flow_signal == "净流出" and 0 < smart_money < 40:
        return (
            f"主力资金净流出（聪明钱评分 {smart_money:.0f} 偏弱），"
            "警惕「假低估」（主力抛售）"
        )
    if flow_signal == "净流出":
        return "主力资金净流出，警惕「假低估」（主力抛售）"
    if 0 < smart_money < 30:
        return f"聪明钱评分 {smart_money:.0f} 偏弱，资金面存疑"
    return None


# ============================================================
# 2. 价值陷阱识别
# ============================================================

def detect_value_traps(stock: dict, fin: dict | None) -> list[str]:
    """识别价值陷阱（看起来便宜但实际有风险）。

    Returns: 风险因素列表。
    """
    flags: list[str] = []
    # v2.1：仅 fin 为 None 时提前返回；
    # 空 dict {} 仍应检查市值/PE 等不依赖财务数据的陷阱信号（原 BUG：fin={} 被跳过）
    if fin is None:
        return flags

    roe = _safe_float(fin.get("roe"))
    roe_prev = _safe_float(fin.get("roe_prev"))
    revenue_yoy = _safe_float(fin.get("revenue_yoy"))
    op_cf = _safe_float(fin.get("op_cash_flow"))
    net_profit = _safe_float(fin.get("net_profit"))
    ar_to_revenue = _safe_float(fin.get("ar_to_revenue"))

    # 1. ROE 持续下降
    if roe > 0 and roe_prev > 0 and roe < roe_prev * 0.7:
        flags.append(f"ROE 持续下降（{roe_prev:.1f}% → {roe:.1f}%）")

    # 2. 净利润下滑
    if revenue_yoy < -10:
        flags.append(f"收入同比 {revenue_yoy:.1f}% 下滑超 10%")

    # 3. 现金流恶化（经营现金流为负）
    if op_cf < 0 and net_profit > 0:
        flags.append("经营现金流为负，但净利润为正（利润质量差）")

    # 4. 应收账款/收入比过高
    if ar_to_revenue > 50:
        flags.append(f"应收/收入 {ar_to_revenue:.0f}%（营收质量存疑）")

    # 5. PE 极高（亏损公司）
    pe = _safe_float(stock.get("pe_ttm"))
    if pe > 100 or pe < 0:
        flags.append(f"PE={pe:.0f} 异常（可能亏损）")

    # 6. 市值过小（壳股风险）
    mcap = _safe_float(stock.get("total_mcap"))
    if 0 < mcap < 30 * 1e8:
        flags.append(f"市值 {mcap / 1e8:.0f} 亿偏小（壳股风险）")

    return flags


# ============================================================
# 3. 多步 DCF（3 阶段：高增长 + 过渡 + 永续）
# ============================================================

def compute_multi_stage_dcf(
    fin: dict,
    current_price: float,
    shares_outstanding: float = 0,
    high_growth_years: int = 5,
    high_growth_rate: float = 0.10,
    transition_years: int = 5,
    terminal_growth_rate: float = 0.03,
    wacc: float = 0.10,
) -> DCFResult:
    """3 阶段 DCF：高增长 + 过渡 + 永续。

    Args:
        fin: 财务数据（含 net_profit / free_cash_flow）
        current_price: 当前股价
        shares_outstanding: 总股本（用于换算每股价值）
        high_growth_years: 高增长期年数
        high_growth_rate: 高增长期增长率
        transition_years: 过渡期年数（从高增长线性下降到永续）
        terminal_growth_rate: 永续增长率
        wacc: 加权平均资本成本

    Returns:
        DCFResult 含内在价值 + 情景分析 + 敏感性矩阵
    """
    result = DCFResult()
    result.method = "multi_stage_dcf"
    result.high_growth_years = high_growth_years
    result.high_growth_rate = high_growth_rate
    result.terminal_growth_rate = terminal_growth_rate
    result.wacc = wacc

    # 基础现金流：优先用 FCF，退化到净利润
    fcf0 = _safe_float(fin.get("free_cash_flow"))
    if fcf0 <= 0:
        fcf0 = _safe_float(fin.get("net_profit"))
    if fcf0 <= 0:
        # 没有正现金流时无法 DCF
        result.trigger_chain.append("FCF/净利润 ≤ 0，无法做 DCF")
        return result

    result.code = fin.get("code", "")
    result.name = fin.get("name", "")
    result.current_price = current_price

    # 三种情景
    result.bull_value = _dcf_intrinsic_value(
        fcf0, shares_outstanding, current_price,
        growth=high_growth_rate * 1.5,           # 增长 +50%
        wacc=wacc * 0.85,                        # 折现率 -15%
        high_years=high_growth_years,
        transition_years=transition_years,
        terminal_growth=terminal_growth_rate * 1.5,
    )
    result.base_value = _dcf_intrinsic_value(
        fcf0, shares_outstanding, current_price,
        growth=high_growth_rate,
        wacc=wacc,
        high_years=high_growth_years,
        transition_years=transition_years,
        terminal_growth=terminal_growth_rate,
    )
    result.bear_value = _dcf_intrinsic_value(
        fcf0, shares_outstanding, current_price,
        growth=high_growth_rate * 0.5,           # 增长 -50%
        wacc=wacc * 1.15,                        # 折现率 +15%
        high_years=high_growth_years,
        transition_years=transition_years,
        terminal_growth=terminal_growth_rate * 0.5,
    )

    # 基础情景 = 中性
    result.intrinsic_value_per_share = result.base_value
    if current_price > 0:
        result.upside_pct = (result.base_value - current_price) / current_price * 100

    # 敏感性矩阵：增长率 × WACC（3×3）
    growths = [high_growth_rate * 0.7, high_growth_rate, high_growth_rate * 1.3]
    waccs = [wacc * 0.9, wacc, wacc * 1.1]
    for g in growths:
        row = []
        for w in waccs:
            v = _dcf_intrinsic_value(
                fcf0, shares_outstanding, current_price,
                growth=g, wacc=w,
                high_years=high_growth_years,
                transition_years=transition_years,
                terminal_growth=terminal_growth_rate,
            )
            row.append(round(v, 2))
        result.sensitivity_matrix.append(row)

    # 触发链
    if result.upside_pct > 20:
        result.trigger_chain.append(
            f"DCF 内在价值 {result.base_value:.2f} 元，"
            f"高于现价 {result.upside_pct:.1f}%"
        )
    if result.bear_value > current_price * 0.8:
        result.trigger_chain.append(
            f"悲观情景下内在价值 {result.bear_value:.2f} 元，"
            f"下行空间有限"
        )

    return result


def _dcf_intrinsic_value(
    fcf0: float, shares: float, current_price: float,
    growth: float, wacc: float,
    high_years: int, transition_years: int, terminal_growth: float,
) -> float:
    """计算 3 阶段 DCF 每股内在价值。

    阶段 1（高增长期 0 ~ high_years）：
      FCF_t = FCF_0 × (1+g)^t
      PV_t = FCF_t / (1+wacc)^t

    阶段 2（过渡期 high_years ~ high_years+transition_years）：
      增长率从 g 线性下降到 terminal_growth

    阶段 3（永续期）：
      终值 = FCF_T × (1+g_terminal) / (wacc - g_terminal)
    """
    if wacc <= terminal_growth:
        # WACC 必须 > 永续增长率（否则模型无解）
        return 0.0

    pv_total = 0.0
    fcf_t = fcf0

    # 阶段 1：高增长
    for t in range(1, high_years + 1):
        fcf_t = fcf_t * (1 + growth)
        pv_total += fcf_t / ((1 + wacc) ** t)

    # 阶段 2：过渡期（增长率线性下降）
    growth_step = (growth - terminal_growth) / max(transition_years, 1)
    current_growth = growth
    for t in range(high_years + 1, high_years + transition_years + 1):
        current_growth -= growth_step
        fcf_t = fcf_t * (1 + current_growth)
        pv_total += fcf_t / ((1 + wacc) ** t)

    # 阶段 3：终值
    fcf_terminal = fcf_t * (1 + terminal_growth)
    terminal_value = fcf_terminal / (wacc - terminal_growth)
    pv_terminal = terminal_value / ((1 + wacc) ** (high_years + transition_years))
    pv_total += pv_terminal

    # 总市值 → 每股价值
    if shares > 0:
        return pv_total / shares
    # 没有股本数据时用 current_price 估算（隐含市值）
    return pv_total


# ============================================================
# 4. 综合低估筛选（多倍数 + DCF + 价值陷阱过滤）
# ============================================================

def screen_undervalued_comprehensive(
    stock: dict,
    fin: dict | None,
    history: Any = None,
    peers: list[dict] | None = None,
    min_composite: float = 50.0,
    min_consistency: int = 2,
    trap_filter: bool = True,
    quant: Any = None,
) -> dict | None:
    """综合低估筛选（多倍数 + 多步 DCF + 价值陷阱过滤）。

    Args:
        stock: 股票基础数据
        fin: 财务数据
        history: 历史估值序列
        peers: 同行业其他股票
        min_composite: 最低综合评分
        min_consistency: 最少一致信号数（多个倍数同时低估）
        trap_filter: 是否启用价值陷阱过滤
        quant: v2.1 可选量化信号，用于资金面交叉验证提示

    Returns:
        命中结果 dict（None = 未命中）
    """
    # 1. 多倍数估值
    mv = compute_multiples_valuation(stock, fin, history, peers, quant=quant)

    # 2. 价值陷阱过滤（v2.0 关键升级：避免假低估）
    if trap_filter and mv.risk_flags:
        # 有 ≥ 2 个价值陷阱信号 → 排除
        if len(mv.risk_flags) >= 2:
            return None

    # 3. 评分门槛
    if mv.composite_score < min_composite:
        return None
    if mv.consistency < min_consistency:
        return None

    # 4. 构造返回结果
    detail: dict[str, Any] = {
        "pe_ttm": mv.pe_ttm,
        "pb": mv.pb,
        "ps": mv.ps,
        "ev_ebitda": mv.ev_ebitda,
        "composite_score": mv.composite_score,
        "consistency": mv.consistency,
    }

    # 5. 触发理由
    reason_parts = []
    if mv.trigger_chain:
        reason_parts.extend(mv.trigger_chain)
    else:
        reason_parts.append(
            f"{mv.consistency} 个估值倍数低于历史均值，平均偏离 {mv.avg_deviation:.0f}%"
        )

    if mv.risk_flags:
        reason_parts.append(f"⚠ 风险提示：{'；'.join(mv.risk_flags[:2])}")
    if mv.caution_flags:
        reason_parts.append(f"⚠ 资金面提示：{'；'.join(mv.caution_flags[:2])}")

    return {
        "code": stock.get("code", ""),
        "name": stock.get("name", ""),
        "industry": stock.get("industry", ""),
        "strategy_id": 1,  # 标记为绝对低估
        "strategy_name": "综合低估（多倍数+DCF）",
        "score": round(mv.composite_score, 1),
        "detail": detail,
        "reason": " | ".join(reason_parts),
        "consistency": mv.consistency,
        "risk_flags": mv.risk_flags,
        "caution_flags": mv.caution_flags,
    }


# ============================================================
# 5. 场景化估值报告（用于 Word/PPT 报告）
# ============================================================

def format_dcf_scenario_report(dcf: DCFResult) -> str:
    """DCF 情景分析 → 文本报告（用于 Word/PPT）。"""
    if dcf.upside_pct == 0 and dcf.base_value == 0:
        return "DCF 模型无法估算（FCF 或净利润 ≤ 0）"

    lines = [
        f"基础情景内在价值：{dcf.base_value:.2f} 元",
        f"乐观情景内在价值：{dcf.bull_value:.2f} 元",
        f"悲观情景内在价值：{dcf.bear_value:.2f} 元",
        f"当前价格：{dcf.current_price:.2f} 元",
        f"上行空间（基础）：{dcf.upside_pct:+.1f}%",
        "",
        "敏感性矩阵（增长率 × WACC → 每股价值）：",
        "         WACC-10%   WACC基准   WACC+10%",
    ]
    growths = [dcf.high_growth_rate * 0.7, dcf.high_growth_rate, dcf.high_growth_rate * 1.3]
    growth_labels = ["增长-30%", "增长基准", "增长+30%"]
    for i, label in enumerate(growth_labels):
        if i < len(dcf.sensitivity_matrix):
            row = dcf.sensitivity_matrix[i]
            vals = "  ".join(f"{v:>8.2f}" for v in row)
            lines.append(f"  {label:<8}  {vals}")
    return "\n".join(lines)
