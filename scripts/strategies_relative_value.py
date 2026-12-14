#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略 ②：相对估值低估（同板块同类型对比）。

判定逻辑：
1. 按行业分组，计算每只股票在板块内的 PE/PB 百分位
2. 业务质量过滤：ROE > min_roe + 收入 CAGR > min_revenue_cagr
3. PE 百分位 < pe_percentile_max 且 PB 百分位 < pb_percentile_max 即触发
4. 板块内股票数 < min_peers 不参与对比（避免小样本偏差）

输出 reason 字段为自然语言，含板块中位数对比。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


def _percentile(values: list[float], target: float) -> float:
    """计算 target 在 values 中的百分位（rank-based）。"""
    if not values:
        return 0.0
    sorted_v = sorted(values)
    below = sum(1 for v in sorted_v if v < target)
    equal = sum(1 for v in sorted_v if v == target)
    return (below + 0.5 * equal) / len(sorted_v) * 100


def screen(stock: dict, fin: dict, history: list, notices: list, cfg: dict, *, peers: list[dict] | None = None) -> list[dict]:
    """相对估值筛选。

    peers: 同行业其他股票列表（universe 级别），含 pe_ttm/pb/roe/growth。
    调用方负责按 industry 聚合后传入。
    """
    pe = stock.get("pe_ttm", 0)
    pb = stock.get("pb", 0)
    industry = stock.get("industry", "")
    roe = fin.get("roe", 0) or 0
    growth = fin.get("revenue_yoy", 0) or 0

    # 业务质量过滤
    if roe < cfg["min_roe"] or growth < cfg["min_revenue_cagr"]:
        return []

    # peers 由调用方提供；若未提供则跳过（策略层无法单股判断）
    if not peers or len(peers) < cfg["min_peers"]:
        return []

    peer_pes = [p["pe_ttm"] for p in peers if p.get("pe_ttm", 0) > 0]
    peer_pbs = [p["pb"] for p in peers if p.get("pb", 0) > 0]

    if not peer_pes or not peer_pbs:
        return []

    pe_pct = _percentile(peer_pes, pe)
    pb_pct = _percentile(peer_pbs, pb)

    if pe_pct > cfg["pe_percentile_max"] or pb_pct > cfg["pb_percentile_max"]:
        return []

    peer_pe_median = sorted(peer_pes)[len(peer_pes) // 2]
    peer_pb_median = sorted(peer_pbs)[len(peer_pbs) // 2]

    # 评分：百分位越低分越高
    score = max(0, min(100, int((1 - pe_pct / 100) * 50 + (1 - pb_pct / 100) * 50)))

    reason = (
        f"相对低估：在『{industry}』板块（共 {len(peers)} 只）中，"
        f"PE-TTM {pe:.1f}（百分位 {pe_pct:.0f}%，行业中位数 {peer_pe_median:.1f}）、"
        f"PB {pb:.2f}（百分位 {pb_pct:.0f}%，行业中位数 {peer_pb_median:.2f}）。"
        f"但 ROE {roe:.1f}% 与增速 {growth:.1f}% 优于阈值，业务面良好。"
    )

    return [{
        "code": stock["code"],
        "name": stock["name"],
        "industry": industry,
        "strategy_id": 2,
        "strategy_name": "相对估值低估",
        "score": score,
        "reason": reason,
        "detail": {
            "pe_ttm": pe,
            "pb": pb,
            "roe": roe,
            "growth": growth,
            "pe_percentile": round(pe_pct, 1),
            "pb_percentile": round(pb_pct, 1),
            "industry_median_pe": round(peer_pe_median, 2),
            "industry_median_pb": round(peer_pb_median, 2),
            "industry_size": len(peers),
        },
    }]
