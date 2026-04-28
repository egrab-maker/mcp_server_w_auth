# Figma Make — MCP OAuth Connection Flow (Full PKCE + Refresh Token)

This document shows the raw server logs from a successful Figma Make custom connector
connection using the **OAuth 2.0 (default)** flow. It captures the full sequence including
Dynamic Client Registration (DCR), PKCE challenge/verify, and refresh token issuance.

Captured: **2026-04-10 12:04:26 – 12:04:39**

---

## What's new vs. the basic flow

| Feature | Basic flow (`connection_flow.md`) | This flow |
|---|---|---|
| Client credentials | Pre-configured in `.env` | Dynamically registered (DCR) |
| PKCE | Sent by Figma, ignored by server | Sent by Figma, **validated by server** |
| Refresh token | Not issued | **Issued alongside access token** |
| Metadata | No `code_challenge_methods_supported` | Includes `"S256"` |

---

## Flow Overview

```
Step 1  →  Figma probes MCP endpoint (no token)              → 401 Unauthorized
Step 2  →  Figma looks for oauth-protected-resource           → 404 (fallback triggered)
Step 3  →  Figma fetches authorization server metadata        → 200 OK
Step 4  →  Figma registers itself via Dynamic Client Reg.     → 201 Created (fresh client_id)
Step 5  →  Figma opens /authorize in user's browser          → 302 → Figma callback
Step 6  →  Figma looks for oauth-protected-resource (again)   → 404 (second pass)
Step 7  →  Figma fetches metadata again (server-side)         → 200 OK
Step 8  →  Figma POSTs to /token; server validates PKCE       → 200 OK + access_token + refresh_token
Step 9  →  Figma connects to MCP with Bearer token            → Full MCP session (multiple workers)
```

---

## Step 1 — MCP Probe (Unauthenticated)

> Figma's backend sends an initial request to the MCP endpoint with no token.
> The server returns 401, which kicks off the OAuth discovery sequence.
> This is how Figma detects that the resource is protected and authentication is required.

```
2026-04-10 12:04:26,590 ============================================================
2026-04-10 12:04:26,590 MCP  POST http://...taile723c.ts.net/mcp
2026-04-10 12:04:26,590 --- Headers ---
2026-04-10 12:04:26,590   User-Agent: node
2026-04-10 12:04:26,590   Accept: application/json, text/event-stream
2026-04-10 12:04:26,590   Content-Type: application/json
2026-04-10 12:04:26,591 --- Raw Body ---
2026-04-10 12:04:26,591   {"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"figma-synapse-client","version":"1.0.0"}},"jsonrpc":"2.0","id":0}
2026-04-10 12:04:26,591 ============================================================
2026-04-10 12:04:26,591 /mcp — missing or invalid bearer token
2026-04-10 12:04:26,591 "POST /mcp HTTP/1.1" 401 -
```

**Key observations:**
- Figma identifies its MCP client as `figma-synapse-client` version `1.0.0`
- No `Authorization` header — this probe is intentional; Figma always starts unauthenticated
- Server returns `401`, triggering OAuth discovery

---

## Step 2 — Protected Resource Discovery (RFC 9470)

> After receiving 401, Figma tries two well-known paths to find an `oauth-protected-resource`
> document that would identify which authorization server protects this MCP endpoint.
> Both return 404 because we haven't implemented them. Figma handles this gracefully
> and falls back to direct authorization server discovery.

```
2026-04-10 12:04:27,119 "GET /.well-known/oauth-protected-resource/mcp HTTP/1.1" 404 -
2026-04-10 12:04:27,206 "GET /.well-known/oauth-protected-resource HTTP/1.1" 404 -
```

**Key observations:**
- Figma tries a resource-specific path first, then the root path
- 404 here is acceptable — Figma falls back to `/.well-known/oauth-authorization-server`
- A production setup could implement these to explicitly point at an external auth server (e.g., Okta)

---

## Step 3 — Authorization Server Metadata Discovery (RFC 8414)

> Figma fetches the OAuth 2.0 Authorization Server Metadata document to discover
> all server capabilities and endpoint URLs. This is the first place PKCE support
> and refresh token support are advertised.

