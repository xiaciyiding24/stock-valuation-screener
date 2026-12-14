#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""组合聚合分析（portfolio_aggregator.py）。

v2.2 新增：把单股命中列表聚合为组合视角的多维度分析。

核心能力：
1. **行业集中度**（HHI 指数）—— 衡量组合是否过度集中于少数行业
2. **加权综合偏离度** —— 按市值加权计算组合层面综合分
3. **加权风险评分** —— 组合层面风险预算
4. **行业分布对比** —— 组合 vs 全市场行业的偏离
5. **估值-质量分层** —— 命中股按估值/质量分层的健康度
6. **多元化建议** —— 基于上述指标给出"组合健康度"标签

设计要点：
- 纯 stdlib + math（无外部依赖）
- 与估值分析/风险评分模块解耦，输入仅为命中结果 + universe
- 容错：单股数据缺失时按中性处理，不阻断主流程
"""
from __future__ import annotations

import logging
import math
from collections import Counter
from dataclasses import dataclass
from dataclasses import field
from typing import Any

log = logging.getLogger(__name__)


# ============================================================
# 数据类
# ============================================================

@dataclass
class PortfolioSummary:
    """组合聚合分析结果。"""
    total_hits: int = 0
    unique_industries: int = 0
    unique_codes: int = 0

    industry_distribution: dict[str, int] = field(default_factory=dict)
    hhi_index: float = 0.0
    concentration_level: str = ""

    weighted_composite_score: float = 0.0
    avg_composite_score: float = 0.0
    score_median: float = 0.0

    weighted_risk_score: float = 0.0
    avg_risk_score: float = 0.0
    risk_median: float = 0.0
    high_risk_count: int = 0

    high_pe_count: int = 0
    low_pe_count: int = 0
    high_pb_count: int = 0
    negative_roe_count: int = 0

    smart_money_avg: float = 50.0
    smart_money_strong_count: int = 0
    outflow_suspect_count: int = 0

    alerts: list[str] = field(default_factory=list)

    health_score: float = 0.0
    health_level: str = ""

    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "total_hits": self.total_hits,
            "unique_industries": self.unique_industries,
            "unique_codes": self.unique_codes,
            "industry_distribution": self.industry_distribution,
            "hhi_index": round(self.hhi_index, 1),
            "concentration_level": self.concentration_level,
            "weighted_composite_score": round(self.weighted_composite_score, 2),
            "avg_composite_score": round(self.avg_composite_score, 2),
            "score_median": round(self.score_median, 2),
            "weighted_risk_score": round(self.weighted_risk_score, 2),
            "avg_risk_score": round(self.avg_risk_score, 2),
            "risk_median": round(self.risk_median, 2),
            "high_risk_count": self.high_risk_count,
            "high_pe_count": self.high_pe_count,
            "low_pe_count": self.low_pe_count,
            "high_pb_count": self.high_pb_count,
            "negative_roe_count": self.negative_roe_count,
            "smart_money_avg": round(self.smart_money_avg, 2),
            "smart_money_strong_count": self.smart_money_strong_count,
            "outflow_suspect_count": self.outflow_suspect_count,
            "alerts": self.alerts,
            "health_score": round(self.health_score, 1),
            "health_level": self.health_level,
            "notes": self.notes,
        }


# ============================================================
# 1. 行业集中度（HHI）
# ============================================================

def compute_hhi(distribution: dict[str, int]) -> float:
    """计算 HHI（Herfindahl-Hirschman Index）。

    HHI = Σ(份额%)² × 10000
    - HHI < 1500：竞争性（分散）
    - 1500-2500：中度集中
    - > 2500：高度集中
    """
    total = sum(distribution.values())
    if total <= 0:
        return 0.0
    hhi = sum((count / total) * 100 * (count / total) * 100
              for count in distribution.values())
    return hhi


def classify_concentration(hhi: float) -> str:
    """HHI 指数 → 集中度标签。"""
    if hhi >= 2500:
        return "高度集中"
    if hhi >= 1500:
        return "中度集中"
    if hhi > 0:
        return "分散"
    return "无数据"


def _safe_float(v: Any, default: float = 0.0) -> float:
    """安全 float 转换。"""
    if v is None:
        return default
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (TypeError, ValueError):
        return default


# ============================================================
# 2. 综合聚合分析
# ============================================================

def aggregate_portfolio(
    results: list[dict],
    analyses: list[dict] | None = None,
    universe: list[dict] | None = None,
) -> PortfolioSummary:
    """综合聚合分析（入口）。

    Args:
        results: 扫描命中结果（每条含 code/name/industry/score/detail）
        analyses: 估值分析列表（每条含 code/deviation/risk/quant）
        universe: 全市场股票（用于行业分布对比，可选）

    Returns:
        PortfolioSummary
    """
    summary = PortfolioSummary()
    summary.total_hits = len(results)
    if not results:
        summary.health_level = "无信号"
        summary.notes.append("无命中信号")
        return summary

    code_to_result: dict[str, dict] = {}
    for r in results:
        code = r.get("code", "")
        if code and code not in code_to_result:
            code_to_result[code] = r
    summary.unique_codes = len(code_to_result)

    industry_dist: dict[str, int] = Counter()
    for r in results:
        ind = r.get("industry", "") or "未知"
        industry_dist[ind] += 1
    summary.industry_distribution = dict(industry_dist)
    summary.unique_industries = len(industry_dist)

    summary.hhi_index = compute_hhi(industry_dist)
    summary.concentration_level = classify_concentration(summary.hhi_index)

    code_to_analysis: dict[str, dict] = {}
    if analyses:
        for a in analyses:
            code = a.get("code", "")
            if code:
                code_to_analysis[code] = a

    composite_scores: list[float] = []
    risk_scores: list[float] = []
    weighted_comp_sum = 0.0
    weighted_risk_sum = 0.0
    weighted_comp_weight = 0.0
    weighted_risk_weight = 0.0
    smart_money_sum = 0.0
    smart_money_count = 0
    smart_money_strong = 0
    outflow_suspect = 0

    for code, r in code_to_result.items():
        analysis = code_to_analysis.get(code, {})
        dev = analysis.get("deviation", {}) or {}
        risk = analysis.get("risk", {}) or {}
        quant = analysis.get("quant", {}) or {}

        comp = _safe_float(dev.get("composite_score"))
        if comp > 0:
            composite_scores.append(comp)
            weight = _safe_float(r.get("total_mcap", 0))
            if weight <= 0:
                weight = 1.0
            weighted_comp_sum += comp * weight
            weighted_comp_weight += weight

        risk_val = _safe_float(risk.get("total_risk"))
        if risk_val > 0:
            risk_scores.append(risk_val)
            weight = _safe_float(r.get("total_mcap", 0))
            if weight <= 0:
                weight = 1.0
            weighted_risk_sum += risk_val * weight
            weighted_risk_weight += weight

        sm = _safe_float(quant.get("smart_money_score"))
        if sm > 0:
            smart_money_sum += sm
            smart_money_count += 1
            if sm >= 70:
                smart_money_strong += 1

        if dev.get("quant_suspect"):
            outflow_suspect += 1

        detail = r.get("detail", {}) or {}
        pe = _safe_float(detail.get("pe_ttm", 0))
        pb = _safe_float(detail.get("pb", 0))
        roe = _safe_float(detail.get("roe", 0))
        if pe > 50:
            summary.high_pe_count += 1
        if pe > 0 and pe < 15:
            summary.low_pe_count += 1
        if pb > 5:
            summary.high_pb_count += 1
        if roe < 0:
            summary.negative_roe_count += 1

        if risk.get("risk_level") == "high":
            summary.high_risk_count += 1

    if composite_scores:
        summary.avg_composite_score = sum(composite_scores) / len(composite_scores)
        summary.score_median = _median(composite_scores)
        if weighted_comp_weight > 0:
            summary.weighted_composite_score = weighted_comp_sum / weighted_comp_weight
    if risk_scores:
        summary.avg_risk_score = sum(risk_scores) / len(risk_scores)
        summary.risk_median = _median(risk_scores)
        if weighted_risk_weight > 0:
            summary.weighted_risk_score = weighted_risk_sum / weighted_risk_weight

    if smart_money_count > 0:
        summary.smart_money_avg = smart_money_sum / smart_money_count
    summary.smart_money_strong_count = smart_money_strong
    summary.outflow_suspect_count = outflow_suspect

    _evaluate_alerts_and_health(summary, industry_dist)

    return summary


def _evaluate_alerts_and_health(
    summary: PortfolioSummary,
    industry_dist: dict[str, int],
) -> None:
    """根据汇总指标生成警示与健康度评分。"""
    total = summary.total_hits

    if summary.hhi_index >= 2500:
        top_industry = max(industry_dist.items(), key=lambda x: x[1], default=("", 0))
        summary.alerts.append(
            f"行业过度集中：HHI {summary.hhi_index:.0f}，"
            f"'{top_industry[0]}' 占 {top_industry[1]}/{total}（{top_industry[1]/total*100:.1f}%）"
        )
    if total > 0 and summary.high_risk_count > total * 0.3:
        summary.alerts.append(
            f"高风险命中占比 {summary.high_risk_count/total*100:.1f}%（>30%）"
        )
    if total > 0 and summary.outflow_suspect_count > total * 0.2:
        summary.alerts.append(
            f"资金面存疑 {summary.outflow_suspect_count}/{total}，"
            f"警惕主力抛售的假低估"
        )
    if summary.negative_roe_count > 0:
        summary.alerts.append(
            f"亏损公司 {summary.negative_roe_count} 只命中（ROE<0），与机会提示冲突"
        )
    if summary.unique_industries < 3 and total >= 5:
        summary.alerts.append(
            f"行业数仅 {summary.unique_industries}，多元化不足"
        )

    score = 70.0
    if summary.hhi_index < 1500:
        score += 10
    elif summary.hhi_index > 2500:
        score -= 15
    elif summary.hhi_index > 1500:
        score -= 5
    if summary.avg_composite_score >= 60:
        score += 5
    elif summary.avg_composite_score < 30:
        score -= 10
    if summary.avg_risk_score < 20:
        score += 5
    elif summary.avg_risk_score > 40:
        score -= 10
    if summary.smart_money_avg >= 60:
        score += 5
    elif summary.smart_money_avg < 40:
        score -= 5
    if total > 0 and summary.negative_roe_count > total * 0.2:
        score -= 10
    if summary.unique_industries >= 5:
        score += 5
    elif summary.unique_industries < 2 and total >= 3:
        score -= 5

    score = max(0.0, min(100.0, score))
    summary.health_score = score
    if score >= 80:
        summary.health_level = "优"
    elif score >= 65:
        summary.health_level = "良"
    elif score >= 50:
        summary.health_level = "中"
    else:
        summary.health_level = "差"


def _median(values: list[float]) -> float:
    """中位数。"""
    if not values:
        return 0.0
    s = sorted(values)
    mid = len(s) // 2
    if len(s) % 2 == 0:
        return (s[mid - 1] + s[mid]) / 2
    return s[mid]


# ============================================================
# 3. 文本摘要（用于 Word/PPT/HTML）
# ============================================================

def format_portfolio_summary_text(summary: PortfolioSummary) -> str:
    """生成报告用组合摘要文本。"""
    lines = [
        f"组合命中总数: {summary.total_hits} 只（去重 {summary.unique_codes} 只）",
        f"覆盖行业数: {summary.unique_industries} 个",
        f"行业集中度 HHI: {summary.hhi_index:.0f}（{summary.concentration_level}）",
        f"加权综合偏离度: {summary.weighted_composite_score:.1f}（平均 {summary.avg_composite_score:.1f}）",
        f"加权风险评分: {summary.weighted_risk_score:.1f}（平均 {summary.avg_risk_score:.1f}）",
        f"高风险命中: {summary.high_risk_count} 只",
        f"聪明钱均值: {summary.smart_money_avg:.1f}（强信号 {summary.smart_money_strong_count} 只）",
        f"资金面存疑: {summary.outflow_suspect_count} 只",
        f"组合健康度: {summary.health_level}（{summary.health_score:.1f}）",
    ]
    if summary.alerts:
        lines.append("")
        lines.append("⚠ 警示:")
        for a in summary.alerts:
            lines.append(f"  - {a}")
    return "\n".join(lines)


# ============================================================
# 4. 行业分布对比（vs 全市场）
# ============================================================

def compare_industry_distribution(
    portfolio_dist: dict[str, int],
    universe: list[dict] | None = None,
) -> dict:
    """组合行业分布 vs 全市场行业分布对比。"""
    out = {
        "portfolio_pct": {},
        "market_pct": {},
        "overweight": {},
        "underweight": {},
    }
    if not portfolio_dist:
        return out

    total_p = sum(portfolio_dist.values())
    out["portfolio_pct"] = {
        k: round(v / total_p * 100, 2) for k, v in portfolio_dist.items()
    }

    if not universe:
        return out

    market_dist: dict[str, int] = Counter()
    for s in universe:
        ind = s.get("industry", "") or "未知"
        market_dist[ind] += 1
    total_m = sum(market_dist.values()) or 1
    out["market_pct"] = {
        k: round(v / total_m * 100, 2) for k, v in market_dist.items()
    }

    for ind in set(list(out["portfolio_pct"].keys()) + list(out["market_pct"].keys())):
        diff = out["portfolio_pct"].get(ind, 0) - out["market_pct"].get(ind, 0)
        if diff > 1:
            out["overweight"][ind] = round(diff, 2)
        elif diff < -1:
            out["underweight"][ind] = round(diff, 2)

    return out
