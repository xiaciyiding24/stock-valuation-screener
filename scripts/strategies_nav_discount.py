#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""净值便宜板块分析模块（nav_discount.py，v2.3 新增）。

把行业/板块类 ETF 按板块归组，识别「净值便宜板块」——
即板块 ETF 整体价格低于基金净值（IOPV，折价交易）的板块，
相当于"打折买整个板块"的机会。

核心能力：
1. **板块归组**：从 ETF 名称提取板块（关键词库 + 同义词归一）
2. **板块净值聚合**：ETF 数量 / 平均折价率 / 最深折价 / 合计成交量
3. **净值便宜板块排名**：平均折价 ≤ 阈值 → 便宜板块候选
4. **热门 × 净值折价交叉**：热门板块同时净值折价 → 双重信号

设计要点：
- 纯 stdlib（无外部依赖）
- 与 etf_discount.py（策略⑤）互补：etf_discount 找单只 ETF 套利，
  nav_discount 找板块级别的系统性折价
- 所有字段经 _safe_float 容错，缺失按中性处理
"""
from __future__ import annotations

import math
import logging
from typing import Any

log = logging.getLogger(__name__)

# 板块关键词库（按长度降序匹配，命中即归组）
SECTOR_KEYWORDS = [
    "食品饮料", "人工智能", "旅游零售", "创新药", "新能源车", "消费电子",
    "半导体", "新能源", "医药", "医疗", "白酒", "银行", "证券", "保险",
    "券商",
    "房地产", "军工", "国防", "电子", "通信", "计算机", "云计算",
    "大数据", "软件", "光伏", "电池", "储能", "汽车", "家电", "农业",
    "养殖", "煤炭", "钢铁", "有色", "稀土", "石化", "石油", "化工",
    "基建", "建材", "电力", "环保", "物流", "传媒", "游戏", "影视",
    "互联网", "科技", "黄金", "免税", "旅游", "酒店", "航空", "机场",
    "港口", "航运", "红利", "消费", "地产", "芯片", "生物",
]

# 同义词 → 规范板块名
SECTOR_SYNONYMS = {
    "地产": "房地产", "芯片": "半导体", "医疗": "医药", "创新药": "医药",
    "生物": "医药", "新能源车": "汽车", "储能": "电池", "云计算": "计算机",
    "大数据": "计算机", "软件": "计算机", "国防": "军工", "免税": "旅游零售",
    "券商": "证券",
    "旅游": "旅游零售", "酒店": "旅游零售", "石油": "石化", "稀土": "有色",
    "消费电子": "电子",
}

# 不参与板块归组的 ETF 类型（无板块含义）
_EXCLUDE_TYPES = ("货币", "债券", "商品", "跨境")

# 默认配置
_DEFAULT_CFG = {
    "avg_discount_threshold": -0.5,   # 板块平均折价率 ≤ 此值视为净值便宜
    "deep_discount_threshold": -1.0,  # 单只 ETF 折价 ≤ 此值视为深折价
    "min_etfs": 1,                    # 板块至少 ETF 数量
    "min_volume": 10000.0,            # 板块合计成交量下限（手）
    "top_n": 10,                      # 输出 Top N
}


def _safe_float(v: Any, default: float = 0.0) -> float:
    if v is None:
        return default
    try:
        f = float(v)
        return f if not (math.isnan(f) or math.isinf(f)) else default
    except (TypeError, ValueError):
        return default


def extract_sector_from_etf_name(name: str) -> str:
    """从 ETF 名称提取所属板块（无法识别返回空串）。

    匹配规则：关键词库按长度降序动态排序（长词优先），首个命中即为板块；
    同义词归一到规范名（如 芯片→半导体、地产→房地产）。
    """
    if not name:
        return ""
    for kw in sorted(SECTOR_KEYWORDS, key=len, reverse=True):
        if kw in name:
            return SECTOR_SYNONYMS.get(kw, kw)
    return ""


def group_etfs_by_sector(
    etf_list: list[dict],
    exclude_types: tuple[str, ...] = _EXCLUDE_TYPES,
) -> dict[str, list[dict]]:
    """按板块归组 ETF（跳过货币/债券/商品/跨境及无法识别板块的 ETF）。"""
    groups: dict[str, list[dict]] = {}
    for etf in etf_list or []:
        etf_type = str(etf.get("type") or "")
        if etf_type and etf_type in exclude_types:
            continue
        sector = extract_sector_from_etf_name(str(etf.get("name") or ""))
        if not sector:
            continue
        groups.setdefault(sector, []).append(etf)
    return groups


def analyze_nav_discount_sectors(
    etf_list: list[dict],
    cfg: dict | None = None,
) -> list[dict]:
    """净值便宜板块分析：按板块聚合 ETF 折溢价并排名。

    Args:
        etf_list: ETF 行情列表（code/name/price/iopv/discount_rate/volume/type）
        cfg: 阈值配置（见 _DEFAULT_CFG）

    Returns:
        净值便宜板块列表（按 avg_discount 升序 = 折价越深越靠前），
        每项含 sector/etf_count/avg_discount/max_discount/nav_score/
        best_etf/signal/reason 等字段
    """
    c = dict(_DEFAULT_CFG)
    c.update(cfg or {})

    groups = group_etfs_by_sector(etf_list)
    out: list[dict] = []
    for sector, etfs in groups.items():
        if len(etfs) < int(c["min_etfs"]):
            continue
        discounts = [_safe_float(e.get("discount_rate")) for e in etfs]
        volumes = [_safe_float(e.get("volume")) for e in etfs]
        avg_disc = sum(discounts) / len(discounts)
        max_disc = min(discounts)  # 最深折价（最小值）
        total_volume = sum(volumes)
        if total_volume < _safe_float(c["min_volume"]):
            continue
        discount_count = sum(1 for d in discounts if d < 0)

        # 净值便宜判定：平均折价达标，或存在深折价 ETF
        is_cheap = avg_disc <= _safe_float(c["avg_discount_threshold"])
        has_deep = max_disc <= _safe_float(c["deep_discount_threshold"])
        if not (is_cheap or has_deep):
            continue

        best_idx = min(range(len(etfs)), key=lambda i: discounts[i])
        best = etfs[best_idx]

        # 净值便宜分（0-100）：折价深度 60 + 流动性 20 + ETF 覆盖 20
        depth_score = 60.0 * min(1.0, max(0.0, -avg_disc / 2.0))
        liq_score = 20.0 * min(1.0, math.log10(1.0 + total_volume) / 6.0)
        cover_score = 20.0 * min(1.0, len(etfs) / 3.0)
        nav_score = round(depth_score + liq_score + cover_score, 1)

        # 信号语义：平均折价达标才称（深度）净值折价；
        # 平均未达标但存在深折价 ETF → 局部深折价
        if is_cheap:
            signal = "深度净值折价" if has_deep else "净值折价"
        else:
            signal = "局部深折价"

        out.append({
            "sector": sector,
            "etf_count": len(etfs),
            "avg_discount": round(avg_disc, 3),
            "max_discount": round(max_disc, 3),
            "discount_etf_count": discount_count,
            "total_volume": round(total_volume, 0),
            "nav_score": nav_score,
            "signal": signal,
            "best_etf_code": str(best.get("code", "")),
            "best_etf_name": str(best.get("name", "")),
            "best_etf_discount": round(discounts[best_idx], 3),
            "is_hot": False,
            "reason": (
                f"板块 {len(etfs)} 只 ETF 平均折价 {avg_disc:.2f}%"
                f"（最深 {max_disc:.2f}%），合计成交 {total_volume:,.0f} 手，"
                f"可通过 {best.get('name', 'ETF')} 打折布局该板块。"
            ),
        })

    out.sort(key=lambda x: x["avg_discount"])
    return out[: int(c["top_n"])]


def full_nav_discount_analysis(
    etf_list: list[dict],
    hot_sector_names: list[str] | None = None,
    cfg: dict | None = None,
) -> dict:
    """综合净值便宜板块分析（报告用，一次返回全部数据）。

    Args:
        etf_list: ETF 行情列表
        hot_sector_names: 热门板块名列表（用于双重信号标记）
        cfg: 阈值配置

    Returns:
        {
            "nav_sectors": [净值便宜板块, ...],
            "cross_sectors": [热门×净值折价双重信号板块, ...],
            "summary": {"sector_count", "avg_discount_min", "etf_scanned"},
        }
    """
    hot_names = set(hot_sector_names or [])
    nav_sectors = analyze_nav_discount_sectors(etf_list, cfg)
    for item in nav_sectors:
        if item["sector"] in hot_names:
            item["is_hot"] = True
            item["signal"] = "热门+净值折价双重信号"
    cross = [item for item in nav_sectors if item["is_hot"]]
    return {
        "nav_sectors": nav_sectors,
        "cross_sectors": cross,
        "summary": {
            "etf_scanned": len(etf_list or []),
            "sector_count": len(nav_sectors),
            "cross_count": len(cross),
            "avg_discount_min": nav_sectors[0]["avg_discount"] if nav_sectors else 0.0,
        },
    }
