#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据质量校验模块（data_validator.py）。

v1.3 起：在策略执行前/后对数据进行完整性校验，
识别异常值（PE>1000、PB>50、市值<1亿等），
避免错误数据污染筛选结果。

设计原则：
- 不抛错，只返回 DataQualityReport（含 warnings 列表）
- 校验规则可扩展（VALIDATION_RULES 注册表）
- 所有规则可独立调用，便于单元测试
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from dataclasses import field
from typing import Any


@dataclass
class DataQualityReport:
    """数据质量报告。"""
    is_valid: bool = True
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    abnormal_values: list[str] = field(default_factory=list)

    def add_warning(self, msg: str):
        self.warnings.append(msg)

    def add_error(self, msg: str):
        self.errors.append(msg)
        self.is_valid = False

    def add_missing(self, field_name: str):
        self.missing_fields.append(field_name)

    def add_abnormal(self, msg: str):
        self.abnormal_values.append(msg)

    def merge(self, other: "DataQualityReport"):
        self.warnings.extend(other.warnings)
        self.errors.extend(other.errors)
        self.missing_fields.extend(other.missing_fields)
        self.abnormal_values.extend(other.abnormal_values)
        if not other.is_valid:
            self.is_valid = False

    def to_dict(self) -> dict:
        return {
            "is_valid": self.is_valid,
            "warnings": self.warnings,
            "errors": self.errors,
            "missing_fields": self.missing_fields,
            "abnormal_values": self.abnormal_values,
        }


# 校验阈值（可调整）
ABNORMAL_THRESHOLDS = {
    "pe_max": 1000.0,       # PE > 1000 视为异常
    "pe_min": -1000.0,      # PE < -1000 视为异常
    "pb_max": 50.0,         # PB > 50 视为异常
    "pb_min": 0.0,          # PB <= 0 视为异常（亏损或异常）
    "mcap_min": 1e8,        # 总市值 < 1 亿视为异常（壳股）
    "roe_max": 100.0,       # ROE > 100% 视为异常
    "roe_min": -100.0,      # ROE < -100% 视为异常
    "growth_max": 1000.0,   # 增速 > 1000% 视为异常
    "growth_min": -100.0,
}


def _is_nan(val) -> bool:
    """检测 NaN/None。"""
    if val is None:
        return True
    if isinstance(val, float):
        return math.isnan(val)
    return False


def validate_stock_data(stock: dict) -> DataQualityReport:
    """校验单只股票的基础行情数据。"""
    report = DataQualityReport()
    code = stock.get("code", "?")
    # 必需字段
    required = ["code", "name", "price", "pe_ttm", "pb", "total_mcap"]
    for f in required:
        if f not in stock or stock.get(f) is None:
            report.add_missing(f)
            report.add_warning(f"[{code}] 缺失字段 {f}")
    # 数值字段异常值
    pe = stock.get("pe_ttm", 0)
    if not _is_nan(pe) and isinstance(pe, (int, float)):
        if pe > ABNORMAL_THRESHOLDS["pe_max"]:
            report.add_abnormal(f"[{code}] PE={pe} 异常高（>{ABNORMAL_THRESHOLDS['pe_max']}）")
        if pe < ABNORMAL_THRESHOLDS["pe_min"]:
            report.add_abnormal(f"[{code}] PE={pe} 异常低")
    pb = stock.get("pb", 0)
    if not _is_nan(pb) and isinstance(pb, (int, float)):
        if pb > ABNORMAL_THRESHOLDS["pb_max"]:
            report.add_abnormal(f"[{code}] PB={pb} 异常高（>{ABNORMAL_THRESHOLDS['pb_max']}）")
        if pb < ABNORMAL_THRESHOLDS["pb_min"]:
            report.add_warning(f"[{code}] PB={pb} 非正值（亏损或异常）")
    mcap = stock.get("total_mcap", 0)
    if not _is_nan(mcap) and isinstance(mcap, (int, float)):
        if 0 < mcap < ABNORMAL_THRESHOLDS["mcap_min"]:
            report.add_warning(f"[{code}] 市值 {mcap/1e8:.2f}亿 过小")
    return report


def validate_financial(fin: dict, code: str = "?") -> DataQualityReport:
    """校验财务数据。"""
    report = DataQualityReport()
    if not fin:
        report.add_warning(f"[{code}] 财务数据为空")
        return report
    roe = fin.get("roe", 0) or 0
    if isinstance(roe, (int, float)) and not _is_nan(roe):
        if roe > ABNORMAL_THRESHOLDS["roe_max"]:
            report.add_abnormal(f"[{code}] ROE={roe}% 异常高")
        if roe < ABNORMAL_THRESHOLDS["roe_min"]:
            report.add_abnormal(f"[{code}] ROE={roe}% 异常低")
    growth = fin.get("revenue_yoy", 0) or 0
    if isinstance(growth, (int, float)) and not _is_nan(growth):
        if abs(growth) > ABNORMAL_THRESHOLDS["growth_max"]:
            report.add_abnormal(f"[{code}] 增速={growth}% 异常")
    div_yield = fin.get("div_yield", 0) or 0
    if isinstance(div_yield, (int, float)) and not _is_nan(div_yield):
        if div_yield > 30:
            report.add_abnormal(f"[{code}] 股息率={div_yield}% 异常高（可能数据错误）")
    return report


def validate_history(history: list | dict, code: str = "?") -> DataQualityReport:
    """校验历史序列数据。"""
    report = DataQualityReport()
    # 兼容 list 与 dict 两种格式
    if isinstance(history, dict):
        series = history.get("pe_series") or []
    elif isinstance(history, list):
        series = [h.get("pe", 0) for h in history]
    else:
        report.add_error(f"[{code}] history 格式错误：{type(history)}")
        return report
    if not series:
        report.add_warning(f"[{code}] 历史序列为空")
        return report
    # 异常值检测
    abnormal_count = sum(1 for v in series if isinstance(v, (int, float)) and (v > 500 or v < 0))
    if abnormal_count > 0:
        report.add_abnormal(f"[{code}] 历史 PE 序列含 {abnormal_count} 个异常值")
    # 数据完整性：NaN 数量
    nan_count = sum(1 for v in series if _is_nan(v))
    if nan_count > 0:
        report.add_warning(f"[{code}] 历史 PE 序列含 {nan_count} 个 NaN")
    return report


def validate_all(stock: dict, fin: dict, history: Any) -> DataQualityReport:
    """一次性校验所有数据。"""
    code = stock.get("code", "?")
    report = DataQualityReport()
    report.merge(validate_stock_data(stock))
    report.merge(validate_financial(fin, code))
    report.merge(validate_history(history, code))
    return report