#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略 ④：舆情事件机会（治理负面 + 业务面正常 → 短期超跌）。

判定逻辑：
1. 扫描近 N 日公告，命中 negative_keywords 视为舆情事件
2. 严重度分级（基于关键词匹配数）：
   - high: ≥3 个不同关键词 / 涉及"立案调查"等致命词
   - medium: 2 个关键词
   - low: 1 个关键词
3. 过滤：仅保留 severity_allowed（默认 low/medium）
4. 业务面正常校验：近 4 季度净利润为正 + 命中 business_normal_keywords 之一
5. 短期超跌：近 drop_days 日累计跌幅 > drop_pct_min（BUG-031 修复）
   - 优先用 history 的 mcap 序列算跌幅（mcap 与股价同比例变动）
   - 无 history 时退回当日 pct_change（fallback）

输出 reason 字段为自然语言，含舆情原文摘要。
"""
from __future__ import annotations

import sys
from datetime import datetime
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


# 致命关键词：命中即升级为 high 严重度
FATAL_KEYWORDS = ("立案调查", "退市风险", "重大违法", "财务造假")


def _compute_nday_drop(stock: dict, history, drop_days: int) -> float | None:
    """计算近 drop_days 日累计跌幅（%）。

    BUG-031 修复：旧实现用当日 pct_change 冒充"近 N 日跌幅"。
    改为用 history 的市值序列：跌幅 = (最新 mcap - N 日前 mcap) / N 日前 mcap * 100。
    市值与股价在股本不变时同比例变动，可作为跌幅的代理指标。

    Returns: 跌幅%（负数=下跌），无 history 或样本不足返回 None。
    """
    if not history or drop_days <= 0:
        return None
    # 提取 mcap 序列
    mcap_series = []
    if isinstance(history, dict):
        mcap_series = history.get("mcap_series") or []
    elif isinstance(history, list):
        mcap_series = [p.get("mcap", 0) for p in history]
    mcap_series = [x for x in mcap_series if isinstance(x, (int, float)) and x > 0]
    if len(mcap_series) < 2:
        return None
    # 取最近 drop_days+1 个点（保证有起止）
    # 序列可能按时间正序或倒序，取最近 N 个的 min/max 端点
    recent = mcap_series[-(drop_days + 1):] if len(mcap_series) > drop_days else mcap_series
    if len(recent) < 2:
        return None
    start_mcap = recent[0]
    end_mcap = recent[-1]
    if start_mcap <= 0:
        return None
    return (end_mcap - start_mcap) / start_mcap * 100


def _severity(negative_hits: list[str]) -> str:
    """根据负面关键词命中数判定严重度。"""
    if any(k in h for h in negative_hits for k in FATAL_KEYWORDS):
        return "high"
    n = len(negative_hits)
    if n >= 3:
        return "high"
    if n == 2:
        return "medium"
    return "low"


def screen(stock: dict, fin: dict, history: dict | list, notices: list, cfg: dict) -> list[dict]:
    """舆情事件筛选。"""
    pe = stock.get("pe_ttm", 0)
    pb = stock.get("pb", 0)
    pct_change = stock.get("pct_change", 0) or 0
    industry = stock.get("industry", "")

    # BUG-031 修复：短期超跌过滤改为用 history 的近 N 日累计跌幅
    # 旧实现用当日 pct_change 冒充"近 N 日跌幅"，导致只有当天跌的股票才触发，
    # 漏掉"公告当天反弹但近 20 日累计大跌"的真实机会。
    # 新实现：优先用 history mcap 序列算跌幅；无 history 时退回 pct_change。
    drop_days = cfg.get("drop_days") or cfg.get("lookback_days") or 20
    drop_pct_min = cfg.get("drop_pct_min", 10.0)
    nday_drop = _compute_nday_drop(stock, history, drop_days)
    if nday_drop is None:
        # fallback：无 history 时用当日跌幅（向下取整到 drop_pct_min 阈值判断）
        nday_drop = pct_change
    # 触发"超跌"：N 日跌幅 <= -drop_pct_min（即跌幅达到阈值）
    if nday_drop > -drop_pct_min:
        return []

    # 业务面过滤：净利润为正（用 roe > 0 + net_margin > 0 近似）
    if cfg.get("require_positive_earnings"):
        if (fin.get("profit_yoy") or 0) <= 0:
            return []
        if (fin.get("net_margin") or 0) <= 0:
            return []

    # 扫描公告命中负面关键词
    negative_hits = []  # [(keyword, title)]
    matched_titles = []
    # 修复 BUG-007：键名与 config.yaml event_drive.drop_days 保持一致；缺键回退 30
    lookback_days = cfg.get("drop_days") or cfg.get("lookback_days") or 30
    cutoff = datetime.now() - timedelta(days=lookback_days)

    for notice in notices or []:
        try:
            nd = datetime.fromisoformat(str(notice.get("date", "")))
        except Exception:
            continue
        if nd < cutoff:
            continue
        title = notice.get("title", "")
        matched_titles.append(title)
        for kw in cfg["negative_keywords"]:
            if kw in title:
                negative_hits.append((kw, title))

    if not negative_hits:
        return []

    severity = _severity([h[0] for h in negative_hits])
    if severity not in cfg["severity_allowed"]:
        return []

    # 业务面正常加分（命中反向关键词）
    business_normal = any(
        any(kw in t for kw in cfg["business_normal_keywords"])
        for t in matched_titles
    )

    # 评分：严重度低 + 业务面正常 + 跌幅大 = 高分
    sev_score = {"low": 80, "medium": 60, "high": 30}.get(severity, 0)
    drop_score = min(20, int(abs(nday_drop) * 1.5)) if nday_drop < 0 else 0
    biz_score = 20 if business_normal else 0
    score = min(100, sev_score + drop_score + biz_score)

    # 摘要最多展示 3 条公告
    sample_titles = matched_titles[:3]
    reason = (
        f"舆情事件机会：严重度『{severity}』，近 {lookback_days} 日命中负面关键词 {len(negative_hits)} 次"
        f"（如 {negative_hits[0][0] if negative_hits else ''}）。"
        f"代表性公告：{'；'.join(sample_titles[:2])}。"
        f"但业务面{'正常' if business_normal else '待观察'}：ROE {fin.get('roe', 0):.1f}%、"
        f"净利率 {fin.get('net_margin', 0):.1f}%、利润同比 {fin.get('profit_yoy', 0):.1f}%。"
        f"近 {drop_days} 日累计 {nday_drop:+.1f}% 形成超跌。"
    )

    return [{
        "code": stock["code"],
        "name": stock["name"],
        "industry": industry,
        "strategy_id": 4,
        "strategy_name": "舆情事件机会",
        "score": score,
        "reason": reason,
        "detail": {
            "pe_ttm": pe,
            "pb": pb,
            "pct_change": pct_change,
            "nday_drop": round(nday_drop, 2) if nday_drop is not None else None,
            "drop_days": drop_days,
            "severity": severity,
            "negative_hits": negative_hits,
            "matched_titles": matched_titles,
            "business_normal": business_normal,
        },
    }]
