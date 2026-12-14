#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略 ⑤：ETF 折溢价机会（v1.4 新增）。

判定逻辑：
1. 数据源：akshare.fund_etf_spot_em() 返回 1572 只 ETF 实时行情
2. 关键字段：基金折价率 / IOPV实时估值 / 最新价 / 成交量
3. 触发条件：
   - 折价率 < -1.0%（折价机会，可买入套利）
   - 或 折价率 > 1.5%（溢价机会，可卖出套利，但风险高）
4. 流动性过滤：成交量 > 10 万手
5. 业务过滤：剔除货币型 ETF（折溢价本身意义不大）

输出 reason 字段为自然语言，含套利空间估算。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


def _safe_float(val, default: float = 0.0) -> float:
    """安全转 float。"""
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


def _classify_etf_type(name: str) -> str:
    """根据 ETF 名称分类。

    Returns: "货币" / "跨境" / "行业" / "宽基" / "债券" / "商品" / "其他"
    """
    if not name:
        return "其他"
    if "货币" in name:
        return "货币"
    if any(kw in name for kw in ("纳指", "标普", "日经", "德国", "美国", "恒生", "港股", "中概", "海外")):
        return "跨境"
    if any(kw in name for kw in ("黄金", "白银", "有色", "能源", "商品")):
        return "商品"
    if any(kw in name for kw in ("国债", "信用债", "可转债", "债", "地方债")):
        return "债券"
    if any(kw in name for kw in ("沪深300", "上证50", "中证500", "中证1000", "创业板", "科创", "红利", "低波")):
        return "宽基"
    return "行业"


def screen(etf_data: dict, cfg: dict) -> list[dict]:
    """ETF 折溢价筛选。

    Args:
        etf_data: 单只 ETF 数据（含 code/name/price/iopv/discount_rate/volume/type 等）
        cfg: 策略配置
            {
              "discount_threshold": -1.0,  # 折价阈值（负数）
              "premium_threshold": 1.5,   # 溢价阈值
              "min_volume": 100000,      # 最小成交量（手）
              "exclude_types": ["货币"], # 排除类型
            }

    Returns:
        list[dict]: 命中时返回 1 条结果，未命中返回 []
    """
    discount = _safe_float(etf_data.get("discount_rate"))
    iopv = _safe_float(etf_data.get("iopv"))
    price = _safe_float(etf_data.get("price"))
    volume = _safe_float(etf_data.get("volume"))
    name = etf_data.get("name", "")
    code = etf_data.get("code", "")
    etf_type = etf_data.get("type") or _classify_etf_type(name)

    discount_threshold = cfg.get("discount_threshold", -1.0)
    premium_threshold = cfg.get("premium_threshold", 1.5)
    min_volume = cfg.get("min_volume", 100000)
    exclude_types = cfg.get("exclude_types", ["货币"])

    # 业务过滤
    if etf_type in exclude_types:
        return []

    # 流动性过滤
    if volume < min_volume:
        return []

    # 触发条件
    triggered = None
    if discount <= discount_threshold:
        triggered = "折价"
    elif discount >= premium_threshold:
        triggered = "溢价"
    if not triggered:
        return []

    # 套利空间估算（每万元本金可套利金额）
    arbitrage_yield_per_10k = abs(discount) * 100  # 简化：每万元 × 折价率
    if iopv > 0 and price > 0:
        # 更精确：IOPV 与价格的差值（每份）+ 买入 10000/iopv 份
        price_diff = abs(price - iopv)
        shares = 10000 / iopv
        arbitrage_yield_per_10k = round(price_diff * shares, 2)

    # 评分
    if triggered == "折价":
        # 折价越大，机会越大（注意风险：流动性）
        score = min(100, 60 + abs(discount) * 5)
    else:
        # 溢价套利风险高，分数低
        score = min(60, 30 + abs(discount) * 3)

    reason = (
        f"ETF 套利机会：当前{triggered}率 {discount:.2f}%"
        f"（IOPV {iopv:.3f} vs 价格 {price:.3f}）。"
        f"每万元本金套利空间约 ¥{arbitrage_yield_per_10k:.0f}。"
        f"成交量 {volume:,.0f} 手，流动性{'充足' if volume > 500000 else '一般'}。"
        f"类型：{etf_type}。"
    )

    return [{
        "code": code,
        "name": name,
        "industry": etf_type,  # 用 type 作为行业字段
        "strategy_id": 5,
        "strategy_name": "ETF 折溢价机会",
        "score": round(score, 1),
        "reason": reason,
        "detail": {
            "price": price,
            "iopv": iopv,
            "discount_rate": discount,
            "volume": volume,
            "arbitrage_yield_per_10k": arbitrage_yield_per_10k,
            "etf_type": etf_type,
            "direction": triggered,
        },
    }]