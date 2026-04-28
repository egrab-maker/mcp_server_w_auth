import base64
import hashlib
import os
import secrets
import time
import json
import logging
from typing import Optional
from urllib.parse import urlencode

from flask import Flask, request, redirect, jsonify
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)

CLIENT_ID = os.getenv("CLIENT_ID", "test-figma-client")
CLIENT_SECRET = os.getenv("CLIENT_SECRET", "test-figma-secret")

# In-memory store: code -> { "expires_at": float, "redirect_uri": str }
auth_codes: dict[str, dict] = {}
# Track issued access tokens
access_tokens: set[str] = set()
# Refresh tokens: refresh_token -> { "client_id": str, "expires_at": float }
refresh_tokens: dict[str, dict] = {}
# Dynamically registered clients: client_id -> { "client_secret": str, "redirect_uris": list }
registered_clients: dict[str, dict] = {}

CODE_TTL_SECONDS = 300
REFRESH_TOKEN_TTL_SECONDS = 60 * 60 * 24 * 30  # 30 days

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("auth-server")


def _log_request(label: str):
    """Dump full request details for debugging."""
    log.info("=" * 60)
    log.info("%s  %s %s", label, request.method, request.url)
    log.info("--- Headers ---")
    for k, v in request.headers:
        log.info("  %s: %s", k, v)
    if request.args:
        log.info("--- Query Params ---")
        for k, v in request.args.items():
            log.info("  %s=%s", k, v)
    if request.form:
        log.info("--- Form Body ---")
        for k, v in request.form.items():
            if k.lower() in ("client_secret", "code"):
                log.info("  %s=%s...%s", k, v[:4], v[-4:])
            else:
                log.info("  %s=%s", k, v)
    body = request.get_data(as_text=True)
    if body and not request.form:
        log.info("--- Raw Body ---")
        log.info("  %s", body[:2000])
    log.info("=" * 60)


# ---------------------------------------------------------------------------
# OAuth 2.0 Authorization Server Metadata (RFC 8414)
# ---------------------------------------------------------------------------

def _base_url():
    """Derive the public base URL from the incoming request headers."""
    scheme = request.headers.get("X-Forwarded-Proto", request.scheme)
    host = request.headers.get("X-Forwarded-Host", request.host)
    return f"{scheme}://{host}"


@app.route("/.well-known/oauth-authorization-server")
def oauth_metadata():
    _log_request("METADATA")
    base = _base_url()
    return jsonify(
        issuer=base,
        authorization_endpoint=f"{base}/authorize",
        token_endpoint=f"{base}/token",
        registration_endpoint=f"{base}/register",
        response_types_supported=["code"],
        grant_types_supported=["authorization_code", "refresh_token"],
        token_endpoint_auth_methods_supported=["client_secret_post"],
        code_challenge_methods_supported=["S256"],
    )


# ---------------------------------------------------------------------------
# Dynamic Client Registration (RFC 7591)
# ---------------------------------------------------------------------------

@app.route("/register", methods=["POST"])
def register():
    _log_request("REGISTER")
    body = request.get_json(silent=True) or {}

    client_id = secrets.token_urlsafe(16)
    client_secret = secrets.token_urlsafe(32)
    redirect_uris = body.get("redirect_uris", [])

    registered_clients[client_id] = {
        "client_secret": client_secret,
        "redirect_uris": redirect_uris,
        "client_name": body.get("client_name", "unknown"),
    }

    log.info("/register — registered new client_id=%s name=%s",
             client_id, body.get("client_name", "unknown"))
    return jsonify(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uris=redirect_uris,
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="client_secret_post",
    ), 201


def _lookup_client(client_id: str) -> Optional[dict]:
    """Return client dict for either a pre-configured or dynamically registered client."""
    if client_id == CLIENT_ID:
        return {"client_secret": CLIENT_SECRET, "redirect_uris": []}
    return registered_clients.get(client_id)


# ---------------------------------------------------------------------------
# OAuth 2.0 Endpoints
# ---------------------------------------------------------------------------

@app.route("/authorize")
def authorize():
    _log_request("AUTHORIZE")
    client_id = request.args.get("client_id")
    redirect_uri = request.args.get("redirect_uri")
    state = request.args.get("state", "")
    response_type = request.args.get("response_type")
    code_challenge = request.args.get("code_challenge")
    code_challenge_method = request.args.get("code_challenge_method", "S256")

    if _lookup_client(client_id) is None:
        log.warning("/authorize — unknown client_id: %s", client_id)
        return jsonify(error="invalid_client", error_description="Unknown client_id"), 400

    if response_type != "code":
        return jsonify(error="unsupported_response_type"), 400

    if not redirect_uri:
        return jsonify(error="invalid_request", error_description="redirect_uri required"), 400

    if not code_challenge:
        log.warning("/authorize — missing code_challenge (PKCE required)")
        return jsonify(error="invalid_request", error_description="code_challenge required"), 400

    if code_challenge_method != "S256":
        return jsonify(error="invalid_request", error_description="Only S256 code_challenge_method is supported"), 400

    code = secrets.token_urlsafe(32)
    auth_codes[code] = {
        "expires_at": time.time() + CODE_TTL_SECONDS,
        "redirect_uri": redirect_uri,
        "code_challenge": code_challenge,
    }

    params = {"code": code, "state": state}
    location = f"{redirect_uri}?{urlencode(params)}"
    log.info("/authorize — issued code (PKCE), redirecting to Figma callback")
    return redirect(location)


def _verify_pkce(code_verifier: str, code_challenge: str) -> bool:
    """Verify code_verifier against a stored S256 code_challenge."""
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return computed == code_challenge


