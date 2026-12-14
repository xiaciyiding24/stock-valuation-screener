#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""风险评分模块（risk_analyzer.py）。

v1.3 起：基于基础数据计算单只股票的"风险评分"（0-100，越高风险越大），
与估值偏离度结合，形成「机会 vs 风险」二维评估。

风险维度：
- 估值风险：PE/PB 异常
- 财务风险：ROE 亏损、增速下滑、负债率（暂略）
- 流动性风险：市值过小、停牌
- 治理风险：负面舆情
- 市场风险：行业集中度、近期波动（暂略）
"""
from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field


@dataclass
class RiskScore:
    """风险评分结果。"""
    code: str = ""
    name: str = ""
    total_risk: float = 0.0       # 总风险 0-100（越高越危险）
    valuation_risk: float = 0.0   # 估值维度
    financial_risk: float = 0.0   # 财务维度
    liquidity_risk: float = 0.0   # 流动性维度
    governance_risk: float = 0.0  # 治理维度
    risk_factors: list[str] = field(default_factory=list)
    risk_level: str = "low"       # low / medium / high

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "total_risk": round(self.total_risk, 1),
            "valuation_risk": round(self.valuation_risk, 1),
            "financial_risk": round(self.financial_risk, 1),
            "liquidity_risk": round(self.liquidity_risk, 1),
            "governance_risk": round(self.governance_risk, 1),
            "risk_factors": self.risk_factors,
            "risk_level": self.risk_level,
        }


def _clamp(val: float, lo: float, hi: float) -> float:
    """数值裁剪。"""
    return max(lo, min(hi, val))


def compute_risk_score(
    stock: dict,
    fin: dict,
    notices: list | None = None,
) -> RiskScore:
    """计算单只股票的风险评分。

    Args:
        stock: 基础行情数据
        fin: 财务数据
        notices: 公告列表
    """
    score = RiskScore(
        code=stock.get("code", ""),
        name=stock.get("name", ""),
    )
    pe = stock.get("pe_ttm", 0) or 0
    pb = stock.get("pb", 0) or 0
    mcap = stock.get("total_mcap", 0) or 0
    suspend = stock.get("suspend", False)
    roe = (fin.get("roe", 0) or 0) if fin else 0
    growth = (fin.get("revenue_yoy", 0) or 0) if fin else 0
    net_margin = (fin.get("net_margin", 0) or 0) if fin else 0

    # 1. 估值风险（0-30）
    val_risk = 0.0
    if pe > 200:
        val_risk += 20
        score.risk_factors.append(f"PE={pe} 异常高")
    elif pe > 100:
        val_risk += 10
        score.risk_factors.append(f"PE={pe} 高位")
    if pe < 0:
        val_risk += 15
        score.risk_factors.append(f"PE={pe} 亏损")
    if pb > 20:
        val_risk += 15
        score.risk_factors.append(f"PB={pb} 异常高")
    score.valuation_risk = _clamp(val_risk, 0, 30)

    # 2. 财务风险（0-30）
    fin_risk = 0.0
    if roe < -10:
        fin_risk += 20
        score.risk_factors.append(f"ROE={roe}% 大幅亏损")
    elif roe < 0:
        fin_risk += 10
        score.risk_factors.append(f"ROE={roe}% 亏损")
    elif roe < 5:
        fin_risk += 5
        score.risk_factors.append(f"ROE={roe}% 偏低")
    if growth < -20:
        fin_risk += 15
        score.risk_factors.append(f"收入同比 {growth}% 大幅下滑")
    elif growth < 0:
        fin_risk += 8
        score.risk_factors.append(f"收入同比 {growth}% 下滑")
    if net_margin < 0:
        fin_risk += 10
        score.risk_factors.append(f"净利率 {net_margin}% 亏损")
    score.financial_risk = _clamp(fin_risk, 0, 30)

    # 3. 流动性风险（0-25）
    liq_risk = 0.0
    if mcap > 0 and mcap < 20 * 1e8:
        liq_risk += 15
        score.risk_factors.append(f"市值 {mcap/1e8:.1f}亿 过小（壳股风险）")
    elif mcap > 0 and mcap < 50 * 1e8:
        liq_risk += 8
        score.risk_factors.append(f"市值 {mcap/1e8:.1f}亿 小盘")
    if suspend:
        liq_risk += 25
        score.risk_factors.append("已停牌")
    score.liquidity_risk = _clamp(liq_risk, 0, 25)

    # 4. 治理风险（0-15）
    gov_risk = 0.0
    if notices:
        fatal_keywords = ("立案调查", "退市风险", "重大违法", "财务造假")
        for notice in notices:
            title = notice.get("title", "") if isinstance(notice, dict) else ""
            for kw in fatal_keywords:
                if kw in title:
                    gov_risk += 15
                    score.risk_factors.append(f"公告命中致命词：{kw}")
                    break
        if gov_risk == 0:
            neg_kw = ("被监管警示", "监管措施", "立案调查")
            neg_count = sum(
                1 for n in notices
                if isinstance(n, dict) and any(kw in n.get("title", "") for kw in neg_kw)
            )
            if neg_count >= 2:
                gov_risk += 8
                score.risk_factors.append(f"近期 {neg_count} 条监管类公告")
    score.governance_risk = _clamp(gov_risk, 0, 15)

    # 总风险
    score.total_risk = score.valuation_risk + score.financial_risk + score.liquidity_risk + score.governance_risk

    # 风险等级
    if score.total_risk >= 50:
        score.risk_level = "high"
    elif score.total_risk >= 25:
        score.risk_level = "medium"
    else:
        score.risk_level = "low"
    return score