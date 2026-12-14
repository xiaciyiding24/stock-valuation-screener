# -*- coding: utf-8 -*-
"""kb_render.py — 把扫描结果渲染成知识库 Markdown（frontmatter + 正文）

渲染产物同时是「读取端」kb_reader 的解析契约：
  - 股票卡：frontmatter 带 type=stock_card/code/scan_date，正文含 估值指标表 +
    触发理由（逐策略）+ 量化信号 + 风险提示；key = stock:<code>
  - 每日日报：frontmatter type=scan_digest，正文 TOP 命中表
    `| 代码 | 名称 | 板块 | 策略 | 评分 | PE | PB | ROE | 风险 |` +
    新增/消失/连续命中 + 组合摘要 + 命中跟踪回顾；key = digest:<date>
  - 板块笔记：热门板块榜 + 净值便宜板块；key = sectors:<date>
  - 异动笔记：底部异动 + 资金监控告警；key = anomaly:<date>
  - MOC 索引（obsidian 双链）

所有渲染函数只依赖 dict（scan payload 的子集），离线可测。
"""
from __future__ import annotations

import datetime
import sys

sys.dont_write_bytecode = True

STRATEGY_LABELS = {
    1: '绝对估值低估', 2: '相对估值低估', 3: '历史分位低估',
    4: '舆情事件机会', 5: 'ETF 折溢价机会', 6: '高股息红利机会',
}


def today() -> str:
    return datetime.date.today().isoformat()


def _fm(data: dict) -> str:
    """极简 YAML frontmatter（读取端 kb_reader.parse_frontmatter 负责解析）。"""
    lines = ['---']
    for k, v in data.items():
        if v is None or v == '':
            continue
        if isinstance(v, list):
            lines.append(f'{k}:')
            for it in v:
                lines.append(f'  - {it}')
        else:
            sv = str(v)
            if any(c in sv for c in ':#"\''):  # 防 YAML 特殊字符破坏解析
                sv = '"' + sv.replace('"', "'") + '"'
            lines.append(f'{k}: {sv}')
    lines.append('---')
    return '\n'.join(lines)


def _fmt(v, nd=2, suffix=''):
    if v is None:
        return '-'
    try:
        return f'{float(v):.{nd}f}{suffix}'
    except (TypeError, ValueError):
        return str(v)


# ---------------------------------------------------------------- 命中合并
def merge_hits_by_code(results: list[dict]) -> list[dict]:
    """同一代码多策略命中 → 合并为一行（取最高分，策略号拼接，deviation/risk 取最优项）。"""
    by_code: dict[str, dict] = {}
    for r in results or []:
        code = str(r.get('code', ''))
        cur = by_code.get(code)
        if cur is None:
            item = dict(r)
            item['strategies'] = str(r.get('strategy_id', ''))
            item['strategy_ids'] = [r.get('strategy_id')]
            by_code[code] = item
            continue
        if (r.get('score') or 0) > (cur.get('score') or 0):
            best_fields = {k: r.get(k) for k in
                           ('score', 'deviation', 'risk', 'reason', 'strategy_name')}
            cur.update(best_fields)
        cur['strategies'] = f"{cur['strategies']}+{r.get('strategy_id', '')}".strip('+')
        cur['strategy_ids'].append(r.get('strategy_id'))
    out = sorted(by_code.values(),
                 key=lambda x: x.get('score') or 0, reverse=True)
    return out


def stock_label(code: str, name: str = '') -> str:
    name = (name or '').replace('/', '-').replace('\\', '-')
    return f'{code}-{name}' if name else code


