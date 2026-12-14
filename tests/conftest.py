#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pytest 全局配置 / 测试夹具。"""
import sys
from pathlib import Path

# v2.0.2: 禁止生成 .pyc 缓存文件（避免二进制文件被打包上传）
sys.dont_write_bytecode = True

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))
