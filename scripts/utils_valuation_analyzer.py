#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""估值偏离度分析模块（valuation_analyzer.py）。

v1.3 起：综合计算单只股票的"估值偏离度"，
融合 DCF/PEG/相对估值/历史分位 4 个维度，
输出 0-100 的偏离度评分（越高越被低估）。

设计：
- ValuationDeviation 数据类承载所有分析结果
- compute_valuation_deviation 为主入口
- 每个维度可独立计算，方便策略层复用
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from dataclasses import field
from typing import Any


@dataclass
class ValuationDeviation:
    """单只股票的估值偏离度分析结果。"""
    code: str = ""
    name: str = ""
    industry: str = ""

    # 各维度偏离度（0-100，越高越低估）
    dcf_deviation: float = 0.0      # DCF 内在价值偏离
    peg_deviation: float = 0.0      # PEG 偏离
    relative_pe_deviation: float = 0.0  # 板块内 PE 百分位倒序
    relative_pb_deviation: float = 0.0  # 板块内 PB 百分位倒序
    historical_pe_deviation: float = 0.0  # 历史 PE 百分位倒序
    historical_pb_deviation: float = 0.0  # 历史 PB 百分位倒序
    historical_mcap_deviation: float = 0.0  # 历史市值百分位倒序
    # v1.5 新增量化维度
    pe_zscore: float = 0.0          # 历史 PE 的 Z-score（负=低于均值=低估方向）
    pb_zscore: float = 0.0          # 历史 PB 的 Z-score
    pe_zscore_deviation: float = 0.0   # PE Z-score → 0-100 偏离度
    pb_zscore_deviation: float = 0.0   # PB Z-score → 0-100 偏离度
    ev_ebitda_deviation: float = 0.0   # EV/EBITDA 相对 peers 偏离

    # 综合评分（0-100）
    composite_score: float = 0.0

    # v2.1 量化辅助校验（smart money）
    smart_money_score: float = 0.0      # 聪明钱综合分 0-100（来自 quant_analyzer）
    fund_flow_signal: str = ""          # 主力资金流方向（净流入/净流出/中性）
    quant_suspect: bool = False         # 估值低估但资金面存疑（真低估 vs 主力抛售）

    # 触发逻辑链（人类可读）
    trigger_chain: list[str] = field(default_factory=list)

    # 风险提示
    risk_flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "industry": self.industry,
            "dcf_deviation": round(self.dcf_deviation, 2),
            "peg_deviation": round(self.peg_deviation, 2),
            "relative_pe_deviation": round(self.relative_pe_deviation, 2),
            "relative_pb_deviation": round(self.relative_pb_deviation, 2),
            "historical_pe_deviation": round(self.historical_pe_deviation, 2),
            "historical_pb_deviation": round(self.historical_pb_deviation, 2),
            "historical_mcap_deviation": round(self.historical_mcap_deviation, 2),
            "pe_zscore": round(self.pe_zscore, 2),
            "pb_zscore": round(self.pb_zscore, 2),
            "pe_zscore_deviation": round(self.pe_zscore_deviation, 2),
            "pb_zscore_deviation": round(self.pb_zscore_deviation, 2),
            "ev_ebitda_deviation": round(self.ev_ebitda_deviation, 2),
            "composite_score": round(self.composite_score, 2),
            "smart_money_score": round(self.smart_money_score, 2),
            "fund_flow_signal": self.fund_flow_signal,
            "quant_suspect": self.quant_suspect,
            "trigger_chain": self.trigger_chain,
            "risk_flags": self.risk_flags,
        }


def _safe_ratio(numerator: float, denominator: float) -> float:
    """安全除法，denominator 为 0 时返回 0。"""
    if not denominator or denominator == 0:
        return 0.0
    return numerator / denominator


def _peg(pe: float, growth: float) -> float | None:
    """PEG = PE / 增长率(%)。"""
    if growth is None or growth <= 0:
        return None
    return pe / growth


def _dcf_deviation(intrinsic_margin_pct: float | None) -> tuple[float, str]:
    """DCF 维度偏离度。

    intrinsic_margin_pct: 内在价值相对当前市值的偏离度（正=低估）
    返回 (0-100 偏离度, 触发描述)
    """
    if intrinsic_margin_pct is None:
        return 0.0, ""
    if intrinsic_margin_pct <= 0:
        return 0.0, ""
    # 偏离度 = 内在价值超幅（封顶 100）
    score = min(100.0, intrinsic_margin_pct)
    chain = f"DCF 内在价值高于市值 {intrinsic_margin_pct:.1f}%"
    return score, chain


