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
from typing import Dict, List, Optional, Tuple


PROVIDER_PRESETS: Dict[str, Dict[str, object]] = {
    "demo": {
        "name": "离线学术演示（免 Key）",
        "base_url": "",
        "model": "offline-academic-demo",
        "needs_key": False,
        "protocol": "demo",
    },
    "deepseek": {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "needs_key": True,
        "protocol": "openai",
    },
    "siliconflow": {
        "name": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-7B-Instruct",
        "needs_key": True,
        "protocol": "openai",
    },
    "gemini": {
        "name": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "model": "gemini-2.5-flash",
        "needs_key": True,
        "protocol": "gemini",
    },
    "openai": {
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "needs_key": True,
        "protocol": "openai",
    },
    "claude": {
        "name": "Anthropic Claude",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-3-5-sonnet-latest",
        "needs_key": True,
        "protocol": "claude",
    },
    "openrouter": {
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "google/gemini-2.5-flash",
        "needs_key": True,
        "protocol": "openai",
    },
    "ollama": {
        "name": "Ollama 本地模型",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "needs_key": False,
        "protocol": "openai",
    },
    "custom": {
        "name": "自定义 OpenAI 兼容接口",
        "base_url": "",
        "model": "gpt-4o-mini",
        "needs_key": True,
        "protocol": "openai",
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
        if self.base_url.strip():
            return self.base_url.strip().rstrip("/")
        preset = PROVIDER_PRESETS.get(self.provider.lower(), {})
        return str(preset.get("base_url", ""))

    def effective_model(self) -> str:
        if self.model.strip():
            return self.model.strip()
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


class LLMClient:
    """Unified zero-dependency client for multiple LLM API providers."""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def _http_post_json(
        self, url: str, payload: Dict[str, object], headers: Dict[str, str]
    ) -> Dict[str, object]:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        ctx = ssl.create_default_context()
        try:
            # Bypass system HTTP proxy for local endpoints (e.g. Ollama on 127.0.0.1/localhost)
            if "://127.0.0.1" in url or "://localhost" in url:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                cm = opener.open(req, timeout=self.config.timeout)
            else:
                cm = urllib.request.urlopen(req, timeout=self.config.timeout, context=ctx)
            with cm as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"LLM API HTTP {e.code}: {body}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"无法连接 LLM API ({url}): {e.reason}") from e

    def chat(self, system_prompt: str, user_prompt: str) -> str:
        provider = self.config.provider.lower()
        protocol = self.config.effective_protocol()
        if protocol == "demo" or (provider != "ollama" and not self.config.api_key.strip()):
            raise RuntimeError("DEMO_MODE")

        if protocol == "openai":
            base = self.config.effective_base_url()
            if not base:
                raise RuntimeError("请填写自定义接口的 API Base URL")
            url = f"{base}/chat/completions"
            headers = {"Content-Type": "application/json"}
            if self.config.api_key.strip():
                headers["Authorization"] = f"Bearer {self.config.api_key.strip()}"
            if provider == "openrouter":
                headers["HTTP-Referer"] = "https://hachimitex.local"
                headers["X-Title"] = "Hachimitex"
            payload = {
                "model": self.config.effective_model(),
                "temperature": self.config.temperature,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            resp = self._http_post_json(url, payload, headers)
            return resp["choices"][0]["message"]["content"].strip()

        if protocol == "gemini":
            model = self.config.effective_model()
            base = self.config.effective_base_url()
            url = f"{base}/models/{model}:generateContent?key={self.config.api_key.strip()}"
            headers = {"Content-Type": "application/json"}
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": self.config.temperature},
            }
            resp = self._http_post_json(url, payload, headers)
            parts = resp["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts).strip()

        if protocol == "claude":
            url = f"{self.config.effective_base_url()}/messages"
            headers = {
                "Content-Type": "application/json",
                "x-api-key": self.config.api_key.strip(),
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
                blk.get("text", "") for blk in resp.get("content", []) if blk.get("type") == "text"
            ).strip()

        raise RuntimeError(f"Unsupported LLM provider: {provider}")

    def test_connection(self) -> Dict[str, object]:
        """Verify API reachability, auth, and model availability with a minimal ping."""
        t0 = time.time()
        provider = self.config.provider.lower()
        model = self.config.effective_model()
        if provider == "demo":
            return {
                "ok": True,
                "provider": "demo",
                "model": model,
                "latency_ms": 1,
                "reply": "OK",
                "message": "离线学术演示模式就绪（无需 API Key）",
            }
        if provider != "ollama" and not self.config.api_key.strip():
            return {
                "ok": False,
                "provider": provider,
                "model": model,
                "latency_ms": 0,
                "message": "请先填写 API Key",
            }
        try:
            old_timeout = self.config.timeout
            self.config.timeout = min(old_timeout, 15)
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
            if "HTTP 401" in err or "HTTP 403" in err:
                hint = "鉴权失败（API Key 无效或无权限）"
            elif "HTTP 404" in err:
                hint = f"接口或模型 `{model}` 不存在，请检查 Base URL 与模型名"
            elif "HTTP 429" in err:
                hint = "请求频率受限或余额不足 (HTTP 429)"
            elif provider == "ollama":
                hint = "无法连接本地 Ollama（请确认 `ollama serve` 已启动且端口为 11434）"
            else:
                hint = err[:200]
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
        # Strip optional markdown code fences
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
        parsed = json.loads(cleaned)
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
