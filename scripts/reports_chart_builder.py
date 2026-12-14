#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图表生成器（chart_builder.py）。

v2.0 新增：基于 matplotlib 生成 PNG 图表，嵌入 Excel/Word/PPT 报告。

核心函数：
- setup_matplotlib() — 初始化字体后端（关键：防止中文乱码 + 无 GUI 报错）
- chart_valuation_bar() — 估值偏离柱状图（前 N 只股票）
- chart_sector_deviation() — 板块偏离 Z-Score 图
- chart_pe_distribution() — PE 分布直方图
- chart_sector_heatmap() — 板块低估热力图
- chart_strategy_pie() — 策略分布饼图

设计要点：
1. 使用 Agg 后端（无 GUI，服务器友好）
2. 全局字体设置一次，后续图表继承
3. 数据缺失/为空时返回占位图（不报错）
4. 所有图统一返回 PNG 路径，方便嵌入
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")  # 必须在 pyplot 前设置，避免 macOS/Linux Tkinter 报错

import matplotlib.pyplot as plt
import numpy as np

from reports_base import COLORS_HEX, detect_cn_font, detect_en_font, ensure_dir, safe_filename

log = logging.getLogger(__name__)

# matplotlib 默认参数
_MPL_CONFIGURED = False


def setup_matplotlib() -> dict:
    """初始化 matplotlib：字体 + 后端 + 默认样式。

    返回可用字体信息 {'cn_font': ..., 'en_font': ...}。
    多次调用安全（仅第一次生效）。
    """
    global _MPL_CONFIGURED
    if _MPL_CONFIGURED:
        cn_font = detect_cn_font()
        en_font = detect_en_font()
        return {"cn_font": cn_font, "en_font": en_font}

    cn_font = detect_cn_font()
    en_font = detect_en_font()

    try:
        plt.rcParams.update({
            "font.sans-serif": [cn_font or en_font or "DejaVu Sans"],
            "font.family": "sans-serif",
            "axes.unicode_minus": False,
            "figure.dpi": 100,
            "savefig.dpi": 100,
            "figure.autolayout": False,
            "axes.titlesize": 13,
            "axes.labelsize": 11,
            "xtick.labelsize": 9,
            "ytick.labelsize": 9,
            "legend.fontsize": 9,
        })
    except Exception as e:
        log.warning("设置 matplotlib rcParams 失败: %s", e)

    _MPL_CONFIGURED = True
    if not cn_font:
        log.warning(
            "未检测到中文字体（候选：%s）。图表中的中文可能显示为方块。"
            "建议安装 Microsoft YaHei（Windows）或 Noto Sans CJK SC（Linux）。",
            ",".join(["Microsoft YaHei", "PingFang SC", "WenQuanYi Zen Hei"])
        )
    return {"cn_font": cn_font, "en_font": en_font}


def _save_fig(fig, output_dir: Path, filename: str) -> str:
    """保存图表为 PNG，返回路径。自动 close 防止内存泄漏。"""
    try:
        ensure_dir(output_dir)
        path = output_dir / f"{safe_filename(filename)}.png"
        fig.savefig(path, dpi=120, bbox_inches="tight",
                    facecolor="white", edgecolor="none")
        return str(path)
    finally:
        plt.close(fig)


def _placeholder_chart(output_dir: Path, filename: str, msg: str = "暂无数据") -> str:
    """生成占位图（数据为空时使用，避免报告缺图）。"""
    setup_matplotlib()
    fig, ax = plt.subplots(figsize=(8, 4))
    # 修复：颜色需 # 前缀（matplotlib ≥3.10 拒绝裸 hex）
    ax.text(0.5, 0.5, msg, ha="center", va="center",
            fontsize=14, color=f"#{COLORS_HEX['muted']}")
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(False)
    return _save_fig(fig, output_dir, filename)


# ============================================================
# 图表 1：估值偏离柱状图（前 N 只股票）
# ============================================================

def chart_valuation_bar(
    results: list[dict],
    output_dir: Path | str,
    filename: str = "valuation_bar",
    top_n: int = 15,
) -> str:
    """前 N 只股票的综合估值偏离度柱状图。"""
    setup_matplotlib()
    output_dir = Path(output_dir)

    if not results:
        return _placeholder_chart(output_dir, filename, "暂无命中股票")

    sorted_r = sorted(results, key=lambda x: x.get("score", 0) or 0, reverse=True)[:top_n]
    if not sorted_r:
        return _placeholder_chart(output_dir, filename, "暂无数据")

    labels = [f"{(r.get('name') or r.get('code') or '?')[:8]}" for r in sorted_r]
    scores = [r.get("score", 0) or 0 for r in sorted_r]
    # 修复：matplotlib 颜色需要 # 前缀
    bar_colors = [
        f"#{COLORS_HEX['score_high']}" if s >= 70
        else f"#{COLORS_HEX['score_mid']}" if s >= 40
        else f"#{COLORS_HEX['score_low']}"
        for s in scores
    ]

    fig, ax = plt.subplots(figsize=(10, max(4, len(sorted_r) * 0.45)))
    bars = ax.barh(range(len(labels)), scores, color=bar_colors, edgecolor="white")
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels)
    ax.invert_yaxis()
    ax.set_xlabel("综合估值偏离度（分）")
    # 修复：标题颜色加 # 前缀
    ax.set_title(f"估值偏离度 TOP {len(sorted_r)}", color=f"#{COLORS_HEX['title']}", pad=12)
    ax.set_xlim(0, 100)
    ax.grid(axis="x", linestyle="--", alpha=0.3)

    for i, (bar, score) in enumerate(zip(bars, scores)):
        ax.text(score + 1, i, f"{score:.0f}", va="center", fontsize=9)

    return _save_fig(fig, output_dir, filename)


