#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validate_skill.py — 校验 skill 包自身的完整性（文档漂移防护）

检查项：
1. SKILL.md frontmatter 可解析、name 合法、description ≤ 1024 字符、触发词数量
2. SKILL.md 正文长度、Step 结构、检测流 / 默认值表 / 输出模板是否存在
3. 文档中引用的 references/、scripts/、config.yaml 路径是否真实存在
4. 文档中出现的 CLI 参数是否真的存在于对应脚本（按上下文逐条核对）
5. references/ 下是否存在从未被引用的孤儿文件

用法：
    python scripts/validate_skill.py            # 有问题时退出码为 1
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DOC_FILES = ["SKILL.md", "README.md", "agents/stock-valuation-screener.md"]
CLI_SCRIPTS = ["daily_scan.py", "reports_cli.py", "kb_cli.py", "voice_interface.py"]

problems: list[str] = []
notes: list[str] = []


def fail(msg: str) -> None:
    problems.append(msg)


def note(msg: str) -> None:
    notes.append(msg)


# ---------------------------------------------------------------- frontmatter
def check_frontmatter(skill_text: str) -> dict:
    print("=" * 70)
    print("1. FRONTMATTER")
    print("=" * 70)
    m = re.match(r"^---\n(.*?)\n---\n", skill_text, re.S)
    if not m:
        fail("SKILL.md: frontmatter 缺失或格式错误")
        return {}
    try:
        fm = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        fail(f"SKILL.md: frontmatter YAML 解析失败 -> {e}")
        return {}

    name = str(fm.get("name", ""))
    desc_raw = fm.get("description", "")
    desc = " ".join(desc_raw.split()) if isinstance(desc_raw, str) else " ".join(desc_raw)

    if not name:
        fail("SKILL.md: frontmatter 缺少 name")
    elif not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
        fail(f"SKILL.md: name 不合法 -> {name}")
    elif len(name) > 64:
        fail(f"SKILL.md: name 超长 -> {len(name)} > 64")

    if not desc:
        fail("SKILL.md: frontmatter 缺少 description")
    elif len(desc) > 1024:
        fail(f"SKILL.md: description 超长 -> {len(desc)} > 1024")

    triggers = [t for t in re.split(r"[、，,;；\n]", desc) if t.strip() and len(t.strip()) > 1]

    print(f"  name             : {name}  ({'valid' if re.fullmatch(r'[a-z0-9]+(-[a-z0-9]+)*', name) else 'INVALID'})")
    print(f"  description      : {len(desc)} chars (limit 1024)")
    print(f"  trigger phrases  : ~{len(triggers)} (need 5+)")
    print(f"  version          : {fm.get('version', '<none>')}")
    if len(triggers) < 5:
        fail(f"SKILL.md: 触发词过少 -> {len(triggers)}")
    return fm


# --------------------------------------------------------------------- body
def check_body(skill_text: str) -> None:
    print()
    print("=" * 70)
    print("2. BODY STRUCTURE")
    print("=" * 70)
    body = re.sub(r"^---\n.*?\n---\n", "", skill_text, count=1, flags=re.S)
    lines = body.splitlines()

    steps = re.findall(r"^## Step (\d+)[:：]\s*(.+)$", body, re.M)
    print(f"  body lines       : {len(lines)} (target < 300)")
    print(f"  steps            : {len(steps)}")
    for n, t in steps:
        print(f"      Step {n}: {t}")

    if len(lines) >= 300:
        fail(f"SKILL.md: 正文过长 -> {len(lines)} lines (target < 300)")
    if len(steps) < 5:
        fail(f"SKILL.md: Step 数量过少 -> {len(steps)} (need 5+)")
    nums = [int(n) for n, _ in steps]
    if nums and nums != list(range(1, len(nums) + 1)):
        fail(f"SKILL.md: Step 编号不连续 -> {nums}")

    checks = {
        "检测流 (Step 1 环境检测)": bool(re.search(r"^## Step 1[:：].*检测", body, re.M)),
        "参数默认值表": "默认值表" in body or "| 参数 | 默认值 |" in body,
        "输出模板": "输出结论给用户" in body and "免责声明" in body,
        "退出条件": body.count("退出条件") >= 3,
        "合规声明": "不构成任何投资建议" in body or "不构成投资建议" in body,
    }
    for label, ok in checks.items():
        print(f"  {label:<22}: {'yes' if ok else 'NO'}")
        if not ok:
            fail(f"SKILL.md: 缺少 {label}")
    if body.count("退出条件") < 3:
        fail(f"SKILL.md: 退出条件过少 -> {body.count('退出条件')} (need 3+)")


