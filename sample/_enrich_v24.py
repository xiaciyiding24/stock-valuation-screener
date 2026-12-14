#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2.4：为 sample/universe.json 注入行情新字段（换手率/量比/60日涨幅）。

基于代码哈希确定性生成（重复运行结果一致），并保证有人工指定的
「放量活跃」样本股（量比>=2 或 换手率>=8%），供活跃度信号测试使用。
"""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# 人工指定的放量活跃样本（与 stock_fund_flow/ 净流入样本对应）
ACTIVE = {
    "002230": {"turnover_rate": 9.6, "volume_ratio": 2.4, "pct_change_60d": 18.5},
    "002475": {"turnover_rate": 8.2, "volume_ratio": 2.1, "pct_change_60d": 12.0},
    "300059": {"turnover_rate": 11.5, "volume_ratio": 2.8, "pct_change_60d": 25.3},
    "600036": {"turnover_rate": 1.2, "volume_ratio": 0.9, "pct_change_60d": 6.8},
    "600519": {"turnover_rate": 0.8, "volume_ratio": 0.7, "pct_change_60d": -4.2},
}


def _h(code: str, mod: int) -> int:
    return int(hashlib.md5(code.encode("utf-8")).hexdigest()[:8], 16) % mod


universe = json.loads((ROOT / "universe.json").read_text(encoding="utf-8"))
for s in universe:
    code = s["code"]
    if code in ACTIVE:
        s.update(ACTIVE[code])
        continue
    s.update({
        "turnover_rate": round(0.5 + _h(code, 100) / 12.0, 2),   # 0.5 ~ 8.8
        "volume_ratio": round(0.4 + _h(code[::-1], 26) / 10.0, 2),  # 0.4 ~ 2.9
        "pct_change_60d": round(-20.0 + _h(code + "60d", 600) / 10.0, 1),  # -20 ~ +39.9
    })

(ROOT / "universe.json").write_text(
    json.dumps(universe, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(f"v2.4 字段注入完成: {len(universe)} 只股票")