def _issue_tokens(client_id: str):
    """Mint a new access token + refresh token pair and store them."""
    access_token = secrets.token_urlsafe(48)
    refresh_token = secrets.token_urlsafe(48)
    access_tokens.add(access_token)
    refresh_tokens[refresh_token] = {
        "client_id": client_id,
        "expires_at": time.time() + REFRESH_TOKEN_TTL_SECONDS,
    }
    return access_token, refresh_token


@app.route("/token", methods=["POST"])
def token():
    _log_request("TOKEN")
    grant_type = request.form.get("grant_type")
    client_id = request.form.get("client_id")
    client_secret = request.form.get("client_secret")

    client = _lookup_client(client_id)
    if client is None or client["client_secret"] != client_secret:
        log.warning("/token — bad credentials for client_id=%s", client_id)
        return jsonify(error="invalid_client"), 401

    if grant_type == "authorization_code":
        code = request.form.get("code")
        code_verifier = request.form.get("code_verifier")
        stored = auth_codes.pop(code, None)
        if stored is None:
            log.warning("/token — unknown or already-used code")
            return jsonify(error="invalid_grant", error_description="Unknown or reused code"), 400

        if time.time() > stored["expires_at"]:
            log.warning("/token — expired code")
            return jsonify(error="invalid_grant", error_description="Code expired"), 400

        if not code_verifier:
            log.warning("/token — missing code_verifier (PKCE required)")
            return jsonify(error="invalid_grant", error_description="code_verifier required"), 400

        if not _verify_pkce(code_verifier, stored["code_challenge"]):
            log.warning("/token — PKCE verification failed")
            return jsonify(error="invalid_grant", error_description="code_verifier does not match code_challenge"), 400

        log.info("/token — PKCE verified OK")
        access_token, refresh_token = _issue_tokens(client_id)
        log.info("/token — issued access token + refresh token (authorization_code)")
        return jsonify(
            access_token=access_token,
            token_type="Bearer",
            expires_in=3600,
            refresh_token=refresh_token,
        )

    if grant_type == "refresh_token":
        incoming_rt = request.form.get("refresh_token")
        stored_rt = refresh_tokens.pop(incoming_rt, None)
        if stored_rt is None:
            log.warning("/token — unknown or already-used refresh_token")
            return jsonify(error="invalid_grant", error_description="Unknown or reused refresh_token"), 400

        if time.time() > stored_rt["expires_at"]:
            log.warning("/token — expired refresh_token")
            return jsonify(error="invalid_grant", error_description="Refresh token expired"), 400

        if stored_rt["client_id"] != client_id:
            log.warning("/token — refresh_token belongs to different client")
            return jsonify(error="invalid_grant"), 400

        access_token, refresh_token = _issue_tokens(client_id)
        log.info("/token — issued new access token + refresh token (refresh_token grant)")
        return jsonify(
            access_token=access_token,
            token_type="Bearer",
            expires_in=3600,
            refresh_token=refresh_token,
        )

    log.warning("/token — unsupported grant_type: %s", grant_type)
    return jsonify(error="unsupported_grant_type"), 400


# ---------------------------------------------------------------------------
# MCP Stub (Streamable HTTP transport — JSON-RPC over POST)
# ---------------------------------------------------------------------------

MCP_SERVER_INFO = {
    "name": "figma-oauth-test",
    "version": "0.1.0",
}

MCP_CAPABILITIES = {
    "tools": {}
}

PING_TOOL = {
    "name": "ping",
    "description": "Returns pong. A minimal test tool.",
    "inputSchema": {
        "type": "object",
        "properties": {},
    },
}


def _jsonrpc_ok(id, result):
    return {"jsonrpc": "2.0", "id": id, "result": result}


def _jsonrpc_error(id, code, message):
    return {"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": message}}


def _handle_rpc(msg):
    method = msg.get("method")
    rpc_id = msg.get("id")

    if method == "initialize":
        return _jsonrpc_ok(rpc_id, {
            "protocolVersion": "2025-03-26",
            "serverInfo": MCP_SERVER_INFO,
            "capabilities": MCP_CAPABILITIES,
        })

    if method == "notifications/initialized":
        return None  # notification, no response

    if method == "tools/list":
        return _jsonrpc_ok(rpc_id, {"tools": [PING_TOOL]})

    if method == "tools/call":
        tool_name = msg.get("params", {}).get("name")
        if tool_name == "ping":
            return _jsonrpc_ok(rpc_id, {
                "content": [{"type": "text", "text": "pong"}],
            })
        return _jsonrpc_error(rpc_id, -32602, f"Unknown tool: {tool_name}")

    return _jsonrpc_error(rpc_id, -32601, f"Method not found: {method}")


@app.route("/mcp", methods=["POST"])
def mcp():
    _log_request("MCP")
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer ") or auth_header[7:] not in access_tokens:
        log.warning("/mcp — missing or invalid bearer token")
        return jsonify(error="unauthorized"), 401

    body = request.get_json(silent=True)
    if body is None:
        return jsonify(error="invalid JSON"), 400

    if isinstance(body, list):
        responses = []
        for msg in body:
            resp = _handle_rpc(msg)
            if resp is not None:
                responses.append(resp)
        log.info("/mcp — handled batch of %d messages", len(body))
        return app.response_class(
            response=json.dumps(responses),
            status=200,
            mimetype="application/json",
        )

    resp = _handle_rpc(body)
    method = body.get("method", "?")
    log.info("/mcp — %s", method)
    if resp is None:
        return "", 204
    return app.response_class(
        response=json.dumps(resp),
        status=200,
        mimetype="application/json",
    )


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5001"))
    log.info("Starting server on port %d", port)
    log.info("CLIENT_ID=%s", CLIENT_ID)
    app.run(host="0.0.0.0", port=port, debug=True)
