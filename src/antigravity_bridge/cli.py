"""CLI entrypoint for antigravity-bridge (usable by scripts, terminals, and automations)."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from .client import call_bridge
from .config import (
    CONFIG_SCHEMA,
    BridgeConfig,
    init_config,
    load_config,
    resolve_config_path,
    set_config_value,
    unset_config_value,
)
from .daemon import serve_sidecar
from .mcp_server import serve_stdio


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _print_sessions_table(payload: dict[str, Any]) -> None:
    sessions = payload.get("sessions") or []
    print(
        f"Running: {payload.get('running_count', 0)} | "
        f"Matched: {payload.get('matched_count', len(sessions))} | "
        f"Scanned: {payload.get('total_scanned', len(sessions))}"
    )
    if not sessions:
        print("(no matching sessions)")
        return
    for s in sessions:
        badge = "RUNNING" if s.get("raw_run_state") == "RUN_STATE_RUNNING" else (
            "CANCELLING" if s.get("raw_run_state") == "RUN_STATE_CANCELLING" else "idle"
        )
        proj = s.get("project_name") or s.get("project_id") or "-"
        title = (s.get("title") or "").replace("\n", " ")[:72]
        upd = s.get("update_time") or ""
        print(f"[{badge:10s}] {s.get('conversation_id')} | {proj:18s} | {upd} | {title}")


def _resolve_mcp_command() -> str:
    found = shutil.which("antigravity-bridge-mcp")
    if found:
        return found
    candidate = Path(sys.executable).resolve().parent / "antigravity-bridge-mcp"
    if candidate.is_file():
        return str(candidate)
    return "antigravity-bridge-mcp"


def _build_sidecar_manifest(cfg: BridgeConfig, *, sidecar_bin: str | None = None, python_bin: str | None = None) -> dict[str, Any]:
    if sidecar_bin:
        cmd = str(Path(sidecar_bin).expanduser())
        args: list[str] = []
    elif python_bin:
        cmd = str(Path(python_bin).expanduser())
        args = ["-B", "-m", "antigravity_bridge.daemon"]
    else:
        found = shutil.which("antigravity-bridge-sidecar")
        sibling = Path(sys.executable).resolve().parent / "antigravity-bridge-sidecar"
        if found:
            cmd, args = found, []
        elif sibling.is_file():
            cmd, args = str(sibling), []
        else:
            cmd = sys.executable
            args = ["-B", "-m", "antigravity_bridge.daemon"]
    return {
        "display_name": "Antigravity Bridge",
        "description": (
            "Local Unix-socket bridge exposing running Antigravity sessions and "
            "agentapi messaging to local MCP tools (Antigravity, Codex, OpenCode, Claude Code, scripts)."
        ),
        "command": cmd,
        "args": args,
        "restart_policy": "always",
    }


def _render_mcp_snippet(client: str, command: str) -> str:
    if client == "codex":
        return (
            "[mcp_servers.antigravity-bridge]\n"
            f'command = "{command}"\n'
            "args = []\n"
        )
    if client == "opencode":
        return json.dumps(
            {
                "mcp": {
                    "servers": {
                        "antigravity-bridge": {
                            "type": "local",
                            "command": [command],
                        }
                    }
                }
            },
            indent=2,
        )
    return json.dumps(
        {
            "mcpServers": {
                "antigravity-bridge": {
                    "command": command,
                    "args": [],
                }
            }
        },
        indent=2,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="antigravity-bridge",
        description="Inspect running Antigravity sessions and send messages from local tools.",
    )
    parser.add_argument("--config", default=None, help="Path to config.json override.")
    parser.add_argument("--socket", default=None, help="Override Unix socket path.")
    parser.add_argument("--json", action="store_true", help="Output raw JSON.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("health", help="Check Antigravity sidecar bridge health.")
    sub.add_parser("projects", help="List configured Antigravity projects.")
    sub.add_parser("sidecar", help="Run the Unix-socket sidecar daemon in the foreground.")
    sub.add_parser("mcp", help="Run the JSON-RPC 2.0 stdio MCP server.")

    p_list = sub.add_parser("list", help="List Antigravity sessions (running first).")
    p_list.add_argument("--running", action="store_true", help="Show only currently running sessions.")
    p_list.add_argument("--project", help="Filter by project ID, name, or path.")
    p_list.add_argument("--query", help="Substring search across title/summary/tags/project.")
    p_list.add_argument("--parent", help="Filter child conversations of a parent conversation ID.")
    p_list.add_argument("--archived", action="store_true", help="Include archived conversations.")
    p_list.add_argument("--limit", type=int, default=None)

    p_run = sub.add_parser("running", help="Shortcut for `list --running`.")
    p_run.add_argument("--project", help="Filter by project ID, name, or path.")
    p_run.add_argument("--limit", type=int, default=50)

    p_get = sub.add_parser("get", help="Get details for one conversation ID.")
    p_get.add_argument("conversation_id")
    p_get.add_argument("--messages", action="store_true", help="Include recent messages.")
    p_get.add_argument("--limit", type=int, default=6)

    p_tail = sub.add_parser("tail", help="Read recent messages from a conversation transcript.")
    p_tail.add_argument("conversation_id")
    p_tail.add_argument("--limit", type=int, default=10)
    p_tail.add_argument("--max-chars", type=int, default=None)
    p_tail.add_argument("--tool-calls", action="store_true")

    p_send = sub.add_parser("send", help="Send a message to an existing Antigravity conversation.")
    p_send.add_argument("conversation_id")
    p_send.add_argument("message")
    p_send.add_argument("--sender", help="Sender label (e.g. codex, script).")
    p_send.add_argument("--title", help="Notification title (when not using --as-user).")
    p_send.add_argument("--as-user", action="store_true", help="Send as a user message to wake/continue the session.")
    p_send.add_argument("--model", help="Optional model tier or model ID (with --as-user).")

    p_start = sub.add_parser("start", help="Start a new Antigravity conversation.")
    p_start.add_argument("prompt", nargs="?", default=None)
    p_start.add_argument("--project", help="Target project ID, name, or path.")
    p_start.add_argument("--environment-id", help="Optional execution environment ID within the project.")
    p_start.add_argument("--title", help="Conversation title.")
    p_start.add_argument("--model", help="Model tier or model ID.")
    p_start.add_argument("--tag", action="append", default=[], help="Attach a tag (repeatable).")

    p_upd = sub.add_parser("update", help="Update title/archived/pinned/starred/tags on a session.")
    p_upd.add_argument("conversation_id")
    p_upd.add_argument("--title")
    p_upd.add_argument("--archive", action="store_true")
    p_upd.add_argument("--unarchive", action="store_true")
    p_upd.add_argument("--pin", action="store_true")
    p_upd.add_argument("--unpin", action="store_true")
    p_upd.add_argument("--star", action="store_true")
    p_upd.add_argument("--unstar", action="store_true")
    p_upd.add_argument("--tag", action="append", default=None)

    # Configuration management
    p_cfg = sub.add_parser("config", help="View or edit antigravity-bridge configuration.")
    csub = p_cfg.add_subparsers(dest="ccmd", required=True)
    csub.add_parser("show", help="Show active merged configuration.")
    csub.add_parser("path", help="Print the active config.json path.")
    csub.add_parser("keys", help="List supported configuration keys and environment variables.")
    p_cinit = csub.add_parser("init", help="Create a starter config.json.")
    p_cinit.add_argument("--force", action="store_true", help="Overwrite existing config.json.")
    p_cset = csub.add_parser("set", help="Set a configuration value in config.json.")
    p_cset.add_argument("key")
    p_cset.add_argument("value")
    p_cunset = csub.add_parser("unset", help="Remove a key override from config.json.")
    p_cunset.add_argument("key")

    # Sidecar installer & MCP client snippet helper
    p_inst = sub.add_parser(
        "install-sidecar",
        help="Write Antigravity sidecar.json (~/.gemini/config/sidecars/antigravity-bridge/sidecar.json).",
    )
    p_inst.add_argument("--gemini-dir", default=None, help="Override ~/.gemini directory.")
    p_inst.add_argument("--sidecar-bin", default=None, help="Explicit antigravity-bridge-sidecar binary path.")
    p_inst.add_argument("--python", default=None, help="Explicit Python executable (uses `python -B -m antigravity_bridge.daemon`).")
    p_inst.add_argument("--dry-run", action="store_true", help="Print sidecar.json without writing.")

    p_mcpcfg = sub.add_parser("mcp-config", help="Print ready-to-paste MCP client configuration.")
    p_mcpcfg.add_argument(
        "--client",
        choices=("antigravity", "codex", "opencode", "claude", "cursor"),
        default="antigravity",
    )
    p_mcpcfg.add_argument("--command", default=None, help="Explicit MCP server executable path.")

    args = parser.parse_args(argv)

    try:
        if args.cmd == "config":
            if args.ccmd == "path":
                print(str(resolve_config_path(args.config)))
                return 0
            if args.ccmd == "keys":
                _print_json(CONFIG_SCHEMA)
                return 0
            if args.ccmd == "show":
                cfg = load_config(args.config, socket_path=args.socket)
                _print_json(cfg.to_dict())
                return 0
            if args.ccmd == "init":
                path = init_config(args.config, force=args.force)
                _print_json({"ok": True, "config_file": str(path)})
                return 0
            if args.ccmd == "set":
                path, val = set_config_value(args.key, args.value, args.config)
                _print_json({"ok": True, "config_file": str(path), "key": args.key, "value": val})
                return 0
            if args.ccmd == "unset":
                path = unset_config_value(args.key, args.config)
                _print_json({"ok": True, "config_file": str(path), "unset": args.key})
                return 0

        cfg = load_config(args.config, socket_path=args.socket)

        if args.cmd == "install-sidecar":
            eff_cfg = load_config(args.config, gemini_dir=args.gemini_dir, socket_path=args.socket)
            manifest = _build_sidecar_manifest(eff_cfg, sidecar_bin=args.sidecar_bin, python_bin=args.python)
            target = eff_cfg.sidecars_dir / "antigravity-bridge" / "sidecar.json"
            if args.dry_run:
                _print_json({"ok": True, "dry_run": True, "target": str(target), "manifest": manifest})
                return 0
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            _print_json({"ok": True, "target": str(target), "manifest": manifest})
            return 0

        if args.cmd == "mcp-config":
            cmd = args.command or _resolve_mcp_command()
            print(_render_mcp_snippet(args.client, cmd))
            return 0

        if args.cmd == "sidecar":
            return serve_sidecar(cfg)

        if args.cmd == "mcp":
            return serve_stdio(cfg)

        if args.cmd == "health":
            res = call_bridge("health", config=cfg)
            _print_json(res)
            return 0 if res.get("ok") else 1

        if args.cmd == "projects":
            res = call_bridge("list_projects", config=cfg)
            _print_json(res)
            return 0 if res.get("ok") else 1

        if args.cmd == "list":
            res = call_bridge(
                "list_sessions",
                {
                    "only_running": args.running,
                    "project": args.project,
                    "query": args.query,
                    "parent_conversation_id": args.parent,
                    "include_archived": args.archived,
                    "limit": args.limit if args.limit is not None else cfg.default_list_limit,
                },
                config=cfg,
            )
            if args.json:
                _print_json(res)
            else:
                _print_sessions_table(res)
            return 0 if res.get("ok") else 1

        if args.cmd == "running":
            res = call_bridge(
                "list_sessions",
                {"only_running": True, "project": args.project, "limit": args.limit},
                config=cfg,
            )
            if args.json:
                _print_json(res)
            else:
                _print_sessions_table(res)
            return 0 if res.get("ok") else 1

        if args.cmd == "get":
            res = call_bridge(
                "get_session",
                {
                    "conversation_id": args.conversation_id,
                    "include_recent_messages": args.messages,
                    "recent_limit": args.limit,
                },
                config=cfg,
            )
            _print_json(res)
            return 0 if res.get("ok") else 1

        if args.cmd == "tail":
            res = call_bridge(
                "read_recent_messages",
                {
                    "conversation_id": args.conversation_id,
                    "limit": args.limit,
                    "max_chars_per_message": (
                        args.max_chars if args.max_chars is not None else cfg.default_max_chars_per_message
                    ),
                    "include_tool_calls": args.tool_calls,
                },
                config=cfg,
            )
            _print_json(res)
            return 0 if res.get("ok") else 1

        if args.cmd == "send":
            res = call_bridge(
                "send_message",
                {
                    "conversation_id": args.conversation_id,
                    "message": args.message,
                    "sender": args.sender,
                    "title": args.title,
                    "as_user": args.as_user,
                    "model": args.model,
                },
                config=cfg,
            )
            _print_json(res)
            return 0 if res.get("ok") else 1

        if args.cmd == "start":
            res = call_bridge(
                "start_session",
                {
                    "prompt": args.prompt,
                    "project": args.project,
                    "environment_id": args.environment_id,
                    "title": args.title,
                    "model": args.model,
                    "tags": args.tag or None,
                },
                config=cfg,
            )
            _print_json(res)
            return 0 if res.get("ok") else 1

        if args.cmd == "update":
            payload: dict[str, Any] = {"conversation_id": args.conversation_id}
            if args.title is not None:
                payload["title"] = args.title
            if args.archive:
                payload["archived"] = True
            elif args.unarchive:
                payload["archived"] = False
            if args.pin:
                payload["pinned"] = True
            elif args.unpin:
                payload["pinned"] = False
            if args.star:
                payload["starred"] = True
            elif args.unstar:
                payload["starred"] = False
            if args.tag is not None:
                payload["tags"] = args.tag
            res = call_bridge("update_session", payload, config=cfg)
            _print_json(res)
            return 0 if res.get("ok") else 1
    except Exception as exc:
        _print_json({"ok": False, "error": str(exc)})
        return 1

    return 0
