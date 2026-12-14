#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""热门板块分析模块（hot_sector.py）。

v2.1 新增：识别当日「热门板块」并输出可行动的龙头股与交叉低估标的。
v2.4 增强：板块估值画像 + 热度×估值象限 + 估值偏离度评分 + 资金流持续性。

核心能力：
1. **板块热度评分**（0-100）：主力资金净占比 50% + 板块涨幅 25% + 换手率 25%
2. **热门板块排名**（按热度降序，输出 Top N + 热度等级标签）
3. **板块趋势分类**：持续火热 / 热度上升 / 热度降温 / 资金流出 / 中性
4. **龙头股识别**：热门板块内领涨股（板块官方领涨股优先 + 涨幅排名补充）
5. **热门×低估交叉**：热门板块中的低估值个股（估值修复候选）
6. **板块估值画像**（v2.4）：板块 PE/PB 中位数 + 市值加权 PE + 跨板块 Z-Score
   + 估值水平分级（低估/合理/高估）
7. **热度×估值象限**（v2.4）：热门且低估（修复先锋）/ 热门且贵（追高警惕）/
   冷门低估（左侧耐心）/ 冷门高估（回避）
8. **估值偏离度评分**（v2.4）：便宜度 50 + 热度 20 + 基本面质量 15 + 资金确认 15，
   识别「板块热、个股冷」的补涨偏离标的
9. **资金流持续性**（v2.4）：今日/3日/5日多周期板块资金流交叉 →
   持续流入/短期回流/持续流出/短期回撤/反复震荡

设计要点：
- 纯 stdlib + math（无外部依赖）
- 与 sector_relative.py 互补：sector_relative 看估值偏离，
  hot_sector 看资金/热度/动量
