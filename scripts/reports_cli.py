#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报告生成 CLI 入口（reports_cli.py）。

v2.0 新增：统一调用 Excel / Word / PPT 报告生成器。
v2.2 扩展：+ HTML Dashboard；透传 portfolio / quality 字段（daily_scan --save-json 产物）。
v3.1.0 修复：补传 hot_sector / nav_sector——此前漏传，导致「从已有 JSON 补生成报告」
           会丢失 ⑬热门板块 / ⑭净值便宜板块 sheet 与 ⑰热门板块资金流图表。

用法：
  # 生成所有格式
  python scripts/reports_cli.py --input outputs/scan_results.json --format all

  # 仅生成 Excel
  python scripts/reports_cli.py --input scan_results.json --format excel

  # 自定义输出目录
  python scripts/reports_cli.py --input scan_results.json --output reports/

  # 不含图表
  python scripts/reports_cli.py --input scan_results.json --format word --no-charts

  # v2.2：含 HTML
  python scripts/reports_cli.py --input scan_results.json --format all --html-report

输入文件格式（JSON）：
  {
    "results": [...],
    "analyses": [...],
    "confidence": {...},
    "universe_size": 5400,
    "title": "...",
    "portfolio": {...},     # v2.2 可选
    "quality": {...},       # v2.2 可选
    "hot_sector": {...},    # v3.1.0 补传（热门板块分析结果）
    "nav_sector": {...}     # v3.1.0 补传（净值便宜板块分析结果）
  }
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

# v2.0.2: 禁止生成 .pyc 缓存文件（避免二进制文件被打包上传）
sys.dont_write_bytecode = True

# 把 skill 根目录加到 path
SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))


def _auto_clean_pyc() -> None:
    """v2.0.2: 自动清理 skill 内的 __pycache__ 和 .pyc（兜底防护）。"""
    try:
        for cache_dir in SKILL_DIR.rglob("__pycache__"):
            if not cache_dir.is_dir():
                continue
            for pyc in cache_dir.glob("*.pyc"):
                pyc.unlink(missing_ok=True)
            try:
                cache_dir.rmdir()
            except OSError:
                pass
        for pyc in SKILL_DIR.rglob("*.pyc"):
            if "__pycache__" not in str(pyc):
                pyc.unlink(missing_ok=True)
    except Exception:
        pass


