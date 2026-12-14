#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Word 报告生成器（word_reporter.py）。

v2.0 新增：基于 python-docx 生成 Word 研究报告。

输出结构（标准研究报告格式）：
1. 封面（标题/日期/扫描范围）
2. 目录（自动生成）
3. 执行摘要（关键指标 + 策略分布）
4. 估值方法说明（DCF/DDM/PEG/Z-Score 简介）
5. 命中股票详情（按策略分组）
6. 估值分析（综合偏离度 + 风险）
7. 板块分析（板块 Z-Score + 行业分布）
8. 风险提示 + 免责声明

设计要点：
- 字体兼容：自动设置东亚字体（Microsoft YaHei）+ 西文字体（Arial）
- 图表嵌入：PNG（兼容性最好，避免 Word 渲染问题）
- 长文本保护：单段落不超过 300 字，超长自动拆分
- 表格自适应：列宽按内容计算
- 页面边距：标准 2.54cm（A4 打印友好）
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from reports_base import BASE_DIR, COLORS_HEX, EXPORTS_DIR, confidence_color, ensure_dir, score_color, split_text_into_paragraphs, summarize_results, truncate_text, get_data_dir
from reports_chart_builder import chart_pe_distribution, chart_strategy_pie, chart_sector_deviation, chart_valuation_bar

log = logging.getLogger(__name__)

# 字体名称（Word 文档字体）
CN_FONT = "Microsoft YaHei"   # 中文字体
EN_FONT = "Arial"             # 西文字体


