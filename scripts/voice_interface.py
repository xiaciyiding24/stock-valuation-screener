#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""语音交互模块（v2.6 新增）。

零依赖分层设计（逐级降级，任何环境都可用）：
- TTS：pyttsx3（可选）→ Windows SAPI（PowerShell 5.1 System.Speech，系统自带）→ 终端打印
- STT：speech_recognition（可选）→ Windows SAPI 听写识别 → input() 文本输入
- 所有意图均可「说」或「打字」完成；speak/listen/executor 全部可注入，方便测试。

支持意图（口语化）：
- scan        「扫描一下 / 跑一遍 / 今天有什么机会」→ 全市场估值扫描
- hot_sector  「热门板块 / 板块资金流」→ 热门板块分析
- anomaly     「底部异动 / 放量异动」→ 底部异动监控
- fund_monitor「资金监控 / 主力资金 / 吸筹」→ 主力资金监控
- analyze     「分析 600519 / 看看茅台」→ 单股估值分析
- report      「生成 word 报告 / 导出报告」→ 四件套报告
- help / quit

用法：
  python daily_scan.py --voice            # 进入语音会话（--demo 可叠加）
  python voice_interface.py --demo        # 直接启动
"""
from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Callable

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

SKILL_DIR = Path(__file__).resolve().parent.parent
if str(SKILL_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(SKILL_DIR / "scripts"))

# PowerShell 5.1（Windows 自带，System.Speech 免安装）
_PS_EXE = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


# ============================================================
# 1. 文本归一化 + 口语指令解析
# ============================================================

_FULLWIDTH_OFFSET = 0xFEE0  # 全角 → 半角偏移（！～ 区间）


# 常见中英文标点（去标点用；re.escape 构造字符类，避免手写转义陷阱）
_PUNCT_CHARS = (
    "，。！？、；：“”‘’（）《》【】"
    ",.!?;:\"'()[]{}<>~`@#$%^&*_+=/\\|-"
)
_PUNCT_RE = re.compile("[" + re.escape(_PUNCT_CHARS) + "]")


def normalize_text(text: str) -> str:
    """归一化用户输入：去首尾空白、全角转半角、小写、去常见标点。"""
    if not text:
        return ""
    out = []
    for ch in text.strip():
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            ch = chr(code - _FULLWIDTH_OFFSET)
        out.append(ch)
    s = "".join(out).lower()
    # 去常见中英文标点（保留字母/数字/汉字/空格）
    s = _PUNCT_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


_CN_DIGIT_MAP = {
    "零": "0", "〇": "0", "○": "0", "洞": "0",
    "一": "1", "幺": "1", "二": "2", "两": "2", "三": "3",
    "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9",
}


def cn_digits_to_arabic(text: str) -> str:
    """把连续中文数字读法转成阿拉伯数字（如「六零零五一九」→ 600519）。

    仅做逐字映射（股票代码读法），不处理「六百」这类量词表达。
    """
    if not text:
        return text or ""
    out = []
    for ch in text:
        out.append(_CN_DIGIT_MAP.get(ch, ch))
    return "".join(out)


def extract_stock_code(text: str) -> str | None:
    """从文本提取 6 位股票代码。

    注意：不使用 \\b 词边界 —— Unicode 正则下汉字也是「单词字符」，
    \\b 在「股600519元」这类中文上下文会失效。改用 lookaround 数字守卫。
    同时支持中文数字读法（先转阿拉伯数字再匹配）。
    """
    if not text:
        return None
    t = cn_digits_to_arabic(text)
    m = re.search(r"(?<!\d)(\d{6})(?!\d)", t)
    return m.group(1) if m else None


@dataclass
class Command:
    """解析后的语音指令。"""
    action: str                      # scan/hot_sector/anomaly/fund_monitor/analyze/report/help/quit/unknown
    code: str | None = None          # 提取到的 6 位股票代码
    stock_query: str | None = None   # 股票名关键词（无代码时按名称匹配）
    report_format: str | None = None  # excel/word/ppt/html
    raw: str = ""                    # 归一化后的原始文本


QUIT_WORDS = ("退出", "再见", "拜拜", "拜了", "结束会话", "不聊了", "关闭程序")
HELP_WORDS = ("帮助", "怎么用", "你会什么", "有什么功能", "能干什么", "命令列表")
HOT_WORDS = ("热门板块", "热点板块", "板块资金", "板块热度", "哪个板块火", "板块怎么样")
ANOMALY_WORDS = ("底部异动", "异动", "放量", "量比", "换手异动", "底部放量", "低位放量")
FUND_WORDS = ("资金监控", "主力资金", "吸筹", "持续流入", "资金动向", "资金流向监控")
REPORT_WORDS = ("报告", "导出", "出个文件", "生成文件")
SCAN_WORDS = ("扫描", "跑一下", "跑一遍", "扫一遍", "有什么机会", "今天有什么",
              "低估", "选股", "每日扫描", "复盘", "机会")
ANALYZE_WORDS = ("分析", "看看", "查一下", "查查", "怎么样", "估值", "研究")

_FORMAT_ALIASES = {
    "excel": "excel", "表格": "excel", "xls": "excel",
    "word": "word", "文档": "word", "docx": "word",
    "ppt": "ppt", "幻灯": "ppt", "演示": "ppt",
    "html": "html", "网页": "html", "仪表盘": "html",
}


def _detect_report_format(text: str) -> str:
    for kw, fmt in _FORMAT_ALIASES.items():
        if kw in text:
            return fmt
    return "excel"


def _extract_stock_query(text: str) -> str | None:
    """去掉动词/停用词后剩余的候选股票名（供 universe 名称匹配）。"""
    t = text
    for w in ANALYZE_WORDS + ("一下", "这只", "这只股票", "股票", "的代码", "一下嘛"):
        t = t.replace(w, " ")
    t = re.sub(r"\s+", " ", t).strip()
    return t or None


def parse_command(text: str) -> Command:
    """把口语/文本输入解析为 Command（纯函数，可测试）。

    意图优先级：退出 > 帮助 > 热门板块 > 底部异动 > 资金监控 >
    报告 > 单股分析（含代码）> 扫描 > 单股分析（含名称）> 未知。
    """
    raw = normalize_text(text)
    cmd = Command(action="unknown", raw=raw)
    if not raw:
        return cmd
    if any(w in raw for w in QUIT_WORDS):
        cmd.action = "quit"
        return cmd
    if any(w in raw for w in HELP_WORDS):
        cmd.action = "help"
        return cmd
    if any(w in raw for w in HOT_WORDS):
        cmd.action = "hot_sector"
        return cmd
    if any(w in raw for w in ANOMALY_WORDS):
        cmd.action = "anomaly"
        return cmd
    if any(w in raw for w in FUND_WORDS):
        cmd.action = "fund_monitor"
        return cmd
    if any(w in raw for w in REPORT_WORDS):
        cmd.action = "report"
        cmd.report_format = _detect_report_format(raw)
        return cmd
    code = extract_stock_code(raw)
    if code:
        cmd.action = "analyze"
        cmd.code = code
        return cmd
    if any(w in raw for w in SCAN_WORDS):
        cmd.action = "scan"
        return cmd
    if any(w in raw for w in ANALYZE_WORDS):
        cmd.action = "analyze"
        cmd.stock_query = _extract_stock_query(raw)
        return cmd
    return cmd


# ============================================================
# 2. 语音引擎（TTS / STT，分层降级）
# ============================================================


def _ps_escape(text: str) -> str:
    """转义 PowerShell 单引号字符串。"""
    return text.replace("`", "``").replace("'", "''")


def sapi_speak(text: str) -> None:
    """Windows SAPI 朗读（System.Speech，零依赖；非 Windows/失败抛异常）。"""
    if sys.platform != "win32":
        raise RuntimeError("SAPI 仅支持 Windows")
    script = (
        "Add-Type -AssemblyName System.Speech;"
        f"(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('{_ps_escape(text)}')"
    )
    subprocess.run([_PS_EXE, "-NoProfile", "-Command", script],
                   check=True, timeout=60, capture_output=True)


def sapi_listen(timeout: float = 8.0) -> str:
    """Windows SAPI 听写识别一次（返回识别文本，无结果返回空串）。"""
    if sys.platform != "win32":
        raise RuntimeError("SAPI 仅支持 Windows")
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$e = New-Object System.Speech.Recognition.SpeechRecognitionEngine;"
        "$e.SetInputToDefaultAudioDevice();"
        "$e.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar));"
        f"$r = $e.Recognize([TimeSpan]::FromSeconds({timeout}));"
        "if ($r) { $r.Text }"
    )
    proc = subprocess.run([_PS_EXE, "-NoProfile", "-Command", script],
                          capture_output=True, text=True, timeout=timeout + 30)
    return (proc.stdout or "").strip()


class Speaker:
    """TTS 扬声器：pyttsx3 → SAPI → 终端打印，逐级降级。

    engine: auto / pyttsx3 / sapi / off（config.yaml voice.tts 可配）。
    """

    def __init__(self, engine: str = "auto"):
        self.engine = engine
        self.last_used: str | None = None

    def _try_pyttsx3(self, text: str) -> bool:
        try:
            import pyttsx3  # noqa: PLC0415 可选依赖
            eng = pyttsx3.init()
            eng.say(text)
            eng.runAndWait()
            return True
        except Exception:
            return False

    def say(self, text: str) -> None:
        if not text:
            return
        print(f"\U0001F50A {text}")  # 终端始终可见（无音频环境也能用）
        if self.engine == "off":
            self.last_used = "off"
            return
        if self.engine in ("auto", "pyttsx3") and self._try_pyttsx3(text):
            self.last_used = "pyttsx3"
            return
        if self.engine in ("auto", "sapi"):
            try:
                sapi_speak(text)
                self.last_used = "sapi"
                return
            except Exception:
                pass
        self.last_used = "print"


class Listener:
    """STT 监听器：speech_recognition → SAPI → input() 文本，逐级降级。

    engine: auto / sr / sapi / text（config.yaml voice.stt 可配）。
    """

    def __init__(self, engine: str = "auto", stt_timeout: float = 8.0):
        self.engine = engine
        self.stt_timeout = stt_timeout
        self.last_used: str | None = None

    def _try_sr(self) -> str | None:
        try:
            import speech_recognition as sr  # noqa: PLC0415 可选依赖
            rec = sr.Recognizer()
            with sr.Microphone() as source:
                print("  （正在聆听…）")
                audio = rec.listen(source, timeout=self.stt_timeout)
            return rec.recognize(audio)  # 默认 sphinx/vosk 由用户配置
        except Exception:
            return None

    def listen(self, prompt: str = "请说指令（或输入文字）") -> str:
        if self.engine in ("auto", "sr"):
            got = self._try_sr()
            if got:
                self.last_used = "sr"
                return got
        if self.engine in ("auto", "sapi") and sys.platform == "win32":
            try:
                print("  （正在聆听…说「退出」结束）")
                got = sapi_listen(self.stt_timeout)
                if got:
                    self.last_used = "sapi"
                    return got
            except Exception:
                pass
        self.last_used = "text"
        try:
            return input(f"{prompt}> ").strip()
        except (EOFError, KeyboardInterrupt):
            return "退出"


# ============================================================
# 3. 动作执行器（意图 → 实际分析，返回口语化文本）
# ============================================================

HELP_TEXT = (
    "我可以帮你：一说「扫描一下」跑全市场估值扫描；"
    "二说「热门板块」看板块资金动向；"
    "三说「底部异动」监控底部放量股；"
    "四说「资金监控」看主力资金吸筹；"
    "五说「分析加六位代码或股票名」查单只股票；"
    "六说「生成报告」导出研究报告；"
    "说「退出」结束会话。"
)


class DefaultExecutor:
    """把语音意图接到真实分析流程（data_fetcher + utils + daily_scan）。"""

    def __init__(self, demo: bool = False, report_dir: str | None = None):
        self.demo = demo
        if report_dir is None:
            # v3.0.1：默认报告目录在用户目录（二进制 xlsx 不进 skill 包，规避上传被拒）
            import daily_scan  # noqa: PLC0415
            report_dir = str(daily_scan._default_output_dir())
        self.report_dir = report_dir

    @property
    def backend(self) -> str:
        if self.demo:
            return "mock"
        import data_fetcher  # noqa: PLC0415
        cfg_backend = "akshare"
        try:
            import yaml  # noqa: PLC0415
            cfg = yaml.safe_load(
                (SKILL_DIR / "config.yaml").read_text(encoding="utf-8")) or {}
            cfg_backend = (cfg.get("data_source") or {}).get("backend", "akshare")
        except Exception:
            pass
        return cfg_backend

    def _snapshot(self) -> list[dict]:
        import data_fetcher  # noqa: PLC0415
        universe = data_fetcher.fetch_universe(self.backend)
        return data_fetcher.enrich_industries(universe, self.backend)

    # ---------- 意图：扫描 ----------
    def scan(self) -> str:
        import daily_scan  # noqa: PLC0415
        Path(self.report_dir).mkdir(parents=True, exist_ok=True)
        args = type("Args", (), {
            "demo": self.demo, "strategies": None,
            "output": str(Path(self.report_dir) / "voice_scan.xlsx"),
            "verbose": False,
        })()
        result = daily_scan.run(args)
        lines = [
            f"扫描完成，全市场 {result['universe_size']} 只，命中 {result['hits']} 条，"
            f"耗时 {result['elapsed_sec']} 秒。"
        ]
        if result.get("hot_sectors"):
            lines.append(f"热门板块 {result['hot_sectors']} 个。")
        am = (result.get("anomaly") or {}).get("summary")
        if am and am.get("total"):
            lines.append(f"底部异动检出 {am['total']} 只。")
        lines.append("详细名单在 Excel 报告里，说「生成报告」可换格式。")
        self.last_scan = result
        return "".join(lines)

    # ---------- 意图：热门板块 ----------
    def hot_sectors(self) -> str:
        import data_fetcher  # noqa: PLC0415
        from strategies_hot_sector import full_hot_sector_analysis
        sector_flow = data_fetcher.fetch_sector_fund_flow(self.backend)
        sector_heat = data_fetcher.fetch_sector_heat(self.backend)
        if not sector_heat:
            return "板块热度数据为空，真实模式下请检查 akshare 是否可用。"
        universe = self._snapshot()
        res = full_hot_sector_analysis(sector_heat, sector_flow, universe,
                                       undervalued_results=[], top_n=5)
        hot = res.get("hot_sectors", [])
        if not hot:
            return "今天没有达到热门阈值的板块，资金面偏冷。"
        parts = []
        for h in hot[:3]:
            parts.append(f"{h.get('sector', '?')}（热度 {h.get('heat_score', 0):.0f} 分）")
        return "热门板块前三名：" + "、".join(parts) + "。说「扫描一下」可以看热门板块里的低估股。"

    # ---------- 意图：底部异动 ----------
    def anomaly(self) -> str:
        from utils_anomaly_monitor import full_anomaly_monitor
        universe = self._snapshot()
        res = full_anomaly_monitor(universe, None, None)
        alerts = res.get("alerts", [])
        if not alerts:
            return "今天没有检出底部放量异动股。"
        parts = [f"{a.name}（异动分 {a.anomaly_score:.0f}，{a.level}）"
                 for a in alerts[:3]]
        return f"检出 {len(alerts)} 只底部异动股，最值得关注的是：" + "、".join(parts) + "。"

    # ---------- 意图：资金监控 ----------
    def fund_monitor(self, limit: int = 20) -> str:
        import data_fetcher  # noqa: PLC0415
        from utils_anomaly_monitor import monitor_fund_flow
        universe = self._snapshot()
        # 只对活跃度靠前的股票做资金监控（控制请求量）
        ranked = sorted(universe, key=lambda s: s.get("volume_ratio") or 0,
                        reverse=True)[:limit]
        hits = []
        for s in ranked:
            flow = data_fetcher.fetch_stock_fund_flow(
                s["code"], 5, self.backend)
            if not flow:
                continue
            fm = monitor_fund_flow(s["code"], flow, s.get("total_mcap") or 0)
            if fm.get("signal") in ("底部吸筹", "持续流入", "单日大额流入"):
                hits.append((s, fm))
        if not hits:
            return "活跃股里暂时没有检出吸筹或持续流入信号。"
        parts = [f"{s.get('name', s['code'])}（{fm['signal']}"
                 f"{fm.get('consecutive_days', 0)} 天）"
                 for s, fm in hits[:3]]
        return f"资金监控检出 {len(hits)} 个信号，最强的是：" + "、".join(parts) + "。"

    # ---------- 意图：单股分析 ----------
    def analyze_stock(self, code: str | None, name_query: str | None) -> str:
        import data_fetcher  # noqa: PLC0415
        from utils_quant_analyzer import analyze_stock_quant
        from utils_valuation_analyzer import compute_valuation_deviation
        from utils_risk_analyzer import compute_risk_score
        from utils_quant_analyzer import smart_money_level
        universe = self._snapshot()
        stock = None
        if code:
            stock = next((s for s in universe if s["code"] == code), None)
        if stock is None and name_query:
            stock = next((s for s in universe
                          if (s.get("name") or "") == name_query), None)
            if stock is None:
                stock = next((s for s in universe
                              if name_query in (s.get("name") or "")), None)
        if stock is None:
            target = code or name_query or "该"
            return f"股票池里没找到「{target}」，可以换个说法或报六位代码。"
        c = stock["code"]
        fin = data_fetcher.fetch_financial(c, self.backend)
        history = data_fetcher.fetch_history(c, 5, self.backend)
        notices = data_fetcher.fetch_notices(c, 30, self.backend)
        flow = data_fetcher.fetch_stock_fund_flow(c, 5, self.backend)
        quant = None
        try:
            quant = analyze_stock_quant(c, flow, history, stock=stock)
        except Exception:
            pass
        try:
            dev = compute_valuation_deviation(stock, fin, history, quant=quant)
            risk = compute_risk_score(stock, fin, notices)
        except Exception as e:
            return f"{stock.get('name', c)} 的分析失败了：{e}"
        score = dev.composite_score
        if score >= 60:
            verdict = "明显偏低估，值得关注"
        elif score >= 40:
            verdict = "估值中性偏低，可以观察"
        else:
            verdict = "估值不便宜，暂时没有偏离机会"
        lines = [
            f"{stock.get('name', c)}，代码 {c}，"
            f"综合偏离度 {score:.0f} 分，{verdict}。"
            f"风险评分 {risk.total_risk:.0f} 分。"
        ]
        if quant is not None:
            lines.append(f"聪明钱信号 {quant.smart_money_score:.0f} 分"
                         f"（{smart_money_level(quant.smart_money_score)}）。")
        lines.append("以上仅为机会提示，不构成投资建议。")
        return "".join(lines)

    # ---------- 意图：报告 ----------
    def report(self, fmt: str = "excel") -> str:
        import daily_scan  # noqa: PLC0415
        Path(self.report_dir).mkdir(parents=True, exist_ok=True)
        args = type("Args", (), {
            "demo": self.demo, "strategies": None,
            "output": str(Path(self.report_dir) / "voice_report.xlsx"),
            "report_format": fmt, "html_report": fmt == "html",
            "verbose": False,
        })()
        result = daily_scan.run(args)
        return (f"报告生成完毕，格式 {fmt}，命中 {result['hits']} 条，"
                f"输出在 {result['output']}。")


# ============================================================
# 4. 会话（VoiceAssistant）
# ============================================================


class VoiceAssistant:
    """语音会话：listen → parse → execute → speak，直到退出。

    speak/listen/executor 均可注入（测试用假实现）。
    """

    def __init__(self, executor=None, speaker: Speaker | None = None,
                 listener: Listener | None = None, max_turns: int = 100):
        self.executor = executor or DefaultExecutor()
        self.speaker = speaker or Speaker()
        self.listener = listener or Listener()
        self.max_turns = max_turns
        self.turns = 0

    def handle_text(self, text: str) -> str:
        """处理一条指令，返回回复文本（纯逻辑，可单测）。"""
        cmd = parse_command(text)
        ex = self.executor
        try:
            if cmd.action == "quit":
                return "好的，会话结束，再见。"
            if cmd.action == "help":
                return HELP_TEXT
            if cmd.action == "scan":
                return ex.scan()
            if cmd.action == "hot_sector":
                return ex.hot_sectors()
            if cmd.action == "anomaly":
                return ex.anomaly()
            if cmd.action == "fund_monitor":
                return ex.fund_monitor()
            if cmd.action == "report":
                return ex.report(cmd.report_format or "excel")
            if cmd.action == "analyze":
                return ex.analyze_stock(cmd.code, cmd.stock_query)
            return ("没听懂。说「帮助」查看指令；"
                    "或直接说「扫描一下」「热门板块」「分析 600519」。")
        except Exception as e:
            return f"执行出错了：{e}。可以换个说法再试。"

    def run(self) -> int:
        """主循环，返回退出码。"""
        self.speaker.say("估值扫描语音助手已就绪。说「帮助」查看指令，说「退出」结束。")
        while self.turns < self.max_turns:
            self.turns += 1
            text = self.listener.listen()
            if not text:
                continue
            reply = self.handle_text(text)
            self.speaker.say(reply)
            if parse_command(text).action == "quit":
                break
        return 0


def _load_voice_config() -> dict:
    """读 config.yaml 的 voice 节（缺省回退默认值）。"""
    defaults = {"enabled": True, "tts": "auto", "stt": "auto",
                "stt_timeout": 8.0}
    try:
        import yaml  # noqa: PLC0415
        cfg = yaml.safe_load(
            (SKILL_DIR / "config.yaml").read_text(encoding="utf-8")) or {}
        v = cfg.get("voice") or {}
        defaults.update({k: v[k] for k in defaults if k in v})
    except Exception:
        pass
    return defaults


def run_voice_session(demo: bool = False, executor=None,
                      speaker: Speaker | None = None,
                      listener: Listener | None = None) -> int:
    """启动语音会话（daily_scan --voice / 直接运行入口）。"""
    v = _load_voice_config()
    if not v.get("enabled", True):
        print("语音交互已在 config.yaml 中关闭（voice.enabled: false）。")
        return 1
    ex = executor or DefaultExecutor(demo=demo)
    spk = speaker or Speaker(engine=str(v.get("tts", "auto")))
    lst = listener or Listener(engine=str(v.get("stt", "auto")),
                               stt_timeout=float(v.get("stt_timeout", 8.0)))
    assistant = VoiceAssistant(executor=ex, speaker=spk, listener=lst)
    print("=" * 60)
    print("A 股估值扫描 · 语音交互（v2.6）")
    print(f"  数据模式: {'demo（sample/ 离线数据）' if demo else '真实（' + ex.backend + '）'}")
    print("  无麦克风时可直接打字输入指令")
    print("=" * 60)
    return assistant.run()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="语音交互会话（v2.6）")
    parser.add_argument("--demo", action="store_true",
                        help="Demo 模式（sample/ 内置数据）")
    a = parser.parse_args()
    sys.exit(run_voice_session(demo=a.demo))