_auto_clean_pyc()

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def main():
    parser = argparse.ArgumentParser(
        description="v2.0+ 多格式报告生成器（Excel/Word/PPT/HTML）",
    )
    parser.add_argument("--input", "-i", required=True,
                        help="扫描结果 JSON 文件路径")
    parser.add_argument("--output", "-o",
                        help="输出目录（默认与输入同目录）")
    parser.add_argument("--format", "-f", default="all",
                        choices=["excel", "word", "ppt", "html", "all"],
                        help="输出格式（默认 all）")
    parser.add_argument("--html-report", action="store_true",
                        help="v2.2：在指定格式之外额外生成 HTML Dashboard")
    parser.add_argument("--title", "-t", default="A股估值偏离扫描报告",
                        help="报告标题")
    parser.add_argument("--no-charts", action="store_true",
                        help="不生成图表（加速）")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="详细日志")

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    log = logging.getLogger("reports_cli")

    # 1. 加载扫描结果
    input_path = Path(args.input)
    if not input_path.exists():
        log.error("输入文件不存在: %s", input_path)
        return 1
    try:
        with open(input_path, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        log.error("JSON 解析失败: %s", e)
        return 1

    results = data.get("results", [])
    analyses = data.get("analyses", [])
    confidence = data.get("confidence", {})
    universe_size = data.get("universe_size", 0)
    title = data.get("title", args.title)
    # v2.2：组合/质量透传（daily_scan --save-json 产物携带）
    portfolio = data.get("portfolio")
    quality = data.get("quality")
    # v3.1.0 修复：热门板块/净值板块此前未透传，导致「从已有 JSON 补生成报告」
    # 会丢失 ⑬热门板块 / ⑭净值便宜板块 sheet 与 ⑰热门板块资金流图表。
    # daily_scan --save-json 产物已携带这两个字段。
    hot_sector = data.get("hot_sector")
    nav_sector = data.get("nav_sector")

    log.info("加载扫描结果: results=%d analyses=%d universe=%d",
             len(results), len(analyses), universe_size)

    if not results:
        log.warning("扫描结果为空，仍会生成空报告")

    # 2. 输出路径
    output_dir = Path(args.output) if args.output else input_path.parent
    output_dir.mkdir(parents=True, exist_ok=True)

    # 3. 按格式生成
    formats = ["excel", "word", "ppt"] if args.format == "all" else [args.format]
    want_html = args.html_report or args.format == "html"
    outputs: list[str] = []
    # v3.2：失败必须体现在退出码，避免「全部生成失败仍返回 0」
    failed: list[str] = []

    report_kwargs = dict(
        results=results,
        analyses=analyses,
        confidence=confidence,
        title=title,
        universe_size=universe_size,
        include_charts=not args.no_charts,
        portfolio=portfolio,
        quality=quality,
        hot_sector=hot_sector,
        nav_sector=nav_sector,
    )

    # 3.1 Excel
    if "excel" in formats:
        try:
            from reports_excel_reporter import ExcelReporter
            reporter = ExcelReporter()
            out = reporter.build(
                output_path=output_dir / f"{input_path.stem}.xlsx",
                **report_kwargs,
            )
            outputs.append(out)
            log.info("✓ Excel 已生成: %s", out)
        except Exception as e:
            failed.append("Excel")
            log.error("Excel 生成失败: %s", e, exc_info=True)

    # 3.2 Word
    if "word" in formats:
        try:
            from reports_word_reporter import WordReporter
            reporter = WordReporter()
            out = reporter.build(
                output_path=output_dir / f"{input_path.stem}.docx",
                **report_kwargs,
            )
            outputs.append(out)
            log.info("✓ Word 已生成: %s", out)
        except ImportError:
            if args.format == "word":
                failed.append("Word")
            log.warning("python-docx 未安装，跳过 Word 报告（pip install python-docx）")
        except Exception as e:
            failed.append("Word")
            log.error("Word 生成失败: %s", e, exc_info=True)

    # 3.3 PPT
    if "ppt" in formats:
        try:
            from reports_ppt_reporter import PPTReporter
            reporter = PPTReporter()
            out = reporter.build(
                output_path=output_dir / f"{input_path.stem}.pptx",
                **report_kwargs,
            )
            outputs.append(out)
            log.info("✓ PPT 已生成: %s", out)
        except ImportError:
            if args.format == "ppt":
                failed.append("PPT")
            log.warning("python-pptx 未安装，跳过 PPT 报告（pip install python-pptx）")
        except Exception as e:
            failed.append("PPT")
            log.error("PPT 生成失败: %s", e, exc_info=True)

    # 3.4 HTML（v2.2 新增）
    if want_html:
        try:
            from reports_html_reporter import HTMLReporter
            reporter = HTMLReporter()
            out = reporter.build(
                output_path=output_dir / f"{input_path.stem}.html",
                **report_kwargs,
            )
            outputs.append(out)
            log.info("✓ HTML 已生成: %s", out)
        except Exception as e:
            failed.append("HTML")
            log.error("HTML 生成失败: %s", e, exc_info=True)

    # 4. 汇总
    print()
    print("=" * 60)
    print("多格式报告生成完成" if not failed else "多格式报告生成完成（部分失败）")
    print(f"  扫描结果: {len(results)} 条")
    print(f"  估值分析: {len(analyses)} 条")
    print(f"  输出目录: {output_dir}")
    for out in outputs:
        size_kb = Path(out).stat().st_size / 1024
        print(f"  ✓ {Path(out).name}  ({size_kb:.1f} KB)")
    if failed:
        print(f"  ❌ 失败格式: {'、'.join(failed)}")
    print("=" * 60)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
