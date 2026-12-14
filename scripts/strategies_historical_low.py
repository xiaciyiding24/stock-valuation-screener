#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略 ③：历史分位低估（市值/估值跌破历史最低分位）。

判定逻辑：
1. 拉取近 N 年（默认 5 年）季度 PE/PB/市值 序列
2. 计算当前 PE/PB/市值 在历史序列中的百分位
3. 任一指标（PE/PB/市值）百分位 < 配置阈值即触发
4. 历史样本点 < min_samples 不参与判断

输出 reason 字段为自然语言，含历史最低/中位数对比。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


def _percentile_in_history(series: list[float], current: float) -> tuple[float, float, float]:
    """返回 (百分位, 历史最低, 历史中位数)。"""
    if not series:
        return 0.0, 0.0, 0.0
    sorted_s = sorted(series)
    below = sum(1 for v in sorted_s if v < current)
    equal = sum(1 for v in sorted_s if v == current)
    pct = (below + 0.5 * equal) / len(sorted_s) * 100
    return pct, sorted_s[0], sorted_s[len(sorted_s) // 2]


def screen(stock: dict, fin: dict, history: dict | list, notices: list, cfg: dict) -> list[dict]:
    """历史分位筛选。

    history 参数支持两种格式：
    - list[dict]: 由 data_fetcher.fetch_history 返回的 [{date, pe, pb, mcap}, ...]
    - dict: sample 格式 {pe_series, pb_series, mcap_series}
    """
    pe = stock.get("pe_ttm", 0)
    pb = stock.get("pb", 0)
    mcap = stock.get("total_mcap", 0)
    industry = stock.get("industry", "")

    # 归一化 history 为序列字典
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

    # 过滤掉 0 / None
    pe_series = [x for x in pe_series if x > 0]
    pb_series = [x for x in pb_series if x > 0]
    mcap_series = [x for x in mcap_series if x > 0]

    n = len(pe_series)
    if n < cfg["min_samples"]:
        return []

    pe_pct, pe_min, pe_med = _percentile_in_history(pe_series, pe)
    pb_pct, pb_min, pb_med = _percentile_in_history(pb_series, pb)
    mcap_pct, mcap_min, mcap_med = _percentile_in_history(mcap_series, mcap)

    triggered = []
    if pe_pct <= cfg["pe_percentile_max"]:
        triggered.append("PE")
    if pb_pct <= cfg["pb_percentile_max"]:
        triggered.append("PB")
    if mcap_pct <= cfg["mcap_percentile_max"]:
        triggered.append("市值")

    if not triggered:
        return []

    # 评分：百分位越低分越高
    avg_pct = (
        (pe_pct if "PE" in triggered else 100)
        + (pb_pct if "PB" in triggered else 100)
        + (mcap_pct if "市值" in triggered else 100)
    ) / len(triggered)
    score = max(0, min(100, int((1 - avg_pct / 100) * 100)))

    details = []
    if "PE" in triggered:
        details.append(f"PE-TTM {pe:.1f}（百分位 {pe_pct:.0f}%，近 {cfg['lookback_years']} 年最低 {pe_min:.1f}）")
    if "PB" in triggered:
        details.append(f"PB {pb:.2f}（百分位 {pb_pct:.0f}%，近 {cfg['lookback_years']} 年最低 {pb_min:.2f}）")
    if "市值" in triggered:
        details.append(f"市值 {mcap:.0f}亿（百分位 {mcap_pct:.0f}%，近 {cfg['lookback_years']} 年最低 {mcap_min:.0f}）")

    reason = f"历史分位低估：{'；'.join(details)}。" \
             f"基于近 {cfg['lookback_years']} 年 {n} 个季度数据测算。"

    return [{
        "code": stock["code"],
        "name": stock["name"],
        "industry": industry,
        "strategy_id": 3,
        "strategy_name": "历史分位低估",
        "score": score,
        "reason": reason,
        "detail": {
            "pe_ttm": pe,
            "pb": pb,
            "total_mcap": mcap,
            "samples": n,
            "pe_percentile": round(pe_pct, 1),
            "pb_percentile": round(pb_pct, 1),
            "mcap_percentile": round(mcap_pct, 1),
            "pe_min": pe_min,
            "pb_min": pb_min,
            "mcap_min": mcap_min,
            "triggered_indicators": triggered,
        },
    }]
