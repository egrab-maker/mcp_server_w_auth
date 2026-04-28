# Figma Make — MCP OAuth Connection Flow

This document shows the raw server logs from a successful Figma Make custom connector
connection, annotated step by step. The flow demonstrates the full OAuth 2.0 Authorization
Code sequence with PKCE between Figma Make and the MCP auth server.

---

## Flow Overview

```
Step 1  →  Figma probes MCP endpoint (no token)        → 401 Unauthorized
Step 2  →  Figma looks for oauth-protected-resource     → 404 (fallback triggered)
Step 3  →  Figma fetches authorization server metadata  → 200 OK
Step 4  →  Figma opens /authorize in user's browser    → 302 redirect to Figma callback
Step 5  →  Figma looks for oauth-protected-resource     → 404 (second pass)
Step 6  →  Figma fetches metadata again (server-side)  → 200 OK
Step 7  →  Figma POSTs to /token to exchange code      → 200 OK + access_token
Step 8  →  Figma connects to MCP with Bearer token     → Full MCP session (x2)
```

---

## Step 1 — MCP Probe (Unauthenticated)

> Figma's backend sends an initial request to the MCP endpoint with no token.
> The server returns 401, signaling that authentication is required.
> This is how Figma discovers that the resource is protected.

```
2026-04-10 09:17:59,460 ============================================================
2026-04-10 09:17:59,460 MCP  POST http://...taile723c.ts.net/mcp
2026-04-10 09:17:59,460 --- Headers ---
2026-04-10 09:17:59,460   User-Agent: node
2026-04-10 09:17:59,460   Accept: application/json, text/event-stream
2026-04-10 09:17:59,460   Content-Type: application/json
2026-04-10 09:17:59,462 --- Raw Body ---
2026-04-10 09:17:59,462   {"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"figma-synapse-client","version":"1.0.0"}},"jsonrpc":"2.0","id":0}
2026-04-10 09:17:59,463 /mcp — missing or invalid bearer token
2026-04-10 09:17:59,463 "POST /mcp HTTP/1.1" 401 -
```

**Key observations:**
- Figma's MCP client identifies itself as `figma-synapse-client` version `1.0.0`
- Figma requests MCP protocol version `2025-11-25`
- No `Authorization` header is present — this is intentional; Figma probes first
- Server correctly returns `401`

---

## Step 2 — Protected Resource Discovery (RFC 9470 / OAuth 2.0 Protected Resource Metadata)

> After receiving 401, Figma attempts to find an `oauth-protected-resource` document
> to discover which authorization server protects this resource. Both attempts return 404.
> Figma handles this gracefully and falls back to direct authorization server discovery.

```
2026-04-10 09:18:05,140 "GET /.well-known/oauth-protected-resource/mcp HTTP/1.1" 404 -
2026-04-10 09:18:07,101 "GET /.well-known/oauth-protected-resource HTTP/1.1" 404 -
```

**Key observations:**
- Figma first tries a resource-specific path, then the root path
- 404 is acceptable — Figma falls back to `/.well-known/oauth-authorization-server`

---

## Step 3 — Authorization Server Metadata Discovery (RFC 8414)

> Figma fetches the OAuth 2.0 Authorization Server Metadata document to discover
> the authorization endpoint and token endpoint URLs.
> This is how Figma knows where to redirect the user and where to exchange tokens.

```
2026-04-10 09:18:07,858 ============================================================
2026-04-10 09:18:07,858 METADATA  GET http://...taile723c.ts.net/.well-known/oauth-authorization-server
2026-04-10 09:18:07,858 --- Headers ---
2026-04-10 09:18:07,858   User-Agent: node
2026-04-10 09:18:07,858   Accept: application/json
2026-04-10 09:18:07,858   Mcp-Protocol-Version: 2025-11-25
2026-04-10 09:18:07,859 ============================================================
2026-04-10 09:18:07,859 "GET /.well-known/oauth-authorization-server HTTP/1.1" 200 -
```

**Server responded with:**
```json
{
  "issuer": "https://...taile723c.ts.net",
  "authorization_endpoint": "https://...taile723c.ts.net/authorize",
  "token_endpoint": "https://...taile723c.ts.net/token",
  "response_types_supported": ["code"],
  "grant_types_supported": ["authorization_code"],
  "token_endpoint_auth_methods_supported": ["client_secret_post"]
}
```

**Key observations:**
- This request is server-to-server (`User-Agent: node`), not a browser
- Figma includes `Mcp-Protocol-Version: 2025-11-25` to identify the MCP spec version
- The metadata tells Figma exactly where to send the user and where to exchange tokens

---

## Step 4 — Authorization Request (User's Browser)

> Figma opens the authorization endpoint in the user's browser.
> The user would authenticate here (e.g., log in with their company credentials).
> The server auto-approves in this test setup and immediately redirects back to Figma.

```
2026-04-10 09:18:08,720 ============================================================
2026-04-10 09:18:08,720 AUTHORIZE  GET http://...taile723c.ts.net/authorize?...
2026-04-10 09:18:08,720 --- Headers ---
2026-04-10 09:18:08,720   User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) ... Chrome/147.0.0.0
2026-04-10 09:18:08,720   Referer: https://staging.figma.com/
2026-04-10 09:18:08,721 --- Query Params ---
2026-04-10 09:18:08,721   response_type=code
2026-04-10 09:18:08,721   client_id=test-figma-client
2026-04-10 09:18:08,721   code_challenge=XIt74Sqxod_2mFnc6wjdnre3QqiA6l6ZxYoMGnY_sOA
2026-04-10 09:18:08,721   code_challenge_method=S256
2026-04-10 09:18:08,721   redirect_uri=https://staging.figma.com/oauth/mcp/callback
2026-04-10 09:18:08,721   state={"serverId":"c9d0861f-...","state":"133a7ed1-...","fuid":"1581369017888565050"}
2026-04-10 09:18:08,721 ============================================================
2026-04-10 09:18:08,721 /authorize — issued code, redirecting to Figma callback
2026-04-10 09:18:08,722 "GET /authorize HTTP/1.1" 302 -
```

