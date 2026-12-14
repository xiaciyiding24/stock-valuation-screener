#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2.0 测试套件：低估识别增强 + 板块偏离 + 三件套报告。

覆盖：
1. undervalued_screener.py — 多倍数/多步DCF/价值陷阱/综合筛选
2. sector_relative.py — 板块统计/Z-Score/低估榜/热力图/轮动
3. reports/base.py — 字体检测/文本处理/数据摘要
4. reports/chart_builder.py — 5 类图表生成
5. reports/excel_reporter.py — Excel 报告（带图表）
6. reports/word_reporter.py — Word 报告
7. reports/ppt_reporter.py — PPT 报告
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# 让脚本可作为独立模块运行
TESTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = TESTS_DIR.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

from strategies_undervalued_screener import compute_multiples_valuation
from strategies_undervalued_screener import compute_multi_stage_dcf
from strategies_undervalued_screener import detect_value_traps
from strategies_undervalued_screener import screen_undervalued_comprehensive
from strategies_undervalued_screener import _deviation_vs_history
from strategies_undervalued_screener import _deviation_vs_peers
from strategies_undervalued_screener import format_dcf_scenario_report
from strategies_sector_relative import compute_sector_stats
from strategies_sector_relative import compute_sector_zscores
from strategies_sector_relative import find_undervalued_in_sectors
from strategies_sector_relative import get_sector_undervaluation_ranking
from strategies_sector_relative import build_sector_heatmap_data
from strategies_sector_relative import compute_sector_rotation_signals
from strategies_sector_relative import full_sector_analysis
from reports_base import detect_cn_font
from reports_base import safe_filename
from reports_base import truncate_text
from reports_base import split_text_into_paragraphs
from reports_base import summarize_results
from reports_base import score_color
from reports_base import confidence_color
from reports_chart_builder import setup_matplotlib
from reports_chart_builder import chart_valuation_bar
from reports_chart_builder import chart_sector_deviation
from reports_chart_builder import chart_pe_distribution
from reports_chart_builder import chart_sector_heatmap
from reports_chart_builder import chart_strategy_pie


# ============================================================
# 1. undervalued_screener.py 测试
# ============================================================

class TestMultiplesValuation:
    """多倍数综合估值测试。"""

    def test_basic_computation(self):
        """基本多倍数计算。"""
        stock = {"code": "000001", "name": "测试", "industry": "银行",
                 "pe_ttm": 8.0, "pb": 0.8}
        mv = compute_multiples_valuation(stock)
        assert mv.code == "000001"
        assert mv.pe_ttm == 8.0
        assert mv.pb == 0.8

    def test_with_history(self):
        """带历史数据的多倍数计算。"""
        stock = {"code": "000002", "name": "测试", "industry": "银行",
                 "pe_ttm": 8.0, "pb": 0.8}
        history = {
            "pe_ttm_series": [10, 12, 11, 13, 10, 12, 11],
            "pb_series": [1.0, 1.2, 1.1, 1.3, 1.0, 1.2, 1.1],
        }
        mv = compute_multiples_valuation(stock, history=history)
        # PE=8 远低于历史均值 11.29，应显示负偏离
        assert mv.pe_dev < 0

    def test_with_peers(self):
        """带 peers 的相对估值。"""
        stock = {"code": "000003", "name": "测试", "industry": "银行",
                 "pe_ttm": 6.0, "pb": 0.7}
        peers = [
            {"pe_ttm": 12.0}, {"pe_ttm": 10.0}, {"pe_ttm": 11.0},
            {"pe_ttm": 13.0}, {"pe_ttm": 9.0},
        ]
        mv = compute_multiples_valuation(stock, peers=peers)
        # PE=6 远低于 peers 中位数，应显示负偏离
        assert mv.pe_dev < 0

    def test_consistency_count(self):
        """一致性：多个倍数同时低估。"""
        stock = {"code": "000004", "name": "测试", "industry": "银行",
                 "pe_ttm": 5.0, "pb": 0.5, "ps": 0.3}
        fin = {"ev_ebitda": 4.0, "ev_sales": 1.0, "p_cf": 5.0}
        peers = [
            {"pe_ttm": 15.0, "pb": 1.5, "ps": 2.0, "ev_ebitda": 12.0,
             "ev_sales": 3.0, "p_cf": 14.0},
            {"pe_ttm": 12.0, "pb": 1.2, "ps": 1.5, "ev_ebitda": 10.0,
             "ev_sales": 2.5, "p_cf": 11.0},
            {"pe_ttm": 14.0, "pb": 1.4, "ps": 1.8, "ev_ebitda": 11.0,
             "ev_sales": 2.8, "p_cf": 12.0},
        ]
        mv = compute_multiples_valuation(stock, fin=fin, peers=peers)
        assert mv.consistency >= 3, f"应该 ≥3 个倍数同时低估，实际 {mv.consistency}"

    def test_safe_float_handles_invalid(self):
        """安全 float 处理异常输入。"""
        mv = compute_multiples_valuation({"code": "X", "pe_ttm": None, "pb": "invalid"})
        assert mv.pe_ttm == 0.0
        assert mv.pb == 0.0

    def test_to_dict(self):
        """to_dict 输出可序列化。"""
        stock = {"code": "000005", "name": "测试", "pe_ttm": 10.0, "pb": 1.0}
        mv = compute_multiples_valuation(stock)
        d = mv.to_dict()
        assert "code" in d
        assert "composite_score" in d
        # 必须可 JSON 序列化
        json.dumps(d)