# ============================================================
# 图表 2：板块偏离 Z-Score 图
# ============================================================

def chart_sector_deviation(
    sector_stats: list[dict],
    output_dir: Path | str,
    filename: str = "sector_zscore",
    top_n: int = 15,
) -> str:
    """板块 Z-Score 偏离图（哪个板块整体被低估）。"""
    setup_matplotlib()
    output_dir = Path(output_dir)

    if not sector_stats:
        return _placeholder_chart(output_dir, filename, "暂无板块数据")

    sorted_s = sorted(sector_stats, key=lambda x: x.get("avg_zscore", 0))[:top_n]
    sectors = [s.get("sector", "?")[:8] for s in sorted_s]
    zscores = [s.get("avg_zscore", 0) for s in sorted_s]
    counts = [s.get("stock_count", 0) for s in sorted_s]

    colors = [
        f"#{COLORS_HEX['score_high']}" if z < -1
        else f"#{COLORS_HEX['score_mid']}" if z < 0
        else f"#{COLORS_HEX['score_low']}"
        for z in zscores
    ]

    fig, ax = plt.subplots(figsize=(10, max(4, len(sorted_s) * 0.45)))
    bars = ax.barh(range(len(sectors)), zscores, color=colors, edgecolor="white")
    ax.set_yticks(range(len(sectors)))
    ax.set_yticklabels(sectors)
    ax.invert_yaxis()
    ax.set_xlabel("板块平均 Z-Score（<0 = 板块低估）")
    ax.set_title("板块估值偏离（Z-Score 视角）", color=f"#{COLORS_HEX['title']}", pad=12)
    ax.axvline(0, color="black", linewidth=0.8)
    ax.axvline(-1, color=f"#{COLORS_HEX['score_high']}", linewidth=0.5, linestyle="--", alpha=0.5)
    ax.axvline(1, color=f"#{COLORS_HEX['score_low']}", linewidth=0.5, linestyle="--", alpha=0.5)
    ax.grid(axis="x", linestyle="--", alpha=0.3)

    for i, (bar, z, cnt) in enumerate(zip(bars, zscores, counts)):
        label = f"{z:.2f}σ ({cnt}只)"
        x_pos = z + (0.05 if z >= 0 else -0.05)
        ha = "left" if z >= 0 else "right"
        ax.text(x_pos, i, label, va="center", ha=ha, fontsize=9)

    return _save_fig(fig, output_dir, filename)


# ============================================================
# 图表 3：PE 分布直方图
# ============================================================

def chart_pe_distribution(
    pe_values: list[float],
    output_dir: Path | str,
    filename: str = "pe_distribution",
    title: str = "命中股票 PE 分布",
) -> str:
    """PE 分布直方图。"""
    setup_matplotlib()
    output_dir = Path(output_dir)

    pe_valid = [p for p in pe_values if isinstance(p, (int, float)) and p > 0]
    if not pe_valid:
        return _placeholder_chart(output_dir, filename, "暂无 PE 数据")

    fig, ax = plt.subplots(figsize=(9, 4.5))
    pe_capped = [min(p, 100) for p in pe_valid]
    # 修复 BUG：matplotlib 颜色不接受 hex 字符串没 # 前缀，加 # 前缀
    ax.hist(pe_capped, bins=20, color=f"#{COLORS_HEX['accent']}", edgecolor="white")
    ax.set_xlabel("PE-TTM")
    ax.set_ylabel("股票数")
    ax.set_title(title, color=f"#{COLORS_HEX['title']}", pad=12)
    ax.axvline(np.median(pe_valid), color=f"#{COLORS_HEX['score_low']}",
               linestyle="--", label=f"中位数 {np.median(pe_valid):.1f}")
    ax.legend()
    ax.grid(axis="y", linestyle="--", alpha=0.3)

    return _save_fig(fig, output_dir, filename)


# ============================================================
# 图表 4：板块低估热力图
# ============================================================

