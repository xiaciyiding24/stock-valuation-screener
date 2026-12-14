#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.1.0 回归测试套件。

聚焦「skill 包自身的可维护性」——v3.1.0 把 SKILL.md 从 942 行的更新日志堆叠
重构为 8 步工作流 + 独立 references，并把文档漂移防护固化为可执行断言：

- strategy 名称归一：--strategies 别名（historical_low 等）生效，
  未知名称告警而非静默丢弃（v3.1.0 修复的静默失败）
- SKILL.md 结构：frontmatter 可解析、description ≤1024、Step 编号连续、
  正文长度受控、检测流/默认值表/输出模板存在
- 引用完整性：文档中引用的 references/ scripts/ config.yaml 均真实存在，
  references/ 下无孤儿文件
- CLI 文档一致性：文档里出现的每个脚本参数都真实存在于对应 CLI
- 版本一致性（自 v3.1 起由本文件接管）
"""
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import daily_scan  # noqa: E402

DOC_FILES = ["SKILL.md", "README.md", "agents/stock-valuation-screener.md"]
CLI_SCRIPTS = ["daily_scan.py", "reports_cli.py", "kb_cli.py", "voice_interface.py"]


@pytest.fixture(scope="module")
def skill_md_text():
    return (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def frontmatter(skill_md_text):
    m = re.match(r"^---\n(.*?)\n---\n", skill_md_text, re.S)
    assert m, "SKILL.md frontmatter 缺失或格式错误"
    return yaml.safe_load(m.group(1))


# ============================================================
# 1. strategy 名称归一（v3.1.0 新增，静默丢弃 bug 回归）
# ============================================================

class TestStrategyNameNormalization:
    """--strategies 之前直接做集合交集，未知/别名名称被静默丢弃。"""

    def test_internal_names_unchanged(self):
        got = daily_scan._normalize_strategy_names(["absolute", "relative"])
        assert got == {"absolute", "relative"}

    @pytest.mark.parametrize("alias,expected", [
        ("absolute_value", "absolute"),
        ("relative_value", "relative"),
        ("historical_low", "historical"),
        ("event_drive", "event"),
        ("dividend_yield", "dividend"),
        ("etf_discount", "etf"),
        ("nav_sector", "nav"),
    ])
    def test_config_key_aliases_resolve(self, alias, expected):
        """config.yaml 里的配置键名也可以直接当策略名用。"""
        got = daily_scan._normalize_strategy_names([alias])
        assert expected in got, f"别名 {alias} 应解析为 {expected}，实际 {got}"

    def test_alias_and_internal_name_equivalent(self):
        a = daily_scan._normalize_strategy_names(["historical_low", "event_drive"])
        b = daily_scan._normalize_strategy_names(["historical", "event"])
        assert a == b

    def test_case_and_whitespace_insensitive(self):
        got = daily_scan._normalize_strategy_names(["  ABSOLUTE ", "Relative", " etf "])
        assert got == {"absolute", "relative", "etf"}

    def test_unknown_name_is_dropped_not_fatal(self):
        got = daily_scan._normalize_strategy_names(["absolute", "bogus"])
        assert got == {"absolute"}
        assert "bogus" not in got

    def test_empty_input(self):
        assert daily_scan._normalize_strategy_names([]) == set()
        assert daily_scan._normalize_strategy_names(["", "  "]) == set()

    def test_all_legal_names_accepted(self):
        for name in daily_scan._STRATEGY_NAMES:
            assert name in daily_scan._normalize_strategy_names([name])


# ============================================================
# 2. SKILL.md 结构约束
# ============================================================

class TestSkillStructure:
    def test_frontmatter_parses(self, frontmatter):
        assert isinstance(frontmatter, dict)
        assert frontmatter.get("name") == "stock-valuation-screener"

    def test_description_within_limit(self, frontmatter):
        desc = frontmatter.get("description", "")
        flat = " ".join(desc.split()) if isinstance(desc, str) else " ".join(desc)
        assert flat, "description 为空"
        assert len(flat) <= 1024, f"description 超长：{len(flat)} > 1024"

    def test_description_has_many_triggers(self, frontmatter):
        desc = frontmatter.get("description", "")
        triggers = [t for t in re.split(r"[、，,;；\n]", desc) if t.strip() and len(t.strip()) > 1]
        assert len(triggers) >= 5, f"触发词过少：{len(triggers)}"

    def test_body_length_controlled(self, skill_md_text):
        body = re.sub(r"^---\n.*?\n---\n", "", skill_md_text, count=1, flags=re.S)
        lines = len(body.splitlines())
        assert lines < 300, f"SKILL.md 正文过长：{lines} 行（目标 < 300）"

    def test_steps_are_numbered_and_sequential(self, skill_md_text):
        body = re.sub(r"^---\n.*?\n---\n", "", skill_md_text, count=1, flags=re.S)
        nums = [int(n) for n in re.findall(r"^## Step (\d+)[:：]", body, re.M)]
        assert len(nums) >= 5, f"Step 数量过少：{len(nums)}"
        assert nums == list(range(1, len(nums) + 1)), f"Step 编号不连续：{nums}"

    def test_has_detection_flow(self, skill_md_text):
        assert re.search(r"^## Step 1[:：].*检测", skill_md_text, re.M), "Step 1 缺少环境检测流"

    def test_has_defaults_table(self, skill_md_text):
        assert "默认值表" in skill_md_text or "| 参数 | 默认值 |" in skill_md_text

    def test_has_output_template(self, skill_md_text):
        assert "输出结论给用户" in skill_md_text
        assert "免责声明" in skill_md_text

    def test_has_exit_conditions(self, skill_md_text):
        assert skill_md_text.count("退出条件") >= 3

    def test_has_compliance_statement(self, skill_md_text):
        assert "不构成任何投资建议" in skill_md_text or "不构成投资建议" in skill_md_text

    def test_documents_matplotlib_silent_fallback(self):
        """matplotlib/numpy 缺失时 Excel 会静默回退 v1.x 精简版——文档必须写明。

        该降级由模块级 import 触发，`--no-charts` 无法规避，属于用户最容易
        踩到的"报告看着正常其实少了 sheet"的坑。
        """
        skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        assert "matplotlib" in skill_md
        assert "回退" in skill_md, "SKILL.md 应说明 matplotlib 缺失时的 Excel 回退行为"

    def test_reports_all_is_three_not_four(self):
        """--report-format all = Excel+Word+PPT 三件套；HTML 需另加 --html-report。"""
        skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        assert "三件套" in skill_md, "SKILL.md 应说明 all 是三件套而非四件套"
        assert "--html-report" in skill_md


# ============================================================
# 3. 引用完整性
# ============================================================

class TestReferenceIntegrity:
    def test_referenced_files_exist(self):
        for doc in DOC_FILES:
            p = SKILL_DIR / doc
            assert p.exists(), f"{doc} 不存在"
            text = p.read_text(encoding="utf-8")
            for pattern in (r"`(references/[\w./-]+\.md)`", r"`(scripts/[\w./-]+\.py)`", r"`(config\.yaml)`"):
                for ref in re.findall(pattern, text):
                    assert (SKILL_DIR / ref).exists(), f"{doc}: 悬空引用 {ref}"

    def test_no_orphan_reference_files(self):
        linked = set()
        for doc in DOC_FILES:
            p = SKILL_DIR / doc
            if not p.exists():
                continue
            text = p.read_text(encoding="utf-8")
            linked.update(re.findall(r"`(references/[\w./-]+\.md)`", text))
        for p in (SKILL_DIR / "references").glob("*.md"):
            rel = f"references/{p.name}"
            assert rel in linked, f"{rel} 未被任何文档引用（孤儿文件）"

    def test_documented_python_import_paths_are_valid(self):
        """文档中的扁平化导入路径必须真实可用（旧的 `from utils import` 已失效）。"""
        for mod, fn in [
            ("utils_valuation_analyzer", "compute_valuation_deviation"),
            ("utils_risk_analyzer", "compute_risk_score"),
            ("utils_dcf_simplified", "estimate_intrinsic_value"),
            ("utils_dcf_simplified", "estimate_intrinsic_ddm"),
            ("utils_opportunity_confidence", "aggregate_confidence"),
            ("utils_data_validator", "validate_all"),
        ]:
            m = __import__(mod)
            assert hasattr(m, fn), f"{mod}.{fn} 不存在"

    def test_no_stale_package_import_in_docs(self):
        for doc in DOC_FILES:
            p = SKILL_DIR / doc
            if not p.exists():
                continue
            text = p.read_text(encoding="utf-8")
            assert "from utils import" not in text, \
                f"{doc}: 仍使用已失效的 `from utils import`（模块已扁平化）"


# ============================================================
# 4. CLI 文档一致性
# ============================================================

class TestCliDocConsistency:
    @pytest.fixture(scope="class")
    def real_flags(self):
        flags = {}
        for s in CLI_SCRIPTS:
            out = subprocess.run(
                [sys.executable, str(SKILL_DIR / "scripts" / s), "--help"],
                capture_output=True, text=True, timeout=120,
                encoding="utf-8", errors="replace",
            ).stdout
            flags[s] = set(re.findall(r"(?<![\w-])--[a-z][a-z0-9-]+", out))
        return flags

    def test_documented_flags_exist(self, real_flags):
        checked = 0
        for doc in DOC_FILES:
            p = SKILL_DIR / doc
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
                        tail = line.split(script, 1)[1]
                        for fl in re.findall(r"(?<![\w-])--[a-z][a-z0-9-]+", tail):
                            checked += 1
                            assert fl in real_flags[script], \
                                f"{doc}: {script} 不支持 {fl}"
        assert checked > 0, "未发现任何 CLI 调用样例"

    def test_no_removed_flags_in_docs(self):
        """v3.1.0 之前 agent 与文档中出现过这些不存在的 flag。

        只检查**实际命令行**（bash 代码块内），散文里"该 flag 不存在"的
        反例说明是允许的——troubleshooting.md 正是在做这件事。
        """
        forbidden = ["--mode", "--hot-sector", "--anomaly", "--capital-flow", "--targets"]
        for doc in DOC_FILES:
            p = SKILL_DIR / doc
            if not p.exists():
                continue
            text = p.read_text(encoding="utf-8")
            for block in re.findall(r"```(?:bash|cmd|sh)\n(.*?)```", text, re.S):
                for line in block.splitlines():
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    for bad in forbidden:
                        assert bad not in line, f"{doc}: 命令行仍使用不存在的参数 {bad} -> {line[:80]}"

    def test_no_stale_runtests_reference(self):
        """测试入口统一走 pytest；不得有命令去跑不存在的 runtests.py。"""
        for doc in DOC_FILES:
            p = SKILL_DIR / doc
            if not p.exists():
                continue
            text = p.read_text(encoding="utf-8")
            for block in re.findall(r"```(?:bash|cmd|sh)\n(.*?)```", text, re.S):
                for line in block.splitlines():
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    assert "runtests.py" not in line, \
                        f"{doc}: 命令行仍引用不存在的 runtests.py -> {line[:80]}"


# ============================================================
# 5. 版本一致性（自 v3.1 起由本文件接管）
# ============================================================

class TestVersion:
    def test_skill_version_is_31x(self, skill_md_text):
        m = re.search(r"^version:\s*(\d+\.\d+\.\d+)", skill_md_text, re.M)
        assert m, "SKILL.md frontmatter 缺 version"
        # v3.2 起由版本断言的最新接管方放宽；精确版本一致性仍由 plugin.json 测试保证
        assert m.group(1).startswith(("3.1", "3.2")), f"版本应为 3.1+/3.2+，实际 {m.group(1)}"

    def test_plugin_version_matches_skill(self, skill_md_text):
        import json
        p = SKILL_DIR / ".codebuddy-plugin" / "plugin.json"
        if not p.exists():
            pytest.skip("非插件发行形态")
        data = json.loads(p.read_text(encoding="utf-8"))
        m = re.search(r"^version:\s*(\d+\.\d+\.\d+)", skill_md_text, re.M)
        assert data.get("version") == m.group(1), \
            f"plugin.json 版本 {data.get('version')} 与 SKILL.md {m.group(1)} 不一致"

    def test_avatar_is_generated_at_build_time(self):
        """头像由打包脚本生成，skill 源目录**不得**包含该 PNG。

        上传系统会以「不支持的文件类型: expert.png（禁止上传二进制文件）」
        拒收整包；build_expert_package.py 会在 staging/avatars/ 里生成它。
        """
        import json
        p = SKILL_DIR / ".codebuddy-plugin" / "plugin.json"
        if not p.exists():
            pytest.skip("非插件发行形态")
        data = json.loads(p.read_text(encoding="utf-8"))
        av = data.get("avatar")
        if not av:
            pytest.skip("未声明 avatar")
        assert not (SKILL_DIR / av).exists(), \
            f"skill 源目录不得包含二进制头像 {av}（上传系统会拒收）"
        builder = SKILL_DIR / "build_expert_package.py"
        assert builder.exists(), "缺少 build_expert_package.py，无法生成头像"
        assert "generate_avatar" in builder.read_text(encoding="utf-8"), \
            "build_expert_package.py 缺少 generate_avatar"

    def test_skill_source_has_no_binary_files(self):
        """skill 源目录禁止任何二进制文件（上传系统硬性拒收）。"""
        binary_exts = {
            ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".bmp", ".webp",
            ".zip", ".rar", ".7z", ".tar", ".gz", ".exe", ".dll", ".so",
            ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
            ".mp3", ".mp4", ".wav", ".avi", ".mov", ".pyc", ".whl",
        }
        offenders = []
        for p in SKILL_DIR.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(SKILL_DIR)
            if ".git" in {x.lower() for x in rel.parts}:
                continue
            if rel.as_posix() == "assets/cover.png":
                continue  # README 功能配图：唯一豁免的文档资产
            if p.suffix.lower() in binary_exts:
                offenders.append(f"{rel} ({p.stat().st_size} bytes)")
        assert not offenders, "skill 源目录含二进制文件（上传会被拒收）:\n" + "\n".join(offenders)

    def test_skill_source_has_no_cache_dirs(self):
        """__pycache__ / .pytest_cache 同样会污染包体。"""
        leftovers = []
        for name in ("__pycache__", ".pytest_cache"):
            for p in SKILL_DIR.rglob(name):
                if p.is_dir():
                    leftovers.append(str(p.relative_to(SKILL_DIR)))
        assert not leftovers, "skill 源目录含缓存目录（请运行 scripts/clean_pyc.py）:\n" + "\n".join(leftovers)


# ============================================================
# 6. 报告数据透传（v3.1.0 修复：reports_cli 漏传热门/净值板块）
# ============================================================

class TestReportPassthrough:
    """reports_cli 补生成报告时，必须把 JSON 里的板块分析数据透传给 reporter。

    v3.1.0 之前只透传 portfolio / quality，导致从已有 JSON 补生成的 Excel
    缺少 ⑬热门板块 / ⑭净值便宜板块 sheet 与 ⑰热门板块资金流图表。
    """

    def test_reports_cli_passes_hot_and_nav_sector(self):
        import reports_cli

        src = (SKILL_DIR / "scripts" / "reports_cli.py").read_text(encoding="utf-8")
        assert 'hot_sector = data.get("hot_sector")' in src, "reports_cli 未读取 hot_sector"
        assert 'nav_sector = data.get("nav_sector")' in src, "reports_cli 未读取 nav_sector"
        assert "hot_sector=hot_sector" in src, "reports_cli 未透传 hot_sector 给 reporter"
        assert "nav_sector=nav_sector" in src, "reports_cli 未透传 nav_sector 给 reporter"
        assert hasattr(reports_cli, "main")

    def test_reporters_accept_hot_and_nav_sector(self):
        """四个 reporter 都必须接受 hot_sector / nav_sector 关键字。"""
        import inspect

        from reports_excel_reporter import ExcelReporter
        from reports_html_reporter import HTMLReporter
        from reports_ppt_reporter import PPTReporter
        from reports_word_reporter import WordReporter

        for cls in (ExcelReporter, WordReporter, PPTReporter, HTMLReporter):
            params = inspect.signature(cls.build).parameters
            assert "hot_sector" in params, f"{cls.__name__}.build 缺 hot_sector"
            assert "nav_sector" in params, f"{cls.__name__}.build 缺 nav_sector"


class TestV320CliFailureStatus:
    """v3.2：CLI 失败不能再静默返回 0。"""

    def test_reports_cli_returns_nonzero_on_failure(self, tmp_path, monkeypatch, capsys):
        import json
        import reports_cli
        import reports_excel_reporter

        payload = tmp_path / "scan.json"
        payload.write_text(json.dumps({"results": [], "analyses": []}, ensure_ascii=False),
                           encoding="utf-8")

        class BrokenReporter:
            def build(self, **kwargs):
                raise RuntimeError("boom")

        monkeypatch.setattr(reports_excel_reporter, "ExcelReporter", BrokenReporter)
        monkeypatch.setattr("sys.argv", [
            "reports_cli.py", "--input", str(payload), "--format", "excel"])
        assert reports_cli.main() == 1
        assert "失败格式" in capsys.readouterr().out


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
