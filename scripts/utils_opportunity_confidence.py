#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""机会确定性评分模块（opportunity_confidence.py）。

v1.4 起：基于"多策略命中数 + 各维度一致性 + 偏离度强度"综合评分。

评分维度：
- 命中数加权：1 个策略命中 50 分，2 个 75 分，3 个 90 分，4+ 个 95 分
- 各维度一致性：DCF/PEG/相对/历史 同向 → 加分
- 偏离度强度：composite_score > 60 加分

用途：在 Excel 报告里给用户更直观的"机会强弱"判断。
"""
from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from typing import List


@dataclass
class ConfidenceScore:
    """单只股票的机会确定性评分。"""
    code: str = ""
    name: str = ""
    total_score: float = 0.0            # 总分 0-100
    hit_count: int = 0                  # 命中策略数
    consistency_score: float = 0.0      # 各维度一致性 0-100
    deviation_strength: float = 0.0     # 偏离度强度 0-100
    confidence_level: str = "low"       # low / medium / high / very_high
    factors: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "total_score": round(self.total_score, 1),
            "hit_count": self.hit_count,
            "consistency_score": round(self.consistency_score, 1),
            "deviation_strength": round(self.deviation_strength, 1),
            "confidence_level": self.confidence_level,
            "factors": self.factors,
        }


def _hit_count_score(n: int) -> float:
    """命中数 → 评分。"""
    if n <= 0:
        return 0.0
    if n == 1:
        return 50.0
    if n == 2:
        return 75.0
    if n == 3:
        return 90.0
    return 95.0  # 4+ 个


def _consistency_score(dimensions: dict) -> float:
    """各维度一致性评分。

    Args:
        dimensions: {"dcf": 30, "peg": 0, "rel_pe": 0, "rel_pb": 0, ...}
        返回：100 * (有信号的维度数 / 总维度数)
    """
    if not dimensions:
        return 0.0
    n_signals = sum(1 for v in dimensions.values() if v > 0)
    n_total = len(dimensions)
    if n_total == 0:
        return 0.0
    return 100.0 * n_signals / n_total


def compute_confidence(
    code: str,
    name: str,
    strategies: List[dict],
    deviation: dict | None = None,
    risk: dict | None = None,
) -> ConfidenceScore:
    """综合机会确定性评分。

    Args:
        code: 股票代码
        name: 股票名称
        strategies: 命中的策略列表 [{"strategy_id": 1, "score": 80, ...}, ...]
        deviation: v1.3 综合估值偏离度 dict（含 composite_score / 各维度分）
        risk: v3.2 可选风险评分 dict（含 total_risk）；高风险扣分，最多 -15 分
    """
    score = ConfidenceScore(code=code, name=name)
    score.hit_count = len(strategies)
    score.factors.append(f"命中 {len(strategies)} 个策略")

    # 1. 命中数基础分（最高 95 分）
    hit_score = _hit_count_score(len(strategies))

    # 2. 偏离度强度
    if deviation:
        composite = deviation.get("composite_score", 0)
        score.deviation_strength = composite
        if composite > 0:
            score.factors.append(f"综合偏离度 {composite:.1f}")

    # 3. 各维度一致性（基于 deviation 的子维度）
    consistency = 0.0
    if deviation:
        dims = {
            "dcf": deviation.get("dcf_deviation", 0),
            "peg": deviation.get("peg_deviation", 0),
            "rel_pe": deviation.get("relative_pe_deviation", 0),
            "rel_pb": deviation.get("relative_pb_deviation", 0),
            "hist_pe": deviation.get("historical_pe_deviation", 0),
            "hist_pb": deviation.get("historical_pb_deviation", 0),
            "hist_mcap": deviation.get("historical_mcap_deviation", 0),
        }
        consistency = _consistency_score(dims)
        score.consistency_score = consistency

    # 4. 总分 = 加权综合
    # 命中数 60% + 偏离度强度 30% + 一致性 10%
    score.total_score = round(
        hit_score * 0.6
        + score.deviation_strength * 0.3
        + consistency * 0.1,
        1,
    )

    # 5. v3.2：风险扣分——确定性不等同于「买入把握」，高风险必须扣分
    if isinstance(risk, dict):
        try:
            total_risk = float(risk.get("total_risk") or 0.0)
        except (TypeError, ValueError):
            total_risk = 0.0
        penalty = min(15.0, max(0.0, (total_risk - 40.0) * 0.3))
        if penalty > 0:
            score.total_score = round(max(0.0, score.total_score - penalty), 1)
            score.factors.append(f"风险扣分 -{penalty:.1f}（风险分 {total_risk:.0f}）")

    # 6. 等级
    if score.total_score >= 80:
        score.confidence_level = "very_high"
    elif score.total_score >= 60:
        score.confidence_level = "high"
    elif score.total_score >= 40:
        score.confidence_level = "medium"
    else:
        score.confidence_level = "low"
    return score


def aggregate_confidence(results: List[dict]) -> dict:
    """对全部命中结果汇总确定性评分。

    Args:
        results: 策略命中结果列表，每条含 code/name/strategy_id
    Returns:
        {"total": int, "by_level": {"high": N, ...}, "scores": [ConfidenceScore, ...]}
    """
    by_code: dict[str, list] = {}
    for r in results:
        by_code.setdefault(r["code"], []).append(r)

    scores = []
    for code, items in by_code.items():
        # 找 deviation（v1.3 注入的字段）
        deviation = None
        for it in items:
            if it.get("deviation"):
                deviation = it["deviation"]
                break
        name = items[0].get("name", "")
        # v3.2：命中结果已注入 risk dict，纳入确定性评分做风险扣分
        risk = next((it["risk"] for it in items if it.get("risk")), None)
        scores.append(compute_confidence(code, name, items, deviation, risk))

    # 按总分降序
    scores.sort(key=lambda s: s.total_score, reverse=True)

    by_level: dict[str, int] = {"very_high": 0, "high": 0, "medium": 0, "low": 0}
    for s in scores:
        by_level[s.confidence_level] = by_level.get(s.confidence_level, 0) + 1

    return {
        "total": len(scores),
        "by_level": by_level,
        "scores": [s.to_dict() for s in scores],
    }