class TestMultiStageDCF:
    """多步 DCF 测试。"""

    def test_basic_dcf(self):
        """基本 DCF 估算。"""
        fin = {"code": "000006", "name": "测试", "net_profit": 1e8, "free_cash_flow": 8e7}
        dcf = compute_multi_stage_dcf(fin, current_price=10.0, shares_outstanding=1e8)
        assert dcf.base_value > 0
        assert dcf.bull_value >= dcf.base_value >= dcf.bear_value
        assert dcf.upside_pct != 0  # 应该有计算结果

    def test_sensitivity_matrix_shape(self):
        """敏感性矩阵 3x3。"""
        fin = {"code": "X", "net_profit": 1e8, "free_cash_flow": 8e7}
        dcf = compute_multi_stage_dcf(fin, current_price=10.0, shares_outstanding=1e8)
        assert len(dcf.sensitivity_matrix) == 3
        for row in dcf.sensitivity_matrix:
            assert len(row) == 3

    def test_negative_cash_flow_returns_zero(self):
        """负现金流时返回 0。"""
        fin = {"code": "X", "net_profit": -1e8, "free_cash_flow": -5e7}
        dcf = compute_multi_stage_dcf(fin, current_price=10.0)
        assert dcf.base_value == 0
        assert "无法" in " ".join(dcf.trigger_chain) or len(dcf.trigger_chain) == 0

    def test_wacc_must_exceed_terminal_growth(self):
        """WACC <= terminal_growth 时返回 0（数学约束）。"""
        fin = {"code": "X", "free_cash_flow": 1e8}
        dcf = compute_multi_stage_dcf(fin, current_price=10.0, shares_outstanding=1e8,
                                       wacc=0.02, terminal_growth_rate=0.03)
        # 当 WACC <= terminal_growth 时，模型无解
        assert dcf.base_value == 0

    def test_format_dcf_scenario_report(self):
        """格式化 DCF 报告。"""
        fin = {"code": "X", "free_cash_flow": 1e8}
        dcf = compute_multi_stage_dcf(fin, current_price=10.0, shares_outstanding=1e8)
        report = format_dcf_scenario_report(dcf)
        assert "内在价值" in report
        assert "敏感性矩阵" in report


