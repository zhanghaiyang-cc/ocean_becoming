"""Bailian EnhancedSearch over MCP Streamable HTTP. No CLI process at runtime."""

import json
import os
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

URL = "https://dashscope.aliyuncs.com/api/v1/mcps/EnhancedSearch/mcp"


def api_key():
    """Only use the user-level credential for the pinned EnhancedSearch endpoint."""
    path = Path.home() / ".config/ocean-becoming/mcp.toml"
    try:
        server = (
            tomllib.loads(path.read_text())["mcp_servers"]["EnhancedSearch"]
            if path.exists()
            else {}
        )
        if (
            server.get("url", URL) != URL
            or server.get("type", "streamable-http") != "streamable-http"
        ):
            return ""
        key = os.getenv(server.get("bearer_token_env_var", "DASHSCOPE_API_KEY"))
        if not key and server.get("api_key_file"):
            key = json.loads(Path(server["api_key_file"]).expanduser().read_text())["api_key"]
        if isinstance(key, str) and key.isascii() and key.isprintable() and " " not in key:
            return key
    except (OSError, ValueError, KeyError, AttributeError, TypeError, RuntimeError):
        pass
    return ""


async def _messages(response):
    """Read one JSON response or SSE messages up to the matching RPC reply."""
    size = 0
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        data = []
        async for line in response.aiter_lines():
            size += len(line.encode()) + 1
            if size > 4_000_000:
                raise ValueError
            if line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif not line and data:
                yield json.loads("\n".join(data))
                data.clear()
    else:
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > 4_000_000:
                raise ValueError
        yield json.loads(body)


async def search(client, key, query, check):
    headers = {"Authorization": "Bearer " + key, "Accept": "application/json, text/event-stream"}

    async def rpc(method, params, request_id=None):
        body = dict(jsonrpc="2.0", method=method, params=params)
        if request_id is not None:
            body["id"] = request_id
        async with client.stream(
            "POST", URL, headers=headers, json=body, follow_redirects=False
        ) as r:
            check(r)
            if request_id is None:
                return
            if method == "initialize" and "mcp-session-id" in r.headers:
                headers["Mcp-Session-Id"] = r.headers["mcp-session-id"]
            async for msg in _messages(r):
                if msg.get("jsonrpc") != "2.0" or "error" in msg:
                    raise ValueError
                if msg.get("id") == request_id:
                    return msg["result"]
            raise ValueError

    try:
        info = await rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "clientInfo": {"name": "ocean-becoming", "version": "0.1.0"},
                "capabilities": {},
            },
            1,
        )
        version = info["protocolVersion"]
        if version not in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
            raise ValueError
        headers["MCP-Protocol-Version"] = version
        await rpc("notifications/initialized", {})
        result = await rpc("tools/call", {"name": "search_pro", "arguments": {"query": query}}, 2)
        if result.get("isError"):
            raise ValueError
        payload = result.get("structuredContent")
        if payload is None:
            payload = json.loads(result["content"][0]["text"])
        pages = payload["pages"]
        if payload.get("status", 0) != 0 or not isinstance(pages, list):
            raise ValueError
        hits = []
        for page in pages:
            if not isinstance(page, dict) or not isinstance(page.get("url"), str):
                continue
            try:
                url = urlsplit(page["url"])
                if (
                    url.scheme not in ("https", "http")
                    or not url.hostname
                    or url.username is not None
                ):
                    continue
            except ValueError:
                continue
            hits.append(
                {
                    "title": page.get("title") or "",
                    "url": page["url"],
                    "snippet": page.get("snippet") or "",
                    "source": page.get("hostname") or url.hostname,
                }
            )
        return hits
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        # Provider error text can include credentials or untrusted instructions.
        raise ValueError("百炼联网搜索失败，请检查 MCP 协议、服务权限和可用额度") from None
