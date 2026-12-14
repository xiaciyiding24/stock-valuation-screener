#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清理 skill 内的 Python 缓存与报告产物（解决"禁止上传二进制文件"）。

v2.0.2 新增：解决"禁止上传二进制文件"问题（与 PNG 同一类）。
PNG 是图片，.pyc 是 Python 字节码，都是二进制文件 → 都不应在 skill 包内。
v2.5.1 扩展：同时清理 outputs/ 下的报告产物（xlsx/docx/pptx/pdf/json），
这类文件是扫描运行的临时输出，同样不应随 skill 包上传。

用法：
  python scripts/clean_pyc.py            # 清理当前 skill
  python scripts/clean_pyc.py --dry-run  # 仅显示，不删除
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent


def clean_pyc(root: Path, dry_run: bool = False) -> tuple[int, int]:
    """清理 root 下所有 __pycache__ 和 .pyc 文件。

    Returns: (清理目录数, 清理文件数)
    """
    n_dirs = 0
    n_files = 0
    # 找所有 __pycache__ 目录
    for cache_dir in root.rglob("__pycache__"):
        if not cache_dir.is_dir():
            continue
        pyc_files = list(cache_dir.glob("*.pyc"))
        if dry_run:
            print(f"[DRY-RUN] 目录: {cache_dir.relative_to(root)}（含 {len(pyc_files)} 个 .pyc）")
            n_dirs += 1
            n_files += len(pyc_files)
        else:
            for f in pyc_files:
                f.unlink()
                n_files += 1
            cache_dir.rmdir()
            n_dirs += 1
            print(f"[CLEAN] {cache_dir.relative_to(root)}")
    # 兜底：直接找散落的 .pyc（万一有不在 __pycache__ 内的）
    for pyc in root.rglob("*.pyc"):
        if "__pycache__" in str(pyc):
            continue
        if dry_run:
            print(f"[DRY-RUN] 散落: {pyc.relative_to(root)}")
            n_files += 1
        else:
            pyc.unlink()
            n_files += 1
            print(f"[CLEAN] {pyc.relative_to(root)}")
    return n_dirs, n_files


# outputs/ 下不应随包上传的报告产物后缀
_OUTPUT_EXTS = ("*.xlsx", "*.docx", "*.pptx", "*.pdf", "*.json", "*.png", "*.jpg")


def clean_outputs(root: Path, dry_run: bool = False) -> int:
    """清理 root/outputs 下的报告产物（扫描运行的临时输出）。

    Returns: 清理文件数
    """
    out_dir = root / "outputs"
    if not out_dir.is_dir():
        return 0
    n_files = 0
    for pattern in _OUTPUT_EXTS:
        for f in out_dir.glob(pattern):
            if not f.is_file():
                continue
            if dry_run:
                print(f"[DRY-RUN] 产物: outputs/{f.name}")
            else:
                f.unlink()
                print(f"[CLEAN] outputs/{f.name}")
            n_files += 1
    return n_files


def main():
    parser = argparse.ArgumentParser(
        description="清理 skill 内的 Python 缓存（解决二进制文件上传被拒）",
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="仅显示，不实际删除")
    parser.add_argument("--path", default=str(SKILL_DIR),
                        help="清理路径（默认 skill 根目录）")
    args = parser.parse_args()

    root = Path(args.path)
    if not root.exists():
        print(f"[ERROR] 路径不存在: {root}")
        return 1

    print(f"清理路径: {root}")
    print(f"模式: {'仅显示' if args.dry_run else '实际删除'}")
    print("-" * 60)

    n_dirs, n_files = clean_pyc(root, dry_run=args.dry_run)
    n_out = clean_outputs(root, dry_run=args.dry_run)

    print("-" * 60)
    if args.dry_run:
        print(f"[DRY-RUN] 共 {n_dirs} 个 __pycache__，{n_files} 个 .pyc，{n_out} 个报告产物")
    else:
        print(f"[OK] 清理完成：{n_dirs} 个目录 + {n_files} 个 .pyc + {n_out} 个报告产物")
    return 0


if __name__ == "__main__":
    sys.exit(main())