```
2026-04-10 12:04:27,289 ============================================================
2026-04-10 12:04:27,289 METADATA  GET http://...taile723c.ts.net/.well-known/oauth-authorization-server
2026-04-10 12:04:27,289 --- Headers ---
2026-04-10 12:04:27,289   User-Agent: node
2026-04-10 12:04:27,289   Accept: application/json
2026-04-10 12:04:27,289   Mcp-Protocol-Version: 2025-11-25
2026-04-10 12:04:27,289 ============================================================
2026-04-10 12:04:27,289 "GET /.well-known/oauth-authorization-server HTTP/1.1" 200 -
```

**Server responded with:**
```json
{
  "issuer": "https://...taile723c.ts.net",
  "authorization_endpoint": "https://...taile723c.ts.net/authorize",
  "token_endpoint": "https://...taile723c.ts.net/token",
  "registration_endpoint": "https://...taile723c.ts.net/register",
  "response_types_supported": ["code"],
  "grant_types_supported": ["authorization_code", "refresh_token"],
  "token_endpoint_auth_methods_supported": ["client_secret_post"],
  "code_challenge_methods_supported": ["S256"]
}
```

**Key observations:**
- `registration_endpoint` is present — this tells Figma it can register itself dynamically (DCR)
- `grant_types_supported` includes `"refresh_token"` — Figma will request a refresh token during DCR
- `code_challenge_methods_supported: ["S256"]` — advertises that the server will validate PKCE (new)
- This request is server-to-server (`User-Agent: node`), not a browser request

---

## Step 4 — Dynamic Client Registration (RFC 7591)

> Because the metadata included a `registration_endpoint`, Figma registers itself as a
> client before initiating the authorization flow. This is how Figma obtains a
> `client_id` and `client_secret` without any manual pre-configuration.

```
2026-04-10 12:04:27,668 ============================================================
2026-04-10 12:04:27,668 REGISTER  POST http://...taile723c.ts.net/register
2026-04-10 12:04:27,668 --- Headers ---
2026-04-10 12:04:27,668   User-Agent: node
2026-04-10 12:04:27,668   Content-Type: application/json
2026-04-10 12:04:27,668 --- Raw Body ---
2026-04-10 12:04:27,668   {
                              "redirect_uris": ["https://www.figma.com/oauth/mcp/callback"],
                              "client_name": "Figma Make",
                              "client_uri": "https://figma.com",
                              "logo_uri": "https://static.figma.com/app/icon/1/favicon.ico",
                              "contacts": ["support@figma.com"],
                              "tos_uri": "https://figma.com/tos",
                              "policy_uri": "https://www.figma.com/summary-of-policy/",
                              "token_endpoint_auth_method": "client_secret_basic",
                              "grant_types": ["authorization_code", "refresh_token"],
                              "response_types": ["code"]
                          }
2026-04-10 12:04:27,668 ============================================================
2026-04-10 12:04:27,668 /register — registered new client_id=x7ZOydqA_8t2xgQcVYAS1A name=Figma Make
2026-04-10 12:04:27,668 "POST /register HTTP/1.1" 201 -
```

**Key observations:**
- Figma registers `["authorization_code", "refresh_token"]` in `grant_types` — explicitly requesting refresh token support
- `token_endpoint_auth_method: "client_secret_basic"` is declared in the registration, but Figma will actually send credentials in the POST body (`client_secret_post`) at token time — most auth servers accept both
- The `redirect_uri` (`https://www.figma.com/oauth/mcp/callback`) is registered here and must match exactly in Step 5
- The server responds `201 Created` with a freshly generated `client_id` (`x7ZOydqA_8t2xgQcVYAS1A`) and `client_secret`
- For a production auth server (e.g., Okta), this endpoint would persist the client registration permanently

---

## Step 5 — Authorization Request (User's Browser)

> Figma opens the authorization endpoint in the user's browser, passing the PKCE
> `code_challenge`. The server stores this challenge alongside the auth code.
> In a production setup, the user would authenticate here (e.g., Okta login page).
> This test server auto-approves and immediately redirects back to Figma.

