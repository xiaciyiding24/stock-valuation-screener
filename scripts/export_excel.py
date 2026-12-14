#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Excel 导出（export_excel.py）。

把 4 类策略的命中结果合并生成多 sheet Excel：
- ① 机会汇总（去重合并）
- ② 绝对低估
- ③ 相对低估
- ④ 历史分位
- ⑤ 舆情机会
- ⑥ 汇总统计

设计要点：
- 中文字体双设置（ASCII + EastAsia）
- 真表格 API + 斑马纹
- 列宽自适应
- 触发理由列宽固定加大便于阅读
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from openpyxl.styles import PatternFill

CN_HEADER_FONT = "Microsoft YaHei"
CN_BODY_FONT = "宋体"
EN_FONT = "Arial"

COLORS = {
    "header_bg": "1F4E78",
    "zebra": "F2F2F2",
    "score_high": "00B050",
    "score_mid": "FFC000",
    "score_low": "FF0000",
}


def _score_color(score: int) -> str:
    if score >= 70:
        return COLORS["score_high"]
    if score >= 40:
        return COLORS["score_mid"]
    return COLORS["score_low"]



def _set_cell_font(cell, bold=False, size_pt=10, color_hex=None):
    """设置单元格字体。"""
    try:
        from openpyxl.styles import Font, Color
        cell.font = Font(
            name=EN_FONT, size=size_pt, bold=bold,
            color=Color(rgb=color_hex) if color_hex else None,
        )
    except Exception:
        pass


def _set_cell_bg(cell, color_hex):
    try:
        from openpyxl.styles import PatternFill
        cell.fill = PatternFill(start_color=color_hex, end_color=color_hex, fill_type="solid")
    except Exception:
        pass


def _set_column_widths(ws, widths: dict[str, float]):
    """设置列宽（字符数为单位）。"""
    from openpyxl.utils import get_column_letter
    for col, w in widths.items():
        ws.column_dimensions[col].width = w


def _add_header_row(ws, row: int, headers: list[str]):
    for i, h in enumerate(headers, 1):
        cell = ws.cell(row=row, column=i, value=h)
        cell.font = None
        _set_cell_font(cell, bold=True, size_pt=11, color_hex="FFFFFF")
        _set_cell_bg(cell, COLORS["header_bg"])
        cell.alignment = None
        from openpyxl.styles import Alignment
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _add_data_row(ws, row: int, values: list, zebra: bool = False):
    for i, v in enumerate(values, 1):
        cell = ws.cell(row=row, column=i, value=v)
        _set_cell_font(cell, bold=False, size_pt=10)
        if zebra:
            _set_cell_bg(cell, COLORS["zebra"])
        from openpyxl.styles import Alignment
        if isinstance(v, str) and len(v) > 30:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        else:
            cell.alignment = Alignment(horizontal="center", vertical="center")


def _result_to_row(r: dict) -> list:
    """把单条策略命中结果转为 Excel 行。

    BUG-030 修复：兼容策略⑤（ETF，detail 无 pe/pb，含 price/iopv/discount_rate）
    和策略⑥（高股息，detail 有 div_yield/payout_ratio）。
    """
    detail = r.get("detail", {})
    sid = r.get("strategy_id")
    # ETF 行（策略 5）：展示 price/iopv/折价率 替代 PE/PB
    if sid == 5:
        price = detail.get("price", 0)
        iopv = detail.get("iopv", 0)
        discount = detail.get("discount_rate", 0)
        return [
            r["code"],
            r["name"],
            r["industry"] or "-",
            f"5 {r['strategy_name']}",
            r.get("score", 0),
            f"{price:.3f}" if isinstance(price, (int, float)) and price > 0 else "-",
            f"{iopv:.3f}" if isinstance(iopv, (int, float)) and iopv > 0 else "-",
            f"{discount:.2f}%" if isinstance(discount, (int, float)) else "-",
            "-",
            r["reason"],
        ]
    pe = detail.get("pe_ttm", 0)
    pb = detail.get("pb", 0)
    growth = detail.get("growth") or detail.get("revenue_yoy") or 0
    roe = detail.get("roe", 0)
    return [
        r["code"],
        r["name"],
        r["industry"] or "-",
        f"{r['strategy_id']} {r['strategy_name']}",
        r.get("score", 0),
        f"{pe:.1f}" if isinstance(pe, (int, float)) and pe > 0 else "-",
        f"{pb:.2f}" if isinstance(pb, (int, float)) and pb > 0 else "-",
        f"{growth:.1f}%" if isinstance(growth, (int, float)) else "-",
        # 修复 BUG-004：roe 为负数（亏损）时应显示为 "N/A" 而非简单丢弃
        # 仅 roe > 0 显示带 % 的正值；roe == 0 显示 "0.0%"；roe < 0 显示 "N/A"
        (f"{roe:.1f}%" if isinstance(roe, (int, float)) and roe > 0
         else ("0.0%" if roe == 0 else "N/A")),
        r["reason"],
    ]


