#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略 ①：绝对估值低估。

判定逻辑：
1. 财务质量过滤：ROE > min_roe（避免价值陷阱）
2. 综合 DCF / DDM / PEG 信号：
   - DCF 内在价值相对当前市值低估 margin_pct% 以上
   - 或 PEG < peg_max（PE/g < 1 视为低估）
   - 或 DDM 适用（稳定分红 + 股息率 > ddm_min_div_yield）
3. 三者任一命中即触发，score 按命中数累加

输出 reason 字段为自然语言，详细列出每项指标。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


def _peg(pe_ttm: float, growth_pct: float) -> float | None:
    """PEG = PE / 增长率(%)，增长率 <= 0 返回 None（无意义）。"""
    if growth_pct is None or growth_pct <= 0:
        return None
    return pe_ttm / growth_pct


def screen(stock: dict, fin: dict, history: list, notices: list, cfg: dict) -> list[dict]:
    """绝对估值筛选。"""
    pe = stock.get("pe_ttm", 0)
    pb = stock.get("pb", 0)
    industry = stock.get("industry", "")
    roe = fin.get("roe", 0) or 0
    div_yield = fin.get("div_yield", 0) or 0
    growth = fin.get("revenue_yoy", 0) or 0

    # 财务质量过滤
    if roe < cfg["min_roe"]:
        return []

    signals = []
    score = 0

    # 信号 A：DCF 内在价值低估
    intrinsic_margin = fin.get("intrinsic_margin_pct")
    if intrinsic_margin is not None and intrinsic_margin >= cfg["margin_pct"]:
        signals.append(f"DCF 内在价值较当前市值高 {intrinsic_margin:.1f}%")
        score += 40

    # 信号 B：PEG 低估
    peg = _peg(pe, growth)
    if peg is not None and peg < cfg["peg_max"]:
        signals.append(f"PEG = {peg:.2f}（< {cfg['peg_max']}）")
        score += 35

    # 信号 C：DDM 适用（稳定高分红）
    if div_yield >= cfg["ddm_min_div_yield"]:
        signals.append(f"股息率 {div_yield:.2f}% 满足 DDM 适用条件")
        score += 25

    if not signals:
        return []

    reason = f"绝对估值低估：{'；'.join(signals)}。" \
             f"当前 PE-TTM {pe:.1f} / PB {pb:.2f}，ROE {roe:.1f}%，" \
             f"收入增速 {growth:.1f}%。"

    return [{
        "code": stock["code"],
        "name": stock["name"],
        "industry": industry,
        "strategy_id": 1,
        "strategy_name": "绝对估值低估",
        "score": min(100, score),
        "reason": reason,
        "detail": {
            "pe_ttm": pe,
            "pb": pb,
            "roe": roe,
            "growth": growth,
            "div_yield": div_yield,
            "peg": peg,
            "intrinsic_margin_pct": intrinsic_margin,
            "signals": signals,
        },
    }]
