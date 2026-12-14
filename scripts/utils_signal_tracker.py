#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""signal_tracker.py — 命中跟踪闭环（v3.0 新增）

把「一次性筛选」升级为可验证的研究闭环：
  筛选命中 → 入库（scan_store）→ 之后的扫描日用现价回看历史命中 →
  输出 区间收益 / 验证结论（达标/失败/观察中）/ 策略通过率。

验证口径（保守，避免把运气当实力）：
  - 区间收益 = 现价 / 首次命中价 - 1（首次命中价缺失的记录跳过）；
  - 距今 ≥ min_hold_days 才下结论（默认 5 个交易日，太短的不算账）；
  - return ≥ pass_threshold（默认 +5%）→ 验证达标；
  - return ≤ -fail_threshold（默认 -10%）→ 验证失败（低估逻辑被市场否定）；
  - 其余 → 观察中。
  - ETF（策略⑤）是折溢价套利线索、非持有标的，默认排除在统计外
    （include_etf=False 时过滤 strategy_id=5）。

零额外网络请求：现价来自扫描阶段已拉取的行情快照（price_map）；
单独用 kb_cli.py track 回看时也只读数据库 + 传入的价格映射。
"""
from __future__ import annotations

import datetime
import sys
from dataclasses import dataclass

sys.dont_write_bytecode = True


DEFAULT_CFG = {
    "pass_threshold": 5.0,     # 区间收益 ≥ 此值（%）→ 验证达标
    "fail_threshold": -10.0,   # 区间收益 ≤ 此值（%）→ 验证失败
    "min_hold_days": 5,        # 距首次命中 ≥ N 个交易日才下结论
    "max_items": 50,           # 输出条数上限（按收益绝对值排序取最显著）
    "include_etf": False,      # 是否把策略⑤（ETF 折溢价）纳入统计
}


def _trading_days_between(d1: str, d2: str) -> int:
    """两日期间的近似交易日数（日历日 × 5/7，下取整）。"""
    try:
        a = datetime.date.fromisoformat(str(d1))
        b = datetime.date.fromisoformat(str(d2))
    except (TypeError, ValueError):
        return 0
    return max(0, int((b - a).days * 5 / 7))


@dataclass
class TrackedHit:
    code: str
    name: str = ""
    first_hit_date: str = ""
    last_hit_date: str = ""
    days_elapsed: int = 0
    hit_count: int = 0
    first_price: float | None = None
    current_price: float | None = None
    return_pct: float | None = None
    outcome: str = ""            # 验证达标 / 验证失败 / 观察中 / 数据不足
    strategies: str = ""
    avg_deviation: float | None = None
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "code": self.code, "name": self.name,
            "first_hit_date": self.first_hit_date, "last_hit_date": self.last_hit_date,
            "days_elapsed": self.days_elapsed, "hit_count": self.hit_count,
            "first_price": self.first_price, "current_price": self.current_price,
            "return_pct": self.return_pct, "outcome": self.outcome,
            "strategies": self.strategies, "avg_deviation": self.avg_deviation,
            "note": self.note,
        }


def track_previous_hits(prev_rows: list[dict],
                        price_map: dict[str, float],
                        cfg: dict | None = None,
                        today: str | None = None) -> dict:
    """历史命中 × 现价 → 逐股验证结论 + 汇总统计。

    prev_rows：scan_store.previous_hits() 的返回（按代码聚合的历史命中）。
    price_map：{code: 现价}，来自扫描阶段行情快照（demo 模式即样本价格）。
    """
    cfg = {**DEFAULT_CFG, **(cfg or {})}
    today = today or datetime.date.today().isoformat()
    items: list[TrackedHit] = []
    for row in prev_rows or []:
        code = str(row.get("code", ""))
        if not code:
            continue
        if not cfg.get("include_etf") and "5" in str(row.get("strategies", "")).split(","):
            continue
        first_price = row.get("first_price")
        cur_price = price_map.get(code)
        days = _trading_days_between(row.get("first_hit_date", ""), today)
        item = TrackedHit(
            code=code, name=row.get("name", "") or "",
            first_hit_date=row.get("first_hit_date", "") or "",
            last_hit_date=row.get("last_hit_date", "") or "",
            days_elapsed=days,
            hit_count=int(row.get("hit_count") or 0),
            first_price=first_price, current_price=cur_price,
            strategies=str(row.get("strategies", "") or ""),
            avg_deviation=row.get("avg_deviation"),
        )
        if first_price and cur_price and first_price > 0:
            item.return_pct = round((cur_price / first_price - 1) * 100, 2)
            if days < int(cfg.get("min_hold_days", 5)):
                item.outcome = "观察中"
                item.note = f"命中仅 {days} 个交易日，未到验证窗口"
            elif item.return_pct >= float(cfg.get("pass_threshold", 5.0)):
                item.outcome = "验证达标"
            elif item.return_pct <= float(cfg.get("fail_threshold", -10.0)):
                item.outcome = "验证失败"
                item.note = "低估逻辑未获市场验证，关注是否价值陷阱"
            else:
                item.outcome = "观察中"
        else:
            item.outcome = "数据不足"
            item.note = "缺首次命中价或现价，无法回看"
        items.append(item)

    # 显著优先：先按失败/达标（有结论）再按 |收益| 降序
    def _rank(it: TrackedHit):
        concl = 1 if it.outcome in ("验证达标", "验证失败") else 0
        return (concl, abs(it.return_pct or 0))
    items.sort(key=_rank, reverse=True)
    shown = items[:int(cfg.get("max_items", 50))]

    concluded = [i for i in items if i.outcome in ("验证达标", "验证失败")]
    passed = sum(1 for i in items if i.outcome == "验证达标")
    failed = sum(1 for i in items if i.outcome == "验证失败")
    returns = [i.return_pct for i in concluded if i.return_pct is not None]
    avg_return = round(sum(returns) / len(returns), 2) if returns else None
    pass_rate = round(passed / len(concluded) * 100, 1) if concluded else 0.0

    # 按策略聚合通过率（策略有效性横向对比）
    by_strategy: dict[str, dict] = {}
    for it in concluded:
        for sid in (it.strategies or "").split(","):
            sid = sid.strip()
            if not sid:
                continue
            agg = by_strategy.setdefault(f"策略{sid}", {"passed": 0, "failed": 0})
            agg["passed" if it.outcome == "验证达标" else "failed"] += 1
    for label, agg in by_strategy.items():
        total = agg["passed"] + agg["failed"]
        agg["total"] = total
        agg["pass_rate"] = round(agg["passed"] / total * 100, 1) if total else 0.0

    return {
        "items": [i.to_dict() for i in shown],
        "summary": {
            "tracked": len(items),
            "concluded": len(concluded),
            "passed": passed, "failed": failed,
            "watching": sum(1 for i in items if i.outcome == "观察中"),
            "no_data": sum(1 for i in items if i.outcome == "数据不足"),
            "pass_rate": pass_rate,
            "avg_return_pct": avg_return,
            "asof": today,
        },
        "by_strategy": by_strategy,
        "cfg": {k: cfg.get(k) for k in DEFAULT_CFG},
    }


def track_from_db(price_map: dict[str, float], db_path=None, cfg: dict | None = None,
                  before_date: str | None = None) -> dict:
    """一站式：从扫描历史库取全部历史命中并回看（kb_cli track / daily_scan 用）。"""
    import knowledge_base_scan_store as scan_store
    before = before_date or scan_store.today()
    prev_rows = scan_store.previous_hits(before, db_path=db_path)
    return track_previous_hits(prev_rows, price_map, cfg=cfg, today=before)


def format_tracking_summary(tracking: dict) -> str:
    """终端/日志摘要（报告层复用）。"""
    s = tracking.get("summary") or {}
    if not s.get("tracked"):
        return "命中跟踪: 暂无历史命中可回看（首次运行属正常）"
    lines = [f"命中跟踪: 回看 {s['tracked']} 只历史命中"
             f"（有结论 {s['concluded']}，通过率 {s['pass_rate']:.0f}%"
             + (f"，平均收益 {s['avg_return_pct']:+.1f}%" if s.get("avg_return_pct") is not None else "")
             + "）"]
    by_strategy = tracking.get("by_strategy") or {}
    if by_strategy:
        detail = "；".join(
            f"{label} {agg['passed']}/{agg['total']}（{agg['pass_rate']:.0f}%）"
            for label, agg in sorted(by_strategy.items()))
        lines.append(f"  策略验证: {detail}")
    for it in tracking.get("items", [])[:3]:
        ret = f"{it['return_pct']:+.1f}%" if it.get("return_pct") is not None else "—"
        lines.append(f"  - {it['code']} {it['name']} {it['first_hit_date']} 命中 → "
                     f"{ret}（{it['outcome']}）")
    return "\n".join(lines)
