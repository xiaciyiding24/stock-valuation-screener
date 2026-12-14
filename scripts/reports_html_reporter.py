#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HTML Dashboard 报告生成器（html_reporter.py）。

v2.2 新增：生成单文件交互式 HTML 报告（Chart.js 图表 + 可排序表格），
无外部依赖（Chart.js 走 CDN，可离线内嵌 fallback）。

包含组件：
1. 顶栏：扫描时间 / 关键指标卡片（命中数、热门板块、交叉命中、组合健康度）
2. 策略分布饼图（Chart.js）
3. 板块热度横条图
4. 估值偏离 TOP 10 柱状图
5. 命中股票可排序表格（按评分/风险/行业过滤）
6. 组合摘要（HHI / 加权分 / 风险）
7. 免责声明

设计要点：
- 纯 Python stdlib 生成（html 转义安全）
- 单文件输出，可邮件分享 / 嵌入 wiki
- 图表数据全部内嵌为 JSON，无运行时请求
"""
from __future__ import annotations

import html
import json
import logging
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# Chart.js CDN（支持离线内嵌时降级）
CHART_JS_CDN = "https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"

# 配色（与 base.py 一致）
PALETTE = ["#1F4E78", "#2E75B6", "#00B050", "#FFC000", "#FF0000",
           "#7030A0", "#00B0F0", "#FF6600", "#92D050", "#C00000"]


def _esc(v: Any) -> str:
    """HTML 转义。"""
    return html.escape(str(v if v is not None else ""), quote=True)


def _fmt_float(v: Any, digits: int = 1) -> str:
    try:
        return f"{float(v):.{digits}f}"
    except (TypeError, ValueError):
        return "-"


class HTMLReporter:
    """v2.2 HTML Dashboard 报告生成器。

    用法：
        reporter = HTMLReporter()
        path = reporter.build(
            results=..., analyses=..., confidence=...,
            hot_sector=..., portfolio=..., output_path="out.html",
        )
    """

    def build(
        self,
        results: list[dict],
        analyses: list[dict] | None = None,
        confidence: dict | None = None,
        hot_sector: dict | None = None,
        nav_sector: dict | None = None,
        portfolio: dict | None = None,
        quality: dict | None = None,
        output_path: str | Path = None,
        title: str = "A股估值偏离扫描 Dashboard",
        universe_size: int = 0,
        **kwargs,
    ) -> str:
        """生成 HTML 报告，返回输出路径。"""
        if output_path is None:
            output_path = f"valuation_screen_{datetime.now():%Y-%m-%d}.html"
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        html_text = self._render(
            results, analyses, confidence, hot_sector, portfolio,
            quality, title, universe_size, nav_sector,
        )
        output_path.write_text(html_text, encoding="utf-8")
        log.info("HTML 报告已生成: %s", output_path)
        return str(output_path)

    # ============================================================
    # 数据准备
    # ============================================================

    def _prepare_strategy_data(self, results: list[dict]) -> tuple[list[str], list[int]]:
        """策略分布数据。"""
        strat_names = {
            1: "绝对低估", 2: "相对低估", 3: "历史分位",
            4: "舆情事件", 5: "ETF折溢价", 6: "高股息",
        }
        cnt = Counter()
        for r in results:
            sid = r.get("strategy_id")
            if isinstance(sid, int):
                cnt[sid] += 1
        labels = [f"策略{i} {strat_names.get(i, '')}" for i, _ in sorted(cnt.items())]
        values = [cnt[i] for i, _ in sorted(cnt.items())]
        return labels, values

    def _prepare_hot_sector_data(self, hot_sector: dict | None) -> tuple[list[str], list[float]]:
        """热门板块数据。"""
        if not hot_sector:
            return [], []
        hot = hot_sector.get("hot_sectors", []) or []
        hot = hot[:10]
        labels = [h.get("sector", "") for h in hot]
        values = [h.get("heat_score", 0) for h in hot]
        return labels, values

    def _prepare_top_deviation(self, analyses: list[dict] | None) -> tuple[list[str], list[float]]:
        """估值偏离 TOP 10。"""
        if not analyses:
            return [], []
        ranked = sorted(
            analyses,
            key=lambda a: a.get("deviation", {}).get("composite_score", 0),
            reverse=True,
        )[:10]
        labels = [f"{a.get('name', '')}({a.get('code', '')})" for a in ranked]
        values = [a.get("deviation", {}).get("composite_score", 0) for a in ranked]
        return labels, values

    # ============================================================
    # 渲染
    # ============================================================

    def _render(
        self,
        results, analyses, confidence, hot_sector, portfolio, quality,
        title, universe_size, nav_sector=None,
    ) -> str:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # 关键指标
        hit_count = len(results)
        unique_codes = len({r.get("code") for r in results}) if results else 0
        hot_count = len((hot_sector or {}).get("hot_sectors", []))
        cross_count = len((hot_sector or {}).get("cross_hits", []))
        health = (portfolio or {}).get("health_level", "-")
        health_score = (portfolio or {}).get("health_score", 0)

        # 图表数据
        strat_labels, strat_values = self._prepare_strategy_data(results)
        hot_labels, hot_values = self._prepare_hot_sector_data(hot_sector)
        top_labels, top_values = self._prepare_top_deviation(analyses)

        # 命中表格行
        table_rows = self._render_table_rows(results)

        # 组合摘要卡
        portfolio_cards = self._render_portfolio_cards(portfolio)

        # 质量摘要
        quality_html = self._render_quality(quality)

        # v2.3：热门板块便宜股 + 净值便宜板块面板
        nav_panel = self._render_nav_panel(hot_sector, nav_sector)

        json_strat = json.dumps({"labels": strat_labels, "values": strat_values}, ensure_ascii=False)
        json_hot = json.dumps({"labels": hot_labels, "values": hot_values}, ensure_ascii=False)
        json_top = json.dumps({"labels": top_labels, "values": top_values}, ensure_ascii=False)

        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{_esc(title)}</title>
<script src="{CHART_JS_CDN}"></script>
<style>
:root {{
  --header-bg: #1F4E78;
  --accent: #2E75B6;
  --good: #00B050;
  --warn: #FFC000;
  --bad: #C00000;
  --muted: #808080;
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif;
       background: #f4f6f9; color: #262626; padding: 20px; }}
.container {{ max-width: 1200px; margin: 0 auto; }}
.header {{ background: var(--header-bg); color: #fff; border-radius: 10px;
          padding: 24px 28px; margin-bottom: 20px; }}
.header h1 {{ font-size: 24px; margin-bottom: 8px; }}
.header .meta {{ color: #c9d8e8; font-size: 13px; }}
.cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
         gap: 12px; margin-bottom: 20px; }}
.card {{ background: #fff; border-radius: 8px; padding: 16px; box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
.card .label {{ color: var(--muted); font-size: 12px; margin-bottom: 6px; }}
.card .value {{ font-size: 26px; font-weight: bold; color: var(--header-bg); }}
.card .value.good {{ color: var(--good); }}
.card .value.warn {{ color: var(--warn); }}
.card .value.bad {{ color: var(--bad); }}
.grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-bottom: 20px; }}
@media (max-width: 800px) {{ .grid {{ grid-template-columns: 1fr; }} }}
.panel {{ background: #fff; border-radius: 8px; padding: 20px; box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
.panel h2 {{ font-size: 16px; color: var(--header-bg); margin-bottom: 14px; }}
.panel.full {{ grid-column: 1 / -1; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
th {{ background: var(--header-bg); color: #fff; padding: 8px 10px; text-align: left; }}
td {{ padding: 7px 10px; border-bottom: 1px solid #e8e8e8; }}
tr:nth-child(even) td {{ background: #f7f9fb; }}
tr:hover td {{ background: #eef4fa; }}
.badge {{ display: inline-block; padding: 2px 8px; border-radius: 10px;
         font-size: 11px; color: #fff; }}
.badge.high {{ background: var(--good); }}
.badge.medium {{ background: var(--warn); }}
.badge.low {{ background: var(--muted); }}
.toolbar {{ margin-bottom: 12px; display: flex; gap: 10px; flex-wrap: wrap; }}
.toolbar input, .toolbar select {{ padding: 6px 10px; border: 1px solid #ccc;
        border-radius: 5px; font-size: 13px; }}
.chart-box {{ position: relative; height: 300px; }}
.alert {{ background: #fdf3f3; border-left: 4px solid var(--bad); padding: 10px 14px;
         border-radius: 4px; margin: 8px 0; font-size: 13px; }}
.alert li {{ margin-left: 18px; }}
.footer {{ text-align: center; color: var(--muted); font-size: 12px;
          margin-top: 30px; padding: 16px; border-top: 1px solid #ddd; }}
.kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 10px; margin-bottom: 12px; }}
.kpi {{ background: #f7f9fb; border-radius: 6px; padding: 10px 14px; }}
.kpi .k-label {{ font-size: 12px; color: var(--muted); }}
.kpi .k-value {{ font-size: 18px; font-weight: bold; }}
</style>
</head>
<body>
<div class="container">

  <div class="header">
    <h1>{_esc(title)}</h1>
    <div class="meta">
      扫描时间: {_esc(now)} &nbsp;|&nbsp; 全市场: {universe_size} 只 &nbsp;|&nbsp;
      生成工具: stock-valuation-screener v2.3
    </div>
  </div>

  <div class="cards">
    <div class="card"><div class="label">命中数</div><div class="value">{hit_count}</div></div>
    <div class="card"><div class="label">去重标的</div><div class="value">{unique_codes}</div></div>
    <div class="card"><div class="label">热门板块</div><div class="value">{hot_count}</div></div>
    <div class="card"><div class="label">热门×低估交叉</div><div class="value">{cross_count}</div></div>
    <div class="card"><div class="label">组合健康度</div><div class="value {health}">{_esc(health)} <span style="font-size:13px">{_fmt_float(health_score)}</span></div></div>
  </div>

  <div class="grid">
    <div class="panel">
      <h2>策略分布</h2>
      <div class="chart-box"><canvas id="chartStrategy"></canvas></div>
    </div>
    <div class="panel">
      <h2>热门板块热度 TOP 10</h2>
      <div class="chart-box"><canvas id="chartHot"></canvas></div>
    </div>
  </div>

  {nav_panel}

  {portfolio_cards}

  {quality_html}

  <div class="panel full">
    <h2>估值偏离 TOP 10</h2>
    <div class="chart-box"><canvas id="chartTop"></canvas></div>
  </div>

  <div class="panel full">
    <h2>命中股票明细</h2>
    <div class="toolbar">
      <input type="text" id="filterInput" placeholder="搜索代码/名称/行业..." oninput="filterTable()">
      <select id="strategyFilter" onchange="filterTable()">
        <option value="">全部策略</option>
        {self._strategy_options(results)}
      </select>
    </div>
    <div style="overflow-x:auto;">
      <table id="hitTable">
        <thead><tr>
          <th>代码</th><th>名称</th><th>行业</th><th>策略</th><th>评分</th>
          <th>PE-TTM</th><th>PB</th><th>ROE</th><th>风险</th><th>触发理由</th>
        </tr></thead>
        <tbody>
        {table_rows}
        </tbody>
      </table>
    </div>
  </div>

  <div class="footer">
    ⚠ <b>免责声明</b>：本报告由 stock-valuation-screener v2.3 自动生成，仅供研究分析使用，不构成任何投资建议。<br>
    估值模型为简化版（DCF/DDM/PEG/历史分位 + Z-Score），结果存在不确定性，用户须自行判断并承担投资风险。
  </div>
</div>

<script>
const stratData = {json_strat};
const hotData = {json_hot};
const topData = {json_top};

function makeChart(id, type, labels, values, colors, label) {{
  const ctx = document.getElementById(id);
  if (!ctx) return;
  new Chart(ctx, {{
    type: type,
    data: {{
      labels: labels,
      datasets: [{{ data: values, backgroundColor: colors, label: label }}]
    }},
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      plugins: {{ legend: {{ display: type !== 'bar' }},
                  tooltip: {{ callbacks: {{ label: function(c) {{ return c.parsed.y !== undefined ? c.parsed.y : c.parsed; }} }} }} }}
    }}
  }});
}}

const palette = {json.dumps(PALETTE, ensure_ascii=False)};
makeChart('chartStrategy', 'pie', stratData.labels, stratData.values,
          palette.slice(0, Math.max(stratData.labels.length, 1)), '命中数');
makeChart('chartHot', 'bar', hotData.labels, hotData.values,
          palette.slice(0, Math.max(hotData.labels.length, 1)), '热度分');
makeChart('chartTop', 'bar', topData.labels, topData.values,
          'rgba(46,117,182,0.75)', '综合偏离度');

function filterTable() {{
  const input = document.getElementById('filterInput').value.toLowerCase();
  const strat = document.getElementById('strategyFilter').value;
  const rows = document.querySelectorAll('#hitTable tbody tr');
  rows.forEach(row => {{
    const text = row.textContent.toLowerCase();
    const rowStrat = row.getAttribute('data-strategy') || '';
    const show = (!input || text.includes(input)) && (!strat || rowStrat === strat);
    row.style.display = show ? '' : 'none';
  }});
}}
</script>
</body>
</html>"""

    # ============================================================
    # 局部渲染
    # ============================================================

    def _render_nav_panel(self, hot_sector: dict | None,
                          nav_sector: dict | None) -> str:
        """v2.3：热门板块便宜股 + 净值便宜板块双面板。"""
        bargains = (hot_sector or {}).get("bargains", []) or []
        nav_list = (nav_sector or {}).get("nav_sectors", []) or []
        if not bargains and not nav_list:
            return ""
        parts = ['<div class="grid">']
        if bargains:
            rows = "".join(
                "<tr>"
                f"<td>{_esc(b.get('sector', ''))}</td>"
                f"<td>{_esc(b.get('code', ''))}</td>"
                f"<td>{_esc(b.get('name', ''))}</td>"
                f"<td>{_fmt_float(b.get('cheap_score'))}</td>"
                f"<td>{_fmt_float(b.get('pe_dev_pct'))}%</td>"
                f"<td>{_fmt_float(b.get('pb_dev_pct'))}%</td>"
                "</tr>"
                for b in bargains[:12]
            )
            parts.append(
                '<div class="panel"><h2>热门板块估值便宜股（v2.3）</h2>'
                '<div style="overflow-x:auto;"><table><thead><tr>'
                '<th>板块</th><th>代码</th><th>名称</th><th>便宜分</th>'
                '<th>PE偏中位</th><th>PB偏中位</th>'
                f'</tr></thead><tbody>{rows}</tbody></table></div></div>'
            )
        if nav_list:
            rows = "".join(
                "<tr>"
                f"<td>{_esc(n.get('sector', ''))}</td>"
                f"<td>{_fmt_float(n.get('nav_score'))}</td>"
                f"<td>{_esc(n.get('signal', ''))}</td>"
                f"<td>{_fmt_float(n.get('avg_discount'), 2)}%</td>"
                f"<td>{_esc(n.get('best_etf_name', ''))}</td>"
                "</tr>"
                for n in nav_list[:10]
            )
            parts.append(
                '<div class="panel"><h2>净值便宜板块（ETF 折价聚合 · v2.3）</h2>'
                '<div style="overflow-x:auto;"><table><thead><tr>'
                '<th>板块</th><th>便宜分</th><th>信号</th><th>平均折价</th><th>最优ETF</th>'
                f'</tr></thead><tbody>{rows}</tbody></table></div></div>'
            )
        parts.append("</div>")
        return "\n".join(parts)

    def _render_table_rows(self, results: list[dict]) -> str:
        rows = []
        merged = self._merge_by_code(results)
        for r in merged:
            detail = r.get("detail", {}) or {}
            sid = r.get("strategy_id", "")
            risk = (r.get("risk") or {}).get("risk_level", "-") if r.get("risk") else "-"
            risk_cls = {"high": "bad", "medium": "medium", "low": "high"}.get(risk, "low")
            pe = detail.get("pe_ttm", "-")
            pb = detail.get("pb", "-")
            roe = detail.get("roe", "-")
            reason = str(r.get("reason", ""))[:160]
            rows.append(
                f'<tr data-strategy="{_esc(sid)}">'
                f"<td>{_esc(r.get('code'))}</td>"
                f"<td>{_esc(r.get('name'))}</td>"
                f"<td>{_esc(r.get('industry'))}</td>"
                f"<td>{_esc(r.get('strategy_name'))}</td>"
                f"<td>{_fmt_float(r.get('score'))}</td>"
                f"<td>{_fmt_float(pe, 1) if pe not in (None, '-') else '-'}</td>"
                f"<td>{_fmt_float(pb, 2) if pb not in (None, '-') else '-'}</td>"
                f"<td>{_fmt_float(roe, 1) if roe not in (None, '-') else '-'}</td>"
                f'<td><span class="badge {risk_cls}">{_esc(risk)}</span></td>'
                f"<td>{_esc(reason)}</td>"
                f"</tr>"
            )
        if not rows:
            rows.append(
                '<tr><td colspan="10" style="text-align:center;color:#808080">暂无命中</td></tr>'
            )
        return "\n".join(rows)

    def _merge_by_code(self, results: list[dict]) -> list[dict]:
        """按代码去重合并（多策略命中合并为一条）。"""
        by_code: dict[str, list[dict]] = {}
        for r in results:
            code = r.get("code", "")
            by_code.setdefault(code, []).append(r)
        merged = []
        for code, items in by_code.items():
            if len(items) == 1:
                merged.append(items[0])
            else:
                best = max(items, key=lambda x: x.get("score", 0) or 0)
                types_str = " + ".join(
                    str(x.get("strategy_name", "")) for x in items
                )
                reason = f"[多触发:{types_str}] " + " | ".join(
                    str(x.get("reason", ""))[:80] for x in items
                )
                item = dict(best)
                item["reason"] = reason
                item["score"] = min(100, (best.get("score", 0) or 0) + 10 * (len(items) - 1))
                merged.append(item)
        merged.sort(key=lambda x: x.get("score", 0) or 0, reverse=True)
        return merged

    def _strategy_options(self, results: list[dict]) -> str:
        strat_names = {
            1: "绝对低估", 2: "相对低估", 3: "历史分位",
            4: "舆情事件", 5: "ETF折溢价", 6: "高股息",
        }
        sids = sorted({r.get("strategy_id") for r in results
                       if isinstance(r.get("strategy_id"), int)})
        opts = []
        for sid in sids:
            opts.append(
                f'<option value="{sid}">策略{sid} {strat_names.get(sid, "")}</option>'
            )
        return "\n".join(opts)

    def _render_portfolio_cards(self, portfolio: dict | None) -> str:
        if not portfolio:
            return ""
        hhi = portfolio.get("hhi_index", 0)
        conc = portfolio.get("concentration_level", "")
        w_comp = portfolio.get("weighted_composite_score", 0)
        w_risk = portfolio.get("weighted_risk_score", 0)
        alerts = portfolio.get("alerts", [])
        alert_html = ""
        if alerts:
            items = "".join(f"<li>{_esc(a)}</li>" for a in alerts)
            alert_html = f'<div class="alert"><ul>{items}</ul></div>'

        return f"""
  <div class="panel full">
    <h2>组合摘要</h2>
    <div class="kpi-grid">
      <div class="kpi"><div class="k-label">行业集中度 HHI</div><div class="k-value">{_fmt_float(hhi)}（{_esc(conc)}）</div></div>
      <div class="kpi"><div class="k-label">加权综合偏离度</div><div class="k-value">{_fmt_float(w_comp)}</div></div>
      <div class="kpi"><div class="k-label">加权风险评分</div><div class="k-value">{_fmt_float(w_risk)}</div></div>
    </div>
    {alert_html}
  </div>
"""

    def _render_quality(self, quality: dict | None) -> str:
        if not quality:
            return ""
        avg = quality.get("avg_score", 0)
        by_grade = quality.get("by_grade", {})
        low = quality.get("low_quality_codes", [])
        low_html = ""
        if low:
            low_html = (
                f'<div class="alert"><li>低质量数据标的（C/D）：'
                f"{_esc(', '.join(low[:10]))}</li></div>"
            )
        return f"""
  <div class="panel full">
    <h2>数据质量</h2>
    <div class="kpi-grid">
      <div class="kpi"><div class="k-label">平均质量分</div><div class="k-value">{_fmt_float(avg)}</div></div>
      <div class="kpi"><div class="k-label">等级分布</div><div class="k-value">A:{by_grade.get('A',0)} B:{by_grade.get('B',0)} C:{by_grade.get('C',0)} D:{by_grade.get('D',0)}</div></div>
      <div class="kpi"><div class="k-label">低质量标的数</div><div class="k-value">{len(low)}</div></div>
    </div>
    {low_html}
  </div>
"""