class TestValueTrapDetection:
    """价值陷阱识别测试。"""

    def test_roe_decline_detected(self):
        """ROE 持续下降。"""
        stock = {"pe_ttm": 8.0, "total_mcap": 1e10}
        fin = {"roe": 3.0, "roe_prev": 8.0}
        flags = detect_value_traps(stock, fin)
        assert any("ROE" in f for f in flags)

    def test_revenue_decline_detected(self):
        """收入下滑超 10%。"""
        stock = {"pe_ttm": 8.0, "total_mcap": 1e10}
        fin = {"revenue_yoy": -15.0}
        flags = detect_value_traps(stock, fin)
        assert any("收入" in f for f in flags)

    def test_negative_op_cash_flow_detected(self):
        """经营现金流为负 + 净利润为正 = 利润质量差。"""
        stock = {"pe_ttm": 8.0, "total_mcap": 1e10}
        fin = {"op_cash_flow": -1e8, "net_profit": 1e8}
        flags = detect_value_traps(stock, fin)
        assert any("现金流" in f for f in flags)

    def test_high_ar_ratio_detected(self):
        """应收/收入过高。"""
        stock = {"pe_ttm": 8.0, "total_mcap": 1e10}
        fin = {"ar_to_revenue": 80.0}
        flags = detect_value_traps(stock, fin)
        assert any("应收" in f for f in flags)

    def test_small_mcap_detected(self):
        """小市值壳股风险。"""
        stock = {"pe_ttm": 8.0, "total_mcap": 20 * 1e8}
        flags = detect_value_traps(stock, {})
        assert any("壳股" in f for f in flags)

    def test_no_flags_for_healthy_stock(self):
        """健康股票不应有陷阱信号。"""
        stock = {"pe_ttm": 12.0, "total_mcap": 5e10}
        fin = {"roe": 15.0, "revenue_yoy": 10.0, "op_cash_flow": 1e9,
               "net_profit": 5e8, "ar_to_revenue": 10.0}
        flags = detect_value_traps(stock, fin)
        assert len(flags) == 0


class TestScreenUndervalued:
    """综合低估筛选测试。"""

    def test_hit_with_multiple_low_multiples(self):
        """多个倍数同时低估 → 命中。"""
        stock = {"code": "X", "name": "测试", "industry": "银行",
                 "pe_ttm": 5.0, "pb": 0.5, "ps": 0.3, "total_mcap": 5e9}
        fin = {"ev_ebitda": 4.0, "ev_sales": 1.0, "p_cf": 5.0,
               "roe": 12.0, "revenue_yoy": 8.0, "op_cash_flow": 1e9,
               "net_profit": 5e8, "ar_to_revenue": 15.0}
        peers = [
            {"pe_ttm": 15.0, "pb": 1.5, "ps": 2.0, "ev_ebitda": 12.0,
             "ev_sales": 3.0, "p_cf": 14.0},
            {"pe_ttm": 12.0, "pb": 1.2, "ps": 1.5, "ev_ebitda": 10.0,
             "ev_sales": 2.5, "p_cf": 11.0},
            {"pe_ttm": 14.0, "pb": 1.4, "ps": 1.8, "ev_ebitda": 11.0,
             "ev_sales": 2.8, "p_cf": 12.0},
        ]
        result = screen_undervalued_comprehensive(stock, fin, peers=peers)
        assert result is not None
        assert result["score"] >= 50
        assert result["consistency"] >= 2

    def test_excluded_by_value_trap(self):
        """价值陷阱 → 排除。"""
        stock = {"code": "X", "name": "测试", "industry": "银行",
                 "pe_ttm": 5.0, "pb": 0.5, "total_mcap": 20 * 1e8}
        fin = {"roe": 1.0, "roe_prev": 5.0, "revenue_yoy": -15.0}
        peers = [{"pe_ttm": 12.0, "pb": 1.2}] * 5
        result = screen_undervalued_comprehensive(stock, fin, peers=peers, trap_filter=True)
        # 多重陷阱 → 应被排除
        assert result is None


# ============================================================
# 2. sector_relative.py 测试
# ============================================================