# --------------------------------------------------------------- references
def check_references() -> None:
    print()
    print("=" * 70)
    print("3. REFERENCE INTEGRITY")
    print("=" * 70)
    linked: set[str] = set()
    for doc in DOC_FILES:
        p = ROOT / doc
        if not p.exists():
            fail(f"{doc}: 文件不存在")
            continue
        text = p.read_text(encoding="utf-8")
        for pattern in (r"`(references/[\w./-]+\.md)`", r"`(scripts/[\w./-]+\.py)`", r"`(config\.yaml)`"):
            for ref in re.findall(pattern, text):
                if pattern.startswith(r"`(references"):
                    linked.add(ref)
                if not (ROOT / ref).exists():
                    fail(f"{doc}: 悬空引用 -> {ref}")

    print(f"  referenced files  : {len(linked)}")
    for r in sorted(linked):
        print(f"      OK  {r}")

    print("  orphan check:")
    for p in sorted((ROOT / "references").glob("*.md")):
        rel = f"references/{p.name}"
        if rel in linked:
            print(f"      linked  {rel}")
        else:
            print(f"      ORPHAN  {rel}")
            note(f"未被引用的参考文件: {rel}")


# --------------------------------------------------------------- cli flags
def _real_flags(script: str) -> set[str]:
    try:
        out = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / script), "--help"],
            capture_output=True, text=True, timeout=120,
            encoding="utf-8", errors="replace",
        ).stdout
    except Exception as e:
        fail(f"无法执行 scripts/{script} --help -> {e}")
        return set()
    return set(re.findall(r"(?<![\w-])--[a-z][a-z0-9-]+", out))


def check_cli_flags() -> None:
    print()
    print("=" * 70)
    print("4. CLI FLAG CROSS-CHECK")
    print("=" * 70)
    real: dict[str, set[str]] = {}
    for s in CLI_SCRIPTS:
        real[s] = _real_flags(s)
        print(f"  {s:<22}: {len(real[s])} flags")

    # Walk every fenced bash block in the docs; for each command line that
    # invokes one of the known scripts, check its flags against that script.
    checked = 0
    for doc in DOC_FILES:
        p = ROOT / doc
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8")
        for block in re.findall(r"```(?:bash|cmd)\n(.*?)```", text, re.S):
            for line in block.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                for script in CLI_SCRIPTS:
                    if script not in line:
                        continue
                    # only check the flags belonging to this script invocation
                    tail = line.split(script, 1)[1]
                    for fl in re.findall(r"(?<![\w-])--[a-z][a-z0-9-]+", tail):
                        checked += 1
                        if fl not in real[script]:
                            fail(f"{doc}: `{script}` 不支持参数 {fl}  ← {line[:90]}")
    print(f"  checked invocations: {checked}")

    # Flag values that are placeholders in docs must still be plausible
    print("  no-flag sanity:")
    for s in CLI_SCRIPTS:
        print(f"      {s:<22}: {sorted(real[s])}")


