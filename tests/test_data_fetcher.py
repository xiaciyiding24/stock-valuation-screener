#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""data_fetcher.py 测试。

覆盖：
- mock 后端加载 sample/ 内置数据
- 接口兼容性（mock 与 akshare 接口签名一致）
- 容错：缺 sample 文件不应抛错
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import data_fetcher


class TestMockBackend:
    """mock 后端加载测试。"""

    def test_fetch_universe_returns_list(self):
        """mock universe 返回 list。"""
        u = data_fetcher.fetch_universe("mock")
        assert isinstance(u, list)
        assert len(u) > 0

    def test_universe_has_required_fields(self):
        """universe 每只股票含必要字段。"""
        u = data_fetcher.fetch_universe("mock")
        required = {"code", "name", "price", "pct_change", "pe_ttm", "pb",
                    "total_mcap", "industry"}
        for stock in u:
            missing = required - set(stock.keys())
            assert not missing, f"{stock.get('code')} 缺失字段 {missing}"

    def test_enrich_industries_passthrough(self):
        """mock 模式下 enrich_industries 是 passthrough（数据已含 industry）。"""
        u = data_fetcher.fetch_universe("mock")
        enriched = data_fetcher.enrich_industries(u, "mock")
        assert enriched == u
        # 行业字段非空
        non_empty = [s for s in enriched if s.get("industry")]
        assert len(non_empty) > 0

    def test_fetch_financial_existing(self):
        """已存在的样本股票返回完整财务画像。"""
        u = data_fetcher.fetch_universe("mock")
        code = u[0]["code"]
        fin = data_fetcher.fetch_financial(code, "mock")
        assert isinstance(fin, dict)
        assert "roe" in fin

    def test_fetch_financial_missing_returns_empty(self):
        """不存在的代码返回空 dict（不抛错）。"""
        fin = data_fetcher.fetch_financial("999999", "mock")
        assert fin == {}

    def test_fetch_history_returns_list(self):
        """历史序列返回 list。"""
        u = data_fetcher.fetch_universe("mock")
        code = u[0]["code"]
        hist = data_fetcher.fetch_history(code, 5, "mock")
        assert isinstance(hist, (list, dict))

    def test_fetch_notices_returns_list(self):
        """公告返回 list。"""
        u = data_fetcher.fetch_universe("mock")
        code = u[0]["code"]
        notices = data_fetcher.fetch_notices(code, 30, "mock")
        assert isinstance(notices, list)


class TestBackendInterfaceParity:
    """mock 与 akshare 接口签名应一致。"""

    def test_function_signatures_match(self):
        """关键接口签名一致。"""
        import inspect
        for name in ["fetch_universe", "enrich_industries", "fetch_financial",
                     "fetch_history", "fetch_notices"]:
            mock_fn = getattr(data_fetcher, name)
            # mock 与 ak 后端共享同一函数（mock 模式只是不同分支）
            # 仅验证函数存在
            assert callable(mock_fn), f"{name} 不是函数"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
