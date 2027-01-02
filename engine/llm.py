"""Multi-Provider BYOK LLM Gateway (zero external dependencies).

Supports:
- OpenAI-compatible APIs (OpenAI, DeepSeek, SiliconFlow, OneAPI, Ollama, vLLM)
- Google Gemini REST API
- Anthropic Claude REST API
- Built-in Offline Academic Demo mode (allows testing bilingual pipeline without an API key)
"""

from __future__ import annotations

import json
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Dict, Iterator, List, Optional, Tuple

from .version import APP_VERSION


PROVIDER_PRESETS: Dict[str, Dict[str, object]] = {
    "demo": {
        "name": "离线学术演示（免 Key）",
        "base_url": "",
        "model": "offline-academic-demo",
        "needs_key": False,
        "protocol": "demo",
        "models": [],
    },
    "deepseek": {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "needs_key": True,
        "protocol": "openai",
        "models": [
            {"id": "deepseek-chat", "label": "deepseek-chat（DeepSeek-V3 · 日常翻译推荐）"},
            {"id": "deepseek-reasoner", "label": "deepseek-reasoner（DeepSeek-R1 · 深度推理润色）"},
        ],
    },
    "siliconflow": {
        "name": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-7B-Instruct",
        "needs_key": True,
        "protocol": "openai",
        "models": [
            {"id": "Qwen/Qwen2.5-7B-Instruct", "label": "Qwen2.5-7B-Instruct（轻量免费/极速 · 推荐）"},
            {"id": "Qwen/Qwen2.5-72B-Instruct", "label": "Qwen2.5-72B-Instruct（高质量学术翻译）"},
            {"id": "deepseek-ai/DeepSeek-V3", "label": "DeepSeek-V3（硅基国内高速线路）"},
            {"id": "deepseek-ai/DeepSeek-R1", "label": "DeepSeek-R1（硅基深度推理）"},
            {"id": "Qwen/Qwen3-32B", "label": "Qwen3-32B"},
        ],
    },
    "gemini": {
        "name": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "model": "gemini-2.5-flash",
        "needs_key": True,
        "protocol": "gemini",
        "models": [
            {"id": "gemini-2.5-flash", "label": "gemini-2.5-flash（快速高免费额度 · 推荐）"},
            {"id": "gemini-2.5-pro", "label": "gemini-2.5-pro（顶会精翻与深度审校）"},
            {"id": "gemini-2.5-flash-lite", "label": "gemini-2.5-flash-lite（超轻极速）"},
            {"id": "gemini-2.0-flash", "label": "gemini-2.0-flash"},
        ],
    },
    "openai": {
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "needs_key": True,
        "protocol": "openai",
        "models": [
            {"id": "gpt-4o-mini", "label": "gpt-4o-mini（高性价比极速翻译 · 推荐）"},
            {"id": "gpt-4.1-mini", "label": "gpt-4.1-mini（新一代高性价比）"},
            {"id": "gpt-4o", "label": "gpt-4o（综合主力旗舰）"},
            {"id": "gpt-4.1", "label": "gpt-4.1（长文精准润色）"},
            {"id": "o4-mini", "label": "o4-mini（推理模型）"},
        ],
    },
    "claude": {
        "name": "Anthropic Claude",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-sonnet-4-5",
        "needs_key": True,
        "protocol": "claude",
        "models": [
            {"id": "claude-sonnet-4-5", "label": "claude-sonnet-4-5（学术写作旗舰 · 推荐）"},
            {"id": "claude-haiku-4-5", "label": "claude-haiku-4-5（轻量极速）"},
            {"id": "claude-opus-4-1", "label": "claude-opus-4-1（深度精校）"},
        ],
    },
    "openrouter": {
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "google/gemini-2.5-flash",
        "needs_key": True,
        "protocol": "openai",
        "models": [
            {"id": "google/gemini-2.5-flash", "label": "google/gemini-2.5-flash（推荐）"},
            {"id": "deepseek/deepseek-chat-v3-0324", "label": "deepseek/deepseek-chat-v3-0324"},
            {"id": "anthropic/claude-sonnet-4.5", "label": "anthropic/claude-sonnet-4.5"},
            {"id": "openai/gpt-4o-mini", "label": "openai/gpt-4o-mini"},
            {"id": "openai/gpt-4.1-mini", "label": "openai/gpt-4.1-mini"},
        ],
    },
    "ollama": {
        "name": "Ollama 本地模型",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "needs_key": False,
        "protocol": "openai",
        "models": [
            {"id": "qwen2.5:7b", "label": "qwen2.5:7b（16GB 内存推荐）"},
            {"id": "qwen2.5:3b", "label": "qwen2.5:3b（8GB 内存轻量）"},
            {"id": "qwen2.5:14b", "label": "qwen2.5:14b（高配推荐）"},
            {"id": "deepseek-r1:8b", "label": "deepseek-r1:8b（本地推理）"},
            {"id": "llama3.1:8b", "label": "llama3.1:8b（英文写作）"},
        ],
    },
    "custom": {
        "name": "自定义 OpenAI 兼容接口",
        "base_url": "",
        "model": "gpt-4o-mini",
        "needs_key": True,
        "protocol": "openai",
        "models": [
            {"id": "gpt-4o-mini", "label": "gpt-4o-mini"},
            {"id": "gpt-4o", "label": "gpt-4o"},
            {"id": "deepseek-chat", "label": "deepseek-chat"},
            {"id": "gemini-2.5-flash", "label": "gemini-2.5-flash"},
            {"id": "claude-sonnet-4-5", "label": "claude-sonnet-4-5"},
        ],
    },
}


@dataclass
class LLMConfig:
    provider: str = "demo"
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    temperature: float = 0.2
    timeout: int = 45

    def effective_base_url(self) -> str:
        raw = self.base_url.strip()
        if raw:
            base = raw.rstrip("/")
            # Guard against beginners pasting the full endpoint URL (e.g. .../v1/chat/completions)
            if self.effective_protocol() == "openai" and base.lower().endswith("/chat/completions"):
                base = base[: -len("/chat/completions")].rstrip("/")
            elif self.effective_protocol() == "claude" and base.lower().endswith("/messages"):
                base = base[: -len("/messages")].rstrip("/")
            return base
        preset = PROVIDER_PRESETS.get(self.provider.lower(), {})
        return str(preset.get("base_url", ""))

    def effective_model(self) -> str:
        raw = self.model.strip()
        if raw:
            if self.effective_protocol() == "gemini" and raw.startswith("models/"):
                return raw[len("models/") :]
            return raw
        preset = PROVIDER_PRESETS.get(self.provider.lower(), {})
        return str(preset.get("model", "gpt-4o-mini"))

    def effective_protocol(self) -> str:
        preset = PROVIDER_PRESETS.get(self.provider.lower(), {})
        return str(preset.get("protocol", "openai"))

    def cache_key_prefix(self) -> str:
        return f"{self.provider}:{self.effective_model()}"


# Offline academic phrase glossary so built-in demo mode produces crisp real translations
# on all built-in templates and common academic sentences even without network/API key!
_EN_TO_ZH_EXACT: Dict[str, str] = {
    "Hachimitex: Incremental AST-Protected Bilingual Compilation for Academic Publishing":
        "Hachimitex：面向学术出版的增量 AST 保护双语编译系统",
    "Introduction": "引言",
    "Related Work": "相关工作",
    "Methodology": "方法",
    "System Architecture": "系统架构",
    "Experiments": "实验",
    "Experimental Results": "实验结果",
    "Evaluation": "评估",
    "Discussion": "讨论",
    "Conclusion": "结论",
    "Conclusion and Future Work": "结论与未来工作",
    "Acknowledgments": "致谢",
    "References": "参考文献",
    "Abstract": "摘要",
    "Comparison of LaTeX compilation workflows across key productivity metrics.":
        "不同 LaTeX 编译工作流在关键生产力指标上的对比。",
    "Workflow": "工作流",
    "Setup Size": "安装体积",
    "Auto-Pkg": "自动宏包",
    "Bilingual": "双语编译",
    "Offline": "离线可用",
    "Local TeX Live": "本地 TeX Live",
    "Overleaf Web": "Overleaf 网页",
    "Lightweight": "轻量单文件",
    "Yes": "支持",
    "No": "不支持",
    "Partial": "部分支持",
}

