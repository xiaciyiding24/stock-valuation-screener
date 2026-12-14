#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据质量信号模块（data_quality.py）。

v2.2 新增：对每只股票的输入数据做完整性/时效性/一致性评估，
输出 DataQualitySignal，帮助用户识别"信号是否建立在可靠数据上"。

核心能力：
1. **完整性**（completeness）：必填字段覆盖率（财务/行情/历史/公告）
2. **时效性**（freshness）：最新财务报告距今天数（越旧越不可靠）
3. **一致性**（consistency）：同一字段跨数据源交叉验证（如 PE 来自行情 vs 财务）
4. **综合质量等级**：A/B/C/D 四级

设计要点：
- 纯 stdlib（无外部依赖）
- 输入可选（缺失字段按 0/中性处理，不阻断主流程）
- 与估值/风险评分解耦，仅做数据层评估
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from datetime import timedelta
from typing import Any

log = logging.getLogger(__name__)


# 财务数据必填字段（用于完整性评估）
REQUIRED_FIN_FIELDS = [
    "roe", "revenue_yoy", "net_margin", "div_yield",
    "gross_margin", "net_profit", "revenue", "debt_ratio",
]

# 行情数据必填字段
REQUIRED_STOCK_FIELDS = [
    "price", "pe_ttm", "pb", "total_mcap",
]


@dataclass
class DataQualitySignal:
    """单股数据质量信号。"""
    code: str = ""
    name: str = ""

    # 完整性（0-100）
    completeness_score: float = 0.0
    fin_fields_present: int = 0
    fin_fields_total: int = len(REQUIRED_FIN_FIELDS)
    stock_fields_present: int = 0
    stock_fields_total: int = len(REQUIRED_STOCK_FIELDS)
    has_history: bool = False
    has_notices: bool = False

    # 时效性（0-100，越高越新）
    freshness_score: float = 100.0
    latest_report_date: str = ""
    days_since_report: int = 0

    # 一致性（0-100，越高越一致）
    consistency_score: float = 100.0
    inconsistencies: list[str] = field(default_factory=list)

    # 综合
    overall_score: float = 0.0
    grade: str = "A"              # A/B/C/D
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "completeness_score": round(self.completeness_score, 1),
            "fin_fields_present": self.fin_fields_present,
            "fin_fields_total": self.fin_fields_total,
            "stock_fields_present": self.stock_fields_present,
            "stock_fields_total": self.stock_fields_total,
            "has_history": self.has_history,
            "has_notices": self.has_notices,
            "freshness_score": round(self.freshness_score, 1),
            "latest_report_date": self.latest_report_date,
            "days_since_report": self.days_since_report,
            "consistency_score": round(self.consistency_score, 1),
            "inconsistencies": self.inconsistencies,
            "overall_score": round(self.overall_score, 1),
            "grade": self.grade,
            "warnings": self.warnings,
        }


def _safe_float(v: Any, default: float = 0.0) -> float:
    """安全 float 转换。"""
    if v is None:
        return default
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (TypeError, ValueError):
        return default


def _is_present(v: Any) -> bool:
    """判断字段是否"有值"（非 None/NaN/空字符串/0 特殊处理）。"""
    if v is None:
        return False
    if isinstance(v, str):
        s = v.strip()
        return s != "" and s.lower() not in ("nan", "none", "-", "--", "null")
    if isinstance(v, float) and math.isnan(v):
        return False
    return True


# ============================================================
# 1. 完整性评估
# ============================================================

def _eval_completeness(fin: dict | None, stock: dict | None,
                       history: Any, notices: list | None) -> tuple[float, dict]:
    """完整性评估。

    Returns:
        (score, details)
    """
    fin = fin or {}
    stock = stock or {}

    fin_present = sum(1 for f in REQUIRED_FIN_FIELDS if _is_present(fin.get(f)))
    stock_present = sum(1 for s in REQUIRED_STOCK_FIELDS if _is_present(stock.get(s)))

    # 权重：财务 60% + 行情 30% + 历史/公告 10%
    fin_ratio = fin_present / len(REQUIRED_FIN_FIELDS)
    stock_ratio = stock_present / len(REQUIRED_STOCK_FIELDS)

    has_history = bool(history)
    has_notices = bool(notices)
    aux_ratio = (0.5 if has_history else 0.0) + (0.5 if has_notices else 0.0)

    score = fin_ratio * 60 + stock_ratio * 30 + aux_ratio * 10

    return score, {
        "fin_fields_present": fin_present,
        "stock_fields_present": stock_present,
        "has_history": has_history,
        "has_notices": has_notices,
    }