- 所有输入字段经 _safe_float 容错，缺失字段按中性处理
"""
from __future__ import annotations

import math
import logging
from dataclasses import dataclass
from dataclasses import field
from typing import Any

log = logging.getLogger(__name__)

# 热度等级阈值
HEAT_LEVELS = [
    (80, "极热"),
    (60, "热门"),
    (40, "升温"),
    (20, "中性"),
]


@dataclass
class SectorHeatStats:
    """板块热度统计结果。"""
    sector: str = ""

    # 输入原始指标
    main_net_inflow: float = 0.0      # 主力净流入（元）
    main_net_pct: float = 0.0         # 主力净占比（%）
    pct_change: float = 0.0           # 板块涨跌幅（%）
    turnover_rate: float = 0.0        # 板块换手率（%）
    up_count: int = 0                 # 上涨家数
    down_count: int = 0               # 下跌家数
    leader_stock: str = ""            # 板块官方领涨股
    total_mcap: float = 0.0           # 板块总市值（元）

    # 派生指标
    heat_score: float = 0.0           # 0-100 热度综合分
    heat_level: str = ""              # 极热/热门/升温/中性/冷门
    signal: str = ""                  # 持续火热/热度上升/热度降温/资金流出/中性
    momentum: float = 0.0             # 动量（当前用板块涨跌幅代理）

    # v2.4：板块估值画像（由 attach_sector_valuation 填充）
    pe_median: float = 0.0            # 板块 PE 中位数
    pb_median: float = 0.0            # 板块 PB 中位数
    pe_weighted: float = 0.0          # 市值加权 PE
    pe_zscore: float = 0.0            # 板块 PE 中位数的跨板块 Z-Score
    valuation_level: str = ""         # 低估/合理/高估
    quadrant: str = ""                # 热门且低估/热门且贵/冷门低估/冷门高估/中性
    flow_sustainability: str = ""     # 资金流持续性（多周期交叉）

    def to_dict(self) -> dict:
        return {
            "sector": self.sector,
            "main_net_inflow": round(self.main_net_inflow, 2),
            "main_net_pct": round(self.main_net_pct, 2),
            "pct_change": round(self.pct_change, 2),
            "turnover_rate": round(self.turnover_rate, 2),
            "up_count": self.up_count,
            "down_count": self.down_count,
            "leader_stock": self.leader_stock,
            "heat_score": round(self.heat_score, 2),
            "heat_level": self.heat_level,
            "signal": self.signal,
            "momentum": round(self.momentum, 2),
            # v2.4 估值画像
            "pe_median": round(self.pe_median, 2),
            "pb_median": round(self.pb_median, 2),
            "pe_weighted": round(self.pe_weighted, 2),
            "pe_zscore": round(self.pe_zscore, 2),
            "valuation_level": self.valuation_level,
            "quadrant": self.quadrant,
            "flow_sustainability": self.flow_sustainability,
        }


# ============================================================
# 1. 板块热度评分
# ============================================================

def compute_sector_heat_score(
    heat_item: dict,
    fund_flow_item: dict | None = None,
) -> SectorHeatStats:
    """计算单个板块的热度评分（0-100）。

    评分构成（归一化后加总）：
    - 主力资金净占比 50 分：main_net_pct ≥ 5% 满分，0% 为 0 分，负值按 0
    - 板块涨跌幅 25 分：pct_change ≥ 5% 满分，0 为 0 分，负值按 0
    - 板块换手率 25 分：turnover_rate ≥ 5% 满分

    Args:
        heat_item: 板块热度数据（sector/pct_change/turnover_rate/...）
        fund_flow_item: 板块资金流向数据（sector/main_net_inflow/main_net_pct/...）

    Returns:
        SectorHeatStats
    """
    sector = str((fund_flow_item or heat_item).get("sector", "") or "")
    stats = SectorHeatStats(sector=sector)

    stats.main_net_inflow = _safe_float((fund_flow_item or {}).get("main_net_inflow"))
    stats.main_net_pct = _safe_float((fund_flow_item or {}).get("main_net_pct"))
    stats.pct_change = _safe_float(heat_item.get("pct_change"))
    stats.turnover_rate = _safe_float(heat_item.get("turnover_rate"))
    stats.up_count = int(_safe_float(heat_item.get("up_count")))
    stats.down_count = int(_safe_float(heat_item.get("down_count")))
    stats.leader_stock = str(heat_item.get("leader_stock", "") or "").strip()
    stats.total_mcap = _safe_float(heat_item.get("total_mcap"))
    stats.momentum = stats.pct_change

    # 1) 资金面（50 分）：主力净占比 ≥5% 满分，线性
    flow_score = 50.0 * min(1.0, max(0.0, stats.main_net_pct / 5.0))
    # 2) 涨幅（25 分）：≥5% 满分，线性
    gain_score = 25.0 * min(1.0, max(0.0, stats.pct_change / 5.0))
    # 3) 换手率（25 分）：≥5% 满分，线性
    turnover_score = 25.0 * min(1.0, max(0.0, stats.turnover_rate / 5.0))

    stats.heat_score = round(flow_score + gain_score + turnover_score, 2)
    stats.heat_level = _heat_level(stats.heat_score)
    stats.signal = classify_sector_trend(stats.heat_score, stats.main_net_inflow)
    return stats


def _heat_level(heat_score: float) -> str:
    """热度分 → 等级标签。"""
    for threshold, label in HEAT_LEVELS:
        if heat_score >= threshold:
            return label
    return "冷门"


def classify_sector_trend(heat_score: float, main_net_inflow: float) -> str:
    """板块趋势分类（热度 + 资金方向）。"""
    inflow = _safe_float(main_net_inflow)
    if inflow > 0:
        if heat_score >= 60:
            return "持续火热"
        if heat_score >= 40:
            return "热度上升"
        return "温和流入"
    if heat_score >= 40:
        return "热度降温"
    return "资金流出"


# ============================================================
# 2. 热门板块排名
# ============================================================

def rank_hot_sectors(
    heat_list: list[dict],
    fund_flow_list: list[dict] | None = None,
    top_n: int = 10,
    min_heat_score: float = 0.0,
) -> list[SectorHeatStats]:
    """按热度评分排名板块（降序）。

    Args:
        heat_list: 板块热度数据列表
        fund_flow_list: 板块资金流向列表（与 heat_list 按 sector 匹配）
        top_n: 返回前 N 名
        min_heat_score: 最低热度分过滤（默认 0 = 不过滤）

    Returns:
        list[SectorHeatStats]，按 heat_score 降序
    """
    fund_flow_list = fund_flow_list or []
    flow_by_sector = {str(f.get("sector", "") or ""): f for f in fund_flow_list}

    stats_list = []
    for heat in heat_list:
        sector = str(heat.get("sector", "") or "")
        if not sector:
            continue
        stats = compute_sector_heat_score(heat, flow_by_sector.get(sector))
        if stats.heat_score < min_heat_score:
            continue
        stats_list.append(stats)

    stats_list.sort(key=lambda s: s.heat_score, reverse=True)
    return stats_list[:top_n]


# ============================================================
# 3. 龙头股识别
# ============================================================

def find_sector_leaders(
    universe: list[dict],
    hot_sectors: list[SectorHeatStats],
    top_per: int = 3,
) -> dict[str, list[dict]]:
    """在热门板块内识别龙头股。

    排序规则：
    1. 板块官方领涨股（sector_heat 的 leader_stock 字段）优先置顶
    2. 其余按当日涨幅降序补充

    Args:
        universe: 全市场股票列表（含 code/name/industry/pct_change 等）
        hot_sectors: 热门板块列表
        top_per: 每板块返回最多几只

    Returns:
        {sector_name: [leader_info, ...]}，leader_info 含
        code/name/industry/pct_change/pe_ttm/is_official_leader
    """
    result: dict[str, list[dict]] = {}
    for hs in hot_sectors:
        sector = hs.sector
        stocks = [s for s in universe if (s.get("industry") or "") == sector]
        if not stocks:
            continue
        # 按涨幅降序
        stocks_sorted = sorted(
            stocks,
            key=lambda s: _safe_float(s.get("pct_change")),
            reverse=True,
        )
        official = hs.leader_stock
        leaders: list[dict] = []
        for s in stocks_sorted:
            info = {
                "code": s.get("code", ""),
                "name": s.get("name", ""),
                "industry": sector,
                "pct_change": round(_safe_float(s.get("pct_change")), 2),
                "pe_ttm": round(_safe_float(s.get("pe_ttm")), 2),
                "total_mcap": round(_safe_float(s.get("total_mcap")) / 1e8, 2),
                "is_official_leader": bool(official) and s.get("name", "") == official,
            }
            leaders.append(info)
        # 官方领涨股置顶（若在板块内）
        leaders.sort(key=lambda x: (not x["is_official_leader"],))
        result[sector] = leaders[:top_per]
    return result


# ============================================================
# 4. 热门 × 低估交叉
# ============================================================

def cross_hot_and_undervalued(
    hot_sectors: list[SectorHeatStats],
    undervalued_results: list[dict],
) -> list[dict]:
    """筛选「热门板块中的低估值个股」（估值修复候选）。

    Args:
        hot_sectors: 热门板块列表
        undervalued_results: 主扫描的估值偏离命中结果
            （含 code/name/industry/strategy_name/score/reason 等）

    Returns:
        交叉命中列表（附加 hot_sector / heat_score 字段），按 score 降序
    """
    hot_names = {hs.sector for hs in hot_sectors}
    hits = []
    for r in undervalued_results:
        industry = r.get("industry", "")
        if industry in hot_names:
            item = dict(r)
            item["hot_sector"] = industry
            hit = next((hs for hs in hot_sectors if hs.sector == industry), None)
            item["heat_score"] = hit.heat_score if hit else 0.0
            hits.append(item)
    hits.sort(key=lambda x: (_safe_float(x.get("score")), x.get("heat_score", 0)), reverse=True)
    return hits


# ============================================================
# 5. 综合：热门板块分析（报告用）
# ============================================================

def full_hot_sector_analysis(
    heat_list: list[dict],
    fund_flow_list: list[dict] | None,
    universe: list[dict],
    undervalued_results: list[dict] | None = None,
    top_n: int = 10,
    min_heat_score: float = 60.0,
    bargain_top_per: int = 5,
    min_bargain_score: float = 55.0,
    fin_map: dict | None = None,
    quant_map: dict | None = None,
    flow_3d_list: list[dict] | None = None,
    flow_5d_list: list[dict] | None = None,
    min_divergence_score: float = 60.0,
) -> dict:
    """综合热门板块分析（报告用，一次返回所有需要的数据）。

    Args:
        heat_list: 板块热度数据
        fund_flow_list: 板块资金流向数据（今日）
        universe: 全市场股票列表
        undervalued_results: 主扫描估值偏离命中（可选，用于交叉筛选）
        top_n: 热门板块 Top N
        min_heat_score: 热门板块热度分下限
        fin_map: v2.4 {code: 财务 dict}，供偏离度评分的基本面质量维度
        quant_map: v2.4 {code: 量化信号 dict}，供偏离度评分的资金确认维度
        flow_3d_list: v2.4 板块 3 日资金流（供持续性分析）
        flow_5d_list: v2.4 板块 5 日资金流（供持续性分析）
        min_divergence_score: v2.4 偏离度分下限（divergences 列表过滤）

    Returns:
        {
            "hot_sectors": [SectorHeatStats.to_dict(), ...]（v2.4 含估值画像/象限/持续性）,
            "leaders": {sector: [leader_info, ...]},
            "cross_hits": [交叉低估命中, ...],
            "bargains": [热门板块内估值便宜股（v2.3；v2.4 含偏离度分）, ...],
            "divergences": [估值偏离股（v2.4，按偏离度分降序）, ...],
            "flow_sustainability": {sector: 持续性标签},
            "sector_valuations": {sector: 估值画像},
            "signals": [{"sector", "signal", "heat_score", "heat_level"}, ...],
        }
    """
    fund_flow_list = fund_flow_list or []
    undervalued_results = undervalued_results or []

    hot = rank_hot_sectors(heat_list, fund_flow_list, top_n=top_n, min_heat_score=min_heat_score)
    # v2.4：板块估值画像 + 热度×估值象限（跨全市场板块计算 Z-Score）
    valuations = compute_sector_valuation_profiles(universe)
    attach_sector_valuation(hot, valuations, min_heat_score=min_heat_score)
    # v2.4：多周期资金流持续性
    sust = analyze_flow_sustainability(fund_flow_list, flow_3d_list, flow_5d_list)
    for hs in hot:
        info = sust.get(hs.sector)
        if info:
            hs.flow_sustainability = info.get("sustainability", "")

    leaders = find_sector_leaders(universe, hot)
    cross = cross_hot_and_undervalued(hot, undervalued_results)
    # v2.3：热门板块内估值便宜股分析（主动扫描，不依赖主扫描命中）
    # v2.4：传入 fin_map/quant_map 后附加偏离度评分
    bargains = analyze_hot_sector_bargains(
        universe, hot, top_per=bargain_top_per, min_score=min_bargain_score,
        fin_map=fin_map, quant_map=quant_map)
    # v2.4：估值偏离股 = 便宜股按偏离度分过滤降序（「板块热、个股冷」补涨候选）
    divergences = [b for b in bargains
                   if b.get("divergence_score", 0) >= min_divergence_score]
    divergences.sort(key=lambda x: x.get("divergence_score", 0), reverse=True)
    signals = [
        {"sector": hs.sector, "signal": hs.signal,
         "heat_score": round(hs.heat_score, 2), "heat_level": hs.heat_level,
         "quadrant": hs.quadrant, "valuation_level": hs.valuation_level,
         "pe_zscore": round(hs.pe_zscore, 2)}
        for hs in hot
    ]

    return {
        "hot_sectors": [hs.to_dict() for hs in hot],
        "leaders": leaders,
        "cross_hits": cross,
        "bargains": bargains,
        "divergences": divergences,
        "flow_sustainability": {k: v.get("sustainability", "") for k, v in sust.items()},
        "sector_valuations": valuations,
        "signals": signals,
    }



# ============================================================
# 5.5 热门板块估值便宜股分析（v2.3 新增）
# ============================================================

def _median(values: list[float]) -> float:
    """中位数（空列表返回 0）。"""
    if not values:
        return 0.0
    vs = sorted(values)
    n = len(vs)
    mid = n // 2
    return vs[mid] if n % 2 else (vs[mid - 1] + vs[mid]) / 2.0


def compute_bargain_score(stock: dict, sector_peers: list[dict]) -> dict:
    """计算热门板块内个股的估值便宜分（0-100，v2.3）。

    评分构成：
    - PE 偏离板块中位数 40 分：低于中位数 ≥50% 满分，线性插值
    - PB 偏离板块中位数 30 分：同上
    - 市值加分 15 分：总市值 ≥500 亿元满分（大盘股估值更抗风险）
    - 追高惩罚 15 分：当日涨幅 ≤2% 满分，≥9% 记 0 分（避免追高接盘）

    Args:
        stock: 个股快照（含 code/name/pe_ttm/pb/total_mcap(元)/pct_change）
        sector_peers: 同板块全部个股（用于计算板块中位数，含自身）

    Returns:
        dict，含 cheap_score / eligible / reason 及明细字段；
        无有效 PE/PB 时 eligible=False 且 cheap_score=0。
    """
    code = stock.get("code", "")
    name = stock.get("name", "")
    pe = _safe_float(stock.get("pe_ttm"))
    pb = _safe_float(stock.get("pb"))
    mcap_yi = _safe_float(stock.get("total_mcap")) / 1e8
    pct = _safe_float(stock.get("pct_change"))

    peer_pes = [v for v in (_safe_float(s.get("pe_ttm")) for s in sector_peers) if v > 0]
    peer_pbs = [v for v in (_safe_float(s.get("pb")) for s in sector_peers) if v > 0]
    med_pe = _median(peer_pes)
    med_pb = _median(peer_pbs)

    item = {
        "code": code,
        "name": name,
        "pe_ttm": round(pe, 2),
        "pb": round(pb, 2),
        "total_mcap_yi": round(mcap_yi, 1),
        "pct_change": round(pct, 2),
        "sector_pe_median": round(med_pe, 2),
        "sector_pb_median": round(med_pb, 2),
        "pe_dev_pct": 0.0,
        "pb_dev_pct": 0.0,
        # v2.4：板块内 Z-Score（负值 = 低于板块均值，比纯偏离百分比更稳健）
        "pe_z": round(_peer_zscore(pe, peer_pes), 2),
        "pb_z": round(_peer_zscore(pb, peer_pbs), 2),
        "chase_risk": pct >= 9.0,
        "cheap_score": 0.0,
        "eligible": False,
        "reason": "",
    }
    # 估值字段无效（亏损/数据缺失）不参与便宜股评分
    if pe <= 0 or pb <= 0 or med_pe <= 0 or med_pb <= 0:
        item["reason"] = "PE/PB 数据无效，无法评分"
        return item

    pe_dev = (pe - med_pe) / med_pe  # 负值 = 低于板块中位
    pb_dev = (pb - med_pb) / med_pb
    item["pe_dev_pct"] = round(pe_dev * 100, 1)
    item["pb_dev_pct"] = round(pb_dev * 100, 1)

    # 1) PE 折价（40 分）：低于板块中位 ≥50% 满分
    pe_score = 40.0 * min(1.0, max(0.0, -pe_dev / 0.5))
    # 2) PB 折价（30 分）
    pb_score = 30.0 * min(1.0, max(0.0, -pb_dev / 0.5))
    # 3) 市值加分（15 分）：20 亿 → 0 分，≥500 亿满分
    mcap_score = 15.0 * min(1.0, max(0.0, (mcap_yi - 20.0) / 480.0))
    # 4) 追高惩罚（15 分）：涨幅 ≤2% 满分，≥9% 记 0
    if pct >= 9.0:
        chase_score = 0.0
    else:
        chase_score = 15.0 * min(1.0, max(0.0, (9.0 - max(pct, 2.0)) / 7.0))

    item["cheap_score"] = round(pe_score + pb_score + mcap_score + chase_score, 1)
    item["eligible"] = True
    item["reason"] = (
        f"PE {pe:.1f}（较板块中位 {med_pe:.1f} {pe_dev * 100:+.0f}%），"
        f"PB {pb:.2f}（较中位 {med_pb:.2f} {pb_dev * 100:+.0f}%），"
        f"市值 {mcap_yi:.0f} 亿"
        + ("；当日涨幅偏高注意追高风险" if item["chase_risk"] else "")
    )
    return item


def analyze_hot_sector_bargains(
    universe: list[dict],
    hot_sectors: list[SectorHeatStats],
    top_per: int = 5,
    min_score: float = 55.0,
    fin_map: dict | None = None,
    quant_map: dict | None = None,
) -> list[dict]:
    """热门板块内估值便宜股分析（v2.3；v2.4 附加偏离度评分）。

    与 cross_hot_and_undervalued 的区别：后者只交叉主扫描已命中的结果
    （被动），本函数主动对热门板块全体成分股做估值便宜度评分，
    即使主扫描未命中也能发现"热门但估值仍便宜"的补涨候选。

    v2.4：传入 fin_map/quant_map 时，每只便宜股附加 divergence_score
    （便宜度 50 + 热度 20 + 基本面质量 15 + 资金确认 15）与偏离等级。

    Args:
        universe: 过滤后的全市场股票列表
        hot_sectors: 热门板块列表
        top_per: 每板块最多返回几只
        min_score: 便宜分下限（低于不输出）
        fin_map: {code: 财务 dict}（可选）
        quant_map: {code: 量化信号 dict}（可选）

    Returns:
        便宜股列表（含 sector / heat_score / cheap_score / reason；
        v2.4 另含 divergence_score / divergence_level），
        按 (cheap_score, heat_score) 降序
    """
    fin_map = fin_map or {}
    quant_map = quant_map or {}
    hits: list[dict] = []
    for hs in hot_sectors:
        peers = [s for s in universe if (s.get("industry") or "") == hs.sector]
        if len(peers) < 2:
            continue
        scored = []
        for s in peers:
            info = compute_bargain_score(s, peers)
            if info["eligible"] and info["cheap_score"] >= min_score:
                info["sector"] = hs.sector
                info["heat_score"] = round(hs.heat_score, 2)
                # v2.4：估值偏离度评分（板块热、个股冷 → 补涨偏离候选）
                dv = compute_divergence_score(
                    info, hs.heat_score,
                    fin=fin_map.get(info["code"]),
                    quant=quant_map.get(info["code"]))
                info.update(dv)
                scored.append(info)
        scored.sort(key=lambda x: x["cheap_score"], reverse=True)
        hits.extend(scored[:top_per])
    hits.sort(key=lambda x: (x["cheap_score"], x.get("heat_score", 0)), reverse=True)
    return hits


# ============================================================
# 5.6 板块估值画像 + 热度×估值象限（v2.4 新增）
# ============================================================

def compute_sector_valuation_profiles(universe: list[dict]) -> dict[str, dict]:
    """全市场板块估值画像（v2.4）。

    对每个板块聚合成分股的 PE/PB：
    - pe_median / pb_median：板块中位数（只取正值，排除亏损股）
    - pe_weighted：市值加权 PE（大市值公司权重高，反映"买整个板块"的成本）
    - pe_zscore：板块 PE 中位数相对全部板块中位数分布的 Z-Score（样本标准差）
    - valuation_level：低估（z ≤ -0.5）/ 高估（z ≥ 0.5）/ 合理

    Args:
        universe: 全市场股票列表（含 industry/pe_ttm/pb/total_mcap）

    Returns:
        {sector: {pe_median, pb_median, pe_weighted, pe_zscore,
                  valuation_level, stock_count}}
    """
    groups: dict[str, list[dict]] = {}
    for s in universe or []:
        ind = s.get("industry") or ""
        if ind:
            groups.setdefault(ind, []).append(s)

    profiles: dict[str, dict] = {}
    for sector, stocks in groups.items():
        pes = [(_safe_float(x.get("pe_ttm")), _safe_float(x.get("total_mcap")))
               for x in stocks]
        pes = [(p, m) for p, m in pes if p > 0]
        pbs = [v for v in (_safe_float(x.get("pb")) for x in stocks) if v > 0]
        if not pes or not pbs:
            continue
        pe_vals = [p for p, _ in pes]
        med_pe = _median(pe_vals)
        total_m = sum(m for _, m in pes)
        pe_weighted = (
            sum(p * m for p, m in pes) / total_m if total_m > 0 else med_pe)
        profiles[sector] = {
            "pe_median": round(med_pe, 2),
            "pb_median": round(_median(pbs), 2),
            "pe_weighted": round(pe_weighted, 2),
            "pe_zscore": 0.0,
            "valuation_level": "",
            "stock_count": len(stocks),
        }

    # 跨板块 Z-Score：板块 PE 中位数分布的样本标准差
    med_list = [profiles[s]["pe_median"] for s in profiles]
    for sector, prof in profiles.items():
        prof["pe_zscore"] = round(_peer_zscore(prof["pe_median"], med_list), 2)
        z = prof["pe_zscore"]
        if z <= -0.5:
            prof["valuation_level"] = "低估"
        elif z >= 0.5:
            prof["valuation_level"] = "高估"
        else:
            prof["valuation_level"] = "合理"
    return profiles


def classify_heat_value_quadrant(
    heat_score: float,
    pe_zscore: float,
    hot_threshold: float = 60.0,
    cheap_z: float = -0.25,
    expensive_z: float = 0.5,
) -> str:
    """热度×估值象限分类（v2.4）。

    - 热门且便宜：热度达标 + 板块 PE Z ≤ cheap_z → 估值修复先锋（最优）
    - 热门且贵：热度达标 + Z ≥ expensive_z → 追高警惕
    - 冷门低估：热度不足 + Z ≤ -0.5 → 左侧耐心
    - 冷门高估：热度不足 + Z ≥ expensive_z → 回避
    - 其他 → 中性
    """
    hot = _safe_float(heat_score) >= hot_threshold
    z = _safe_float(pe_zscore)
    if hot:
        if z <= cheap_z:
            return "热门且便宜"
        if z >= expensive_z:
            return "热门且贵"
        return "中性"
    if z <= -0.5:
        return "冷门低估"
    if z >= expensive_z:
        return "冷门高估"
    return "中性"


def attach_sector_valuation(
    hot_sectors: list[SectorHeatStats],
    profiles: dict[str, dict],
    min_heat_score: float = 60.0,
) -> None:
    """把估值画像/象限写入热门板块统计（原地修改，v2.4）。"""
    for hs in hot_sectors:
        prof = (profiles or {}).get(hs.sector)
        if not prof:
            hs.valuation_level = ""
            hs.quadrant = "中性"
            continue
        hs.pe_median = prof.get("pe_median", 0.0)
        hs.pb_median = prof.get("pb_median", 0.0)
        hs.pe_weighted = prof.get("pe_weighted", 0.0)
        hs.pe_zscore = prof.get("pe_zscore", 0.0)
        hs.valuation_level = prof.get("valuation_level", "")
        hs.quadrant = classify_heat_value_quadrant(
            hs.heat_score, hs.pe_zscore, hot_threshold=min_heat_score)


# ============================================================
# 5.7 估值偏离度评分（v2.4 新增）
# ============================================================

def compute_divergence_score(
    bargain: dict,
    heat_score: float,
    fin: dict | None = None,
    quant: dict | None = None,
) -> dict:
    """热门板块个股估值偏离度评分（0-100，v2.4）。

    衡量「板块热、个股冷」的补涨偏离强度，构成：
    - 便宜度 50 分：cheap_score × 0.5（相对板块中位折价）
    - 板块热度 20 分：heat_score × 0.2（修复催化剂强度）
    - 基本面质量 15 分：ROE≥8 满分 / ROE>0 半分 / 亏损低分；
      高增长（revenue_yoy ≥20%）不再额外加分避免追题材；无财务数据给中性 7 分
    - 资金确认 15 分：聪明钱综合分 ≥60 满分 / ≥50 次满 / ≥40 中性；
      无量化数据给中性 7 分（不阻断筛选）

    Args:
        bargain: compute_bargain_score 输出（需含 cheap_score）
        heat_score: 所属板块热度分
        fin: 财务 dict（roe/revenue_yoy，可选）
        quant: 量化信号 dict（smart_money_score，可选）

    Returns:
        {divergence_score, divergence_level, quality_points, flow_points,
         quality_note, flow_note}
    """
    cheap = min(100.0, max(0.0, _safe_float(bargain.get("cheap_score"))))
    heat = min(100.0, max(0.0, _safe_float(heat_score)))
    cheap_pts = cheap * 0.5
    heat_pts = heat * 0.2

    # 基本面质量（15 分）
    if fin:
        roe = _safe_float(fin.get("roe"))
        if roe >= 8.0:
            quality_pts, quality_note = 15.0, f"ROE {roe:.1f}% 优质"
        elif roe > 0:
            quality_pts, quality_note = 9.0, f"ROE {roe:.1f}% 一般"
        else:
            quality_pts, quality_note = 3.0, "盈利能力弱/亏损"
    else:
        quality_pts, quality_note = 7.0, "无财务数据（中性）"

    # 资金确认（15 分）
    if quant:
        sm = _safe_float(quant.get("smart_money_score"), default=50.0)
        if sm >= 60:
            flow_pts, flow_note = 15.0, f"聪明钱 {sm:.0f} 分确认"
        elif sm >= 50:
            flow_pts, flow_note = 10.0, f"聪明钱 {sm:.0f} 分偏强"
        elif sm >= 40:
            flow_pts, flow_note = 7.0, f"聪明钱 {sm:.0f} 分中性"
        else:
            flow_pts, flow_note = 3.0, f"聪明钱 {sm:.0f} 分偏弱（资金未确认）"
    else:
        flow_pts, flow_note = 7.0, "无资金流数据（中性）"

    total = round(min(100.0, cheap_pts + heat_pts + quality_pts + flow_pts), 1)
    if total >= 75:
        level = "强偏离"
    elif total >= 60:
        level = "中度偏离"
    elif total >= 45:
        level = "轻度偏离"
    else:
        level = "弱偏离"
    return {
        "divergence_score": total,
        "divergence_level": level,
        "quality_points": round(quality_pts, 1),
        "flow_points": round(flow_pts, 1),
        "quality_note": quality_note,
        "flow_note": flow_note,
    }


# ============================================================
# 5.8 板块资金流持续性（v2.4 新增）
# ============================================================

def analyze_flow_sustainability(
    flow_today: list[dict] | None,
    flow_3d: list[dict] | None = None,
    flow_5d: list[dict] | None = None,
) -> dict[str, dict]:
    """多周期板块资金流交叉 → 持续性分类（v2.4）。

    规则（基于主力净占比 main_net_pct）：
    - 今日/3日/5日 均 >0 → 持续流入（最健康）
    - 今日>0 但 5日≤0 → 短期回流（可能是超跌反弹，持续性存疑）
    - 今日/3日/5日 均 <0 → 持续流出
    - 今日<0 但 5日≥0 → 短期回撤（长周期仍在流入）
    - 其余 → 反复震荡
    缺 3日/5日数据时仅按今日方向给出「单日流入/单日流出/震荡」。

    Args:
        flow_today: 今日板块资金流列表
        flow_3d: 3 日周期（可选）
        flow_5d: 5 日周期（可选）

    Returns:
        {sector: {pct_1d, pct_3d, pct_5d, sustainability}}
    """
    def _pct_map(rows: list[dict] | None) -> dict[str, float]:
        return {
            str(r.get("sector", "") or ""): _safe_float(r.get("main_net_pct"))
            for r in (rows or []) if r.get("sector")
        }

    m1 = _pct_map(flow_today)
    m3 = _pct_map(flow_3d)
    m5 = _pct_map(flow_5d)

    out: dict[str, dict] = {}
    for sector, p1 in m1.items():
        p3 = m3.get(sector)
        p5 = m5.get(sector)
        item = {"pct_1d": round(p1, 2),
                "pct_3d": None if p3 is None else round(p3, 2),
                "pct_5d": None if p5 is None else round(p5, 2)}
        if p3 is None and p5 is None:
            if p1 > 0:
                label = "单日流入"
            elif p1 < 0:
                label = "单日流出"
            else:
                label = "震荡"
        elif p1 > 0 and (p3 is None or p3 > 0) and (p5 is None or p5 > 0):
            label = "持续流入"
        elif p1 > 0 and (p5 is not None and p5 <= 0):
            label = "短期回流"
        elif p1 < 0 and (p3 is None or p3 < 0) and (p5 is None or p5 < 0):
            label = "持续流出"
        elif p1 < 0 and (p5 is not None and p5 >= 0):
            label = "短期回撤"
        else:
            label = "反复震荡"
        item["sustainability"] = label
        out[sector] = item
    return out


# ============================================================
# 内部工具
# ============================================================

def _peer_zscore(value: float, peers: list[float]) -> float:
    """样本 Z-Score（样本标准差 ÷(n-1)；样本 <2 或标准差 0 时返回 0）。"""
    vals = [v for v in peers if v > 0]
    v = _safe_float(value)
    if len(vals) < 2 or v <= 0:
        return 0.0
    mean = sum(vals) / len(vals)
    var = sum((x - mean) ** 2 for x in vals) / (len(vals) - 1)
    std = math.sqrt(var)
    if std <= 0:
        return 0.0
    return (v - mean) / std


def _safe_float(v: Any, default: float = 0.0) -> float:
    if v is None:
        return default
    try:
        f = float(v)
        return f if not (math.isnan(f) or math.isinf(f)) else default
    except (TypeError, ValueError):
        return default
