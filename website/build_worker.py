"""Bundle website/index.html and website/icon.jpg into a standalone Cloudflare Worker (website/worker.js)
with edge-cached GitHub Releases metadata, streaming /dl/ proxy, privacy-first D1 telemetry,
and a token-protected Apple-minimalist /admin/stats dashboard.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML_PATH = ROOT / "website" / "index.html"
ICON_PATH = ROOT / "website" / "icon.jpg"
FALLBACK_ICON_PATH = ROOT / "ui" / "assets" / "icon.png"
OUT_WORKER = ROOT / "website" / "worker.js"

STATS_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="robots" content="noindex,nofollow" />
  <title>Hachimitex · 匿名使用统计看板</title>
  <style>
    :root {
      --bg: #fbfbfd; --surface: #ffffff; --surface-2: #f5f5f7;
      --border: rgba(0,0,0,0.08); --text: #1d1d1f; --text-dim: #515154; --text-muted: #86868b;
      --primary: #007aff; --accent-soft: rgba(0,122,255,0.12); --ok: #34c759;
      --font: -apple-system, BlinkMacSystemFont, "SF Pro Display", "PingFang SC", "Microsoft YaHei", sans-serif;
      --mono: "SF Mono", ui-monospace, Menlo, Consolas, monospace;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #0f0f11; --surface: #18181b; --surface-2: #222226;
        --border: rgba(255,255,255,0.10); --text: #f5f5f7; --text-dim: #b4b4ba; --text-muted: #8e8e93;
        --primary: #0a84ff; --accent-soft: rgba(10,132,255,0.18); --ok: #30d158;
      }
    }
    * { box-sizing: border-box; }
    body { margin: 0; background: var(--bg); color: var(--text); font-family: var(--font); -webkit-font-smoothing: antialiased; }
    .wrap { max-width: 980px; margin: 0 auto; padding: 32px 20px 56px; }
    .head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 24px; }
    .title { display: flex; align-items: center; gap: 10px; }
    .title img { width: 32px; height: 32px; border-radius: 8px; border: 1px solid var(--border); }
    .title h1 { margin: 0; font-size: 20px; letter-spacing: -0.02em; }
    .sub { font-size: 12.5px; color: var(--text-muted); margin-top: 2px; }
    .btn { border: 1px solid var(--border); background: var(--surface); color: var(--text); border-radius: 99px; padding: 7px 14px; font-size: 12.5px; font-weight: 600; cursor: pointer; }
    .btn:hover { background: var(--surface-2); }
    .kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 18px; }
    .card { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 18px; }
    .kpi-label { font-size: 12px; color: var(--text-muted); }
    .kpi-num { font-size: 30px; font-weight: 700; letter-spacing: -0.03em; margin-top: 6px; font-variant-numeric: tabular-nums; }
    .kpi-note { font-size: 11.5px; color: var(--ok); margin-top: 4px; }
    .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-top: 14px; }
    .card h2 { margin: 0 0 14px; font-size: 14.5px; font-weight: 600; }
    .chart { display: flex; align-items: flex-end; gap: 6px; height: 150px; padding-top: 16px; }
    .bar-col { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 6px; min-width: 0; height: 100%; justify-content: flex-end; }
    .bar-val { font-size: 10.5px; color: var(--text-dim); font-variant-numeric: tabular-nums; }
    .bar-fill { width: 100%; max-width: 34px; border-radius: 6px 6px 3px 3px; background: var(--primary); min-height: 4px; transition: height 0.25s ease; }
    .bar-fill.zero { background: var(--surface-2); }
    .bar-day { font-size: 10px; color: var(--text-muted); font-family: var(--mono); }
    .row-list { display: flex; flex-direction: column; gap: 10px; }
    .bar-row { display: flex; flex-direction: column; gap: 4px; }
    .bar-row-top { display: flex; justify-content: space-between; font-size: 12.5px; }
    .bar-track { height: 7px; border-radius: 99px; background: var(--surface-2); overflow: hidden; }
    .bar-inner { height: 100%; border-radius: 99px; background: var(--primary); }
    .muted { color: var(--text-muted); font-size: 12.5px; }
    .foot { margin-top: 24px; text-align: center; font-size: 12px; color: var(--text-muted); }
    @media (max-width: 760px) { .kpis { grid-template-columns: repeat(2, 1fr); } .grid-2 { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="head">
      <div class="title">
        <img src="/icon.jpg" alt="Hachimitex" />
        <div>
          <h1>Hachimitex 匿名使用统计</h1>
          <div class="sub" id="updatedAt">正在读取 Cloudflare D1 实时数据…</div>
        </div>
      </div>
      <button id="btnRefresh" class="btn">刷新数据</button>
    </div>

    <div class="kpis">
      <div class="card"><div class="kpi-label">今日活跃设备 (DAU)</div><div class="kpi-num" id="kpiDau">-</div><div class="kpi-note" id="kpiDayLabel">UTC+8</div></div>
      <div class="card"><div class="kpi-label">近 7 日活跃 (WAU)</div><div class="kpi-num" id="kpiWau">-</div><div class="kpi-note" id="kpiNew7d">近 7 日新增 -</div></div>
      <div class="card"><div class="kpi-label">近 30 日活跃 (MAU)</div><div class="kpi-num" id="kpiMau">-</div><div class="kpi-note">去重匿名设备</div></div>
      <div class="card"><div class="kpi-label">累计匿名装机设备</div><div class="kpi-num" id="kpiTotal">-</div><div class="kpi-note">历史总计</div></div>
    </div>

    <div class="card">
      <h2>近 14 天每日活跃设备数</h2>
      <div id="trendChart" class="chart"></div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h2>平台与芯片分布（累计设备）</h2>
        <div id="osList" class="row-list"></div>
      </div>
      <div class="card">
        <h2>客户端版本分布（近 30 日活跃）</h2>
        <div id="verList" class="row-list"></div>
      </div>
    </div>

    <div class="card" style="margin-top:14px;">
      <h2>近 14 天官网代理下载统计（/dl/*）</h2>
      <div id="dlList" class="row-list"></div>
    </div>

    <div class="foot">隐私声明：仅收集本地随机匿名设备 ID、系统类型与客户端版本号；不收集 IP 原文、GitHub 账号或任何论文内容。</div>
  </div>
  <script>
    const token = new URLSearchParams(location.search).get("token") || "";
    const esc = (s) => String(s || "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

    function renderBars(el, items, labelFn, valFn) {
      if (!items || !items.length) {
        el.innerHTML = '<div class="muted">暂无数据（客户端升级后启动检查更新会自动上报）</div>';
        return;
      }
      const total = items.reduce((acc, it) => acc + Number(valFn(it) || 0), 0) || 1;
      el.innerHTML = items.map((it) => {
        const v = Number(valFn(it) || 0);
        const pct = Math.max(2, Math.round((v / total) * 100));
        return `<div class="bar-row">
          <div class="bar-row-top"><span>${esc(labelFn(it))}</span><span><strong>${v}</strong> <span class="muted">(${Math.round((v / total) * 100)}%)</span></span></div>
          <div class="bar-track"><div class="bar-inner" style="width:${pct}%"></div></div>
        </div>`;
      }).join("");
    }

    async function loadStats() {
      const res = await fetch("/api/admin/stats?token=" + encodeURIComponent(token), { cache: "no-store" });
      if (!res.ok) {
        document.getElementById("updatedAt").textContent = "认证失败（HTTP " + res.status + "），请检查链接中的 token。";
        return;
      }
      const d = await res.json();
      document.getElementById("updatedAt").textContent = "统计日期（UTC+8）：" + d.today + " · 刚刚刷新";
      document.getElementById("kpiDau").textContent = d.dau;
      document.getElementById("kpiDayLabel").textContent = d.today + " (UTC+8)";
      document.getElementById("kpiWau").textContent = d.wau;
      document.getElementById("kpiNew7d").textContent = "近 7 日新增 " + d.new_installs_7d + " 台";
      document.getElementById("kpiMau").textContent = d.mau;
      document.getElementById("kpiTotal").textContent = d.total_installs;

      const trend = d.daily_trend || [];
      const maxV = Math.max(1, ...trend.map((x) => Number(x.active || 0)));
      document.getElementById("trendChart").innerHTML = trend.map((x) => {
        const v = Number(x.active || 0);
        const h = v > 0 ? Math.max(8, Math.round((v / maxV) * 100)) : 4;
        return `<div class="bar-col" title="${esc(x.day)}: ${v} 台活跃">
          <div class="bar-val">${v > 0 ? v : ""}</div>
          <div class="bar-fill ${v === 0 ? "zero" : ""}" style="height:${h}%"></div>
          <div class="bar-day">${esc(x.day.slice(5))}</div>
        </div>`;
      }).join("");

      const osMap = { mac: "macOS", win: "Windows", linux: "Linux" };
      renderBars(
        document.getElementById("osList"),
        d.by_os || [],
        (it) => (osMap[it.os] || it.os || "未知") + (it.arch ? " (" + it.arch + ")" : ""),
        (it) => it.count
      );
      renderBars(
        document.getElementById("verList"),
        d.by_version || [],
        (it) => "v" + (it.app_version || "未知"),
        (it) => it.count
      );
      renderBars(
        document.getElementById("dlList"),
        d.downloads_14d || [],
        (it) => it.asset,
        (it) => it.total
      );
    }

    document.getElementById("btnRefresh").addEventListener("click", loadStats);
    loadStats();
  </script>
</body>
</html>
"""


