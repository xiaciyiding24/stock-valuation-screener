#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""简化版 DCF 内在价值估算模块（dcf_simplified.py）。

v1.3 起：当 sample/financials 中 dcf_intrinsic_value 为 null 时，
基于历史 PE 和增长率估算 DCF 内在价值，避免策略因缺失 DCF 数据而漏报。
v1.5 起：新增两阶段 Gordon DDM（estimate_intrinsic_ddm），
与历史 PE 中位数法互补：PE 法基于市场情绪均值回归，
DDM 基于现金流贴现，两者交叉验证更稳健。

方法：
- 历史 PE 中位数 × 当前 EPS = 简化内在价值（基于「均值回归」假设）
- 两阶段 Gordon DDM：高增长 N 年 + 永续增长 g（v1.5 新增）

注意：本估算为简化版，仅用于补充 DCF 数据缺口，
不替代专业 DCF 模型。
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class IntrinsicValueEstimate:
    """DCF 内在价值估算结果。"""
    code: str = ""
    name: str = ""
    intrinsic_value: float = 0.0      # 估算的内在价值（元）
    intrinsic_mcap: float = 0.0       # 估算的内在市值（元）
    current_mcap: float = 0.0         # 当前市值（元）
    margin_pct: float = 0.0           # 内在价值相对当前市值的偏离度（%）
    method: str = ""                  # 使用的估算方法
    confidence: str = "low"           # 估算置信度（low / medium / high）
    notes: list[str] = None

    def __post_init__(self):
        if self.notes is None:
            self.notes = []


