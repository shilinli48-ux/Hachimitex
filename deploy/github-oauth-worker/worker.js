/**
 * Hachimitex Stateless GitHub OAuth Relay (Cloudflare Worker — Zero Data Stored)
 *
 * Enables 1-click "Sign in with GitHub -> Authorize -> Auto-return to Desktop App"
 * with NO 8-digit device code and NO embedded client_secret in the desktop binary.
 *
 * Endpoints:
 *   GET  /health    -> {"ok": true}
 *   GET  /callback  -> Relays GitHub's ?code=...&state=... back to http://127.0.0.1:<port>/api/github/oauth/callback
 *   POST /exchange  -> Swaps {code, code_verifier, redirect_uri} for GitHub access_token using secret GITHUB_CLIENT_SECRET
 *
 * Required Cloudflare Worker Secrets / Vars:
 *   GITHUB_CLIENT_ID      (wrangler secret or vars)
 *   GITHUB_CLIENT_SECRET  (wrangler secret put GITHUB_CLIENT_SECRET)
 */

function decodeStatePort(state) {
  if (!state || typeof state !== "string") return null;
  try {
    const b64 = state.replace(/-/g, "+").replace(/_/g, "/");
    const pad = "=".repeat((4 - (b64.length % 4)) % 4);
    const parsed = JSON.parse(atob(b64 + pad));
    const port = Number(parsed && parsed.p);
    if (Number.isInteger(port) && port >= 1024 && port <= 65535) {
      return port;
    }
  } catch (_) {}
  return null;
}

function jsonResp(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
    },
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/health") {
      return jsonResp({
        ok: true,
        service: "hachimitex-github-oauth",
        configured: Boolean(env.GITHUB_CLIENT_ID && env.GITHUB_CLIENT_SECRET),
      });
    }

    // Step 1: GitHub redirects browser here with ?code=...&state=...
    // We ONLY forward the short-lived PKCE-protected code back to localhost (never an access_token).
    if (request.method === "GET" && url.pathname === "/callback") {
      const state = url.searchParams.get("state") || "";
      const code = url.searchParams.get("code") || "";
      const err = url.searchParams.get("error") || "";
      const errDesc = url.searchParams.get("error_description") || "";
      const port = decodeStatePort(state);

      if (!port) {
        return new Response("Invalid OAuth state (missing local port).", { status: 400 });
      }

      const localCb = new URL(`http://127.0.0.1:${port}/api/github/oauth/callback`);
      if (code) localCb.searchParams.set("code", code);
      if (state) localCb.searchParams.set("state", state);
      if (err) localCb.searchParams.set("error", err);
      if (errDesc) localCb.searchParams.set("error_description", errDesc);
      return Response.redirect(localCb.toString(), 302);
    }

    // Step 2: Hachimitex desktop backend calls POST /exchange directly with code + PKCE code_verifier.
    if (request.method === "POST" && url.pathname === "/exchange") {
      if (!env.GITHUB_CLIENT_ID || !env.GITHUB_CLIENT_SECRET) {
        return jsonResp({ error: "Worker 尚未配置 GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET" }, 500);
      }
      let body;
      try {
        body = await request.json();
      } catch (_) {
        return jsonResp({ error: "Invalid JSON body" }, 400);
      }
      const code = String(body.code || "").trim();
      const codeVerifier = String(body.code_verifier || "").trim();
      const redirectUri = String(body.redirect_uri || `${url.origin}/callback`).trim();
      if (!code || !codeVerifier) {
        return jsonResp({ error: "Missing code or PKCE code_verifier" }, 400);
      }

      const ghResp = await fetch("https://github.com/login/oauth/access_token", {
        method: "POST",
        headers: {
          "Accept": "application/json",
          "Content-Type": "application/json",
          "User-Agent": "Hachimitex-OAuth-Relay/1.0",
        },
        body: JSON.stringify({
          client_id: env.GITHUB_CLIENT_ID,
          client_secret: env.GITHUB_CLIENT_SECRET,
          code,
          redirect_uri: redirectUri,
          code_verifier: codeVerifier,
        }),
      });

      const data = await ghResp.json();
      if (!ghResp.ok || data.error || !data.access_token) {
        return jsonResp(
          {
            error: data.error || "token_exchange_failed",
            error_description: data.error_description || "Failed to exchange GitHub code",
          },
          400
        );
      }

      return jsonResp({
        access_token: data.access_token,
        token_type: data.token_type || "bearer",
        scope: data.scope || "",
      });
    }

    return jsonResp({ error: "Not found" }, 404);
  },
};
