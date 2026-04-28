# Figma Make OAuth Test Server

Minimal OAuth 2.0 authorization server + MCP stub for testing Figma Make custom connector authentication flows. Supports both the **OAuth with client credentials** flow and the **OAuth 2.0 (default)** flow described in the [Figma Make custom connectors documentation](https://help.figma.com/hc/en-us/articles/38147204302743-Create-and-use-custom-MCP-connectors-in-Figma-Make).

**Implemented OAuth features:**
- Authorization Code flow (RFC 6749)
- PKCE with S256 (RFC 7636) — challenge validated server-side
- Refresh tokens — issued alongside access tokens, 30-day TTL, rotated on use
- Authorization Server Metadata (RFC 8414)
- Dynamic Client Registration (RFC 7591) — used by the "OAuth 2.0 (default)" flow

## Prerequisites

- Python 3.9+
- [Tailscale](https://tailscale.com/) with [Funnel](https://tailscale.com/kb/1223/funnel) enabled

## Setup

```bash
pip3 install -r requirements.txt
```

Optionally create a `.env` file from the provided template to set pre-configured client credentials used with the **"OAuth with client credentials"** flow:

```bash
cp .env.example .env
```

> **Note:** The **"OAuth 2.0 (default)"** flow uses Dynamic Client Registration — Figma
> registers itself automatically and does not require credentials in `.env`.

## Run

**Terminal 1** — start the server:

```bash
python3 server.py
```

The server listens on `http://localhost:5001`.

**Terminal 2** — expose it publicly via Tailscale Funnel:

```bash
tailscale funnel 5001
```

This gives you a stable public URL like `https://<machine>.<tailnet>.ts.net`.
To run the tunnel in the background, add `--bg`:

```bash
tailscale funnel --bg 5001
```

To stop a backgrounded funnel:

```bash
tailscale funnel --bg off
```

## Configure Figma Make

1. Open a Figma Make file.
2. In the chat box, click **Add context** → **Connectors** → **Manage**.
3. Go to the **Created by you** tab and click **Create**.
4. Enter a name (e.g. "OAuth Test") and set the **MCP server URL** to:
   ```
   https://<machine>.<tailnet>.ts.net/mcp
   ```
5. Expand **Advanced settings** and choose an authentication mode:

### Option A — OAuth 2.0 (default) — *Recommended*

Choose **OAuth 2.0 (default)**. No client credentials are needed — Figma will register
itself automatically via Dynamic Client Registration when you connect.

Click **Create**, then **Connect**. Figma opens a browser window, the server auto-approves
the authorization request and redirects back to Figma's callback.

### Option B — OAuth with client credentials

Choose **OAuth with client credentials** and fill in:

| Field | Value |
|---|---|
| Client ID | `test-figma-client` (or whatever you set in `.env`) |
| Client Secret | `test-figma-secret` (or whatever you set in `.env`) |
| Authorization URL | `https://<machine>.<tailnet>.ts.net/authorize` |
| Token URL | `https://<machine>.<tailnet>.ts.net/token` |

Click **Create**, then **Connect**.

---

Both flows end the same way: Figma exchanges the authorization code for an access token
(and refresh token), then establishes the MCP session. Enable the **ping** tool to verify
MCP communication works.

## Endpoints

| Endpoint | Method | Purpose |
|---|---|---|
| `/.well-known/oauth-authorization-server` | GET | RFC 8414 metadata — advertises all server capabilities |
| `/register` | POST | RFC 7591 Dynamic Client Registration — used by "OAuth 2.0 (default)" flow |
| `/authorize` | GET | OAuth authorization endpoint — validates PKCE challenge, issues code, redirects |
| `/token` | POST | OAuth token endpoint — validates PKCE verifier, issues access + refresh tokens |
| `/mcp` | POST | MCP Streamable HTTP transport — JSON-RPC over POST |

## Verifying the Flow

Watch the server logs in Terminal 1. A successful connection with the default OAuth flow produces:

```
/register — registered new client_id=... name=Figma Make
/authorize — issued code (PKCE), redirecting to Figma callback
/token — PKCE verified OK
/token — issued access token + refresh token (authorization_code)
/mcp — initialize
/mcp — notifications/initialized
/mcp — tools/list
```

## Important Limitations (Demo Server Only)

- **In-memory storage only** — all registered clients, tokens, and auth codes are lost on server restart. If you restart the server, delete and re-add the Figma Make connector to force a fresh Dynamic Client Registration.
- **No login UI** — the `/authorize` endpoint auto-approves all requests. A production server would show a login page here (e.g., redirect to Okta).
- **No PKCE plain method** — only `S256` is supported (matching Figma's implementation).

## Reference Documentation

- `connection_flow.md` — annotated logs from the "OAuth with client credentials" flow
- `connection_flow_oauth_pkce.md` — annotated logs from the full "OAuth 2.0 (default)" flow with DCR, PKCE validation, and refresh tokens