def _safe_float(val, default: float = 0.0) -> float:
    if val is None:
        return default
    if isinstance(val, float) and math.isnan(val):
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def estimate_intrinsic_value(
    stock: dict,
    fin: dict,
    history: list | dict,
) -> IntrinsicValueEstimate:
    """估算 DCF 内在价值。

    Args:
        stock: 股票基础数据（含 price/total_mcap/pe_ttm）
        fin: 财务数据
        history: 历史 PE 序列
    """
    est = IntrinsicValueEstimate(
        code=stock.get("code", ""),
        name=stock.get("name", ""),
        current_mcap=_safe_float(stock.get("total_mcap")),
    )

    # 提取历史 PE 序列
    pe_series = []
    if isinstance(history, dict):
        pe_series = history.get("pe_series") or []
    elif isinstance(history, list):
        pe_series = [h.get("pe", 0) for h in history]
    pe_series = [x for x in pe_series if x > 0]

    if not pe_series or len(pe_series) < 8:
        est.notes.append("历史 PE 样本不足 8 个，无法估算")
        return est

    # 方法 1：历史 PE 中位数法（均值回归）
    sorted_pe = sorted(pe_series)
    pe_median = sorted_pe[len(sorted_pe) // 2]
    pe_mean = sum(pe_series) / len(pe_series)
    pe_min = sorted_pe[0]
    pe_max = sorted_pe[-1]

    # 取适中值（中位数更稳健）
    fair_pe = pe_median

    # 当前股价 + 当前 PE 推 EPS = price / pe_ttm
    price = _safe_float(stock.get("price"))
    pe_ttm = _safe_float(stock.get("pe_ttm"))
    if price <= 0 or pe_ttm <= 0:
        est.notes.append("当前股价或 PE 缺失，无法估算 EPS")
        return est
    eps = price / pe_ttm

    # 内在价值 = fair_pe × EPS
    est.intrinsic_value = round(fair_pe * eps, 2)
    # 估算市值：BUG-032 修复
    # 旧实现 shares_outstanding = total_mcap/price; intrinsic_mcap = intrinsic_value × shares
    # 逻辑等价于 intrinsic_mcap = current_mcap × (fair_pe / pe_ttm)，但变量名 shares_outstanding
    # 误导且 price<=0 时静默返回 0。改为直接比例公式，更清晰、无中间变量。
    if pe_ttm > 0 and est.current_mcap > 0:
        est.intrinsic_mcap = round(est.current_mcap * (fair_pe / pe_ttm), 2)
    else:
        est.intrinsic_mcap = 0.0

    # 偏离度（正=内在价值高于当前市值=低估）
    if est.current_mcap > 0 and est.intrinsic_mcap > 0:
        est.margin_pct = round((est.intrinsic_mcap - est.current_mcap) / est.current_mcap * 100, 2)

    est.method = "历史PE中位数法"
    est.confidence = "medium"
    est.notes.append(f"PE 中位数 {pe_median:.1f} / 均值 {pe_mean:.1f} / 区间 {pe_min:.1f}-{pe_max:.1f}")
    est.notes.append(f"EPS 估算 {eps:.2f} = {price}/{pe_ttm}")
    return est


def estimate_intrinsic_from_pe_band(
    pe_low: float,
    pe_high: float,
    eps: float,
    shares_outstanding: float,
    current_mcap: float,
) -> dict:
    """基于 PE 区间法估算（更精细）。

    Args:
        pe_low: PE 下限（如 5 年最低的 1.2 倍）
        pe_high: PE 上限（如 5 年最高的 0.6 倍）
        eps: 每股收益
        shares_outstanding: 总股本
        current_mcap: 当前市值

    Returns:
        dict: {low_value, high_value, mid_value, margin_low, margin_high, margin_mid}
    """
    if eps <= 0 or shares_outstanding <= 0:
        return {}
    low_value = pe_low * eps
    high_value = pe_high * eps
    mid_value = (low_value + high_value) / 2

    low_mcap = low_value * shares_outstanding
    high_mcap = high_value * shares_outstanding
    mid_mcap = mid_value * shares_outstanding

    def _margin(intrinsic: float) -> float:
        if current_mcap <= 0 or intrinsic <= 0:
            return 0.0
        return (intrinsic - current_mcap) / current_mcap * 100

    return {
        "low_value": round(low_value, 2),
        "high_value": round(high_value, 2),
        "mid_value": round(mid_value, 2),
        "low_mcap": round(low_mcap, 2),
        "high_mcap": round(high_mcap, 2),
        "mid_mcap": round(mid_mcap, 2),
        "margin_low": round(_margin(low_mcap), 2),
        "margin_high": round(_margin(high_mcap), 2),
        "margin_mid": round(_margin(mid_mcap), 2),
    }


def estimate_intrinsic_ddm(
    stock: dict,
    fin: dict,
    high_growth_years: int = 5,
    terminal_growth: float = 0.03,
    discount_rate: float = 0.10,
) -> IntrinsicValueEstimate:
    """两阶段 Gordon 股利贴现模型（v1.5 新增）。

    适用：稳定分红 + 正增长的公司（银行/公用事业/消费）。
    与历史 PE 中位数法互补：PE 法基于市场情绪均值回归，
    DDM 基于现金流贴现，两者交叉验证更稳健。

    Args:
        stock: 股票基础数据（含 price/total_mcap）
        fin: 财务数据（含 div_yield/revenue_yoy）
        high_growth_years: 第一阶段高增长年数（默认 5）
        terminal_growth: 永续增长率 g（默认 3%，应 < discount_rate）
        discount_rate: 贴现率 r（默认 10%）
    """
    price = _safe_float(stock.get("price"))
    current_mcap = _safe_float(stock.get("total_mcap"))
    div_yield_pct = _safe_float(fin.get("div_yield")) if fin else 0.0
    growth_pct = _safe_float(fin.get("revenue_yoy")) if fin else 0.0

    est = IntrinsicValueEstimate(
        code=stock.get("code", ""),
        name=stock.get("name", ""),
        current_mcap=current_mcap,
    )

    # 触发条件：有分红 + 正增长
    if div_yield_pct <= 0 or growth_pct <= 0:
        est.notes.append("股息率或增速为 0，DDM 不适用")
        return est
    if terminal_growth >= discount_rate:
        est.notes.append(f"永续增长率 {terminal_growth} >= 贴现率 {discount_rate}，DDM 不收敛")
        return est

    # 当前每股股息（元）
    dps = price * div_yield_pct / 100.0
    if dps <= 0:
        est.notes.append("每股股息 <= 0")
        return est

    # 第一阶段：高增长 N 年，股息按 g1 = min(growth, 20%) 增长（封顶避免异常）
    g1 = min(growth_pct / 100.0, 0.20)
    pv_stage1 = 0.0
    div_t = dps * (1 + g1)  # 第 1 年股息
    for year in range(1, high_growth_years + 1):
        pv_stage1 += div_t / ((1 + discount_rate) ** year)
        div_t *= (1 + g1)

    # 第二阶段：永续增长 g2，Gordon 模型
    # 第 N+1 年股息 = 第 N 年股息 × (1 + g2)
    div_terminal = div_t * (1 + terminal_growth) / (discount_rate - terminal_growth)
    pv_terminal = div_terminal / ((1 + discount_rate) ** high_growth_years)

    intrinsic_per_share = pv_stage1 + pv_terminal
    est.intrinsic_value = round(intrinsic_per_share, 2)

    # 估算市值 = 每股内在价值 × 总股本（总股本 = total_mcap / price）
    if price > 0 and current_mcap > 0:
        shares = current_mcap / price
        est.intrinsic_mcap = round(intrinsic_per_share * shares, 2)
        if current_mcap > 0:
            est.margin_pct = round(
                (est.intrinsic_mcap - current_mcap) / current_mcap * 100, 2
            )

    est.method = "两阶段DDM"
    est.confidence = "medium"
    est.notes.append(f"股息率 {div_yield_pct:.2f}% / 增速 {growth_pct:.1f}%")
    est.notes.append(f"第一阶段 g1={g1*100:.1f}% × {high_growth_years} 年，永续 g2={terminal_growth*100:.0f}%，贴现 r={discount_rate*100:.0f}%")
    est.notes.append(f"DPS={dps:.3f} → 内在价值/股 {intrinsic_per_share:.2f}")
    return est