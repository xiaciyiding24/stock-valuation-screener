#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报告生成器基类（base.py）。

集中存放：
- 路径常量
- 统一配色（与 Excel 风格一致）
- 字体检测（Windows/Mac/Linux fallback 链）
- 文本处理工具（截断、文件名清理）
- 异常处理工具

设计要点：
- 所有 reporter 共用一套字体/配色/常量
- 字体检测失败时给出明确警告，不静默崩溃
- 长文本自动截断 + 摘要（防止 Word/PPT 溢出）

v2.0.1 修复：PNG 临时图表输出目录默认在 skill 包外（避免上传时
触发"禁止上传二进制文件"错误）。可通过环境变量 STOCK_SCREENER_CHARTS_DIR
自定义；未设置时 fallback 到系统 tempdir。
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import platform
import logging
from pathlib import Path
from typing import Iterable

# ============================================================
# 路径常量
# ============================================================

# skill 根目录
BASE_DIR = Path(__file__).resolve().parent.parent.parent
# 默认导出目录（与 export_excel 一致）
EXPORTS_DIR = BASE_DIR / "outputs"


def _resolve_charts_dir() -> Path:
    """解析图表输出目录。

    优先级：
    1. 环境变量 STOCK_SCREENER_CHARTS_DIR
    2. 系统 tempdir/stock-valuation-screener/charts
       （确保 PNG 不在 skill 包内 → 避免二进制文件上传被拒）
    """
    env_path = os.environ.get("STOCK_SCREENER_CHARTS_DIR")
    if env_path:
        return Path(env_path)
    return Path(tempfile.gettempdir()) / "stock-valuation-screener" / "charts"


CHARTS_DIR = _resolve_charts_dir()

# ============================================================
# 配色（与 export_excel.py 一致，Hex）
# ============================================================

COLORS_HEX = {
    "header_bg": "1F4E78",      # 深蓝（表头）
    "zebra":     "F2F2F2",      # 浅灰（斑马纹）
    "score_high": "00B050",     # 绿（高估/高偏离）
    "score_mid":  "FFC000",     # 黄（中）
    "score_low":  "FF0000",     # 红（低）
    "title":      "1F4E78",     # 标题色
    "subtitle":   "595959",     # 副标题
    "text":       "262626",     # 正文
    "muted":      "808080",     # 辅助
    "accent":     "2E75B6",     # 强调色
}

# openpyxl Color 需要 8 位 ARGB
def _hex_to_argb(hex_str: str) -> str:
    """6位HEX -> 8位ARGB（openpyxl Color需要FF前缀）。"""
    if not hex_str:
        return "FF000000"
    hex_str = hex_str.lstrip("#")
    if len(hex_str) == 6:
        return "FF" + hex_str.upper()
    return hex_str.upper()

COLORS_RGB = {k: _hex_to_argb(v) for k, v in COLORS_HEX.items()}

# ============================================================
# 字体候选（跨平台 fallback 链）
# ============================================================

# 中文字体候选（按优先级）
CN_FONT_CANDIDATES = [
    "Microsoft YaHei",      # Windows
    "PingFang SC",          # macOS
    "Hiragino Sans GB",     # macOS 老版
    "WenQuanYi Zen Hei",    # Linux
    "Noto Sans CJK SC",     # Linux 通用
    "Source Han Sans CN",   # Linux/通用
    "SimHei",               # Windows 老版
    "DejaVu Sans",          # 兜底（无中文支持，但至少不报错）
]

# 英文/数字字体候选
EN_FONT_CANDIDATES = [
    "Arial",
    "Helvetica",
    "DejaVu Sans",
    "Liberation Sans",
    "Calibri",
]

# ============================================================
# 字体检测
# ============================================================

# matplotlib 已加载的字体名缓存（避免重复检测）
_FONT_CACHE: dict[str, str | None] = {}


def detect_cn_font() -> str | None:
    """检测当前系统可用的中文字体名（带缓存）。"""
    if "cn" in _FONT_CACHE:
        return _FONT_CACHE["cn"]
    try:
        # 优先用 matplotlib 检测（最准确，对图形渲染友好）
        import matplotlib.font_manager as fm
        available = {f.name for f in fm.fontManager.ttflist}
        for cand in CN_FONT_CANDIDATES:
            if cand in available:
                _FONT_CACHE["cn"] = cand
                return cand
        # 退化：扫描系统字体目录（Windows + Linux）
        if platform.system() == "Windows":
            win_fonts = Path("C:/Windows/Fonts")
            if win_fonts.exists():
                for cand in ("msyh.ttc", "msyh.ttf", "simhei.ttf", "simsun.ttc"):
                    if (win_fonts / cand).exists():
                        name = {
                            "msyh.ttc": "Microsoft YaHei",
                            "msyh.ttf": "Microsoft YaHei",
                            "simhei.ttf": "SimHei",
                            "simsun.ttc": "SimSun",
                        }[cand]
                        _FONT_CACHE["cn"] = name
                        return name
        _FONT_CACHE["cn"] = None
        return None
    except Exception as e:
        logging.debug("detect_cn_font 异常: %s", e)
        _FONT_CACHE["cn"] = None
        return None