```
2026-04-10 12:04:28,039 ============================================================
2026-04-10 12:04:28,039 AUTHORIZE  GET http://...taile723c.ts.net/authorize
2026-04-10 12:04:28,039 --- Headers ---
2026-04-10 12:04:28,039   User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) ... Chrome/147.0.0.0
2026-04-10 12:04:28,039   Referer: https://www.figma.com/
2026-04-10 12:04:28,040 --- Query Params ---
2026-04-10 12:04:28,040   response_type=code
2026-04-10 12:04:28,040   client_id=x7ZOydqA_8t2xgQcVYAS1A
2026-04-10 12:04:28,040   code_challenge=tiNyySeHAFVMUq9MPIJsYZ08KNSFAi8XUDcJpE1sqoI
2026-04-10 12:04:28,040   code_challenge_method=S256
2026-04-10 12:04:28,040   redirect_uri=https://www.figma.com/oauth/mcp/callback
2026-04-10 12:04:28,040   state={"serverId":"e4382efb-...","state":"ba685ee6-...","fuid":"1595657622540021257"}
2026-04-10 12:04:28,040 ============================================================
2026-04-10 12:04:28,040 /authorize — issued code (PKCE), redirecting to Figma callback
2026-04-10 12:04:28,041 "GET /authorize HTTP/1.1" 302 -
```

**Key observations:**
- `User-Agent` is Chrome and `Referer` is `https://www.figma.com/` — this is the user's actual browser, not Figma's backend
- `client_id=x7ZOydqA_8t2xgQcVYAS1A` matches the freshly registered client from Step 4
- `code_challenge=tiNyySeH...` is `base64url(SHA-256(code_verifier))` — computed by Figma client-side; the raw `code_verifier` never travels here
- `code_challenge_method=S256` specifies the hashing algorithm; this is the only algorithm our server accepts
- The server stores `code_challenge` alongside the auth code for later verification in Step 8
- Log message now says **"issued code (PKCE)"** — confirming PKCE is active
- `state` is a JSON blob of Figma-internal identifiers; echoed back verbatim in the redirect
- Server responds `302`, redirecting the browser to `https://www.figma.com/oauth/mcp/callback?code=...&state=...`

---

## Step 6 & 7 — Second Resource Discovery + Metadata Fetch (Server-Side, Post-Redirect)

> After the user's browser lands on Figma's callback URL, Figma's backend runs the
> same discovery sequence again before exchanging the code for a token.
> This is a repeat of Steps 2 & 3, now from a different Figma server node.

```
2026-04-10 12:04:30,027 "GET /.well-known/oauth-protected-resource/mcp HTTP/1.1" 404 -
2026-04-10 12:04:30,572 "GET /.well-known/oauth-protected-resource HTTP/1.1" 404 -
2026-04-10 12:04:30,837 METADATA  GET /.well-known/oauth-authorization-server  → 200
```

**Key observations:**
- This request comes from a different IP (`54.191.106.202`) than the initial probe — Figma's infrastructure is distributed
- Figma re-reads the metadata to ensure it has the correct `token_endpoint` URL before making the token request

---

## Step 8 — Token Exchange with PKCE Verification

> Figma's backend (not the browser) exchanges the authorization code for tokens.
> The `code_verifier` is sent in plain text; the server hashes it with SHA-256,
> base64url-encodes the result, and compares it to the `code_challenge` stored in Step 5.
> On success, both an access token and a refresh token are issued.

```
2026-04-10 12:04:31,113 ============================================================
2026-04-10 12:04:31,113 TOKEN  POST http://...taile723c.ts.net/token
2026-04-10 12:04:31,114 --- Headers ---
2026-04-10 12:04:31,114   User-Agent: node
2026-04-10 12:04:31,114   Content-Type: application/x-www-form-urlencoded
2026-04-10 12:04:31,115 --- Form Body ---
2026-04-10 12:04:31,115   grant_type=authorization_code
2026-04-10 12:04:31,115   code=9ze-...UKng
2026-04-10 12:04:31,115   code_verifier=PGgtoBezea7QU2mWqGgv2.sfAZC.Z3y.OgCVSe1ywvs
2026-04-10 12:04:31,115   redirect_uri=https://www.figma.com/oauth/mcp/callback
2026-04-10 12:04:31,115   client_id=x7ZOydqA_8t2xgQcVYAS1A
2026-04-10 12:04:31,115   client_secret=2wYd...58lo
2026-04-10 12:04:31,115 ============================================================
2026-04-10 12:04:31,115 /token — PKCE verified OK
2026-04-10 12:04:31,115 /token — issued access token + refresh token (authorization_code)
2026-04-10 12:04:31,115 "POST /token HTTP/1.1" 200 -
```