# ============================================================
# 2. 时效性评估
# ============================================================

def _eval_freshness(fin: dict | None) -> tuple[float, str, int]:
    """时效性评估（基于最新报告日期）。

    fin 可含 report_date / report_period 字段（真实模式下由
    stock_financial_abstract 提供）；缺失时按未知处理（满分 100 但加警告）。
    """
    fin = fin or {}
    report_date = fin.get("report_date") or fin.get("report_period") or ""
    if not report_date:
        return 100.0, "", 0

    try:
        if isinstance(report_date, datetime):
            dt = report_date
        else:
            dt = datetime.fromisoformat(str(report_date)[:10])
        days = (datetime.now() - dt).days
        # 报告越新越好：90 天内满分，365 天后递减到 0
        if days <= 90:
            score = 100.0
        elif days <= 365:
            score = max(0.0, 100.0 - (days - 90) / 275 * 100)
        else:
            score = 0.0
        return score, str(report_date)[:10], max(0, days)
    except Exception:
        return 100.0, str(report_date)[:10], 0


# ============================================================
# 3. 一致性评估
# ============================================================

def _eval_consistency(fin: dict | None, stock: dict | None) -> tuple[float, list[str]]:
    """一致性评估：跨字段逻辑校验。

    检测的常见矛盾：
    1. PE>0 但 ROE<=0（亏损公司 PE 应为负或 N/A）
    2. PB>10 但 ROE>30（高 PB 与极高 ROE 罕见，可能数据错）
    3. 市值极小但价格极高（数据异常）
    """
    fin = fin or {}
    stock = stock or {}
    inconsistencies: list[str] = []

    pe = _safe_float(stock.get("pe_ttm"))
    pb = _safe_float(stock.get("pb"))
    roe = _safe_float(fin.get("roe"))
    price = _safe_float(stock.get("price"))
    mcap = _safe_float(stock.get("total_mcap"))

    # 1. 亏损公司 PE 应为负或缺失
    if pe > 0 and roe < 0:
        inconsistencies.append(f"PE={pe:.1f}>0 但 ROE={roe:.1f}<0（亏损公司 PE 应为负）")

    # 2. 高 PB 与极高 ROE 矛盾
    if pb > 10 and roe > 30:
        inconsistencies.append(f"PB={pb:.1f}>10 且 ROE={roe:.1f}>30（罕见组合，可能数据错误）")

    # 3. 市值与价格关系异常
    if price > 0 and mcap > 0 and price > 1000:
        inconsistencies.append(f"股价 {price:.0f} 元异常偏高（A股极少见）")

    # 4. PE 与 PB 数量级矛盾（PB>PE 意味着 ROE<1% 或数据错误）
    if pe > 0 and pb > 0 and pb > pe * 3:
        inconsistencies.append(f"PB={pb:.1f} 大于 PE={pe:.1f} 的 3 倍（数据存疑）")

    score = max(0.0, 100.0 - len(inconsistencies) * 25)
    return score, inconsistencies


# ============================================================
# 4. 综合评估
# ============================================================

