#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轻量回测引擎（backtest.py）。

v2.2 新增：用历史 PE/PB/市值序列模拟策略的历史表现，
输出每个策略的命中率 / 前瞻收益 / 胜率 / 最大回撤 / 收益风险比。

核心能力：
1. **策略回测**（backtest_strategy）：在历史时间轴上滚动执行策略逻辑
2. **前瞻收益**（5/20/60 日）：命中后 N 日市值变化（proxy 股价收益）
3. **胜率**：前瞻收益 > 0 的占比
4. **最大回撤**：策略组合净值曲线的最大回撤
5. **Sharpe 近似**：平均收益 / 收益波动 × sqrt(N)
6. **策略对比报告**：多个策略横向对比

设计要点：
- 纯 stdlib（无外部依赖）
- 用 mcap_series 作收益代理（与 event_drive._compute_nday_drop 一致）
- 不依赖 akshare，可在 mock 数据上直接运行
- 结果全部可序列化（dict），供 Excel/HTML/JSON 使用
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from dataclasses import field
from typing import Any
from typing import Callable

log = logging.getLogger(__name__)


# ============================================================
# 数据类
# ============================================================

@dataclass
class BacktestResult:
    """单策略回测结果。"""
    strategy_name: str = ""
    strategy_id: int = 0

    # 样本统计
    total_observations: int = 0       # 有效观测数（可计算前瞻收益）
    hit_count: int = 0                # 命中次数
    hit_rate: float = 0.0             # 命中率 %

    # 收益统计（命中后的前瞻收益）
    returns_5d: list[float] = field(default_factory=list)
    returns_20d: list[float] = field(default_factory=list)
    returns_60d: list[float] = field(default_factory=list)

    # 汇总指标
    avg_return_5d: float = 0.0
    avg_return_20d: float = 0.0
    avg_return_60d: float = 0.0
    win_rate_5d: float = 0.0          # 5日胜率 %
    win_rate_20d: float = 0.0
    win_rate_60d: float = 0.0

    # 风险指标（基于 20 日收益序列）
    max_drawdown: float = 0.0         # 最大回撤 %
    sharpe_approx: float = 0.0        # Sharpe 近似（20 日）

    # 备注
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "strategy_name": self.strategy_name,
            "strategy_id": self.strategy_id,
            "total_observations": self.total_observations,
            "hit_count": self.hit_count,
            "hit_rate": round(self.hit_rate, 2),
            "avg_return_5d": round(self.avg_return_5d, 2),
            "avg_return_20d": round(self.avg_return_20d, 2),
            "avg_return_60d": round(self.avg_return_60d, 2),
            "win_rate_5d": round(self.win_rate_5d, 2),
            "win_rate_20d": round(self.win_rate_20d, 2),
            "win_rate_60d": round(self.win_rate_60d, 2),
            "max_drawdown": round(self.max_drawdown, 2),
            "sharpe_approx": round(self.sharpe_approx, 2),
            "notes": self.notes,
        }


# ============================================================
# 1. 核心：策略信号判定（历史时点回放）
# ============================================================

def _percentile_in_history(series: list[float], current: float) -> float:
    """当前值在历史序列中的百分位（rank-based）。"""
    if not series:
        return 50.0
    sorted_s = sorted(series)
    below = sum(1 for v in sorted_s if v < current)
    equal = sum(1 for v in sorted_s if v == current)
    return (below + 0.5 * equal) / len(sorted_s) * 100


def _strategy_signal(
    strategy_id: int,
    pe: float,
    pb: float,
    mcap: float,
    pe_series: list[float],
    pb_series: list[float],
    mcap_series: list[float],
    thresholds: dict | None = None,
) -> bool:
    """在单个历史时点判断策略是否触发（简化回放逻辑）。

    Args:
        strategy_id: 1=绝对低估(简化用PEG近似跳过) 2=相对低估(需板块，跳过)
                     3=历史分位 4=舆情(需公告，跳过) 5=ETF 6=高股息
        pe/pb/mcap: 该时点的"当前"估值
        pe_series/pb_series/mcap_series: 截至该时点的历史序列（含当前点）

    Returns:
        True=该策略在该时点触发
    """
    thresholds = thresholds or {}
    if strategy_id == 3:
        # 历史分位低估：当前 PE/PB/市值 < 历史最低 10% 分位
        pe_pct = _percentile_in_history(pe_series, pe)
        pb_pct = _percentile_in_history(pb_series, pb)
        mcap_pct = _percentile_in_history(mcap_series, mcap)
        pe_max = thresholds.get("pe_percentile_max", 10)
        pb_max = thresholds.get("pb_percentile_max", 10)
        mcap_max = thresholds.get("mcap_percentile_max", 10)
        return pe_pct <= pe_max or pb_pct <= pb_max or mcap_pct <= mcap_max
    if strategy_id == 1:
        # 绝对低估（简化回放）：PE 低于历史 30% 分位 且 PE>0 视为低估
        if pe <= 0:
            return False
        pe_pct = _percentile_in_history(pe_series, pe)
        return pe_pct <= 30
    if strategy_id == 6:
        # 高股息（简化回放）：PE 低于历史 50% 分位 且 PB 合理
        if pe <= 0 or pb <= 0:
            return False
        pe_pct = _percentile_in_history(pe_series, pe)
        pb_pct = _percentile_in_history(pb_series, pb)
        return pe_pct <= 50 and pb_pct <= 70
    # 其余策略（2/4/5）需要板块/公告/ETF 数据，轻量回测不支持
    return False


