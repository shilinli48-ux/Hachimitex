"""Bundle website/index.html and ui/assets/icon.png into a standalone Cloudflare Worker (website/worker.js)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML_PATH = ROOT / "website" / "index.html"
ICON_PATH = ROOT / "website" / "icon.jpg"
FALLBACK_ICON_PATH = ROOT / "ui" / "assets" / "icon.png"
OUT_WORKER = ROOT / "website" / "worker.js"


def build() -> None:
    html_text = HTML_PATH.read_text(encoding="utf-8")
    icon_file = ICON_PATH if ICON_PATH.exists() else FALLBACK_ICON_PATH
    icon_mime = "image/jpeg" if icon_file.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    icon_b64 = base64.b64encode(icon_file.read_bytes()).decode("ascii")

    worker_js = f"""/**
 * Hachimitex Official Download Website (Cloudflare Worker)
 * Serves the Apple-minimalist download page, embedded hissing-cat icon, and
 * edge-cached GitHub Releases metadata API.
 */

const INDEX_HTML = {json.dumps(html_text, ensure_ascii=False)};
const ICON_B64 = {json.dumps(icon_b64)};
const ICON_MIME = {json.dumps(icon_mime)};
const GITHUB_RELEASE_API = "https://api.github.com/repos/shilinli48-ux/Hachimitex/releases/latest";

function decodeBase64Bytes(b64) {{
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}}

let cachedIconBytes = null;

export default {{
  async fetch(request) {{
    const url = new URL(request.url);

    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/index.html")) {{
      return new Response(INDEX_HTML, {{
        headers: {{
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "public, max-age=300",
        }},
      }});
    }}

    if (request.method === "GET" && (url.pathname === "/icon.png" || url.pathname === "/icon.jpg" || url.pathname === "/favicon.ico")) {{
      if (!cachedIconBytes) cachedIconBytes = decodeBase64Bytes(ICON_B64);
      return new Response(cachedIconBytes, {{
        headers: {{
          "Content-Type": ICON_MIME,
          "Cache-Control": "public, max-age=86400",
        }},
      }});
    }}

    if (request.method === "GET" && url.pathname === "/api/latest-release") {{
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

    return new Response("Not Found", {{ status: 404 }});
  }},
}};
"""
    OUT_WORKER.write_text(worker_js, encoding="utf-8")
    print(f"Built {OUT_WORKER} ({OUT_WORKER.stat().st_size} bytes)")


if __name__ == "__main__":
    build()