class WordReporter:
    """v2.0 Word 报告生成器。

    用法：
        reporter = WordReporter()
        path = reporter.build(
            results=scan_results,
            analyses=analyses,
            output_path="outputs/2026-08-11.docx",
        )
    """

    def __init__(self):
        try:
            from docx import Document
            from docx.shared import Pt, Cm, RGBColor, Inches
            from docx.enum.text import WD_ALIGN_PARAGRAPH
            from docx.enum.table import WD_TABLE_ALIGNMENT
            from docx.oxml.ns import qn
            self.Document = Document
            self.Pt = Pt
            self.Cm = Cm
            self.RGBColor = RGBColor
            self.WD_ALIGN_PARAGRAPH = WD_ALIGN_PARAGRAPH
            self.WD_TABLE_ALIGNMENT = WD_TABLE_ALIGNMENT
            self.qn = qn
            self.Inches = Inches
            self._available = True
        except ImportError:
            log.warning("python-docx 未安装，WordReporter 不可用。"
                        "安装方法: pip install python-docx")
            self._available = False
        self.charts_dir = get_data_dir()
        self.doc = None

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
        """生成 Word 报告。"""
        if not self._available:
            raise RuntimeError(
                "python-docx 未安装，无法生成 Word 报告。"
                "请运行: pip install python-docx"
            )

        self.doc = self.Document()

        # 设置页面边距（A4 标准）
        for section in self.doc.sections:
            section.top_margin = self.Cm(2.54)
            section.bottom_margin = self.Cm(2.54)
            section.left_margin = self.Cm(2.54)
            section.right_margin = self.Cm(2.54)

        # 设置默认字体（关键：解决中文字体报错）
        style = self.doc.styles["Normal"]
        self._set_run_font(style.font, size_pt=11)

        if output_path is None:
            ensure_dir(EXPORTS_DIR)
            output_path = EXPORTS_DIR / f"valuation_screen_{datetime.now():%Y-%m-%d}.docx"
        output_path = Path(output_path)
        ensure_dir(output_path.parent)

        # 1. 封面
        self._build_cover(results, analyses, confidence, title, universe_size)

        # 2. 执行摘要
        self._build_summary(results, analyses, confidence, universe_size)

        # 3. 估值方法说明
        self._build_methods_intro()

        # 4. 命中股票详情（按策略分组）
        self._build_strategy_sections(results)

        # 5. 估值分析
        if analyses:
            self._build_analysis_section(analyses)

        # 6. 板块分析
        if analyses:
            self._build_sector_section(analyses)

        # 6.5 v2.1：热门板块分析
        if hot_sector:
            try:
                self._build_hot_sector_section(hot_sector)
            except Exception as e:
                log.warning("热门板块 section 生成失败: %s", e)

        # 6.55 v2.3：净值便宜板块分析
        if nav_sector:
            try:
                self._build_nav_sector_section(nav_sector)
            except Exception as e:
                log.warning("净值便宜板块 section 生成失败: %s", e)

        # 6.6 v2.2：组合聚合分析
        if portfolio:
            try:
                self._build_portfolio_section(portfolio)
            except Exception as e:
                log.warning("组合分析 section 生成失败: %s", e)

        # 6.7 v2.2：数据质量
        if quality:
            try:
                self._build_quality_section(quality)
            except Exception as e:
                log.warning("数据质量 section 生成失败: %s", e)

        # 7. 图表（嵌入 PNG）
        if include_charts and results:
            try:
                self._build_charts_section(results, analyses)
            except Exception as e:
                log.warning("图表 section 生成失败: %s", e)

        # 8. 风险提示 + 免责声明
        self._build_disclaimer()

        self.doc.save(str(output_path))
        log.info("Word 报告已生成: %s", output_path)
        return str(output_path)

    # ============================================================
    # 字体工具（关键：解决中文字体报错）
    # ============================================================

    def _set_run_font(self, font, size_pt=11, bold=False, color_hex=None):
        """设置 run 字体（关键：name + 东亚字体同时设置）。"""
        try:
            font.name = EN_FONT  # 西文字体
            font.size = self.Pt(size_pt)
            font.bold = bold
            if color_hex:
                # 移除 # 前缀，转 int
                hex_clean = color_hex.lstrip("#")
                if len(hex_clean) == 6:
                    r = int(hex_clean[0:2], 16)
                    g = int(hex_clean[2:4], 16)
                    b = int(hex_clean[4:6], 16)
                    font.color.rgb = self.RGBColor(r, g, b)
            # 关键：东亚字体（中文）必须设置 rPr/rFonts
            rpr = font.element.get_or_add_rPr()
            rfonts = rpr.find(self.qn("w:rFonts"))
            if rfonts is None:
                from docx.oxml.ns import OxmlElement
                rfonts = OxmlElement("w:rFonts")
                rpr.append(rfonts)
            rfonts.set(self.qn("w:eastAsia"), CN_FONT)
            rfonts.set(self.qn("w:ascii"), EN_FONT)
            rfonts.set(self.qn("w:hAnsi"), EN_FONT)
        except Exception as e:
            log.debug("设置字体异常: %s", e)

    def _add_paragraph(self, text, size_pt=11, bold=False, color_hex=None,
                       alignment=None, space_after=6):
        """添加段落（自动处理字体 + 长文本拆分）。"""
        try:
            # 长文本保护：超过 300 字拆段
            paragraphs = split_text_into_paragraphs(text, max_chars_per_para=300)
            for i, para_text in enumerate(paragraphs):
                p = self.doc.add_paragraph()
                if alignment is not None:
                    p.alignment = alignment
                run = p.add_run(para_text)
                self._set_run_font(run.font, size_pt=size_pt, bold=bold, color_hex=color_hex)
                if i == 0:
                    p.paragraph_format.space_after = self.Pt(space_after)
        except Exception as e:
            log.warning("添加段落失败: %s", e)

    def _add_heading(self, text, level=1):
        """添加标题。"""
        try:
            h = self.doc.add_heading(text, level=level)
            for run in h.runs:
                self._set_run_font(run.font, size_pt=16 if level == 1 else 13,
                                   bold=True, color_hex=COLORS_HEX["title"])
            h.paragraph_format.space_after = self.Pt(8)
        except Exception as e:
            log.warning("添加标题失败: %s", e)

    def _add_table(self, headers: list[str], rows: list[list],
                   col_widths: list[float] | None = None) -> object:
        """添加表格（自动处理表头样式 + 列宽）。"""
        try:
            table = self.doc.add_table(rows=1 + len(rows), cols=len(headers))
            table.style = "Light Grid Accent 1"
            table.alignment = self.WD_TABLE_ALIGNMENT.CENTER

            # 表头
            hdr_cells = table.rows[0].cells
            for i, h in enumerate(headers):
                hdr_cells[i].text = ""
                run = hdr_cells[i].paragraphs[0].add_run(str(h))
                self._set_run_font(run.font, size_pt=10, bold=True, color_hex="FFFFFF")
                # 表头底色
                try:
                    from docx.oxml.ns import OxmlElement
                    from docx.oxml import parse_xml
                    shading = parse_xml(
                        f'<w:shd {self._xmlns()} w:fill="{COLORS_HEX["header_bg"]}"/>'
                    )
                    hdr_cells[i]._tc.get_or_add_tcPr().append(shading)
                except Exception:
                    pass

            # 数据行
            for row_idx, row_data in enumerate(rows):
                cells = table.rows[row_idx + 1].cells
                for col_idx, val in enumerate(row_data):
                    cells[col_idx].text = ""
                    run = cells[col_idx].paragraphs[0].add_run(str(val) if val is not None else "")
                    self._set_run_font(run.font, size_pt=10)

            # 列宽
            if col_widths:
                for i, w in enumerate(col_widths):
                    for row in table.rows:
                        if i < len(row.cells):
                            row.cells[i].width = self.Cm(w)

            return table
        except Exception as e:
            log.warning("添加表格失败: %s", e)
            return None

    def _xmlns(self) -> str:
        """获取 docx XML 命名空间。"""
        return 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    # ============================================================
    # Section 1：封面
    # ============================================================

    def _build_cover(self, results, analyses, confidence, title, universe_size):
        # 顶部留白
        for _ in range(4):
            self.doc.add_paragraph()

        # 主标题
        p = self.doc.add_paragraph()
        p.alignment = self.WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(title)
        self._set_run_font(run.font, size_pt=28, bold=True, color_hex=COLORS_HEX["title"])

        # 副标题
        p = self.doc.add_paragraph()
        p.alignment = self.WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run("每日收盘后自动扫描 · 多维度估值偏离捕捉")
        self._set_run_font(run.font, size_pt=14, color_hex=COLORS_HEX["subtitle"])

        # 留白
        for _ in range(3):
            self.doc.add_paragraph()

        # 数据概览
        summary = summarize_results(results, analyses)
        info_lines = [
            f"报告日期：{datetime.now():%Y-%m-%d %H:%M}",
            f"全市场股票：{universe_size} 只",
            f"命中股票：{len({r['code'] for r in results})} 只",
            f"命中比率：{len({r['code'] for r in results}) / max(universe_size, 1) * 100:.1f}%",
            f"最高偏离度：{summary['top_score']:.1f} 分",
            f"覆盖行业：{summary['industries_count']} 个",
        ]
        for line in info_lines:
            p = self.doc.add_paragraph()
            p.alignment = self.WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run(line)
            self._set_run_font(run.font, size_pt=12)

        # 留白
        for _ in range(6):
            self.doc.add_paragraph()

        # 免责声明
        p = self.doc.add_paragraph()
        p.alignment = self.WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run("⚠ 本报告仅供研究分析，不构成任何投资建议")
        self._set_run_font(run.font, size_pt=11, color_hex="C00000")

        # 分页
        self.doc.add_page_break()

    # ============================================================
    # Section 2：执行摘要
    # ============================================================

    def _build_summary(self, results, analyses, confidence, universe_size):
        self._add_heading("一、执行摘要", level=1)

        self._add_paragraph(
            f"本次扫描覆盖全市场 {universe_size} 只 A 股股票，"
            f"通过 6 类筛选策略（绝对低估/相对低估/历史分位/舆情事件/ETF折溢价/高股息红利）"
            f"识别出 {len(results)} 条估值偏离机会，"
            f"覆盖 {len({r.get('industry') for r in results})} 个行业。"
        )

        # 关键指标
        self._add_heading("1.1 关键指标", level=2)
        summary = summarize_results(results, analyses)
        metrics = [
            ("扫描时间", datetime.now().strftime("%Y-%m-%d %H:%M")),
            ("全市场股票数", universe_size),
            ("命中股票数（去重）", len({r["code"] for r in results})),
            ("最高综合偏离度", f"{summary['top_score']:.1f} 分"),
            ("平均综合偏离度", f"{summary['avg_score']:.1f} 分"),
            ("覆盖行业数", summary["industries_count"]),
            ("高确定性机会（≥70分）", summary["high_confidence"]),
        ]
        self._add_table(
            ["指标", "数值"],
            [[k, str(v)] for k, v in metrics],
            col_widths=[6, 10],
        )

        # 策略分布
        self._add_heading("1.2 策略命中分布", level=2)
        strat_rows = []
        strategy_names = {
            1: "绝对低估", 2: "相对低估", 3: "历史分位",
            4: "舆情机会", 5: "ETF折溢价", 6: "高股息红利",
        }
        for sname, cnt in sorted(summary["by_strategy"].items(), key=lambda x: -x[1]):
            sid = int(sname.replace("策略", ""))
            candidates = [r for r in results if r.get("strategy_id") == sid]
            top = max(candidates, key=lambda x: x.get("score", 0), default={})
            strat_rows.append([
                f"{sname} {strategy_names.get(sid, '')}",
                cnt,
                f"{cnt / max(sum(summary['by_strategy'].values()), 1) * 100:.1f}%",
                top.get("name", "-") if top else "-",
                f"{max((r.get('score', 0) for r in candidates), default=0):.0f} 分",
            ])
        if strat_rows:
            self._add_table(
                ["策略", "命中数", "占比", "代表标的", "最高分"],
                strat_rows,
                col_widths=[4, 2, 2, 4, 2],
            )

        self.doc.add_page_break()

    # ============================================================
    # Section 3：估值方法说明
    # ============================================================

    def _build_methods_intro(self):
        self._add_heading("二、估值方法说明", level=1)

        self._add_heading("2.1 简化 DCF（历史 PE 中位数法）", level=2)
        self._add_paragraph(
            "原理：基于「价值回归」假设，认为公司估值会向历史 PE 中位数回归。"
            "内在市值 = 当前市值 × (历史 PE 中位数 / 当前 PE)。"
            "限制：未预测未来现金流、不折现，仅作辅助参考。"
        )

        self._add_heading("2.2 两阶段 Gordon DDM", level=2)
        self._add_paragraph(
            "原理：股利折现模型，第一阶段高增长 N 年，第二阶段永续增长。"
            "适用于连续分红 + 高股息率的稳定公司（银行/公用事业/资源）。"
        )

        self._add_heading("2.3 PEG（市盈率/增长率）", level=2)
        self._add_paragraph(
            "PEG = PE / 净利润增速（%）。PEG < 1 通常认为低估；PEG > 2 高估。"
            "适用于成长股估值，但对负增长公司无效。"
        )

        self._add_heading("2.4 板块/历史百分位 + Z-Score", level=2)
        self._add_paragraph(
            "百分位：当前估值在板块/历史中的排名（越小越低估）。"
            "Z-Score：当前值相对历史均值的标准差倍数（Z < -1.5 视为显著低估）。"
            "两者互补：百分位看排名，Z-Score 看偏离幅度。"
        )

        self._add_heading("2.5 EV/EBITDA（企业价值倍数）", level=2)
        self._add_paragraph(
            "EV/EBITDA = 企业价值 / 息税折旧摊销前利润。"
            "不依赖资本结构，更适合跨公司/跨行业比较。"
        )

        self.doc.add_page_break()

    # ============================================================
    # Section 4：各策略详情
    # ============================================================

    def _build_strategy_sections(self, results):
        self._add_heading("三、命中股票详情", level=1)

        by_strategy: dict[int, list[dict]] = {1: [], 2: [], 3: [],
                                                4: [], 5: [], 6: []}
        for r in results:
            sid = r.get("strategy_id")
            if isinstance(sid, int) and sid in by_strategy:
                by_strategy[sid].append(r)

        sheet_names = {
            1: "3.1 绝对低估", 2: "3.2 相对低估", 3: "3.3 历史分位",
            4: "3.4 舆情机会", 5: "3.5 ETF 折溢价", 6: "3.6 高股息红利",
        }
        desc = {
            1: "DCF/DDM/PEG 综合判断公司内在价值高于当前市值。",
            2: "同板块内 PE/PB 显著低于行业中位数但业务良好。",
            3: "当前 PE/PB/市值跌破近 5 年最低 10% 分位。",
            4: "治理负面公告 + 业务面正常 + 短期超跌。",
            5: "ETF 二级市场相对 IOPV 偏离，跨境 QDII 套利机会。",
            6: "高股息 + 良好 ROE + 合理 PB + 稳定分红。",
        }

        for sid in (1, 2, 3, 4, 5, 6):
            items = by_strategy[sid]
            if not items:
                continue
            self._add_heading(sheet_names[sid], level=2)
            self._add_paragraph(desc[sid])

            sorted_items = sorted(items, key=lambda x: x.get("score", 0) or 0, reverse=True)
            rows = []
            for r in sorted_items[:30]:  # 每策略最多 30 行
                detail = r.get("detail", {}) or {}
                if sid == 5:
                    price = detail.get("price", 0)
                    iopv = detail.get("iopv", 0)
                    discount = detail.get("discount_rate", 0)
                    rows.append([
                        r.get("code", ""),
                        r.get("name", ""),
                        r.get("industry", "-"),
                        r.get("score", 0),
                        f"{price:.3f}",
                        f"{discount:.2f}%",
                        truncate_text(r.get("reason", ""), 60),
                    ])
                else:
                    pe = detail.get("pe_ttm", 0)
                    pb = detail.get("pb", 0)
                    roe = detail.get("roe", 0)
                    pe_str = f"{pe:.1f}" if isinstance(pe, (int, float)) and pe > 0 else "-"
                    pb_str = f"{pb:.2f}" if isinstance(pb, (int, float)) and pb > 0 else "-"
                    roe_str = (f"{roe:.1f}%" if isinstance(roe, (int, float)) and roe > 0
                               else "N/A")
                    rows.append([
                        r.get("code", ""),
                        r.get("name", ""),
                        r.get("industry", "-"),
                        r.get("score", 0),
                        pe_str,
                        pb_str,
                        roe_str,
                        truncate_text(r.get("reason", ""), 60),
                    ])
            if sid == 5:
                self._add_table(
                    ["代码", "名称", "行业", "评分", "价格", "折价率", "触发理由"],
                    rows,
                    col_widths=[1.6, 2.0, 2.0, 1.2, 1.6, 1.6, 5.0],
                )
            else:
                self._add_table(
                    ["代码", "名称", "行业", "评分", "PE", "PB", "ROE", "触发理由"],
                    rows,
                    col_widths=[1.6, 2.0, 2.0, 1.2, 1.4, 1.4, 1.4, 5.0],
                )

            self.doc.add_paragraph()

    # ============================================================
    # Section 5：估值分析
    # ============================================================

    def _build_analysis_section(self, analyses):
        self._add_heading("四、综合估值分析", level=1)
        self._add_paragraph(
            "综合估值偏离度评分（0-100）综合 10 维度信号："
            "DCF/PEG/相对 PE/相对 PB/历史 PE/历史 PB/历史市值/PE Z-Score/"
            "PB Z-Score/EV-EBITDA 偏离。风险评分包含估值/财务/流动性/治理 4 维度。"
        )

        sorted_a = sorted(
            analyses,
            key=lambda a: a.get("deviation", {}).get("composite_score", 0),
            reverse=True,
        )[:50]  # 最多 50 行

        rows = []
        for a in sorted_a:
            dev = a.get("deviation", {})
            risk = a.get("risk", {})
            rows.append([
                a.get("code", ""),
                a.get("name", "")[:8],
                a.get("industry", "-")[:8],
                f"{dev.get('composite_score', 0):.1f}",
                risk.get("risk_level", "low"),
                f"{dev.get('pe_zscore', 0):.1f}σ",
                f"{dev.get('pb_zscore', 0):.1f}σ",
                truncate_text(
                    " | ".join(dev.get("trigger_chain", [])),
                    80,
                ),
            ])
        self._add_table(
            ["代码", "名称", "行业", "偏离度", "风险", "PE-Z", "PB-Z", "触发逻辑链"],
            rows,
            col_widths=[1.6, 2.0, 2.0, 1.4, 1.4, 1.4, 1.4, 6.0],
        )

        self.doc.add_page_break()

    # ============================================================
    # Section 6：板块分析
    # ============================================================

    def _build_sector_section(self, analyses):
        self._add_heading("五、板块估值分析", level=1)
        self._add_paragraph(
            "通过计算每个行业内股票的平均 Z-Score（综合 PE-Z + PB-Z），"
            "判断哪个板块整体被低估（负值）或高估（正值）。"
            "Z < -1 表示板块显著低估；Z > 1 表示显著高估。"
        )

        # 板块汇总表
        from collections import defaultdict
        sector_z: dict[str, list[float]] = defaultdict(list)
        sector_cnt: dict[str, int] = defaultdict(int)
        for a in analyses:
            ind = a.get("industry", "未知") or "未知"
            dev = a.get("deviation", {}) or {}
            pe_z = dev.get("pe_zscore", 0) or 0
            pb_z = dev.get("pb_zscore", 0) or 0
            avg_z = (pe_z + pb_z) / 2 if (pe_z != 0 and pb_z != 0) else (pe_z or pb_z)
            if avg_z != 0:
                sector_z[ind].append(avg_z)
            sector_cnt[ind] += 1

        if sector_z:
            rows = []
            for ind, z_list in sorted(sector_z.items(),
                                       key=lambda x: sum(x[1]) / len(x[1])):
                avg_z = sum(z_list) / len(z_list)
                rows.append([
                    ind,
                    f"{avg_z:.2f}σ",
                    len(z_list),
                    "显著低估" if avg_z < -1 else "低估" if avg_z < -0.5 else
                    "高估" if avg_z > 1 else "显著高估" if avg_z > 0.5 else "中性",
                ])
            self._add_table(
                ["行业", "平均Z-Score", "股票数", "判断"],
                rows[:20],
                col_widths=[3.0, 2.5, 2.0, 3.0],
            )

    # ============================================================
    # Section 6.5：热门板块（v2.1 新增）
    # ============================================================

    def _build_hot_sector_section(self, hot_sector: dict):
        self._add_heading("五·五、热门板块分析", level=1)
        self._add_paragraph(
            "基于行业主力资金流向（50%）+ 板块涨幅（25%）+ 换手率（25%）"
            "计算 0-100 热度分，识别当日资金最关注的板块，并给出龙头股与"
            "「热门板块 × 低估个股」交叉命中（估值修复候选）。"
        )

        # 1) 热度榜
        hot_list = hot_sector.get("hot_sectors", []) or []
        if hot_list:
            self._add_heading("5.5.1 热门板块热度榜", level=2)
            rows = []
            for h in hot_list:
                rows.append([
                    h.get("sector", ""),
                    f"{h.get('heat_score', 0):.1f}",
                    h.get("heat_level", ""),
                    h.get("signal", ""),
                    f"{(h.get('main_net_inflow', 0) or 0) / 1e8:+.1f} 亿",
                    f"{h.get('pct_change', 0):+.1f}%",
                    f"{h.get('turnover_rate', 0):.1f}%",
                    h.get("leader_stock", "-"),
                ])
            self._add_table(
                ["板块", "热度分", "等级", "信号", "主力净流入", "涨幅", "换手率", "领涨股"],
                rows,
                col_widths=[2.0, 1.5, 1.3, 1.8, 1.8, 1.4, 1.4, 2.0],
            )
            self.doc.add_paragraph()

        # 2) 龙头股
        leaders = hot_sector.get("leaders", {}) or {}
        if leaders:
            self._add_heading("5.5.2 热门板块龙头股", level=2)
            rows = []
            for sector, stocks in leaders.items():
                for s in stocks:
                    rows.append([
                        sector,
                        s.get("name", ""),
                        f"{s.get('pct_change', 0):+.1f}%",
                        f"{s.get('pe_ttm', 0):.1f}",
                        f"{s.get('total_mcap', 0):.0f} 亿",
                        "★" if s.get("is_official_leader") else "-",
                    ])
            self._add_table(
                ["板块", "龙头股", "涨幅", "PE", "市值", "官方领涨"],
                rows,
                col_widths=[2.5, 2.5, 1.6, 1.5, 2.0, 1.6],
            )
            self.doc.add_paragraph()

        # 3) 热门×低估交叉命中
        cross = hot_sector.get("cross_hits", []) or []
        if cross:
            self._add_heading("5.5.3 热门板块 × 低估个股（估值修复候选）", level=2)
            rows = []
            for c in cross[:20]:
                rows.append([
                    c.get("code", ""),
                    c.get("name", ""),
                    c.get("industry", "-"),
                    f"{c.get('score', 0):.1f}",
                    f"{c.get('heat_score', 0):.1f}",
                    c.get("strategy_name", ""),
                    truncate_text(c.get("reason", ""), 50),
                ])
            self._add_table(
                ["代码", "名称", "板块", "偏离分", "热度分", "触发类型", "触发理由"],
                rows,
                col_widths=[1.6, 2.0, 2.0, 1.4, 1.4, 2.4, 5.0],
            )
            self.doc.add_paragraph()
        else:
            self._add_paragraph(
                "本次扫描未发现「热门板块 × 低估个股」交叉命中标的。"
            )

        # 4) v2.3：热门板块估值便宜股
        bargains = hot_sector.get("bargains", []) or []
        if bargains:
            self._add_heading("5.5.4 热门板块估值便宜股（补涨候选）", level=2)
            self._add_paragraph(
                "对热门板块全体成分股做估值便宜度评分（PE/PB 相对板块中位数折价 + "
                "市值加分 − 追高惩罚），找出「热门但估值仍便宜」的标的。"
            )
            rows = []
            for b in bargains[:20]:
                rows.append([
                    b.get("sector", ""),
                    b.get("code", ""),
                    b.get("name", ""),
                    f"{b.get('cheap_score', 0):.0f}",
                    f"{b.get('pe_ttm', 0):.1f}（{b.get('pe_dev_pct', 0):+.0f}%）",
                    f"{b.get('pb', 0):.2f}（{b.get('pb_dev_pct', 0):+.0f}%）",
                    f"{b.get('total_mcap_yi', 0):.0f} 亿",
                ])
            self._add_table(
                ["板块", "代码", "名称", "便宜分", "PE(偏中位)", "PB(偏中位)", "市值"],
                rows,
                col_widths=[2.0, 1.6, 2.0, 1.4, 2.4, 2.4, 1.8],
            )
            self.doc.add_paragraph()

        self.doc.add_page_break()

    def _build_nav_sector_section(self, nav_sector: dict):
        """v2.3：净值便宜板块分析章节。"""
        self._add_heading("五·六、净值便宜板块分析", level=1)
        self._add_paragraph(
            "把行业/板块 ETF 按板块归组，聚合各板块 ETF 相对基金净值（IOPV）的"
            "折溢价。当一个板块的 ETF 整体折价交易时，相当于可以「打折买入整个板块」，"
            "属于板块级的净值便宜机会（与单只 ETF 套利互补）。"
        )

        summary = nav_sector.get("summary", {}) or {}
        self._add_paragraph(
            f"本次扫描 ETF {summary.get('etf_scanned', 0)} 只，识别净值便宜板块 "
            f"{summary.get('sector_count', 0)} 个，其中热门+净值折价双重信号 "
            f"{summary.get('cross_count', 0)} 个。",
            bold=True,
        )

        nav_list = nav_sector.get("nav_sectors", []) or []
        if nav_list:
            rows = []
            for n in nav_list:
                rows.append([
                    n.get("sector", ""),
                    f"{n.get('nav_score', 0):.0f}",
                    n.get("signal", ""),
                    str(n.get("etf_count", 0)),
                    f"{n.get('avg_discount', 0):+.2f}%",
                    f"{n.get('max_discount', 0):+.2f}%",
                    truncate_text(n.get("best_etf_name", ""), 14),
                ])
            self._add_table(
                ["板块", "便宜分", "信号", "ETF数", "平均折价", "最深折价", "最优ETF"],
                rows,
                col_widths=[2.2, 1.4, 3.0, 1.2, 1.8, 1.8, 2.4],
            )
            self.doc.add_paragraph()
            for n in nav_list[:3]:
                self._add_paragraph(f"• {n.get('sector', '')}：{n.get('reason', '')}")
        else:
            self._add_paragraph("本次扫描未发现净值便宜板块。")

        self.doc.add_page_break()

    # ============================================================
    # Section 6.6：组合聚合分析（v2.2 新增）
    # ============================================================

    def _build_portfolio_section(self, portfolio: dict):
        """组合聚合分析章节：行业集中度/加权偏离度/风险/健康度。"""
        self._add_heading("五·七、组合聚合分析", level=1)
        self._add_paragraph(
            "把本次命中的股票视为一个观察组合，从行业集中度（HHI）、"
            "加权综合偏离度、加权风险、资金面等维度评估组合健康度。"
            "HHI < 1500 分散 / 1500-2500 中度集中 / > 2500 高度集中。"
        )

        # 1) 关键指标
        self._add_heading("5.7.1 组合关键指标", level=2)
        rows = [
            ["命中总数", str(portfolio.get("total_hits", 0))],
            ["去重标的数", str(portfolio.get("unique_codes", 0))],
            ["覆盖行业数", str(portfolio.get("unique_industries", 0))],
            ["行业集中度 HHI", f"{portfolio.get('hhi_index', 0):.0f}（{portfolio.get('concentration_level', '')}）"],
            ["加权综合偏离度", f"{portfolio.get('weighted_composite_score', 0):.1f}"],
            ["平均综合偏离度", f"{portfolio.get('avg_composite_score', 0):.1f}"],
            ["加权风险评分", f"{portfolio.get('weighted_risk_score', 0):.1f}"],
            ["平均风险评分", f"{portfolio.get('avg_risk_score', 0):.1f}"],
            ["高风险命中", str(portfolio.get("high_risk_count", 0))],
            ["聪明钱均值", f"{portfolio.get('smart_money_avg', 0):.1f}（强 {portfolio.get('smart_money_strong_count', 0)} 只）"],
            ["资金面存疑", str(portfolio.get("outflow_suspect_count", 0))],
            ["组合健康度", f"{portfolio.get('health_level', '')}（{portfolio.get('health_score', 0):.1f}）"],
        ]
        self._add_table(["指标", "数值"], rows, col_widths=[4.0, 6.0])
        self.doc.add_paragraph()

        # 2) 行业分布
        ind_dist = portfolio.get("industry_distribution", {}) or {}
        if ind_dist:
            self._add_heading("5.7.2 行业分布", level=2)
            total = sum(ind_dist.values()) or 1
            sorted_ind = sorted(ind_dist.items(), key=lambda x: -x[1])
            rows = [[ind, str(cnt), f"{cnt / total * 100:.1f}%"]
                    for ind, cnt in sorted_ind]
            self._add_table(["行业", "命中数", "占比"], rows,
                            col_widths=[4.0, 2.0, 2.0])
            self.doc.add_paragraph()

        # 3) 警示
        alerts = portfolio.get("alerts", []) or []
        if alerts:
            self._add_heading("5.7.3 组合警示", level=2)
            for a in alerts:
                self._add_paragraph(f"⚠ {a}", color_hex="C00000")

        self.doc.add_page_break()

    # ============================================================
    # Section 6.7：数据质量（v2.2 新增）
    # ============================================================

    def _build_quality_section(self, quality: dict):
        """数据质量章节：完整性/时效性/一致性等级分布。"""
        self._add_heading("五·八、数据质量", level=1)
        self._add_paragraph(
            "对命中股票的数据完整性（财务/行情字段覆盖率）、时效性（最新财报距今天数）、"
            "一致性（跨字段逻辑校验）进行综合评估，帮助判断信号的可信度。"
        )

        by_grade = quality.get("by_grade", {}) or {}
        self._add_paragraph(
            f"平均质量分: {quality.get('avg_score', 0):.1f}  |  "
            f"等级分布: A {by_grade.get('A', 0)} / B {by_grade.get('B', 0)} / "
            f"C {by_grade.get('C', 0)} / D {by_grade.get('D', 0)}"
        )

        signals = quality.get("signals", []) or []
        if signals:
            rows = []
            for s in signals[:50]:
                rows.append([
                    s.get("code", ""),
                    s.get("name", ""),
                    s.get("grade", ""),
                    f"{s.get('overall_score', 0):.1f}",
                    f"{s.get('fin_fields_present', 0)}/{s.get('fin_fields_total', 8)}",
                    f"{s.get('freshness_score', 0):.0f}",
                    "；".join(s.get("warnings", []))[:60] or "-",
                ])
            self._add_table(
                ["代码", "名称", "等级", "综合分", "财务字段", "时效分", "警告"],
                rows,
                col_widths=[1.6, 2.2, 1.2, 1.4, 1.8, 1.4, 5.0],
            )
            self.doc.add_paragraph()

        low = quality.get("low_quality_codes", []) or []
        if low:
            self._add_paragraph(
                f"⚠ 低质量数据标的（C/D 级）: {', '.join(low[:15])}",
                color_hex="C00000",
            )

        self.doc.add_page_break()

    # ============================================================
    # Section 7：图表
    # ============================================================

    def _build_charts_section(self, results, analyses):
        self._add_heading("六、图表分析", level=1)

        # 估值柱状图
        try:
            png = chart_valuation_bar(results, self.charts_dir,
                                      filename="valuation_bar", top_n=15)
            self._add_paragraph("6.1 综合估值偏离度 TOP 15", size_pt=12, bold=True)
            self.doc.add_picture(png, width=self.Inches(6.5))
            self.doc.add_paragraph()
        except Exception as e:
            log.warning("估值柱状图嵌入失败: %s", e)

        # 策略饼图
        try:
            from collections import Counter
            strat_cnt = Counter()
            for r in results:
                sid = r.get("strategy_id")
                if isinstance(sid, int):
                    strat_cnt[f"策略{sid}"] += 1
            if strat_cnt:
                png = chart_strategy_pie(dict(strat_cnt), self.charts_dir,
                                        filename="strategy_pie")
                self._add_paragraph("6.2 策略命中分布", size_pt=12, bold=True)
                self.doc.add_picture(png, width=self.Inches(5.5))
                self.doc.add_paragraph()
        except Exception as e:
            log.warning("策略饼图嵌入失败: %s", e)

        # 板块 Z-Score 图
        if analyses:
            try:
                from collections import defaultdict
                sector_z: dict[str, list[float]] = defaultdict(list)
                for a in analyses:
                    ind = a.get("industry", "未知") or "未知"
                    dev = a.get("deviation", {}) or {}
                    pe_z = dev.get("pe_zscore", 0) or 0
                    pb_z = dev.get("pb_zscore", 0) or 0
                    avg_z = (pe_z + pb_z) / 2 if (pe_z != 0 and pb_z != 0) else (pe_z or pb_z)
                    if avg_z != 0:
                        sector_z[ind].append(avg_z)
                if sector_z:
                    sector_stats = [
                        {"sector": k, "avg_zscore": sum(v) / len(v), "stock_count": len(v)}
                        for k, v in sector_z.items()
                    ]
                    png = chart_sector_deviation(sector_stats, self.charts_dir,
                                                 filename="sector_zscore")
                    self._add_paragraph("6.3 板块 Z-Score 偏离", size_pt=12, bold=True)
                    self.doc.add_picture(png, width=self.Inches(6.5))
                    self.doc.add_paragraph()
            except Exception as e:
                log.warning("板块 Z-Score 图嵌入失败: %s", e)

        # PE 分布直方图
        try:
            pe_values = []
            for r in results:
                detail = r.get("detail", {}) or {}
                pe = detail.get("pe_ttm", 0)
                if isinstance(pe, (int, float)) and pe > 0:
                    pe_values.append(pe)
            if pe_values:
                png = chart_pe_distribution(pe_values, self.charts_dir,
                                            filename="pe_distribution")
                self._add_paragraph("6.4 命中股票 PE 分布", size_pt=12, bold=True)
                self.doc.add_picture(png, width=self.Inches(6.5))
                self.doc.add_paragraph()
        except Exception as e:
            log.warning("PE 分布图嵌入失败: %s", e)

    # ============================================================
    # Section 末尾：免责声明
    # ============================================================

    def _build_disclaimer(self):
        self.doc.add_page_break()
        self._add_heading("七、风险提示与免责声明", level=1)

        self._add_heading("7.1 风险提示", level=2)
        self._add_paragraph(
            "1. 所有命中均为「机会提示」，不构成买入建议。\n"
            "2. 估值模型为简化版，结果存在较大不确定性。\n"
            "3. 评分仅供相对参考，70 分不代表一定会上涨。\n"
            "4. 滞后性：所有数据来源于季报/年报披露的前十大流通股东，"
            "存在 1-3 个月滞后。"
        )

        self._add_heading("7.2 免责声明", level=2)
        self._add_paragraph(
            "本报告由 stock-valuation-screener 自动生成，仅供研究分析使用，"
            "不构成任何投资建议。所有数据来源公开渠道，估值模型为简化版，"
            "不替代专业估值和深度研究。用户须自行判断并承担投资风险。"
        )
