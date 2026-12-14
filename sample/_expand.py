#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扩充 sample/universe.json 添加更多同行业股票，让相对估值策略有足够 peers。"""
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# 在已有行业上补充 peers
EXTRA = [
    # 白酒
    {"code": "600809", "name": "山西汾酒", "price": 195.30, "pct_change": -0.5, "pe_ttm": 22.5, "pb": 6.2, "ps": 8.5, "total_mcap": 2380, "circ_mcap": 2380, "industry": "白酒", "board": "主板"},
    {"code": "000596", "name": "古井贡酒", "price": 168.50, "pct_change": -1.2, "pe_ttm": 19.8, "pb": 5.0, "ps": 6.2, "total_mcap": 890, "circ_mcap": 890, "industry": "白酒", "board": "主板"},
    {"code": "002304", "name": "洋河股份", "price": 88.50, "pct_change": -2.0, "pe_ttm": 14.5, "pb": 2.8, "ps": 4.5, "total_mcap": 1330, "circ_mcap": 1330, "industry": "白酒", "board": "主板"},
    # 银行
    {"code": "600000", "name": "浦发银行", "price": 8.50, "pct_change": 0.3, "pe_ttm": 6.5, "pb": 0.45, "ps": 1.2, "total_mcap": 2490, "circ_mcap": 2490, "industry": "银行", "board": "主板"},
    {"code": "601288", "name": "农业银行", "price": 4.20, "pct_change": 0.5, "pe_ttm": 6.8, "pb": 0.65, "ps": 1.5, "total_mcap": 14700, "circ_mcap": 14700, "industry": "银行", "board": "主板"},
    {"code": "601988", "name": "中国银行", "price": 4.80, "pct_change": 0.2, "pe_ttm": 6.5, "pb": 0.62, "ps": 1.4, "total_mcap": 13500, "circ_mcap": 13500, "industry": "银行", "board": "主板"},
    # 家电
    {"code": "000810", "name": "创维集团", "price": 5.80, "pct_change": -1.5, "pe_ttm": 12.5, "pb": 0.85, "ps": 0.45, "total_mcap": 195, "circ_mcap": 195, "industry": "家电", "board": "主板"},
    {"code": "600690", "name": "海尔智家", "price": 28.50, "pct_change": 0.5, "pe_ttm": 14.2, "pb": 2.3, "ps": 1.0, "total_mcap": 2540, "circ_mcap": 2540, "industry": "家电", "board": "主板"},
    # 电子
    {"code": "000725", "name": "京东方A", "price": 4.20, "pct_change": -1.8, "pe_ttm": 50.5, "pb": 1.5, "ps": 1.8, "total_mcap": 1580, "circ_mcap": 1580, "industry": "电子", "board": "主板"},
    {"code": "002241", "name": "歌尔股份", "price": 18.50, "pct_change": -2.5, "pe_ttm": 25.8, "pb": 2.5, "ps": 1.5, "total_mcap": 635, "circ_mcap": 635, "industry": "电子", "board": "主板"},
    # 医药
    {"code": "600196", "name": "复星医药", "price": 25.30, "pct_change": -1.5, "pe_ttm": 28.5, "pb": 2.1, "ps": 2.5, "total_mcap": 670, "circ_mcap": 670, "industry": "医药", "board": "主板"},
    {"code": "000538", "name": "云南白药", "price": 55.80, "pct_change": -0.8, "pe_ttm": 18.5, "pb": 2.8, "ps": 3.5, "total_mcap": 950, "circ_mcap": 950, "industry": "医药", "board": "主板"},
    # 保险
    {"code": "601628", "name": "中国人寿", "price": 28.50, "pct_change": -0.2, "pe_ttm": 9.8, "pb": 0.95, "ps": 0.85, "total_mcap": 8030, "circ_mcap": 8030, "industry": "保险", "board": "主板"},
    # 证券
    {"code": "601066", "name": "中信建投", "price": 22.50, "pct_change": -1.2, "pe_ttm": 18.5, "pb": 1.8, "ps": 4.5, "total_mcap": 1750, "circ_mcap": 1750, "industry": "证券", "board": "主板"},
    {"code": "601995", "name": "中金公司", "price": 38.50, "pct_change": -1.5, "pe_ttm": 22.5, "pb": 1.5, "ps": 5.0, "total_mcap": 1480, "circ_mcap": 1480, "industry": "证券", "board": "主板"},
]

universe = json.loads((ROOT / "universe.json").read_text(encoding="utf-8"))
existing_codes = {s["code"] for s in universe}
for s in EXTRA:
    if s["code"] not in existing_codes:
        s.update({"suspend": False, "st": False, "snapshot_time": "2026-08-09T15:30:00"})
        universe.append(s)

(ROOT / "universe.json").write_text(
    json.dumps(universe, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(f"扩充完成，当前 {len(universe)} 只股票")