def _peg_deviation(pe: float, growth: float) -> tuple[float, str]:
    """PEG 维度偏离度。

    PEG < 1 视为低估，越低偏离越大
    返回 (0-100 偏离度, 触发描述)
    """
    peg = _peg(pe, growth)
    if peg is None:
        return 0.0, ""
    if peg >= 2.0:
        return 0.0, ""  # 高估
    if peg >= 1.0:
        return (2.0 - peg) * 20, f"PEG={peg:.2f}（轻度高估 1.0-2.0）"
    # PEG < 1：低估，偏离度与 (1 - peg) 成正比
    score = min(100.0, (1.0 - peg) * 100)
    chain = f"PEG={peg:.2f}（低估 <1）"
    return score, chain


def _relative_deviation(percentile: float) -> float:
    """板块内百分位 → 偏离度。

    percentile: 百分位 0-100（越小越低估）
    返回：0-100 偏离度（百分位倒序）
    """
    if percentile < 0 or percentile > 100:
        return 0.0
    return max(0.0, 100.0 - percentile)


def _historical_deviation(percentile: float) -> float:
    """历史百分位 → 偏离度。"""
    return _relative_deviation(percentile)


def _zscore(series: list[float], current: float) -> float:
    """计算 current 相对 series 的 Z-score（v1.5 新增）。

    Z-score = (current - mean) / std
    负值 = 当前低于历史均值 = 低估方向。
    样本 <2 或 std==0 时返回 0（无法判断）。
    """
    valid = [x for x in series if isinstance(x, (int, float)) and x > 0]
    if len(valid) < 2:
        return 0.0
    mean = sum(valid) / len(valid)
    # v2.1：样本标准差（÷(n-1)）替代总体标准差（÷n），
    # 小样本（如 8-20 个季度点）下 Z-Score 更准确
    var = sum((x - mean) ** 2 for x in valid) / (len(valid) - 1)
    std = math.sqrt(var)
    if std == 0:
        return 0.0
    return (current - mean) / std


def _zscore_deviation(z: float) -> float:
    """Z-score → 0-100 偏离度（v1.5 新增）。

    Z=0（均值处）→ 偏离度 0；Z=-3（深低估）→ 偏离度 100。
    仅负 Z（低估方向）计分，正 Z（高估）返回 0。
    映射：deviation = clamp(-z / 3 * 100, 0, 100)。
    """
    if z >= 0:
        return 0.0
    return max(0.0, min(100.0, -z / 3.0 * 100.0))


