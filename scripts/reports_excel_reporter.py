#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Excel 报告生成器（excel_reporter.py）。

v2.0 升级：基于原有 export_excel.py，重构为 ExcelReporter 类，
新增：
- 估值偏离柱状图 sheet（嵌入 PNG）
- 板块 Z-Score 偏离图 sheet
- 策略分布饼图 sheet
- PE 分布直方图 sheet
- 报告封面 sheet
- 与 Word/PPT 共用同一数据接口

设计要点：
- 完全向后兼容（保留所有 v1.5 sheet）
- 图表用 PNG 嵌入（不依赖 openpyxl 原生 chart，避免渲染错误）
- 字体设置：Microsoft YaHei + Arial 双设置
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from reports_base import BASE_DIR, COLORS_HEX, COLORS_RGB, EXPORTS_DIR, confidence_color, ensure_dir, score_color, summarize_results, get_data_dir
from reports_chart_builder import chart_pe_distribution, chart_strategy_pie, chart_sector_deviation, chart_valuation_bar, chart_hot_sector_bar

log = logging.getLogger(__name__)


class ExcelReporter:
    """v2.0 Excel 报告生成器。

    用法：
        reporter = ExcelReporter()
        path = reporter.build(
            results=scan_results,
            analyses=analyses,
            output_path="outputs/2026-08-11.xlsx",
            title="每日估值扫描报告",
        )
    """

    def __init__(self):
        self.wb = None
        self.charts_dir = get_data_dir()

    def build(
        self,
        results: list[dict],
        analyses: list[dict] | None = None,
        confidence: dict | None = None,
        output_path: str | Path = None,
        title: str = "A股估值偏离扫描报告",
        universe_size: int = 0,
        include_charts: bool = True,
        hot_sector: dict | None = None,
        nav_sector: dict | None = None,
        portfolio: dict | None = None,
        quality: dict | None = None,
    ) -> str:
        """生成完整 Excel 报告，返回输出路径。

        Args:
            results: 扫描结果（来自 daily_scan.run()）
            analyses: 估值分析列表（来自 daily_scan）
            confidence: 机会确定性汇总
            output_path: 输出路径（默认 outputs/<日期>.xlsx）
            title: 报告标题
            universe_size: 全市场股票数
            include_charts: 是否包含图表 sheet
            hot_sector: v2.1 热门板块分析结果（full_hot_sector_analysis 输出）
            nav_sector: v2.3 净值便宜板块分析结果（full_nav_discount_analysis 输出）
            portfolio: v2.2 组合聚合摘要（aggregate_portfolio().to_dict()）
            quality: v2.2 数据质量汇总（evaluate_all_data_quality 输出）
        """
        self.wb = Workbook()
        if "Sheet" in self.wb.sheetnames:
            del self.wb["Sheet"]

        if output_path is None:
            ensure_dir(EXPORTS_DIR)
            from datetime import datetime
            output_path = EXPORTS_DIR / f"valuation_screen_{datetime.now():%Y-%m-%d}.xlsx"
        output_path = Path(output_path)
        ensure_dir(output_path.parent)

        # 1. 封面 sheet
        self._build_cover(results, analyses, confidence, title, universe_size)

        # 2. 执行摘要
        self._build_summary(results, analyses, confidence, universe_size)

        # 3. 机会汇总（去重）
        self._build_opportunity_summary(results)

        # 4. 各策略 sheet
        self._build_strategy_sheets(results)

        # 5. 估值分析 sheet
        if analyses:
            self._build_analysis_sheet(analyses)

        # 6. 机会确定性 sheet
        if confidence:
            self._build_confidence_sheet(confidence)

        # 6.5 v2.1：热门板块 sheet
        if hot_sector:
            try:
                self._build_hot_sector_sheet(hot_sector)
            except Exception as e:
                log.warning("热门板块 sheet 生成失败（不影响主报告）: %s", e)

        # 6.55 v2.3：净值便宜板块 sheet
        if nav_sector:
            try:
                self._build_nav_sector_sheet(nav_sector)
            except Exception as e:
                log.warning("净值便宜板块 sheet 生成失败（不影响主报告）: %s", e)

        # 6.6 v2.2：组合摘要 sheet
        if portfolio:
            try:
                self._build_portfolio_sheet(portfolio)
            except Exception as e:
                log.warning("组合摘要 sheet 生成失败（不影响主报告）: %s", e)

        # 6.7 v2.2：数据质量 sheet
        if quality:
            try:
                self._build_quality_sheet(quality)
            except Exception as e:
                log.warning("数据质量 sheet 生成失败（不影响主报告）: %s", e)

        # 7. 图表 sheet（v2.0 新增；v2.1 含热门板块资金流图）
        if include_charts and (results or hot_sector):
            try:
                self._build_charts_sheets(results, analyses, hot_sector)
            except Exception as e:
                log.warning("图表 sheet 生成失败（不影响主报告）: %s", e)

        # 8. 免责声明 sheet
        self._build_disclaimer()

        self.wb.save(str(output_path))
        log.info("Excel 报告已生成: %s", output_path)
        return str(output_path)

    # ============================================================
    # 字体工具（解决 Excel 字体报错）
    # ============================================================

    def _set_font(self, cell, bold=False, size_pt=10, color_hex=None):
        """设置单元格字体（兼容 Excel 2007+，双字体设置避免乱码）。"""
        try:
            cell.font = Font(
                name="Microsoft YaHei",  # 中文字体
                size=size_pt,
                bold=bold,
                color=color_hex,
            )
        except Exception:
            pass

    def _set_fill(self, cell, color_hex: str):
        try:
            cell.fill = PatternFill(
                start_color=color_hex.lstrip("#"),
                end_color=color_hex.lstrip("#"),
                fill_type="solid",
            )
        except Exception:
            pass

    def _set_alignment(self, cell, horizontal="center", vertical="center",
                       wrap_text=False):
        try:
            cell.alignment = Alignment(
                horizontal=horizontal, vertical=vertical, wrap_text=wrap_text
            )
        except Exception:
            pass

    def _add_header_row(self, ws, row: int, headers: list[str]):
        for i, h in enumerate(headers, 1):
            cell = ws.cell(row=row, column=i, value=h)
            self._set_font(cell, bold=True, size_pt=11, color_hex="FFFFFF")
            self._set_fill(cell, COLORS_HEX["header_bg"])
            self._set_alignment(cell, wrap_text=True)
        ws.row_dimensions[row].height = 28

    def _add_data_row(self, ws, row: int, values: list, zebra: bool = False):
        for i, v in enumerate(values, 1):
            cell = ws.cell(row=row, column=i, value=v)
            self._set_font(cell, size_pt=10)
            if zebra:
                self._set_fill(cell, COLORS_HEX["zebra"])
            if isinstance(v, str) and len(v) > 30:
                self._set_alignment(cell, horizontal="left", wrap_text=True)
            else:
                self._set_alignment(cell)

    # ============================================================
    # Sheet 1：封面
    # ============================================================

    def _build_cover(self, results, analyses, confidence, title, universe_size):
        from datetime import datetime
        ws = self.wb.create_sheet("封面", 0)

        # 主标题（合并 A1:F3）
        ws.merge_cells("A1:F3")
        ws["A1"] = title
        self._set_font(ws["A1"], bold=True, size_pt=24, color_hex=COLORS_RGB["title"])
        self._set_alignment(ws["A1"])

        # 副标题（合并 A4:F4）
        ws.merge_cells("A4:F4")
        ws["A4"] = (
            f"扫描时间: {datetime.now():%Y-%m-%d %H:%M:%S}  |  "
            f"全市场股票: {universe_size} 只  |  命中: {len(results)} 条"
        )
        self._set_font(ws["A4"], size_pt=12, color_hex=COLORS_RGB["subtitle"])
        self._set_alignment(ws["A4"])

        # 数据概览（合并 A6:F6 大标题）
        ws.merge_cells("A6:F6")
        ws["A6"] = "数据概览"
        self._set_font(ws["A6"], bold=True, size_pt=14, color_hex=COLORS_RGB["title"])

        # 关键指标（4 行）
        summary = summarize_results(results, analyses)
        rows = [
            ("全市场股票数", universe_size),
            ("命中股票数（去重）", len({r["code"] for r in results})),
            ("最高综合偏离度", f"{summary['top_score']:.1f}"),
            ("平均综合偏离度", f"{summary['avg_score']:.1f}"),
            ("覆盖行业数", summary["industries_count"]),
            ("高确定性机会（≥70分）", summary["high_confidence"]),
        ]
        for i, (k, v) in enumerate(rows, 7):
            ws[f"A{i}"] = k
            ws[f"B{i}"] = v
            self._set_font(ws[f"A{i}"], bold=True, size_pt=11)
            self._set_font(ws[f"B{i}"], size_pt=11)
            self._set_alignment(ws[f"A{i}"], horizontal="left")
            self._set_alignment(ws[f"B{i}"])

        # 免责声明
        ws.merge_cells("A15:F18")
        ws["A15"] = (
            "⚠ 免责声明: 本报告由 stock-valuation-screener 自动生成，仅供研究分析使用，"
            "不构成任何投资建议。估值模型为简化版（DCF/DDM/PEG/历史分位 + Z-Score），"
            "结果存在不确定性。用户须自行判断并承担投资风险。"
        )
        self._set_font(ws["A15"], size_pt=10, color_hex="C00000")
        self._set_alignment(ws["A15"], wrap_text=True, vertical="top")

        # 列宽
        for col_letter, w in [("A", 22), ("B", 22), ("C", 22),
                              ("D", 22), ("E", 22), ("F", 22)]:
            ws.column_dimensions[col_letter].width = w
        ws.row_dimensions[1].height = 40

    # ============================================================
    # Sheet 2：执行摘要
    # ============================================================

    def _build_summary(self, results, analyses, confidence, universe_size):
        ws = self.wb.create_sheet("执行摘要")
        summary = summarize_results(results, analyses)

        ws.merge_cells("A1:E1")
        ws["A1"] = "执行摘要"
        self._set_font(ws["A1"], bold=True, size_pt=16, color_hex=COLORS_RGB["title"])

        # 策略分布表
        ws["A3"] = "策略命中分布"
        self._set_font(ws["A3"], bold=True, size_pt=12)
        self._add_header_row(ws, 4, ["策略", "命中数", "占比", "代表标的", "说明"])

        strategy_names = {
            1: "绝对低估", 2: "相对低估", 3: "历史分位",
            4: "舆情机会", 5: "ETF折溢价", 6: "高股息红利",
        }
        total = sum(summary["by_strategy"].values()) or 1
        sorted_strat = sorted(summary["by_strategy"].items(), key=lambda x: -x[1])
        for i, (sname, cnt) in enumerate(sorted_strat, 5):
            # 代表标的（取该策略最高分）
            sid = int(sname.replace("策略", ""))
            candidates = [r for r in results if r.get("strategy_id") == sid]
            top = max(candidates, key=lambda x: x.get("score", 0), default={})
            rep = top.get("name", "-") if top else "-"
            self._add_data_row(ws, i, [
                sname + " " + strategy_names.get(sid, ""),
                cnt,
                f"{cnt / total * 100:.1f}%",
                rep,
                f"最高 {max((r.get('score', 0) for r in candidates), default=0):.0f} 分",
            ], zebra=(i % 2 == 0))

        # 行业分布
        start_row = 5 + len(sorted_strat) + 2
        ws[f"A{start_row}"] = "行业分布"
        self._set_font(ws[f"A{start_row}"], bold=True, size_pt=12)
        self._add_header_row(ws, start_row + 1, ["行业", "命中数", "占比", "代表标的", ""])
        sorted_ind = sorted(summary["by_industry"].items(), key=lambda x: -x[1])
        ind_total = sum(c for _, c in sorted_ind) or 1
        for i, (ind, cnt) in enumerate(sorted_ind[:15], start_row + 2):
            ind_candidates = [r for r in results if r.get("industry") == ind]
            top = max(ind_candidates, key=lambda x: x.get("score", 0), default={})
            rep = top.get("name", "-") if top else "-"
            self._add_data_row(ws, i, [
                ind, cnt, f"{cnt / ind_total * 100:.1f}%", rep, "",
            ], zebra=(i % 2 == 0))

        # 列宽
        ws.column_dimensions["A"].width = 22
        ws.column_dimensions["B"].width = 12
        ws.column_dimensions["C"].width = 12
        ws.column_dimensions["D"].width = 18
        ws.column_dimensions["E"].width = 30

    # ============================================================
    # Sheet 3：机会汇总（去重）
    # ============================================================

    def _build_opportunity_summary(self, results):
        ws = self.wb.create_sheet("机会汇总")
        headers = ["代码", "名称", "行业", "触发类型", "评分",
                   "PE-TTM", "PB", "收入增速", "ROE", "触发理由"]
        self._add_header_row(ws, 1, headers)

        # 去重合并
        by_code: dict[str, list[dict]] = {}
        for r in results:
            code = r["code"]
            by_code.setdefault(code, [])
            if len(by_code[code]) < 3:
                by_code[code].append(r)

        merged = []
        for code, items in by_code.items():
            if len(items) == 1:
                merged.append(items[0])
            else:
                best = max(items, key=lambda x: x.get("score", 0) or 0)
                types_str = " + ".join(
                    f"{x.get('strategy_id')}{x.get('strategy_name', '')}" for x in items
                )
                merged.append({
                    **best,
                    "reason": f"[多触发:{types_str}] " + " | ".join(
                        str(x.get("reason", ""))[:100] for x in items
                    ),
                    "score": min(100, (best.get("score", 0) or 0) + 10 * (len(items) - 1)),
                })
        merged.sort(key=lambda x: x.get("score", 0) or 0, reverse=True)

        for i, r in enumerate(merged, 2):
            self._add_data_row(ws, i, self._result_to_row(r), zebra=(i % 2 == 0))

        # 列宽
        widths = {"A": 10, "B": 14, "C": 12, "D": 22, "E": 8,
                  "F": 10, "G": 10, "H": 10, "I": 10, "J": 80}
        for col, w in widths.items():
            ws.column_dimensions[col].width = w

    def _result_to_row(self, r: dict) -> list:
        """结果字典 → 行（兼容 ETF/股票）。"""
        detail = r.get("detail", {}) or {}
        sid = r.get("strategy_id")
        if sid == 5:
            price = detail.get("price", 0)
            iopv = detail.get("iopv", 0)
            discount = detail.get("discount_rate", 0)
            return [
                r.get("code", ""), r.get("name", ""),
                r.get("industry", "-"),
                f"5 {r.get('strategy_name', '')}",
                r.get("score", 0),
                "-", "-", "-", "-",
                f"价格 {price:.3f} / IOPV {iopv:.3f} / 折价率 {discount:.2f}%。"
                + " " + str(r.get("reason", "")),
            ]
        pe = detail.get("pe_ttm", 0)
        pb = detail.get("pb", 0)
        growth = detail.get("growth") or detail.get("revenue_yoy") or 0
        roe = detail.get("roe", 0)
        return [
            r.get("code", ""), r.get("name", ""),
            r.get("industry", "-"),
            f"{sid} {r.get('strategy_name', '')}",
            r.get("score", 0),
            f"{pe:.1f}" if isinstance(pe, (int, float)) and pe > 0 else "-",
            f"{pb:.2f}" if isinstance(pb, (int, float)) and pb > 0 else "-",
            f"{growth:.1f}%" if isinstance(growth, (int, float)) else "-",
            (f"{roe:.1f}%" if isinstance(roe, (int, float)) and roe > 0
             else ("0.0%" if roe == 0 else "N/A")),
            str(r.get("reason", "")),
        ]

    # ============================================================
    # Sheet 4：各策略 sheet
    # ============================================================

    def _build_strategy_sheets(self, results):
        by_strategy = {1: [], 2: [], 3: [], 4: [], 5: [], 6: []}
        for r in results:
            sid = r.get("strategy_id")
            if isinstance(sid, int) and sid in by_strategy:
                by_strategy[sid].append(r)

        sheet_names = {
            1: "①绝对低估", 2: "②相对低估", 3: "③历史分位",
            4: "④舆情机会", 5: "⑤ETF折溢价", 6: "⑥高股息红利",
        }
        for sid, items in by_strategy.items():
            ws = self.wb.create_sheet(sheet_names[sid])
            headers = ["代码", "名称", "行业", "触发类型", "评分",
                       "PE-TTM", "PB", "收入增速", "ROE", "触发理由"]
            self._add_header_row(ws, 1, headers)
            sorted_r = sorted(items, key=lambda x: x.get("score", 0) or 0, reverse=True)
            for i, r in enumerate(sorted_r, 2):
                self._add_data_row(ws, i, self._result_to_row(r), zebra=(i % 2 == 0))
            widths = {"A": 10, "B": 14, "C": 12, "D": 22, "E": 8,
                      "F": 10, "G": 10, "H": 10, "I": 10, "J": 80}
            for col, w in widths.items():
                ws.column_dimensions[col].width = w

    # ============================================================
    # Sheet 5：估值分析（v1.3 兼容）
    # ============================================================

    def _build_analysis_sheet(self, analyses):
        ws = self.wb.create_sheet("⑦估值分析")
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
        self._add_header_row(ws, 1, headers)

        sorted_a = sorted(
            analyses,
            key=lambda a: a.get("deviation", {}).get("composite_score", 0),
            reverse=True,
        )
        for i, a in enumerate(sorted_a, 2):
            dev = a.get("deviation", {})
            risk = a.get("risk", {})
            quant = a.get("quant", {}) or {}
            row = [
                a.get("code", ""), a.get("name", ""), a.get("industry", "-"),
                dev.get("composite_score", 0),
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
                " | ".join(dev.get("trigger_chain", [])) or "-",
                "; ".join(risk.get("risk_factors", [])) or "-",
            ]
            self._add_data_row(ws, i, row, zebra=(i % 2 == 0))
            # 综合偏离度染色
            score = dev.get("composite_score", 0)
            self._set_fill(ws.cell(row=i, column=4), score_color(score))
            # 风险等级染色
            lvl = risk.get("risk_level", "low")
            self._set_fill(ws.cell(row=i, column=5), COLORS_HEX["score_low"] if lvl == "high" else COLORS_HEX["score_mid"] if lvl == "medium" else COLORS_HEX["score_high"])
            # 资金存疑染色
            if dev.get("quant_suspect"):
                self._set_fill(ws.cell(row=i, column=20), COLORS_HEX["score_low"])

        widths = {"A": 10, "B": 14, "C": 12, "D": 12, "E": 10, "F": 10,
                  "G": 10, "H": 10, "I": 10, "J": 10, "K": 10,
                  "L": 10, "M": 10, "N": 10,
                  "O": 10, "P": 10, "Q": 10, "R": 10,
                  "S": 10, "T": 12, "U": 12, "V": 10,
                  "W": 60, "X": 40}
        for col, w in widths.items():
            ws.column_dimensions[col].width = w

    # ============================================================
    # Sheet 6：机会确定性
    # ============================================================

    def _build_confidence_sheet(self, confidence):
        ws = self.wb.create_sheet("⑧机会确定性")
        ws.merge_cells("A1:F1")
        ws["A1"] = "机会确定性汇总"
        self._set_font(ws["A1"], bold=True, size_pt=14)

        by_level = confidence.get("by_level", {})
        self._add_header_row(ws, 3, ["等级", "股票数", "说明"])
        level_desc = {
            "very_high": "≥4 策略命中，偏离度极强",
            "high": "2-3 策略命中，偏离度较强",
            "medium": "1 策略命中，偏离度中等",
            "low": "信号较弱，仅作参考",
        }
        for i, level in enumerate(("very_high", "high", "medium", "low"), 4):
            cnt = by_level.get(level, 0)
            self._add_data_row(ws, i, [level, cnt, level_desc[level]], zebra=(i % 2 == 0))

        # 明细
        start_row = 4 + 4 + 2
        ws[f"A{start_row}"] = "明细（按总分降序）"
        self._set_font(ws[f"A{start_row}"], bold=True, size_pt=12)
        self._add_header_row(ws, start_row + 1, ["代码", "名称", "等级", "总分", "命中数", "偏离度强度", "一致性", "说明"])
        for i, s in enumerate(confidence.get("scores", []), start_row + 2):
            self._add_data_row(ws, i, [
                s.get("code", ""), s.get("name", ""),
                s.get("confidence_level", ""),
                s.get("total_score", 0),
                s.get("hit_count", 0),
                s.get("deviation_strength", 0),
                s.get("consistency_score", 0),
                "；".join(s.get("factors", [])) or "-",
            ], zebra=(i % 2 == 0))
            self._set_fill(ws.cell(row=i, column=3), confidence_color(s.get("confidence_level", "low")))

        ws.column_dimensions["A"].width = 12
        ws.column_dimensions["B"].width = 14
        ws.column_dimensions["C"].width = 14
        ws.column_dimensions["D"].width = 10
        ws.column_dimensions["E"].width = 12
        ws.column_dimensions["F"].width = 14
        ws.column_dimensions["G"].width = 12
        ws.column_dimensions["H"].width = 50

    # ============================================================
    # Sheet 6.5：热门板块（v2.1 新增）
    # ============================================================

    def _build_hot_sector_sheet(self, hot_sector: dict):
        """热门板块热度榜 + 龙头股 + 热门×低估交叉命中 + 估值偏离股（v2.4）。"""
        ws = self.wb.create_sheet("⑬热门板块")

        ws.merge_cells("A1:N1")
        ws["A1"] = "热门板块分析（资金流 + 热度 + 估值画像 + 龙头 + 交叉低估 + 估值偏离）"
        self._set_font(ws["A1"], bold=True, size_pt=14, color_hex=COLORS_RGB["title"])
        self._set_alignment(ws["A1"])

        # 1) 热门板块热度榜（v2.4 新增估值画像列）
        ws["A3"] = "热门板块热度榜（按热度分降序）"
        self._set_font(ws["A3"], bold=True, size_pt=12)
        self._add_header_row(ws, 4, [
            "排名", "板块", "热度分", "热度等级", "信号",
            "主力净流入(亿)", "净占比%", "涨跌幅%", "换手率%", "领涨股",
            "估值水平", "PE Z分", "热度×估值", "资金持续性",
        ])
        hot_list = hot_sector.get("hot_sectors", []) or []
        for i, h in enumerate(hot_list, 5):
            self._add_data_row(ws, i, [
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
                h.get("valuation_level", "-") or "-",
                h.get("pe_zscore", 0),
                h.get("quadrant", "-") or "-",
                h.get("flow_sustainability", "-") or "-",
            ], zebra=(i % 2 == 0))
            self._set_fill(ws.cell(row=i, column=3), score_color(h.get("heat_score", 0)))

        # 2) 龙头股
        row = 5 + len(hot_list) + 2
        ws[f"A{row}"] = "热门板块龙头股"
        self._set_font(ws[f"A{row}"], bold=True, size_pt=12)
        self._add_header_row(ws, row + 1, [
            "板块", "代码", "名称", "涨幅%", "PE-TTM", "市值(亿)", "官方领涨",
        ])
        leaders = hot_sector.get("leaders", {}) or {}
        r = row + 2
        for sector, stocks in leaders.items():
            for s in stocks:
                self._add_data_row(ws, r, [
                    sector, s.get("code", ""), s.get("name", ""),
                    s.get("pct_change", 0), s.get("pe_ttm", 0),
                    s.get("total_mcap", 0), "是" if s.get("is_official_leader") else "-",
                ], zebra=(r % 2 == 0))
                r += 1

        # 3) 热门×低估交叉命中
        cursor = r
        cross = hot_sector.get("cross_hits", []) or []
        if cross:
            row = cursor + 2
            ws[f"A{row}"] = "热门板块 × 低估个股 交叉命中（估值修复候选）"
            self._set_font(ws[f"A{row}"], bold=True, size_pt=12)
            self._add_header_row(ws, row + 1, [
                "代码", "名称", "板块", "热度分", "偏离评分",
                "触发类型", "触发理由",
            ])
            for i, c in enumerate(cross, row + 2):
                self._add_data_row(ws, i, [
                    c.get("code", ""), c.get("name", ""), c.get("industry", "-"),
                    c.get("heat_score", 0), c.get("score", 0),
                    c.get("strategy_name", ""), str(c.get("reason", ""))[:120],
                ], zebra=(i % 2 == 0))
            cursor = row + 1 + len(cross)

        # 4) v2.3：热门板块估值便宜股
        bargains = hot_sector.get("bargains", []) or []
        if bargains:
            row = cursor + 2
            ws[f"A{row}"] = "热门板块估值便宜股（v2.3 主动便宜度扫描）"
            self._set_font(ws[f"A{row}"], bold=True, size_pt=12)
            self._add_header_row(ws, row + 1, [
                "板块", "代码", "名称", "便宜分", "PE", "PE偏板块中位",
                "PB", "PB偏板块中位", "市值(亿)", "理由",
            ])
            for i, b in enumerate(bargains, row + 2):
                self._add_data_row(ws, i, [
                    b.get("sector", ""), b.get("code", ""), b.get("name", ""),
                    b.get("cheap_score", 0), b.get("pe_ttm", 0),
                    f"{b.get('pe_dev_pct', 0):+.0f}%",
                    b.get("pb", 0), f"{b.get('pb_dev_pct', 0):+.0f}%",
                    b.get("total_mcap_yi", 0), str(b.get("reason", ""))[:100],
                ], zebra=(i % 2 == 0))
                self._set_fill(ws.cell(row=i, column=4), score_color(b.get("cheap_score", 0)))
            cursor = row + 1 + len(bargains)

        # 5) v2.4：热门板块估值偏离股（便宜度+热度+基本面+资金四维评分）
        divergences = hot_sector.get("divergences", []) or []
        if divergences:
            row = cursor + 2
            ws[f"A{row}"] = "热门板块估值偏离股（v2.4 四维偏离度评分，按偏离分降序）"
            self._set_font(ws[f"A{row}"], bold=True, size_pt=12)
            self._add_header_row(ws, row + 1, [
                "板块", "代码", "名称", "偏离分", "偏离等级", "便宜分",
                "PE偏板块中位", "热度分", "基本面", "资金确认", "资金面说明",
            ])
            for i, d in enumerate(divergences, row + 2):
                self._add_data_row(ws, i, [
                    d.get("sector", ""), d.get("code", ""), d.get("name", ""),
                    d.get("divergence_score", 0), d.get("divergence_level", ""),
                    d.get("cheap_score", 0), f"{d.get('pe_dev_pct', 0):+.0f}%",
                    d.get("heat_score", 0),
                    str(d.get("quality_note", ""))[:40],
                    str(d.get("flow_note", ""))[:40],
                    str(d.get("reason", ""))[:100],
                ], zebra=(i % 2 == 0))
                self._set_fill(ws.cell(row=i, column=4), score_color(d.get("divergence_score", 0)))

        widths = {"A": 8, "B": 14, "C": 10, "D": 10, "E": 12,
                  "F": 12, "G": 10, "H": 10, "I": 10, "J": 16,
                  "K": 12, "L": 10, "M": 14, "N": 14}
        for col, w in widths.items():
            ws.column_dimensions[col].width = w

    def _build_nav_sector_sheet(self, nav_sector: dict):
        """v2.3：净值便宜板块排名 sheet。"""
        ws = self.wb.create_sheet("⑭净值便宜板块")

        ws.merge_cells("A1:J1")
        ws["A1"] = "净值便宜板块分析（板块 ETF 折价聚合 · v2.3）"
        self._set_font(ws["A1"], bold=True, size_pt=14, color_hex=COLORS_RGB["title"])
        self._set_alignment(ws["A1"])

        nav_list = nav_sector.get("nav_sectors", []) or []
        summary = nav_sector.get("summary", {}) or {}
        ws["A3"] = (
            f"扫描 ETF {summary.get('etf_scanned', 0)} 只 → 净值便宜板块 "
            f"{summary.get('sector_count', 0)} 个（热门+折价双重信号 "
            f"{summary.get('cross_count', 0)} 个）"
        )
        self._set_font(ws["A3"], size_pt=10, color_hex="808080")

        self._add_header_row(ws, 5, [
            "排名", "板块", "净值便宜分", "信号", "ETF数",
            "平均折价%", "最深折价%", "成交量(手)", "最优ETF", "逻辑",
        ])
        for i, n in enumerate(nav_list, 6):
            self._add_data_row(ws, i, [
                i - 5,
                n.get("sector", ""),
                n.get("nav_score", 0),
                n.get("signal", ""),
                n.get("etf_count", 0),
                n.get("avg_discount", 0),
                n.get("max_discount", 0),
                n.get("total_volume", 0),
                n.get("best_etf_name", ""),
                str(n.get("reason", ""))[:120],
            ], zebra=(i % 2 == 0))
            self._set_fill(ws.cell(row=i, column=3), score_color(n.get("nav_score", 0)))

        widths = {"A": 8, "B": 14, "C": 12, "D": 20, "E": 8,
                  "F": 12, "G": 12, "H": 14, "I": 18, "J": 60}
        for col, w in widths.items():
            ws.column_dimensions[col].width = w

    # ============================================================
    # Sheet 6.6：组合摘要（v2.2 新增）
    # ============================================================

    def _build_portfolio_sheet(self, portfolio: dict):
        """组合聚合摘要：行业集中度/加权偏离度/风险/健康度/警示。"""
        ws = self.wb.create_sheet("⑮组合摘要")

        ws.merge_cells("A1:J1")
        ws["A1"] = "组合聚合分析（命中股票组合视角）"
        self._set_font(ws["A1"], bold=True, size_pt=14, color_hex=COLORS_RGB["title"])
        self._set_alignment(ws["A1"])

        # 关键指标卡
        rows = [
            ("命中总数", portfolio.get("total_hits", 0)),
            ("去重标的数", portfolio.get("unique_codes", 0)),
            ("覆盖行业数", portfolio.get("unique_industries", 0)),
            ("行业集中度 HHI", f"{portfolio.get('hhi_index', 0):.0f}（{portfolio.get('concentration_level', '')}）"),
            ("加权综合偏离度", f"{portfolio.get('weighted_composite_score', 0):.1f}"),
            ("平均综合偏离度", f"{portfolio.get('avg_composite_score', 0):.1f}"),
            ("加权风险评分", f"{portfolio.get('weighted_risk_score', 0):.1f}"),
            ("平均风险评分", f"{portfolio.get('avg_risk_score', 0):.1f}"),
            ("高风险命中", portfolio.get("high_risk_count", 0)),
            ("聪明钱均值", f"{portfolio.get('smart_money_avg', 0):.1f}（强 {portfolio.get('smart_money_strong_count', 0)} 只）"),
            ("资金面存疑", portfolio.get("outflow_suspect_count", 0)),
            ("组合健康度", f"{portfolio.get('health_level', '')}（{portfolio.get('health_score', 0):.1f}）"),
        ]
        for i, (k, v) in enumerate(rows, 3):
            ws[f"A{i}"] = k
            ws[f"B{i}"] = v
            self._set_font(ws[f"A{i}"], bold=True, size_pt=11)
            self._set_font(ws[f"B{i}"], size_pt=11)
            self._set_alignment(ws[f"A{i}"], horizontal="left")
            self._set_alignment(ws[f"B{i}"])
            if k == "组合健康度":
                lvl = portfolio.get("health_level", "")
                color = COLORS_HEX["score_high"] if lvl == "优" else \
                    COLORS_HEX["score_mid"] if lvl == "良" else \
                    COLORS_HEX["score_low"] if lvl == "差" else COLORS_HEX["score_mid"]
                self._set_fill(ws[f"B{i}"], color)

        # 行业分布表
        start_row = 3 + len(rows) + 2
        ws[f"A{start_row}"] = "行业分布"
        self._set_font(ws[f"A{start_row}"], bold=True, size_pt=12)
        self._add_header_row(ws, start_row + 1, ["行业", "命中数", "占比"])
        ind_dist = portfolio.get("industry_distribution", {}) or {}
        total = sum(ind_dist.values()) or 1
        sorted_ind = sorted(ind_dist.items(), key=lambda x: -x[1])
        for i, (ind, cnt) in enumerate(sorted_ind, start_row + 2):
            self._add_data_row(ws, i, [ind, cnt, f"{cnt / total * 100:.1f}%"],
                               zebra=(i % 2 == 0))

        # 警示
        alerts = portfolio.get("alerts", []) or []
        if alerts:
            alert_row = start_row + 2 + len(sorted_ind) + 2
            ws[f"A{alert_row}"] = "⚠ 组合警示"
            self._set_font(ws[f"A{alert_row}"], bold=True, size_pt=12, color_hex="C00000")
            for i, a in enumerate(alerts, alert_row + 1):
                ws[f"A{i}"] = a
                self._set_font(ws[f"A{i}"], size_pt=10, color_hex="C00000")
                self._set_alignment(ws[f"A{i}"], horizontal="left", wrap_text=True)

        ws.column_dimensions["A"].width = 26
        ws.column_dimensions["B"].width = 40

    # ============================================================
    # Sheet 6.7：数据质量（v2.2 新增）
    # ============================================================

    def _build_quality_sheet(self, quality: dict):
        """数据质量汇总：完整性/时效性/一致性等级。"""
        ws = self.wb.create_sheet("⑯数据质量")

        ws.merge_cells("A1:J1")
        ws["A1"] = "数据质量评估（完整性 / 时效性 / 一致性）"
        self._set_font(ws["A1"], bold=True, size_pt=14, color_hex=COLORS_RGB["title"])
        self._set_alignment(ws["A1"])

        by_grade = quality.get("by_grade", {}) or {}
        ws["A3"] = f"平均质量分: {quality.get('avg_score', 0):.1f}"
        ws["A4"] = (f"等级分布: A {by_grade.get('A', 0)} / B {by_grade.get('B', 0)} / "
                    f"C {by_grade.get('C', 0)} / D {by_grade.get('D', 0)}")
        self._set_font(ws["A3"], bold=True, size_pt=12)
        self._set_font(ws["A4"], size_pt=11)

        # 明细表
        self._add_header_row(ws, 6, [
            "代码", "名称", "等级", "综合分", "完整性",
            "财务字段", "时效性", "一致性", "警告",
        ])
        signals = quality.get("signals", []) or []
        for i, s in enumerate(signals, 7):
            self._add_data_row(ws, i, [
                s.get("code", ""), s.get("name", ""),
                s.get("grade", ""),
                s.get("overall_score", 0),
                s.get("completeness_score", 0),
                f"{s.get('fin_fields_present', 0)}/{s.get('fin_fields_total', 8)}",
                s.get("freshness_score", 0),
                s.get("consistency_score", 0),
                "；".join(s.get("warnings", [])) or "-",
            ], zebra=(i % 2 == 0))
            grade = s.get("grade", "A")
            color = COLORS_HEX["score_high"] if grade == "A" else \
                COLORS_HEX["score_mid"] if grade == "B" else \
                COLORS_HEX["score_low"]
            self._set_fill(ws.cell(row=i, column=3), color)

        widths = {"A": 10, "B": 14, "C": 8, "D": 10, "E": 10,
                  "F": 12, "G": 10, "H": 10, "I": 60}
        for col, w in widths.items():
            ws.column_dimensions[col].width = w

    # ============================================================
    # Sheet 7-N：图表 sheet（v2.0 新增）
    # ============================================================

    def _build_charts_sheets(self, results, analyses, hot_sector: dict | None = None):
        """生成图表 sheet（嵌入 PNG 避免 openpyxl 原生 chart 渲染问题）。"""
        # 7.1 估值偏离柱状图
        try:
            png = chart_valuation_bar(results, self.charts_dir,
                                      filename="valuation_bar", top_n=15)
            self._add_chart_sheet("⑨估值偏离柱状图", png, "综合估值偏离度 TOP 15 股票")
        except Exception as e:
            log.warning("估值柱状图生成失败: %s", e)

        # 7.2 策略分布饼图
        try:
            from collections import Counter
            strat_cnt = Counter()
            for r in results:
                sid = r.get("strategy_id")
                if isinstance(sid, int):
                    strat_cnt[f"策略{sid}"] += 1
            png = chart_strategy_pie(dict(strat_cnt), self.charts_dir,
                                    filename="strategy_pie")
            self._add_chart_sheet("⑩策略分布", png, "策略命中数占比")
        except Exception as e:
            log.warning("策略饼图生成失败: %s", e)

        # 7.3 PE 分布直方图
        try:
            pe_values = []
            for r in results:
                detail = r.get("detail", {}) or {}
                pe = detail.get("pe_ttm", 0)
                if isinstance(pe, (int, float)) and pe > 0:
                    pe_values.append(pe)
            png = chart_pe_distribution(pe_values, self.charts_dir,
                                        filename="pe_distribution",
                                        title="命中股票 PE 分布")
            self._add_chart_sheet("⑪PE 分布", png, "命中股票 PE-TTM 分布")
        except Exception as e:
            log.warning("PE 分布图生成失败: %s", e)

        # 7.4 板块 Z-Score 偏离图（如果 analyses 提供）
        if analyses:
            try:
                from collections import defaultdict
                sector_z = defaultdict(list)
                for a in analyses:
                    ind = a.get("industry", "未知") or "未知"
                    dev = a.get("deviation", {}) or {}
                    pe_z = dev.get("pe_zscore", 0) or 0
                    pb_z = dev.get("pb_zscore", 0) or 0
                    if pe_z != 0 or pb_z != 0:
                        avg_z = (pe_z + pb_z) / 2 if (pe_z != 0 and pb_z != 0) else (pe_z or pb_z)
                        sector_z[ind].append(avg_z)
                if sector_z:
                    sector_stats = [
                        {"sector": k, "avg_zscore": sum(v) / len(v), "stock_count": len(v)}
                        for k, v in sector_z.items()
                    ]
                    png = chart_sector_deviation(sector_stats, self.charts_dir,
                                                 filename="sector_zscore")
                    self._add_chart_sheet("⑫板块Z-Score", png, "板块平均 Z-Score 偏离（负值=低估）")
            except Exception as e:
                log.warning("板块 Z-Score 图生成失败: %s", e)

        # 7.5 v2.1：热门板块资金净流入图
        if hot_sector and hot_sector.get("hot_sectors"):
            try:
                png = chart_hot_sector_bar(hot_sector.get("hot_sectors", []),
                                           self.charts_dir,
                                           filename="hot_sector_flow", top_n=10)
                self._add_chart_sheet("⑰热门板块资金流", png, "热门板块主力资金净流入（亿）")
            except Exception as e:
                log.warning("热门板块资金流图生成失败: %s", e)

    def _add_chart_sheet(self, sheet_name: str, png_path: str, title: str):
        """添加图表 sheet（图片嵌入）。"""
        ws = self.wb.create_sheet(sheet_name)
        ws.merge_cells("A1:H1")
        ws["A1"] = title
        self._set_font(ws["A1"], bold=True, size_pt=14, color_hex=COLORS_RGB["title"])
        self._set_alignment(ws["A1"])
        try:
            img = XLImage(png_path)
            # 缩放到合适大小
            img.width = 720
            img.height = int(img.height * 720 / img.width) if img.width else 360
            ws.add_image(img, "A3")
        except Exception as e:
            log.warning("嵌入图表 %s 失败: %s", png_path, e)
            ws["A3"] = f"图表生成失败: {e}"

        for col in "ABCDEFGH":
            ws.column_dimensions[col].width = 14

    # ============================================================
    # Sheet 末尾：免责声明
    # ============================================================

    def _build_disclaimer(self):
        ws = self.wb.create_sheet("免责声明")
        ws.merge_cells("A1:F1")
        ws["A1"] = "⚠ 免责声明"
        self._set_font(ws["A1"], bold=True, size_pt=18, color_hex="C00000")
        self._set_alignment(ws["A1"])

        text = (
            "1. 本报告由 stock-valuation-screener 自动生成，仅供研究分析使用，"
            "不构成任何投资建议。\n\n"
            "2. 估值模型为简化版（DCF/DDM/PEG/历史分位 + Z-Score），结果存在较大"
            "不确定性，不替代专业估值。\n\n"
            "3. 所有命中均为「机会提示」，综合偏离度 70 分不代表一定会上涨。\n\n"
            "4. 用户须自行判断并承担投资风险。"
        )
        ws.merge_cells("A3:F20")
        ws["A3"] = text
        self._set_font(ws["A3"], size_pt=11)
        self._set_alignment(ws["A3"], horizontal="left", vertical="top", wrap_text=True)
        ws.row_dimensions[3].height = 400
        for col in "ABCDEF":
            ws.column_dimensions[col].width = 18