# ============================================================
# 2. 单股回测
# ============================================================

def _forward_returns(
    mcap_series: list[float],
    index: int,
    horizons: tuple[int, ...] = (5, 20, 60),
) -> dict:
    """从 index 时点出发，计算未来 N 点市值变化率（%）。

    返回 {horizon: return_pct}，无足够未来数据时跳过该 horizon。
    """
    out = {}
    if index < 0 or index >= len(mcap_series):
        return out
    current = mcap_series[index]
    if current <= 0:
        return out
    for h in horizons:
        end = index + h
        if end >= len(mcap_series):
            continue
        future = mcap_series[end]
        if future <= 0:
            continue
        out[h] = (future - current) / current * 100
    return out


def backtest_stock_history(
    code: str,
    history: dict | list,
    strategy_id: int = 3,
    thresholds: dict | None = None,
    horizons: tuple[int, ...] = (5, 20, 60),
    min_samples: int = 8,
) -> BacktestResult:
    """单只股票历史回测（历史分位策略等可回放的策略）。

    Args:
        code: 股票代码
        history: 历史序列 —— sample 格式 dict{pe_series, pb_series, mcap_series}
                 或 list[{pe, pb, mcap}, ...]
        strategy_id: 要回测的策略（1/3/6 支持；2/4/5 需额外数据源不支持）
        thresholds: 策略阈值（如 pe_percentile_max）
        horizons: 前瞻收益窗口
        min_samples: 最少历史样本数（不足跳过）

    Returns:
        BacktestResult
    """
    # 归一化历史序列
    pe_series, pb_series, mcap_series = _extract_series(history)
    pe_series = [x for x in pe_series if isinstance(x, (int, float)) and x > 0]
    pb_series = [x for x in pb_series if isinstance(x, (int, float)) and x > 0]
    mcap_series = [x for x in mcap_series if isinstance(x, (int, float)) and x > 0]

    name = f"策略{strategy_id}"
    result = BacktestResult(strategy_name=name, strategy_id=strategy_id)

    if len(mcap_series) < min_samples + 1:
        result.notes.append(f"历史样本不足（{len(mcap_series)} < {min_samples + 1}），跳过")
        return result

    for i in range(min_samples, len(mcap_series)):
        # 截至 i 点**之前**的历史窗口（当前点不纳入，模拟"当时决策"）
        # 当前点即第 i 个样本，历史 = 前 i 个点
        pe_win = pe_series[:i]
        pb_win = pb_series[:i]
        mcap_win = mcap_series[:i]

        pe_now = pe_series[i] if i < len(pe_series) else 0
        pb_now = pb_series[i] if i < len(pb_series) else 0
        mcap_now = mcap_series[i]

        # 需要至少 min_samples 个历史点（不含当前点）
        if len(pe_win) < min_samples:
            continue

        # 每个观测点都计入 total_observations（分母），命中才加 hit_count（分子）
        result.total_observations += 1

        triggered = _strategy_signal(
            strategy_id, pe_now, pb_now, mcap_now,
            pe_win, pb_win, mcap_win, thresholds,
        )
        if not triggered:
            continue

        result.hit_count += 1

        fr = _forward_returns(mcap_series, i, horizons)
        if 5 in fr:
            result.returns_5d.append(fr[5])
        if 20 in fr:
            result.returns_20d.append(fr[20])
        if 60 in fr:
            result.returns_60d.append(fr[60])

    _finalize_result(result)
    return result


def _finalize_result(result: BacktestResult) -> None:
    """填充汇总统计。"""
    if result.total_observations == 0:
        result.hit_rate = 0.0
        result.notes.append("无观测样本")
        return

    result.hit_rate = result.hit_count / result.total_observations * 100

    # 平均收益
    result.avg_return_5d = _mean(result.returns_5d)
    result.avg_return_20d = _mean(result.returns_20d)
    result.avg_return_60d = _mean(result.returns_60d)

    # 胜率
    result.win_rate_5d = _win_rate(result.returns_5d)
    result.win_rate_20d = _win_rate(result.returns_20d)
    result.win_rate_60d = _win_rate(result.returns_60d)

    # 最大回撤（基于 20 日累计收益曲线）
    if result.returns_20d:
        result.max_drawdown = _max_drawdown(result.returns_20d)

    # Sharpe 近似（20 日）：mean / std × sqrt(20)（无风险利率≈0）
    if len(result.returns_20d) >= 2:
        std = _std(result.returns_20d)
        if std > 0:
            result.sharpe_approx = result.avg_return_20d / std * math.sqrt(20)


