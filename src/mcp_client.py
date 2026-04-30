import json
from typing import Any

import requests


MCP_PROTOCOL_VERSION = "2025-03-26"


class MCPClientError(RuntimeError):
    pass


def parse_mcp_response(response: requests.Response) -> dict[str, Any]:
    content_type = response.headers.get("content-type", "")

    if "application/json" in content_type:
        return response.json()

    data_lines = [
        line.removeprefix("data:").strip()
        for line in response.text.splitlines()
        if line.startswith("data:")
    ]
    if not data_lines:
        raise MCPClientError(f"No JSON-RPC payload in MCP response: {response.text[:300]}")

    return json.loads("\n".join(data_lines))


class StreamableHTTPMCPClient:
    def __init__(self, server_url: str, timeout_seconds: int = 30):
        self.server_url = server_url
        self.timeout_seconds = timeout_seconds
        self.session_id: str | None = None
        self.next_id = 1

    @property
    def headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self.session_id:
            headers["mcp-session-id"] = self.session_id
        return headers

    def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": self.next_id,
            "method": method,
            "params": params or {},
        }
        self.next_id += 1

        response = requests.post(
            self.server_url,
            headers=self.headers,
            json=payload,
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        response.encoding = "utf-8"

        session_id = response.headers.get("mcp-session-id")
        if session_id:
            self.session_id = session_id

        message = parse_mcp_response(response)
        if "error" in message:
            error = message["error"]
            raise MCPClientError(error.get("message", str(error)))

        return message["result"]

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        response = requests.post(
            self.server_url,
            headers=self.headers,
            json={"jsonrpc": "2.0", "method": method, "params": params or {}},
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()

        session_id = response.headers.get("mcp-session-id")
        if session_id:
            self.session_id = session_id

    def initialize(self) -> dict[str, Any]:
        result = self.send(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {
                    "name": "meridian-support-bot",
                    "version": "0.1.0",
                },
            },
        )
        self.notify("notifications/initialized")
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        return self.send("tools/list").get("tools", [])

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.send(
            "tools/call",
            {"name": name, "arguments": arguments or {}},
        )

