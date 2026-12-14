#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略 ⑥：高股息红利机会（v1.4 新增）。

判定逻辑：
1. 股息率 > 高分红阈值（如 5%）
2. ROE > 业务良好阈值（如 8%）
3. PB < 估值合理阈值（如 5）
4. 分红稳定性：近 3 年是否连续分红（用 div_payout_ratio > 0 近似）
5. 收入增速 > 0（业务仍在增长，避免价值陷阱）

与策略① DDM 互补：DDM 适合单股深度判断，本策略适合批量筛选红利低洼。

输出 reason 字段为自然语言，含分红稳定性评估。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


def _safe_float(val, default: float = 0.0) -> float:
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s or s.lower() in ("nan", "none", "-", "--", "null"):
        return default
    try:
        return float(s)
    except (ValueError, TypeError):
        return default


def screen(stock: dict, fin: dict, history: list, notices: list, cfg: dict) -> list[dict]:
    """高股息红利筛选。

    Args:
        stock: 股票基础数据（含 pb/price/pct_change）
        fin: 财务数据（含 div_yield/roe/revenue_yoy/profit_yoy/div_payout_ratio）
        history: 历史序列（本策略不直接使用，保留接口一致）
        notices: 公告列表（本策略不直接使用）
        cfg: 配置
            {
              "min_div_yield": 5.0,    # 最低股息率 %
              "min_roe": 8.0,          # 最低 ROE %
              "max_pb": 5.0,           # 最高 PB
              "min_revenue_yoy": 0.0,  # 最低收入增速 %
              "min_payout_ratio": 10.0, # 最低分红率 %
            }
    """
    code = stock.get("code", "")
    name = stock.get("name", "")
    industry = stock.get("industry", "")

    div_yield = _safe_float(fin.get("div_yield"))
    roe = _safe_float(fin.get("roe"))
    pb = _safe_float(stock.get("pb"))
    revenue_yoy = _safe_float(fin.get("revenue_yoy"))
    payout_ratio = _safe_float(fin.get("div_payout_ratio"))

    min_div = cfg.get("min_div_yield", 5.0)
    min_roe = cfg.get("min_roe", 8.0)
    max_pb = cfg.get("max_pb", 5.0)
    min_growth = cfg.get("min_revenue_yoy", 0.0)
    min_payout = cfg.get("min_payout_ratio", 10.0)

    # 触发条件：
# - 核心 2 项（高股息 + ROE）必须满足
# - PB 合理必须满足（高 PB 通常是估值泡沫）
# - 其他 2 项（正增长 + 稳定分红）至少满足 1 项
    checks = {
        "高股息": div_yield >= min_div,  # 核心必须项
        "ROE 良好": roe >= min_roe,  # 核心必须项
        "PB 合理": pb > 0 and pb <= max_pb,  # 必须项
        "正增长": revenue_yoy >= min_growth,
        "稳定分红": payout_ratio >= min_payout,
    }
    # 必须满足前 3 项
    if not (checks["高股息"] and checks["ROE 良好"] and checks["PB 合理"]):
        return []
    # 其他 2 项至少满足 1 项
    if not (checks["正增长"] or checks["稳定分红"]):
        return []

    passed = sum(1 for v in checks.values() if v)

    # 触发理由（不含必须项）
    failed = [k for k, v in checks.items() if not v and k not in ("高股息", "ROE 良好", "PB 合理")]
    failed_str = "；".join(failed) if failed else "全部满足"

    # 评分：股息率越高 + ROE 越高 + 条件全满足 → 高分
    score = 0
    score += min(40, div_yield * 5)  # 股息率 5% → 25 分
    score += min(30, roe * 1.5)      # ROE 15% → 22.5 分
    score += passed * 6               # 5 个条件都满足 → 30 分
    score = min(100, round(score, 1))

    reason = (
        f"高股息红利机会：股息率 {div_yield:.2f}%，ROE {roe:.1f}%，PB {pb:.2f}。"
        f"收入增速 {revenue_yoy:.1f}%，分红率 {payout_ratio:.1f}%。"
        f"满足 {passed}/5 项指标"
        f"{'（' + failed_str + '略低于阈值）' if failed else '（全部满足）'}。"
        f"适合长线分红型投资者。"
    )

    return [{
        "code": code,
        "name": name,
        "industry": industry,
        "strategy_id": 6,
        "strategy_name": "高股息红利机会",
        "score": score,
        "reason": reason,
        "detail": {
            "div_yield": div_yield,
            "roe": roe,
            "pb": pb,
            "revenue_yoy": revenue_yoy,
            "payout_ratio": payout_ratio,
            "checks_passed": passed,
            "checks_failed": failed,
        },
    }]