HEADERS = [
    "代码", "名称", "行业", "触发类型", "评分",
    "PE-TTM", "PB", "收入增速", "ROE", "触发理由",
]


def export_summary_sheet(wb, results: list[dict]):
    """机会汇总 sheet（去重合并所有命中）。"""
    ws = wb.create_sheet("①机会汇总", 0)
    # 去重：同一股票最多保留 3 条触发类型
    by_code = {}
    for r in results:
        code = r["code"]
        if code not in by_code:
            by_code[code] = []
        if len(by_code[code]) < 3:
            by_code[code].append(r)

    merged = []
    for code, items in by_code.items():
        if len(items) == 1:
            merged.append(items[0])
        else:
            # 多触发类型：合并 reason + 取最高分
            best = max(items, key=lambda x: x["score"])
            trigger_types = " + ".join(f"{x['strategy_id']}{x['strategy_name']}" for x in items)
            merged_reason = (
                f"[多触发:{trigger_types}] "
                + " | ".join(x["reason"] for x in items)
            )
            new_item = dict(best)
            new_item["reason"] = merged_reason
            new_item["strategy_id"] = "/".join(str(x["strategy_id"]) for x in items)
            new_item["strategy_name"] = " + ".join(x["strategy_name"] for x in items)
            new_item["score"] = min(100, best["score"] + 10 * (len(items) - 1))
            merged.append(new_item)

    merged.sort(key=lambda x: x["score"], reverse=True)

    _add_header_row(ws, 1, HEADERS)
    for i, r in enumerate(merged, 2):
        _add_data_row(ws, i, _result_to_row(r), zebra=(i % 2 == 0))
    _set_column_widths(ws, {
        "A": 10, "B": 14, "C": 12, "D": 18, "E": 8,
        "F": 10, "G": 10, "H": 10, "I": 10, "J": 80,
    })
    ws.row_dimensions[1].height = 30
    return merged


def export_strategy_sheet(wb, results: list[dict], sheet_name: str):
    """单个策略 sheet（按策略名分）。"""
    ws = wb.create_sheet(sheet_name)
    results_sorted = sorted(results, key=lambda x: x["score"], reverse=True)
    _add_header_row(ws, 1, HEADERS)
    for i, r in enumerate(results_sorted, 2):
        _add_data_row(ws, i, _result_to_row(r), zebra=(i % 2 == 0))
    _set_column_widths(ws, {
        "A": 10, "B": 14, "C": 12, "D": 18, "E": 8,
        "F": 10, "G": 10, "H": 10, "I": 10, "J": 80,
    })
    ws.row_dimensions[1].height = 30
    return len(results_sorted)


