#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2.2 测试套件：组合聚合 + 数据质量 + 回测 + HTML 报告 + 并行扫描 + JSON/CSV。

覆盖：
1. portfolio_aggregator.py — HHI/集中度/加权偏离/健康度/行业分布对比
2. data_quality.py — 完整性/时效性/一致性/等级/批量
3. backtest.py — 信号判定/前瞻收益/胜率/回撤/Sharpe/多股聚合
4. html_reporter.py — HTML 结构/图表数据/转义/表格
5. daily_scan.py — 并行扫描一致性（==串行）/JSON 落盘/CSV 导出/BUG-033 修复
6. 端到端 — demo 含四件套 + 组合 + 质量
"""
from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = TESTS_DIR.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import data_fetcher
import daily_scan
from strategies_backtest import BacktestResult
from strategies_backtest import backtest_all_strategies
from strategies_backtest import backtest_multi_stock
from strategies_backtest import backtest_stock_history
from strategies_backtest import format_backtest_report
from utils_data_quality import DataQualitySignal
from utils_data_quality import evaluate_all_data_quality
from utils_data_quality import evaluate_data_quality
from utils_data_quality import format_quality_summary_text
from utils_portfolio_aggregator import PortfolioSummary
from utils_portfolio_aggregator import aggregate_portfolio
from utils_portfolio_aggregator import classify_concentration
from utils_portfolio_aggregator import compare_industry_distribution
from utils_portfolio_aggregator import compute_hhi
from utils_portfolio_aggregator import format_portfolio_summary_text


# ============================================================
# A. portfolio_aggregator.py 测试
# ============================================================

class TestComputeHHI:
    """HHI 指数计算。"""

    def test_single_industry(self):
        """单行业 → HHI=10000。"""
        assert compute_hhi({"银行": 10}) == pytest.approx(10000.0)

    def test_two_equal(self):
        """两行业均分 → HHI=5000。"""
        assert compute_hhi({"A": 5, "B": 5}) == pytest.approx(5000.0)

    def test_three_equal(self):
        """三行业均分 → HHI≈3333。"""
        assert compute_hhi({"A": 3, "B": 3, "C": 3}) == pytest.approx(3333.33, abs=0.1)

    def test_many_diversified(self):
        """10 行业均分 → HHI=1000（分散）。"""
        dist = {f"S{i}": 1 for i in range(10)}
        assert compute_hhi(dist) == pytest.approx(1000.0)

    def test_empty(self):
        """空分布 → 0。"""
        assert compute_hhi({}) == 0.0

    def test_zero_total(self):
        """全零 → 0。"""
        assert compute_hhi({"A": 0, "B": 0}) == 0.0


class TestClassifyConcentration:
    """集中度标签。"""

    def test_high(self):
        assert classify_concentration(3000) == "高度集中"

    def test_medium(self):
        assert classify_concentration(2000) == "中度集中"

    def test_low(self):
        assert classify_concentration(1000) == "分散"

    def test_zero(self):
        assert classify_concentration(0) == "无数据"


class TestAggregatePortfolio:
    """组合聚合综合。"""

    def _sample_results(self):
        return [
            {
                "code": "600519", "name": "贵州茅台", "industry": "白酒",
                "strategy_id": 1, "score": 80,
                "detail": {"pe_ttm": 25.0, "pb": 8.0, "roe": 27.0},
                "total_mcap": 1.82e12,
            },
            {
                "code": "000858", "name": "五粮液", "industry": "白酒",
                "strategy_id": 3, "score": 70,
                "detail": {"pe_ttm": 18.0, "pb": 4.0, "roe": 22.0},
                "total_mcap": 5.6e11,
            },
            {
                "code": "600036", "name": "招商银行", "industry": "银行",
                "strategy_id": 6, "score": 90,
                "detail": {"pe_ttm": 6.0, "pb": 0.9, "roe": 15.0},
                "total_mcap": 9.0e11,
            },
        ]

    def _sample_analyses(self):
        return [
            {
                "code": "600519", "deviation": {"composite_score": 80.0},
                "risk": {"total_risk": 10.0, "risk_level": "low"},
                "quant": {"smart_money_score": 75.0},
            },
            {
                "code": "000858", "deviation": {"composite_score": 70.0},
                "risk": {"total_risk": 20.0, "risk_level": "medium"},
                "quant": {"smart_money_score": 60.0},
            },
            {
                "code": "600036", "deviation": {"composite_score": 90.0},
                "risk": {"total_risk": 15.0, "risk_level": "low"},
                "quant": {"smart_money_score": 80.0},
            },
        ]

    def test_empty_results(self):
        """空结果 → 健康度=无信号。"""
        p = aggregate_portfolio([])
        assert p.health_level == "无信号"
        assert p.total_hits == 0
        assert "无命中信号" in p.notes

    def test_basic_stats(self):
        """基础统计字段。"""
        p = aggregate_portfolio(self._sample_results(), self._sample_analyses())
        assert p.total_hits == 3
        assert p.unique_codes == 3
        assert p.unique_industries == 2
        assert p.industry_distribution == {"白酒": 2, "银行": 1}

    def test_hhi_two_industries(self):
        """两行业 2:1 → HHI = (2/3*100)² + (1/3*100)² ≈ 5555。"""
        p = aggregate_portfolio(self._sample_results())
        assert p.hhi_index == pytest.approx(5555.56, abs=0.1)
        assert p.concentration_level == "高度集中"

    def test_weighted_composite(self):
        """市值加权综合偏离度。"""
        p = aggregate_portfolio(self._sample_results(), self._sample_analyses())
        # 期望 = (80*1.82e12 + 70*5.6e11 + 90*9e11) / (1.82e12+5.6e11+9e11)
        w = (80 * 1.82e12 + 70 * 5.6e11 + 90 * 9e11) / (1.82e12 + 5.6e11 + 9e11)
        assert p.weighted_composite_score == pytest.approx(w, abs=0.1)
        # 平均
        assert p.avg_composite_score == pytest.approx(80.0, abs=0.1)

    def test_weighted_risk(self):
        """加权风险评分。"""
        p = aggregate_portfolio(self._sample_results(), self._sample_analyses())
        w = (10 * 1.82e12 + 20 * 5.6e11 + 15 * 9e11) / (1.82e12 + 5.6e11 + 9e11)
        assert p.weighted_risk_score == pytest.approx(w, abs=0.1)

    def test_smart_money(self):
        """聪明钱聚合。"""
        p = aggregate_portfolio(self._sample_results(), self._sample_analyses())
        assert p.smart_money_avg == pytest.approx((75 + 60 + 80) / 3, abs=0.1)
        assert p.smart_money_strong_count == 2  # 75/80 >= 70

    def test_high_risk_count(self):
        """高风险命中计数。"""
        p = aggregate_portfolio(self._sample_results(), self._sample_analyses())
        assert p.high_risk_count == 0

    def test_alerts_concentration(self):
        """高度集中 → 触发警示。"""
        p = aggregate_portfolio(self._sample_results(), self._sample_analyses())
        assert any("集中" in a for a in p.alerts)

    def test_health_level(self):
        """健康度等级在合理范围。"""
        p = aggregate_portfolio(self._sample_results(), self._sample_analyses())
        assert p.health_level in ("优", "良", "中", "差")
        assert 0 <= p.health_score <= 100

    def test_negative_roe_alert(self):
        """亏损公司触发警示。"""
        results = [{
            "code": "X", "name": "X", "industry": "A",
            "strategy_id": 1, "score": 50,
            "detail": {"pe_ttm": 10.0, "pb": 1.0, "roe": -5.0},
        }]
        p = aggregate_portfolio(results)
        assert any("亏损" in a for a in p.alerts)

    def test_quant_suspect_count(self):
        """资金面存疑计数。"""
        results = [{
            "code": "X", "name": "X", "industry": "A",
            "strategy_id": 1, "score": 50,
            "detail": {"pe_ttm": 10.0, "pb": 1.0, "roe": 10.0},
        }]
        analyses = [{
            "code": "X",
            "deviation": {"composite_score": 60.0, "quant_suspect": True},
            "risk": {"total_risk": 5.0, "risk_level": "low"},
            "quant": {"smart_money_score": 20.0},
        }]
        p = aggregate_portfolio(results, analyses)
        assert p.outflow_suspect_count == 1

    def test_to_dict(self):
        """to_dict 可序列化。"""
        p = aggregate_portfolio(self._sample_results(), self._sample_analyses())
        d = p.to_dict()
        assert isinstance(d, dict)
        assert "hhi_index" in d and "health_level" in d and "alerts" in d
        json.dumps(d)  # 可 JSON 序列化

    def test_format_text(self):
        """文本摘要非空。"""
        p = aggregate_portfolio(self._sample_results(), self._sample_analyses())
        text = format_portfolio_summary_text(p)
        assert "组合命中总数" in text
        assert "组合健康度" in text


class TestCompareIndustry:
    """行业分布对比。"""

    def test_no_universe(self):
        """无全市场数据时仅返回组合占比。"""
        out = compare_industry_distribution({"A": 2, "B": 1})
        assert out["portfolio_pct"] == {"A": 66.67, "B": 33.33}
        assert out["market_pct"] == {}

    def test_with_universe(self):
        """与全市场对比，超配/低配计算。"""
        universe = [
            {"code": "1", "industry": "A"},
            {"code": "2", "industry": "A"},
            {"code": "3", "industry": "B"},
            {"code": "4", "industry": "C"},
        ]
        out = compare_industry_distribution({"A": 2, "B": 1}, universe)
        # 组合: A 66.7%, B 33.3%；市场: A 50%, B 25%, C 25%
        assert out["market_pct"]["C"] == 25.0
        assert out["overweight"]["A"] == pytest.approx(16.67, abs=0.1)
        assert out["underweight"]["C"] == pytest.approx(-25.0, abs=0.1)

    def test_empty(self):
        """空输入安全。"""
        assert compare_industry_distribution({}) == {
            "portfolio_pct": {}, "market_pct": {},
            "overweight": {}, "underweight": {},
        }


# ============================================================
# B. data_quality.py 测试
# ============================================================

class TestEvaluateDataQuality:
    """单股数据质量评估。"""

    def _good_stock(self):
        return {
            "price": 10.0, "pe_ttm": 15.0, "pb": 1.5, "total_mcap": 1e10,
        }

    def _good_fin(self):
        return {
            "roe": 12.0, "revenue_yoy": 8.0, "net_margin": 10.0,
            "div_yield": 3.0, "gross_margin": 30.0, "net_profit": 1e9,
            "revenue": 1e10, "debt_ratio": 40.0,
            "report_date": "2026-06-30",
        }

    def test_complete_data_grade_a(self):
        """完整数据 → A 级。"""
        sig = evaluate_data_quality(
            "600000", self._good_stock(), self._good_fin(),
            history=[{"pe": 15}], notices=[{"title": "x"}], name="测试",
        )
        assert sig.grade == "A"
        assert sig.completeness_score >= 80

    def test_missing_fin_fields(self):
        """财务字段缺失 → 降级。"""
        sig = evaluate_data_quality(
            "600000", self._good_stock(), {"roe": 12.0}, name="测试",
        )
        assert sig.fin_fields_present < 8
        assert any("缺失" in w for w in sig.warnings)

    def test_no_history_warning(self):
        """无历史序列 → 警告。"""
        sig = evaluate_data_quality(
            "600000", self._good_stock(), self._good_fin(), name="测试",
        )
        assert any("历史" in w for w in sig.warnings)

    def test_stale_report(self):
        """财报过旧 → 时效分低。"""
        from datetime import datetime
        from datetime import timedelta
        old_date = (datetime.now() - timedelta(days=500)).strftime("%Y-%m-%d")
        fin = dict(self._good_fin())
        fin["report_date"] = old_date
        sig = evaluate_data_quality("600000", self._good_stock(), fin, name="测试")
        assert sig.days_since_report > 365
        assert sig.freshness_score < 50

    def test_inconsistency_pe_positive_roe_negative(self):
        """PE>0 且 ROE<0 → 一致性扣分。"""
        stock = dict(self._good_stock())
        stock["pe_ttm"] = 15.0
        fin = dict(self._good_fin())
        fin["roe"] = -5.0
        sig = evaluate_data_quality("600000", stock, fin, name="测试")
        assert any("PE" in i for i in sig.inconsistencies)
        assert sig.consistency_score < 100

    def test_to_dict(self):
        """to_dict 完整。"""
        sig = evaluate_data_quality("600000", self._good_stock(), self._good_fin())
        d = sig.to_dict()
        for k in ("grade", "overall_score", "completeness_score",
                  "freshness_score", "consistency_score", "warnings"):
            assert k in d

    def test_grade_bounds(self):
        """等级映射在 0-100 内。"""
        sig = evaluate_data_quality("600000", self._good_stock(), self._good_fin())
        assert 0 <= sig.overall_score <= 100


class TestEvaluateAllDataQuality:
    """批量数据质量评估。"""

    def test_batch(self):
        """批量聚合。"""
        results = [
            {"code": "A", "name": "甲", "industry": "X",
             "detail": {"pe_ttm": 10.0, "pb": 1.0, "roe": 15.0}},
            {"code": "B", "name": "乙", "industry": "Y",
             "detail": {"pe_ttm": 5.0, "pb": 0.5, "roe": 20.0}},
        ]
        fin_map = {
            "A": {"roe": 15.0, "revenue_yoy": 5.0, "net_margin": 8.0,
                  "div_yield": 2.0, "gross_margin": 25.0, "net_profit": 1e8,
                  "revenue": 1e9, "debt_ratio": 35.0},
            "B": {"roe": 20.0, "revenue_yoy": 10.0, "net_margin": 12.0,
                  "div_yield": 3.0, "gross_margin": 40.0, "net_profit": 2e8,
                  "revenue": 2e9, "debt_ratio": 30.0},
        }
        q = evaluate_all_data_quality(results, fin_map=fin_map)
        assert q["by_grade"]["A"] == 2
        assert q["avg_score"] >= 80
        assert q["low_quality_codes"] == []

    def test_empty(self):
        """空输入。"""
        q = evaluate_all_data_quality([])
        assert q["signals"] == []
        assert q["avg_score"] == 0

    def test_format_text(self):
        """文本摘要。"""
        results = [{
            "code": "A", "name": "甲", "industry": "X",
            "detail": {"pe_ttm": 10.0, "pb": 1.0, "roe": 15.0},
        }]
        q = evaluate_all_data_quality(results)
        text = format_quality_summary_text(q)
        assert "平均分" in text


# ============================================================
# C. backtest.py 测试
# ============================================================

class TestBacktestSignal:
    """历史分位信号判定（内部函数）。"""

    def test_historical_low_trigger(self):
        """PE 跌至历史最低 10% → 触发策略3。"""
        from strategies_backtest import _strategy_signal
        pe_series = [20, 22, 21, 23, 24, 19, 20, 22, 18, 21]
        # current=10 远低于历史
        assert _strategy_signal(3, 10, 1.0, 1e10,
                                pe_series, [2.0] * 10, [1e10] * 10) is True

    def test_historical_low_not_trigger(self):
        """PE 处于历史高位（且 PB/市值不触发）→ 不触发。"""
        from strategies_backtest import _strategy_signal
        pe_series = [10, 12, 11, 13, 14, 9, 10, 12, 8, 11]
        # PE=30 处于历史高位（100%）；PB=2.0 等于历史中位（50%）；
        # 市值恒定（50%）；均不满足 <10% 分位 → 不触发
        assert _strategy_signal(3, 30, 2.0, 1e10,
                                pe_series, [2.0] * 10, [1e10] * 10) is False

    def test_absolute_low(self):
        """PE < 历史 30% → 策略1 触发。"""
        from strategies_backtest import _strategy_signal
        pe_series = [20, 22, 21, 23, 24, 19, 20, 22, 18, 21]
        assert _strategy_signal(1, 10, 1.0, 1e10,
                                pe_series, [2.0] * 10, [1e10] * 10) is True

    def test_unsupported_strategy(self):
        """策略 2/4/5 不支持回放 → False。"""
        from strategies_backtest import _strategy_signal
        assert _strategy_signal(4, 10, 1.0, 1e10,
                                [20] * 10, [2] * 10, [1e10] * 10) is False

    def test_empty_series(self):
        """空序列安全。"""
        from strategies_backtest import _strategy_signal
        assert _strategy_signal(3, 10, 1.0, 1e10, [], [], []) is False


class TestForwardReturns:
    """前瞻收益计算。"""

    def test_forward_5d(self):
        """5 日后收益。"""
        from strategies_backtest import _forward_returns
        mcap = [100, 105, 110, 95, 108, 112, 120, 115]
        fr = _forward_returns(mcap, 0, horizons=(5,))
        assert fr[5] == pytest.approx((112 - 100) / 100 * 100, abs=0.1)

    def test_beyond_window(self):
        """超出窗口 → 跳过。"""
        from strategies_backtest import _forward_returns
        mcap = [100, 105, 110]
        fr = _forward_returns(mcap, 1, horizons=(5, 20, 60))
        assert fr == {}

    def test_zero_current(self):
        """当前值为 0 → 跳过。"""
        from strategies_backtest import _forward_returns
        fr = _forward_returns([0, 100], 0, horizons=(5,))
        assert fr == {}


class TestBacktestStockHistory:
    """单股回测。"""

    def _history(self):
        # 20 期：PE 从 25 缓慢下降到 15，市值同步
        return {
            "pe_series": [25 - i * 0.5 for i in range(20)],
            "pb_series": [3.0 - i * 0.05 for i in range(20)],
            "mcap_series": [100e8 - i * 1e8 for i in range(20)],
        }

    def test_basic(self):
        """基本回测运行。"""
        r = backtest_stock_history("600000", self._history(), strategy_id=3)
        assert isinstance(r, BacktestResult)
        assert r.total_observations > 0
        assert 0 <= r.hit_rate <= 100
        assert r.hit_count <= r.total_observations

    def test_hit_rate_math(self):
        """命中率 = hit/total。"""
        r = backtest_stock_history("600000", self._history(), strategy_id=1)
        if r.total_observations > 0:
            expected = r.hit_count / r.total_observations * 100
            assert r.hit_rate == pytest.approx(expected, abs=0.01)

    def test_insufficient_history(self):
        """历史不足 → 跳过。"""
        r = backtest_stock_history("600000", {"pe_series": [1, 2], "pb_series": [1, 2],
                                              "mcap_series": [1, 2]}, strategy_id=3)
        assert r.total_observations == 0
        assert any("不足" in n for n in r.notes)

    def test_no_hit(self):
        """永不触发 → 0 命中。"""
        history = {
            "pe_series": [10.0] * 20,
            "pb_series": [1.0] * 20,
            "mcap_series": [100e8] * 20,
        }
        r = backtest_stock_history("600000", history, strategy_id=3)
        # 恒定序列：当前点 == 历史点 → 百分位 50%，不触发
        assert r.hit_count == 0

    def test_list_history(self):
        """list 格式历史也支持。"""
        history = [
            {"pe": 20 + i, "pb": 2.0, "mcap": 1e10 + i * 1e8}
            for i in range(15)
        ]
        r = backtest_stock_history("600000", history, strategy_id=1)
        assert r.total_observations >= 0

    def test_to_dict(self):
        """结果可序列化。"""
        r = backtest_stock_history("600000", self._history(), strategy_id=3)
        d = r.to_dict()
        for k in ("hit_rate", "avg_return_5d", "win_rate_20d",
                  "max_drawdown", "sharpe_approx"):
            assert k in d


class TestBacktestMulti:
    """多股聚合回测。"""

    def test_multi_aggregates(self):
        """多股命中合并。"""
        stocks = [{"code": "A"}, {"code": "B"}]
        history_map = {
            "A": {"pe_series": [20 - i for i in range(15)],
                  "pb_series": [2.0] * 15,
                  "mcap_series": [100e8 - i * 1e8 for i in range(15)]},
            "B": {"pe_series": [30 - i * 1.5 for i in range(15)],
                  "pb_series": [3.0] * 15,
                  "mcap_series": [200e8 - i * 2e8 for i in range(15)]},
        }
        r = backtest_multi_stock(stocks, history_map, strategy_id=3)
        assert r.total_observations >= 2
        assert r.hit_count >= 0

    def test_all_strategies(self):
        """策略对比返回 3 个。"""
        stocks = [{"code": "A"}]
        history_map = {
            "A": {"pe_series": [20 - i for i in range(15)],
                  "pb_series": [2.0] * 15,
                  "mcap_series": [100e8 - i * 1e8 for i in range(15)]},
        }
        results = backtest_all_strategies(stocks, history_map)
        assert len(results) == 3
        sids = {r.strategy_id for r in results}
        assert sids == {1, 3, 6}

    def test_format_report(self):
        """文本报告格式。"""
        r1 = BacktestResult(strategy_name="策略3", strategy_id=3,
                            total_observations=10, hit_count=5, hit_rate=50.0,
                            avg_return_5d=1.0, avg_return_20d=2.0,
                            win_rate_5d=60.0, win_rate_20d=55.0)
        text = format_backtest_report([r1])
        assert "策略3" in text
        assert "50.0%" in text
        assert "不构成投资建议" in text

    def test_max_drawdown(self):
        """最大回撤计算：持续下跌 → 正回撤。"""
        from strategies_backtest import _max_drawdown
        # 逐期 -10% → 累计回撤大于 10%
        dd = _max_drawdown([-10, -10, -10])
        assert dd > 20

    def test_win_rate(self):
        """胜率计算。"""
        from strategies_backtest import _win_rate
        assert _win_rate([1, 2, -1, 3]) == 75.0
        assert _win_rate([]) == 0.0


# ============================================================
# D. html_reporter.py 测试
# ============================================================

class TestHTMLReporter:
    """HTML 报告。"""

    def _results(self):
        return [
            {
                "code": "600519", "name": "贵州茅台", "industry": "白酒",
                "strategy_id": 1, "strategy_name": "绝对估值低估",
                "score": 80.5, "reason": "DCF 内在价值高于市值 30%",
                "detail": {"pe_ttm": 25.0, "pb": 8.0, "roe": 27.0},
                "risk": {"risk_level": "low"},
            },
            {
                "code": "000858", "name": "五粮液", "industry": "白酒",
                "strategy_id": 3, "strategy_name": "历史分位低估",
                "score": 70.0, "reason": "历史 PE 百分位 5%",
                "detail": {"pe_ttm": 18.0, "pb": 4.0, "roe": 22.0},
                "risk": {"risk_level": "medium"},
            },
        ]

    def test_build_writes_file(self, tmp_path):
        """生成 HTML 文件。"""
        from reports_html_reporter import HTMLReporter
        out = tmp_path / "report.html"
        path = HTMLReporter().build(self._results(), output_path=str(out))
        assert Path(path).exists()
        assert out.stat().st_size > 1000

    def test_contains_key_elements(self, tmp_path):
        """关键元素齐全。"""
        from reports_html_reporter import HTMLReporter
        out = tmp_path / "report.html"
        HTMLReporter().build(
            self._results(),
            analyses=[{"code": "600519", "name": "贵州茅台",
                       "deviation": {"composite_score": 80.0}}],
            portfolio={"health_level": "优", "health_score": 90.0,
                       "hhi_index": 5000.0, "concentration_level": "高度集中",
                       "weighted_composite_score": 75.0,
                       "weighted_risk_score": 15.0, "alerts": []},
            quality={"avg_score": 80.0, "by_grade": {"A": 1, "B": 1, "C": 0, "D": 0},
                     "low_quality_codes": []},
            output_path=str(out),
        )
        html_text = out.read_text(encoding="utf-8")
        for token in ("<!DOCTYPE html>", "chartStrategy", "chartHot", "chartTop",
                      "hitTable", "组合摘要", "数据质量", "免责声明",
                      "cdn.jsdelivr.net", "贵州茅台", "五粮液"):
            assert token in html_text, f"缺少: {token}"

    def test_html_escape(self, tmp_path):
        """特殊字符被转义（数据区不出现原始 HTML 标签）。"""
        from reports_html_reporter import HTMLReporter
        results = [{
            "code": "X<1>", "name": "测试&公司", "industry": "A&B",
            "strategy_id": 1, "strategy_name": "绝对估值低估",
            "score": 50.0, "reason": '含 <script> 的文本', "detail": {},
        }]
        out = tmp_path / "escape.html"
        HTMLReporter().build(results, output_path=str(out))
        text = out.read_text(encoding="utf-8")
        # 名称/理由必须被转义
        assert "测试&amp;公司" in text
        assert "&lt;script&gt;" in text
        # 数据区不包含未转义的注入内容
        assert "<script> 的文本" not in text
        assert "X<1>" not in text

    def test_empty_results(self, tmp_path):
        """空结果不崩溃。"""
        from reports_html_reporter import HTMLReporter
        out = tmp_path / "empty.html"
        HTMLReporter().build([], output_path=str(out))
        text = out.read_text(encoding="utf-8")
        assert "暂无命中" in text

    def test_strategy_filter_options(self, tmp_path):
        """策略过滤下拉选项。"""
        from reports_html_reporter import HTMLReporter
        out = tmp_path / "f.html"
        HTMLReporter().build(self._results(), output_path=str(out))
        text = out.read_text(encoding="utf-8")
        assert 'value="1"' in text
        assert 'value="3"' in text


# ============================================================
# E. daily_scan.py 测试（并行 + 落盘 + BUG-033）
# ============================================================

class TestParallelScan:
    """并行扫描一致性。"""

    def _make_args(self, workers, **kwargs):
        params = {
            "demo": True, "strategies": None, "output": None,
            "verbose": False, "report_format": "excel", "no_charts": False,
            "workers": workers, "save_json": False, "save_csv": False,
            "backtest": False, "html_report": False,
        }
        params.update(kwargs)
        return type("Args", (), params)()

    def test_parallel_equals_serial(self, tmp_path):
        """并行结果 == 串行结果（mock 数据）。"""
        out1 = tmp_path / "serial.xlsx"
        out2 = tmp_path / "parallel.xlsx"
        r1 = daily_scan.run(self._make_args(1, output=str(out1)))
        r2 = daily_scan.run(self._make_args(4, output=str(out2)))
        assert r1["hits"] == r2["hits"]
        assert r1["analyses"] == r2["analyses"]
        assert r1["universe_size"] == r2["universe_size"]
        assert r1["portfolio"] == r2["portfolio"]

    def test_parallel_output_file(self, tmp_path):
        """并行模式产出文件。"""
        out = tmp_path / "p.xlsx"
        r = daily_scan.run(self._make_args(4, output=str(out)))
        assert Path(out).exists()
        assert r["hits"] >= 0

    def test_serial_default(self, tmp_path):
        """默认（无 workers 参数）串行可用。"""
        params = {
            "demo": True, "strategies": None, "output": str(tmp_path / "d.xlsx"),
            "verbose": False,
        }
        args = type("Args", (), params)()
        r = daily_scan.run(args)
        assert r["hits"] >= 0


class TestSaveOutputs:
    """JSON / CSV 落盘。"""

    def test_save_json(self, tmp_path):
        """JSON 落盘。"""
        out = tmp_path / "scan.xlsx"
        r = daily_scan.run(type("Args", (), {
            "demo": True, "strategies": None, "output": str(out),
            "verbose": False, "report_format": "excel", "no_charts": True,
            "workers": 1, "save_json": True, "save_csv": False,
            "backtest": False, "html_report": False,
        })())
        json_path = Path(str(out).replace(".xlsx", ".json"))
        assert json_path.exists()
        data = json.loads(json_path.read_text(encoding="utf-8"))
        assert "results" in data and "analyses" in data
        assert "portfolio" in data and "quality" in data

    def test_save_csv(self, tmp_path):
        """CSV 落盘。"""
        out = tmp_path / "scan.xlsx"
        daily_scan.run(type("Args", (), {
            "demo": True, "strategies": None, "output": str(out),
            "verbose": False, "report_format": "excel", "no_charts": True,
            "workers": 1, "save_json": False, "save_csv": True,
            "backtest": False, "html_report": False,
        })())
        csv_path = Path(str(out).replace(".xlsx", ".csv"))
        assert csv_path.exists()
        reader = csv.DictReader(io.StringIO(csv_path.read_text(encoding="utf-8-sig")))
        rows = list(reader)
        assert all("code" in r for r in rows)

    def test_save_backtest(self, tmp_path):
        """回测结果落 JSON。"""
        out = tmp_path / "bt.xlsx"
        r = daily_scan.run(type("Args", (), {
            "demo": True, "strategies": None, "output": str(out),
            "verbose": False, "report_format": "excel", "no_charts": True,
            "workers": 1, "save_json": True, "save_csv": False,
            "backtest": True, "html_report": False,
        })())
        assert r.get("backtest") is not None
        assert len(r["backtest"]) >= 1

    def test_html_report_flag(self, tmp_path):
        """--html-report 额外生成 HTML。"""
        out = tmp_path / "h.xlsx"
        daily_scan.run(type("Args", (), {
            "demo": True, "strategies": None, "output": str(out),
            "verbose": False, "report_format": "excel", "no_charts": True,
            "workers": 1, "save_json": False, "save_csv": False,
            "backtest": False, "html_report": True,
        })())
        html_path = Path(str(out).replace(".xlsx", ".html"))
        assert html_path.exists()


class TestUnitFix033:
    """BUG-033：市值单位统一。"""

    def test_mock_universe_in_yuan(self):
        """mock universe total_mcap 转为元（≥1e9）。"""
        u = data_fetcher.fetch_universe("mock")
        assert u
        for s in u[:5]:
            assert abs(s.get("total_mcap", 0)) >= 1e9, \
                f"{s['code']} total_mcap 未转元: {s.get('total_mcap')}"

    def test_detect_value_traps_no_false_shell(self):
        """大盘股不再被误判为壳股。"""
        from strategies_undervalued_screener import detect_value_traps
        u = data_fetcher.fetch_universe("mock")
        for s in u[:5]:
            stock = dict(s)
            stock["pe_ttm"] = 20.0
            flags = detect_value_traps(stock, {"roe": 20.0})
            assert not any("壳股" in f for f in flags), \
                f"{s['code']} 被误判壳股: {flags}"

    def test_filter_universe_min_mcap_yuan(self):
        """min_total_mcap（亿元）与元口径股票正确比较。"""
        cfg = daily_scan._load_config()
        cfg["universe"]["min_total_mcap"] = 100.0  # 100 亿元
        universe = [
            {"code": "1", "name": "大盘", "total_mcap": 5e11},   # 5000亿 元
            {"code": "2", "name": "小盘", "total_mcap": 1e9},    # 10亿 元
        ]
        filtered = daily_scan._filter_universe(universe, cfg)
        codes = [s["code"] for s in filtered]
        assert "1" in codes
        assert "2" not in codes


# ============================================================
# E2. reports_cli.py 测试（v2.2 扩展）
# ============================================================

class TestReportsCLI:
    """reports_cli 从 JSON 生成四件套。"""

    def _make_json(self, tmp_path, with_extra=True):
        data = {
            "results": [
                {
                    "code": "600519", "name": "贵州茅台", "industry": "白酒",
                    "strategy_id": 1, "strategy_name": "绝对估值低估",
                    "score": 80.0, "reason": "DCF 内在价值高于市值 30%",
                    "detail": {"pe_ttm": 25.0, "pb": 8.0, "roe": 27.0},
                },
            ],
            "analyses": [{
                "code": "600519", "name": "贵州茅台", "industry": "白酒",
                "deviation": {"composite_score": 80.0},
                "risk": {"total_risk": 10.0, "risk_level": "low"},
            }],
            "confidence": {"total": 1, "by_level": {"very_high": 1, "high": 0, "medium": 0, "low": 0}},
            "universe_size": 35,
            "title": "测试报告",
        }
        if with_extra:
            data["portfolio"] = {
                "total_hits": 1, "hhi_index": 10000.0, "concentration_level": "高度集中",
                "weighted_composite_score": 80.0, "weighted_risk_score": 10.0,
                "health_level": "良", "health_score": 70.0, "alerts": [],
            }
            data["quality"] = {
                "avg_score": 80.0, "by_grade": {"A": 1, "B": 0, "C": 0, "D": 0},
                "low_quality_codes": [],
            }
        p = tmp_path / "scan.json"
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return p

    def test_all_formats(self, tmp_path):
        """四件套全部生成。"""
        import subprocess, sys as _sys
        p = self._make_json(tmp_path)
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        code = subprocess.call(
            [_sys.executable, str(SKILL_DIR / "scripts" / "reports_cli.py"),
             "--input", str(p), "--output", str(out_dir),
             "--format", "all", "--html-report", "--no-charts"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        assert code == 0
        for ext in (".xlsx", ".docx", ".pptx", ".html"):
            assert (out_dir / ("scan" + ext)).exists(), f"缺 {ext}"

    def test_excel_has_new_sheets(self, tmp_path):
        """Excel 含组合/质量 sheet（从 JSON 透传）。"""
        import subprocess, sys as _sys
        p = self._make_json(tmp_path)
        out_dir = tmp_path / "out2"
        out_dir.mkdir()
        subprocess.call(
            [_sys.executable, str(SKILL_DIR / "scripts" / "reports_cli.py"),
             "--input", str(p), "--output", str(out_dir),
             "--format", "excel", "--no-charts"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        from openpyxl import load_workbook
        wb = load_workbook(out_dir / "scan.xlsx")
        names = wb.sheetnames
        assert "⑮组合摘要" in names
        assert "⑯数据质量" in names

    def test_missing_input_fails(self, tmp_path):
        """输入不存在 → 返回非 0。"""
        import subprocess, sys as _sys
        code = subprocess.call(
            [_sys.executable, str(SKILL_DIR / "scripts" / "reports_cli.py"),
             "--input", str(tmp_path / "nope.json")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        assert code == 1


# ============================================================
# F. 端到端
# ============================================================

class TestEndToEndV220:
    """v2.2 端到端。"""

    def test_demo_full_pipeline(self, tmp_path):
        """demo 四件套 + 组合 + 质量 + 回测。"""
        from reports_html_reporter import HTMLReporter
        out = tmp_path / "v220.xlsx"
        r = daily_scan.run(type("Args", (), {
            "demo": True, "strategies": None, "output": str(out),
            "verbose": False, "report_format": "all", "no_charts": True,
            "workers": 2, "save_json": True, "save_csv": True,
            "backtest": True, "html_report": True,
        })())

        # 文件产物
        base = str(out).replace(".xlsx", "")
        for ext in (".xlsx", ".docx", ".pptx", ".html", ".json", ".csv"):
            assert Path(base + ext).exists(), f"缺 {ext}"

        # 返回字段
        assert r["portfolio"] is not None
        assert r["quality"] is not None
        assert r["backtest"] is not None
        assert "hhi_index" in r["portfolio"]
        assert "by_grade" in r["quality"]

        # Excel 新 sheet
        from openpyxl import load_workbook
        wb = load_workbook(out)
        names = wb.sheetnames
        assert "⑮组合摘要" in names
        assert "⑯数据质量" in names

    def test_demo_returns_consistent_counts(self):
        """重复运行结果稳定（demo 确定性）。"""
        import tempfile
        d1 = tempfile.mkdtemp()
        d2 = tempfile.mkdtemp()
        r1 = daily_scan.run(type("Args", (), {
            "demo": True, "strategies": None, "output": str(Path(d1) / "a.xlsx"),
            "verbose": False, "report_format": "excel", "no_charts": True,
            "workers": 1, "save_json": False, "save_csv": False,
            "backtest": False, "html_report": False,
        })())
        r2 = daily_scan.run(type("Args", (), {
            "demo": True, "strategies": None, "output": str(Path(d2) / "b.xlsx"),
            "verbose": False, "report_format": "excel", "no_charts": True,
            "workers": 1, "save_json": False, "save_csv": False,
            "backtest": False, "html_report": False,
        })())
        assert r1["hits"] == r2["hits"]
        assert r1["portfolio"]["hhi_index"] == r2["portfolio"]["hhi_index"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