class TestSectorStats:
    """板块统计测试。"""

    def test_basic_stats(self):
        """基本统计。"""
        universe = [
            {"code": "1", "industry": "银行", "pe_ttm": 6.0, "pb": 0.7},
            {"code": "2", "industry": "银行", "pe_ttm": 8.0, "pb": 0.9},
            {"code": "3", "industry": "银行", "pe_ttm": 7.0, "pb": 0.8},
            {"code": "4", "industry": "科技", "pe_ttm": 30.0, "pb": 5.0},
            {"code": "5", "industry": "科技", "pe_ttm": 35.0, "pb": 6.0},
        ]
        fin_data = {
            "1": {"roe": 12.0, "revenue_yoy": 5.0},
            "2": {"roe": 10.0, "revenue_yoy": 7.0},
            "3": {"roe": 11.0, "revenue_yoy": 6.0},
            "4": {"roe": 15.0, "revenue_yoy": 25.0},
            "5": {"roe": 18.0, "revenue_yoy": 30.0},
        }
        stats = compute_sector_stats(universe, fin_data=fin_data)
        assert "银行" in stats
        assert "科技" in stats
        assert stats["银行"].avg_pe == pytest.approx(7.0, rel=0.01)
        assert stats["银行"].avg_roe == pytest.approx(11.0, rel=0.01)

    def test_zscore_computation(self):
        """Z-Score 计算。"""
        universe = [
            {"code": "1", "industry": "A", "pe_ttm": 5.0, "pb": 0.5},
            {"code": "2", "industry": "A", "pe_ttm": 6.0, "pb": 0.6},
            {"code": "3", "industry": "B", "pe_ttm": 30.0, "pb": 5.0},
            {"code": "4", "industry": "B", "pe_ttm": 35.0, "pb": 6.0},
        ]
        stats = compute_sector_stats(universe)
        stats = compute_sector_zscores(stats)
        # A 应该 Z < 0（低估），B 应该 Z > 0（高估）
        assert stats["A"].zscore_pe < 0
        assert stats["B"].zscore_pe > 0

    def test_empty_sector_handled(self):
        """空板块处理。"""
        universe = [{"code": "1", "industry": "A", "pe_ttm": 10.0}]
        stats = compute_sector_stats(universe)
        assert "A" in stats


class TestFindUndervalued:
    """板块内低估识别测试。"""

    def test_find_undervalued_stocks(self):
        """找板块内低估。"""
        universe = [
            {"code": "1", "industry": "银行", "pe_ttm": 5.0, "pb": 0.5},
            {"code": "2", "industry": "银行", "pe_ttm": 12.0, "pb": 1.2},
            {"code": "3", "industry": "银行", "pe_ttm": 11.0, "pb": 1.1},
            {"code": "4", "industry": "银行", "pe_ttm": 13.0, "pb": 1.3},
            {"code": "5", "industry": "银行", "pe_ttm": 6.0, "pb": 0.6},
        ]
        result = find_undervalued_in_sectors(universe, z_threshold=-1.0)
        assert "银行" in result
        # 应该至少 1 只（PE=5 的）
        assert len(result["银行"]) >= 1
        # 第一个应该是 PE 最低的
        assert result["银行"][0]["code"] in ("1", "5")

    def test_too_small_sector_skipped(self):
        """板块太小（<3 只）跳过。"""
        universe = [
            {"code": "1", "industry": "A", "pe_ttm": 5.0, "pb": 0.5},
            {"code": "2", "industry": "A", "pe_ttm": 10.0, "pb": 1.0},
        ]
        result = find_undervalued_in_sectors(universe)
        assert "A" not in result


class TestSectorRanking:
    """板块排名测试。"""

    def test_undervaluation_ranking(self):
        """低估榜按 Z 升序。"""
        universe = [
            {"code": "1", "industry": "A", "pe_ttm": 5.0, "pb": 0.5},
            {"code": "2", "industry": "A", "pe_ttm": 6.0, "pb": 0.6},
            {"code": "3", "industry": "B", "pe_ttm": 30.0, "pb": 5.0},
            {"code": "4", "industry": "B", "pe_ttm": 35.0, "pb": 6.0},
        ]
        stats = compute_sector_stats(universe)
        stats = compute_sector_zscores(stats)
        ranking = get_sector_undervaluation_ranking(stats)
        # 第一个应该是 A（低估）
        assert ranking[0].sector == "A"


class TestRotationSignals:
    """板块轮动信号测试。"""

    def test_undervalued_with_good_fundamentals(self):
        """低估 + ROE 高 → 看多。"""
        universe = [
            {"code": "1", "industry": "A", "pe_ttm": 5.0, "pb": 0.5},
            {"code": "2", "industry": "A", "pe_ttm": 6.0, "pb": 0.6},
            {"code": "3", "industry": "B", "pe_ttm": 30.0, "pb": 5.0},
            {"code": "4", "industry": "B", "pe_ttm": 35.0, "pb": 6.0},
        ]
        fin_data = {
            "1": {"roe": 15.0}, "2": {"roe": 12.0},
            "3": {"roe": 5.0}, "4": {"roe": 4.0},
        }
        stats = compute_sector_stats(universe, fin_data=fin_data)
        stats = compute_sector_zscores(stats)
        signals = compute_sector_rotation_signals(stats, fin_data)
        a_sig = next((s for s in signals if s.sector == "A"), None)
        assert a_sig is not None
        # A 低估 + ROE 高 → 看多
        assert "看多" in a_sig.signal