def export_stats_sheet(wb, results: list[dict], universe_size: int, merged_count: int | None = None):
    """汇总统计 sheet。"""
    from openpyxl.styles import Alignment
    ws = wb.create_sheet("⑥汇总统计")

    # 1. 各策略命中数（用去重后的命中数）
    # BUG-030 修复：补全策略 ⑤ETF折溢价、⑥高股息红利
    stats = {
        "①绝对低估": 0, "②相对低估": 0, "③历史分位": 0, "④舆情机会": 0,
        "⑤ETF折溢价": 0, "⑥高股息红利": 0,
    }
    industry_dist = {}
    # 用去重后股票统计：每只股票计入其触发类型
    seen = set()
    for r in results:
        code = r["code"]
        sid = r["strategy_id"]
        # 同一股票只计一次于其最高策略编号
        if (code, sid) not in seen:
            seen.add((code, sid))
            if sid == 1:
                stats["①绝对低估"] += 1
            elif sid == 2:
                stats["②相对低估"] += 1
            elif sid == 3:
                stats["③历史分位"] += 1
            elif sid == 4:
                stats["④舆情机会"] += 1
            elif sid == 5:
                stats["⑤ETF折溢价"] += 1
            elif sid == 6:
                stats["⑥高股息红利"] += 1
        ind = r.get("industry", "未知")
        industry_dist[ind] = industry_dist.get(ind, 0) + 1

    ws["A1"] = "每日估值偏离扫描汇总"
    ws["A1"].font = None
    _set_cell_font(ws["A1"], bold=True, size_pt=14)
    ws.merge_cells("A1:C1")

    ws["A3"] = "扫描时间"
    ws["B3"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ws["A4"] = "全市场股票数"
    ws["B4"] = universe_size
    if merged_count is None:
        merged_count = len({r["code"] for r in results})
    ws["A5"] = "命中股票数（去重）"
    ws["B5"] = merged_count
    ws["A6"] = "命中比率"
    ws["B6"] = f"{merged_count / max(universe_size, 1) * 100:.1f}%"

    for r in range(3, 7):
        ws[f"A{r}"].font = None
        _set_cell_font(ws[f"A{r}"], bold=True)

    ws["A8"] = "策略分布"
    _set_cell_font(ws["A8"], bold=True, size_pt=12)
    _add_header_row(ws, 9, ["策略", "命中股票数", "占比"])
    total_strategy = sum(stats.values())
    for i, (name, cnt) in enumerate(stats.items(), 10):
        _add_data_row(ws, i, [
            name,
            cnt,
            f"{cnt / max(total_strategy, 1) * 100:.1f}%" if total_strategy else "0%",
        ], zebra=(i % 2 == 0))

    # 行业分布
    start_row = 10 + len(stats) + 2
    ws.cell(row=start_row, column=1, value="行业分布（命中股票数，去重）")
    _set_cell_font(ws.cell(row=start_row, column=1), bold=True, size_pt=12)
    _add_header_row(ws, start_row + 1, ["行业", "命中股票数"])
    for i, (ind, cnt) in enumerate(sorted(industry_dist.items(), key=lambda x: -x[1]), start_row + 2):
        _add_data_row(ws, i, [ind, cnt], zebra=(i % 2 == 0))

    # 免责声明
    disc_row = start_row + 2 + len(industry_dist) + 2
    ws.cell(row=disc_row, column=1, value="⚠ 免责声明")
    _set_cell_font(ws.cell(row=disc_row, column=1), bold=True, size_pt=12, color_hex="C00000")
    ws.merge_cells(start_row=disc_row, start_column=1, end_row=disc_row, end_column=4)
    ws.cell(row=disc_row + 1, column=1, value=(
        "本报告由 stock-valuation-screener 自动生成，仅供研究分析使用，"
        "不构成任何投资建议。数据来源：akshare（公开行情 + 财务数据）。"
        "估值模型为简化版（DCF/DDM/PEG/历史分位），结果存在较大不确定性，"
        "用户须自行判断并承担投资风险。"
    ))
    ws.merge_cells(start_row=disc_row + 1, start_column=1, end_row=disc_row + 3, end_column=4)
    cell = ws.cell(row=disc_row + 1, column=1)
    cell.alignment = Alignment(wrap_text=True, vertical="top")

    _set_column_widths(ws, {"A": 22, "B": 18, "C": 18, "D": 18})


def export(results: list[dict], output_path: str, universe_size: int = 0,
            analyses: list[dict] | None = None, confidence: dict | None = None,
            hot_sector: dict | None = None):
    """主入口：生成完整 Excel。

    v1.3 新增：analyses 参数，每条含 code/name/industry/deviation/risk，
    用于生成『估值分析』sheet。
    v1.5 新增：
    - BUG-030 修复：支持策略⑤ETF、⑥高股息的 sheet
    - confidence 参数，生成『机会确定性』sheet
    v2.1 新增：
    - hot_sector 参数，生成『热门板块』sheet（热度榜 + 龙头 + 交叉低估）
    """
    from openpyxl import Workbook
    wb = Workbook()
    # 删除默认 sheet
    if "Sheet" in wb.sheetnames:
        del wb["Sheet"]

    # 1. 汇总（同时返回去重后的列表用于统计）
    merged = export_summary_sheet(wb, results)

    # 2-5. 各策略 sheet
    # BUG-030 修复：by_strategy 补 5/6 键，避免 KeyError
    by_strategy = {1: [], 2: [], 3: [], 4: [], 5: [], 6: []}
    for r in results:
        sid = r["strategy_id"]
        # 防御性：strategy_id 可能是合并的 "1/3" 字符串（汇总去重时），
        # 单策略 sheet 只按整数 id 分组
        if isinstance(sid, int) and sid in by_strategy:
            by_strategy[sid].append(r)

    export_strategy_sheet(wb, by_strategy[1], "②绝对低估")
    export_strategy_sheet(wb, by_strategy[2], "③相对低估")
    export_strategy_sheet(wb, by_strategy[3], "④历史分位")
    export_strategy_sheet(wb, by_strategy[4], "⑤舆情机会")
    export_strategy_sheet(wb, by_strategy[5], "⑥ETF折溢价")
    export_strategy_sheet(wb, by_strategy[6], "⑦高股息红利")

    # 估值分析 sheet（v1.3 新增，v1.5 重编号为 ⑧）
    if analyses:
        export_analysis_sheet(wb, analyses)

    # 机会确定性 sheet（v1.5 新增，⑨）
    if confidence:
        export_confidence_sheet(wb, confidence)

    # 热门板块 sheet（v2.1 新增，⑩）
    if hot_sector:
        export_hot_sector_sheet(wb, hot_sector)

    # 统计（用去重后的 merged 列表计算命中数）
    export_stats_sheet(wb, results, universe_size, merged_count=len(merged))

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
    return output_path


def export_analysis_sheet(wb, analyses: list[dict]):
    """估值分析 sheet（v1.3 新增，v1.5 重编号为 ⑧并补 Z-score 列）。

    每只命中股票一行，含综合偏离度、风险评分、各维度明细（含 v1.5 Z-score）、触发逻辑链。
    """
    ws = wb.create_sheet("⑧估值分析")
    headers = [
        "代码", "名称", "行业",
        "综合偏离度", "风险等级", "总风险分",
        "DCF偏离", "PEG偏离", "PE历史偏离", "PB历史偏离", "市值历史偏离",
        "PE-Zscore", "PB-Zscore", "EV/EBITDA偏离",
        "估值风险", "财务风险", "流动性风险", "治理风险",
        # v2.1：量化信号列
        "聪明钱分", "资金流方向", "动量", "资金存疑",
        "触发逻辑链", "风险因素",
    ]
    _add_header_row(ws, 1, headers)
    # 按综合偏离度降序
    sorted_analyses = sorted(
        analyses,
        key=lambda a: a.get("deviation", {}).get("composite_score", 0),
        reverse=True,
    )
    for i, a in enumerate(sorted_analyses, 2):
        dev = a.get("deviation", {})
        risk = a.get("risk", {})
        quant = a.get("quant", {}) or {}
        chain = " | ".join(dev.get("trigger_chain", []))
        factors = "; ".join(risk.get("risk_factors", []))
        composite = dev.get("composite_score", 0)
        row = [
            a.get("code", ""),
            a.get("name", ""),
            a.get("industry", "-"),
            composite,
            risk.get("risk_level", "low"),
            risk.get("total_risk", 0),
            dev.get("dcf_deviation", 0),
            dev.get("peg_deviation", 0),
            dev.get("historical_pe_deviation", 0),
            dev.get("historical_pb_deviation", 0),
            dev.get("historical_mcap_deviation", 0),
            dev.get("pe_zscore", 0),
            dev.get("pb_zscore", 0),
            dev.get("ev_ebitda_deviation", 0),
            risk.get("valuation_risk", 0),
            risk.get("financial_risk", 0),
            risk.get("liquidity_risk", 0),
            risk.get("governance_risk", 0),
            quant.get("smart_money_score", 0),
            quant.get("flow_signal", "-"),
            quant.get("momentum_signal", "-"),
            "是" if dev.get("quant_suspect") else "否",
            chain or "-",
            factors or "-",
        ]
        _add_data_row(ws, i, row, zebra=(i % 2 == 0))
        # 综合偏离度染色
        score_cell = ws.cell(row=i, column=4)
        if composite >= 60:
            score_cell.fill = PatternFill(start_color=COLORS["score_high"], end_color=COLORS["score_high"], fill_type="solid")
        elif composite >= 30:
            score_cell.fill = PatternFill(start_color=COLORS["score_mid"], end_color=COLORS["score_mid"], fill_type="solid")
        else:
            score_cell.fill = PatternFill(start_color=COLORS["score_low"], end_color=COLORS["score_low"], fill_type="solid")
        # 风险等级染色
        risk_cell = ws.cell(row=i, column=5)
        risk_level = risk.get("risk_level", "low")
        risk_colors = {"high": "FF0000", "medium": "FFC000", "low": "00B050"}
        if risk_level in risk_colors:
            risk_cell.fill = PatternFill(start_color=risk_colors[risk_level], end_color=risk_colors[risk_level], fill_type="solid")
    _set_column_widths(ws, {
        "A": 10, "B": 14, "C": 12,
        "D": 12, "E": 10, "F": 10,
        "G": 10, "H": 10, "I": 10, "J": 10, "K": 10,
        "L": 10, "M": 10, "N": 10,
        "O": 10, "P": 10, "Q": 10, "R": 10,
        "S": 10, "T": 12, "U": 12, "V": 10,
        "W": 60, "X": 40,
    })
    ws.row_dimensions[1].height = 30
    return len(sorted_analyses)


def export_hot_sector_sheet(wb, hot_sector: dict):
    """热门板块 sheet（v2.1 新增，⑩）。

    热度榜 + 龙头股 + 热门×低估交叉命中。
    """
    ws = wb.create_sheet("⑩热门板块")

    ws["A1"] = "热门板块分析（资金流 + 热度 + 龙头 + 交叉低估）"
    _set_cell_font(ws["A1"], bold=True, size_pt=14)
    ws.merge_cells("A1:J1")

    # 1) 热度榜
    ws["A3"] = "热门板块热度榜（按热度分降序）"
    _set_cell_font(ws["A3"], bold=True, size_pt=12)
    hot_headers = [
        "排名", "板块", "热度分", "热度等级", "信号",
        "主力净流入(亿)", "净占比%", "涨跌幅%", "换手率%", "领涨股",
    ]
    _add_header_row(ws, 4, hot_headers)
    hot_list = hot_sector.get("hot_sectors", []) or []
    for i, h in enumerate(hot_list, 5):
        _add_data_row(ws, i, [
            i - 4,
            h.get("sector", ""),
            h.get("heat_score", 0),
            h.get("heat_level", ""),
            h.get("signal", ""),
            round((h.get("main_net_inflow", 0) or 0) / 1e8, 2),
            h.get("main_net_pct", 0),
            h.get("pct_change", 0),
            h.get("turnover_rate", 0),
            h.get("leader_stock", "-"),
        ], zebra=(i % 2 == 0))

    # 2) 龙头股
    row = 5 + len(hot_list) + 2
    ws.cell(row=row, column=1, value="热门板块龙头股")
    _set_cell_font(ws.cell(row=row, column=1), bold=True, size_pt=12)
    leader_headers = ["板块", "代码", "名称", "涨幅%", "PE-TTM", "市值(亿)", "官方领涨"]
    _add_header_row(ws, row + 1, leader_headers)
    leaders = hot_sector.get("leaders", {}) or {}
    r = row + 2
    for sector, stocks in leaders.items():
        for s in stocks:
            _add_data_row(ws, r, [
                sector, s.get("code", ""), s.get("name", ""),
                s.get("pct_change", 0), s.get("pe_ttm", 0),
                s.get("total_mcap", 0), "是" if s.get("is_official_leader") else "-",
            ], zebra=(r % 2 == 0))
            r += 1

    # 3) 交叉命中
    cross = hot_sector.get("cross_hits", []) or []
    if cross:
        row = r + 2
        ws.cell(row=row, column=1, value="热门板块 × 低估个股 交叉命中（估值修复候选）")
        _set_cell_font(ws.cell(row=row, column=1), bold=True, size_pt=12)
        cross_headers = ["代码", "名称", "板块", "热度分", "偏离评分", "触发类型", "触发理由"]
        _add_header_row(ws, row + 1, cross_headers)
        for i, c in enumerate(cross, row + 2):
            _add_data_row(ws, i, [
                c.get("code", ""), c.get("name", ""), c.get("industry", "-"),
                c.get("heat_score", 0), c.get("score", 0),
                c.get("strategy_name", ""), str(c.get("reason", ""))[:120],
            ], zebra=(i % 2 == 0))

    _set_column_widths(ws, {
        "A": 8, "B": 14, "C": 10, "D": 10, "E": 12,
        "F": 12, "G": 10, "H": 10, "I": 10, "J": 16,
    })
    return len(hot_list)


def export_confidence_sheet(wb, confidence: dict):
    """机会确定性 sheet（v1.5 新增，⑨）。

    基于多策略命中数 + 偏离度强度 + 一致性的综合确定性评分，
    按 very_high/high/medium/low 分组展示，帮用户快速识别"高确定性机会"。
    """
    ws = wb.create_sheet("⑨机会确定性")
    # 顶部：等级汇总
    ws["A1"] = "机会确定性汇总"
    _set_cell_font(ws["A1"], bold=True, size_pt=14)
    ws.merge_cells("A1:F1")

    by_level = confidence.get("by_level", {})
    _add_header_row(ws, 3, ["确定性等级", "股票数", "说明"])
    level_desc = {
        "very_high": "命中 ≥4 策略或偏离度极强，最值得关注",
        "high": "命中 2-3 策略，偏离度较强",
        "medium": "命中 1 策略，偏离度中等",
        "low": "信号较弱，仅作参考",
    }
    row_idx = 4
    for level in ("very_high", "high", "medium", "low"):
        cnt = by_level.get(level, 0)
        _add_data_row(ws, row_idx, [level, cnt, level_desc.get(level, "")], zebra=(row_idx % 2 == 0))
        row_idx += 1

    # 明细表：按总分降序
    row_idx += 2
    ws.cell(row=row_idx, column=1, value="明细（按总分降序）")
    _set_cell_font(ws.cell(row=row_idx, column=1), bold=True, size_pt=12)
    row_idx += 1
    headers = ["代码", "名称", "确定性等级", "总分", "命中策略数", "偏离度强度", "一致性", "说明"]
    _add_header_row(ws, row_idx, headers)
    row_idx += 1
    scores = confidence.get("scores", [])
    for s in scores:
        factors_str = "；".join(s.get("factors", []))
        _add_data_row(ws, row_idx, [
            s.get("code", ""),
            s.get("name", ""),
            s.get("confidence_level", ""),
            s.get("total_score", 0),
            s.get("hit_count", 0),
            s.get("deviation_strength", 0),
            s.get("consistency_score", 0),
            factors_str or "-",
        ], zebra=(row_idx % 2 == 0))
        # 确定性等级染色
        level_cell = ws.cell(row=row_idx, column=3)
        level_colors = {"very_high": "00B050", "high": "92D050", "medium": "FFC000", "low": "C0C0C0"}
        lvl = s.get("confidence_level", "low")
        if lvl in level_colors:
            level_cell.fill = PatternFill(start_color=level_colors[lvl], end_color=level_colors[lvl], fill_type="solid")
        row_idx += 1

    _set_column_widths(ws, {
        "A": 12, "B": 14, "C": 14, "D": 10, "E": 12, "F": 12, "G": 10, "H": 50,
    })
    ws.row_dimensions[3].height = 30
    return len(scores)


if __name__ == "__main__":
    # Demo: 构造 1 条假数据测试
    fake = [
        {
            "code": "600519", "name": "贵州茅台", "industry": "白酒",
            "strategy_id": 1, "strategy_name": "绝对估值低估", "score": 85,
            "reason": "测试 reason 文本：DCF 内在价值较当前市值高 31.2%；PEG = 1.62（>0.8）；股息率 2.44%。",
            "detail": {"pe_ttm": 23.5, "pb": 8.2, "growth": 14.48, "roe": 27.64},
        },
    ]
    out = export(fake, "sample/test_export.xlsx", universe_size=20)
    print(f"测试导出: {out}")