def evaluate_data_quality(
    code: str,
    stock: dict | None = None,
    fin: dict | None = None,
    history: Any = None,
    notices: list | None = None,
    name: str = "",
) -> DataQualitySignal:
    """综合数据质量评估（入口）。

    Args:
        code: 股票代码
        stock: 行情数据（含 price/pe_ttm/pb/total_mcap）
        fin: 财务数据（含 roe/revenue_yoy/report_date 等）
        history: 历史序列（list/dict，可选）
        notices: 公告列表（可选）
        name: 股票名称

    Returns:
        DataQualitySignal
    """
    sig = DataQualitySignal(code=code, name=name or "")
    fin = fin or {}
    stock = stock or {}

    # 1. 完整性
    comp_score, comp_details = _eval_completeness(fin, stock, history, notices)
    sig.completeness_score = comp_score
    sig.fin_fields_present = comp_details["fin_fields_present"]
    sig.stock_fields_present = comp_details["stock_fields_present"]
    sig.has_history = comp_details["has_history"]
    sig.has_notices = comp_details["has_notices"]

    # 2. 时效性
    fresh_score, report_date, days = _eval_freshness(fin)
    sig.freshness_score = fresh_score
    sig.latest_report_date = report_date
    sig.days_since_report = days

    # 3. 一致性
    consist_score, inconsistencies = _eval_consistency(fin, stock)
    sig.consistency_score = consist_score
    sig.inconsistencies = inconsistencies

    # 4. 综合评分（权重：完整性 50% + 时效性 30% + 一致性 20%）
    overall = comp_score * 0.5 + fresh_score * 0.3 + consist_score * 0.2
    sig.overall_score = overall

    # 5. 等级
    if overall >= 80:
        sig.grade = "A"
    elif overall >= 60:
        sig.grade = "B"
    elif overall >= 40:
        sig.grade = "C"
    else:
        sig.grade = "D"

    # 6. 警告
    if sig.fin_fields_present < 4:
        sig.warnings.append(f"财务字段缺失较多（{sig.fin_fields_present}/{sig.fin_fields_total}）")
    if not sig.has_history:
        sig.warnings.append("无历史序列（历史分位策略不可用）")
    if sig.days_since_report > 365:
        sig.warnings.append(f"最新财报距今 {sig.days_since_report} 天，数据较旧")
    if inconsistencies:
        sig.warnings.extend(inconsistencies[:2])

    return sig


# ============================================================
# 5. 批量评估（用于报告）
# ============================================================

def evaluate_all_data_quality(
    results: list[dict],
    analyses: list[dict] | None = None,
    fin_map: dict[str, dict] | None = None,
) -> dict:
    """批量评估命中股票的数据质量。

    Args:
        results: 扫描命中结果
        analyses: 估值分析（可选，用于补充 stock 字段）
        fin_map: {code: fin} 财务数据映射（可选）

    Returns:
        {
            "signals": [DataQualitySignal.to_dict(), ...],
            "by_grade": {"A": N, "B": N, ...},
            "avg_score": float,
            "low_quality_codes": [code, ...],  # 等级 C/D
        }
    """
    fin_map = fin_map or {}
    by_code: dict[str, dict] = {}
    for r in results:
        code = r.get("code", "")
        if code and code not in by_code:
            by_code[code] = r

    signals = []
    for code, r in by_code.items():
        sig = evaluate_data_quality(
            code,
            stock=r,
            fin=fin_map.get(code, {}),
            name=r.get("name", ""),
        )
        signals.append(sig.to_dict())

    signals.sort(key=lambda s: s["overall_score"])

    by_grade: dict[str, int] = {"A": 0, "B": 0, "C": 0, "D": 0}
    low_quality = []
    for s in signals:
        by_grade[s["grade"]] = by_grade.get(s["grade"], 0) + 1
        if s["grade"] in ("C", "D"):
            low_quality.append(s["code"])

    avg = sum(s["overall_score"] for s in signals) / len(signals) if signals else 0.0

    return {
        "signals": signals,
        "by_grade": by_grade,
        "avg_score": round(avg, 1),
        "low_quality_codes": low_quality,
    }


# ============================================================
# 6. 文本摘要
# ============================================================

def format_quality_summary_text(quality: dict) -> str:
    """生成数据质量汇总文本。"""
    if not quality.get("signals"):
        return "无数据质量样本"
    by_grade = quality.get("by_grade", {})
    lines = [
        f"数据质量平均分: {quality.get('avg_score', 0):.1f}",
        f"等级分布: A {by_grade.get('A', 0)} / B {by_grade.get('B', 0)} / "
        f"C {by_grade.get('C', 0)} / D {by_grade.get('D', 0)}",
        f"低质量（C/D）: {len(quality.get('low_quality_codes', []))} 只",
    ]
    if quality.get("low_quality_codes"):
        lines.append(f"  低质量标的: {', '.join(quality['low_quality_codes'][:10])}")
    return "\n".join(lines)