**PKCE verification (what the server did internally):**
```
SHA-256("PGgtoBezea7QU2mWqGgv2.sfAZC.Z3y.OgCVSe1ywvs")
  → base64url encode (no padding)
  → "tiNyySeHAFVMUq9MPIJsYZ08KNSFAi8XUDcJpE1sqoI"  ✓ matches stored code_challenge
```

**Key observations:**
- `code_verifier` is the original random secret Figma generated before Step 5; it was never sent over the wire until now
- Server computes `base64url(SHA-256(code_verifier))` and confirms it matches the `code_challenge` stored in Step 5 — **PKCE verified OK** (new)
- `client_id` and `client_secret` are sent in the POST body (`client_secret_post`), not as `Authorization: Basic`
- `code` is single-use and consumed immediately; a second attempt with the same code would return `invalid_grant`
- Server returns `{ "access_token": "...", "token_type": "Bearer", "expires_in": 3600, "refresh_token": "..." }` — **refresh token now included** (new)
- The refresh token has a 30-day TTL and can be used to get new access tokens without re-authenticating the user

---

## Step 9 — MCP Sessions (Authenticated, Multiple Workers)

> With a valid Bearer token, Figma spins up multiple MCP sessions in parallel across
> different backend nodes. Each follows the same handshake sequence:
> initialize → notifications/initialized → tools/list.

```
2026-04-10 12:04:36,265   Authorization: Bearer THd63u6kn7yEeHh2ucd70rHaa82cQZqODa0ZK9qB1aN34XXl_HGOmcrX3tWw-xVi
2026-04-10 12:04:36,266   {"method":"initialize","params":{"protocolVersion":"2025-11-25",...,"clientInfo":{"name":"figma-synapse-client","version":"1.0.0"}},"jsonrpc":"2.0","id":0}
2026-04-10 12:04:36,266 /mcp — initialize  → 200

2026-04-10 12:04:36,561   {"method":"notifications/initialized","jsonrpc":"2.0"}
2026-04-10 12:04:36,561 /mcp — notifications/initialized  → 204

2026-04-10 12:04:36,794   {"method":"tools/list","jsonrpc":"2.0","id":1}
2026-04-10 12:04:36,794 /mcp — tools/list  → 200
```

Multiple Figma worker nodes (IPs `100.21.251.219`, `44.229.244.147`, `54.148.212.110`) all
connect in parallel using the same Bearer token within a ~3-second window.

**Key observations:**
- All workers use the identical Bearer token issued in Step 8 — the token is not worker-specific
- `initialize` negotiates the MCP protocol version; Figma requests `2025-11-25`, server responds with `2025-03-26`
- `notifications/initialized` is a one-way notification — server returns `204 No Content` (no response body)
- `tools/list` returns the available tools; Figma uses this to populate the connector's tool management UI
- Total elapsed time from first probe to active MCP session: **~10 seconds** (most of which is the browser redirect round-trip)

---

## Summary: What a Production Auth Server (e.g., Okta) Must Support

| Requirement | RFC | Notes |
|---|---|---|
| Authorization Code flow | RFC 6749 | `response_type=code` |
| PKCE (S256) | RFC 7636 | `code_challenge` / `code_verifier` validation |
| Dynamic Client Registration | RFC 7591 | `POST /register` endpoint |
| Refresh tokens | RFC 6749 §6 | Returned alongside access token; 30-day TTL typical |
| Authorization Server Metadata | RFC 8414 | `/.well-known/oauth-authorization-server` |
| `client_secret_post` token auth | RFC 6749 | Credentials in POST body (Figma uses this despite declaring `client_secret_basic` in DCR) |