class TestHeatmapData:
    """热力图数据测试。"""

    def test_heatmap_matrix_shape(self):
        """热力图矩阵形状。"""
        universe = [
            {"code": "1", "industry": "A", "pe_ttm": 5.0, "pb": 0.5},
            {"code": "2", "industry": "A", "pe_ttm": 6.0, "pb": 0.6},
            {"code": "3", "industry": "B", "pe_ttm": 30.0, "pb": 5.0},
            {"code": "4", "industry": "B", "pe_ttm": 35.0, "pb": 6.0},
        ]
        stats = compute_sector_stats(universe)
        stats = compute_sector_zscores(stats)
        matrix, rows, cols = build_sector_heatmap_data(stats)
        assert len(rows) <= 10
        assert cols == ["PE Z-Score", "PB Z-Score", "综合 Z-Score"]
        assert len(matrix) == len(rows)
        for row in matrix:
            assert len(row) == 3


class TestFullSectorAnalysis:
    """综合板块分析测试。"""

    def test_full_analysis_returns_all(self):
        """综合分析返回所有字段。"""
        universe = [
            {"code": "1", "industry": "银行", "pe_ttm": 5.0, "pb": 0.5},
            {"code": "2", "industry": "银行", "pe_ttm": 6.0, "pb": 0.6},
            {"code": "3", "industry": "银行", "pe_ttm": 7.0, "pb": 0.7},
            {"code": "4", "industry": "科技", "pe_ttm": 30.0, "pb": 5.0},
            {"code": "5", "industry": "科技", "pe_ttm": 35.0, "pb": 6.0},
        ]
        result = full_sector_analysis(universe)
        assert "sector_stats" in result
        assert "undervaluation_ranking" in result
        assert "overvaluation_ranking" in result
        assert "undervalued_stocks" in result
        assert "rotation_signals" in result
        assert "heatmap_data" in result


# ============================================================
# 3. reports/base.py 测试
# ============================================================

class TestBaseUtils:
    """报告基础工具测试。"""

    def test_safe_filename_strips_invalid_chars(self):
        """清理非法字符。"""
        # 9 个非法字符被替换为下划线
        assert safe_filename('test<>:"/\\|?*.xlsx') == "test_________.xlsx"
        assert safe_filename("测试 文件名.xlsx") == "测试_文件名.xlsx"
        assert safe_filename("") == "untitled"

    def test_safe_filename_truncates_long(self):
        """超长截断。"""
        long_name = "x" * 200
        result = safe_filename(long_name, max_len=50)
        assert len(result) == 50

    def test_truncate_text(self):
        """文本截断。"""
        assert truncate_text("short", 10) == "short"
        long = "x" * 100
        result = truncate_text(long, 10)
        assert len(result) == 10
        assert result.endswith("...")
        # 验证内容是 7 个 x + 3 个 .
        assert result == "xxxxxxx..."

    def test_split_text_into_paragraphs(self):
        """段落拆分。"""
        text = "第一句。第二句！第三句；" * 20  # 多个句子
        paragraphs = split_text_into_paragraphs(text, max_chars_per_para=50)
        assert len(paragraphs) > 1
        for p in paragraphs:
            assert len(p) <= 60  # 允许少许超出

    def test_score_color(self):
        """评分颜色映射。"""
        assert score_color(80) == "00B050"   # 绿
        assert score_color(50) == "FFC000"   # 黄
        assert score_color(20) == "FF0000"   # 红

    def test_confidence_color(self):
        """确定性等级颜色。"""
        assert confidence_color("very_high") == "00B050"
        assert confidence_color("high") == "92D050"
        assert confidence_color("medium") == "FFC000"
        assert confidence_color("low") == "C0C0C0"

    def test_summarize_results_empty(self):
        """空结果摘要。"""
        s = summarize_results([])
        assert s["total_hits"] == 0
        assert s["top_score"] == 0
        assert s["industries_count"] == 0

    def test_summarize_results_with_data(self):
        """有数据摘要。"""
        results = [
            {"code": "1", "industry": "银行", "score": 80, "strategy_id": 1},
            {"code": "2", "industry": "科技", "score": 60, "strategy_id": 2},
            {"code": "3", "industry": "银行", "score": 70, "strategy_id": 1},
        ]
        s = summarize_results(results)
        assert s["total_hits"] == 3
        assert s["top_score"] == 80
        assert s["industries_count"] == 2

    def test_detect_cn_font_returns_string_or_none(self):
        """字体检测返回字符串或 None。"""
        cn = detect_cn_font()
        assert cn is None or isinstance(cn, str)