_ZH_TO_EN_EXACT: Dict[str, str] = {v: k for k, v in _EN_TO_ZH_EXACT.items()}
_ZH_TO_EN_EXACT.update({
    "基于抽象语法树保护的双语 LaTeX 学术写作与编译系统":
        "AST-Protected Bilingual LaTeX Academic Writing and Compilation System",
    "基于双语编译的现代论文写作系统":
        "Modern Academic Writing System Based on Bilingual Compilation",
    "研究背景与动机": "Background and Motivation",
    "核心编译架构": "Core Compilation Architecture",
    "数学建模与增量缓存": "Mathematical Modeling and Incremental Caching",
    "实验对比与分析": "Experimental Comparison and Analysis",
    "总结与展望": "Conclusion and Future Work",
    "不同编译方案的性能与易用性对比":
        "Comparison of Performance and Usability Across Compilation Solutions",
    "编译方案": "Solution",
    "中文兼容": "CJK Support",
    "智能排错": "Smart Diagnostics",
    "增量双语": "Incremental Bilingual",
    "传统本地编译": "Legacy Local TeX",
    "云端网页编译": "Cloud Web Compiler",
})

_EN_ZH_PHRASES: List[Tuple[str, str]] = [
    ("Academic researchers frequently struggle with", "学术研究者常常面临以下困扰："),
    ("In this paper, we present", "在本文中，我们提出了"),
    ("We propose", "我们提出"),
    ("Our experiments demonstrate that", "实验结果表明，"),
    ("Experimental results show that", "实验结果显示，"),
    ("As shown in", "如图所示，见"),
    ("summarized in Table", "汇总于表"),
    ("in Table", "在表"),
    ("in Section", "在第"),
    ("Equation", "公式"),
    ("Table", "表"),
    ("Figure", "图"),
    ("Specifically,", "具体而言，"),
    ("Furthermore,", "此外，"),
    ("Moreover,", "进一步地，"),
    ("However,", "然而，"),
    ("Therefore,", "因此，"),
    ("In summary,", "综上所述，"),
    ("cryptic TeX macro errors", "晦涩难懂的 TeX 宏报错"),
    ("missing package dependencies", "缺失宏包依赖"),
    ("bilingual drafting overhead", "双语写作与翻译负担"),
    ("cross-platform font incompatibilities", "跨平台字体不兼容问题"),
    ("abstract syntax tree", "抽象语法树"),
    ("incremental translation", "增量翻译"),
    ("mathematical formulas", "数学公式"),
    ("cross-references", "交叉引用"),
    ("compilation latency", "编译延迟"),
    ("conference templates", "顶会模板"),
    ("local-first", "本地优先"),
    ("cloud synchronization", "云端同步"),
    ("placeholder vault", "占位符保护舱"),
]

_ZH_EN_PHRASES: List[Tuple[str, str]] = [
    ("在科研论文撰写过程中，", "During academic manuscript preparation, "),
    ("本文提出了一种", "This paper proposes a "),
    ("为了解决上述痛点，", "To address the aforementioned pain points, "),
    ("实验结果表明，", "Experimental results demonstrate that "),
    ("综上所述，", "In summary, "),
    ("具体而言，", "Specifically, "),
    ("此外，", "Furthermore, "),
    ("然而，", "However, "),
    ("因此，", "Therefore, "),
    ("抽象语法树", "abstract syntax tree (AST)"),
    ("增量双语编译", "incremental bilingual compilation"),
    ("自动宏包补全", "automatic package resolution"),
    ("数学公式", "mathematical formulas"),
    ("交叉引用", "cross-references"),
    ("跨平台一致性", "cross-platform consistency"),
    ("云端同步", "cloud synchronization"),
    ("顶会与期刊模板", "top conference and journal templates"),
    ("占位符保护机制", "placeholder protection mechanism"),
    ("如表", "As shown in Table "),
    ("所示", ""),
]


def _offline_demo_translate(text: str, src_lang: str, tgt_lang: str) -> str:
    """High-reliability offline academic demo translator preserving [[P0]] placeholders."""
    stripped = text.strip()
    if not stripped:
        return text

    # Preserve leading/trailing whitespace
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()) :]

    if tgt_lang == "zh":
        if stripped in _EN_TO_ZH_EXACT:
            return lead + _EN_TO_ZH_EXACT[stripped] + trail
        out = stripped
        # Paragraph-level curated translations for built-in IEEE template
        if "Hachimitex" in out and "bridges legacy TeX" in out:
            out = (
                "学术写作者长期受困于庞大的 TeX 安装环境、晦涩难懂的编译报错、繁琐的宏包依赖以及中英双语写作成本。"
                "本文提出 Hachimitex——一款本地优先的 AI 原生 LaTeX 编译器前端，在底层无缝兼容真实顶会与期刊模板。"
                "通过将数学表达式 [[P0]] 与 [[P1]] 隔离于原子占位符保护舱中，系统实现零公式损坏的实时中英双语同步编译与预览。"
            )
            # Re-bind any placeholders from original text in order
            return lead + _rebind_placeholders(stripped, out) + trail
        if "Writing papers in LaTeX remains" in out:
            out = (
                "在计算机与理工科领域，使用 LaTeX 撰写论文依然是事实标准 [[P0]]。"
                "然而，科研人员在投稿顶会或撰写学位论文时，往往将大量精力消耗在排查宏包冲突、修复跨平台字体异常以及反复进行中英文互译上。"
                "如表 [[P1]] 所示，现有工具链在“模板兼容性”与“现代交互体验”之间仍存在明显鸿沟。"
            )
            return lead + _rebind_placeholders(stripped, out) + trail
        if "Unlike naive machine translation" in out:
            out = (
                "与直接将整份源码输入大模型的粗暴翻译不同，Hachimitex 先解析文档的容错 AST，"
                "将每一个数学公式、引用标签与宏命令隔离至原子占位符中，再基于内容哈希执行段落级增量翻译。"
                "给定文档段落集合 [[P0]]，其增量翻译开销满足公式 [[P1]]，仅重译发生改动的段落，极大降低 API 延迟与费用。"
            )
            return lead + _rebind_placeholders(stripped, out) + trail
        if "We evaluated our prototype on real" in out:
            out = (
                "我们在真实的 IEEE 会议双栏模板与中文学位论文模板上对原型进行了评估。"
                "自动宏包解析器准确识别并补全了所有缺失依赖，且所有数学公式与文献引用在双语编译后均实现零损坏。"
                "未来我们将进一步集成协同编辑（CRDT）与云端多端同步引擎。"
            )
            return lead + _rebind_placeholders(stripped, out) + trail

        # Phrase-based translation fallback + clear [演示译文] marker for arbitrary new text
        replaced = out
        hit_count = 0
        for en, zh in _EN_ZH_PHRASES:
            if en.lower() in replaced.lower():
                replaced = re.sub(re.escape(en), zh, replaced, flags=re.IGNORECASE)
                hit_count += 1
        if hit_count >= 2:
            return lead + replaced + trail
        return lead + f"【演示中译】{replaced}" + trail

    else:  # tgt_lang == 'en'
        if stripped in _ZH_TO_EN_EXACT:
            return lead + _ZH_TO_EN_EXACT[stripped] + trail
        out = stripped
        if "在科研论文撰写过程中" in out and "Hachimitex" in out:
            out = (
                "During academic manuscript preparation, researchers frequently suffer from cryptic TeX errors, "
                "missing package dependencies, cross-platform font mismatches, and bilingual revision overhead. "
                "This paper presents Hachimitex, a local-first bilingual LaTeX compiler workbench that preserves full compatibility "
                "with top conference and university thesis templates while safeguarding mathematical expressions such as [[P0]] "
                "and cross-references during real-time bilingual compilation."
            )
            return lead + _rebind_placeholders(stripped, out) + trail
        if "传统工作流" in out and "语法树" in out:
            out = (
                "Legacy local workflows require multi-gigabyte TeX Live installations and opaque multi-pass scripts, "
                "whereas cloud editors impose strict compile timeouts and privacy constraints. "
                "By introducing an error-tolerant LaTeX AST front-end paired with static package dependency analysis, "
                "our system detects syntax and formatting defects prior to invoking the underlying TeX engine (see Section [[P0]])."
            )
            return lead + _rebind_placeholders(stripped, out) + trail
        if "为了避免大模型翻译破坏公式" in out:
            out = (
                "To prevent LLM translation from corrupting equations or citation keys, Hachimitex isolates protected LaTeX tokens "
                "into atomic placeholders and caches each paragraph by its SHA-256 hash. "
                "As formulated in Equation [[P0]], incremental bilingual latency scales only with the modified segments [[P1]], "
                "enabling responsive side-by-side preview across devices."
            )
            return lead + _rebind_placeholders(stripped, out) + trail
        if "如表" in out and "对比结果" in out:
            out = (
                "As summarized in Table [[P0]], Hachimitex combines native compatibility with IEEE/thesis templates "
                "alongside real-time diagnostics, automatic package injection, and incremental bilingual PDF generation."
            )
            return lead + _rebind_placeholders(stripped, out) + trail

        replaced = out
        hit_count = 0
        for zh, en in _ZH_EN_PHRASES:
            if zh in replaced:
                replaced = replaced.replace(zh, en)
                hit_count += 1
        if hit_count >= 2:
            return lead + replaced + trail
        return lead + f"[Demo EN] {replaced}" + trail


