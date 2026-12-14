#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""export_excel.py 测试。

覆盖：
- Excel 文件生成
- 多 sheet 结构
- 命中汇总去重合并
- 各策略 sheet
- 汇总统计
- 免责声明
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import export_excel


@pytest.fixture
def sample_results():
    """构造样本命中结果。"""
    return [
        {
            "code": "000001", "name": "测试银行", "industry": "银行",
            "strategy_id": 1, "strategy_name": "绝对估值低估", "score": 80,
            "reason": "测试 reason 1",
            "detail": {"pe_ttm": 5.5, "pb": 0.6, "roe": 15.0, "growth": 12.0},
        },
        {
            "code": "000001", "name": "测试银行", "industry": "银行",
            "strategy_id": 3, "strategy_name": "历史分位低估", "score": 70,
            "reason": "测试 reason 2",
            "detail": {"pe_ttm": 5.5, "pb": 0.6, "samples": 20, "pe_percentile": 5.0},
        },
        {
            "code": "600519", "name": "贵州茅台", "industry": "白酒",
            "strategy_id": 2, "strategy_name": "相对估值低估", "score": 90,
            "reason": "测试 reason 3",
            "detail": {"pe_ttm": 23.5, "pb": 8.2, "roe": 27.0, "growth": 14.0},
        },
        {
            "code": "002230", "name": "科大讯飞", "industry": "人工智能",
            "strategy_id": 4, "strategy_name": "舆情事件机会", "score": 85,
            "reason": "测试 reason 4",
            "detail": {"pe_ttm": 65.8, "pb": 4.5, "pct_change": -4.2, "severity": "low"},
        },
    ]


class TestExcelExport:
    def test_export_creates_file(self, sample_results, tmp_path):
        """export() 创建 Excel 文件。"""
        out = tmp_path / "test.xlsx"
        export_excel.export(sample_results, str(out), universe_size=100)
        assert out.exists()
        assert out.stat().st_size > 1000  # 非空

    def test_excel_has_all_sheets(self, sample_results, tmp_path):
        """Excel 含 6 个 sheet（汇总 + 4 策略 + 统计）。"""
        out = tmp_path / "test.xlsx"
        export_excel.export(sample_results, str(out), universe_size=100)
        wb = load_workbook(out)
        expected = ["①机会汇总", "②绝对低估", "③相对低估",
                    "④历史分位", "⑤舆情机会", "⑥汇总统计"]
        for s in expected:
            assert s in wb.sheetnames, f"缺失 sheet: {s}"

    def test_summary_dedup_merges_same_stock(self, sample_results, tmp_path):
        """同股票多策略命中应在汇总 sheet 合并。"""
        out = tmp_path / "test.xlsx"
        export_excel.export(sample_results, str(out), universe_size=100)
        wb = load_workbook(out)
        ws = wb["①机会汇总"]
        # 000001 同时有 ① 和 ③ 策略，应合并为 1 行
        codes = [row[0] for row in ws.iter_rows(min_row=2, values_only=True) if row[0]]
        # 4 只唯一股票
        assert len(codes) == 3, f"汇总 sheet 期望 3 只唯一股票，实际 {len(codes)}"

    def test_strategy_sheets_isolate_results(self, sample_results, tmp_path):
        """各策略 sheet 仅含本策略命中。"""
        out = tmp_path / "test.xlsx"
        export_excel.export(sample_results, str(out), universe_size=100)
        wb = load_workbook(out)
        # ②绝对低估 应只有 000001（策略①）
        ws = wb["②绝对低估"]
        codes = [row[0] for row in ws.iter_rows(min_row=2, values_only=True) if row[0]]
        assert codes == ["000001"], f"②绝对低估 期望 ['000001']，实际 {codes}"

        # ③相对低估 应只有 600519（策略②）
        ws = wb["③相对低估"]
        codes = [row[0] for row in ws.iter_rows(min_row=2, values_only=True) if row[0]]
        assert codes == ["600519"], f"③相对低估 期望 ['600519']，实际 {codes}"

        # ④历史分位 应只有 000001（策略③）
        ws = wb["④历史分位"]
        codes = [row[0] for row in ws.iter_rows(min_row=2, values_only=True) if row[0]]
        assert codes == ["000001"]

        # ⑤舆情机会 应只有 002230
        ws = wb["⑤舆情机会"]
        codes = [row[0] for row in ws.iter_rows(min_row=2, values_only=True) if row[0]]
        assert codes == ["002230"]

    def test_summary_has_disclaimer(self, sample_results, tmp_path):
        """汇总统计 sheet 含免责声明。"""
        out = tmp_path / "test.xlsx"
        export_excel.export(sample_results, str(out), universe_size=100)
        wb = load_workbook(out)
        ws = wb["⑥汇总统计"]
        all_text = " ".join(str(v) for row in ws.iter_rows(values_only=True) for v in row if v)
        assert "免责声明" in all_text
        assert "不构成任何投资建议" in all_text

    def test_summary_hit_ratio_correct(self, sample_results, tmp_path):
        """汇总统计中的命中率 = 去重命中数 / 全市场数。"""
        out = tmp_path / "test.xlsx"
        export_excel.export(sample_results, str(out), universe_size=100)
        wb = load_workbook(out)
        ws = wb["⑥汇总统计"]
        # 找"命中比率"行
        for row in ws.iter_rows(values_only=True):
            if row[0] == "命中比率":
                assert row[1] == "3.0%"  # 3 只唯一股票 / 100 = 3.0%
                return
        pytest.fail("未找到『命中比率』行")

    def test_strategy_label_format(self, sample_results, tmp_path):
        """触发类型列格式：单策略 = "1 绝对估值低估"，多触发 = "1/3 绝对估值低估 + 历史分位低估"。"""
        out = tmp_path / "test.xlsx"
        export_excel.export(sample_results, str(out), universe_size=100)
        wb = load_workbook(out)
        ws = wb["①机会汇总"]
        rows = list(ws.iter_rows(min_row=2, values_only=True))
        # 找到 000001 的行（多触发）
        row_001 = next(r for r in rows if r[0] == "000001")
        assert "+" in row_001[3], f"000001 应有 ' + ' 连接的多触发类型: {row_001[3]}"


class TestExcelEdgeCases:
    """边界场景。"""

    def test_empty_results(self, tmp_path):
        """空结果不应崩溃。"""
        out = tmp_path / "empty.xlsx"
        export_excel.export([], str(out), universe_size=0)
        assert out.exists()
        wb = load_workbook(out)
        assert "①机会汇总" in wb.sheetnames
        # 汇总 sheet 应只有 header 行
        ws = wb["①机会汇总"]
        assert ws.max_row == 1

    def test_score_zero_shown(self, tmp_path):
        """score=0 也应显示为 0 而非空。"""
        results = [{
            "code": "000001", "name": "Test", "industry": "X",
            "strategy_id": 1, "strategy_name": "绝对估值低估",
            "score": 0, "reason": "test",
            "detail": {"pe_ttm": 5, "pb": 1},
        }]
        out = tmp_path / "zero.xlsx"
        export_excel.export(results, str(out), universe_size=10)
        wb = load_workbook(out)
        ws = wb["①机会汇总"]
        rows = list(ws.iter_rows(min_row=2, values_only=True))
        assert rows[0][4] == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
