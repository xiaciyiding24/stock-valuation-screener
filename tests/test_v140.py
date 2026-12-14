#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stock-valuation-screener v1.4 升级测试（test_v140.py）

覆盖 v1.4 新增：
- strategies/etf_discount.py：ETF 折溢价策略（5 类筛选规则）
- strategies/dividend_yield.py：高股息红利策略（5 项指标）
- utils/opportunity_confidence.py：机会确定性评分
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))
sys.path.insert(0, str(SKILL_DIR / "scripts" / "strategies"))
sys.path.insert(0, str(SKILL_DIR / "scripts" / "utils"))

import strategies_etf_discount as etf_discount
import strategies_dividend_yield as dividend_yield
from utils_opportunity_confidence import compute_confidence
from utils_opportunity_confidence import aggregate_confidence
from utils_opportunity_confidence import ConfidenceScore


# ============================================================================
# ETF 折溢价策略测试
# ============================================================================


class TestETFBasic:

    def test_discount_trigger(self):
        """折价率 < -1.0% 触发折价套利。"""
        result = etf_discount.screen({
            "code": "513030", "name": "德国ETF华安",
            "price": 1.936, "iopv": 1.8761, "discount_rate": -3.19,
            "volume": 370921,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        assert len(result) == 1
        assert result[0]["strategy_id"] == 5
        assert result[0]["detail"]["direction"] == "折价"
        assert result[0]["detail"]["discount_rate"] == -3.19

    def test_premium_trigger(self):
        """折价率 > 1.5% 触发溢价套利。"""
        result = etf_discount.screen({
            "code": "513110", "name": "纳指ETF",
            "price": 2.53, "iopv": 2.3104, "discount_rate": 9.5,
            "volume": 486274,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        assert len(result) == 1
        assert result[0]["detail"]["direction"] == "溢价"

    def test_normal_no_trigger(self):
        """正常折价率（-1% ~ 1.5%）不触发。"""
        result = etf_discount.screen({
            "code": "510500", "name": "中证500ETF",
            "price": 6.0, "iopv": 6.05, "discount_rate": -0.83,
            "volume": 500000,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        assert result == []

    def test_low_volume_filtered(self):
        """成交量过低被过滤。"""
        result = etf_discount.screen({
            "code": "513030", "name": "德国ETF",
            "price": 1.936, "iopv": 1.8761, "discount_rate": -3.19,
            "volume": 50000,  # < 100000
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        assert result == []

    def test_currency_etf_excluded(self):
        """货币型 ETF 被排除。"""
        result = etf_discount.screen({
            "code": "511880", "name": "银华日利货币ETF",
            "price": 100.0, "iopv": 100.05, "discount_rate": -1.5,
            "volume": 1000000,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000,
             "exclude_types": ["货币"]})
        assert result == []

    def test_discount_score_higher_than_premium(self):
        """折价套利分数应高于溢价（风险差异）。"""
        discount_result = etf_discount.screen({
            "code": "X", "name": "X", "price": 1, "iopv": 0.95,
            "discount_rate": -5.0, "volume": 500000,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        premium_result = etf_discount.screen({
            "code": "Y", "name": "Y", "price": 1.05, "iopv": 1.0,
            "discount_rate": 5.0, "volume": 500000,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        assert discount_result[0]["score"] > premium_result[0]["score"]

    def test_score_capped_at_100(self):
        """极端折价率也应封顶 100。"""
        result = etf_discount.screen({
            "code": "X", "name": "X", "price": 1, "iopv": 0.7,
            "discount_rate": -30.0, "volume": 1000000,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        assert result[0]["score"] <= 100

    def test_arbitrage_yield_calculation(self):
        """套利空间估算正确。"""
        result = etf_discount.screen({
            "code": "X", "name": "X",
            "price": 1.05, "iopv": 1.0, "discount_rate": -5.0,
            "volume": 500000,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        # 套利 = (1.05 - 1.0) × (10000 / 1.0) = 0.05 × 10000 = 500
        assert result[0]["detail"]["arbitrage_yield_per_10k"] == 500.0

    def test_etf_type_classification(self):
        """ETF 类型自动分类。"""
        assert etf_discount._classify_etf_type("纳指ETF") == "跨境"
        assert etf_discount._classify_etf_type("沪深300ETF") == "宽基"
        assert etf_discount._classify_etf_type("黄金ETF") == "商品"
        assert etf_discount._classify_etf_type("国债ETF") == "债券"
        assert etf_discount._classify_etf_type("货币ETF") == "货币"
        assert etf_discount._classify_etf_type("科技ETF") == "行业"

    def test_safe_float_handles_invalid(self):
        """无效输入安全降级。"""
        assert etf_discount._safe_float(None) == 0.0
        assert etf_discount._safe_float("nan") == 0.0
        assert etf_discount._safe_float("-") == 0.0
        assert etf_discount._safe_float("3.14") == 3.14
        assert etf_discount._safe_float(3.14) == 3.14

    def test_zero_iopv_no_arbitrage_calc(self):
        """IOPV 为 0 时套利估算用百分比法。"""
        result = etf_discount.screen({
            "code": "X", "name": "X", "price": 1, "iopv": 0,
            "discount_rate": -2.0, "volume": 500000,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        # fallback：每万元 × 2% = 200
        assert result[0]["detail"]["arbitrage_yield_per_10k"] == 200.0

    def test_industry_field_uses_etf_type(self):
        """industry 字段使用 etf_type。"""
        result = etf_discount.screen({
            "code": "X", "name": "纳指ETF",
            "price": 2, "iopv": 1.9, "discount_rate": -5.0,
            "volume": 500000,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        assert result[0]["industry"] == "跨境"


class TestETFBoundary:
    """ETF 边界值测试。"""

    def test_discount_exactly_at_threshold(self):
        """折价率恰好 = -1.0%（边界）。"""
        result = etf_discount.screen({
            "code": "X", "name": "X", "price": 1, "iopv": 0.99,
            "discount_rate": -1.0, "volume": 500000,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        # -1.0 <= -1.0 → 触发
        assert len(result) == 1

    def test_premium_exactly_at_threshold(self):
        """溢价率恰好 = 1.5%（边界）。"""
        result = etf_discount.screen({
            "code": "X", "name": "X", "price": 1.015, "iopv": 1.0,
            "discount_rate": 1.5, "volume": 500000,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        # 1.5 >= 1.5 → 触发
        assert len(result) == 1


# ============================================================================
# 高股息红利策略测试
# ============================================================================


class TestDividendYield:

    def _stock(self, **o):
        base = {"code": "601088", "name": "中国神华", "industry": "煤炭",
                "price": 30, "pb": 1.2, "total_mcap": 5000 * 1e8}
        base.update(o)
        return base

    def _fin(self, **o):
        base = {"roe": 18, "revenue_yoy": 5, "profit_yoy": 8,
                "div_yield": 6.5, "div_payout_ratio": 60}
        base.update(o)
        return base

    def _cfg(self):
        return {"min_div_yield": 5.0, "min_roe": 8.0, "max_pb": 5.0,
                "min_revenue_yoy": 0.0, "min_payout_ratio": 10.0}

    def test_all_pass_triggers(self):
        """5 项全满足触发。"""
        result = dividend_yield.screen(
            self._stock(), self._fin(), [], [], self._cfg()
        )
        assert len(result) == 1
        assert result[0]["strategy_id"] == 6
        assert result[0]["strategy_name"] == "高股息红利机会"
        assert result[0]["detail"]["checks_passed"] == 5

    def test_four_pass_triggers(self):
        """4 项满足也触发。"""
        fin = self._fin(revenue_yoy=-2)  # 增长略低
        result = dividend_yield.screen(
            self._stock(), fin, [], [], self._cfg()
        )
        assert len(result) == 1
        assert result[0]["detail"]["checks_passed"] == 4
        assert "正增长" in result[0]["detail"]["checks_failed"]

    def test_three_pass_no_trigger(self):
        """3 项不满足则不触发。"""
        fin = self._fin(revenue_yoy=-2, roe=5)  # 同时不满足 ROE + 增长
        result = dividend_yield.screen(
            self._stock(), fin, [], [], self._cfg()
        )
        assert result == []

    def test_low_div_yield_filtered(self):
        """低股息率被过滤。"""
        fin = self._fin(div_yield=2.0)
        result = dividend_yield.screen(
            self._stock(), fin, [], [], self._cfg()
        )
        assert result == []

    def test_high_pb_filtered(self):
        """高 PB 被过滤。"""
        stock = self._stock(pb=8)
        result = dividend_yield.screen(
            stock, self._fin(), [], [], self._cfg()
        )
        assert result == []

    def test_negative_pb_filtered(self):
        """亏损 PB（负值）被过滤。"""
        stock = self._stock(pb=-1)
        result = dividend_yield.screen(
            stock, self._fin(), [], [], self._cfg()
        )
        assert result == []

    def test_low_roe_filtered(self):
        """低 ROE 被过滤。"""
        fin = self._fin(roe=3)
        result = dividend_yield.screen(
            self._stock(), fin, [], [], self._cfg()
        )
        assert result == []

    def test_low_payout_filtered(self):
        """低分红率 + 低增长 + 触发刚好 3 项 → 不触发。"""
        fin = self._fin(div_payout_ratio=2, revenue_yoy=-5)
        result = dividend_yield.screen(
            self._stock(), fin, [], [], self._cfg()
        )
        assert result == []

    def test_score_with_high_div_yield(self):
        """高股息率得分高。"""
        fin = self._fin(div_yield=10)
        result = dividend_yield.screen(
            self._stock(), fin, [], [], self._cfg()
        )
        # 10 × 5 = 50 分（封顶 40）
        assert result[0]["score"] >= 40

    def test_score_capped_at_100(self):
        """极端高分应封顶 100。"""
        fin = self._fin(div_yield=15, roe=30, div_payout_ratio=90)
        result = dividend_yield.screen(
            self._stock(), fin, [], [], self._cfg()
        )
        assert result[0]["score"] <= 100

    def test_reason_mentions_dividend(self):
        """理由含「股息率」。"""
        result = dividend_yield.screen(
            self._stock(), self._fin(), [], [], self._cfg()
        )
        assert "股息率" in result[0]["reason"]

    def test_reason_mentions_failed_when_any(self):
        """有未满足项时理由含「略低于阈值」。"""
        fin = self._fin(revenue_yoy=-2)
        result = dividend_yield.screen(
            self._stock(), fin, [], [], self._cfg()
        )
        assert "略低于阈值" in result[0]["reason"]

    def test_safe_float_handles_invalid(self):
        """安全转 float。"""
        assert dividend_yield._safe_float(None) == 0.0
        assert dividend_yield._safe_float("nan") == 0.0
        assert dividend_yield._safe_float(0) == 0.0
        assert dividend_yield._safe_float("5.5") == 5.5


# ============================================================================
# 机会确定性评分模块测试
# ============================================================================


class TestOpportunityConfidence:

    def test_no_strategies_returns_zero(self):
        """无策略命中 → 总分 0。"""
        score = compute_confidence("X", "X", [])
        assert score.total_score == 0
        assert score.hit_count == 0
        assert score.confidence_level == "low"

    def test_single_hit_returns_50_base(self):
        """单策略命中 → 基础分 50。"""
        score = compute_confidence("X", "X", [{"strategy_id": 1}])
        # hit_score = 50, deviation = 0, consistency = 0
        # total = 50*0.6 + 0*0.3 + 0*0.1 = 30
        assert score.total_score == 30.0

    def test_two_hits_higher(self):
        """2 个策略命中应高于 1 个。"""
        s1 = compute_confidence("X", "X", [{"strategy_id": 1}])
        s2 = compute_confidence("X", "X", [{"strategy_id": 1}, {"strategy_id": 2}])
        assert s2.total_score > s1.total_score

    def test_three_hits_get_high(self):
        """3 个策略命中 → 接近 high 等级。"""
        score = compute_confidence("X", "X", [
            {"strategy_id": 1}, {"strategy_id": 2}, {"strategy_id": 3}
        ])
        # hit_score = 90, deviation = 0, consistency = 0
        # total = 90*0.6 = 54 → medium
        assert score.total_score >= 50

    def test_with_deviation(self):
        """有 deviation 应提升得分。"""
        deviation = {
            "composite_score": 80,
            "dcf_deviation": 50, "peg_deviation": 50,
            "relative_pe_deviation": 50, "relative_pb_deviation": 50,
            "historical_pe_deviation": 50, "historical_pb_deviation": 50,
            "historical_mcap_deviation": 50,
        }
        score = compute_confidence("X", "X",
                                    [{"strategy_id": 1}, {"strategy_id": 2}],
                                    deviation)
        # hit_score=75, deviation=80, consistency=100
        # total = 75*0.6 + 80*0.3 + 100*0.1 = 45 + 24 + 10 = 79
        assert score.total_score >= 70

    def test_confidence_level_very_high(self):
        """总分 >=80 → very_high。"""
        deviation = {"composite_score": 100, "dcf_deviation": 100,
                     "peg_deviation": 100, "relative_pe_deviation": 100,
                     "relative_pb_deviation": 100,
                     "historical_pe_deviation": 100,
                     "historical_pb_deviation": 100,
                     "historical_mcap_deviation": 100}
        score = compute_confidence("X", "X",
                                    [{"strategy_id": 1}, {"strategy_id": 2},
                                     {"strategy_id": 3}, {"strategy_id": 4}],
                                    deviation)
        assert score.confidence_level in ("very_high", "high")

    def test_confidence_level_thresholds(self):
        """置信度等级阈值。"""
        # 总分 = 0 → low
        s = compute_confidence("X", "X", [])
        assert s.confidence_level == "low"

    def test_consistency_score_partial(self):
        """一致性仅部分维度有信号。"""
        deviation = {"composite_score": 50,
                     "dcf_deviation": 30, "peg_deviation": 0,
                     "relative_pe_deviation": 0, "relative_pb_deviation": 0,
                     "historical_pe_deviation": 0,
                     "historical_pb_deviation": 0,
                     "historical_mcap_deviation": 0}
        score = compute_confidence("X", "X", [{"strategy_id": 1}], deviation)
        # 1/7 维度有信号 → consistency ≈ 14.3
        assert score.consistency_score > 0
        assert score.consistency_score < 50

    def test_to_dict_round_trip(self):
        """to_dict 含所有字段。"""
        score = compute_confidence("X", "X", [{"strategy_id": 1}])
        d = score.to_dict()
        for key in ["code", "name", "total_score", "hit_count",
                    "consistency_score", "deviation_strength",
                    "confidence_level", "factors"]:
            assert key in d


class TestAggregateConfidence:

    def test_aggregate_groups_by_code(self):
        """汇总按 code 聚合。"""
        results = [
            {"code": "X", "name": "X", "strategy_id": 1},
            {"code": "X", "name": "X", "strategy_id": 6},
            {"code": "Y", "name": "Y", "strategy_id": 3},
        ]
        agg = aggregate_confidence(results)
        assert agg["total"] == 2  # 2 个唯一股票

    def test_aggregate_empty(self):
        """空结果。"""
        agg = aggregate_confidence([])
        assert agg["total"] == 0
        assert agg["scores"] == []

    def test_aggregate_sorted_by_score(self):
        """汇总按总分降序。"""
        results = [
            {"code": "X", "name": "X", "strategy_id": 1},
            {"code": "Y", "name": "Y", "strategy_id": 1},
            {"code": "Y", "name": "Y", "strategy_id": 2},
            {"code": "Z", "name": "Z", "strategy_id": 1},
            {"code": "Z", "name": "Z", "strategy_id": 2},
            {"code": "Z", "name": "Z", "strategy_id": 3},
        ]
        agg = aggregate_confidence(results)
        # Z 命中 3 个 → 排第一
        assert agg["scores"][0]["code"] == "Z"

    def test_aggregate_by_level(self):
        """按等级分组统计。"""
        results = [
            {"code": "X", "name": "X", "strategy_id": 1},
        ]
        agg = aggregate_confidence(results)
        # 单命中是 medium 级别
        assert "medium" in agg["by_level"]


# ============================================================================
# BUG 修复回归（v1.4）
# ============================================================================


class TestBugFixesV14:

    def test_bug_25_etf_safe_float(self):
        """BUG-025：ETF 接口字段安全处理。"""
        assert etf_discount._safe_float("nan") == 0.0
        assert etf_discount._safe_float(None) == 0.0

    def test_bug_26_dividend_negative_pb_filtered(self):
        """BUG-026：亏损公司 PB 负值过滤。"""
        stock = {"code": "X", "name": "X", "pb": -1}
        fin = {"roe": 10, "div_yield": 6, "revenue_yoy": 5, "div_payout_ratio": 30}
        cfg = {"min_div_yield": 5.0, "min_roe": 8.0, "max_pb": 5.0,
               "min_revenue_yoy": 0.0, "min_payout_ratio": 10.0}
        assert dividend_yield.screen(stock, fin, [], [], cfg) == []

    def test_bug_27_currency_etf_excluded(self):
        """BUG-027：货币 ETF 自动排除。"""
        assert etf_discount._classify_etf_type("银华日利货币ETF") == "货币"

    def test_bug_28_confidence_with_no_deviation(self):
        """BUG-028：无 deviation 时确定性计算不崩。"""
        score = compute_confidence("X", "X", [{"strategy_id": 1}], None)
        assert score.deviation_strength == 0
        assert score.consistency_score == 0


# ============================================================================
# 集成测试（v1.4）
# ============================================================================


class TestIntegrationV14:

    def test_two_strategies_with_confidence(self):
        """完整链路：ETF 折价 + 高股息 → 确定性评分。"""
        # ETF 折价命中
        etf_result = etf_discount.screen({
            "code": "513030", "name": "德国ETF",
            "price": 1.936, "iopv": 1.8761, "discount_rate": -3.19,
            "volume": 370921,
        }, {"discount_threshold": -1.0, "premium_threshold": 1.5, "min_volume": 100000})
        # 高股息命中（同一只）
        div_result = dividend_yield.screen(
            {"code": "513030", "name": "德国ETF", "industry": "跨境", "pb": 1.0},
            {"div_yield": 5.5, "roe": 12, "revenue_yoy": 8, "div_payout_ratio": 40},
            [], [], {"min_div_yield": 5.0, "min_roe": 8.0, "max_pb": 5.0,
                     "min_revenue_yoy": 0.0, "min_payout_ratio": 10.0}
        )
        strategies = []
        if etf_result:
            strategies.extend(etf_result)
        if div_result:
            strategies.extend(div_result)

        # 计算确定性
        agg = aggregate_confidence(strategies)
        assert agg["total"] == 1
        assert agg["scores"][0]["hit_count"] == 2

    def test_all_six_strategies_importable(self):
        """所有 6 个策略模块可导入。"""
        from strategies_absolute_value import screen as screen_absolute
        from strategies_relative_value import screen as screen_relative
        from strategies_historical_low import screen as screen_historical
        from strategies_event_drive import screen as screen_event
        from strategies_etf_discount import screen as screen_etf
        from strategies_dividend_yield import screen as screen_dividend
        assert callable(screen_absolute)
        assert callable(screen_relative)
        assert callable(screen_historical)
        assert callable(screen_event)
        assert callable(screen_etf)
        assert callable(screen_dividend)

    def test_opportunity_confidence_dataclass(self):
        """ConfidenceScore 数据类导出。"""
        from utils_opportunity_confidence import ConfidenceScore
        s = ConfidenceScore()
        assert hasattr(s, "total_score")
        assert hasattr(s, "hit_count")
        assert hasattr(s, "confidence_level")


class TestV320RiskAwareConfidence:
    """v3.2：确定性评分纳入风险扣分。"""

    def test_high_risk_lowers_confidence(self):
        strategies = [{"strategy_id": 1}, {"strategy_id": 2}]
        base = compute_confidence("X", "X", strategies)
        risky = compute_confidence("X", "X", strategies, risk={"total_risk": 90.0})
        assert risky.total_score < base.total_score
        assert risky.total_score == pytest.approx(base.total_score - 15.0)
        assert any("风险扣分" in f for f in risky.factors)

    def test_low_risk_has_no_penalty(self):
        strategies = [{"strategy_id": 1}]
        base = compute_confidence("X", "X", strategies)
        safe = compute_confidence("X", "X", strategies, risk={"total_risk": 20.0})
        assert safe.total_score == base.total_score

    def test_aggregate_uses_injected_risk(self):
        results = [
            {"code": "600519", "name": "茅台", "strategy_id": 1,
             "risk": {"total_risk": 80.0}},
        ]
        agg = aggregate_confidence(results)
        assert any("风险扣分" in f for f in agg["scores"][0]["factors"])


if __name__ == "__main__":
    pytest.main([__file__, "-v"])