def build() -> None:
    html_text = HTML_PATH.read_text(encoding="utf-8")
    icon_file = ICON_PATH if ICON_PATH.exists() else FALLBACK_ICON_PATH
    icon_mime = "image/jpeg" if icon_file.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    icon_b64 = base64.b64encode(icon_file.read_bytes()).decode("ascii")

    worker_js = f"""/**
 * Hachimitex Official Download Website (Cloudflare Worker / Pages _worker.js)
 * Serves the Apple-minimalist download page, edge-cached GitHub Releases metadata API,
 * streaming /dl/ proxy, privacy-first D1 anonymous usage counter, and /admin/stats dashboard.
 */

const INDEX_HTML = {json.dumps(html_text, ensure_ascii=False)};
const STATS_HTML = {json.dumps(STATS_HTML, ensure_ascii=False)};
const ICON_B64 = {json.dumps(icon_b64)};
const ICON_MIME = {json.dumps(icon_mime)};
const REPO = "shilinli48-ux/Hachimitex";
const GITHUB_RELEASE_API = `https://api.github.com/repos/${{REPO}}/releases/latest`;
const ALLOWED_ASSETS = new Set([
  "Hachimitex-macOS.dmg",
  "Hachimitex-macOS.zip",
  "Hachimitex-Windows-x64.zip",
  "Hachimitex-HotUpdate.zip",
]);
const TAG_RE = /^v[0-9]+\\.[0-9]+\\.[0-9]+(?:-[a-zA-Z0-9.]+)?$/;
const CID_RE = /^[0-9a-f]{{16,64}}$/i;
const VER_RE = /^[0-9A-Za-z._-]{{1,24}}$/;
const ARCH_RE = /^[0-9A-Za-z._-]{{1,16}}$/;
const ALLOWED_OS = new Set(["mac", "win", "linux"]);

function decodeBase64Bytes(b64) {{
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}}

let cachedIconBytes = null;

function utc8Day(offsetDays = 0) {{
  const ms = Date.now() + 8 * 3600 * 1000 + offsetDays * 86400 * 1000;
  return new Date(ms).toISOString().slice(0, 10);
}}

function safeEqual(a, b) {{
  if (!a || !b || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}}

function isAuthorizedStats(request, url, env) {{
  const expected = String((env && env.STATS_TOKEN) || "").trim();
  if (!expected) return false;
  const qTok = (url.searchParams.get("token") || "").trim();
  const auth = (request.headers.get("Authorization") || "").trim();
  const bTok = auth.toLowerCase().startsWith("bearer ") ? auth.slice(7).trim() : "";
  return safeEqual(qTok, expected) || safeEqual(bTok, expected);
}}

async function recordActivePing(env, url) {{
  if (!env || !env.TELEMETRY_DB) return;
  try {{
    const cid = (url.searchParams.get("cid") || "").trim().toLowerCase();
    if (!CID_RE.test(cid)) return;
    const rawOs = (url.searchParams.get("os") || "").trim().toLowerCase();
    const osName = ALLOWED_OS.has(rawOs) ? rawOs : "unknown";
    const rawVer = (url.searchParams.get("v") || "").trim();
    const appVer = VER_RE.test(rawVer) ? rawVer : "";
    const rawArch = (url.searchParams.get("arch") || "").trim().toLowerCase();
    const arch = ARCH_RE.test(rawArch) ? rawArch : "";
    const day = utc8Day(0);

    await env.TELEMETRY_DB.batch([
      env.TELEMETRY_DB.prepare(
        "INSERT INTO installs (cid, first_seen, last_seen, app_version, os, arch) VALUES (?1, ?2, ?2, ?3, ?4, ?5) " +
        "ON CONFLICT(cid) DO UPDATE SET last_seen = excluded.last_seen, app_version = excluded.app_version, os = excluded.os, arch = excluded.arch"
      ).bind(cid, day, appVer, osName, arch),
      env.TELEMETRY_DB.prepare(
        "INSERT INTO daily_active (day, cid, app_version, os) VALUES (?1, ?2, ?3, ?4) " +
        "ON CONFLICT(day, cid) DO UPDATE SET app_version = excluded.app_version, os = excluded.os"
      ).bind(day, cid, appVer, osName),
    ]);
  }} catch (_) {{}}
}}

async function recordDownload(env, filename, request) {{
  if (!env || !env.TELEMETRY_DB || request.method !== "GET") return;
  const rng = (request.headers.get("Range") || "").trim();
  if (rng && !rng.startsWith("bytes=0-")) return;
  try {{
    const day = utc8Day(0);
    await env.TELEMETRY_DB.prepare(
      "INSERT INTO daily_downloads (day, asset, count) VALUES (?1, ?2, 1) " +
      "ON CONFLICT(day, asset) DO UPDATE SET count = count + 1"
    ).bind(day, filename).run();
  }} catch (_) {{}}
}}

async function handleAdminStatsJson(env) {{
  if (!env || !env.TELEMETRY_DB) {{
    return new Response(JSON.stringify({{ error: "TELEMETRY_DB binding not configured" }}), {{
      status: 500,
      headers: {{ "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" }},
    }});
  }}
  const today = utc8Day(0);
  const day7 = utc8Day(-6);
  const day14 = utc8Day(-13);
  const day30 = utc8Day(-29);

  const [rDau, rWau, rMau, rTot, rNew7, rTrend, rOs, rVer, rDl] = await env.TELEMETRY_DB.batch([
    env.TELEMETRY_DB.prepare("SELECT COUNT(DISTINCT cid) AS c FROM daily_active WHERE day = ?1").bind(today),
    env.TELEMETRY_DB.prepare("SELECT COUNT(DISTINCT cid) AS c FROM daily_active WHERE day >= ?1").bind(day7),
    env.TELEMETRY_DB.prepare("SELECT COUNT(DISTINCT cid) AS c FROM daily_active WHERE day >= ?1").bind(day30),
    env.TELEMETRY_DB.prepare("SELECT COUNT(*) AS c FROM installs"),
    env.TELEMETRY_DB.prepare("SELECT COUNT(*) AS c FROM installs WHERE first_seen >= ?1").bind(day7),
    env.TELEMETRY_DB.prepare("SELECT day, COUNT(DISTINCT cid) AS active FROM daily_active WHERE day >= ?1 GROUP BY day ORDER BY day ASC").bind(day14),
    env.TELEMETRY_DB.prepare("SELECT os, arch, COUNT(*) AS count FROM installs GROUP BY os, arch ORDER BY count DESC"),
    env.TELEMETRY_DB.prepare("SELECT app_version, COUNT(DISTINCT cid) AS count FROM daily_active WHERE day >= ?1 GROUP BY app_version ORDER BY count DESC").bind(day30),
    env.TELEMETRY_DB.prepare("SELECT asset, SUM(count) AS total FROM daily_downloads WHERE day >= ?1 GROUP BY asset ORDER BY total DESC").bind(day14),
  ]);

  const trendMap = new Map();
  for (const row of (rTrend.results || [])) trendMap.set(row.day, Number(row.active || 0));
  const dailyTrend = [];
  for (let d = -13; d <= 0; d++) {{
    const k = utc8Day(d);
    dailyTrend.push({{ day: k, active: trendMap.get(k) || 0 }});
  }}

  const body = {{
    today,
    dau: Number(rDau.results?.[0]?.c || 0),
    wau: Number(rWau.results?.[0]?.c || 0),
    mau: Number(rMau.results?.[0]?.c || 0),
    total_installs: Number(rTot.results?.[0]?.c || 0),
    new_installs_7d: Number(rNew7.results?.[0]?.c || 0),
    daily_trend: dailyTrend,
    by_os: rOs.results || [],
    by_version: rVer.results || [],
    downloads_14d: rDl.results || [],
  }};
  return new Response(JSON.stringify(body), {{
    headers: {{
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Robots-Tag": "noindex, nofollow",
    }},
  }});
}}

async function handleProxyDownload(request, url, env, ctx) {{
  const filename = url.pathname.slice("/dl/".length);
  if (!ALLOWED_ASSETS.has(filename)) {{
    return new Response("Not Found", {{ status: 404 }});
  }}
  if (ctx && typeof ctx.waitUntil === "function") {{
    ctx.waitUntil(recordDownload(env, filename, request));
  }}
  const tagParam = (url.searchParams.get("tag") || "").trim();
  const upstreamUrl = TAG_RE.test(tagParam)
    ? `https://github.com/${{REPO}}/releases/download/${{tagParam}}/${{filename}}`
    : `https://github.com/${{REPO}}/releases/latest/download/${{filename}}`;

  const fwdHeaders = new Headers({{ "User-Agent": "Hachimitex-Download-Proxy/1.0" }});
  for (const h of ["Range", "If-Range", "If-None-Match", "If-Modified-Since"]) {{
    const val = request.headers.get(h);
    if (val) fwdHeaders.set(h, val);
  }}

  const upstream = await fetch(upstreamUrl, {{
    method: request.method === "HEAD" ? "HEAD" : "GET",
    headers: fwdHeaders,
    redirect: "follow",
  }});

  if (!upstream.ok && upstream.status !== 206 && upstream.status !== 304) {{
    return Response.redirect(upstreamUrl, 302);
  }}

  const respHeaders = new Headers();
  for (const h of [
    "Content-Length",
    "Content-Range",
    "Accept-Ranges",
    "ETag",
    "Last-Modified",
  ]) {{
    const val = upstream.headers.get(h);
    if (val) respHeaders.set(h, val);
  }}
  if (!respHeaders.has("Accept-Ranges")) respHeaders.set("Accept-Ranges", "bytes");
  respHeaders.set("Content-Type", "application/octet-stream");
  respHeaders.set("Content-Disposition", `attachment; filename="${{filename}}"`);
  respHeaders.set("Cache-Control", TAG_RE.test(tagParam) ? "public, max-age=86400" : "public, max-age=300");

  return new Response(request.method === "HEAD" ? null : upstream.body, {{
    status: upstream.status,
    headers: respHeaders,
  }});
}}

export default {{
  async fetch(request, env, ctx) {{
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/admin/stats") {{
      if (!isAuthorizedStats(request, url, env)) {{
        return new Response("Unauthorized", {{ status: 401, headers: {{ "Cache-Control": "no-store", "X-Robots-Tag": "noindex" }} }});
      }}
      return new Response(STATS_HTML, {{
        headers: {{
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "no-store",
          "X-Robots-Tag": "noindex, nofollow",
        }},
      }});
    }}

    if (request.method === "GET" && url.pathname === "/api/admin/stats") {{
      if (!isAuthorizedStats(request, url, env)) {{
        return new Response(JSON.stringify({{ error: "Unauthorized" }}), {{
          status: 401,
          headers: {{ "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", "X-Robots-Tag": "noindex" }},
        }});
      }}
      return handleAdminStatsJson(env);
    }}

    if ((request.method === "GET" || request.method === "HEAD") && url.pathname.startsWith("/dl/")) {{
      return handleProxyDownload(request, url, env, ctx);
    }}

    if (request.method === "GET" && url.pathname === "/api/latest-release") {{
      if (ctx && typeof ctx.waitUntil === "function") {{
        ctx.waitUntil(recordActivePing(env, url));
      }}
      try {{
        const ghResp = await fetch(GITHUB_RELEASE_API, {{
          headers: {{
            "User-Agent": "Hachimitex-Website/1.0",
            "Accept": "application/vnd.github+json",
          }},
          cf: {{ cacheTtl: 180, cacheEverything: true }},
        }});
        if (!ghResp.ok) {{
          return new Response(JSON.stringify({{ pending: true }}), {{
            status: 200,
            headers: {{ "Content-Type": "application/json; charset=utf-8", "Cache-Control": "public, max-age=30" }},
          }});
        }}
        const data = await ghResp.json();
        const slim = {{
          tag_name: data.tag_name,
          name: data.name,
          published_at: data.published_at,
          html_url: data.html_url,
          body: (data.body || "").slice(0, 1800),
          assets: (data.assets || []).map((a) => ({{
            name: a.name,
            size: a.size,
            download_count: a.download_count,
            browser_download_url: a.browser_download_url,
          }})),
        }};
        return new Response(JSON.stringify(slim), {{
          headers: {{
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "public, max-age=180",
          }},
        }});
      }} catch (_) {{
        return new Response(JSON.stringify({{ pending: true }}), {{
          status: 200,
          headers: {{ "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" }},
        }});
      }}
    }}

    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/index.html")) {{
      if (env && env.ASSETS) return env.ASSETS.fetch(request);
      return new Response(INDEX_HTML, {{
        headers: {{
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "public, max-age=300",
        }},
      }});
    }}

    if (request.method === "GET" && (url.pathname === "/icon.png" || url.pathname === "/icon.jpg" || url.pathname === "/favicon.ico")) {{
      if (env && env.ASSETS) {{
        const iconUrl = new URL("/icon.jpg", url.origin);
        return env.ASSETS.fetch(new Request(iconUrl, request));
      }}
      if (!cachedIconBytes) cachedIconBytes = decodeBase64Bytes(ICON_B64);
      return new Response(cachedIconBytes, {{
        headers: {{
          "Content-Type": ICON_MIME,
          "Cache-Control": "public, max-age=86400",
        }},
      }});
    }}

    if (env && env.ASSETS) return env.ASSETS.fetch(request);
    return new Response("Not Found", {{ status: 404 }});
  }},
}};
"""
    OUT_WORKER.write_text(worker_js, encoding="utf-8")
    print(f"Built {OUT_WORKER} ({OUT_WORKER.stat().st_size} bytes)")


if __name__ == "__main__":
    build()