# ---------------------------------------------------------------- 股票卡
def render_stock_card(hit: dict, analysis: dict | None = None) -> str:
    """单股知识卡：frontmatter 指标 + 逐策略触发理由 + 量化信号 + 风险。"""
    detail = hit.get('detail') or {}
    risk = hit.get('risk') or {}
    dev = hit.get('deviation') or {}
    quant = (analysis or {}).get('quant') or {}
    lines = [
        _fm({
            'type': 'stock_card',
            'code': hit.get('code'),
            'name': hit.get('name'),
            'industry': hit.get('industry'),
            'scan_date': hit.get('scan_date') or today(),
            'strategies': hit.get('strategies', ''),
            'score': _fmt(hit.get('score'), 1),
            'deviation': _fmt(dev.get('composite_score'), 1),
            'risk_level': risk.get('risk_level', ''),
        }),
        f"# 股票卡 {hit.get('code')} {hit.get('name') or ''}".strip(),
        '',
        f"> 扫描日期：{hit.get('scan_date') or today()}｜"
        f"触发策略：{hit.get('strategies', '')}（{hit.get('strategy_name', '')}）｜"
        f"综合偏离度 {_fmt(dev.get('composite_score'), 1)}｜"
        f"风险等级 {risk.get('risk_level', '-')}",
        '',
        '## 估值指标',
        '',
        '| 指标 | 数值 |',
        '| --- | --- |',
        f"| 现价 | {_fmt(detail.get('price'))} |",
        f"| PE-TTM | {_fmt(detail.get('pe_ttm'))} |",
        f"| PB | {_fmt(detail.get('pb'))} |",
        f"| ROE | {_fmt(detail.get('roe'), 1, '%')} |",
        f"| 总市值 | {_fmt(detail.get('total_mcap'), 0)} |",
        f"| 综合偏离度评分 | {_fmt(dev.get('composite_score'), 1)} |",
        f"| 风险评分 | {_fmt(risk.get('total_risk'), 1)}（{risk.get('risk_level', '-')}） |",
        '',
        '## 触发理由',
        '',
        str(hit.get('reason', '') or '（无）'),
    ]
    trigger_chain = dev.get('trigger_chain')
    if trigger_chain:
        lines += ['', '## 触发逻辑链', '']
        if isinstance(trigger_chain, list):
            lines += [f'- {t}' for t in trigger_chain]
        else:
            lines.append(str(trigger_chain))
    if quant:
        lines += ['', '## 量化信号', '',
                  f"- 聪明钱综合分：{_fmt(quant.get('smart_money_score'), 1)}",
                  f"- 资金流方向：{quant.get('fund_flow_direction', '-')}",
                  f"- 动量信号：{quant.get('momentum_signal', '-')}"]
        for note in quant.get('notes', []) or []:
            lines.append(f'- {note}')
    risk_factors = risk.get('risk_factors')
    if risk_factors:
        lines += ['', '## 风险提示', '']
        if isinstance(risk_factors, list):
            lines += [f'- {f}' for f in risk_factors]
        else:
            lines.append(str(risk_factors))
    lines += ['', '---',
              '*本卡片由 A 股估值偏离扫描器自动生成，仅为研究线索，不构成投资建议。*']
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------- 每日日报
def render_daily_digest(meta: dict, merged_hits: list[dict],
                        compare: dict | None = None,
                        tracking: dict | None = None,
                        top_n: int = 20) -> str:
    """每日扫描日报：统计 + TOP 命中表 + 新增/消失/连续 + 组合摘要 + 跟踪回顾。"""
    scan_date = meta.get('scan_date') or today()
    portfolio = meta.get('portfolio') or {}
    lines = [
        _fm({
            'type': 'scan_digest',
            'scan_date': scan_date,
            'backend': meta.get('backend', ''),
            'universe_size': meta.get('universe_size', ''),
            'hits': len(merged_hits),
        }),
        f'# 每日估值扫描日报 {scan_date}',
        '',
        f"> 数据后端：{meta.get('backend', '-')}｜扫描范围：{meta.get('universe_size', '-')} 只｜"
        f"命中：{len(merged_hits)} 只",
        '',
        '## TOP 命中（按评分降序）',
        '',
        '| 代码 | 名称 | 板块 | 策略 | 评分 | PE | PB | ROE | 风险 |',
        '| --- | --- | --- | --- | --- | --- | --- | --- | --- |',
    ]
    for h in merged_hits[:top_n]:
        risk = h.get('risk') or {}
        lines.append(
            f"| {h.get('code')} | {h.get('name', '')} | {h.get('industry', '-')} "
            f"| {h.get('strategies', '')} | {_fmt(h.get('score'), 1)} "
            f"| {_fmt((h.get('detail') or {}).get('pe_ttm'))} "
            f"| {_fmt((h.get('detail') or {}).get('pb'))} "
            f"| {_fmt((h.get('detail') or {}).get('roe'), 1)} "
            f"| {risk.get('risk_level', '-')} |")
    if portfolio:
        lines += ['', '## 组合摘要', '',
                  f"- HHI 行业集中度：{_fmt(portfolio.get('hhi_index'), 0)}"
                  f"（{portfolio.get('concentration_level', '-')}）",
                  f"- 组合健康度：{portfolio.get('health_level', '-')}（"
                  f"{_fmt(portfolio.get('health_score'), 1)}）",
                  f"- 市值加权偏离度：{_fmt(portfolio.get('weighted_deviation'), 1)}"]
        for alert in portfolio.get('alerts', []) or []:
            lines.append(f'- ⚠️ {alert}')
    if compare and compare.get('prev_date'):
        lines += ['', '## 与上一期对比', '',
                  f"- 上次扫描：{compare['prev_date']}",
                  f"- 🆕 新增命中（{len(compare.get('new', []))}个）："
                  + ('、'.join(compare['new'][:20]) or '无'),
                  f"- 🔁 连续命中（{len(compare.get('repeat', []))}个）："
                  + ('、'.join(compare['repeat'][:20]) or '无'),
                  f"- 👻 消失命中（{len(compare.get('gone', []))}个）："
                  + ('、'.join(compare['gone'][:20]) or '无')]
    if tracking and tracking.get('items'):
        lines += ['', '## 命中跟踪回顾（历史命中 → 现价验证）', '',
                  '| 代码 | 名称 | 首次命中 | 距今(交易日) | 命中价 | 现价 | 区间收益 | 结论 |',
                  '| --- | --- | --- | --- | --- | --- | --- | --- |']
        for t in tracking['items'][:top_n]:
            lines.append(
                f"| {t.get('code')} | {t.get('name', '')} | {t.get('first_hit_date')} "
                f"| {t.get('days_elapsed', '-')} | {_fmt(t.get('first_price'))} "
                f"| {_fmt(t.get('current_price'))} | {_fmt(t.get('return_pct'), 1, '%')} "
                f"| {t.get('outcome', '-')} |")
        summary = tracking.get('summary') or {}
        if summary:
            lines += ['',
                      f"> 跟踪 {summary.get('tracked', 0)} 只："
                      f"验证达标 {summary.get('passed', 0)} / "
                      f"验证失败 {summary.get('failed', 0)} / "
                      f"观察中 {summary.get('watching', 0)}（"
                      f"通过率 {summary.get('pass_rate', 0):.0f}%）"]
    lines += ['', '---',
              '*本日报由 A 股估值偏离扫描器自动生成，仅为研究线索，不构成投资建议。*']
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------- 板块 / 异动
def render_sector_note(hot_sector: dict | None, nav_sector: dict | None,
                       scan_date: str | None = None) -> str:
    """热门板块榜 + 净值便宜板块笔记。"""
    scan_date = scan_date or today()
    lines = [
        _fm({'type': 'sector_note', 'scan_date': scan_date}),
        f'# 板块扫描笔记 {scan_date}', '',
    ]
    if hot_sector:
        lines += ['## 热门板块榜', '',
                  '| 板块 | 热度分 | 等级 | 信号 | 主力净流入(亿) | 估值 | 象限 | 龙头 |',
                  '| --- | --- | --- | --- | --- | --- | --- | --- |']
        for h in hot_sector.get('hot_sectors', [])[:15]:
            lines.append(
                f"| {h.get('sector')} | {_fmt(h.get('heat_score'), 1)} "
                f"| {h.get('heat_level', '-')} | {h.get('signal', '-')} "
                f"| {_fmt((h.get('main_net_inflow') or 0) / 1e8, 2)} "
                f"| {h.get('valuation_level', '-')} | {h.get('quadrant', '-')} "
                f"| {h.get('leader_stock', '-')} |")
        divergences = hot_sector.get('divergences', []) or []
        if divergences:
            lines += ['', '## 热门板块估值偏离股（补涨候选）', '',
                      '| 代码 | 名称 | 板块 | 偏离分 | 便宜度 | 追高风险 |',
                      '| --- | --- | --- | --- | --- | --- |']
            for d in divergences[:15]:
                lines.append(
                    f"| {d.get('code')} | {d.get('name', '')} | {d.get('sector', '-')} "
                    f"| {_fmt(d.get('divergence_score'), 1)} "
                    f"| {_fmt(d.get('cheap_score'), 1)} "
                    f"| {'⚠️' if d.get('chase_risk') else '无'} |")
    if nav_sector:
        nav_list = nav_sector.get('nav_sectors', []) or []
        if nav_list:
            lines += ['', '## 净值便宜板块（ETF 折价聚合）', '',
                      '| 板块 | 平均折价 | ETF 数 | 信号 | 最优 ETF |',
                      '| --- | --- | --- | --- | --- |']
            for n in nav_list[:15]:
                lines.append(
                    f"| {n.get('sector')} | {_fmt(n.get('avg_discount'), 2, '%')} "
                    f"| {n.get('etf_count', '-')} | {n.get('signal', '-')} "
                    f"| {n.get('best_etf', '-')} |")
        cross = nav_sector.get('cross_sectors', []) or []
        if cross:
            lines += ['', f"**热门+净值折价双重信号**："
                          f"{'、'.join(c.get('sector', '') for c in cross)}"]
    lines += ['', '---', '*自动生成，仅为研究线索，不构成投资建议。*']
    return '\n'.join(lines) + '\n'


