#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 sample/financials + sample/history + sample/notices 测试数据。

每只股票根据行业特征生成不同的财务画像：
- 白酒/食品饮料：ROE 高、分红率高、增速中等
- 银行：ROE 中、PB 低（破净典型）
- 互联网/AI：增速快、PE 高
- 制造：PE/ROE 中等

历史 PE/PB 序列：5 年季度数据，含一段下行期（模拟历史最低分位）。
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

random.seed(42)

ROOT = Path(__file__).resolve().parent

# 行业画像：(roe, div_yield, growth_rate, pe_history_factor)
PROFILES = {
    "白酒": (28.0, 2.5, 15.0, "stable_high"),
    "食品饮料": (22.0, 2.0, 12.0, "stable"),
    "银行": (12.0, 5.5, 5.0, "low_pb"),
    "保险": (10.0, 3.0, 8.0, "low"),
    "电池": (16.0, 0.5, 25.0, "volatile"),
    "汽车": (13.0, 1.0, 20.0, "volatile"),
    "家电": (18.0, 3.5, 10.0, "stable"),
    "医药": (15.0, 0.8, 18.0, "stable"),
    "电子": (16.0, 0.8, 22.0, "stable"),
    "人工智能": (8.0, 0.2, 35.0, "volatile"),
    "证券": (10.0, 1.5, 12.0, "low"),
    "光伏": (8.0, 0.5, 18.0, "downtrend"),
    "旅游零售": (15.0, 1.2, 20.0, "downtrend"),
}


def _pe_series(base: float, mode: str, quarters: int = 20):
    """生成 PE 历史序列。"""
    out = []
    cur = base
    for q in range(quarters):
        # 不同模式不同趋势
        if mode == "stable_high":
            delta = random.gauss(0, 1.5)
        elif mode == "stable":
            delta = random.gauss(0, 1.0)
        elif mode == "low_pb":
            delta = random.gauss(0, 0.3)
        elif mode == "low":
            delta = random.gauss(0, 0.5)
        elif mode == "volatile":
            delta = random.gauss(0, 3.0)
        elif mode == "downtrend":
            delta = random.gauss(-0.8, 1.5)  # 趋势性下行
        else:
            delta = random.gauss(0, 1.0)
        cur = max(3.0, cur + delta)
        out.append(round(cur, 2))
    return out


def _generate_financial(code: str, industry: str, current_pe: float, current_pb: float):
    """生成单只股票的财务画像。"""
    roe, div_yield, growth, mode = PROFILES.get(industry, (10.0, 1.0, 10.0, "stable"))
    # 给每只股票加点扰动
    roe += random.gauss(0, 2.5)
    growth += random.gauss(0, 3.0)
    return {
        "roe": round(max(2.0, roe), 2),
        "net_margin": round(max(5.0, roe * 0.8 + random.gauss(0, 2)), 2),
        "revenue_yoy": round(growth, 2),
        "profit_yoy": round(growth + random.gauss(0, 4), 2),
        "div_yield": round(max(0.0, div_yield + random.gauss(0, 0.5)), 2),
        "div_payout_ratio": round(max(20.0, min(80.0, div_yield / max(roe, 1) * 100 + random.gauss(0, 5))), 2),
        "pe_history": _pe_series(current_pe, mode),
        "pb_history": _pe_series(current_pb, mode),
        # 估值修复空间（DCF 简化估算）
        "dcf_intrinsic_value": None,  # 由策略层计算
        "intrinsic_margin_pct": round(random.gauss(15, 25), 2),  # 模拟内在价值相对当前市值偏离度
    }


def _generate_history(code: str, current_pe: float, current_pb: float, current_mcap: float):
    """生成 5 年季度历史 PE/PB/市值 序列。"""
    n = 20  # 5 年 × 4 季
    # 历史走势：从较高位置逐步下行（模拟估值压缩周期）
    pe_series = []
    pb_series = []
    mcap_series = []
    for i in range(n):
        # 时间从远到近：早期较高 → 近期较低（模拟）
        factor = 1.4 - (i / n) * 0.5  # 1.4 → 0.9
        # 加点噪声
        noise_pe = random.gauss(0, 0.08) * current_pe
        noise_pb = random.gauss(0, 0.05) * current_pb
        noise_mcap = random.gauss(0, 0.05) * current_mcap
        pe = max(2.0, current_pe * factor + noise_pe)
        pb = max(0.2, current_pb * factor + noise_pb)
        mcap = max(100.0, current_mcap * factor + noise_mcap)
        pe_series.append(round(pe, 2))
        pb_series.append(round(pb, 2))
        mcap_series.append(round(mcap, 1))
    return {
        "code": code,
        "periods": n,
        "pe_series": pe_series,
        "pb_series": pb_series,
        "mcap_series": mcap_series,
        "current_pe": current_pe,
        "current_pb": current_pb,
        "current_mcap": current_mcap,
    }


def _generate_notices(code: str, name: str, industry: str):
    """生成公告列表（含负面舆情样本）。"""
    # 大部分股票无负面舆情
    notices = [
        {"date": "2026-08-01", "title": "2026年半年度报告摘要", "type": "定期报告"},
        {"date": "2026-08-05", "title": "关于召开2026年第三次临时股东大会的通知", "type": "股东大会"},
        {"date": "2026-08-08", "title": "关于股份回购进展情况的公告", "type": "股份回购"},
    ]

    # 部分股票模拟负面舆情（用于策略④验证）
    NEGATIVE_SAMPLES = {
        "002230": [  # 科大讯飞：高管减持
            {"date": "2026-08-08", "title": "关于公司高级管理人员减持股份计划的预披露公告", "type": "股份减持"},
            {"date": "2026-08-05", "title": "关于公司股东减持股份进展情况的公告", "type": "股份减持"},
        ],
        "601012": [  # 隆基绿能：被监管警示
            {"date": "2026-08-07", "title": "关于收到中国证券监督管理委员会警示函的公告", "type": "监管措施"},
            {"date": "2026-08-04", "title": "关于对深圳证券交易所关注函回复的公告", "type": "问询函"},
        ],
    }

    if code in NEGATIVE_SAMPLES:
        notices = NEGATIVE_SAMPLES[code] + notices

    return notices


def main():
    universe = json.loads((ROOT / "universe.json").read_text(encoding="utf-8"))
    for stock in universe:
        code = stock["code"]
        industry = stock["industry"]
        pe = stock["pe_ttm"]
        pb = stock["pb"]
        mcap = stock["total_mcap"]

        # Financials
        fin_path = ROOT / "financials" / f"{code}.json"
        fin_path.write_text(
            json.dumps(_generate_financial(code, industry, pe, pb), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # History
        hist_path = ROOT / "history" / f"{code}.json"
        hist_path.write_text(
            json.dumps(_generate_history(code, pe, pb, mcap), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # Notices
        notice_path = ROOT / "notices" / f"{code}.json"
        notice_path.write_text(
            json.dumps(_generate_notices(code, stock["name"], industry), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    print(f"已生成 {len(universe)} 只股票的 sample 数据")


if __name__ == "__main__":
    main()
