#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""底部异动与资金监控（anomaly_monitor.py，v2.5 新增）。

核心能力：
1. **底部判定**（compute_bottom_score）：60 日跌幅 + 当前市值历史分位 +
   PB 历史分位 → 0-100 底部得分（底部/偏底部/非底部）
2. **量比/换手率异动检测**（detect_volume_anomaly）：绝对阈值 +
   全市场截面 robust z-score（median/MAD）双确认
3. **底部异动扫描**（detect_bottom_anomalies）：底部区间内「放量 + 高换手」
   异动识别 → 0-100 异动分 + 强/中/弱分级（低位放量 = 潜在资金介入信号）
4. **资金监控**（monitor_fund_flow）：主力净流入连续天数 / 方向反转
   （前期持续流出 → 今日流入 = 底部吸筹）/ 单日大额流入强度
5. **一站式监控**（full_anomaly_monitor）：全市场扫描聚合输出

量化算法优化点（相对 v2.4）：
- 截面归一化从均值/标准差升级为 median/MAD robust z-score，
  对极端放量样本不敏感（避免一只妖股拉爆全市场阈值）
- 异动分与资金信号交叉共振：底部异动 + 底部吸筹/持续流入 → 加分确认
- 所有输入容错：缺失字段按中性处理，不阻断主流程

