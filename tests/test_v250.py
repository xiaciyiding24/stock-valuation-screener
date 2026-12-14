#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2.5.0 回归测试套件。

聚焦三大增强方向：
- 底部异动监控：底部判定（60日跌幅/市值分位/PB分位）+ 量比/换手率异动
  （绝对阈值 + 截面 robust z-score 双确认）
- 资金监控：连续流入/流出 / 底部吸筹（方向反转）/ 单日大额流入
- 量化算法优化：median/MAD robust z-score + 异动×资金共振加分
"""
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))
sys.path.insert(0, str(SKILL_DIR / "scripts" / "strategies"))

from utils_anomaly_monitor import AnomalyAlert
from utils_anomaly_monitor import robust_zscore
from utils_anomaly_monitor import compute_bottom_score
from utils_anomaly_monitor import detect_volume_anomaly
from utils_anomaly_monitor import detect_bottom_anomalies
from utils_anomaly_monitor import monitor_fund_flow
from utils_anomaly_monitor import full_anomaly_monitor
from utils_anomaly_monitor import format_anomaly_summary_text
from utils_quant_analyzer import analyze_stock_quant


# ============================================================
# 测试数据夹具
# ============================================================

def _stock(code, name, industry="测试", pct_60d=0.0, vr=1.0, tr=2.0, **extra):
    return {
        "code": code, "name": name, "industry": industry,
        "pct_change_60d": pct_60d,
        "volume_ratio": vr, "turnover_rate": tr,
        "total_mcap": 500 * 1e8, "pb": 2.0,
        **extra,
    }


def _history_dict(mcap_series, pb_series, cur_mcap=500 * 1e8, cur_pb=2.0):
    return {
        "periods": len(mcap_series),
        "mcap_series": mcap_series,
        "pb_series": pb_series,
        "current_mcap": cur_mcap,
        "current_pb": cur_pb,
    }


# ============================================================
# 1. 截面 robust z-score（量化算法优化）
# ============================================================

class TestRobustZscore:
    def test_empty_and_single(self):
        assert robust_zscore([]) == []
        assert robust_zscore([3.14]) == [0.0]

    def test_constant_values_all_zero(self):
        assert robust_zscore([2.0, 2.0, 2.0, 2.0]) == [0.0] * 4

    def test_ordering_preserved(self):
        zs = robust_zscore([1.0, 2.0, 3.0, 4.0, 5.0])
        assert zs == sorted(zs)
        assert zs[-1] > 0 > zs[0]

    def test_outlier_robustness(self):
        """极端值不应使多数样本的 z 被压扁到接近 0（median/MAD 稳健性）。"""
        base = [2.0, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6]
        zs = robust_zscore(base + [100.0])
        # 最大样本 z 很大，且非最大样本的 z 依然有可分辨的梯度
        assert zs[-1] > 5
        assert zs[-2] > zs[0]
        assert all(z == z for z in zs)  # 无 NaN


# ============================================================
# 2. 底部判定
# ============================================================

class TestBottomScore:
    def test_deep_drop_low_percentiles_is_bottom(self):
        """60 日深跌 + 市值/PB 历史低分位 → 高底部得分。"""
        stock = _stock("1", "底部股", pct_60d=-35.0, total_mcap=100 * 1e8, pb=1.0)
        history = _history_dict(
            mcap_series=[900e8, 800e8, 700e8, 600e8, 500e8],  # 当前 100亿 远低于全部
            pb_series=[8.0, 7.0, 6.0, 5.0, 4.0],    # 当前 1.0 远低于全部
            cur_mcap=100 * 1e8, cur_pb=1.0)
        score, is_bottom, reasons = compute_bottom_score(stock, history)
        assert score >= 85
        assert is_bottom is True
        assert any("60日" in r for r in reasons)

    def test_high_flying_not_bottom(self):
        """高位强势股不应判为底部。"""
        stock = _stock("2", "强势股", pct_60d=40.0, total_mcap=900 * 1e8, pb=7.5)
        history = _history_dict(
            mcap_series=[500e8, 600e8, 700e8, 800e8], pb_series=[4.0, 5.0, 6.0, 7.0],
            cur_mcap=900 * 1e8, cur_pb=7.5)
        score, is_bottom, _ = compute_bottom_score(stock, history)
        assert score < 40
        assert is_bottom is False

    def test_no_history_still_uses_60d_drop(self):
        """无历史序列时退化为 60 日跌幅单维度。"""
        stock = _stock("3", "无历史", pct_60d=-32.0)
        score, is_bottom, reasons = compute_bottom_score(stock, None)
        assert score == 40.0
        assert is_bottom is True

    def test_missing_stock_returns_zero(self):
        score, is_bottom, reasons = compute_bottom_score(None, None)
        assert score == 0.0
        assert is_bottom is False


# ============================================================
# 3. 量比 / 换手率异动检测
# ============================================================

class TestVolumeAnomaly:
    def test_volume_ratio_only(self):
        t, reasons = detect_volume_anomaly(_stock("1", "A", vr=2.5, tr=3.0))
        assert t == "放量异动"
        assert any("量比" in r for r in reasons)

    def test_strong_volume_ratio_label(self):
        t, reasons = detect_volume_anomaly(_stock("1", "A", vr=3.5, tr=1.0))
        assert t == "放量异动"
        assert any("强异动" in r for r in reasons)

    def test_both_hit(self):
        t, _ = detect_volume_anomaly(_stock("1", "A", vr=2.5, tr=10.0))
        assert t == "放量+换手异动"

    def test_turnover_only(self):
        t, _ = detect_volume_anomaly(_stock("1", "A", vr=1.0, tr=9.0))
        assert t == "换手异动"

    def test_zscore_only_trigger(self):
        """绝对值未达阈值但截面 z 异常也应触发。"""
        t, reasons = detect_volume_anomaly(
            _stock("1", "A", vr=1.8, tr=3.0), vr_z=2.5, tr_z=0.0)
        assert t == "放量异动"
        assert any("截面" in r for r in reasons)

    def test_no_anomaly(self):
        t, reasons = detect_volume_anomaly(_stock("1", "A", vr=1.0, tr=2.0))
        assert t == ""
        assert reasons == []


# ============================================================
# 4. 底部异动全市场扫描
# ============================================================

class TestDetectBottomAnomalies:
    def _universe(self):
        """底部放量股 / 高位放量股 / 底部缩量股 / 正常股。"""
        return [
            _stock("B1", "底部放量", pct_60d=-35.0, vr=3.5, tr=10.0),
            _stock("H1", "高位放量", pct_60d=45.0, vr=3.5, tr=10.0),
            _stock("B2", "底部缩量", pct_60d=-35.0, vr=0.5, tr=0.8),
            _stock("N1", "正常股", pct_60d=-3.0, vr=1.0, tr=2.0),
        ]

    def test_only_bottom_volume_anomaly_detected(self):
        alerts = detect_bottom_anomalies(self._universe())
        codes = [a.code for a in alerts]
        assert "B1" in codes
        assert "H1" not in codes      # 非底部
        assert "B2" not in codes      # 无异动
        assert "N1" not in codes

    def test_alert_fields_and_level(self):
        alerts = detect_bottom_anomalies(self._universe())
        a = next(a for a in alerts if a.code == "B1")
        assert a.is_bottom is True
        assert a.anomaly_type == "放量+换手异动"
        assert a.level in ("强", "中", "弱")
        assert 0 <= a.anomaly_score <= 100
        assert a.reasons
        d = a.to_dict()
        assert d["code"] == "B1" and isinstance(d["vr_zscore"], float)

    def test_history_boosts_bottom_score(self):
        """历史市值/PB 低分位应抬高底部得分与异动分。"""
        uni = self._universe()
        history_map = {
            "B1": _history_dict(
                mcap_series=[900e8, 800e8, 700e8, 600e8],
                pb_series=[8.0, 7.0, 6.0, 5.0],
                cur_mcap=500e8, cur_pb=2.0),
        }
        with_hist = detect_bottom_anomalies(uni, history_map)
        without = detect_bottom_anomalies(uni)
        s_with = next(a.anomaly_score for a in with_hist if a.code == "B1")
        s_wo = next(a.anomaly_score for a in without if a.code == "B1")
        assert s_with > s_wo

    def test_top_n_respected_and_sorted(self):
        uni = [_stock(f"S{i}", f"股{i}", pct_60d=-35.0, vr=3.5, tr=10.0)
               for i in range(30)]
        alerts = detect_bottom_anomalies(uni, cfg={"top_n": 5})
        assert len(alerts) == 5
        scores = [a.anomaly_score for a in alerts]
        assert scores == sorted(scores, reverse=True)

    def test_empty_universe(self):
        assert detect_bottom_anomalies([]) == []
        assert detect_bottom_anomalies(None) == []


# ============================================================
# 5. 资金监控
# ============================================================

class TestFundMonitor:
    def _flow(self, values, start_day=1):
        return [{"date": f"2026-08-{start_day + i:02d}", "main_net_inflow": v}
                for i, v in enumerate(values)]

    def test_bottom_absorption_reversal(self):
        """前期连续流出 → 今日流入 = 底部吸筹（优先级最高）。"""
        fm = monitor_fund_flow("1", self._flow([-1e7, -2e7, -1e7, 3e7]), 500e8)
        assert fm["signal"] == "底部吸筹"
        assert any("流出" in n and "转" in n for n in fm["notes"])

    def test_consecutive_inflow(self):
        fm = monitor_fund_flow("1", self._flow([1e7, 2e7, 3e7]), 500e8)
        assert fm["signal"] == "持续流入"
        assert fm["consecutive_days"] == 3

    def test_consecutive_outflow(self):
        fm = monitor_fund_flow("1", self._flow([-1e7, -2e7, -3e7]), 500e8)
        assert fm["signal"] == "持续流出"
        assert fm["consecutive_days"] == 3

    def test_single_day_big_inflow(self):
        """单日大额流入（占市值 ≥ 0.5%），此前非持续流出。"""
        fm = monitor_fund_flow("1", self._flow([0, 1e8]), 500e8)
        # 1e8 / 500e8 = 0.2% < 0.5% → 中性；加大到 3e8 → 0.6% → 大额
        assert fm["signal"] == "中性"
        fm2 = monitor_fund_flow("1", self._flow([0, 3e8]), 500e8)
        assert fm2["signal"] == "单日大额流入"
        assert fm2["inflow_pct_of_mcap"] == pytest.approx(0.6, abs=1e-4)

    def test_absorption_beats_consecutive(self):
        """反转吸筹优先于持续流入判定。"""
        fm = monitor_fund_flow(
            "1", self._flow([-1e7, -1e7, 1e7, 2e7, 3e7]), 500e8)
        assert fm["signal"] == "持续流入"  # 反转只在「最新日」触发
        fm2 = monitor_fund_flow("1", self._flow([1e7, -1e7, -2e7, 5e7]), 500e8)
        assert fm2["signal"] == "底部吸筹"

    def test_no_data_neutral(self):
        fm = monitor_fund_flow("1", None, 500e8)
        assert fm["signal"] == "中性"
        assert fm["consecutive_days"] == 0

    def test_unordered_dates_sorted_internally(self):
        """乱序传入不影响连续天数判定。"""
        flow = self._flow([1e7, 2e7, 3e7])
        fm = monitor_fund_flow("1", list(reversed(flow)), 500e8)
        assert fm["signal"] == "持续流入"


# ============================================================
# 6. 一站式监控 + 资金共振
# ============================================================

class TestFullAnomalyMonitor:
    def _setup(self):
        uni = [
            _stock("B1", "底部放量", pct_60d=-35.0, vr=3.5, tr=10.0),
            _stock("H1", "高位放量", pct_60d=45.0, vr=3.5, tr=10.0),
        ]
        ff_map = {
            "B1": [{"date": "2026-08-05", "main_net_inflow": -1e7},
                   {"date": "2026-08-06", "main_net_inflow": -2e7},
                   {"date": "2026-08-07", "main_net_inflow": 4e7}],
        }
        return uni, ff_map

    def test_resonance_bonus_applied(self):
        uni, ff_map = self._setup()
        res_wo = full_anomaly_monitor(uni, None, None)
        res_with = full_anomaly_monitor(uni, None, ff_map)
        a_wo = next(a for a in res_wo["alerts"] if a.code == "B1")
        a_with = next(a for a in res_with["alerts"] if a.code == "B1")
        assert a_with.fund_signal == "底部吸筹"
        assert a_with.anomaly_score == pytest.approx(
            min(100.0, a_wo.anomaly_score + 5), abs=1e-6)

    def test_outflow_warning_note(self):
        uni, _ = self._setup()
        ff_map = {
            "B1": [{"date": f"2026-08-{d:02d}", "main_net_inflow": -1e7}
                   for d in (5, 6, 7)],
        }
        res = full_anomaly_monitor(uni, None, ff_map)
        a = next(a for a in res["alerts"] if a.code == "B1")
        assert a.fund_signal == "持续流出"
        assert any("出货" in r for r in a.reasons)

    def test_summary_counts(self):
        uni, ff_map = self._setup()
        res = full_anomaly_monitor(uni, None, ff_map)
        sm = res["summary"]
        assert sm["total"] == len(res["alerts"])
        assert sm["total"] == sm["strong"] + sm["medium"] + sm["weak"]
        assert sm["with_fund_resonance"] >= 1
        assert "B1" in res["fund_monitor"]

    def test_summary_text(self):
        uni, ff_map = self._setup()
        res = full_anomaly_monitor(uni, None, ff_map)
        text = format_anomaly_summary_text(res)
        assert "底部异动监控" in text
        assert "B1" in text
        assert "未检出" in format_anomaly_summary_text(None)


# ============================================================
# 7. 量化信号异动共振（analyze_stock_quant v2.5 扩展）
# ============================================================

class TestQuantAnomalyResonance:
    def test_anomaly_boost_with_inflow(self):
        stock = _stock("1", "A", vr=1.0, tr=2.0)
        ff = [{"date": "2026-08-07", "main_net_inflow": 5e7},
              {"date": "2026-08-08", "main_net_inflow": 8e7}]
        q_base = analyze_stock_quant("1", ff, None, stock=stock)
        q_boost = analyze_stock_quant(
            "1", ff, None, stock=stock, anomaly={"level": "强"})
        assert q_boost.smart_money_score == pytest.approx(
            min(100.0, q_base.smart_money_score + 5), abs=1e-6)
        assert any("v2.5" in n for n in q_boost.notes)

    def test_no_boost_on_outflow(self):
        stock = _stock("1", "A", vr=1.0, tr=2.0)
        ff = [{"date": "2026-08-07", "main_net_inflow": -5e7},
              {"date": "2026-08-08", "main_net_inflow": -8e7}]
        q_base = analyze_stock_quant("1", ff, None, stock=stock)
        q_boost = analyze_stock_quant(
            "1", ff, None, stock=stock, anomaly={"level": "强"})
        assert q_boost.smart_money_score == q_base.smart_money_score


# ============================================================
# 8. daily_scan 端到端（demo）
# ============================================================

class TestDailyScanAnomalyE2E:
    def test_demo_run_includes_anomaly(self, tmp_path):
        import daily_scan
        out = tmp_path / "demo_v25.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None, "output": str(out),
            "verbose": False,
        })()
        result = daily_scan.run(args)
        assert result.get("anomaly") is not None
        am = result["anomaly"]
        assert am["summary"]["total"] == len(am["alerts"])
        # sample 数据中京东方A（60日 -19.8% + 市值/PB 历史低分位 + 量比 2.9）应被检出
        codes = [a["code"] for a in am["alerts"]]
        assert "000725" in codes
        alert = next(a for a in am["alerts"] if a["code"] == "000725")
        assert alert["is_bottom"] is True
        assert alert["anomaly_score"] >= 40

    def test_anomaly_disabled_via_config(self, monkeypatch, tmp_path):
        """anomaly.enabled=false 时跳过监控。"""
        import daily_scan
        orig_load = daily_scan._load_config

        def _patched():
            cfg = orig_load()
            cfg["anomaly"]["enabled"] = False
            return cfg

        monkeypatch.setattr(daily_scan, "_load_config", _patched)
        out = tmp_path / "demo_off.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None, "output": str(out),
            "verbose": False,
        })()
        result = daily_scan.run(args)
        assert result.get("anomaly") is None
