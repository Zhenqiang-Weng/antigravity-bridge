"""Sidecar Unix-domain-socket JSON-RPC daemon for antigravity-bridge.

Runs inside Antigravity's managed sidecar lifecycle, holds Antigravity's
ConversationService & agentapi context in memory (never writing tokens to disk),
and serves authenticated same-user local clients over a 0600 Unix domain socket.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socketserver
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .agy_client import AntigravityLocalClient
from .config import BridgeConfig, load_config


class _BridgeUnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: str,
        handler_cls: type[socketserver.BaseRequestHandler],
        agy: AntigravityLocalClient,
        config: BridgeConfig,
        started_at: str,
    ) -> None:
        self.agy = agy
        self.config = config
        self.started_at = started_at
        self.started_mono = time.monotonic()
        super().__init__(server_address, handler_cls)


def dispatch_action(
    agy: AntigravityLocalClient,
    action: str,
    params: dict[str, Any],
    *,
    started_at: str,
    uptime_sec: float,
    config: BridgeConfig | None = None,
) -> dict[str, Any]:
    cfg = config or agy.config
    if action == "health":
        info = agy.health()
        info["bridge_version"] = __version__
        info["started_at"] = started_at
        info["uptime_seconds"] = round(uptime_sec, 1)
        info["socket_path"] = str(cfg.socket_path)
        info["config_file"] = str(cfg.config_file)
        return info

    if action == "list_projects":
        projects = agy.list_projects()
        return {"ok": True, "count": len(projects), "projects": projects}

    if action == "list_sessions":
        return agy.list_sessions(
            only_running=bool(params.get("only_running", False)),
            project=params.get("project"),
            query=params.get("query"),
            include_archived=bool(params.get("include_archived", False)),
            parent_conversation_id=params.get("parent_conversation_id"),
            tags=params.get("tags"),
            limit=int(params["limit"]) if params.get("limit") is not None else cfg.default_list_limit,
            sort_running_first=bool(params.get("sort_running_first", True)),
        )

    if action == "get_session":
        return agy.get_session(
            str(params.get("conversation_id", "")),
            include_recent_messages=bool(params.get("include_recent_messages", False)),
            recent_limit=int(params.get("recent_limit", 6)),
        )

    if action == "read_recent_messages":
        return agy.read_recent_messages(
            str(params.get("conversation_id", "")),
            limit=int(params.get("limit", 10)),
            max_chars_per_message=(
                int(params["max_chars_per_message"])
                if params.get("max_chars_per_message") is not None
                else cfg.default_max_chars_per_message
            ),
            include_tool_calls=bool(params.get("include_tool_calls", False)),
            include_thinking=bool(params.get("include_thinking", False)),
        )

    if action == "send_message":
        return agy.send_message(
            str(params.get("conversation_id", "")),
            str(params.get("message", "")),
            sender=params.get("sender"),
            title=params.get("title"),
            as_user=bool(params.get("as_user", False)),
            model=params.get("model"),
        )

    if action == "start_session":
        return agy.start_session(
            prompt=params.get("prompt"),
            project=params.get("project"),
            environment_id=params.get("environment_id"),
            title=params.get("title"),
            model=params.get("model"),
            tags=params.get("tags"),
        )

    if action == "update_session":
        return agy.update_session(
            str(params.get("conversation_id", "")),
            title=params.get("title"),
            archived=params.get("archived"),
            pinned=params.get("pinned"),
            starred=params.get("starred"),
            tags=params.get("tags"),
        )

    raise ValueError(f"Unknown bridge action: {action}")


class _RequestHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        srv: _BridgeUnixServer = self.server  # type: ignore[assignment]
        max_bytes = srv.config.max_rpc_bytes
        raw = self.rfile.readline(max_bytes + 1)
        if not raw:
            return
        if len(raw) > max_bytes:
            self._send({"ok": False, "error": "Request exceeds maximum RPC payload size"})
            return
        try:
            req = json.loads(raw.decode("utf-8", errors="replace"))
            action = str(req.get("action") or "")
            params = req.get("params") or {}
            if not isinstance(params, dict):
                raise ValueError("params must be a JSON object")
            result = dispatch_action(
                srv.agy,
                action,
                params,
                started_at=srv.started_at,
                uptime_sec=time.monotonic() - srv.started_mono,
                config=srv.config,
            )
            self._send(result)
        except Exception as exc:
            self._send({"ok": False, "error": str(exc)})

    def _send(self, payload: dict[str, Any]) -> None:
        encoded = (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
        try:
            self.wfile.write(encoded)
            self.wfile.flush()
        except BrokenPipeError:
            pass


def _write_state_atomic(state_path: Path, state: dict[str, Any]) -> None:
    tmp = state_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, state_path)


def serve_sidecar(
    config: BridgeConfig | None = None,
    *,
    agy_client: AntigravityLocalClient | None = None,
    watch_parent: bool = True,
) -> int:
    cfg = config or load_config()
    cfg.bridge_home.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg.bridge_home, 0o700)
    cfg.socket_path.parent.mkdir(parents=True, exist_ok=True)

    agy = agy_client or AntigravityLocalClient(cfg)
    started_at = datetime.now(timezone.utc).isoformat()
    initial_ppid = os.getppid()

    tmp_sock = cfg.socket_path.with_name(f"bridge.{os.getpid()}.sock")
    if tmp_sock.exists():
        tmp_sock.unlink()

    old_umask = os.umask(0o077)
    try:
        server = _BridgeUnixServer(str(tmp_sock), _RequestHandler, agy, cfg, started_at)
        os.chmod(tmp_sock, 0o600)
        os.replace(tmp_sock, cfg.socket_path)
    finally:
        os.umask(old_umask)

    my_inode = cfg.socket_path.stat().st_ino

    # Non-sensitive diagnostics state (NEVER includes CSRF token)
    _write_state_atomic(
        cfg.state_path,
        {
            "pid": os.getpid(),
            "ppid": initial_ppid,
            "version": __version__,
            "started_at": started_at,
            "socket_path": str(cfg.socket_path),
            "config_file": str(cfg.config_file),
            "ls_version": agy.ls_version or None,
            "has_ls_address": bool(agy.ls_address),
            "has_csrf_token": bool(agy.csrf_token),
            "agentapi_bin": agy.agentapi_bin or None,
            "antigravity_env_keys": sorted(
                k for k in os.environ.keys() if k.startswith(("ANTIGRAVITY_", "AGY_"))
            ),
        },
    )

    stop_event = threading.Event()

    def _request_shutdown(signum: int, _frame: Any) -> None:
        stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _request_shutdown)
        signal.signal(signal.SIGINT, _request_shutdown)

    def _watchdog() -> None:
        while not stop_event.wait(5.0):
            if watch_parent and initial_ppid > 1 and os.getppid() == 1:
                stop_event.set()
                server.shutdown()
                return
            try:
                if cfg.socket_path.stat().st_ino != my_inode:
                    stop_event.set()
                    server.shutdown()
                    return
            except FileNotFoundError:
                stop_event.set()
                server.shutdown()
                return

    threading.Thread(target=_watchdog, daemon=True).start()

    sys.stderr.write(
        f"[antigravity-bridge] sidecar listening on {cfg.socket_path} "
        f"(pid={os.getpid()}, ls_api={agy.has_conversation_service()}, agentapi={bool(agy.agentapi_bin)})\n"
    )
    sys.stderr.flush()

    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
        try:
            if cfg.socket_path.exists() and cfg.socket_path.stat().st_ino == my_inode:
                cfg.socket_path.unlink()
        except OSError:
            pass
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="antigravity-bridge-sidecar",
        description="Run the Antigravity Bridge local Unix-socket sidecar daemon.",
    )
    parser.add_argument("--config", default=None, help="Path to config.json override.")
    parser.add_argument("--socket", default=None, help="Override Unix socket path.")
    args = parser.parse_args(argv)
    cfg = load_config(args.config, socket_path=args.socket)
    return serve_sidecar(cfg)


if __name__ == "__main__":
    raise SystemExit(main())