# ============================================================
# 4. reports/chart_builder.py 测试
# ============================================================

class TestChartBuilder:
    """图表生成器测试。"""

    def test_setup_matplotlib_safe_to_call_multiple_times(self):
        """多次调用 setup_matplotlib 安全。"""
        info1 = setup_matplotlib()
        info2 = setup_matplotlib()
        assert "cn_font" in info1
        assert "cn_font" in info2

    def test_chart_valuation_bar_with_data(self, tmp_path):
        """估值柱状图有数据时生成 PNG。"""
        results = [
            {"code": f"{i:06d}", "name": f"股票{i}", "industry": "银行", "score": 80 - i * 3}
            for i in range(10)
        ]
        path = chart_valuation_bar(results, tmp_path, filename="test_bar")
        assert Path(path).exists()
        assert Path(path).suffix == ".png"

    def test_chart_valuation_bar_empty_data(self, tmp_path):
        """空数据返回占位图。"""
        path = chart_valuation_bar([], tmp_path, filename="test_empty")
        assert Path(path).exists()

    def test_chart_sector_deviation(self, tmp_path):
        """板块 Z-Score 图。"""
        sector_stats = [
            {"sector": "银行", "avg_zscore": -1.5, "stock_count": 10},
            {"sector": "科技", "avg_zscore": 1.2, "stock_count": 15},
        ]
        path = chart_sector_deviation(sector_stats, tmp_path)
        assert Path(path).exists()

    def test_chart_pe_distribution(self, tmp_path):
        """PE 分布图。"""
        pe_values = [5.0, 8.0, 12.0, 15.0, 20.0, 25.0, 30.0]
        path = chart_pe_distribution(pe_values, tmp_path)
        assert Path(path).exists()

    def test_chart_pe_distribution_empty(self, tmp_path):
        """空 PE 数据 → 占位图。"""
        path = chart_pe_distribution([], tmp_path)
        assert Path(path).exists()

    def test_chart_sector_heatmap(self, tmp_path):
        """板块热力图。"""
        matrix = [[-1.5, -1.0, -1.2], [0.5, 1.0, 0.8]]
        path = chart_sector_heatmap(matrix, ["银行", "科技"],
                                      ["PE", "PB", "综合"], tmp_path)
        assert Path(path).exists()

    def test_chart_strategy_pie(self, tmp_path):
        """策略饼图。"""
        by_strat = {"策略1": 30, "策略2": 20, "策略3": 10}
        path = chart_strategy_pie(by_strat, tmp_path)
        assert Path(path).exists()


# ============================================================
# 5. reports/excel_reporter.py 测试
# ============================================================

