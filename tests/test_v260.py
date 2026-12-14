#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2.6.0 回归测试套件。

聚焦两大增强方向：
- 性能优化：全市场快照价格进程内缓存（修复每股重复拉取 spot 的缺陷）+
  sample JSON mtime 记忆化 + 个股资金流/ETF 磁盘缓存 + 阶段计时（timings）+
  多格式报告并行生成 + --benchmark
- 语音交互：口语指令解析（含中文数字代码/无 \\b 词边界提取）+
  TTS/STT 分层降级（pyttsx3→SAPI→文本）+ VoiceAssistant 会话 +
  DefaultExecutor 接真实分析流程 + config.yaml voice 节
"""
import re
import sys
import time
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))
sys.path.insert(0, str(SKILL_DIR / "scripts" / "strategies"))

import data_fetcher  # noqa: E402
import voice_interface as vi  # noqa: E402
from voice_interface import Command
from voice_interface import DefaultExecutor
from voice_interface import Listener
from voice_interface import Speaker
from voice_interface import VoiceAssistant
from voice_interface import cn_digits_to_arabic
from voice_interface import extract_stock_code
from voice_interface import normalize_text
from voice_interface import parse_command


# ============================================================
# 1. 文本归一化 + 股票代码提取
# ============================================================

class TestNormalize:
    def test_fullwidth_to_halfwidth(self):
        assert normalize_text("６００５１９") == "600519"

    def test_punct_removed(self):
        assert normalize_text("扫描一下！！今天，的机会？") == "扫描一下 今天 的机会"

    def test_lowercased(self):
        assert normalize_text("HELLO World") == "hello world"

    def test_empty(self):
        assert normalize_text("") == ""
        assert normalize_text(None) == ""


class TestCodeExtraction:
    def test_arabic_code(self):
        assert extract_stock_code("分析600519") == "600519"

    def test_chinese_context_no_word_boundary(self):
        """Unicode 下汉字也是单词字符，\\b 会失效；必须用数字守卫。"""
        assert extract_stock_code("贵州茅台600519股价") == "600519"
        assert extract_stock_code("股600519元") == "600519"

    def test_cn_digit_readout(self):
        assert extract_stock_code("六零零五一九") == "600519"
        assert extract_stock_code("看看幺零零零零一") == "100001"

    def test_seven_digits_not_code(self):
        assert extract_stock_code("6005190") is None

    def test_no_code(self):
        assert extract_stock_code("热门板块") is None
        assert extract_stock_code("") is None

    def test_cn_digits_passthrough_non_digits(self):
        assert cn_digits_to_arabic("abc一二") == "abc12"


# ============================================================
# 2. 口语指令解析
# ============================================================

class TestParseCommand:
    def test_scan_intents(self):
        for t in ("扫描一下", "跑一遍", "今天有什么机会", "帮我每日扫描"):
            assert parse_command(t).action == "scan", t

    def test_hot_sector(self):
        assert parse_command("热门板块").action == "hot_sector"
        assert parse_command("板块资金流怎么样").action == "hot_sector"

    def test_anomaly(self):
        assert parse_command("底部异动").action == "anomaly"
        assert parse_command("有没有放量异动的股票").action == "anomaly"

    def test_fund_monitor(self):
        assert parse_command("资金监控").action == "fund_monitor"
        assert parse_command("主力资金在吸筹吗").action == "fund_monitor"

    def test_report_with_format(self):
        c = parse_command("生成word报告")
        assert c.action == "report" and c.report_format == "word"
        c = parse_command("导出表格")
        assert c.action == "report" and c.report_format == "excel"
        c = parse_command("出个网页报告")
        assert c.action == "report" and c.report_format == "html"
        c = parse_command("生成报告")
        assert c.action == "report" and c.report_format == "excel"

    def test_analyze_by_code(self):
        c = parse_command("分析一下600519")
        assert c.action == "analyze" and c.code == "600519"

    def test_analyze_by_cn_code(self):
        c = parse_command("看看六零零五一九")
        assert c.action == "analyze" and c.code == "600519"

    def test_analyze_by_name(self):
        c = parse_command("看看茅台")
        assert c.action == "analyze" and c.code is None
        assert c.stock_query == "茅台"

    def test_bare_code_means_analyze(self):
        c = parse_command("600519")
        assert c.action == "analyze" and c.code == "600519"

    def test_help_and_quit(self):
        assert parse_command("帮助").action == "help"
        assert parse_command("你会什么").action == "help"
        assert parse_command("退出").action == "quit"
        assert parse_command("再见").action == "quit"

    def test_unknown(self):
        assert parse_command("今天天气不错").action == "unknown"
        assert parse_command("").action == "unknown"

    def test_priority_quit_over_scan(self):
        assert parse_command("扫描完就退出").action == "quit"

    def test_priority_hot_over_fund(self):
        # 「板块资金」归热门板块，「资金监控」归资金意图
        assert parse_command("板块资金").action == "hot_sector"
        assert parse_command("资金监控").action == "fund_monitor"


# ============================================================
# 3. Speaker / Listener 分层降级
# ============================================================

class TestSpeaker:
    def test_engine_off(self, capsys):
        spk = Speaker(engine="off")
        spk.say("测试")
        assert spk.last_used == "off"
        assert "测试" in capsys.readouterr().out  # 终端仍可见

    def test_pyttsx3_preferred(self, monkeypatch):
        spk = Speaker(engine="auto")
        monkeypatch.setattr(spk, "_try_pyttsx3", lambda text: True)
        spk.say("你好")
        assert spk.last_used == "pyttsx3"

    def test_fallback_to_sapi(self, monkeypatch):
        spk = Speaker(engine="auto")
        monkeypatch.setattr(spk, "_try_pyttsx3", lambda text: False)
        called = []
        monkeypatch.setattr(vi, "sapi_speak", lambda text: called.append(text))
        spk.say("你好")
        assert spk.last_used == "sapi" and called == ["你好"]

    def test_fallback_to_print(self, monkeypatch):
        def boom(text):
            raise RuntimeError("no sapi")
        spk = Speaker(engine="auto")
        monkeypatch.setattr(spk, "_try_pyttsx3", lambda text: False)
        monkeypatch.setattr(vi, "sapi_speak", boom)
        spk.say("你好")
        assert spk.last_used == "print"

    def test_empty_text_noop(self):
        spk = Speaker(engine="off")
        spk.say("")
        assert spk.last_used is None


class TestListener:
    def test_text_engine_uses_input(self, monkeypatch):
        lst = Listener(engine="text")
        monkeypatch.setattr("builtins.input", lambda prompt="": "扫描一下")
        assert lst.listen() == "扫描一下"
        assert lst.last_used == "text"

    def test_auto_falls_back_to_input(self, monkeypatch):
        lst = Listener(engine="auto")
        monkeypatch.setattr(lst, "_try_sr", lambda: None)
        monkeypatch.setattr(vi, "sapi_listen", lambda timeout=8.0: "")
        monkeypatch.setattr("builtins.input", lambda prompt="": "退出")
        assert lst.listen() == "退出"
        assert lst.last_used == "text"

    def test_sr_preferred(self, monkeypatch):
        lst = Listener(engine="auto")
        monkeypatch.setattr(lst, "_try_sr", lambda: "热门板块")
        assert lst.listen() == "热门板块"
        assert lst.last_used == "sr"

    def test_eof_returns_quit(self, monkeypatch):
        def eof(prompt=""):
            raise EOFError
        lst = Listener(engine="text")
        monkeypatch.setattr("builtins.input", eof)
        assert lst.listen() == "退出"


# ============================================================
# 4. VoiceAssistant 会话（注入假执行器）
# ============================================================

class _FakeExecutor:
    def __init__(self):
        self.calls = []

    def scan(self):
        self.calls.append("scan")
        return "扫描完成"

    def hot_sectors(self):
        self.calls.append("hot_sector")
        return "热门板块结果"

    def anomaly(self):
        self.calls.append("anomaly")
        return "异动结果"

    def fund_monitor(self, limit=20):
        self.calls.append("fund_monitor")
        return "资金结果"

    def analyze_stock(self, code, name_query):
        self.calls.append(("analyze", code, name_query))
        return "分析结果"

    def report(self, fmt="excel"):
        self.calls.append(("report", fmt))
        return f"{fmt}报告完成"


class _FakeSpeaker:
    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)


class _ScriptedReader:
    def __init__(self, lines):
        self.lines = list(lines)

    def listen(self, prompt=""):
        return self.lines.pop(0) if self.lines else "退出"


class TestVoiceAssistant:
    def _make(self, lines):
        ex = _FakeExecutor()
        spk = _FakeSpeaker()
        ast = VoiceAssistant(executor=ex, speaker=spk,
                             listener=_ScriptedReader(lines))
        return ast, ex, spk

    def test_dispatch_all_intents(self):
        ast, ex, _ = self._make([])
        assert "扫描完成" == ast.handle_text("扫描一下")
        assert "热门板块结果" == ast.handle_text("热门板块")
        assert "异动结果" == ast.handle_text("底部异动")
        assert "资金结果" == ast.handle_text("资金监控")
        assert "word报告完成" == ast.handle_text("生成word报告")
        assert "分析结果" == ast.handle_text("分析600519")
        assert "再见" in ast.handle_text("退出")
        assert "没听懂" in ast.handle_text("今天天气不错")
        assert ex.calls[:6] == [
            "scan", "hot_sector", "anomaly", "fund_monitor",
            ("report", "word"), ("analyze", "600519", None),
        ]

    def test_executor_error_is_caught(self):
        ast, _, _ = self._make([])

        def boom():
            raise RuntimeError("数据源挂了")
        ast.executor.scan = boom
        reply = ast.handle_text("扫描一下")
        assert "执行出错" in reply and "数据源挂了" in reply

    def test_run_loop_until_quit(self):
        ast, ex, spk = self._make(["热门板块", "退出"])
        rc = ast.run()
        assert rc == 0
        assert ex.calls == ["hot_sector"]
        # 欢迎语 + 2 条回复
        assert len(spk.said) == 3
        assert "再见" in spk.said[-1]

    def test_max_turns_guard(self):
        ast, _, _ = self._make(["热门板块"] * 10)
        ast.max_turns = 2
        rc = ast.run()
        assert rc == 0 and ast.turns == 2


# ============================================================
# 5. DefaultExecutor 端到端（demo 模式）
# ============================================================

class TestDefaultExecutorDemo:
    def setup_method(self):
        self.ex = DefaultExecutor(demo=True)

    def test_analyze_by_code(self):
        reply = self.ex.analyze_stock("600519", None)
        assert "600519" in reply
        assert "偏离度" in reply
        assert "不构成投资建议" in reply

    def test_analyze_by_name(self):
        reply = self.ex.analyze_stock(None, "茅台")
        assert "600519" in reply

    def test_analyze_not_found(self):
        reply = self.ex.analyze_stock("999999", None)
        assert "没找到" in reply

    def test_hot_sectors(self):
        reply = self.ex.hot_sectors()
        assert isinstance(reply, str) and reply

    def test_anomaly(self):
        reply = self.ex.anomaly()
        assert isinstance(reply, str) and reply

    def test_fund_monitor(self):
        reply = self.ex.fund_monitor()
        assert isinstance(reply, str) and reply


class TestVoiceConfig:
    def test_config_yaml_has_voice_section(self):
        import yaml
        cfg = yaml.safe_load(
            (SKILL_DIR / "config.yaml").read_text(encoding="utf-8"))
        v = cfg["voice"]
        assert v["enabled"] is True
        assert v["tts"] == "auto" and v["stt"] == "auto"

    def test_load_voice_config_defaults(self):
        v = vi._load_voice_config()
        assert v["enabled"] is True
        assert "stt_timeout" in v

    def test_disabled_session_returns_1(self, monkeypatch):
        monkeypatch.setattr(vi, "_load_voice_config",
                            lambda: {"enabled": False})
        assert vi.run_voice_session(demo=True) == 1


# ============================================================
# 6. 性能优化
# ============================================================

class _FakeRow(dict):
    pass


class _FakeDF:
    def __init__(self, rows):
        self._rows = rows

    def iterrows(self):
        for i, r in enumerate(self._rows):
            yield i, _FakeRow(r)


class TestSpotPriceCache:
    def setup_method(self):
        data_fetcher.clear_perf_caches()

    def teardown_method(self):
        data_fetcher.clear_perf_caches()

    def test_fetch_once_within_ttl(self):
        calls = []

        def fake():
            calls.append(1)
            return _FakeDF([
                {"代码": "600519", "最新价": 1800.0},
                {"代码": "000001", "最新价": "10.5"},
                {"代码": "000002", "最新价": 0},  # 无效价剔除
            ])
        m1 = data_fetcher.get_spot_price_map(fetcher=fake)
        m2 = data_fetcher.get_spot_price_map(fetcher=fake)
        assert m1["600519"] == 1800.0
        assert m1["000001"] == 10.5
        assert "000002" not in m1
        assert m2 is m1
        assert len(calls) == 1, "600s 内不应重复拉取全市场快照"

    def test_expired_refetches(self):
        calls = []

        def fake():
            calls.append(1)
            return _FakeDF([{"代码": "600519", "最新价": 100.0}])
        data_fetcher.get_spot_price_map(fetcher=fake)
        data_fetcher._SPOT_CACHE["ts"] -= 9999  # 人为过期
        data_fetcher.get_spot_price_map(fetcher=fake)
        assert len(calls) == 2

    def test_fetcher_error_returns_empty(self):
        def boom():
            raise RuntimeError("网络异常")
        assert data_fetcher.get_spot_price_map(fetcher=boom) == {}


class TestSampleJsonMemo:
    def setup_method(self):
        data_fetcher.clear_perf_caches()

    def teardown_method(self):
        data_fetcher.clear_perf_caches()

    def test_memoized_and_deepcopy_isolated(self):
        u1 = data_fetcher._load_sample_universe()
        assert u1, "sample universe 不应为空"
        key = str(data_fetcher.SAMPLE_DIR / "universe.json")
        assert key in data_fetcher._SAMPLE_CACHE
        u2 = data_fetcher._load_sample_universe()
        assert u1 == u2
        # 深拷贝隔离：调用方修改不污染缓存
        u1[0]["code"] = "MUTATED"
        u3 = data_fetcher._load_sample_universe()
        assert u3[0]["code"] != "MUTATED"

    def test_mtime_invalidation(self, tmp_path):
        f = tmp_path / "x.json"
        f.write_text("[1, 2]", encoding="utf-8")
        assert data_fetcher._load_json_cached(f) == [1, 2]
        f.write_text("[3, 4]", encoding="utf-8")
        future = time.time_ns() + 10 ** 9
        import os
        os.utime(f, ns=(future, future))
        assert data_fetcher._load_json_cached(f) == [3, 4]

    def test_missing_file_returns_none(self, tmp_path):
        assert data_fetcher._load_json_cached(tmp_path / "nope.json") is None

    def test_loaders_still_work(self):
        assert isinstance(data_fetcher._load_sample_financial("600519"), dict)
        assert isinstance(data_fetcher._load_sample_history("600519"), (list, dict))
        assert isinstance(data_fetcher._load_sample_notices("600519"), list)
        assert isinstance(data_fetcher._load_sample_sector_heat(), list)
        assert isinstance(data_fetcher._load_sample_stock_fund_flow("600519"), list)


class TestTimingsAndBenchmark:
    def test_demo_run_includes_timings(self, tmp_path):
        import daily_scan
        out = tmp_path / "demo_v26.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None, "output": str(out),
            "verbose": False,
        })()
        result = daily_scan.run(args)
        t = result.get("timings")
        assert isinstance(t, dict), "run() 应返回 timings 阶段耗时"
        for key in ("fetch_universe", "scan", "etf_scan", "hot_sector",
                    "nav_sector", "anomaly", "reports", "total"):
            assert key in t, f"缺阶段计时: {key}"
            assert isinstance(t[key], float) and t[key] >= 0
        assert t["total"] >= t["scan"] - 0.01

    def test_cli_has_benchmark_and_voice_flags(self):
        """daily_scan.py 源码应注册 --benchmark / --voice。"""
        src = (SKILL_DIR / "scripts" / "daily_scan.py").read_text(encoding="utf-8")
        assert '"--benchmark"' in src
        assert '"--voice"' in src


class TestParallelReports:
    def test_all_formats_demo(self, tmp_path):
        """四件套（excel+word+ppt+html）并行生成路径冒烟。"""
        import daily_scan
        out = tmp_path / "parallel.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None, "output": str(out),
            "report_format": "all", "html_report": True, "verbose": False,
        })()
        result = daily_scan.run(args)
        assert result["hits"] >= 0
        assert Path(out).exists()


# ============================================================
# 7. 版本一致性（自 v2.6 起由本文件接管；v3.0 起放宽，严格断言移交 test_v300）
# ============================================================

class TestVersion:
    def test_skill_version_is_26x(self):
        skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        m = re.search(r"^version:\s*(\d+\.\d+\.\d+)", skill_md, re.M)
        assert m, "SKILL.md frontmatter 缺 version"
        assert m.group(1).startswith(("2.6", "2.7", "2.8", "2.9", "3.")), \
            f"版本应为 2.6+，实际 {m.group(1)}"

    def test_voice_module_exists(self):
        assert (SKILL_DIR / "scripts" / "voice_interface.py").exists()