def chart_sector_heatmap(
    matrix_data: list[list[float]],
    row_labels: list[str],
    col_labels: list[str],
    output_dir: Path | str,
    filename: str = "sector_heatmap",
    title: str = "板块×估值维度低估热力图",
) -> str:
    """热力图（板块×估值维度，值越深绿色 = 越低估）。"""
    setup_matplotlib()
    output_dir = Path(output_dir)

    if not matrix_data or not row_labels or not col_labels:
        return _placeholder_chart(output_dir, filename, "暂无热力图数据")

    arr = np.array(matrix_data, dtype=float)
    if arr.size == 0:
        return _placeholder_chart(output_dir, filename, "暂无数据")

    fig, ax = plt.subplots(figsize=(max(6, len(col_labels) * 1.2),
                                     max(4, len(row_labels) * 0.4)))
    im = ax.imshow(arr, cmap="RdYlGn", aspect="auto", vmin=-3, vmax=3)
    ax.set_xticks(range(len(col_labels)))
    ax.set_xticklabels(col_labels, rotation=30, ha="right")
    ax.set_yticks(range(len(row_labels)))
    ax.set_yticklabels(row_labels)
    # 修复：标题加 # 前缀
    ax.set_title(title, color=f"#{COLORS_HEX['title']}", pad=12)

    for i in range(arr.shape[0]):
        for j in range(arr.shape[1]):
            val = arr[i, j]
            if not np.isnan(val):
                color = "white" if abs(val) > 1.5 else "black"
                ax.text(j, i, f"{val:.1f}", ha="center", va="center",
                        color=color, fontsize=9)

    cbar = plt.colorbar(im, ax=ax)
    cbar.set_label("Z-Score（绿=低估）")
    return _save_fig(fig, output_dir, filename)


# ============================================================
# 图表 4.5：热门板块资金净流入柱状图（v2.1 新增）
# ============================================================

def chart_hot_sector_bar(
    hot_sectors: list[dict],
    output_dir: Path | str,
    filename: str = "hot_sector_flow",
    top_n: int = 10,
) -> str:
    """热门板块资金净流入柱状图（正=净流入红/负=净流出绿，附热度分）。

    Args:
        hot_sectors: hot_sector_analysis 的 "hot_sectors" 列表
            （含 sector/main_net_inflow/heat_score/heat_level 等）
        output_dir: 输出目录
        filename: 文件名
        top_n: 展示前 N 个板块

    Returns:
        PNG 路径（无数据时返回占位图）
    """
    setup_matplotlib()
    output_dir = Path(output_dir)

    if not hot_sectors:
        return _placeholder_chart(output_dir, filename, "暂无热门板块数据")

    sectors = hot_sectors[:top_n]
    labels = [f"{s.get('sector', '?')[:8]}" for s in sectors]
    inflows = [s.get("main_net_inflow", 0) or 0 for s in sectors]
    heats = [s.get("heat_score", 0) or 0 for s in sectors]

    colors = [
        f"#{COLORS_HEX['score_low']}" if v >= 0
        else f"#{COLORS_HEX['score_high']}"
        for v in inflows
    ]

    fig, ax = plt.subplots(figsize=(10, max(4, len(sectors) * 0.45)))
    bars = ax.barh(range(len(labels)), [v / 1e8 for v in inflows],  # 元 → 亿
                   color=colors, edgecolor="white")
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels)
    ax.invert_yaxis()
    ax.set_xlabel("主力资金净流入（亿元）")
    ax.set_title("热门板块资金流向（红=净流入 绿=净流出）",
                 color=f"#{COLORS_HEX['title']}", pad=12)
    ax.axvline(0, color="black", linewidth=0.8)
    ax.grid(axis="x", linestyle="--", alpha=0.3)

    for i, (bar, v, h) in enumerate(zip(bars, inflows, heats)):
        label = f"{v / 1e8:+.1f}亿 (热度{h:.0f})"
        x_pos = v / 1e8 + (0.05 if v >= 0 else -0.05)
        ha = "left" if v >= 0 else "right"
        ax.text(x_pos, i, label, va="center", ha=ha, fontsize=9)

    return _save_fig(fig, output_dir, filename)


# ============================================================
# 图表 5：策略分布饼图
# ============================================================

def chart_strategy_pie(
    by_strategy: dict[str, int],
    output_dir: Path | str,
    filename: str = "strategy_pie",
) -> str:
    """策略分布饼图（各策略命中数占比）。"""
    setup_matplotlib()
    output_dir = Path(output_dir)

    filtered = {k: v for k, v in by_strategy.items() if v > 0}
    if not filtered:
        return _placeholder_chart(output_dir, filename, "暂无策略命中")

    labels = list(filtered.keys())
    sizes = list(filtered.values())
    # 修复：颜色加 # 前缀
    palette = [
        f"#{COLORS_HEX['accent']}", f"#{COLORS_HEX['score_high']}",
        f"#{COLORS_HEX['score_mid']}", f"#{COLORS_HEX['title']}",
        f"#{COLORS_HEX['muted']}", "#9B59B6",
    ]
    colors = [palette[i % len(palette)] for i in range(len(labels))]

    fig, ax = plt.subplots(figsize=(7, 5))
    wedges, texts, autotexts = ax.pie(
        sizes, labels=labels, colors=colors, autopct="%1.1f%%",
        startangle=90, textprops={"fontsize": 10},
    )
    for at in autotexts:
        at.set_color("white")
        at.set_fontweight("bold")
    # 修复：标题加 # 前缀
    ax.set_title("策略命中分布", color=f"#{COLORS_HEX['title']}", pad=12)
    return _save_fig(fig, output_dir, filename)