def _rebind_placeholders(original: str, template_translation: str) -> str:
    """Ensure placeholder tokens in demo translations match exact placeholders in original."""
    orig_phs = re.findall(r"\[\[P\d+\]\]", original)
    tpl_phs = re.findall(r"\[\[P\d+\]\]", template_translation)
    out = template_translation
    for idx, tpl_ph in enumerate(tpl_phs):
        if idx < len(orig_phs):
            out = out.replace(tpl_ph, orig_phs[idx], 1)
        else:
            out = out.replace(tpl_ph, "", 1)
    # Append any remaining original placeholders that weren't in template
    for ph in orig_phs[len(tpl_phs) :]:
        if ph not in out:
            out += f" {ph}"
    return out


def estimate_tokens(text: str) -> int:
    """Fast bilingual token estimator (CJK ~1.15 tok/char, ASCII ~0.28 tok/char)."""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f")
    other = len(text) - cjk
    return max(1, int(cjk * 1.15 + other * 0.28))


class LLMClient:
    """Unified zero-dependency client for multiple LLM API providers."""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def _build_ssl_context(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context()
        try:
            import certifi  # type: ignore[import-not-found]
            ctx.load_verify_locations(cafile=certifi.where())
        except Exception:
            pass
        return ctx

    def _http_post_json(
        self, url: str, payload: Dict[str, object], headers: Dict[str, str]
    ) -> Dict[str, object]:
        req_headers = {"User-Agent": f"Hachimitex/{APP_VERSION} (Desktop LaTeX IDE)"}
        req_headers.update(headers)
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
        ctx = self._build_ssl_context()
        try:
            # Bypass system HTTP proxy for local endpoints (e.g. Ollama on 127.0.0.1/localhost)
            if "://127.0.0.1" in url or "://localhost" in url or "://[::1]" in url:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                cm = opener.open(req, timeout=self.config.timeout)
            else:
                cm = urllib.request.urlopen(req, timeout=self.config.timeout, context=ctx)
            with cm as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                try:
                    parsed = json.loads(raw)
                except json.JSONDecodeError as je:
                    raise RuntimeError(f"接口返回了非 JSON 内容（请检查 Base URL 是否正确）：{raw[:200]}") from je
                if isinstance(parsed, dict) and parsed.get("error") and not parsed.get("choices") and not parsed.get("candidates") and not parsed.get("content"):
                    err_obj = parsed["error"]
                    err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                    raise RuntimeError(f"LLM API 返回错误：{err_msg}")
                return parsed
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"LLM API HTTP {e.code}: {body}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"无法连接 LLM API ({url}): {e.reason}") from e

    @staticmethod
    def _clean_api_key(raw_key: str) -> str:
        k = (raw_key or "").replace("\u200b", "").replace("\ufeff", "").strip()
        if len(k) >= 2 and ((k[0] == k[-1] == '"') or (k[0] == k[-1] == "'")):
            k = k[1:-1].strip()
        if k.lower().startswith("bearer "):
            k = k[7:].strip()
        return k.replace("\r", "").replace("\n", "").strip()

    @staticmethod
    def _is_openai_reasoning_model(model: str) -> bool:
        m = (model or "").strip().lower()
        if "/" in m:
            m = m.rsplit("/", 1)[-1]
        return bool(re.match(r"^o[134](?:$|[-.])", m))

    @staticmethod
    def _recommended_max_output_tokens(provider: str, model: str, streaming: bool = True) -> Optional[int]:
        """Return a generous, model-safe output token cap so thinking models and long LaTeX patches are not prematurely cut off."""
        prov = (provider or "").strip().lower()
        m = (model or "").strip().lower()
        base_m = m.rsplit("/", 1)[-1]

        if prov == "gemini" or "gemini" in base_m:
            # Gemini 2.5 / 3 thinking models count thoughts inside maxOutputTokens; allow full 65536 budget.
            if re.search(r"gemini-(?:2\.5|3|exp)", base_m):
                return 65536 if streaming else 16384
            return 8192

        if prov == "claude" or base_m.startswith("claude"):
            if re.search(r"claude-(?:sonnet-4|haiku-4|opus-4|4|3-7)", base_m):
                return 32768 if streaming else 8192
            if "3-5" in base_m or "3.5" in base_m:
                return 8192
            return 4096

        if prov == "deepseek":
            if "reasoner" in base_m or "-r1" in base_m or base_m.endswith("r1"):
                return 32768
            return 8192

        if prov == "siliconflow":
            if any(k in base_m for k in ("r1", "reasoner", "qwen3", "qwq")):
                return 16384
            return 8192

        if prov in {"openai", "openrouter"}:
            if re.match(r"^o[134](?:$|[-.])", base_m):
                return 32768
            if base_m.startswith(("gpt-4.1", "gpt-5")):
                return 32768
            if base_m.startswith("gpt-4o"):
                return 16384
            if "reasoner" in base_m or "-r1" in base_m:
                return 32768
            if prov == "openrouter":
                return 16384
        return None

    @staticmethod
    def _detect_key_mismatch_hint(provider: str, key: str) -> Optional[str]:
        if not key:
            return None
        if provider == "gemini" and key.startswith("sk-"):
            return "检测到你粘贴的是 sk-... 格式密钥，但当前选择了 Google Gemini（Gemini 密钥通常以 AIza 开头，请检查是否选错服务商）"
        if provider in {"deepseek", "openai", "siliconflow", "openrouter"} and key.startswith("AIza"):
            return "检测到你粘贴的是 Google Gemini 密钥（AIza...），请先把上方「服务提供商」切换为 Google Gemini"
        if provider != "claude" and key.startswith("sk-ant-"):
            return "检测到你粘贴的是 Anthropic Claude 密钥（sk-ant-...），请先把上方「服务提供商」切换为 Anthropic Claude"
        if provider == "claude" and key.startswith("AIza"):
            return "检测到你粘贴的是 Google Gemini 密钥（AIza...），请先把上方「服务提供商」切换为 Google Gemini"
        return None

    def chat(self, system_prompt: str, user_prompt: str) -> str:
        provider = self.config.provider.lower()
        protocol = self.config.effective_protocol()
        clean_key = self._clean_api_key(self.config.api_key)
        if protocol == "demo" or (provider != "ollama" and not clean_key):
            raise RuntimeError("DEMO_MODE")

        if protocol == "openai":
            base = self.config.effective_base_url()
            if not base:
                raise RuntimeError("请填写自定义接口的 API Base URL")
            url = f"{base}/chat/completions"
            headers = {"Content-Type": "application/json"}
            if clean_key:
                headers["Authorization"] = f"Bearer {clean_key}"
            if provider == "openrouter":
                headers["HTTP-Referer"] = "https://hachimitex.pages.dev"
                headers["X-Title"] = "Hachimitex"
            eff_model = self.config.effective_model()
            payload: Dict[str, object] = {
                "model": eff_model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if not self._is_openai_reasoning_model(eff_model):
                payload["temperature"] = self.config.temperature
            max_tok = self._recommended_max_output_tokens(provider, eff_model, streaming=False)
            if max_tok:
                if self._is_openai_reasoning_model(eff_model):
                    payload["max_completion_tokens"] = max_tok
                else:
                    payload["max_tokens"] = max_tok
            resp = self._http_post_json(url, payload, headers)
            choices = resp.get("choices")
            if not isinstance(choices, list) or not choices:
                raise RuntimeError(f"接口未返回有效 choices：{str(resp)[:240]}")
            msg = choices[0].get("message") if isinstance(choices[0], dict) else {}
            content = (msg.get("content") if isinstance(msg, dict) else None) or ""
            return str(content).strip()

        if protocol == "gemini":
            model = self.config.effective_model()
            base = self.config.effective_base_url()
            url = f"{base}/models/{model}:generateContent"
            headers = {
                "Content-Type": "application/json",
                "x-goog-api-key": clean_key,
            }
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": self.config.temperature},
            }
            resp = self._http_post_json(url, payload, headers)
            candidates = resp.get("candidates")
            if not isinstance(candidates, list) or not candidates:
                pf = resp.get("promptFeedback")
                raise RuntimeError(f"Gemini 未返回候选回复：{pf or str(resp)[:200]}")
            content_obj = candidates[0].get("content") if isinstance(candidates[0], dict) else {}
            parts = content_obj.get("parts") if isinstance(content_obj, dict) else []
            text_out = "".join(
                str(p.get("text", ""))
                for p in (parts or [])
                if isinstance(p, dict) and not p.get("thought")
            ).strip()
            if not text_out:
                text_out = "".join(str(p.get("text", "")) for p in (parts or []) if isinstance(p, dict)).strip()
            return text_out

        if protocol == "claude":
            url = f"{self.config.effective_base_url()}/messages"
            headers = {
                "Content-Type": "application/json",
                "x-api-key": clean_key,
                "anthropic-version": "2023-06-01",
            }
            payload = {
                "model": self.config.effective_model(),
                "max_tokens": 4096,
                "temperature": self.config.temperature,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            }
            resp = self._http_post_json(url, payload, headers)
            return "".join(
                blk.get("text", "") for blk in resp.get("content", []) if isinstance(blk, dict) and blk.get("type") == "text"
            ).strip()

        raise RuntimeError(f"Unsupported LLM provider: {provider}")

    def _http_post_sse_lines(
        self, url: str, payload: Dict[str, object], headers: Dict[str, str]
    ) -> Iterator[str]:
        """POST JSON and yield raw SSE `data:` payloads line-by-line without buffering."""
        req_headers = {
            "User-Agent": f"Hachimitex/{APP_VERSION} (Desktop LaTeX IDE)",
            "Accept": "text/event-stream",
        }
        req_headers.update(headers)
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
        ctx = self._build_ssl_context()
        try:
            if "://127.0.0.1" in url or "://localhost" in url or "://[::1]" in url:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                cm = opener.open(req, timeout=max(120, self.config.timeout))
            else:
                cm = urllib.request.urlopen(req, timeout=max(120, self.config.timeout), context=ctx)
            with cm as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    if line.startswith("data:"):
                        chunk = line[5:].strip()
                        if chunk == "[DONE]":
                            break
                        yield chunk
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"LLM API HTTP {e.code}: {body}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"无法连接 LLM API ({url}): {e.reason}") from e

    def chat_messages_stream(
        self,
        system_prompt: str,
        messages: List[Dict[str, str]],
        images: Optional[List[Dict[str, str]]] = None,
    ) -> Iterator[Tuple[str, object]]:
        """Stream multi-turn (and optional multimodal image) chat across OpenAI, Gemini, and Claude.

        Yields:
          ("delta", str)
          ("usage", {"prompt_tokens": int, "completion_tokens": int, "total_tokens": int, "estimated": bool, "mode": str})
        """
        provider = self.config.provider.lower()
        protocol = self.config.effective_protocol()
        clean_key = self._clean_api_key(self.config.api_key)
        if protocol == "demo" or (provider != "ollama" and not clean_key):
            raise RuntimeError("DEMO_MODE")

        clean_msgs: List[Dict[str, str]] = []
        for m in messages:
            role = "assistant" if str(m.get("role", "")).lower() == "assistant" else "user"
            content = str(m.get("content", ""))
            if content:
                clean_msgs.append({"role": role, "content": content})
        if not clean_msgs:
            clean_msgs = [{"role": "user", "content": "Hello"}]

        norm_images: List[Tuple[str, str]] = []
        for im in images or []:
            raw_b64 = str(im.get("data_base64") or "").strip()
            mime = str(im.get("mime_type") or "image/png").strip() or "image/png"
            if raw_b64.startswith("data:"):
                head, _, tail = raw_b64.partition(",")
                m_mime = re.search(r"data:([^;]+);base64", head)
                if m_mime:
                    mime = m_mime.group(1)
                raw_b64 = tail.strip()
            if raw_b64:
                norm_images.append((mime, raw_b64))

        if norm_images and provider == "deepseek" and not self.config.base_url.strip():
            raise RuntimeError("DeepSeek 官方文本接口暂不支持直接传图，请切换为 Google Gemini、OpenAI gpt-4o-mini、Claude 或硅基流动 Qwen2.5-VL 视觉模型")

        prompt_est = estimate_tokens(system_prompt) + sum(estimate_tokens(m["content"]) for m in clean_msgs) + len(norm_images) * 280
        prompt_tokens = 0
        completion_tokens = 0
        hit_length_limit = False
        collected: List[str] = []
        mode_tag = f"{provider}:{self.config.effective_model()}"

        if protocol == "openai":
            base = self.config.effective_base_url()
            if not base:
                raise RuntimeError("请填写自定义接口的 API Base URL")
            url = f"{base}/chat/completions"
            headers = {"Content-Type": "application/json"}
            if clean_key:
                headers["Authorization"] = f"Bearer {clean_key}"
            if provider == "openrouter":
                headers["HTTP-Referer"] = "https://hachimitex.pages.dev"
                headers["X-Title"] = "Hachimitex"

            api_msgs: List[Dict[str, object]] = [{"role": "system", "content": system_prompt}]
            for idx, m in enumerate(clean_msgs):
                if idx == len(clean_msgs) - 1 and m["role"] == "user" and norm_images:
                    parts: List[Dict[str, object]] = [{"type": "text", "text": m["content"]}]
                    for mime, b64 in norm_images:
                        parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
                    api_msgs.append({"role": "user", "content": parts})
                else:
                    api_msgs.append({"role": m["role"], "content": m["content"]})

            eff_model = self.config.effective_model()
            payload: Dict[str, object] = {
                "model": eff_model,
                "messages": api_msgs,
                "stream": True,
            }
            is_reasoning_oa = self._is_openai_reasoning_model(eff_model)
            if not is_reasoning_oa:
                payload["temperature"] = self.config.temperature
            max_tok = self._recommended_max_output_tokens(provider, eff_model, streaming=True)
            if max_tok:
                if is_reasoning_oa:
                    payload["max_completion_tokens"] = max_tok
                else:
                    payload["max_tokens"] = max_tok
            if provider in {"openai", "deepseek", "siliconflow", "openrouter"}:
                payload["stream_options"] = {"include_usage": True}

            def _iter_openai(pl: Dict[str, object]) -> Iterator[str]:
                return self._http_post_sse_lines(url, pl, headers)

            def _consume_openai_stream(pl: Dict[str, object]) -> Iterator[Tuple[str, object]]:
                nonlocal prompt_tokens, completion_tokens, hit_length_limit
                in_think = False
                for raw_data in _iter_openai(pl):
                    try:
                        evt = json.loads(raw_data)
                    except json.JSONDecodeError:
                        continue
                    u = evt.get("usage")
                    if isinstance(u, dict):
                        prompt_tokens = int(u.get("prompt_tokens") or prompt_tokens)
                        completion_tokens = int(u.get("completion_tokens") or completion_tokens)
                    choices = evt.get("choices")
                    if isinstance(choices, list) and choices:
                        fr = str(choices[0].get("finish_reason") or "").lower() if isinstance(choices[0], dict) else ""
                        if fr == "length":
                            hit_length_limit = True
                        delta = choices[0].get("delta") if isinstance(choices[0], dict) else {}
                        # Stream native reasoning_content (DeepSeek-R1 / SiliconFlow / OpenRouter)
                        rc = str((delta or {}).get("reasoning_content") or "")
                        if rc:
                            yield ("reasoning", rc)
                        piece = str((delta or {}).get("content") or "")
                        if piece:
                            # Route inline <think>...</think> blocks into reasoning stream cleanly
                            if "<think>" in piece:
                                before, _, after = piece.partition("<think>")
                                if before:
                                    collected.append(before)
                                    yield ("delta", before)
                                if "</think>" in after:
                                    thk, _, rest = after.partition("</think>")
                                    if thk:
                                        yield ("reasoning", thk)
                                    if rest:
                                        collected.append(rest)
                                        yield ("delta", rest)
                                else:
                                    in_think = True
                                    if after:
                                        yield ("reasoning", after)
                            elif in_think:
                                if "</think>" in piece:
                                    thk, _, rest = piece.partition("</think>")
                                    in_think = False
                                    if thk:
                                        yield ("reasoning", thk)
                                    if rest:
                                        collected.append(rest)
                                        yield ("delta", rest)
                                else:
                                    yield ("reasoning", piece)
                            else:
                                collected.append(piece)
                                yield ("delta", piece)

            try:
                yield from _consume_openai_stream(payload)
            except RuntimeError as exc:
                # Some custom / older OpenAI-compatible gateways reject stream_options or high max_tokens -> retry cleanly
                if (
                    ("stream_options" in payload or "max_tokens" in payload or "max_completion_tokens" in payload)
                    and "HTTP 400" in str(exc)
                    and not collected
                ):
                    payload.pop("stream_options", None)
                    payload.pop("max_tokens", None)
                    payload.pop("max_completion_tokens", None)
                    yield from _consume_openai_stream(payload)
                else:
                    raise

        elif protocol == "gemini":
            model = self.config.effective_model()
            base = self.config.effective_base_url()
            url = f"{base}/models/{model}:streamGenerateContent?alt=sse"
            headers = {"Content-Type": "application/json", "x-goog-api-key": clean_key}
            contents: List[Dict[str, object]] = []
            for idx, m in enumerate(clean_msgs):
                g_role = "model" if m["role"] == "assistant" else "user"
                parts = [{"text": m["content"]}]
                if idx == len(clean_msgs) - 1 and m["role"] == "user" and norm_images:
                    for mime, b64 in norm_images:
                        parts.append({"inline_data": {"mime_type": mime, "data": b64}})  # type: ignore[dict-item]
                contents.append({"role": g_role, "parts": parts})
            g_max_tok = self._recommended_max_output_tokens("gemini", model, streaming=True) or 8192
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": contents,
                "generationConfig": {"temperature": self.config.temperature, "maxOutputTokens": g_max_tok},
            }

            def _consume_gemini_stream(pl: Dict[str, object]) -> Iterator[Tuple[str, object]]:
                nonlocal prompt_tokens, completion_tokens, hit_length_limit
                for raw_data in self._http_post_sse_lines(url, pl, headers):
                    try:
                        evt = json.loads(raw_data)
                    except json.JSONDecodeError:
                        continue
                    um = evt.get("usageMetadata")
                    if isinstance(um, dict):
                        prompt_tokens = int(um.get("promptTokenCount") or prompt_tokens)
                        completion_tokens = int(um.get("candidatesTokenCount") or completion_tokens)
                    cands = evt.get("candidates")
                    if isinstance(cands, list) and cands:
                        gfr = str(cands[0].get("finishReason") or "").upper() if isinstance(cands[0], dict) else ""
                        if gfr == "MAX_TOKENS":
                            hit_length_limit = True
                        cobj = cands[0].get("content") if isinstance(cands[0], dict) else {}
                        for p in (cobj.get("parts") if isinstance(cobj, dict) else []) or []:
                            if isinstance(p, dict) and p.get("text"):
                                if p.get("thought"):
                                    yield ("reasoning", str(p["text"]))
                                else:
                                    piece = str(p["text"])
                                    collected.append(piece)
                                    yield ("delta", piece)

            try:
                yield from _consume_gemini_stream(payload)
            except RuntimeError as exc:
                if "HTTP 400" in str(exc) and not collected and g_max_tok > 8192:
                    payload["generationConfig"] = {"temperature": self.config.temperature, "maxOutputTokens": 8192}
                    yield from _consume_gemini_stream(payload)
                else:
                    raise

        elif protocol == "claude":
            url = f"{self.config.effective_base_url()}/messages"
            headers = {
                "Content-Type": "application/json",
                "x-api-key": clean_key,
                "anthropic-version": "2023-06-01",
            }
            c_msgs: List[Dict[str, object]] = []
            for idx, m in enumerate(clean_msgs):
                if idx == len(clean_msgs) - 1 and m["role"] == "user" and norm_images:
                    blocks: List[Dict[str, object]] = []
                    for mime, b64 in norm_images:
                        blocks.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
                    blocks.append({"type": "text", "text": m["content"]})
                    c_msgs.append({"role": "user", "content": blocks})
                else:
                    c_msgs.append({"role": m["role"], "content": m["content"]})
            c_model = self.config.effective_model()
            c_max_tok = self._recommended_max_output_tokens("claude", c_model, streaming=True) or 8192
            payload = {
                "model": c_model,
                "max_tokens": c_max_tok,
                "temperature": self.config.temperature,
                "system": system_prompt,
                "messages": c_msgs,
                "stream": True,
            }

            def _consume_claude_stream(pl: Dict[str, object]) -> Iterator[Tuple[str, object]]:
                nonlocal prompt_tokens, completion_tokens, hit_length_limit
                for raw_data in self._http_post_sse_lines(url, pl, headers):
                    try:
                        evt = json.loads(raw_data)
                    except json.JSONDecodeError:
                        continue
                    etype = evt.get("type")
                    if etype == "message_start":
                        u = (evt.get("message") or {}).get("usage") if isinstance(evt.get("message"), dict) else None
                        if isinstance(u, dict):
                            prompt_tokens = int(u.get("input_tokens") or prompt_tokens)
                    elif etype == "content_block_delta":
                        delta = evt.get("delta") if isinstance(evt.get("delta"), dict) else {}
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            piece = str(delta["text"])
                            collected.append(piece)
                            yield ("delta", piece)
                    elif etype == "message_delta":
                        md = evt.get("delta") if isinstance(evt.get("delta"), dict) else {}
                        if str(md.get("stop_reason") or "").lower() == "max_tokens":
                            hit_length_limit = True
                        u = evt.get("usage")
                        if isinstance(u, dict):
                            completion_tokens = int(u.get("output_tokens") or completion_tokens)

            try:
                yield from _consume_claude_stream(payload)
            except RuntimeError as exc:
                if "HTTP 400" in str(exc) and not collected and c_max_tok > 8192:
                    payload["max_tokens"] = 8192
                    yield from _consume_claude_stream(payload)
                else:
                    raise
        else:
            raise RuntimeError(f"Unsupported LLM provider: {provider}")

        full_text = "".join(collected)
        estimated = not (prompt_tokens > 0 or completion_tokens > 0)
        p_tok = prompt_tokens if prompt_tokens > 0 else prompt_est
        c_tok = completion_tokens if completion_tokens > 0 else estimate_tokens(full_text)
        yield (
            "usage",
            {
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "total_tokens": p_tok + c_tok,
                "estimated": estimated,
                "truncated": hit_length_limit,
                "mode": mode_tag,
            },
        )

    def vision_ocr(
        self,
        image_b64: str,
        mime_type: str = "image/png",
        mode: str = "auto",
        extra_images: Optional[List[Dict[str, str]]] = None,
        verify_derivation: bool = False,
    ) -> Dict[str, object]:
        """Recognize single or multi-page screenshots of formulas, tables, or handwritten math derivations into clean LaTeX."""
        provider = self.config.provider.lower()
        protocol = self.config.effective_protocol()
        clean_key = self._clean_api_key(self.config.api_key)

        if protocol == "demo" or (provider != "ollama" and not clean_key):
            raise RuntimeError("请先在右上角「模型 API 绑定」中绑定支持视觉识别的模型（推荐 Google Gemini 2.5 Flash、OpenAI gpt-4o-mini、Claude 或 OpenRouter）")
        if provider == "deepseek" and not self.config.base_url.strip():
            raise RuntimeError("DeepSeek 官方文本接口暂不支持直接传图，请切换为 Google Gemini（免费额度高）、OpenAI gpt-4o-mini、Claude 或硅基流动 Qwen2.5-VL 视觉模型")

        raw_b64 = (image_b64 or "").strip()
        if raw_b64.startswith("data:"):
            head, _, tail = raw_b64.partition(",")
            m_mime = re.search(r"data:([^;]+);base64", head)
            if m_mime:
                mime_type = m_mime.group(1)
            raw_b64 = tail.strip()
        if not raw_b64:
            raise RuntimeError("未检测到有效的截图图像数据")

        task_prompt = {
            "formula": (
                "Transcribe the mathematical formula in this image into clean, publication-grade LaTeX.\n"
                "Rules: output ONLY the LaTeX code (use \\begin{equation}...\\end{equation} or \\begin{align}...\\end{align} for multi-line equations, or $...$ for a short single expression). No markdown fences, no commentary."
            ),
            "table": (
                "Transcribe the table in this image into a clean academic LaTeX three-line table using the `booktabs` package "
                "(\\begin{table}[htbp] ... \\toprule ... \\midrule ... \\bottomrule ... \\end{table}).\n"
                "Rules: preserve math symbols inside $...$, escape special characters, output ONLY the LaTeX code with no markdown fences or commentary."
            ),
            "derivation": (
                "You are a senior mathematician transcribing one or more pages of handwritten mathematical derivations, iPad notes, or blackboard photos into publication-grade LaTeX.\n"
                "Requirements:\n"
                "1. Combine all pages seamlessly in order into clean structured LaTeX using `\\begin{theorem}...\\end{theorem}` / `\\begin{lemma}...\\end{lemma}` and `\\begin{proof}...\\begin{align}...\\end{align}\\end{proof}` where appropriate.\n"
                "2. Standardize notation consistently across all pages, use `\\eqref` / `\\label` for key intermediate steps, and prefer `\\mathbb`, `\\mathcal`, `\\mathrm{d}`, `\\langle ... \\rangle`.\n"
                + (
                    "3. After the LaTeX code, output a line containing ONLY `---REVIEW---` followed by a concise Chinese verification report checking each derivation step for algebraic/sign slips, missing regularity/boundary assumptions, or notation mismatches.\n"
                    if verify_derivation
                    else "3. Output ONLY clean LaTeX code with no markdown fences or commentary."
                )
            ),
            "tikz": (
                "You are a mathematician converting a hand-drawn diagram, commutative diagram, category-theory chart, or geometric sketch into clean, compilable LaTeX.\n"
                "Rules:\n"
                "1. If it is a commutative diagram (objects connected by labeled arrows, exact sequences, pullbacks, triangles, squares), output a clean `\\begin{tikzcd}...\\end{tikzcd}` block (requires `tikz-cd`) using standard `\\arrow[r, \"f\"]`, `hook`, `two heads`, `dashed`, `bend left` syntax.\n"
                "2. If it is a geometric figure, graph, phase portrait, or schematic diagram, output a clean `\\begin{tikzpicture}...\\end{tikzpicture}` block.\n"
                "3. Output ONLY the pure LaTeX code with no markdown fences or commentary."
            ),
            "auto": (
                "Inspect these image(s) carefully.\n"
                "- If they contain a table, transcribe into a clean LaTeX `booktabs` three-line table (\\begin{table}[htbp]...\\end{table}).\n"
                "- If they contain multi-step handwritten math derivations/proofs, transcribe into clean `\\begin{theorem}/\\begin{proof}/\\begin{align}` LaTeX.\n"
                "- If they contain a formula, transcribe into clean LaTeX (\\begin{equation}...\\end{equation} or \\begin{align}...\\end{align}).\n"
                "- Otherwise transcribe the academic text/code into clean LaTeX.\n"
                "Output ONLY the pure LaTeX code without markdown code fences or explanations."
            ),
        }.get(mode, "Transcribe the formula or table in this image into clean LaTeX code only, without markdown fences.")

        # Normalize primary + optional multi-page images into [(mime, raw_b64), ...]
        img_list: List[Tuple[str, str]] = [(mime_type, raw_b64)]
        for extra in extra_images or []:
            if not isinstance(extra, dict):
                continue
            eb64 = str(extra.get("image_base64") or extra.get("data_url") or "").strip()
            emime = str(extra.get("mime_type") or "image/png").strip()
            if eb64.startswith("data:") and "," in eb64:
                hdr, eb64 = eb64.split(",", 1)
                if ";" in hdr and ":" in hdr:
                    emime = hdr.split(":", 1)[1].split(";", 1)[0].strip() or emime
            if eb64:
                img_list.append((emime, eb64))

        if protocol == "gemini":
            model = self.config.effective_model()
            base = self.config.effective_base_url()
            url = f"{base}/models/{model}:generateContent"
            headers = {"Content-Type": "application/json", "x-goog-api-key": clean_key}
            g_parts: List[Dict[str, object]] = [{"text": task_prompt}]
            for im_mime, im_b64 in img_list:
                g_parts.append({"inline_data": {"mime_type": im_mime, "data": im_b64}})
            payload = {
                "contents": [{"role": "user", "parts": g_parts}],
                "generationConfig": {"temperature": 0.1},
            }
            resp = self._http_post_json(url, payload, headers)
            candidates = resp.get("candidates")
            if not isinstance(candidates, list) or not candidates:
                raise RuntimeError(f"Gemini 视觉识别未返回内容：{str(resp)[:200]}")
            parts = (candidates[0].get("content") or {}).get("parts") or []
            raw_out = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict) and not p.get("thought")).strip()
        elif protocol == "claude":
            url = f"{self.config.effective_base_url()}/messages"
            headers = {
                "Content-Type": "application/json",
                "x-api-key": clean_key,
                "anthropic-version": "2023-06-01",
            }
            c_content: List[Dict[str, object]] = [
                {"type": "image", "source": {"type": "base64", "media_type": im_mime, "data": im_b64}}
                for im_mime, im_b64 in img_list
            ]
            c_content.append({"type": "text", "text": task_prompt})
            payload = {
                "model": self.config.effective_model(),
                "max_tokens": 4096,
                "temperature": 0.1,
                "messages": [{"role": "user", "content": c_content}],
            }
            resp = self._http_post_json(url, payload, headers)
            raw_out = "".join(
                blk.get("text", "") for blk in resp.get("content", []) if isinstance(blk, dict) and blk.get("type") == "text"
            ).strip()
        elif protocol == "openai":
            base = self.config.effective_base_url()
            if not base:
                raise RuntimeError("请填写自定义接口的 API Base URL")
            url = f"{base}/chat/completions"
            headers = {"Content-Type": "application/json"}
            if clean_key:
                headers["Authorization"] = f"Bearer {clean_key}"
            if provider == "openrouter":
                headers["HTTP-Referer"] = "https://hachimitex.pages.dev"
                headers["X-Title"] = "Hachimitex"
            o_content: List[Dict[str, object]] = [{"type": "text", "text": task_prompt}]
            for im_mime, im_b64 in img_list:
                o_content.append({"type": "image_url", "image_url": {"url": f"data:{im_mime};base64,{im_b64}"}})
            payload = {
                "model": self.config.effective_model(),
                "temperature": 0.1,
                "messages": [{"role": "user", "content": o_content}],
            }
            resp = self._http_post_json(url, payload, headers)
            choices = resp.get("choices")
            if not isinstance(choices, list) or not choices:
                raise RuntimeError(f"视觉接口未返回有效结果：{str(resp)[:200]}")
            raw_out = str((choices[0].get("message") or {}).get("content") or "").strip()
        else:
            raise RuntimeError(f"当前服务商 {provider} 暂不支持视觉识图")

        cleaned = re.sub(r"<think>[\s\S]*?</think>", "", raw_out, flags=re.IGNORECASE).strip()
        review_notes = ""
        if "---REVIEW---" in cleaned:
            latex_part, review_part = cleaned.split("---REVIEW---", 1)
            cleaned = latex_part.strip()
            review_notes = review_part.strip()
        cleaned = re.sub(r"^```(?:latex|tex)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE).strip()
        return {
            "latex": cleaned,
            "review_notes": review_notes,
            "page_count": len(img_list),
            "mode": f"{provider}:{self.config.effective_model()}",
        }

    def _http_get_json(self, url: str, headers: Dict[str, str], timeout: int = 12) -> Dict[str, object]:
        req_headers = {"User-Agent": f"Hachimitex/{APP_VERSION} (Desktop LaTeX IDE)"}
        req_headers.update(headers)
        req = urllib.request.Request(url, headers=req_headers, method="GET")
        ctx = self._build_ssl_context()
        try:
            if "://127.0.0.1" in url or "://localhost" in url or "://[::1]" in url:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                cm = opener.open(req, timeout=timeout)
            else:
                cm = urllib.request.urlopen(req, timeout=timeout, context=ctx)
            with cm as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"HTTP {e.code}: {body}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"无法连接 ({url}): {e.reason}") from e

    def list_available_models(self) -> Dict[str, object]:
        """Fetch live models from the provider (or local Ollama), merging with curated presets."""
        provider = self.config.provider.lower()
        protocol = self.config.effective_protocol()
        preset = PROVIDER_PRESETS.get(provider, {})
        preset_models = list(preset.get("models") or [])  # type: ignore[arg-type]
        if provider == "demo":
            return {"ok": True, "source": "preset", "models": []}

        clean_key = self._clean_api_key(self.config.api_key)
        base = self.config.effective_base_url()
        if provider != "ollama" and not clean_key:
            return {"ok": True, "source": "preset", "models": preset_models, "message": "填入 API Key 后可在线拉取该账号全部可用模型"}
        mismatch = self._detect_key_mismatch_hint(provider, clean_key)
        if mismatch:
            return {"ok": False, "source": "preset", "models": preset_models, "message": mismatch}
        if not base:
            return {"ok": False, "source": "preset", "models": preset_models, "message": "请先填写 API Base URL"}

        live_ids: List[str] = []
        try:
            if provider == "ollama":
                # Prefer Ollama native /api/tags (shows exact locally pulled models)
                ollama_root = re.sub(r"/v1/?$", "", base)
                data = self._http_get_json(f"{ollama_root}/api/tags", {}, timeout=8)
                for m in data.get("models") or []:
                    if isinstance(m, dict) and m.get("name"):
                        live_ids.append(str(m["name"]))
            elif protocol == "gemini":
                data = self._http_get_json(f"{base}/models", {"x-goog-api-key": clean_key}, timeout=12)
                for m in data.get("models") or []:
                    if not isinstance(m, dict):
                        continue
                    methods = m.get("supportedGenerationMethods") or []
                    if methods and "generateContent" not in methods:
                        continue
                    name = str(m.get("name") or "")
                    if name.startswith("models/"):
                        name = name[len("models/") :]
                    if name and ("gemini" in name.lower()):
                        live_ids.append(name)
            elif protocol == "claude":
                data = self._http_get_json(
                    f"{base}/models",
                    {"x-api-key": clean_key, "anthropic-version": "2023-06-01"},
                    timeout=12,
                )
                for m in data.get("data") or []:
                    if isinstance(m, dict) and m.get("id"):
                        live_ids.append(str(m["id"]))
            else:
                headers = {"Authorization": f"Bearer {clean_key}"} if clean_key else {}
                data = self._http_get_json(f"{base}/models", headers, timeout=12)
                for m in data.get("data") or []:
                    if isinstance(m, dict) and m.get("id"):
                        mid = str(m["id"])
                        # Skip non-chat embedding/audio/image-only utility models on huge catalogs
                        low = mid.lower()
                        if any(skip in low for skip in ("embedding", "whisper", "tts-", "dall-e", "moderation", "realtime", "transcribe")):
                            continue
                        live_ids.append(mid)
        except Exception as exc:
            return {
                "ok": False,
                "source": "preset",
                "models": preset_models,
                "message": f"在线拉取模型列表失败，已展示内置推荐列表（{str(exc)[:140]}）",
            }

        # Deduplicate while putting curated presets (with Chinese labels) first if live list includes them, or live Ollama models first
        seen = set()
        merged: List[Dict[str, str]] = []
        preset_map = {str(p["id"]): str(p["label"]) for p in preset_models if isinstance(p, dict) and p.get("id")}
        if provider == "ollama" and live_ids:
            for mid in live_ids:
                if mid not in seen:
                    seen.add(mid)
                    merged.append({"id": mid, "label": f"{mid}（本机已下载）"})
            for p in preset_models:
                pid = str(p["id"])
                if pid not in seen:
                    seen.add(pid)
                    merged.append({"id": pid, "label": str(p["label"])})
        else:
            for p in preset_models:
                pid = str(p["id"])
                if pid not in seen:
                    seen.add(pid)
                    merged.append({"id": pid, "label": str(p["label"])})
            for mid in sorted(live_ids)[:80]:
                if mid not in seen:
                    seen.add(mid)
                    merged.append({"id": mid, "label": preset_map.get(mid, mid)})

        return {
            "ok": True,
            "source": "live",
            "count": len(live_ids),
            "models": merged,
            "message": f"已拉取 {len(live_ids)} 个可用模型" if live_ids else "已加载推荐模型列表",
        }

    def test_connection(self) -> Dict[str, object]:
        """Verify API reachability, auth, and model availability with a minimal ping."""
        t0 = time.time()
        provider = self.config.provider.lower()
        model = self.config.effective_model()
        clean_key = self._clean_api_key(self.config.api_key)
        if provider == "demo":
            return {
                "ok": True,
                "provider": "demo",
                "model": model,
                "latency_ms": 1,
                "reply": "OK",
                "message": "离线学术演示模式就绪（无需 API Key）",
            }
        if provider != "ollama" and not clean_key:
            return {
                "ok": False,
                "provider": provider,
                "model": model,
                "latency_ms": 0,
                "message": "请先填写 API Key",
            }
        if provider == "custom" and not self.config.effective_base_url():
            return {
                "ok": False,
                "provider": provider,
                "model": model,
                "latency_ms": 0,
                "message": "请先填写自定义接口的 API Base URL（通常以 /v1 结尾）",
            }
        mismatch = self._detect_key_mismatch_hint(provider, clean_key)
        if mismatch:
            return {
                "ok": False,
                "provider": provider,
                "model": model,
                "latency_ms": 0,
                "message": mismatch,
            }
        try:
            old_timeout = self.config.timeout
            self.config.timeout = min(max(old_timeout, 15), 25)
            try:
                reply = self.chat(
                    "You are a connectivity test endpoint.",
                    "Reply with exactly one word: OK",
                )
            finally:
                self.config.timeout = old_timeout
            latency = int((time.time() - t0) * 1000)
            return {
                "ok": True,
                "provider": provider,
                "model": model,
                "latency_ms": latency,
                "reply": reply[:80],
                "message": f"连接成功 · {model} · {latency} ms",
            }
        except Exception as exc:
            latency = int((time.time() - t0) * 1000)
            err = str(exc)
            low = err.lower()
            if "http 401" in low or "http 403" in low or "api_key_invalid" in low or "invalid api key" in low:
                hint = "鉴权失败（API Key 无效、已过期或无权限，请检查是否选对服务商或多余空格）"
            elif "http 402" in low or "insufficient balance" in low:
                hint = "账户余额不足 (HTTP 402)，请前往服务商控制台充值后再试"
            elif "http 404" in low:
                hint = f"接口或模型 `{model}` 不存在 (HTTP 404)，请检查 Base URL（通常到 /v1）与模型名"
            elif "http 429" in low or "quota" in low or "rate limit" in low:
                hint = "请求频率受限或免费额度已用完 (HTTP 429)，请稍候重试或检查额度"
            elif "socks" in low:
                hint = "检测到系统启用了 SOCKS 代理，请切换代理软件的 HTTP 代理端口 / TUN 模式，或改用国内直连的 DeepSeek / 硅基流动"
            elif "certificate_verify_failed" in low or "ssl" in low:
                hint = f"HTTPS 证书校验失败（常见于系统代理抓包/公司网络）：{err[:160]}"
            elif provider == "ollama":
                hint = "无法连接本地 Ollama（请确认 Ollama 已启动、端口为 11434 且已执行 ollama pull 下载模型）"
            else:
                hint = err[:240]
            return {
                "ok": False,
                "provider": provider,
                "model": model,
                "latency_ms": latency,
                "message": hint,
            }

    def translate_batch(
        self, segments: List[str], src_lang: str, tgt_lang: str
    ) -> Tuple[List[str], str]:
        """Translate a batch of placeholder-protected academic segments.
        Returns (translations, mode_used).
        """
        if not segments:
            return [], "cached"

        provider = self.config.provider.lower()
        use_demo = provider == "demo" or (provider != "ollama" and not self.config.api_key.strip())
        if use_demo:
            return (
                [_offline_demo_translate(s, src_lang, tgt_lang) for s in segments],
                "offline-demo",
            )

        lang_label = {"zh": "Simplified Chinese (简体中文)", "en": "Academic English"}
        sys_prompt = (
            "You are a precision academic LaTeX translator for top-tier computer science and scientific venues.\n"
            f"Translate each numbered segment from {lang_label.get(src_lang, src_lang)} "
            f"to {lang_label.get(tgt_lang, tgt_lang)}.\n"
            "STRICT RULES:\n"
            "1. Keep EVERY placeholder token like [[P0]], [[P1]], [[P2]] EXACTLY intact and unmodified.\n"
            "2. Do NOT add or remove placeholders, do NOT wrap output in markdown fences.\n"
            "3. Return a valid JSON array of translated strings with the exact same length and order as input.\n"
            "4. Maintain formal, publication-grade academic tone."
        )
        user_prompt = json.dumps(segments, ensure_ascii=False)
        raw = self.chat(sys_prompt, user_prompt)
        # Strip optional <think>...</think> blocks (DeepSeek-R1 / QwQ / Qwen3) and markdown code fences
        cleaned = re.sub(r"<think>[\s\S]*?</think>", "", raw, flags=re.IGNORECASE).strip()
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE).strip()
        parsed = None
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            # Try extracting the outermost JSON array [...] if the model prefixed prose
            lb, rb = cleaned.find("["), cleaned.rfind("]")
            if lb != -1 and rb > lb:
                try:
                    parsed = json.loads(cleaned[lb : rb + 1])
                except json.JSONDecodeError:
                    parsed = None
            # Single-paragraph graceful fallback if model returned plain translated text directly
            if parsed is None and len(segments) == 1 and cleaned and not cleaned.startswith("{"):
                parsed = [cleaned]
        if not isinstance(parsed, list) or len(parsed) != len(segments):
            raise RuntimeError(
                f"LLM returned {len(parsed) if isinstance(parsed, list) else 'non-list'} items, expected {len(segments)}"
            )
        return [str(item) for item in parsed], f"{provider}:{self.config.effective_model()}"

    def polish_text(self, text: str, instruction: str = "学术润色，使其更简洁专业") -> Dict[str, str]:
        """Polish selected LaTeX text while keeping commands/math intact."""
        provider = self.config.provider.lower()
        use_demo = provider == "demo" or (provider != "ollama" and not self.config.api_key.strip())
        if use_demo:
            polished = text.strip()
            polished = re.sub(r"\bvery\s+good\b", "highly effective", polished, flags=re.IGNORECASE)
            polished = re.sub(r"\ba lot of\b", "substantial", polished, flags=re.IGNORECASE)
            polished = re.sub(r"非常好", "具有显著优势", polished)
            polished = re.sub(r"很多", "大量", polished)
            if polished == text.strip():
                polished = (
                    f"{text.strip()} % [离线演示模式：在右上角「API 设置」填入 DeepSeek / OpenAI / Gemini Key 后可启用完整学术润色]"
                )
            return {
                "original": text,
                "revised": polished,
                "explanation": "当前处于离线演示模式；填入 API Key 后可调用大模型进行顶会级学术改写与精简。",
                "mode": "offline-demo",
            }

        sys_prompt = (
            "You are an expert academic editor for IEEE/NeurIPS/Nature papers written in LaTeX.\n"
            "Polish the user's LaTeX snippet according to their instruction.\n"
            "NEVER break LaTeX syntax, math formulas, \\cite{}, \\ref{}, or \\label{}.\n"
            "Return JSON: {\"revised\": \"...\", \"explanation\": \"brief Chinese summary of improvements\"}."
        )
        raw = self.chat(sys_prompt, f"Instruction: {instruction}\n\nLaTeX:\n{text}")
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
        try:
            data = json.loads(cleaned)
            return {
                "original": text,
                "revised": str(data.get("revised", text)),
                "explanation": str(data.get("explanation", "已完成学术润色")),
                "mode": f"{provider}:{self.config.effective_model()}",
            }
        except json.JSONDecodeError:
            return {
                "original": text,
                "revised": cleaned,
                "explanation": "已完成学术润色",
                "mode": f"{provider}:{self.config.effective_model()}",
            }

    def diagnose_error(self, tex_snippet: str, log_excerpt: str, line_hint: Optional[int] = None) -> Dict[str, str]:
        """Explain cryptic TeX compilation errors in plain Chinese and suggest a concrete fix."""
        provider = self.config.provider.lower()
        use_demo = provider == "demo" or (provider != "ollama" and not self.config.api_key.strip())
        if use_demo:
            advice = _heuristic_error_advice(log_excerpt)
            return {
                "summary": advice["summary"],
                "cause": advice["cause"],
                "fix_steps": advice["fix_steps"],
                "mode": "offline-rules",
            }

        sys_prompt = (
            "You are a senior LaTeX compiler engineer. Explain the user's TeX compilation error in concise, clear Chinese.\n"
            "Return JSON: {\"summary\": \"一句话结论\", \"cause\": \"根因分析\", \"fix_steps\": \"具体修改建议或修复后代码\"}."
        )
        prompt = f"Line hint: {line_hint}\n\nTeX Log:\n{log_excerpt[:2500]}\n\nSource Context:\n{tex_snippet[:2500]}"
        raw = self.chat(sys_prompt, prompt)
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
        try:
            data = json.loads(cleaned)
            return {
                "summary": str(data.get("summary", "编译错误诊断完成")),
                "cause": str(data.get("cause", "")),
                "fix_steps": str(data.get("fix_steps", "")),
                "mode": f"{provider}:{self.config.effective_model()}",
            }
        except json.JSONDecodeError:
            return {
                "summary": "AI 诊断结果",
                "cause": cleaned,
                "fix_steps": "",
                "mode": f"{provider}:{self.config.effective_model()}",
            }