def compute_valuation_deviation(
    stock: dict,
    fin: dict,
    history: Any,
    peers: list[dict] | None = None,
    quant: Any = None,
) -> ValuationDeviation:
    """综合计算单只股票的估值偏离度。

    Args:
        stock: 股票基础数据（含 pe_ttm/pb/total_mcap 等）
        fin: 财务数据（含 roe/revenue_yoy/div_yield/intrinsic_margin_pct 等）
        history: 历史序列（dict 或 list 格式）
        peers: 同行业其他股票（含 pe_ttm/pb），用于相对估值
        quant: v2.1 可选量化信号（QuantSignal 或 to_dict()），
               用于「资金面存疑」辅助校验：估值低估但聪明钱评分偏弱时
               标记 quant_suspect，区分真低估 vs 主力抛售的假低估
    """
    dev = ValuationDeviation(
        code=stock.get("code", ""),
        name=stock.get("name", ""),
        industry=stock.get("industry", ""),
    )
    pe = stock.get("pe_ttm", 0) or 0
    pb = stock.get("pb", 0) or 0
    mcap = stock.get("total_mcap", 0) or 0
    growth = (fin.get("revenue_yoy", 0) or 0) if fin else 0
    roe = (fin.get("roe", 0) or 0) if fin else 0

    # 1. DCF 维度
    intrinsic_margin = (fin.get("intrinsic_margin_pct") if fin else None)
    dev.dcf_deviation, chain = _dcf_deviation(intrinsic_margin)
    if chain:
        dev.trigger_chain.append(chain)

    # 2. PEG 维度
    dev.peg_deviation, chain = _peg_deviation(pe, growth)
    if chain:
        dev.trigger_chain.append(chain)

    # 3. 相对估值维度（基于 peers）
    if peers and len(peers) >= 3:
        peer_pes = [p.get("pe_ttm", 0) for p in peers if p.get("pe_ttm", 0) > 0]
        peer_pbs = [p.get("pb", 0) for p in peers if p.get("pb", 0) > 0]
        if peer_pes:
            pe_pct = _calc_percentile(peer_pes, pe)
            dev.relative_pe_deviation = _relative_deviation(pe_pct)
            if pe_pct < 20:
                dev.trigger_chain.append(f"板块内 PE 百分位 {pe_pct:.0f}%（低估）")
        if peer_pbs:
            pb_pct = _calc_percentile(peer_pbs, pb)
            dev.relative_pb_deviation = _relative_deviation(pb_pct)
            if pb_pct < 20:
                dev.trigger_chain.append(f"板块内 PB 百分位 {pb_pct:.0f}%（低估）")

    # 4. 历史分位维度 + v1.5 Z-score 维度
    if history:
        pe_series, pb_series, mcap_series = _extract_history_series(history)
        pe_series = [x for x in pe_series if x > 0]
        pb_series = [x for x in pb_series if x > 0]
        mcap_series = [x for x in mcap_series if x > 0]
        if len(pe_series) >= 8:
            pe_pct = _calc_percentile(pe_series, pe)
            dev.historical_pe_deviation = _historical_deviation(pe_pct)
            if pe_pct < 10:
                dev.trigger_chain.append(f"历史 PE 百分位 {pe_pct:.0f}%（近 5 年最低区间）")
        if len(pb_series) >= 8:
            pb_pct = _calc_percentile(pb_series, pb)
            dev.historical_pb_deviation = _historical_deviation(pb_pct)
            if pb_pct < 10:
                dev.trigger_chain.append(f"历史 PB 百分位 {pb_pct:.0f}%（近 5 年最低区间）")
        if len(mcap_series) >= 8:
            mcap_pct = _calc_percentile(mcap_series, mcap)
            dev.historical_mcap_deviation = _historical_deviation(mcap_pct)
            if mcap_pct < 10:
                dev.trigger_chain.append(f"历史市值百分位 {mcap_pct:.0f}%（近 5 年最低区间）")
        # v1.5：Z-score 统计偏离（与历史分位互补：分位看排名，Z-score 看偏离幅度）
        if len(pe_series) >= 8:
            dev.pe_zscore = _zscore(pe_series, pe)
            dev.pe_zscore_deviation = _zscore_deviation(dev.pe_zscore)
            if dev.pe_zscore < -1.5:
                dev.trigger_chain.append(
                    f"历史 PE Z-score {dev.pe_zscore:.1f}σ（显著低于均值）"
                )
        if len(pb_series) >= 8:
            dev.pb_zscore = _zscore(pb_series, pb)
            dev.pb_zscore_deviation = _zscore_deviation(dev.pb_zscore)
            if dev.pb_zscore < -1.5:
                dev.trigger_chain.append(
                    f"历史 PB Z-score {dev.pb_zscore:.1f}σ（显著低于均值）"
                )

    # 5. v1.5 新增：EV/EBITDA 相对估值维度（若 fin 提供）
    ev_ebitda = (fin.get("ev_ebitda") if fin else None)
    if ev_ebitda and peers and len(peers) >= 3:
        peer_ev = [p.get("ev_ebitda", 0) for p in peers if p.get("ev_ebitda", 0) > 0]
        if peer_ev and ev_ebitda > 0:
            ev_pct = _calc_percentile(peer_ev, ev_ebitda)
            dev.ev_ebitda_deviation = _relative_deviation(ev_pct)
            if ev_pct < 20:
                dev.trigger_chain.append(
                    f"EV/EBITDA {ev_ebitda:.1f} 板块内百分位 {ev_pct:.0f}%（低估）"
                )

    # 6. 综合评分（动态加权平均，v1.5 改进）
    # 基础权重（总和=1.0）：DCF 17 / PEG 7 / rel_pe 11 / rel_pb 7 /
    #   hist_pe 17 / hist_pb 11 / hist_mcap 8 / pe_z 9 / pb_z 6 / ev_ebitda 7
    # 动态归一化：deviation==0（无数据/无信号）的维度不参与加权，
    # 其权重份额自动按比例分摊给有信号的维度（下方 signaled 归一化实现），
    # 避免总分被"无数据"维度稀释。
    base_weights = {
        "dcf": (dev.dcf_deviation, 0.17),
        "peg": (dev.peg_deviation, 0.07),
        "rel_pe": (dev.relative_pe_deviation, 0.11),
        "rel_pb": (dev.relative_pb_deviation, 0.07),
        "hist_pe": (dev.historical_pe_deviation, 0.17),
        "hist_pb": (dev.historical_pb_deviation, 0.11),
        "hist_mcap": (dev.historical_mcap_deviation, 0.08),
        "pe_z": (dev.pe_zscore_deviation, 0.09),
        "pb_z": (dev.pb_zscore_deviation, 0.06),
        "ev_ebitda": (dev.ev_ebitda_deviation, 0.07),
    }

    # 动态归一化：把有信号维度的权重重新归一化到 1.0，
    # score = sum(dev_i * w_i_normalized)，保证 score ∈ [0, 100]。
    signaled = {k: (dev_val, w) for k, (dev_val, w) in base_weights.items() if dev_val > 0}
    total_signaled_weight = sum(w for _, w in signaled.values())
    if total_signaled_weight > 0:
        dev.composite_score = sum(
            dev_val * (w / total_signaled_weight) for dev_val, w in signaled.values()
        )
    else:
        dev.composite_score = 0.0

    # 6. 风险提示
    if pe > 200:
        dev.risk_flags.append(f"PE={pe} 异常高（亏损或题材股）")
    if pb > 20:
        dev.risk_flags.append(f"PB={pb} 异常高")
    if roe < 0:
        dev.risk_flags.append(f"ROE={roe}% 亏损")
    elif roe < 3 and roe > 0:
        dev.risk_flags.append(f"ROE={roe}% 偏低")
    if growth < 0:
        dev.risk_flags.append(f"收入同比 {growth}% 负增长")
    if mcap < 30 * 1e8:
        dev.risk_flags.append(f"市值 {mcap/1e8:.1f}亿 偏小（壳股风险）")

    # 7. v2.1：量化辅助校验（资金面存疑标记）
    # 估值被低估（composite_score 较高）但聪明钱评分明显偏弱/净流出 →
    # 可能是主力抛售的「假低估」，标记 quant_suspect 供报告层提示。
    if quant is not None:
        q_dict = quant.to_dict() if hasattr(quant, "to_dict") else dict(quant)
        dev.smart_money_score = _safe_float(q_dict.get("smart_money_score"))
        dev.fund_flow_signal = str(q_dict.get("flow_signal", "") or "")
        if dev.composite_score >= 40 and 0 < dev.smart_money_score < 40:
            dev.quant_suspect = True
            dev.risk_flags.append(
                f"资金面存疑：估值低估但聪明钱评分 {dev.smart_money_score:.0f} 偏弱"
            )
    return dev


def _safe_float(v: Any, default: float = 0.0) -> float:
    """安全 float 转换（NaN/None 回退 default）。"""
    if v is None:
        return default
    try:
        f = float(v)
        return f if not math.isnan(f) and not math.isinf(f) else default
    except (TypeError, ValueError):
        return default


def _calc_percentile(values: list[float], target: float) -> float:
    """rank-based 百分位。"""
    if not values:
        return 50.0
    sorted_v = sorted(values)
    below = sum(1 for v in sorted_v if v < target)
    equal = sum(1 for v in sorted_v if v == target)
    return (below + 0.5 * equal) / len(sorted_v) * 100


def _extract_history_series(history: Any) -> tuple[list, list, list]:
    """从 history 提取 PE/PB/市值序列（兼容 dict 和 list 两种格式）。"""
    pe_series, pb_series, mcap_series = [], [], []
    if isinstance(history, dict):
        pe_series = history.get("pe_series") or []
        pb_series = history.get("pb_series") or []
        mcap_series = history.get("mcap_series") or []
    elif isinstance(history, list):
        for p in history:
            pe_series.append(p.get("pe", 0))
            pb_series.append(p.get("pb", 0))
            mcap_series.append(p.get("mcap", 0))
    return pe_series, pb_series, mcap_series