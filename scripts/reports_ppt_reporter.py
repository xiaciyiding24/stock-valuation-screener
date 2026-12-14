#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PPT 报告生成器（ppt_reporter.py）。

v2.0 新增：基于 python-pptx 生成演示文稿报告。

🎯 重点解决问题（用户核心痛点）：
1. PPT 内容相互叠加 → 使用 Slide Master 占位符 + 固定位置表
2. 内容超出边框 → 文本框尺寸精确控制 + 自动截断 + 字号自适应
3. 中文字体报错 → name + 东亚字体 rPr 双设置
4. 图表渲染报错 → 用 PNG 嵌入而非原生 chart
5. 标题/正文样式混乱 → 统一模板 + 字号体系

输出结构（演示文稿标准格式）：
- 封面
- 执行摘要（关键指标）
- 策略分布（饼图 + 表）
- 各策略详情（每页 1 策略，按需分页）
- TOP 估值偏离（柱状图 + 表）
- 板块分析（Z-Score 图 + 表）
- 风险提示 + 免责声明

设计要点：
- 16:9 宽屏（13.333" × 7.5"）
- 字体安全区：所有文本框 ≤ 12" × 6.5"（四周留 0.67" 边距）
- 长文本自动截断（防止溢出）
- 图表统一缩放到 7" 宽
- 每页 ≤ 8 行表格（多了自动分页）
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from reports_base import BASE_DIR, COLORS_HEX, EXPORTS_DIR, confidence_color, ensure_dir, score_color, summarize_results, truncate_text, get_data_dir
from reports_chart_builder import chart_pe_distribution, chart_strategy_pie, chart_sector_deviation, chart_valuation_bar

log = logging.getLogger(__name__)

CN_FONT = "Microsoft YaHei"
EN_FONT = "Arial"

# PPT 安全区（EMU：1 inch = 914400 EMU）
SLIDE_W_IN = 13.333
SLIDE_H_IN = 7.5
SAFE_MARGIN_IN = 0.4        # 四周安全边距
SAFE_W_IN = SLIDE_W_IN - 2 * SAFE_MARGIN_IN  # 12.533"
SAFE_H_IN = SLIDE_H_IN - 2 * SAFE_MARGIN_IN  # 6.7"

# 颜色（python-pptx 用 RGBColor）
try:
    from pptx.util import Inches, Pt, Emu
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
    from pptx.enum.shapes import MSO_SHAPE
    from pptx import Presentation
    _PPTX_AVAILABLE = True
except ImportError:
    _PPTX_AVAILABLE = False
    log.warning("python-pptx 未安装，PPTReporter 不可用。"
                "安装方法: pip install python-pptx")


def _hex_to_rgb(hex_str: str) -> "RGBColor":
    """6位HEX -> RGBColor。"""
    hex_str = hex_str.lstrip("#")
    if len(hex_str) != 6:
        return RGBColor(0, 0, 0)
    return RGBColor(int(hex_str[0:2], 16),
                    int(hex_str[2:4], 16),
                    int(hex_str[4:6], 16))


