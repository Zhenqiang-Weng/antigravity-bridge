"""Pure-stdlib JSON-RPC 2.0 Stdio MCP Server for Antigravity Bridge.

Mountable globally in Antigravity (`~/.gemini/config/mcp_config.json`),
Codex (`~/.codex/config.toml`), OpenCode (`~/.config/opencode/opencode.json`),
Claude Code, Cursor, or any other local MCP client.

Supports both newline-delimited JSON-RPC (MCP stdio standard) and
Content-Length header framing.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import __version__
from .client import call_bridge
from .config import BridgeConfig, load_config

SERVER_INFO = {
    "name": "antigravity-bridge",
    "version": __version__,
}

SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)

TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "antigravity_health",
        "description": (
            "Check whether the local Antigravity desktop app and antigravity-bridge sidecar are running, "
            "how many Antigravity sessions are currently active/running, and whether ConversationService "
            "and agentapi messaging are ready."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "antigravity_list_sessions",
        "description": (
            "List local Antigravity conversations (sessions) with live run_state ('running', 'idle', 'cancelling'), "
            "is_running flag, title, summary, project name, workspace paths, and last update time. "
            "Set only_running=true to see only currently active/running Antigravity sessions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "only_running": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, return only sessions currently in 'running' or 'cancelling' state.",
                },
                "project": {
                    "type": "string",
                    "description": "Optional filter by project ID, project name, or workspace path substring (e.g. 'my-project').",
                },
                "query": {
                    "type": "string",
                    "description": "Optional case-insensitive substring filter across title, summary, tags, project, path, or conversation ID.",
                },
                "include_archived": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include archived conversations.",
                },
                "parent_conversation_id": {
                    "type": "string",
                    "description": "Optional parent conversation ID to inspect child/subagent sessions.",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of tags that returned conversations must all have.",
                },
                "limit": {
                    "type": "integer",
                    "default": 25,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Maximum number of sessions to return (default 25, max 100).",
                },
                "sort_running_first": {
                    "type": "boolean",
                    "default": True,
                    "description": "Sort currently running sessions first, then by most recent update time.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "antigravity_get_session",
        "description": (
            "Get detailed live status, workspace/git repository metadata, and optional recent messages "
            "for a single Antigravity conversation ID."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "conversation_id": {
                    "type": "string",
                    "description": "Antigravity conversation ID (UUID).",
                },
                "include_recent_messages": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, also return the latest user/assistant messages from the transcript.",
                },
                "recent_limit": {
                    "type": "integer",
                    "default": 6,
                    "minimum": 1,
                    "maximum": 30,
                    "description": "Number of recent messages to include when include_recent_messages=true.",
                },
            },
            "required": ["conversation_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "antigravity_read_recent_messages",
        "description": (
            "Read the latest user prompts and assistant replies from an Antigravity conversation's local transcript. "
            "Useful for checking what a running session is working on or reading its reply after sending a message."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "conversation_id": {
                    "type": "string",
                    "description": "Antigravity conversation ID (UUID).",
                },
                "limit": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 50,
                    "description": "Maximum number of recent user/assistant messages to return.",
                },
                "max_chars_per_message": {
                    "type": "integer",
                    "default": 2000,
                    "minimum": 100,
                    "maximum": 20000,
                    "description": "Maximum characters retained per message.",
                },
                "include_tool_calls": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include tool call names executed by the assistant.",
                },
                "include_thinking": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include truncated assistant thinking summaries.",
                },
            },
            "required": ["conversation_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "antigravity_send_message",
        "description": (
            "Send a message from a local tool/agent into an existing Antigravity conversation. "
            "Use as_user=true to send as a user turn (waking/continuing an idle conversation or queueing a user turn); "
            "use as_user=false (default) to deliver an agent notification message with a title."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "conversation_id": {
                    "type": "string",
                    "description": "Target Antigravity conversation ID (use antigravity_list_sessions to discover).",
                },
                "message": {
                    "type": "string",
                    "description": "Message text to send to the Antigravity conversation.",
                },
                "sender": {
                    "type": "string",
                    "description": "Optional sender identifier (e.g. 'codex', 'opencode', 'local-script') for clear attribution.",
                },
                "title": {
                    "type": "string",
                    "description": "Optional custom notification title (used when as_user=false).",
                },
                "as_user": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, sends via `agentapi send-message --as-user` to continue the conversation as a user message.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional model tier ('flash_lite', 'flash', 'pro') or model ID (only applies when as_user=true).",
                },
            },
            "required": ["conversation_id", "message"],
            "additionalProperties": False,
        },
    },
    {
        "name": "antigravity_start_session",
        "description": (
            "Create a new Antigravity conversation (optionally inside a specific project/workspace) "
            "and immediately submit an initial prompt."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Initial message/prompt to send immediately. Omit to create an empty idle conversation.",
                },
                "project": {
                    "type": "string",
                    "description": "Optional target project ID, project name (e.g. 'my-project'), or workspace path.",
                },
                "environment_id": {
                    "type": "string",
                    "description": "Optional execution environment ID within the project (requires project).",
                },
                "title": {
                    "type": "string",
                    "description": "Optional user-visible title for the new conversation.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional model tier ('flash_lite', 'flash', 'pro') or model ID.",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional client tags attached to the new conversation.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "antigravity_update_session",
        "description": (
            "Update user annotations on an existing Antigravity conversation (title, archived, pinned, starred, tags). "
            "Non-destructive; use archived=true to hide a finished conversation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "conversation_id": {"type": "string", "description": "Target Antigravity conversation ID."},
                "title": {"type": "string", "description": "New custom conversation title."},
                "archived": {"type": "boolean", "description": "Set true to archive or false to unarchive."},
                "pinned": {"type": "boolean", "description": "Set true to pin or false to unpin."},
                "starred": {"type": "boolean", "description": "Set true to star or false to unstar."},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "User tags replacing annotations.tags when non-empty.",
                },
            },
            "required": ["conversation_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "antigravity_list_projects",
        "description": (
            "List configured local Antigravity projects with their project_id, name, workspace_paths, and environments."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]

TOOL_ACTION_MAP = {
    "antigravity_health": "health",
    "antigravity_list_sessions": "list_sessions",
    "antigravity_get_session": "get_session",
    "antigravity_read_recent_messages": "read_recent_messages",
    "antigravity_send_message": "send_message",
    "antigravity_start_session": "start_session",
    "antigravity_update_session": "update_session",
    "antigravity_list_projects": "list_projects",
}


def handle_rpc_message(
    msg: dict[str, Any],
    *,
    config: BridgeConfig | None = None,
) -> dict[str, Any] | None:
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if method == "initialize":
        client_ver = str(params.get("protocolVersion") or "")
        proto_ver = client_ver if client_ver in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[1]
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": proto_ver,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": TOOL_DEFS},
        }

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        action = TOOL_ACTION_MAP.get(name)
        if not action:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"ok": False, "error": f"Unknown tool: {name}"}, ensure_ascii=False)}],
                    "isError": True,
                },
            }
        try:
            payload = call_bridge(action, args if isinstance(args, dict) else {}, config=config)
            is_err = not bool(payload.get("ok", True)) and action != "health"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
                    "isError": is_err,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                },
            }

    if req_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(config: BridgeConfig | None = None) -> int:
    cfg = config or load_config()
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        line = stdin.readline()
        if not line:
            break
        text = line.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        use_content_length = False
        if text.lower().startswith("content-length:"):
            use_content_length = True
            length = int(text.split(":", 1)[1].strip())
            while True:
                hdr = stdin.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stdin.read(length)
            if not body:
                break
            raw_msg = body.decode("utf-8", errors="replace")
        else:
            raw_msg = text
        try:
            msg = json.loads(raw_msg)
        except json.JSONDecodeError:
            continue
        resp = handle_rpc_message(msg, config=cfg)
        if resp is None:
            continue
        encoded = json.dumps(resp, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if use_content_length:
            stdout.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
        else:
            stdout.write(encoded + b"\n")
        stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="antigravity-bridge-mcp",
        description="Run the Antigravity Bridge stdio MCP server.",
    )
    parser.add_argument("--config", default=None, help="Path to config.json override.")
    parser.add_argument("--socket", default=None, help="Override Unix socket path.")
    args = parser.parse_args(argv)
    cfg = load_config(args.config, socket_path=args.socket)
    return serve_stdio(cfg)


if __name__ == "__main__":
    raise SystemExit(main())