def detect_en_font() -> str | None:
    """检测英文/数字字体。"""
    if "en" in _FONT_CACHE:
        return _FONT_CACHE["en"]
    try:
        import matplotlib.font_manager as fm
        available = {f.name for f in fm.fontManager.ttflist}
        for cand in EN_FONT_CANDIDATES:
            if cand in available:
                _FONT_CACHE["en"] = cand
                return cand
    except Exception:
        pass
    _FONT_CACHE["en"] = "DejaVu Sans"
    return "DejaVu Sans"


# ============================================================
# 路径与文本工具
# ============================================================

def ensure_dir(path: str | Path) -> Path:
    """确保目录存在；不存在则递归创建。"""
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_data_dir() -> Path:
    """获取图表输出目录（默认在 skill 外部，避免二进制文件被打包上传）。

    Returns:
        Path: 图表目录路径（确保存在）
    """
    return ensure_dir(CHARTS_DIR)


def safe_filename(name: str, max_len: int = 100) -> str:
    """清理文件名（去除 Windows 非法字符 + 截断）。"""
    if not name:
        return "untitled"
    # Windows 非法字符: < > : " / \ | ? *
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name)
    name = re.sub(r'\s+', '_', name.strip())
    if len(name) > max_len:
        name = name[:max_len]
    return name or "untitled"


def truncate_text(text: str | None, max_len: int = 80,
                  suffix: str = "...") -> str:
    """截断文本，超长加省略号（防止 Word/PPT 溢出）。"""
    if text is None:
        return ""
    s = str(text).strip()
    if len(s) <= max_len:
        return s
    return s[:max_len - len(suffix)] + suffix


def split_text_into_paragraphs(text: str, max_chars_per_para: int = 200) -> list[str]:
    """把长文本拆成多个段落（避免 Word 单段落过长）。"""
    if not text:
        return []
    text = str(text).strip()
    if len(text) <= max_chars_per_para:
        return [text]
    # 按句号/分号拆分
    parts = re.split(r'(?<=[。；！？\n])', text)
    out, buf = [], ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if len(buf) + len(p) <= max_chars_per_para:
            buf += p
        else:
            if buf:
                out.append(buf.strip())
            buf = p
    if buf:
        out.append(buf.strip())
    return out or [text[:max_chars_per_para]]


# ============================================================
# 通用评分色（与 export_excel.py 对齐）
# ============================================================

def score_color(score: float | int) -> str:
    """综合评分 → 颜色（>=70 绿 / 40-70 黄 / <40 红）。"""
    if score >= 70:
        return COLORS_HEX["score_high"]
    if score >= 40:
        return COLORS_HEX["score_mid"]
    return COLORS_HEX["score_low"]


def confidence_color(level: str) -> str:
    """确定性等级 → 颜色。"""
    return {
        "very_high": COLORS_HEX["score_high"],
        "high":      "92D050",
        "medium":    COLORS_HEX["score_mid"],
        "low":       "C0C0C0",
    }.get(level, COLORS_HEX["muted"])


# ============================================================
# 数据摘要工具（用于报告）
# ============================================================

def summarize_results(results: list[dict], analyses: list[dict] | None = None) -> dict:
    """汇总扫描结果用于报告开头执行摘要。"""
    summary = {
        "total_hits": len(results),
        "by_strategy": {},
        "by_industry": {},
        "top_score": 0,
        "avg_score": 0.0,
        "high_confidence": 0,
        "industries_count": 0,
    }
    if not results:
        return summary
    scores = []
    for r in results:
        sid = r.get("strategy_id")
        if isinstance(sid, int):
            key = f"策略{sid}"
            summary["by_strategy"][key] = summary["by_strategy"].get(key, 0) + 1
        ind = r.get("industry", "未知") or "未知"
        summary["by_industry"][ind] = summary["by_industry"].get(ind, 0) + 1
        score = r.get("score", 0) or 0
        scores.append(score)
    if scores:
        summary["top_score"] = max(scores)
        summary["avg_score"] = sum(scores) / len(scores)
    summary["industries_count"] = len(summary["by_industry"])
    if analyses:
        summary["high_confidence"] = sum(
            1 for a in analyses
            if a.get("deviation", {}).get("composite_score", 0) >= 70
        )
    return summary