class TestExcelReporter:
    """Excel 报告生成器测试。"""

    def test_basic_excel_build(self, tmp_path):
        """基本 Excel 构建。"""
        pytest.importorskip("openpyxl")
        from reports_excel_reporter import ExcelReporter

        results = [
            {"code": "000001", "name": "测试银行", "industry": "银行",
             "strategy_id": 1, "strategy_name": "绝对低估", "score": 75,
             "reason": "PE=5 历史最低", "detail": {"pe_ttm": 5.0, "pb": 0.6, "roe": 12.0, "growth": 8.0}},
            {"code": "000002", "name": "测试科技", "industry": "科技",
             "strategy_id": 2, "strategy_name": "相对低估", "score": 65,
             "reason": "板块内百分位低", "detail": {"pe_ttm": 20.0, "pb": 2.0, "roe": 15.0, "growth": 25.0}},
        ]
        analyses = [
            {"code": "000001", "name": "测试银行", "industry": "银行",
             "deviation": {
                 "composite_score": 75.0, "dcf_deviation": 50.0, "peg_deviation": 30.0,
                 "relative_pe_deviation": 80.0, "relative_pb_deviation": 70.0,
                 "historical_pe_deviation": 90.0, "historical_pb_deviation": 80.0,
                 "historical_mcap_deviation": 60.0, "pe_zscore": -1.8,
                 "pb_zscore": -1.5, "pe_zscore_deviation": 60.0,
                 "pb_zscore_deviation": 50.0, "ev_ebitda_deviation": 40.0,
                 "trigger_chain": ["PE 百分位低", "历史 PE 深低估"],
             },
             "risk": {
                 "risk_level": "low", "total_risk": 25.0,
                 "valuation_risk": 30, "financial_risk": 20,
                 "liquidity_risk": 15, "governance_risk": 10,
                 "risk_factors": [],
             }},
        ]
        confidence = {"by_level": {"very_high": 1, "high": 1, "medium": 0, "low": 0},
                       "scores": [{"code": "000001", "name": "测试银行",
                                    "confidence_level": "very_high", "total_score": 85,
                                    "hit_count": 3, "deviation_strength": 75,
                                    "consistency_score": 0.8, "factors": ["低估", "低风险"]}]}

        reporter = ExcelReporter()
        out = reporter.build(
            results, analyses=analyses, confidence=confidence,
            output_path=tmp_path / "test.xlsx",
            universe_size=100,
            include_charts=False,
        )
        assert Path(out).exists()
        assert Path(out).stat().st_size > 1000  # 至少 1KB

    def test_excel_handles_empty_results(self, tmp_path):
        """空结果也能生成 Excel。"""
        pytest.importorskip("openpyxl")
        from reports_excel_reporter import ExcelReporter
        reporter = ExcelReporter()
        out = reporter.build(
            results=[],
            output_path=tmp_path / "empty.xlsx",
            universe_size=0,
            include_charts=False,
        )
        assert Path(out).exists()


# ============================================================
# 6. reports/word_reporter.py 测试
# ============================================================

class TestWordReporter:
    """Word 报告生成器测试。"""

    def test_word_build(self, tmp_path):
        """Word 报告生成。"""
        docx = pytest.importorskip("docx")
        from reports_word_reporter import WordReporter

        results = [
            {"code": "000001", "name": "测试银行", "industry": "银行",
             "strategy_id": 1, "strategy_name": "绝对低估", "score": 75,
             "reason": "PE 处于历史低位",
             "detail": {"pe_ttm": 5.0, "pb": 0.6, "roe": 12.0, "growth": 8.0}},
        ]
        reporter = WordReporter()
        if not reporter._available:
            pytest.skip("python-docx 未安装")
        out = reporter.build(
            results,
            output_path=tmp_path / "test.docx",
            universe_size=100,
            include_charts=False,
        )
        assert Path(out).exists()
        assert Path(out).stat().st_size > 5000  # 至少 5KB（Word 文档基本结构）


# ============================================================
# 7. reports/ppt_reporter.py 测试
# ============================================================

class TestPPTReporter:
    """PPT 报告生成器测试。"""

    def test_ppt_build(self, tmp_path):
        """PPT 报告生成。"""
        pptx = pytest.importorskip("pptx")
        from reports_ppt_reporter import PPTReporter

        results = [
            {"code": "000001", "name": "测试银行", "industry": "银行",
             "strategy_id": 1, "strategy_name": "绝对低估", "score": 75,
             "reason": "PE 处于历史低位",
             "detail": {"pe_ttm": 5.0, "pb": 0.6, "roe": 12.0, "growth": 8.0}},
            {"code": "000002", "name": "测试科技", "industry": "科技",
             "strategy_id": 2, "strategy_name": "相对低估", "score": 65,
             "reason": "板块内百分位低",
             "detail": {"pe_ttm": 20.0, "pb": 2.0, "roe": 15.0, "growth": 25.0}},
        ]
        analyses = [
            {"code": "000001", "name": "测试银行", "industry": "银行",
             "deviation": {
                 "composite_score": 75.0, "dcf_deviation": 50.0,
                 "pe_zscore": -1.5, "pb_zscore": -1.0,
                 "trigger_chain": ["测试触发"],
             },
             "risk": {"risk_level": "low", "total_risk": 25}},
        ]

        reporter = PPTReporter()
        if not reporter._available:
            pytest.skip("python-pptx 未安装")
        out = reporter.build(
            results,
            analyses=analyses,
            output_path=tmp_path / "test.pptx",
            universe_size=100,
            include_charts=False,
        )
        assert Path(out).exists()
        assert Path(out).stat().st_size > 5000

    def test_ppt_empty_results(self, tmp_path):
        """空结果 PPT。"""
        pytest.importorskip("pptx")
        from reports_ppt_reporter import PPTReporter
        reporter = PPTReporter()
        if not reporter._available:
            pytest.skip("python-pptx 未安装")
        out = reporter.build(
            results=[],
            output_path=tmp_path / "empty.pptx",
            universe_size=0,
            include_charts=False,
        )
        assert Path(out).exists()


