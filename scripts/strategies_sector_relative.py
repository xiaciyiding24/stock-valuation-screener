#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板块偏离分析模块（sector_relative.py）。

v2.0 新增：在 v1.5 板块内 PE/PB 百分位基础上，强化板块级别的偏离分析：

核心能力：
1. **板块统计**（平均/中位 PE·PB·市值·ROE·Z-Score）
2. **板块 Z-Score**（板块整体相对全市场的偏离度）
3. **板块低估榜**（平均 Z < -0.5 → 候选低估）
4. **个股偏离板块的程度**（Z-Score 相对板块均值）
5. **板块热力图数据**（板块×估值维度）
6. **板块轮动信号**（哪类板块正在被资金关注）

设计要点：
- 纯 stdlib + math（无外部依赖）
- 与现有 relative_value.py 互补：relative_value 看个股相对板块，
  sector_relative 看板块整体相对全市场
"""
from __future__ import annotations

import math
import logging
from collections import defaultdict
from dataclasses import dataclass
from dataclasses import field
from typing import Any

log = logging.getLogger(__name__)


@dataclass
class SectorStats:
    """板块统计结果。"""
    sector: str = ""
    stock_count: int = 0

    # 估值指标统计（板块内）
    avg_pe: float = 0.0
    median_pe: float = 0.0
    std_pe: float = 0.0
    avg_pb: float = 0.0
    median_pb: float = 0.0
    std_pb: float = 0.0

    # 财务指标统计
    avg_roe: float = 0.0
    avg_revenue_yoy: float = 0.0

    # Z-Score（板块相对全市场）
    zscore_pe: float = 0.0      # PE 相对全市场均值的 σ
    zscore_pb: float = 0.0      # PB 同上
    zscore_avg: float = 0.0     # 综合 Z-Score

    # 偏离度评分
    deviation_score: float = 0.0     # 0-100，越高越低估
    undervaluation_level: str = ""   # 显著低估/低估/中性/高估/显著高估

    # 板块内极端低估个股
    undervalued_stocks: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "sector": self.sector,
            "stock_count": self.stock_count,
            "avg_pe": round(self.avg_pe, 2),
            "median_pe": round(self.median_pe, 2),
            "std_pe": round(self.std_pe, 2),
            "avg_pb": round(self.avg_pb, 2),
            "median_pb": round(self.median_pb, 2),
            "std_pb": round(self.std_pb, 2),
            "avg_roe": round(self.avg_roe, 2),
            "avg_revenue_yoy": round(self.avg_revenue_yoy, 2),
            "zscore_pe": round(self.zscore_pe, 2),
            "zscore_pb": round(self.zscore_pb, 2),
            "zscore_avg": round(self.zscore_avg, 2),
            "deviation_score": round(self.deviation_score, 2),
            "undervaluation_level": self.undervaluation_level,
            "undervalued_stocks": self.undervalued_stocks[:5],  # 前 5 只
        }


# ============================================================
# 1. 板块统计
# ============================================================

def compute_sector_stats(
    universe: list[dict],
    sector_key: str = "industry",
    fin_data: dict[str, dict] | None = None,
) -> dict[str, SectorStats]:
    """计算每个板块的估值统计。

    Args:
        universe: 全市场股票列表（含 pe_ttm/pb/sector_key）
        sector_key: 行业字段名（默认 "industry"）
        fin_data: {code: fin} 财务数据映射（可选，用于 ROE/增速）

    Returns:
        {sector_name: SectorStats}
    """
    # 按行业分组
    groups: dict[str, list[dict]] = defaultdict(list)
    for s in universe:
        sec = s.get(sector_key) or "未知"
        groups[sec].append(s)

    fin_data = fin_data or {}
    result: dict[str, SectorStats] = {}

    for sector, stocks in groups.items():
        if not stocks:
            continue
        stats = SectorStats(sector=sector, stock_count=len(stocks))

        pe_values = [_safe_float(s.get("pe_ttm")) for s in stocks]
        pb_values = [_safe_float(s.get("pb")) for s in stocks]
        roe_values = []
        rev_yoy_values = []

        for s in stocks:
            code = s.get("code", "")
            fin = fin_data.get(code, {})
            roe = _safe_float(fin.get("roe"))
            rev = _safe_float(fin.get("revenue_yoy"))
            if roe > -100:  # 过滤极端值
                roe_values.append(roe)
            if rev > -100:
                rev_yoy_values.append(rev)

        pe_values = [v for v in pe_values if 0 < v < 1000]  # 过滤异常
        pb_values = [v for v in pb_values if 0 < v < 100]

        stats.avg_pe = _mean(pe_values)
        stats.median_pe = _median(pe_values)
        stats.std_pe = _std(pe_values, stats.avg_pe)
        stats.avg_pb = _mean(pb_values)
        stats.median_pb = _median(pb_values)
        stats.std_pb = _std(pb_values, stats.avg_pb)
        stats.avg_roe = _mean(roe_values) if roe_values else 0.0
        stats.avg_revenue_yoy = _mean(rev_yoy_values) if rev_yoy_values else 0.0

        result[sector] = stats

    return result


# ============================================================
# 2. 板块 Z-Score（相对全市场）
# ============================================================

def compute_sector_zscores(
    sector_stats: dict[str, SectorStats],
) -> dict[str, SectorStats]:
    """为每个板块计算 Z-Score（板块均值相对全市场均值的标准差倍数）。"""
    # 全市场均值（用于 Z-Score 基准）
    all_pe = [s.avg_pe for s in sector_stats.values() if s.avg_pe > 0]
    all_pb = [s.avg_pb for s in sector_stats.values() if s.avg_pb > 0]

    market_avg_pe = _mean(all_pe)
    market_std_pe = _std(all_pe, market_avg_pe)
    market_avg_pb = _mean(all_pb)
    market_std_pb = _std(all_pb, market_avg_pb)

    for sector, stats in sector_stats.items():
        if market_std_pe > 0 and stats.avg_pe > 0:
            stats.zscore_pe = (stats.avg_pe - market_avg_pe) / market_std_pe
        if market_std_pb > 0 and stats.avg_pb > 0:
            stats.zscore_pb = (stats.avg_pb - market_avg_pb) / market_std_pb
        # 综合 Z-Score（PE + PB 平均）
        if stats.zscore_pe != 0 or stats.zscore_pb != 0:
            stats.zscore_avg = (stats.zscore_pe + stats.zscore_pb) / 2

        # 偏离度评分（0-100）
        # 板块越被低估（Z 越负）→ 评分越高
        if stats.zscore_avg < 0:
            stats.deviation_score = min(100, -stats.zscore_avg / 2 * 100)
            stats.undervaluation_level = _level_label(stats.zscore_avg)
        else:
            stats.deviation_score = 0
            stats.undervaluation_level = _level_label(stats.zscore_avg)

    return sector_stats


def _level_label(zscore: float) -> str:
    """Z-Score → 中文标签。"""
    if zscore < -1.5:
        return "显著低估"
    if zscore < -0.5:
        return "低估"
    if zscore < 0.5:
        return "中性"
    if zscore < 1.5:
        return "高估"
    return "显著高估"


# ============================================================
# 3. 板块内个股低估识别
# ============================================================

def find_undervalued_in_sectors(
    universe: list[dict],
    fin_data: dict[str, dict] | None = None,
    sector_key: str = "industry",
    z_threshold: float = -1.0,
    top_per_sector: int = 5,
) -> dict[str, list[dict]]:
    """在每个板块内找 Z-Score < threshold 的低估股票。

    Args:
        universe: 股票列表（含历史 PE/PB 序列时更准确）
        fin_data: 财务数据
        sector_key: 行业字段
        z_threshold: Z-Score 阈值（默认 -1.0）
        top_per_sector: 每板块最多返回几个

    Returns:
        {sector_name: [undervalued_stock_info, ...]}
    """
    fin_data = fin_data or {}

    # 按行业分组
    groups: dict[str, list[dict]] = defaultdict(list)
    for s in universe:
        sec = s.get(sector_key) or "未知"
        groups[sec].append(s)

    result: dict[str, list[dict]] = {}
    for sector, stocks in groups.items():
        if len(stocks) < 3:
            continue  # 板块太小不做分析

        # 板块 PE/PB 分布
        pe_values = [_safe_float(s.get("pe_ttm")) for s in stocks]
        pb_values = [_safe_float(s.get("pb")) for s in stocks]
        pe_values = [v for v in pe_values if 0 < v < 1000]
        pb_values = [v for v in pb_values if 0 < v < 100]

        avg_pe = _mean(pe_values)
        std_pe = _std(pe_values, avg_pe)
        avg_pb = _mean(pb_values)
        std_pb = _std(pb_values, avg_pb)

        if std_pe == 0 and std_pb == 0:
            continue

        undervalued = []
        for s in stocks:
            pe = _safe_float(s.get("pe_ttm"))
            pb = _safe_float(s.get("pb"))
            pe_z = (pe - avg_pe) / std_pe if std_pe > 0 and pe > 0 else 0
            pb_z = (pb - avg_pb) / std_pb if std_pb > 0 and pb > 0 else 0
            avg_z = (pe_z + pb_z) / 2 if (pe_z != 0 and pb_z != 0) else (pe_z or pb_z)

            if avg_z < z_threshold:
                undervalued.append({
                    "code": s.get("code", ""),
                    "name": s.get("name", ""),
                    "pe_ttm": pe,
                    "pb": pb,
                    "pe_zscore": round(pe_z, 2),
                    "pb_zscore": round(pb_z, 2),
                    "avg_zscore": round(avg_z, 2),
                })

        # 按 Z-Score 排序（最负的在前）
        undervalued.sort(key=lambda x: x["avg_zscore"])
        if undervalued:
            result[sector] = undervalued[:top_per_sector]

    return result


# ============================================================
# 4. 板块低估榜（用于报告）
# ============================================================

def get_sector_undervaluation_ranking(
    sector_stats: dict[str, SectorStats],
    top_n: int = 10,
) -> list[SectorStats]:
    """板块低估榜（按 Z-Score 升序，最低估在前）。"""
    sectors_with_z = [s for s in sector_stats.values() if s.zscore_avg != 0]
    sectors_with_z.sort(key=lambda s: s.zscore_avg)
    return sectors_with_z[:top_n]


def get_sector_overvaluation_ranking(
    sector_stats: dict[str, SectorStats],
    top_n: int = 10,
) -> list[SectorStats]:
    """板块高估榜（按 Z-Score 降序，最高估在前）。"""
    sectors_with_z = [s for s in sector_stats.values() if s.zscore_avg != 0]
    sectors_with_z.sort(key=lambda s: s.zscore_avg, reverse=True)
    return sectors_with_z[:top_n]


# ============================================================
# 5. 板块热力图数据（板块×估值维度 Z-Score）
# ============================================================

def build_sector_heatmap_data(
    sector_stats: dict[str, SectorStats],
    top_n_sectors: int = 10,
) -> tuple[list[list[float]], list[str], list[str]]:
    """构造热力图数据（板块×估值维度 Z-Score）。

    Returns:
        (matrix, row_labels, col_labels)
        matrix[i][j] = 第 i 个板块在第 j 个维度的 Z-Score
    """
    ranking = get_sector_undervaluation_ranking(sector_stats, top_n=top_n_sectors)
    row_labels = [s.sector for s in ranking]
    col_labels = ["PE Z-Score", "PB Z-Score", "综合 Z-Score"]
    matrix: list[list[float]] = []
    for s in ranking:
        matrix.append([
            round(s.zscore_pe, 2),
            round(s.zscore_pb, 2),
            round(s.zscore_avg, 2),
        ])
    return matrix, row_labels, col_labels


# ============================================================
# 6. 板块轮动信号（资金流向 + 估值修复概率）
# ============================================================

@dataclass
class SectorRotationSignal:
    """板块轮动信号。"""
    sector: str = ""
    signal: str = ""               # "看多"/"中性"/"看空"
    confidence: float = 0.0         # 0-1
    rationale: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "sector": self.sector,
            "signal": self.signal,
            "confidence": round(self.confidence, 2),
            "rationale": self.rationale,
        }


def compute_sector_rotation_signals(
    sector_stats: dict[str, SectorStats],
    fin_data: dict[str, dict] | None = None,
) -> list[SectorRotationSignal]:
    """板块轮动信号（基于估值修复概率）。

    看多信号：板块低估（Z < -0.5）+ ROE > 8%（基本面向好）
    看空信号：板块高估（Z > 1）+ ROE < 5%（基本面差）
    中性：其他
    """
    fin_data = fin_data or {}
    signals: list[SectorRotationSignal] = []

    for sector, stats in sector_stats.items():
        if stats.zscore_avg == 0:
            continue

        sig = SectorRotationSignal(sector=sector)
        z = stats.zscore_avg
        roe = stats.avg_roe
        rev = stats.avg_revenue_yoy

        # 看多条件
        if z < -0.5 and roe > 8:
            sig.signal = "看多"
            sig.confidence = min(0.9, 0.5 + abs(z) * 0.2 + (roe - 8) * 0.02)
            sig.rationale = [
                f"板块平均 Z-Score {z:.2f}σ（低估）",
                f"板块平均 ROE {roe:.1f}%（基本面良好）",
            ]
        # 看空条件
        elif z > 1 and roe < 5:
            sig.signal = "看空"
            sig.confidence = min(0.9, 0.5 + abs(z) * 0.2 + (5 - roe) * 0.02)
            sig.rationale = [
                f"板块平均 Z-Score {z:.2f}σ（高估）",
                f"板块平均 ROE {roe:.1f}%（基本面弱）",
            ]
        # 反向：低估但基本面差 → 价值陷阱
        elif z < -0.5 and roe < 5:
            sig.signal = "中性（价值陷阱）"
            sig.confidence = 0.4
            sig.rationale = [
                f"板块低估 Z={z:.2f}σ",
                f"但 ROE {roe:.1f}% 偏低（避免价值陷阱）",
            ]
        # 反向：高估但基本面强 → 强者恒强
        elif z > 1 and roe > 8:
            sig.signal = "中性（强者恒强）"
            sig.confidence = 0.4
            sig.rationale = [
                f"板块高估 Z={z:.2f}σ",
                f"但 ROE {roe:.1f}% 优秀",
            ]
        else:
            sig.signal = "中性"
            sig.confidence = 0.3
            sig.rationale = [f"Z={z:.2f}σ，ROE={roe:.1f}%（无显著信号）"]

        # 收入增长额外加成
        if rev > 20:
            sig.rationale.append(f"板块收入增速 {rev:.1f}%（高增长）")
            if sig.signal == "看多":
                sig.confidence = min(0.95, sig.confidence + 0.1)
        elif rev < 0:
            sig.rationale.append(f"板块收入下滑 {rev:.1f}%")
            if sig.signal == "看空":
                sig.confidence = min(0.95, sig.confidence + 0.1)

        signals.append(sig)

    # 按信号强度排序
    signal_order = {"看多": 0, "中性（强者恒强）": 1, "中性": 2, "中性（价值陷阱）": 3, "看空": 4}
    signals.sort(key=lambda s: (signal_order.get(s.signal, 99), -s.confidence))
    return signals


# ============================================================
# 7. 综合：板块分析（一次返回所有需要的数据，给报告用）
# ============================================================

def full_sector_analysis(
    universe: list[dict],
    fin_data: dict[str, dict] | None = None,
    sector_key: str = "industry",
    top_n: int = 10,
) -> dict:
    """综合板块分析（报告用）。

    Returns:
        {
            "sector_stats": {sector: SectorStats},
            "undervaluation_ranking": [SectorStats, ...],  # 低估榜
            "overvaluation_ranking": [SectorStats, ...],   # 高估榜
            "undervalued_stocks": {sector: [stock_info, ...]},
            "rotation_signals": [SectorRotationSignal, ...],
            "heatmap_data": (matrix, row_labels, col_labels),
        }
    """
    fin_data = fin_data or {}
    stats = compute_sector_stats(universe, sector_key, fin_data)
    stats = compute_sector_zscores(stats)
    undervalued_stocks = find_undervalued_in_sectors(universe, fin_data, sector_key)
    rotation = compute_sector_rotation_signals(stats, fin_data)
    heatmap = build_sector_heatmap_data(stats, top_n_sectors=top_n)

    return {
        "sector_stats": stats,
        "undervaluation_ranking": get_sector_undervaluation_ranking(stats, top_n),
        "overvaluation_ranking": get_sector_overvaluation_ranking(stats, top_n),
        "undervalued_stocks": undervalued_stocks,
        "rotation_signals": rotation,
        "heatmap_data": heatmap,
    }


# ============================================================
# 内部工具
# ============================================================

def _safe_float(v: Any, default: float = 0.0) -> float:
    if v is None:
        return default
    try:
        f = float(v)
        return f if not (math.isnan(f) or math.isinf(f)) else default
    except (TypeError, ValueError):
        return default


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    sorted_v = sorted(values)
    mid = len(sorted_v) // 2
    if len(sorted_v) % 2 == 0:
        return (sorted_v[mid - 1] + sorted_v[mid]) / 2
    return sorted_v[mid]


def _std(values: list[float], mean_val: float) -> float:
    if len(values) < 2:
        return 0.0
    # v2.1：样本标准差（÷(n-1)）替代总体标准差（÷n），
    # 小样本板块（如 5-10 只股票）下 Z-Score 更准确
    var = sum((v - mean_val) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(var)