**Key observations:**
- `User-Agent` is Chrome — this request comes from the user's actual browser, not Figma's backend
- `response_type=code` confirms this is the Authorization Code flow 
- `code_challenge` + `code_challenge_method=S256` — Figma always sends PKCE regardless of server metadata
- `state` is a JSON blob containing Figma-internal identifiers; must be echoed back unchanged
- `redirect_uri` is `https://staging.figma.com/oauth/mcp/callback` — must be pre-registered
- Server responds `302`, redirecting the browser to Figma's callback with `?code=...&state=...`

---

## Step 5 & 6 — Second Resource Discovery + Metadata Fetch (Server-Side, Post-Redirect)

> After the user is redirected back to Figma's callback, Figma's backend runs the
> same discovery sequence again before exchanging the code for a token.

```
2026-04-10 09:18:10,687 "GET /.well-known/oauth-protected-resource/mcp HTTP/1.1" 404 -
2026-04-10 09:18:13,095 "GET /.well-known/oauth-protected-resource HTTP/1.1" 404 -
2026-04-10 09:18:13,608 METADATA  GET /.well-known/oauth-authorization-server  → 200
```

---

## Step 7 — Token Exchange

> Figma's backend (not the browser) exchanges the authorization code for an access token.
> Credentials are sent in the POST body (client_secret_post), not as Basic auth.
> The PKCE verifier is included so the server can validate the challenge from Step 4.

```
2026-04-10 09:18:14,150 ============================================================
2026-04-10 09:18:14,150 TOKEN  POST http://...taile723c.ts.net/token
2026-04-10 09:18:14,150 --- Headers ---
2026-04-10 09:18:14,150   User-Agent: node
2026-04-10 09:18:14,150   Content-Type: application/x-www-form-urlencoded
2026-04-10 09:18:14,151 --- Form Body ---
2026-04-10 09:18:14,151   grant_type=authorization_code
2026-04-10 09:18:14,151   code=ije7...ckzc
2026-04-10 09:18:14,151   code_verifier=RNX8yL-RqLt-mYllsod5hSRC7yE0xOJegJEd11zlmnt
2026-04-10 09:18:14,151   redirect_uri=https://staging.figma.com/oauth/mcp/callback
2026-04-10 09:18:14,151   client_id=test-figma-client
2026-04-10 09:18:14,151   client_secret=test...cret
2026-04-10 09:18:14,151 ============================================================
2026-04-10 09:18:14,151 /token — issued access token
2026-04-10 09:18:14,151 "POST /token HTTP/1.1" 200 -
```

**Key observations:**
- `grant_type=authorization_code` — confirms Authorization Code flow, not machine-to-machine
- `code_verifier` is the plain-text PKCE secret; server must SHA-256 hash it and compare against the stored `code_challenge` from Step 4
- `client_id` and `client_secret` are in the form body (`client_secret_post`), not in an `Authorization: Basic` header
- `code` is single-use and short-lived; server invalidates it after this exchange
- Server returns `{ "access_token": "...", "token_type": "Bearer", "expires_in": 3600 }`

---

## Step 8 — MCP Sessions (Authenticated)

> With a valid Bearer token, Figma opens two MCP sessions back-to-back.
> Each follows the same handshake: initialize → notifications/initialized → tools/list.
> The two sessions likely correspond to Figma's read-tools and write-tools separation.

### Session 1

```
2026-04-10 09:18:32,557   Authorization: Bearer zOhX8QBeNWJ...
2026-04-10 09:18:32,558   {"method":"initialize","params":{"protocolVersion":"2025-11-25",...,"clientInfo":{"name":"figma-synapse-client","version":"1.0.0"}},"jsonrpc":"2.0","id":0}
2026-04-10 09:18:32,558 /mcp — initialize  → 200

2026-04-10 09:18:33,144   {"method":"notifications/initialized","jsonrpc":"2.0"}
2026-04-10 09:18:33,145 /mcp — notifications/initialized  → 204

2026-04-10 09:18:33,544   {"method":"tools/list","jsonrpc":"2.0","id":1}
2026-04-10 09:18:33,544 /mcp — tools/list  → 200
```

### Session 2

```
2026-04-10 09:18:35,166   Authorization: Bearer zOhX8QBeNWJ...
2026-04-10 09:18:35,166   {"method":"initialize",...}
2026-04-10 09:18:35,167 /mcp — initialize  → 200

2026-04-10 09:18:35,480   {"method":"notifications/initialized",...}
2026-04-10 09:18:35,481 /mcp — notifications/initialized  → 204

2026-04-10 09:18:35,768   {"method":"tools/list","jsonrpc":"2.0","id":1}
2026-04-10 09:18:35,768 /mcp — tools/list  → 200
```

**Key observations:**
- Both sessions use the same Bearer token issued in Step 7
- `initialize` negotiates the MCP protocol version; Figma requests `2025-11-25`, server responds with `2025-03-26`
- `notifications/initialized` is a one-way notification (no response expected) — server returns `204 No Content`
- `tools/list` returns the available tools; Figma uses this to populate the connector's tool management UI
- Total elapsed time from first probe (Step 1) to connected state: ~36 seconds (largely user interaction time in the browser)