# ============================================================
# 8. 集成测试
# ============================================================

class TestIntegration:
    """集成测试。"""

    def test_undervalued_then_sector(self):
        """低估识别 → 板块偏离 完整流程。

        v2.1 修正：原测试数据 peers 仅 2 只（< 板块对比 min_peers=3）且
        无 ev_ebitda，导致多倍数估值零信号、composite=0 而返回 None。
        补充第 3 只银行 peer + ev_ebitda 字段，使 ≥2 个倍数信号可触发。
        """
        # 1. 构造模拟数据
        universe = [
            {"code": "1", "industry": "银行", "pe_ttm": 5.0, "pb": 0.5,
             "name": "银行A", "total_mcap": 1e10},
            {"code": "2", "industry": "银行", "pe_ttm": 12.0, "pb": 1.2,
             "name": "银行B", "total_mcap": 2e10},
            {"code": "3", "industry": "银行", "pe_ttm": 11.0, "pb": 1.1,
             "name": "银行C", "total_mcap": 1.5e10},
            {"code": "6", "industry": "银行", "pe_ttm": 8.0, "pb": 0.8,
             "name": "银行D", "total_mcap": 1.2e10},
            {"code": "4", "industry": "科技", "pe_ttm": 30.0, "pb": 5.0,
             "name": "科技A", "total_mcap": 5e10},
            {"code": "5", "industry": "科技", "pe_ttm": 35.0, "pb": 6.0,
             "name": "科技B", "total_mcap": 6e10},
        ]
        fin_data = {
            "1": {"roe": 15.0, "revenue_yoy": 8.0, "op_cash_flow": 1e9,
                  "net_profit": 5e8, "ar_to_revenue": 10.0, "ev_ebitda": 5.0},
            "2": {"roe": 10.0, "revenue_yoy": 5.0, "ev_ebitda": 9.0},
            "3": {"roe": 12.0, "revenue_yoy": 7.0, "ev_ebitda": 8.0},
            "6": {"roe": 11.0, "revenue_yoy": 6.0, "ev_ebitda": 6.0},
            "4": {"roe": 18.0, "revenue_yoy": 25.0},
            "5": {"roe": 16.0, "revenue_yoy": 20.0},
        }
        # 2. 银行板块低估 → 银行A 应被识别为深低估
        industry_groups: dict = {}
        for s in universe:
            industry_groups.setdefault(s["industry"], []).append(s)

        # 3. 对银行A 做低估识别
        bank_a = universe[0]
        peers = [dict(s) for s in industry_groups["银行"] if s["code"] != "1"]
        # 把 fin_data 的 ev_ebitda 合并进 peer 数据（与真实流程一致：估值倍数来自财务数据）
        for p in peers:
            p["ev_ebitda"] = fin_data.get(p["code"], {}).get("ev_ebitda", 0)
        result = screen_undervalued_comprehensive(
            bank_a, fin_data["1"], peers=peers, trap_filter=True,
        )
        assert result is not None
        assert result["score"] >= 50

        # 4. 板块分析
        sector_result = full_sector_analysis(universe, fin_data=fin_data)
        assert len(sector_result["undervaluation_ranking"]) >= 1
        # 银行板块应该 Z < 0（低估）
        bank_stats = sector_result["sector_stats"]["银行"]
        assert bank_stats.zscore_avg < 0