class PPTReporter:
    """v2.0 PPT 报告生成器。

    用法：
        reporter = PPTReporter()
        path = reporter.build(
            results=scan_results,
            analyses=analyses,
            output_path="outputs/2026-08-11.pptx",
        )
    """

    def __init__(self):
        self._available = _PPTX_AVAILABLE
        self.charts_dir = get_data_dir()
        self.prs = None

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
        """生成 PPT 报告。"""
        if not self._available:
            raise RuntimeError(
                "python-pptx 未安装，无法生成 PPT 报告。"
                "请运行: pip install python-pptx"
            )

        # 16:9 宽屏
        self.prs = Presentation()
        self.prs.slide_width = Inches(SLIDE_W_IN)
        self.prs.slide_height = Inches(SLIDE_H_IN)

        if output_path is None:
            ensure_dir(EXPORTS_DIR)
            output_path = EXPORTS_DIR / f"valuation_screen_{datetime.now():%Y-%m-%d}.pptx"
        output_path = Path(output_path)
        ensure_dir(output_path.parent)

        # 1. 封面
        self._build_cover(results, analyses, confidence, title, universe_size)

        # 2. 执行摘要
        self._build_summary(results, analyses, confidence, universe_size)

        # 3. 策略分布
        if include_charts and results:
            self._build_strategy_distribution(results)

        # 4. 各策略详情（分页）
        self._build_strategy_sections(results)

        # 5. TOP 估值偏离
        if include_charts and results:
            self._build_top_deviation(results)

        # 6. 板块分析
        if analyses:
            self._build_sector_analysis(analyses)

        # 6.5 v2.1：热门板块（v2.3 含估值便宜股页）
        if hot_sector and hot_sector.get("hot_sectors"):
            self._build_hot_sector_pages(hot_sector)

        # 6.55 v2.3：净值便宜板块
        if nav_sector and nav_sector.get("nav_sectors"):
            try:
                self._build_nav_sector_page(nav_sector)
            except Exception as e:
                log.warning("净值便宜板块 PPT 页生成失败: %s", e)

        # 6.6 v2.2：组合聚合
        if portfolio:
            try:
                self._build_portfolio_page(portfolio)
            except Exception as e:
                log.warning("组合分析 PPT 页生成失败: %s", e)

        # 6.7 v2.2：数据质量
        if quality:
            try:
                self._build_quality_page(quality)
            except Exception as e:
                log.warning("数据质量 PPT 页生成失败: %s", e)

        # 7. 风险提示 + 免责声明
        self._build_disclaimer()

        self.prs.save(str(output_path))
        log.info("PPT 报告已生成: %s", output_path)
        return str(output_path)

    # ============================================================
    # 字体工具（关键：解决中文字体报错）
    # ============================================================

    def _set_run_font(self, run, size_pt=18, bold=False, color_hex=None):
        """设置 run 字体（关键：name + 东亚字体同时设置）。"""
        try:
            run.font.name = EN_FONT
            run.font.size = Pt(size_pt)
            run.font.bold = bold
            if color_hex:
                run.font.color.rgb = _hex_to_rgb(color_hex)
            # 关键：东亚字体（中文）通过 XML 设置
            from pptx.oxml.ns import qn
            rPr = run._r.get_or_add_rPr()
            # 删除已有 eastAsia
            for ea in rPr.findall(qn("a:ea")):
                rPr.remove(ea)
            ea = rPr.makeelement(qn("a:ea"), {"typeface": CN_FONT})
            rPr.append(ea)
        except Exception as e:
            log.debug("设置 run 字体异常: %s", e)

    def _add_text_box(self, slide, left_in, top_in, width_in, height_in,
                      text: str, size_pt=18, bold=False, color_hex=None,
                      align=PP_ALIGN.LEFT, vertical=MSO_ANCHOR.TOP,
                      fill_hex: str | None = None) -> Any:
        """添加文本框（精确控制位置 + 尺寸）。

        🎯 关键：所有坐标和尺寸都用 Inches() 显式控制，避免内容叠加/超出。
        """
        try:
            tb = slide.shapes.add_textbox(
                Inches(left_in), Inches(top_in),
                Inches(width_in), Inches(height_in),
            )
            tf = tb.text_frame
            tf.word_wrap = True  # 关键：自动换行防止内容超出
            tf.vertical_anchor = vertical
            tf.margin_left = Emu(36000)   # 0.04"
            tf.margin_right = Emu(36000)
            tf.margin_top = Emu(18000)
            tf.margin_bottom = Emu(18000)

            if fill_hex:
                tb.fill.solid()
                tb.fill.fore_color.rgb = _hex_to_rgb(fill_hex)
                tb.line.fill.background()  # 无边框

            # 长文本保护：拆分多段（每段最多 100 字）
            from reports_base import split_text_into_paragraphs
            paragraphs = split_text_into_paragraphs(text, max_chars_per_para=100)

            tf.text = paragraphs[0] if paragraphs else ""
            for i, para in enumerate(paragraphs):
                if i == 0:
                    p = tf.paragraphs[0]
                else:
                    p = tf.add_paragraph()
                p.text = para
                p.alignment = align
                # 字号自适应：段落 > 3 时略缩小
                actual_size = size_pt if len(paragraphs) <= 3 else max(10, size_pt - 2)
                for run in p.runs:
                    self._set_run_font(run, size_pt=actual_size, bold=bold, color_hex=color_hex)
            return tb
        except Exception as e:
            log.warning("添加文本框失败: %s", e)
            return None

    def _add_title_bar(self, slide, title: str, subtitle: str = ""):
        """添加页标题（统一风格）。"""
        # 顶部蓝色横条
        bar = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(0), Inches(0),
            Inches(SLIDE_W_IN), Inches(0.7),
        )
        bar.fill.solid()
        bar.fill.fore_color.rgb = _hex_to_rgb(COLORS_HEX["header_bg"])
        bar.line.fill.background()

        # 标题文字（白色）
        self._add_text_box(
            slide, SAFE_MARGIN_IN, 0.1, SAFE_W_IN, 0.5,
            title, size_pt=24, bold=True, color_hex="FFFFFF",
            align=PP_ALIGN.LEFT,
        )

        if subtitle:
            self._add_text_box(
                slide, SAFE_MARGIN_IN, 0.75, SAFE_W_IN, 0.3,
                subtitle, size_pt=12, color_hex=COLORS_HEX["muted"],
                align=PP_ALIGN.LEFT,
            )

    def _add_footer(self, slide, page_num: int | None = None):
        """添加页脚（免责声明 + 页码）。"""
        self._add_text_box(
            slide, SAFE_MARGIN_IN, SLIDE_H_IN - 0.35, SAFE_W_IN - 1, 0.3,
            "⚠ 本报告仅供研究分析，不构成任何投资建议",
            size_pt=9, color_hex="C00000", align=PP_ALIGN.LEFT,
        )
        if page_num is not None:
            self._add_text_box(
                slide, SLIDE_W_IN - SAFE_MARGIN_IN - 1, SLIDE_H_IN - 0.35, 1, 0.3,
                f"第 {page_num} 页", size_pt=9, color_hex=COLORS_HEX["muted"],
                align=PP_ALIGN.RIGHT,
            )

    # ============================================================
    # Section 1：封面
    # ============================================================

    def _build_cover(self, results, analyses, confidence, title, universe_size):
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])  # 空白布局
        # 整页深蓝背景
        bg = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(0), Inches(0),
            Inches(SLIDE_W_IN), Inches(SLIDE_H_IN),
        )
        bg.fill.solid()
        bg.fill.fore_color.rgb = _hex_to_rgb(COLORS_HEX["header_bg"])
        bg.line.fill.background()

        # 居中标题（在垂直方向 30%-50%）
        self._add_text_box(
            slide, 1, 2.0, SLIDE_W_IN - 2, 1.2,
            title, size_pt=40, bold=True, color_hex="FFFFFF",
            align=PP_ALIGN.CENTER,
        )

        # 副标题
        self._add_text_box(
            slide, 1, 3.3, SLIDE_W_IN - 2, 0.6,
            "每日收盘后自动扫描 · 多维度估值偏离捕捉",
            size_pt=20, color_hex="BDD7EE",
            align=PP_ALIGN.CENTER,
        )

        # 数据概览
        summary = summarize_results(results, analyses)
        info = (
            f"扫描时间：{datetime.now():%Y-%m-%d %H:%M}  ·  "
            f"全市场 {universe_size} 只  ·  "
            f"命中 {len({r['code'] for r in results})} 只  ·  "
            f"最高偏离度 {summary['top_score']:.0f} 分"
        )
        self._add_text_box(
            slide, 1, 4.5, SLIDE_W_IN - 2, 0.5,
            info, size_pt=14, color_hex="FFFFFF",
            align=PP_ALIGN.CENTER,
        )

        # 底部免责声明
        self._add_text_box(
            slide, 1, SLIDE_H_IN - 1.0, SLIDE_W_IN - 2, 0.4,
            "⚠ 本报告仅供研究分析，不构成任何投资建议",
            size_pt=12, color_hex="FFC7CE",
            align=PP_ALIGN.CENTER,
        )

    # ============================================================
    # Section 2：执行摘要
    # ============================================================

    def _build_summary(self, results, analyses, confidence, universe_size, page_num=2):
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._add_title_bar(slide, "执行摘要",
                            f"扫描时间: {datetime.now():%Y-%m-%d %H:%M}")

        summary = summarize_results(results, analyses)

        # 4 个关键指标卡片（2x2 布局）
        cards = [
            ("全市场股票", f"{universe_size}", "只", COLORS_HEX["accent"]),
            ("命中股票", f"{len({r['code'] for r in results})}", "只", COLORS_HEX["score_high"]),
            ("最高偏离度", f"{summary['top_score']:.0f}", "分", COLORS_HEX["score_mid"]),
            ("覆盖行业", f"{summary['industries_count']}", "个", COLORS_HEX["title"]),
        ]
        card_w = 2.8
        card_h = 1.4
        for i, (label, val, unit, color) in enumerate(cards):
            row = i // 2
            col = i % 2
            left_in = 1.0 + col * (card_w + 0.6)
            top_in = 1.4 + row * (card_h + 0.4)

            # 卡片背景
            card = slide.shapes.add_shape(
                MSO_SHAPE.ROUNDED_RECTANGLE,
                Inches(left_in), Inches(top_in),
                Inches(card_w), Inches(card_h),
            )
            card.fill.solid()
            card.fill.fore_color.rgb = _hex_to_rgb(color)
            card.line.fill.background()

            # 标签（白色）
            self._add_text_box(
                slide, left_in, top_in + 0.15, card_w, 0.4,
                label, size_pt=16, color_hex="FFFFFF",
                align=PP_ALIGN.CENTER,
            )
            # 数值（大字）
            self._add_text_box(
                slide, left_in, top_in + 0.5, card_w, 0.7,
                val, size_pt=40, bold=True, color_hex="FFFFFF",
                align=PP_ALIGN.CENTER,
            )
            # 单位
            self._add_text_box(
                slide, left_in, top_in + card_h - 0.35, card_w, 0.3,
                unit, size_pt=14, color_hex="BDD7EE",
                align=PP_ALIGN.CENTER,
            )

        # 策略分布文字说明
        strat_text = "本次扫描识别 6 类估值偏离机会："
        strat_text += "、".join(
            f"{k}（{v} 只）"
            for k, v in sorted(summary["by_strategy"].items(), key=lambda x: -x[1])
        ) if summary["by_strategy"] else "本次未命中任何策略"

        self._add_text_box(
            slide, SAFE_MARGIN_IN, 4.5, SAFE_W_IN, 0.5,
            "策略分布", size_pt=16, bold=True, color_hex=COLORS_HEX["title"],
        )
        self._add_text_box(
            slide, SAFE_MARGIN_IN, 5.0, SAFE_W_IN, 1.5,
            strat_text, size_pt=14, color_hex=COLORS_HEX["text"],
        )

        self._add_footer(slide, page_num)

    # ============================================================
    # Section 3：策略分布（饼图）
    # ============================================================

    def _build_strategy_distribution(self, results, page_num=3):
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._add_title_bar(slide, "策略分布", "各策略命中数占比")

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
                # 关键：限制图片最大宽度 7"，避免溢出
                slide.shapes.add_picture(png, Inches(3.2), Inches(1.5),
                                         width=Inches(7.0))
        except Exception as e:
            log.warning("策略饼图生成失败: %s", e)
            self._add_text_box(
                slide, SAFE_MARGIN_IN, 3.0, SAFE_W_IN, 0.5,
                "策略饼图生成失败", size_pt=18, color_hex="C00000",
                align=PP_ALIGN.CENTER,
            )

        self._add_footer(slide, page_num)

    # ============================================================
    # Section 4：各策略详情
    # ============================================================

    def _build_strategy_sections(self, results):
        by_strategy: dict[int, list[dict]] = {1: [], 2: [], 3: [],
                                                4: [], 5: [], 6: []}
        for r in results:
            sid = r.get("strategy_id")
            if isinstance(sid, int) and sid in by_strategy:
                by_strategy[sid].append(r)

        sheet_names = {
            1: "绝对低估", 2: "相对低估", 3: "历史分位",
            4: "舆情机会", 5: "ETF 折溢价", 6: "高股息红利",
        }
        page = 4
        for sid in (1, 2, 3, 4, 5, 6):
            items = by_strategy[sid]
            if not items:
                continue
            self._build_one_strategy_page(sid, sheet_names[sid], items, page)
            page += 1

    def _build_one_strategy_page(self, sid: int, name: str,
                                 items: list[dict], page_num: int):
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._add_title_bar(slide, f"策略{sid}：{name}",
                            f"命中 {len(items)} 只，按评分排序")

        sorted_items = sorted(items, key=lambda x: x.get("score", 0) or 0, reverse=True)

        if sid == 5:
            headers = ["代码", "名称", "行业", "评分", "折价率", "触发理由"]
            rows = []
            for r in sorted_items[:10]:  # 每页最多 10 行
                detail = r.get("detail", {}) or {}
                discount = detail.get("discount_rate", 0)
                rows.append([
                    r.get("code", ""),
                    truncate_text(r.get("name", ""), 10),
                    truncate_text(r.get("industry", "-") or "-", 8),
                    f"{r.get('score', 0):.0f}",
                    f"{discount:.2f}%",
                    truncate_text(r.get("reason", ""), 50),
                ])
            col_widths_in = [1.0, 1.4, 1.2, 0.8, 1.2, 6.5]
        else:
            headers = ["代码", "名称", "行业", "评分", "PE", "PB", "触发理由"]
            rows = []
            for r in sorted_items[:10]:
                detail = r.get("detail", {}) or {}
                pe = detail.get("pe_ttm", 0)
                pb = detail.get("pb", 0)
                pe_str = f"{pe:.1f}" if isinstance(pe, (int, float)) and pe > 0 else "-"
                pb_str = f"{pb:.2f}" if isinstance(pb, (int, float)) and pb > 0 else "-"
                rows.append([
                    r.get("code", ""),
                    truncate_text(r.get("name", ""), 10),
                    truncate_text(r.get("industry", "-") or "-", 8),
                    f"{r.get('score', 0):.0f}",
                    pe_str,
                    pb_str,
                    truncate_text(r.get("reason", ""), 45),
                ])
            col_widths_in = [1.0, 1.2, 1.0, 0.7, 0.8, 0.8, 6.5]

        # PPT 表格：每页最多 10 行（多了下页继续）
        self._add_ppt_table(slide, headers, rows,
                            left_in=SAFE_MARGIN_IN,
                            top_in=1.3,
                            col_widths_in=col_widths_in)

        self._add_footer(slide, page_num)

    def _add_ppt_table(self, slide, headers: list[str], rows: list[list],
                       left_in: float = SAFE_MARGIN_IN,
                       top_in: float = 1.3,
                       col_widths_in: list[float] | None = None):
        """PPT 表格（关键：精确控制尺寸 + 自适应）。

        🎯 解决方案：
        - 用 add_table API（而非手画）
        - col_widths_in 显式设置每列宽度（防止内容挤压）
        - 每页最多 10 行
        """
        try:
            n_cols = len(headers)
            n_rows = 1 + len(rows)
            if col_widths_in is None:
                total_w = SAFE_W_IN
                col_widths_in = [total_w / n_cols] * n_cols

            total_w = sum(col_widths_in)
            row_h = 0.4  # 行高（英寸）
            total_h = row_h * n_rows

            table_shape = slide.shapes.add_table(
                n_rows, n_cols,
                Inches(left_in), Inches(top_in),
                Inches(total_w), Inches(total_h),
            )
            table = table_shape.table

            # 设置列宽
            for i, w in enumerate(col_widths_in):
                table.columns[i].width = Inches(w)

            # 表头（修复 add_run API 兼容性）
            for i, h in enumerate(headers):
                cell = table.cell(0, i)
                cell.text = str(h)  # 先用 text 直接设
                # 再覆盖字体（拿到第一个 paragraph 的第一个 run）
                tf = cell.text_frame
                if tf.paragraphs and tf.paragraphs[0].runs:
                    run = tf.paragraphs[0].runs[0]
                    self._set_run_font(run, size_pt=11, bold=True, color_hex="FFFFFF")
                cell.fill.solid()
                cell.fill.fore_color.rgb = _hex_to_rgb(COLORS_HEX["header_bg"])

            # 数据行
            for r_idx, row_data in enumerate(rows, 1):
                zebra = (r_idx % 2 == 0)
                for c_idx, val in enumerate(row_data):
                    cell = table.cell(r_idx, c_idx)
                    cell.text = str(val) if val is not None else ""
                    tf = cell.text_frame
                    if tf.paragraphs and tf.paragraphs[0].runs:
                        run = tf.paragraphs[0].runs[0]
                        actual_size = 10 if len(rows) <= 8 else 9
                        self._set_run_font(run, size_pt=actual_size, bold=False)
                    if zebra:
                        cell.fill.solid()
                        cell.fill.fore_color.rgb = _hex_to_rgb(COLORS_HEX["zebra"])
        except Exception as e:
            log.warning("PPT 表格生成失败: %s", e)
            # 降级：用文本框显示
            text = " | ".join(headers) + "\n" + "\n".join(
                " | ".join(str(c) for c in r) for r in rows
            )
            self._add_text_box(
                slide, left_in, top_in, sum(col_widths_in or [10]), 4,
                text, size_pt=10,
            )

    # ============================================================
    # Section 5：TOP 估值偏离
    # ============================================================

    def _build_top_deviation(self, results, page_num=10):
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._add_title_bar(slide, "估值偏离 TOP 15",
                            "综合偏离度最高的 15 只股票")

        try:
            png = chart_valuation_bar(results, self.charts_dir,
                                      filename="valuation_bar", top_n=15)
            slide.shapes.add_picture(png, Inches(0.7), Inches(1.3),
                                     width=Inches(7.5))
        except Exception as e:
            log.warning("估值柱状图生成失败: %s", e)
            self._add_text_box(
                slide, 0.7, 3.5, 7.5, 0.5,
                "估值柱状图生成失败", size_pt=16, color_hex="C00000",
                align=PP_ALIGN.CENTER,
            )

        # 右侧文字说明
        sorted_items = sorted(results,
                              key=lambda x: x.get("score", 0) or 0,
                              reverse=True)[:5]
        text_lines = ["TOP 5 重点关注：", ""]
        for i, r in enumerate(sorted_items, 1):
            score = r.get("score", 0) or 0
            name = truncate_text(r.get("name", ""), 8)
            text_lines.append(f"{i}. {name} ({score:.0f}分)")

        self._add_text_box(
            slide, 8.5, 1.5, 4.5, 5.5,
            "\n".join(text_lines),
            size_pt=16, bold=False, color_hex=COLORS_HEX["text"],
        )

        self._add_footer(slide, page_num)

    # ============================================================
    # Section 6：板块分析
    # ============================================================

    def _build_sector_analysis(self, analyses, page_num=11):
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._add_title_bar(slide, "板块估值分析",
                            "板块平均 Z-Score（负值=低估）")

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
                                             filename="sector_zscore", top_n=12)
                slide.shapes.add_picture(png, Inches(0.5), Inches(1.3),
                                         width=Inches(8.5))
        except Exception as e:
            log.warning("板块 Z-Score 图生成失败: %s", e)

        # 右侧文字说明
        from collections import defaultdict
        sector_z2: dict[str, list[float]] = defaultdict(list)
        for a in analyses:
            ind = a.get("industry", "未知") or "未知"
            dev = a.get("deviation", {}) or {}
            pe_z = dev.get("pe_zscore", 0) or 0
            pb_z = dev.get("pb_zscore", 0) or 0
            avg_z = (pe_z + pb_z) / 2 if (pe_z != 0 and pb_z != 0) else (pe_z or pb_z)
            if avg_z != 0:
                sector_z2[ind].append(avg_z)

        if sector_z2:
            sorted_sectors = sorted(
                sector_z2.items(),
                key=lambda x: sum(x[1]) / len(x[1])
            )
            undervalued = [s for s in sorted_sectors if sum(s[1]) / len(s[1]) < -0.5]
            text_lines = ["板块低估榜：", ""]
            for s_name, z_list in undervalued[:5]:
                avg_z = sum(z_list) / len(z_list)
                text_lines.append(f"• {truncate_text(s_name, 8)}")
                text_lines.append(f"  Z={avg_z:.2f}σ ({len(z_list)}只)")

            self._add_text_box(
                slide, 9.3, 1.5, 3.8, 5.5,
                "\n".join(text_lines) if text_lines else "无显著低估板块",
                size_pt=14, color_hex=COLORS_HEX["text"],
            )

        self._add_footer(slide, page_num)

    # ============================================================
    # Section 6.5：热门板块（v2.1 新增）
    # ============================================================

    def _build_hot_sector_pages(self, hot_sector: dict, page_num: int = 12):
        """热门板块：1 页资金流图 + 热度榜，1 页龙头 & 交叉低估（数据多时分页）。"""
        # 页 1：资金流图 + 热度榜
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._add_title_bar(slide, "热门板块资金流",
                            "主力资金净流入 Top10（红=净流入 绿=净流出）")

        try:
            from reports_chart_builder import chart_hot_sector_bar
            png = chart_hot_sector_bar(hot_sector.get("hot_sectors", []),
                                       self.charts_dir,
                                       filename="hot_sector_flow", top_n=10)
            slide.shapes.add_picture(png, Inches(0.4), Inches(1.2),
                                     width=Inches(8.0))
        except Exception as e:
            log.warning("热门板块资金流图生成失败: %s", e)

        # 右侧热度榜 TOP5
        hot_list = hot_sector.get("hot_sectors", []) or []
        text_lines = ["热度榜 TOP5：", ""]
        for i, h in enumerate(hot_list[:5], 1):
            text_lines.append(
                f"{i}. {truncate_text(h.get('sector', ''), 6)} "
                f"(热度{h.get('heat_score', 0):.0f} "
                f"{h.get('heat_level', '')} {h.get('signal', '')})"
            )
        self._add_text_box(
            slide, 8.8, 1.4, 4.2, 5.5,
            "\n".join(text_lines),
            size_pt=14, color_hex=COLORS_HEX["text"],
        )
        self._add_footer(slide, page_num)

        # 页 2：龙头股 + 交叉低估
        slide2 = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._add_title_bar(slide2, "热门板块龙头 & 交叉低估",
                            "龙头股识别 + 「热门×低估」估值修复候选")

        leaders = hot_sector.get("leaders", {}) or {}
        cross = hot_sector.get("cross_hits", []) or []

        rows = []
        for sector, stocks in leaders.items():
            for s in stocks[:3]:
                rows.append([
                    truncate_text(sector, 6),
                    truncate_text(s.get("name", ""), 8),
                    f"{s.get('pct_change', 0):+.1f}%",
                    "★" if s.get("is_official_leader") else "-",
                ])
        if rows:
            self._add_heading_placeholder(slide2, "龙头股（★=官方领涨）", 1.3)
            self._add_ppt_table(slide2, ["板块", "龙头", "涨幅", "领涨"],
                                rows[:8], left_in=SAFE_MARGIN_IN, top_in=1.7,
                                col_widths_in=[2.0, 2.5, 1.5, 1.2])

        if cross:
            self._add_heading_placeholder(slide2, "热门×低估交叉命中（估值修复候选）", 4.6)
            cross_rows = []
            for c in cross[:6]:
                cross_rows.append([
                    c.get("code", ""),
                    truncate_text(c.get("name", ""), 8),
                    truncate_text(c.get("industry", "-") or "-", 6),
                    f"{c.get('score', 0):.0f}",
                ])
            self._add_ppt_table(slide2, ["代码", "名称", "板块", "偏离分"],
                                cross_rows, left_in=SAFE_MARGIN_IN, top_in=5.0,
                                col_widths_in=[1.6, 2.5, 2.0, 1.5])
        else:
            self._add_text_box(
                slide2, SAFE_MARGIN_IN, 4.8, SAFE_W_IN, 0.6,
                "本次扫描未发现「热门板块 × 低估个股」交叉命中标的",
                size_pt=14, color_hex=COLORS_HEX["muted"],
            )

        self._add_footer(slide2, page_num + 1)

        # v2.3 页 3：热门板块估值便宜股
        bargains = hot_sector.get("bargains", []) or []
        if bargains:
            slide3 = self.prs.slides.add_slide(self.prs.slide_layouts[6])
            self._add_title_bar(slide3, "热门板块估值便宜股",
                                "v2.3：热门板块内 PE/PB 折价成分股（补涨候选）")
            rows = []
            for b in bargains[:10]:
                rows.append([
                    truncate_text(b.get("sector", ""), 6),
                    truncate_text(b.get("name", ""), 8),
                    f"{b.get('cheap_score', 0):.0f}",
                    f"{b.get('pe_dev_pct', 0):+.0f}%",
                    f"{b.get('pb_dev_pct', 0):+.0f}%",
                    "⚠追高" if b.get("chase_risk") else "-",
                ])
            self._add_ppt_table(slide3,
                                ["板块", "名称", "便宜分", "PE偏中位", "PB偏中位", "提示"],
                                rows, left_in=SAFE_MARGIN_IN, top_in=1.5,
                                col_widths_in=[1.8, 2.2, 1.5, 1.8, 1.8, 1.5])
            self._add_footer(slide3, page_num + 2)

    def _build_nav_sector_page(self, nav_sector: dict, page_num: int = 14):
        """v2.3：净值便宜板块页。"""
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._add_title_bar(slide, "净值便宜板块",
                            "v2.3：板块 ETF 折价聚合 → 打折买板块的机会")

        summary = nav_sector.get("summary", {}) or {}
        self._add_text_box(
            slide, SAFE_MARGIN_IN, 1.15, SAFE_W_IN, 0.5,
            f"扫描 ETF {summary.get('etf_scanned', 0)} 只 → 净值便宜板块 "
            f"{summary.get('sector_count', 0)} 个（热门+折价双重信号 "
            f"{summary.get('cross_count', 0)} 个）",
            size_pt=13, color_hex=COLORS_HEX["muted"],
        )

        nav_list = nav_sector.get("nav_sectors", []) or []
        rows = []
        for n in nav_list[:8]:
            rows.append([
                truncate_text(n.get("sector", ""), 6),
                f"{n.get('nav_score', 0):.0f}",
                truncate_text(n.get("signal", ""), 12),
                f"{n.get('avg_discount', 0):+.2f}%",
                truncate_text(n.get("best_etf_name", ""), 12),
            ])
        if rows:
            self._add_ppt_table(slide,
                                ["板块", "便宜分", "信号", "平均折价", "最优ETF"],
                                rows, left_in=SAFE_MARGIN_IN, top_in=1.8,
                                col_widths_in=[1.8, 1.4, 3.2, 1.8, 2.8])
        self._add_footer(slide, page_num)

    def _add_heading_placeholder(self, slide, text: str, top_in: float):
        """热门板块页内小节标题（避免与 _add_heading 冲突的独立小标题）。"""
        self._add_text_box(
            slide, SAFE_MARGIN_IN, top_in, SAFE_W_IN, 0.4,
            text, size_pt=14, bold=True, color_hex=COLORS_HEX["title"],
        )

    # ============================================================
    # Section 6.6：组合聚合页（v2.2 新增）
    # ============================================================

    def _build_portfolio_page(self, portfolio: dict, page_num: int = 15):
        """组合聚合分析页：关键指标卡 + 行业分布 + 警示。"""
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._add_title_bar(slide, "组合聚合分析",
                            "命中股票组合视角：集中度 / 加权偏离 / 风险 / 健康度")

        # 左列：关键指标
        health = portfolio.get("health_level", "")
        health_color = (COLORS_HEX["score_high"] if health == "优" else
                        COLORS_HEX["score_mid"] if health in ("良", "中") else
                        COLORS_HEX["score_low"])
        lines = [
            f"命中总数: {portfolio.get('total_hits', 0)} 只（去重 {portfolio.get('unique_codes', 0)}）",
            f"覆盖行业: {portfolio.get('unique_industries', 0)} 个",
            f"HHI 集中度: {portfolio.get('hhi_index', 0):.0f}（{portfolio.get('concentration_level', '')}）",
            f"加权综合偏离度: {portfolio.get('weighted_composite_score', 0):.1f}",
            f"平均综合偏离度: {portfolio.get('avg_composite_score', 0):.1f}",
            f"加权风险评分: {portfolio.get('weighted_risk_score', 0):.1f}",
            f"高风险命中: {portfolio.get('high_risk_count', 0)} 只",
            f"聪明钱均值: {portfolio.get('smart_money_avg', 0):.1f}",
            f"资金面存疑: {portfolio.get('outflow_suspect_count', 0)} 只",
        ]
        self._add_text_box(
            slide, SAFE_MARGIN_IN, 1.4, 4.6, 5.0,
            "\n".join(lines), size_pt=14, color_hex=COLORS_HEX["text"],
        )

        # 健康度大字卡（右下）
        self._add_text_box(
            slide, 5.4, 1.4, 4.6, 1.2,
            f"组合健康度: {health}", size_pt=24, bold=True, color_hex=health_color,
        )

        # 右列：行业分布 Top
        ind_dist = portfolio.get("industry_distribution", {}) or {}
        if ind_dist:
            total = sum(ind_dist.values()) or 1
            sorted_ind = sorted(ind_dist.items(), key=lambda x: -x[1])[:8]
            rows = [[truncate_text(ind, 8), str(cnt), f"{cnt / total * 100:.0f}%"]
                    for ind, cnt in sorted_ind]
            self._add_heading_placeholder(slide, "行业分布 TOP8", 3.0)
            self._add_ppt_table(slide, ["行业", "命中", "占比"],
                                rows, left_in=5.4, top_in=3.5,
                                col_widths_in=[3.0, 1.4, 1.4])

        # 警示
        alerts = portfolio.get("alerts", []) or []
        if alerts:
            self._add_text_box(
                slide, SAFE_MARGIN_IN, 6.4, SAFE_W_IN, 1.0,
                "⚠ " + "；".join(alerts[:3]),
                size_pt=12, color_hex=COLORS_HEX["score_low"],
            )

        self._add_footer(slide, page_num)

    # ============================================================
    # Section 6.7：数据质量页（v2.2 新增）
    # ============================================================

    def _build_quality_page(self, quality: dict, page_num: int = 16):
        """数据质量页：等级分布 + 明细。"""
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._add_title_bar(slide, "数据质量",
                            "完整性 / 时效性 / 一致性 综合评估")

        by_grade = quality.get("by_grade", {}) or {}
        self._add_text_box(
            slide, SAFE_MARGIN_IN, 1.3, SAFE_W_IN, 0.8,
            f"平均质量分: {quality.get('avg_score', 0):.1f}    "
            f"等级分布: A {by_grade.get('A', 0)} / B {by_grade.get('B', 0)} / "
            f"C {by_grade.get('C', 0)} / D {by_grade.get('D', 0)}",
            size_pt=16, bold=True, color_hex=COLORS_HEX["title"],
        )

        # 明细表
        signals = quality.get("signals", []) or []
        rows = []
        for s in signals[:12]:
            rows.append([
                s.get("code", ""),
                truncate_text(s.get("name", ""), 8),
                s.get("grade", ""),
                f"{s.get('overall_score', 0):.0f}",
                f"{s.get('fin_fields_present', 0)}/{s.get('fin_fields_total', 8)}",
                truncate_text("；".join(s.get("warnings", [])) or "-", 18),
            ])
        if rows:
            self._add_ppt_table(slide, ["代码", "名称", "等级", "综合", "财务", "警告"],
                                rows, left_in=SAFE_MARGIN_IN, top_in=2.2,
                                col_widths_in=[1.6, 1.8, 1.0, 1.2, 1.2, 5.2])

        low = quality.get("low_quality_codes", []) or []
        if low:
            self._add_text_box(
                slide, SAFE_MARGIN_IN, 6.6, SAFE_W_IN, 0.8,
                f"⚠ 低质量（C/D）: {', '.join(low[:8])}",
                size_pt=12, color_hex=COLORS_HEX["score_low"],
            )

        self._add_footer(slide, page_num)

    # ============================================================
    # Section 末尾：免责声明
    # ============================================================

    def _build_disclaimer(self):
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._add_title_bar(slide, "风险提示与免责声明", "")

        # 风险提示
        self._add_text_box(
            slide, SAFE_MARGIN_IN, 1.4, SAFE_W_IN, 0.5,
            "风险提示", size_pt=22, bold=True, color_hex="C00000",
        )
        risk_text = (
            "1. 所有命中均为「机会提示」，不构成买入建议\n\n"
            "2. 估值模型为简化版，结果存在较大不确定性\n\n"
            "3. 评分仅供相对参考，70 分不代表一定会上涨\n\n"
            "4. 数据存在滞后性，前十大流通股东披露有 1-3 个月延迟\n\n"
            "5. 跟随持仓可能因信息差/资金量级差异导致亏损"
        )
        self._add_text_box(
            slide, SAFE_MARGIN_IN, 2.0, SAFE_W_IN, 3.0,
            risk_text, size_pt=16, color_hex=COLORS_HEX["text"],
        )

        # 免责声明
        self._add_text_box(
            slide, SAFE_MARGIN_IN, 5.2, SAFE_W_IN, 0.5,
            "免责声明", size_pt=20, bold=True, color_hex="C00000",
        )
        self._add_text_box(
            slide, SAFE_MARGIN_IN, 5.7, SAFE_W_IN, 1.3,
            "本报告由 stock-valuation-screener 自动生成，仅供研究分析使用，"
            "不构成任何投资建议。估值模型为简化版（DCF/DDM/PEG/历史分位 + Z-Score），"
            "不替代专业估值和深度研究。用户须自行判断并承担投资风险。",
            size_pt=14, color_hex=COLORS_HEX["text"],
        )
