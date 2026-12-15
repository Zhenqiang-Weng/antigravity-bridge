"""CLI entrypoint for antigravity-bridge (usable by scripts, terminals, and automations)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__
from .agy_client import AntigravityLocalClient
from .client import call_bridge
from .client_config import (
    SUPPORTED_CLIENTS,
    install_mcp_client,
    render_snippet,
    resolve_executable,
    uninstall_mcp_client,
)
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


def _build_mcp_args(config_arg: str | None, socket_arg: str | None) -> list[str]:
    extra: list[str] = []
    if config_arg:
        extra.extend(["--config", str(Path(config_arg).expanduser().resolve())])
    if socket_arg:
        extra.extend(["--socket", str(Path(socket_arg).expanduser().resolve())])
    return extra


def _build_sidecar_manifest(
    cfg: BridgeConfig,
    *,
    config_arg: str | None = None,
    socket_arg: str | None = None,
    sidecar_bin: str | None = None,
    python_bin: str | None = None,
) -> dict[str, Any]:
    extra_args = _build_mcp_args(config_arg, socket_arg)
    if sidecar_bin:
        cmd = resolve_executable("antigravity-bridge-sidecar", explicit=sidecar_bin, require_exists=True)
        args = extra_args
    elif python_bin:
        cmd = resolve_executable("python3", explicit=python_bin, require_exists=True)
        args = ["-B", "-m", "antigravity_bridge.daemon", *extra_args]
    else:
        try:
            cmd = resolve_executable("antigravity-bridge-sidecar", require_exists=True)
            args = extra_args
        except FileNotFoundError:
            cmd = str(Path(sys.executable).absolute())
            args = ["-B", "-m", "antigravity_bridge.daemon", *extra_args]
    return {
        "display_name": "Antigravity Bridge",
        "description": (
            "Local Unix-socket bridge exposing running Antigravity sessions and "
            "agentapi messaging to local MCP tools (Antigravity, Codex, OpenCode, Claude Code, Cursor, scripts)."
        ),
        "command": cmd,
        "args": args,
        "restart_policy": "always",
    }


def _backup_file(path: Path) -> Path:
    ts = time.strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak.{ts}.{os.getpid()}")
    backup.write_bytes(path.read_bytes())
    try:
        os.chmod(backup, 0o600)
    except OSError:
        pass
    return backup


def _run_doctor(cfg: BridgeConfig, *, offline: bool = False) -> dict[str, Any]:
    sidecar_manifest = cfg.sidecars_dir / "antigravity-bridge" / "sidecar.json"
    sidecar_installed = sidecar_manifest.is_file()
    sidecar_cmd_ok = False
    sidecar_cmd: str | None = None
    sidecar_error: str | None = None
    if sidecar_installed:
        try:
            mdata = json.loads(sidecar_manifest.read_text(encoding="utf-8"))
            sidecar_cmd = str(mdata.get("command") or "")
            if sidecar_cmd:
                p = Path(sidecar_cmd).expanduser()
                sidecar_cmd_ok = (p.is_file() and os.access(p, os.X_OK)) or bool(
                    resolve_executable(sidecar_cmd, explicit=sidecar_cmd, require_exists=False)
                )
        except Exception as exc:
            sidecar_error = str(exc)

    sock_bytes = len(str(cfg.socket_path).encode("utf-8"))
    sock_path_ok = sock_bytes <= (103 if sys.platform == "darwin" else 107)

    agy_probe = AntigravityLocalClient(cfg)
    mcp_cmd = resolve_executable("antigravity-bridge-mcp")

    report: dict[str, Any] = {
        "ok": True,
        "version": __version__,
        "python": sys.version.split()[0],
        "config_file": str(cfg.config_file),
        "config_file_exists": cfg.config_file.is_file(),
        "mcp_command": mcp_cmd,
        "socket_path": str(cfg.socket_path),
        "socket_path_bytes": sock_bytes,
        "socket_path_length_ok": sock_path_ok,
        "sidecar_manifest": str(sidecar_manifest),
        "sidecar_installed": sidecar_installed,
        "sidecar_command": sidecar_cmd,
        "sidecar_command_executable": sidecar_cmd_ok,
        "agentapi_available": bool(agy_probe.agentapi_bin),
        "agentapi_bin": agy_probe.agentapi_bin or None,
        "offline": offline,
        "warnings": [],
    }
    if sidecar_error:
        report["sidecar_manifest_error"] = sidecar_error
    if not sock_path_ok:
        report["ok"] = False
        report["warnings"].append(
            f"Unix socket path is {sock_bytes} bytes (exceeds OS limit). "
            "Configure a shorter `socket_path` via `antigravity-bridge config set socket_path /tmp/agb.sock`."
        )
    if not sidecar_installed:
        report["warnings"].append(
            "Sidecar manifest not installed yet. Run `antigravity-bridge install-sidecar`."
        )
    elif not sidecar_cmd_ok:
        report["ok"] = False
        report["warnings"].append(
            f"Sidecar command in {sidecar_manifest} is missing or not executable ({sidecar_cmd!r}). "
            "Re-run `antigravity-bridge install-sidecar`."
        )

    if not offline:
        health = call_bridge("health", config=cfg)
        report["live_health"] = health
        if not health.get("ok"):
            report["ok"] = False
            report["next_action"] = health.get("next_action") or (
                "Run `antigravity-bridge install-sidecar`, enable 'antigravity-bridge' in Antigravity, "
                "and restart the Antigravity app."
            )
    else:
        if not sidecar_installed:
            report["next_action"] = "Run `antigravity-bridge install-sidecar`."
    return report


def _print_doctor_human(report: dict[str, Any]) -> None:
    status = "OK" if report.get("ok") else "NEEDS ATTENTION"
    print(f"antigravity-bridge doctor ({status}) — v{report['version']}")
    print(f"- Config file: {report['config_file']} (exists={report['config_file_exists']})")
    print(f"- MCP binary:  {report['mcp_command']}")
    print(f"- Socket path: {report['socket_path']} ({report['socket_path_bytes']} bytes, ok={report['socket_path_length_ok']})")
    print(f"- Sidecar:     installed={report['sidecar_installed']}, executable={report['sidecar_command_executable']}")
    print(f"- agentapi:    {report['agentapi_bin'] or 'not found'}")
    if "live_health" in report:
        lh = report["live_health"]
        print(
            f"- Live bridge: status={lh.get('status')}, "
            f"conversation_service={lh.get('conversation_service_reachable')}, "
            f"messaging={lh.get('messaging_ready')}"
        )
    for w in report.get("warnings") or []:
        print(f"! Warning: {w}")
    if report.get("next_action"):
        print(f"-> Next: {report['next_action']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="antigravity-bridge",
        description="Inspect running Antigravity sessions and send messages from local tools.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", default=None, help="Path to config.json override.")
    parser.add_argument("--socket", default=None, help="Override Unix socket path.")
    parser.add_argument("--json", action="store_true", help="Output raw JSON.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("health", help="Check Antigravity sidecar bridge liveness and readiness.")
    sub.add_parser("projects", help="List configured Antigravity projects.")
    sub.add_parser("sidecar", help="Run the Unix-socket sidecar daemon in the foreground.")
    sub.add_parser("mcp", help="Run the JSON-RPC 2.0 stdio MCP server.")
    sub.add_parser("serve", help="Alias for `mcp` (run the JSON-RPC 2.0 stdio MCP server).")

    p_doc = sub.add_parser("doctor", help="Diagnose installation, sidecar manifest, socket, and live bridge readiness.")
    p_doc.add_argument("--json", dest="doc_json", action="store_true", help="Output JSON diagnostics.")
    p_doc.add_argument("--offline", action="store_true", help="Check local setup without contacting the live sidecar.")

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

    # Sidecar installer / uninstaller
    p_inst = sub.add_parser(
        "install-sidecar",
        help="Write Antigravity sidecar.json (~/.gemini/config/sidecars/antigravity-bridge/sidecar.json).",
    )
    p_inst.add_argument("--gemini-dir", default=None, help="Override ~/.gemini directory.")
    p_inst.add_argument("--sidecar-bin", default=None, help="Explicit antigravity-bridge-sidecar binary path.")
    p_inst.add_argument("--python", default=None, help="Explicit Python executable (uses `python -B -m antigravity_bridge.daemon`).")
    p_inst.add_argument("--dry-run", action="store_true", help="Print sidecar.json without writing.")

    p_uninst = sub.add_parser("uninstall-sidecar", help="Remove Antigravity sidecar.json cleanly.")
    p_uninst.add_argument("--gemini-dir", default=None, help="Override ~/.gemini directory.")
    p_uninst.add_argument("--dry-run", action="store_true", help="Preview removal without deleting.")

    # MCP snippet & safe auto-registration
    p_mcpcfg = sub.add_parser("mcp-config", help="Print ready-to-paste MCP client configuration.")
    p_mcpcfg.add_argument("--client", choices=SUPPORTED_CLIENTS, default="antigravity")
    p_mcpcfg.add_argument("--name", default="antigravity-bridge", help="Server registration name.")
    p_mcpcfg.add_argument("--command", default=None, help="Explicit MCP server executable path.")
    p_mcpcfg.add_argument("--schema", choices=("auto", "v1", "v2"), default="v2", help="OpenCode config schema.")

    p_imcp = sub.add_parser("install-mcp", help="Safely register antigravity-bridge into a local MCP client config.")
    p_imcp.add_argument("--client", choices=SUPPORTED_CLIENTS, required=True)
    p_imcp.add_argument("--name", default="antigravity-bridge")
    p_imcp.add_argument("--config-path", default=None, help="Override target client config file path.")
    p_imcp.add_argument("--command", default=None, help="Explicit antigravity-bridge-mcp path.")
    p_imcp.add_argument("--schema", choices=("auto", "v1", "v2"), default="auto", help="OpenCode schema mode.")
    p_imcp.add_argument("--replace", action="store_true", help="Overwrite an existing different entry (with backup).")
    p_imcp.add_argument("--dry-run", action="store_true", help="Preview changes without modifying disk.")

    p_umcp = sub.add_parser("uninstall-mcp", help="Remove antigravity-bridge from a local MCP client config.")
    p_umcp.add_argument("--client", choices=SUPPORTED_CLIENTS, required=True)
    p_umcp.add_argument("--name", default="antigravity-bridge")
    p_umcp.add_argument("--config-path", default=None, help="Override target client config file path.")
    p_umcp.add_argument("--dry-run", action="store_true", help="Preview removal without modifying disk.")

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

        if args.cmd == "doctor":
            report = _run_doctor(cfg, offline=args.offline)
            if args.json or args.doc_json:
                _print_json(report)
            else:
                _print_doctor_human(report)
            return 0 if report.get("ok") else 1

        if args.cmd == "install-sidecar":
            eff_cfg = load_config(args.config, gemini_dir=args.gemini_dir, socket_path=args.socket)
            manifest = _build_sidecar_manifest(
                eff_cfg,
                config_arg=args.config,
                socket_arg=args.socket,
                sidecar_bin=args.sidecar_bin,
                python_bin=args.python,
            )
            target = eff_cfg.sidecars_dir / "antigravity-bridge" / "sidecar.json"
            next_step = (
                "Enable 'antigravity-bridge' in Antigravity Settings -> Sidecars (or ~/.gemini/config/config.json), "
                "restart Antigravity, then run `antigravity-bridge doctor`."
            )
            if args.dry_run:
                _print_json(
                    {"ok": True, "dry_run": True, "target": str(target), "manifest": manifest, "next_step": next_step}
                )
                return 0
            backup_path: str | None = None
            if target.is_file():
                backup_path = str(_backup_file(target))
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, target)
            payload_out: dict[str, Any] = {
                "ok": True,
                "target": str(target),
                "manifest": manifest,
                "next_step": next_step,
            }
            if backup_path:
                payload_out["backup_path"] = backup_path
            _print_json(payload_out)
            return 0

        if args.cmd == "uninstall-sidecar":
            eff_cfg = load_config(args.config, gemini_dir=args.gemini_dir, socket_path=args.socket)
            target = eff_cfg.sidecars_dir / "antigravity-bridge" / "sidecar.json"
            if not target.exists():
                _print_json({"ok": True, "action": "not_found", "target": str(target)})
                return 0
            if args.dry_run:
                _print_json({"ok": True, "dry_run": True, "action": "would_remove", "target": str(target)})
                return 0
            backup_path = str(_backup_file(target))
            target.unlink()
            _print_json({"ok": True, "action": "removed", "target": str(target), "backup_path": backup_path})
            return 0

        if args.cmd == "mcp-config":
            cmd = resolve_executable("antigravity-bridge-mcp", explicit=args.command)
            mcp_args = _build_mcp_args(args.config, args.socket)
            print(
                render_snippet(
                    client=args.client,
                    server_name=args.name,
                    command=cmd,
                    args=mcp_args,
                    opencode_schema="v2" if args.schema == "auto" else args.schema,
                )
            )
            return 0

        if args.cmd == "install-mcp":
            cmd = resolve_executable("antigravity-bridge-mcp", explicit=args.command, require_exists=bool(args.command))
            mcp_args = _build_mcp_args(args.config, args.socket)
            res = install_mcp_client(
                client=args.client,
                server_name=args.name,
                command=cmd,
                args=mcp_args,
                config_path=args.config_path,
                opencode_schema=args.schema,
                replace=args.replace,
                dry_run=args.dry_run,
            )
            _print_json(res.to_dict())
            return 0 if res.ok else 1

        if args.cmd == "uninstall-mcp":
            res = uninstall_mcp_client(
                client=args.client,
                server_name=args.name,
                config_path=args.config_path,
                dry_run=args.dry_run,
            )
            _print_json(res.to_dict())
            return 0 if res.ok else 1

        if args.cmd == "sidecar":
            return serve_sidecar(cfg)

        if args.cmd in ("mcp", "serve"):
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