def render_anomaly_note(anomaly: dict | None, scan_date: str | None = None) -> str:
    """底部异动 + 资金监控笔记。"""
    scan_date = scan_date or today()
    lines = [
        _fm({'type': 'anomaly_note', 'scan_date': scan_date}),
        f'# 底部异动监控笔记 {scan_date}', '',
    ]
    if not anomaly:
        lines.append('（本期无异动数据）')
        return '\n'.join(lines) + '\n'
    summary = anomaly.get('summary') or {}
    if summary:
        lines += [f"> 检出 {summary.get('total', 0)} 只"
                  f"（强 {summary.get('strong', 0)} / 中 {summary.get('medium', 0)} / "
                  f"弱 {summary.get('weak', 0)}，资金共振 "
                  f"{summary.get('with_fund_resonance', 0)}）", '']
    alerts = anomaly.get('alerts', []) or []
    if alerts:
        lines += ['## 异动告警', '',
                  '| 代码 | 名称 | 类型 | 异动分 | 级别 | 底部分 | 量比 | 换手 | 资金 |',
                  '| --- | --- | --- | --- | --- | --- | --- | --- | --- |']
        for a in alerts[:20]:
            lines.append(
                f"| {a.get('code')} | {a.get('name', '')} | {a.get('anomaly_type', '-')} "
                f"| {_fmt(a.get('anomaly_score'), 0)} | {a.get('level', '-')} "
                f"| {_fmt(a.get('bottom_score'), 0)} | {_fmt(a.get('volume_ratio'), 2)} "
                f"| {_fmt(a.get('turnover_rate'), 1)} | {a.get('fund_signal') or '-'} |")
    fund = anomaly.get('fund_monitor') or {}
    flows = fund.get('continuous_flows', []) or fund.get('signals', []) or []
    if flows:
        lines += ['', '## 资金监控', '']
        for f in flows[:20]:
            if isinstance(f, dict):
                lines.append(
                    f"- {f.get('code')} {f.get('name', '')}：{f.get('signal', '-')} "
                    f"（连续 {f.get('consecutive_days', '-')} 日）")
    lines += ['', '---', '*自动生成，仅为研究线索，不构成投资建议。*']
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------- MOC
def render_moc(dates: list[str], merged_hits: list[dict], wikilinks: bool = False) -> str:
    """索引页：最近扫描日期 + 当前命中股列表（obsidian 可用双链）。"""
    lines = ['---', 'type: moc', '---', '# 估值扫描 MOC', '',
             '## 最近扫描', '']
    for d in dates[-15:][::-1]:
        lines.append(f'- 扫描日报 {d}')
    lines += ['', '## 当前命中', '']
    for h in merged_hits[:50]:
        label = stock_label(str(h.get('code')), h.get('name', ''))
        if wikilinks:
            lines.append(f"- [[{label}|{h.get('code')}]] {h.get('name', '')} "
                         f"（{h.get('strategies', '')}，{_fmt(h.get('score'), 0)} 分）")
        else:
            lines.append(f"- {label}（{h.get('strategies', '')}，"
                         f"{_fmt(h.get('score'), 0)} 分）")
    return '\n'.join(lines) + '\n'