设计要点：
- 纯 stdlib（无外部依赖）
- history 支持 list[{...}] 与 dict{mcap_series/pb_series/...} 两种形态
"""
from __future__ import annotations

import math
import logging
from dataclasses import dataclass
from dataclasses import field
from typing import Any

from utils_quant_analyzer import _safe_float, _extract_series

log = logging.getLogger(__name__)


# ============================================================
# 默认配置（config.yaml anomaly 节缺失时的回退值）
# ============================================================

DEFAULT_ANOMALY_CFG = {
    "enabled": True,
    "bottom_60d_drop": -20.0,        # 60 日跌幅 ≤ 此值（%）视为进入底部区域
    "bottom_score_min": 40.0,        # 底部得分 ≥ 此值判定为「底部」
    "volume_ratio_threshold": 2.0,   # 量比绝对阈值
    "volume_ratio_strong": 3.0,      # 量比强异动阈值
    "turnover_rate_threshold": 8.0,  # 换手率绝对阈值（%）
    "zscore_threshold": 2.0,         # 截面 robust z-score 异动阈值
    "min_anomaly_score": 40.0,       # 异动分下限（低于不输出）
    "fund_consecutive_days": 3,      # 资金持续流入/流出判定天数
    "fund_single_day_pct": 0.5,      # 单日主力净流入占市值 ≥ 此值（%）= 大额流入
    "top_n": 20,                     # 输出 Top N
}


def _cfg_get(cfg: dict | None, key: str) -> Any:
    """从用户配置取值，缺失回退默认。"""
    if cfg and key in cfg and cfg[key] is not None:
        return cfg[key]
    return DEFAULT_ANOMALY_CFG[key]


# ============================================================
# 截面归一化（量化算法优化：median/MAD robust z-score）
# ============================================================

def robust_zscore(values: list[float]) -> list[float]:
    """median/MAD 稳健 z-score（v2.5 量化算法优化）。

    z_i = (x_i - median) / (1.4826 * MAD)；MAD=0 时退化为均值/标准差，
    标准差也为 0 时全返回 0。相比均值/标准差，对极端样本（妖股爆量）稳健。

    Args:
        values: 原始数值序列

    Returns:
        与输入等长的 z-score 序列
    """
    n = len(values)
    if n == 0:
        return []
    if n == 1:
        return [0.0]
    med = _median(values)
    mad = _median([abs(v - med) for v in values])
    if mad > 0:
        denom = 1.4826 * mad
        return [(v - med) / denom for v in values]
    # MAD=0（大量并列值）→ 退化为均值/标准差
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    std = math.sqrt(var)
    if std <= 0:
        return [0.0] * n
    return [(v - mean) / std for v in values]


def _median(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2.0


def _percentile_of(series: list[float], current: float) -> float:
    """current 在 series 中的百分位（0-100，越小越接近历史低位）。"""
    vals = [v for v in series if v > 0]
    if not vals or current <= 0:
        return 50.0
    below = sum(1 for v in vals if v <= current)
    return below / len(vals) * 100.0


# ============================================================
# 底部判定
# ============================================================

def compute_bottom_score(
    stock: dict | None,
    history: Any = None,
    cfg: dict | None = None,
) -> tuple[float, bool, list[str]]:
    """底部区间判定得分（0-100）。

    构成：
    - 60 日跌幅（40 分）：≤ bottom_60d_drop*1.5 → 40；≤ drop → 30；≤ drop/2 → 15
    - 市值历史分位（30 分）：当前市值在历史序列百分位 ≤20% → 30；≤35% → 18
    - PB 历史分位（30 分）：当前 PB 百分位 ≤20% → 30；≤35% → 18

    Args:
        stock: 行情快照（pct_change_60d / total_mcap / pb）
        history: 历史序列（mcap_series / pb_series）
        cfg: anomaly 配置节

    Returns:
        (bottom_score, is_bottom, reasons)
    """
    stock = stock or {}
    drop_th = _cfg_get(cfg, "bottom_60d_drop")
    score_min = _cfg_get(cfg, "bottom_score_min")
    reasons: list[str] = []
    score = 0.0

    # 维度 1：60 日跌幅
    pct_60d = _safe_float(stock.get("pct_change_60d"))
    if pct_60d <= drop_th * 1.5:
        score += 40.0
        reasons.append(f"60日深跌 {pct_60d:.1f}%")
    elif pct_60d <= drop_th:
        score += 30.0
        reasons.append(f"60日跌幅 {pct_60d:.1f}%")
    elif pct_60d <= drop_th / 2:
        score += 15.0
        reasons.append(f"60日回调 {pct_60d:.1f}%")

    # 维度 2：市值历史分位（低分位 = 接近历史底部）
    mcap_series = _extract_series(history, "mcap")
    cur_mcap = _safe_float(stock.get("total_mcap"))
    if cur_mcap <= 0 and isinstance(history, dict):
        cur_mcap = _safe_float(history.get("current_mcap"))
    if mcap_series and cur_mcap > 0:
        pctile = _percentile_of(mcap_series, cur_mcap)
        if pctile <= 20:
            score += 30.0
            reasons.append(f"市值处历史 {pctile:.0f}% 分位")
        elif pctile <= 35:
            score += 18.0
            reasons.append(f"市值处历史 {pctile:.0f}% 分位")

    # 维度 3：PB 历史分位
    pb_series = _extract_series(history, "pb")
    cur_pb = _safe_float(stock.get("pb"))
    if cur_pb <= 0 and isinstance(history, dict):
        cur_pb = _safe_float(history.get("current_pb"))
    if pb_series and cur_pb > 0:
        pctile = _percentile_of(pb_series, cur_pb)
        if pctile <= 20:
            score += 30.0
            reasons.append(f"PB 处历史 {pctile:.0f}% 分位")
        elif pctile <= 35:
            score += 18.0
            reasons.append(f"PB 处历史 {pctile:.0f}% 分位")

    if not reasons:
        reasons.append("无明显底部特征")
    return round(min(100.0, score), 2), score >= score_min, reasons


# ============================================================
# 量比 / 换手率异动
# ============================================================

def detect_volume_anomaly(
    stock: dict | None,
    vr_z: float = 0.0,
    tr_z: float = 0.0,
    cfg: dict | None = None,
) -> tuple[str, list[str]]:
    """量比/换手率异动判定（绝对阈值 + 截面 z-score 双确认）。

    Returns:
        (anomaly_type, reasons)；type ∈
        放量+换手异动 / 放量异动 / 换手异动 / ""（无异动）
    """
    stock = stock or {}
    vr_th = _cfg_get(cfg, "volume_ratio_threshold")
    vr_strong = _cfg_get(cfg, "volume_ratio_strong")
    tr_th = _cfg_get(cfg, "turnover_rate_threshold")
    z_th = _cfg_get(cfg, "zscore_threshold")
    vr = _safe_float(stock.get("volume_ratio"))
    tr = _safe_float(stock.get("turnover_rate"))
    reasons: list[str] = []

    vr_hit = (vr >= vr_th) or (vr > 0 and vr_z >= z_th)
    tr_hit = (tr >= tr_th) or (tr > 0 and tr_z >= z_th)

    if vr_hit:
        if vr >= vr_strong:
            reasons.append(f"量比强异动 {vr:.1f}")
        elif vr >= vr_th:
            reasons.append(f"量比放大 {vr:.1f}")
        else:
            reasons.append(f"量比截面异常（z={vr_z:.1f}）")
    if tr_hit:
        if tr >= tr_th:
            reasons.append(f"换手率 {tr:.1f}% 放大")
        else:
            reasons.append(f"换手率截面异常（z={tr_z:.1f}）")

    if vr_hit and tr_hit:
        return "放量+换手异动", reasons
    if vr_hit:
        return "放量异动", reasons
    if tr_hit:
        return "换手异动", reasons
    return "", reasons


# ============================================================
# 底部异动扫描（全市场截面）
# ============================================================

@dataclass
class AnomalyAlert:
    """底部异动告警。"""
    code: str = ""
    name: str = ""
    industry: str = ""
    anomaly_score: float = 0.0      # 0-100 综合异动分
    level: str = ""                 # 强/中/弱
    is_bottom: bool = False
    bottom_score: float = 0.0
    anomaly_type: str = ""          # 放量+换手异动 / 放量异动 / 换手异动
    volume_ratio: float = 0.0
    turnover_rate: float = 0.0
    vr_zscore: float = 0.0
    tr_zscore: float = 0.0
    fund_signal: str = ""           # 底部吸筹/持续流入/持续流出/中性（full 监控填充）
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "industry": self.industry,
            "anomaly_score": self.anomaly_score,
            "level": self.level,
            "is_bottom": self.is_bottom,
            "bottom_score": self.bottom_score,
            "anomaly_type": self.anomaly_type,
            "volume_ratio": self.volume_ratio,
            "turnover_rate": self.turnover_rate,
            "vr_zscore": round(self.vr_zscore, 2),
            "tr_zscore": round(self.tr_zscore, 2),
            "fund_signal": self.fund_signal,
            "reasons": self.reasons,
        }


def detect_bottom_anomalies(
    universe: list[dict] | None,
    history_map: dict[str, Any] | None = None,
    cfg: dict | None = None,
) -> list[AnomalyAlert]:
    """全市场底部异动扫描。

    流程：截面 robust z-score（量比/换手率）→ 逐股底部判定 + 异动判定 →
    底部且异动 → 综合异动分排序输出。

    异动分构成：底部得分 40% + 量比放大 30%（阈值→强阈值线性） +
    换手率放大 15% + 截面 z 加成 15%；「放量+换手」双异动再 +5 共振分。

    Args:
        universe: 全市场快照
        history_map: {code: history}，可选（缺失则只用 60 日跌幅判底）
        cfg: anomaly 配置节

    Returns:
        AnomalyAlert 列表（按 anomaly_score 降序，截断 top_n）
    """
    stocks = [s for s in (universe or []) if isinstance(s, dict) and s.get("code")]
    if not stocks:
        return []

    vr_values = [_safe_float(s.get("volume_ratio")) for s in stocks]
    tr_values = [_safe_float(s.get("turnover_rate")) for s in stocks]
    vr_zs = robust_zscore(vr_values)
    tr_zs = robust_zscore(tr_values)

    vr_th = _cfg_get(cfg, "volume_ratio_threshold")
    vr_strong = _cfg_get(cfg, "volume_ratio_strong")
    tr_th = _cfg_get(cfg, "turnover_rate_threshold")
    min_score = _cfg_get(cfg, "min_anomaly_score")
    top_n = _cfg_get(cfg, "top_n")
    history_map = history_map or {}

    alerts: list[AnomalyAlert] = []
    for s, vr_z, tr_z in zip(stocks, vr_zs, tr_zs):
        b_score, is_bottom, b_reasons = compute_bottom_score(
            s, history_map.get(s["code"]), cfg)
        a_type, v_reasons = detect_volume_anomaly(s, vr_z, tr_z, cfg)
        if not is_bottom or not a_type:
            continue

        vr = _safe_float(s.get("volume_ratio"))
        tr = _safe_float(s.get("turnover_rate"))
        # 量比分（30）：阈值→0，强阈值→满分，线性
        vr_span = max(vr_strong - vr_th, 1e-9)
        vr_part = 30.0 * min(1.0, max(0.0, (vr - vr_th) / vr_span))
        if vr_th > 0 and vr > 0 and vr < vr_th:  # 仅截面 z 触发也给部分分
            vr_part = max(vr_part, 10.0)
        # 换手分（15）：阈值→0，2 倍阈值→满分
        tr_part = 15.0 * min(1.0, max(0.0, (tr - tr_th) / max(tr_th, 1e-9)))
        # 截面 z 加成（15）：z 0→0，2*z_th→满分（量比 z 为主，换手 z 补充）
        z_part = 15.0 * min(1.0, max(0.0, max(vr_z, tr_z) / (2 * _cfg_get(cfg, "zscore_threshold"))))
        score = b_score * 0.4 + vr_part + tr_part + z_part
        if a_type == "放量+换手异动":
            score += 5.0  # 双异动共振
        score = round(min(100.0, max(0.0, score)), 2)
        if score < min_score:
            continue

        if score >= 70:
            level = "强"
        elif score >= 55:
            level = "中"
        else:
            level = "弱"
        alerts.append(AnomalyAlert(
            code=s["code"],
            name=s.get("name", ""),
            industry=s.get("industry", ""),
            anomaly_score=score,
            level=level,
            is_bottom=True,
            bottom_score=b_score,
            anomaly_type=a_type,
            volume_ratio=round(vr, 2),
            turnover_rate=round(tr, 2),
            vr_zscore=round(vr_z, 2),
            tr_zscore=round(tr_z, 2),
            reasons=b_reasons + v_reasons,
        ))

    alerts.sort(key=lambda a: a.anomaly_score, reverse=True)
    return alerts[: int(top_n)]


# ============================================================
# 资金监控
# ============================================================

def monitor_fund_flow(
    code: str,
    fund_flow: list[dict] | None,
    total_mcap: float = 0.0,
    cfg: dict | None = None,
) -> dict:
    """个股资金监控（连续方向 / 反转吸筹 / 单日大额）。

    信号优先级：底部吸筹（前期持续流出→最新日流入反转）>
    持续流入 > 持续流出 > 单日大额流入 > 中性。

    Args:
        code: 股票代码
        fund_flow: 资金流序列（时间序任意，内部排序）
        total_mcap: 总市值（元），用于大额流入强度
        cfg: anomaly 配置节

    Returns:
        {"code", "signal", "consecutive_days", "latest_net_inflow",
         "sum_5d", "inflow_pct_of_mcap", "notes"}
    """
    consec_th = int(_cfg_get(cfg, "fund_consecutive_days"))
    big_pct = _cfg_get(cfg, "fund_single_day_pct")
    out = {
        "code": code, "signal": "中性", "consecutive_days": 0,
        "latest_net_inflow": 0.0, "sum_5d": 0.0,
        "inflow_pct_of_mcap": 0.0, "notes": [],
    }
    rows = [f for f in (fund_flow or []) if isinstance(f, dict)]
    if not rows:
        return out

    rows = sorted(rows, key=lambda f: str(f.get("date", "")))  # 正序
    recent = rows[-10:]
    flows = [_safe_float(r.get("main_net_inflow")) for r in recent]
    latest = flows[-1]
    out["latest_net_inflow"] = latest
    out["sum_5d"] = sum(flows[-5:])

    # 连续同向天数（从最新日向前数）
    direction = 1 if latest > 0 else (-1 if latest < 0 else 0)
    consec = 0
    for v in reversed(flows):
        if direction == 0:
            break
        if (v > 0 and direction > 0) or (v < 0 and direction < 0):
            consec += 1
        else:
            break
    out["consecutive_days"] = consec

    # 反转判定：最新日流入，且此前至少 2 日连续流出 → 底部吸筹
    prior_out_days = 0
    for v in reversed(flows[:-1]):
        if v < 0:
            prior_out_days += 1
        else:
            break
    if latest > 0 and prior_out_days >= 2:
        out["signal"] = "底部吸筹"
        out["notes"].append(f"前期连续流出 {prior_out_days} 日后转为净流入")

    # 单日大额流入强度
    if total_mcap > 0 and latest > 0:
        pct = latest / total_mcap * 100
        out["inflow_pct_of_mcap"] = round(pct, 4)
        if pct >= big_pct:
            out["notes"].append(f"单日主力净流入占市值 {pct:.2f}%（大额）")

    if out["signal"] == "中性":
        if direction > 0 and consec >= consec_th:
            out["signal"] = "持续流入"
            out["notes"].append(f"主力连续 {consec} 日净流入")
        elif direction < 0 and consec >= consec_th:
            out["signal"] = "持续流出"
            out["notes"].append(f"主力连续 {consec} 日净流出")
        elif latest > 0 and out["inflow_pct_of_mcap"] >= big_pct:
            out["signal"] = "单日大额流入"

    return out


# ============================================================
# 一站式监控
# ============================================================

def full_anomaly_monitor(
    universe: list[dict] | None,
    history_map: dict[str, Any] | None = None,
    fund_flow_map: dict[str, list[dict]] | None = None,
    cfg: dict | None = None,
) -> dict:
    """底部异动 + 资金监控一站式聚合。

    Args:
        universe: 全市场快照
        history_map: {code: history}
        fund_flow_map: {code: fund_flow 序列}（缺失时跳过资金监控）
        cfg: anomaly 配置节

    Returns:
        {"alerts": [...], "fund_monitor": {code: {...}}, "summary": {...}}
    """
    alerts = detect_bottom_anomalies(universe, history_map, cfg)
    fund_monitor: dict[str, dict] = {}
    fund_flow_map = fund_flow_map or {}
    stock_by_code = {s["code"]: s for s in (universe or []) if isinstance(s, dict)}

    for alert in alerts:
        ff = fund_flow_map.get(alert.code)
        if ff is None:
            continue
        mcap = _safe_float(stock_by_code.get(alert.code, {}).get("total_mcap"))
        fm = monitor_fund_flow(alert.code, ff, mcap, cfg)
        fund_monitor[alert.code] = fm
        alert.fund_signal = fm["signal"]
        # 资金共振加分：底部异动 + 吸筹/持续流入 → +5（上限 100）
        if fm["signal"] in ("底部吸筹", "持续流入"):
            alert.anomaly_score = round(min(100.0, alert.anomaly_score + 5), 2)
            alert.reasons.append(f"资金共振：{fm['signal']}")
        elif fm["signal"] == "持续流出":
            # 放量但资金持续流出 → 可能是出货，降级提示
            alert.reasons.append("注意：资金持续流出（放量或为出货）")
    # 加分后重新排序（可能改变相对位置）
    alerts.sort(key=lambda a: a.anomaly_score, reverse=True)

    summary = {
        "total": len(alerts),
        "strong": sum(1 for a in alerts if a.level == "强"),
        "medium": sum(1 for a in alerts if a.level == "中"),
        "weak": sum(1 for a in alerts if a.level == "弱"),
        "with_fund_resonance": sum(
            1 for a in alerts if a.fund_signal in ("底部吸筹", "持续流入")),
        "top_codes": [a.code for a in alerts[:5]],
    }
    return {"alerts": alerts, "fund_monitor": fund_monitor, "summary": summary}


def format_anomaly_summary_text(result: dict | None) -> str:
    """监控结果 → 纯文本摘要（供报告层复用）。"""
    if not result or not result.get("alerts"):
        return "底部异动监控：本期未检出底部放量/换手异动标的。"
    lines = []
    sm = result.get("summary", {})
    lines.append(
        f"底部异动监控：检出 {sm.get('total', 0)} 只"
        f"（强 {sm.get('strong', 0)} / 中 {sm.get('medium', 0)}"
        f" / 弱 {sm.get('weak', 0)}，资金共振 {sm.get('with_fund_resonance', 0)}）")
    for a in result["alerts"][:5]:
        fund = f"，资金{a.fund_signal}" if a.fund_signal and a.fund_signal != "中性" else ""
        lines.append(
            f"- {a.code} {a.name}：{a.anomaly_type} 异动分 {a.anomaly_score:.0f}"
            f"（{a.level}）量比 {a.volume_ratio} 换手 {a.turnover_rate}%{fund}")
    return "\n".join(lines)