# ============================================================
# 3. 批量回测（多股票汇总）
# ============================================================

def backtest_multi_stock(
    stocks: list[dict],
    history_map: dict[str, dict | list],
    strategy_id: int = 3,
    thresholds: dict | None = None,
    horizons: tuple[int, ...] = (5, 20, 60),
) -> BacktestResult:
    """多只股票聚合回测（把各股命中合并统计）。

    Args:
        stocks: 股票列表（含 code）
        history_map: {code: history} 历史数据映射
        strategy_id: 策略 id
        thresholds: 阈值
        horizons: 窗口

    Returns:
        聚合的 BacktestResult
    """
    result = BacktestResult(strategy_name=f"策略{strategy_id}", strategy_id=strategy_id)
    for stock in stocks:
        code = stock.get("code", "")
        history = history_map.get(code)
        if not history:
            continue
        single = backtest_stock_history(
            code, history, strategy_id, thresholds, horizons,
        )
        result.hit_count += single.hit_count
        result.total_observations += single.total_observations
        result.returns_5d.extend(single.returns_5d)
        result.returns_20d.extend(single.returns_20d)
        result.returns_60d.extend(single.returns_60d)
        if single.notes:
            result.notes.extend(single.notes)

    _finalize_result(result)
    return result


# ============================================================
# 4. 策略对比
# ============================================================

def backtest_all_strategies(
    stocks: list[dict],
    history_map: dict[str, dict | list],
    thresholds: dict | None = None,
) -> list[BacktestResult]:
    """回测全部可回放策略（1/3/6），返回横向对比列表。

    Args:
        stocks: 股票列表
        history_map: {code: history}
        thresholds: {strategy_id: 阈值dict}

    Returns:
        list[BacktestResult] 按 avg_return_20d 降序
    """
    thresholds = thresholds or {}
    results = []
    for sid in (3, 1, 6):  # 历史分位 / 绝对 / 高股息
        r = backtest_multi_stock(
            stocks, history_map, strategy_id=sid,
            thresholds=thresholds.get(sid),
        )
        results.append(r)

    results.sort(key=lambda x: x.avg_return_20d, reverse=True)
    return results


# ============================================================
# 5. 文本报告
# ============================================================

def format_backtest_report(results: list[BacktestResult]) -> str:
    """回测结果 → 文本报告。"""
    lines = ["策略回测对比（基于历史序列模拟，仅供参考）", ""]
    if not results:
        lines.append("无回测数据")
        return "\n".join(lines)

    header = (
        f"{'策略':<10} {'观测':>5} {'命中':>5} {'命中率':>7} "
        f"{'5日均':>7} {'20日均':>7} {'60日均':>7} "
        f"{'5日胜率':>7} {'20日胜率':>8} {'最大回撤':>8} {'Sharpe':>7}"
    )
    lines.append(header)
    lines.append("-" * len(header))
    for r in results:
        lines.append(
            f"{r.strategy_name:<10} {r.total_observations:>5} {r.hit_count:>5} "
            f"{r.hit_rate:>6.1f}% {r.avg_return_5d:>6.2f}% "
            f"{r.avg_return_20d:>6.2f}% {r.avg_return_60d:>6.2f}% "
            f"{r.win_rate_5d:>6.1f}% {r.win_rate_20d:>7.1f}% "
            f"{r.max_drawdown:>7.2f}% {r.sharpe_approx:>6.2f}"
        )
    lines.append("")
    lines.append("注：收益用市值变化代理；回测基于简化历史信号回放，不构成投资建议。")
    return "\n".join(lines)


# ============================================================
# 内部工具
# ============================================================

def _extract_series(history: Any) -> tuple[list, list, list]:
    """从 history（dict 或 list）提取 PE/PB/市值序列。"""
    pe, pb, mcap = [], [], []
    if not history:
        return pe, pb, mcap
    if isinstance(history, dict):
        pe = history.get("pe_series") or []
        pb = history.get("pb_series") or []
        mcap = history.get("mcap_series") or []
    elif isinstance(history, list):
        for p in history:
            if not isinstance(p, dict):
                continue
            pe.append(p.get("pe", 0))
            pb.append(p.get("pb", 0))
            mcap.append(p.get("mcap", 0))
    return pe, pb, mcap


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _win_rate(values: list[float]) -> float:
    if not values:
        return 0.0
    return sum(1 for v in values if v > 0) / len(values) * 100


def _std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = _mean(values)
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(var)


def _max_drawdown(returns: list[float]) -> float:
    """基于收益序列计算最大回撤（%）。

    returns 为逐期收益（%），构造累计净值后计算峰值到谷底的最大跌幅。
    """
    equity = 100.0
    peak = 100.0
    max_dd = 0.0
    for r in returns:
        equity *= (1 + r / 100)
        peak = max(peak, equity)
        dd = (peak - equity) / peak * 100
        max_dd = max(max_dd, dd)
    return max_dd