# --------------------------------------------------------------- plugin.json
def check_plugin() -> None:
    print()
    print("=" * 70)
    print("5. PLUGIN METADATA")
    print("=" * 70)
    p = ROOT / ".codebuddy-plugin" / "plugin.json"
    if not p.exists():
        note("未找到 .codebuddy-plugin/plugin.json（可选）")
        return
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        fail(f"plugin.json: JSON 解析失败 -> {e}")
        return
    print(f"  name    : {data.get('name')}")
    print(f"  version : {data.get('version')}")
    av = data.get("avatar")
    if av:
        # 头像由 build_expert_package.py 在打包时生成到 staging/avatars/，
        # skill 源目录**不应**包含二进制文件（上传系统会拒收）。
        # 因此这里检查的是"打包脚本会生成它"，而不是"源目录里有它"。
        builder = ROOT / "build_expert_package.py"
        generates = builder.exists() and "generate_avatar" in builder.read_text(encoding="utf-8")
        in_source = (ROOT / av).exists() or (ROOT / ".codebuddy-plugin" / av).exists()
        print(f"  avatar  : {av} "
              f"({'build-time generated' if generates else 'GENERATOR MISSING'})")
        if in_source:
            fail(f"skill 源目录含二进制文件 {av}——上传系统会拒收；"
                 f"头像应由 build_expert_package.py 在打包时生成")
        elif not generates:
            fail("build_expert_package.py 缺少 generate_avatar，无法产出头像")
    for key in ("agents",):
        for rel in data.get(key, []):
            target = (ROOT / ".codebuddy-plugin" / rel).resolve()
            alt = (ROOT / rel.lstrip("./")).resolve()
            if not target.exists() and not alt.exists():
                fail(f"plugin.json: {key} 指向的文件不存在 -> {rel}")


# ------------------------------------------------------------ binary files
BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".bmp", ".webp", ".tiff",
    ".zip", ".rar", ".7z", ".tar", ".gz", ".exe", ".dll", ".so", ".dylib",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".pyc", ".whl",
}


def check_no_binary_files() -> None:
    """skill 源目录禁止包含二进制文件。

    上传系统会以「不支持的文件类型: xxx（禁止上传二进制文件）」拒收整包。
    报告产物、图表 PNG、头像、.pyc 缓存都必须留在包外。
    """
    print()
    print("=" * 70)
    print("6. BINARY FILE GUARD")
    print("=" * 70)
    offenders = []
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT)
        parts = {x.lower() for x in rel.parts}
        if "node_modules" in parts or ".git" in parts:
            continue
        if p.suffix.lower() in BINARY_EXTS:
            offenders.append(f"{rel} ({p.stat().st_size // 1024}KB)")
    if offenders:
        for o in offenders:
            print(f"      FOUND  {o}")
        fail(f"skill 源目录含 {len(offenders)} 个二进制文件——上传会被拒收")
    else:
        print("  ✅ no binary files in skill source")
    caches = [str(p.relative_to(ROOT)) for p in ROOT.rglob("__pycache__") if p.is_dir()]
    caches += [str(p.relative_to(ROOT)) for p in ROOT.rglob(".pytest_cache") if p.is_dir()]
    if caches:
        for c in caches:
            print(f"      CACHE  {c}")
        fail(f"skill 源目录含缓存目录 {len(caches)} 个——运行 python scripts/clean_pyc.py 清理")
    else:
        print("  ✅ no __pycache__ / .pytest_cache")


# ------------------------------------------------------------------- report
def main() -> int:
    ap = argparse.ArgumentParser(description="校验 skill 包完整性")
    ap.add_argument("--quiet", action="store_true", help="只输出结论")
    args = ap.parse_args()

    skill_path = ROOT / "SKILL.md"
    if not skill_path.exists():
        print("SKILL.md 不存在", file=sys.stderr)
        return 2
    skill_text = skill_path.read_text(encoding="utf-8")

    if not args.quiet:
        check_frontmatter(skill_text)
        check_body(skill_text)
        check_references()
        check_cli_flags()
        check_plugin()
        check_no_binary_files()

    print()
    print("=" * 70)
    print("SUMMARY")
    print("=" * 70)
    if problems:
        print(f"  {len(problems)} problem(s):")
        for p in problems:
            print(f"    - {p}")
    else:
        print("  ✅ no blocking problems")
    if notes:
        print(f"  {len(notes)} note(s):")
        for n in notes:
            print(f"    - {n}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