def _heuristic_error_advice(log_excerpt: str) -> Dict[str, str]:
    low = log_excerpt.lower()
    if "undefined control sequence" in low:
        return {
            "summary": "使用了未定义的 LaTeX 命令，通常是缺少对应宏包或命令拼写错误。",
            "cause": "当前导言区未加载该命令所属宏包（如 amsmath / booktabs / graphicx），或反斜杠后拼写有误。",
            "fix_steps": "开启工具栏「自动补全宏包」重新编译，或查看上方高亮的命令名是否拼写错误。",
        }
    if "missing $ inserted" in low:
        return {
            "summary": "在非数学模式中出现了数学符号（如 `_`、`^`、希腊字母），或公式中夹杂了空行。",
            "cause": "最常见原因是文件名/变量名中的下划线 `_` 未转义为 `\\_` ，或者 `equation`/`align` 环境内部出现了空行。",
            "fix_steps": "检查报错行附近是否有未转义的 `_` / `^`，或删除数学环境中的空行。",
        }
    if "extra alignment tab" in low:
        return {
            "summary": "表格该行的列数超过了列格式定义。",
            "cause": "某一行 `&` 的个数超过了 `tabular` 声明的列数，或上一行漏写了换行符 `\\\\`。",
            "fix_steps": "检查上一行末尾是否漏掉 `\\\\`，或补充 `\\begin{tabular}{...}` 的列数。",
        }
    if ".sty' not found" in low or ".cls' not found" in low:
        return {
            "summary": "找不到引用的宏包 `.sty` 或模板类 `.cls` 文件。",
            "cause": "本机 TeX 发行版未安装该宏包，或期刊模板类文件未放在当前项目根目录。",
            "fix_steps": "将期刊提供的 `.cls`/`.sty` 文件复制到项目文件夹中，或使用 TeX Live Manager 安装该宏包。",
        }
    return {
        "summary": "检测到 TeX 编译异常（已启用离线规则诊断）。",
        "cause": "请结合下方原始日志中的 `l.<行号>` 定位出错语句；在「API 设置」中配置 LLM Key 后可获得针对代码上下文的 AI 自动修复补丁。",
        "fix_steps": "先修复编辑器「实时诊断」面板中的红色语法错误，再重新编译。",
    }
