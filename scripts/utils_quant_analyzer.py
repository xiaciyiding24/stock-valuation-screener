#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""量化分析工具（quant_analyzer.py）。

v2.1 新增：个股层面的资金流向 / 动量 / 综合「聪明钱」信号。

核心能力：
1. **资金流信号**（compute_fund_flow_signal）：主力净流入趋势 → 净流入/净流出/中性
2. **动量信号**（compute_momentum_signal）：基于历史市值/PE 序列的近 N 日动量
3. **聪明钱综合分**（compute_smart_money_score）：0-100 机构资金强度
4. **融资融券信号**（compute_margin_signal）：可选，余额变动方向（优雅降级）

设计要点：
- 纯 stdlib + math（无外部依赖）
- 所有输入容错：缺失/异常数据按中性信号处理，不阻断主流程
- 供 valuation_analyzer / 报告层复用（作为估值偏离的辅助校验维度）
"""
from __future__ import annotations

import math
import logging
from dataclasses import dataclass
from dataclasses import field
from typing import Any

log = logging.getLogger(__name__)


@dataclass
class QuantSignal:
    """个股量化信号结果。"""
    code: str = ""
    main_net_inflow: float = 0.0        # 最近一日主力净流入（元）
    main_net_inflow_5d: float = 0.0     # 近 5 日累计主力净流入（元）
    flow_signal: str = ""               # 净流入/净流出/中性
    flow_strength: float = 0.0          # 0-100 资金强度
    momentum_signal: str = ""           # 动量向上/动量向下/中性
    smart_money_score: float = 0.0      # 0-100 综合机构资金强度
    margin_signal: str = ""             # 融资净买入/融资净偿还/中性
    activity_signal: str = ""           # v2.4：放量活跃/中性/缩量（量比+换手率）
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "main_net_inflow": round(self.main_net_inflow, 2),
            "main_net_inflow_5d": round(self.main_net_inflow_5d, 2),
            "flow_signal": self.flow_signal,
            "flow_strength": round(self.flow_strength, 2),
            "momentum_signal": self.momentum_signal,
            "smart_money_score": round(self.smart_money_score, 2),
            "margin_signal": self.margin_signal,
            "activity_signal": self.activity_signal,
            "notes": self.notes,
        }


def compute_fund_flow_signal(
    code: str,
    fund_flow: list[dict] | None,
    total_mcap: float = 0.0,
) -> QuantSignal:
    """主力资金流信号（基于最近 1 日 + 近 5 日累计）。

    Args:
        code: 股票代码
        fund_flow: 资金流序列 [{date, main_net_inflow, main_net_pct, ...}, ...]，
                   按时间倒序（最新在前）或正序均可，自动取最近 5 条
        total_mcap: 总市值（元），用于把净流入换算为市值占比

    Returns:
        QuantSignal（flow_signal/flow_strength 已填充）
    """
    q = QuantSignal(code=code)
    flows = [f for f in (fund_flow or []) if isinstance(f, dict)]
    if not flows:
        q.flow_signal = "中性"
        q.notes.append("无资金流数据")
        return q

    # 按日期倒序排列，取最近 5 条
    flows = sorted(flows, key=lambda f: str(f.get("date", "")), reverse=True)
    recent = flows[:5]

    latest = _safe_float(recent[0].get("main_net_inflow"))
    sum_5d = sum(_safe_float(f.get("main_net_inflow")) for f in recent)

    q.main_net_inflow = latest
    q.main_net_inflow_5d = sum_5d

    # 信号方向：最近一日 + 近 5 日同向才给强信号
    if latest > 0 and sum_5d > 0:
        q.flow_signal = "净流入"
    elif latest < 0 and sum_5d < 0:
        q.flow_signal = "净流出"
    else:
        q.flow_signal = "中性"

    # 资金强度（0-100）：近 5 日净流入占市值比例，0.5% 为满分
    if total_mcap > 0:
        pct_of_mcap = sum_5d / total_mcap * 100
        q.flow_strength = round(min(100.0, max(0.0, pct_of_mcap / 0.5 * 100)), 2)
    else:
        # 无市值时退化为按净流入绝对量粗估（±10 亿对应 ±100）
        q.flow_strength = round(min(100.0, max(0.0, abs(sum_5d) / 1e9 * 10)), 2)

    return q


def compute_momentum_signal(
    code: str,
    history: Any,
    lookback: int = 20,
) -> QuantSignal:
    """近 N 日动量信号（基于历史市值序列；市值缺失时用 PE 反向代理）。

    Args:
        code: 股票代码
        history: 历史序列 —— list[{date, pe, pb, mcap}, ...] 或
                 dict{pe_series, pb_series, mcap_series, periods}
        lookback: 回看条数（样本数据为季度序列时仍适用）

    Returns:
        QuantSignal（momentum_signal 已填充）
    """
    q = QuantSignal(code=code)
    mcap_series = _extract_series(history, "mcap")
    pe_series = _extract_series(history, "pe")

    if len(mcap_series) >= 3:
        window = mcap_series[-lookback:] if len(mcap_series) > lookback else mcap_series
        first, last = window[0], window[-1]
        if first > 0:
            change = (last - first) / first * 100
            if change >= 5:
                q.momentum_signal = "动量向上"
            elif change <= -5:
                q.momentum_signal = "动量向下"
            else:
                q.momentum_signal = "中性"
            return q

    # 退路：PE 下行（估值收缩）视为相对改善
    if len(pe_series) >= 3:
        window = pe_series[-lookback:] if len(pe_series) > lookback else pe_series
        first, last = window[0], window[-1]
        if first > 0:
            change = (first - last) / first * 100  # PE 降 → 正
            if change >= 10:
                q.momentum_signal = "动量向上"
            elif change <= -10:
                q.momentum_signal = "动量向下"
            else:
                q.momentum_signal = "中性"
            return q

    q.momentum_signal = "中性"
    q.notes.append("无历史序列，动量按中性")
    return q


def _extract_series(history: Any, key: str) -> list[float]:
    """从 history（list 或 dict 形式）提取数值序列。"""
    out: list[float] = []
    if not history:
        return out
    if isinstance(history, dict):
        # dict 形式：{mcap_series: [...], pe_series: [...], ...}
        for k, v in history.items():
            if key in k and isinstance(v, list):
                out = [_safe_float(x) for x in v]
                break
    elif isinstance(history, list):
        for p in history:
            if not isinstance(p, dict):
                continue
            for k, v in p.items():
                if key in k and isinstance(v, (int, float)):
                    out.append(_safe_float(v))
                    break
    return [x for x in out if x > 0]


def compute_margin_signal(
    code: str,
    margin: list[dict] | None,
) -> QuantSignal:
    """融资融券信号（余额变动方向，可选；无数据时优雅降级为中性）。

    Args:
        code: 股票代码
        margin: 融资余额序列 [{date, balance(元), change(元)}, ...]，
                或 [{date, balance, balance_change}, ...]

    Returns:
        QuantSignal（margin_signal 已填充）
    """
    q = QuantSignal(code=code)
    rows = [m for m in (margin or []) if isinstance(m, dict)]
    if len(rows) < 2:
        q.margin_signal = "中性"
        return q

    rows = sorted(rows, key=lambda m: str(m.get("date", "")), reverse=True)
    latest = rows[0]
    prev = rows[1]
    bal_now = _safe_float(latest.get("balance", latest.get("融资余额")))
    bal_prev = _safe_float(prev.get("balance", prev.get("融资余额")))

    if bal_now > 0 and bal_prev > 0:
        change = bal_now - bal_prev
        if change > 0:
            q.margin_signal = "融资净买入"
        elif change < 0:
            q.margin_signal = "融资净偿还"
        else:
            q.margin_signal = "中性"
    else:
        q.margin_signal = "中性"
    return q


def compute_smart_money_score(
    q: QuantSignal | None,
    weights: dict | None = None,
) -> float:
    """综合「聪明钱」强度评分（0-100）。

    基准 50（中性）：
    - 资金流 ±30：净流入方向 +20，强度 ≥60 再 +10；净流出方向 -20，强度 ≥60 再 -10
    - 动量 ±10：动量向上 +10，动量向下 -10

    Args:
        q: QuantSignal（含 flow_signal/flow_strength/momentum_signal）
        weights: 自定义权重（预留，默认 None 用内置权重）

    Returns:
        0-100 综合分
    """
    if q is None:
        return 50.0
    score = 50.0

    # 资金流（±30）
    if q.flow_signal == "净流入":
        score += 20
        if q.flow_strength >= 60:
            score += 10
    elif q.flow_signal == "净流出":
        score -= 20
        if q.flow_strength >= 60:
            score -= 10

    # 动量（±10）
    if q.momentum_signal == "动量向上":
        score += 10
    elif q.momentum_signal == "动量向下":
        score -= 10

    return round(min(100.0, max(0.0, score)), 2)


def smart_money_level(score: float) -> str:
    """聪明钱综合分 → 等级标签。"""
    if score >= 70:
        return "强"
    if score >= 55:
        return "偏强"
    if score > 45:
        return "中性"
    if score >= 30:
        return "偏弱"
    return "弱"


def compute_activity_signal(stock: dict | None) -> dict:
    """个股活跃度信号（v2.4 新增，基于量比 + 换手率）。

    规则：
    - 量比 ≥2 或 换手率 ≥8% → 放量活跃（资金关注度上升）
    - 量比 ≤0.5 且 换手率 <1% → 缩量（关注度低）
    - 其余 → 中性
    字段缺失（无 volume_ratio/turnover_rate）时返回中性不阻断。

    Returns:
        {activity_signal, volume_ratio, turnover_rate}
    """
    stock = stock or {}
    vr = _safe_float(stock.get("volume_ratio"))
    tr = _safe_float(stock.get("turnover_rate"))
    if vr <= 0 and tr <= 0:
        signal = "中性"
    elif vr >= 2.0 or tr >= 8.0:
        signal = "放量活跃"
    elif 0 < vr <= 0.5 and tr < 1.0:
        signal = "缩量"
    else:
        signal = "中性"
    return {"activity_signal": signal, "volume_ratio": round(vr, 2),
            "turnover_rate": round(tr, 2)}


def analyze_stock_quant(
    code: str,
    fund_flow: list[dict] | None = None,
    history: Any = None,
    stock: dict | None = None,
    margin: list[dict] | None = None,
    anomaly: dict | None = None,
) -> QuantSignal:
    """一站式个股量化分析（资金流 + 动量 + 聪明钱综合分 + 可选融资融券）。

    v2.4：stock 含 volume_ratio/turnover_rate 时附加活跃度信号，
    「净流入 + 放量活跃」共振时聪明钱分 +5（资金面交叉确认）。
    v2.5：anomaly（底部异动告警 dict，含 level/fund_signal）参与共振：
    强/中级异动 + 净流入 → 再 +5（低位放量吸筹交叉确认）。

    Args:
        code: 股票代码
        fund_flow: 资金流序列
        history: 历史估值序列
        stock: 股票基础数据（用于 total_mcap；v2.4 另用 volume_ratio/turnover_rate）
        margin: 融资融券序列（可选）
        anomaly: 底部异动告警 dict（v2.5，可选；full_anomaly_monitor 输出）

    Returns:
        QuantSignal 全字段填充
    """
    stock = stock or {}
    total_mcap = _safe_float(stock.get("total_mcap"))
    q = compute_fund_flow_signal(code, fund_flow, total_mcap)
    m = compute_momentum_signal(code, history)
    q.momentum_signal = m.momentum_signal
    q.notes.extend(m.notes)
    q.smart_money_score = compute_smart_money_score(q)
    # v2.4：活跃度信号（量比/换手率）与资金流共振确认
    act = compute_activity_signal(stock)
    q.activity_signal = act["activity_signal"]
    if act["activity_signal"] == "放量活跃" and q.flow_signal == "净流入":
        q.smart_money_score = round(min(100.0, q.smart_money_score + 5), 2)
        q.notes.append("放量+净流入共振（v2.4 活跃度确认）")
    # v2.5：底部异动信号与资金流共振（低位放量吸筹交叉确认）
    anomaly = anomaly or {}
    if anomaly.get("level") in ("强", "中") and q.flow_signal == "净流入":
        q.smart_money_score = round(min(100.0, q.smart_money_score + 5), 2)
        q.notes.append("底部异动+净流入共振（v2.5 低位吸筹确认）")
    if margin is not None:
        mg = compute_margin_signal(code, margin)
        q.margin_signal = mg.margin_signal
    return q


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
