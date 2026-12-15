"""Local IPC client used by the Stdio MCP server and CLI."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Any

from .agy_client import AntigravityLocalClient
from .config import BridgeConfig, load_config
from .daemon import dispatch_action


class BridgeUnavailableError(RuntimeError):
    """Raised when the Antigravity sidecar bridge daemon is not reachable."""


def _call_socket(
    action: str,
    params: dict[str, Any],
    *,
    socket_path: Path,
    timeout: float | None,
    max_rpc_bytes: int,
) -> dict[str, Any]:
    if not socket_path.exists():
        raise BridgeUnavailableError(
            f"Antigravity bridge socket not found at {socket_path}. "
            "Make sure the Antigravity desktop app is running and the 'antigravity-bridge' sidecar is enabled."
        )
    req_bytes = (
        json.dumps({"action": action, "params": params}, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    ).encode("utf-8")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(socket_path))
            sock.sendall(req_bytes)
            chunks: list[bytes] = []
            total = 0
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
                total += len(data)
                if b"\n" in data or total > max_rpc_bytes:
                    break
    except (FileNotFoundError, ConnectionRefusedError, OSError) as exc:
        raise BridgeUnavailableError(
            f"Could not connect to Antigravity bridge sidecar at {socket_path}: {exc}. "
            "Restart Antigravity App (or enable the 'antigravity-bridge' sidecar in ~/.gemini/config/config.json)."
        ) from exc

    raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
    if not raw:
        raise RuntimeError("Empty response from antigravity-bridge sidecar.")
    resp = json.loads(raw.splitlines()[0])
    if not isinstance(resp, dict):
        raise RuntimeError(f"Unexpected response from antigravity-bridge sidecar: {resp!r}")
    return resp


def call_bridge(
    action: str,
    params: dict[str, Any] | None = None,
    *,
    timeout: float | None = None,
    config: BridgeConfig | None = None,
) -> dict[str, Any]:
    """Call the Antigravity sidecar daemon over Unix socket, with direct env fallback if available."""
    cfg = config or load_config()
    eff_params = params or {}
    eff_timeout = (
        timeout
        if timeout is not None
        else (
            cfg.send_timeout_s
            if action in ("send_message", "start_session")
            else cfg.client_timeout_s
        )
    )

    try:
        return _call_socket(
            action,
            eff_params,
            socket_path=cfg.socket_path,
            timeout=eff_timeout,
            max_rpc_bytes=cfg.max_rpc_bytes,
        )
    except BridgeUnavailableError as sock_err:
        if os.environ.get("ANTIGRAVITY_LS_ADDRESS") and os.environ.get("ANTIGRAVITY_CSRF_TOKEN"):
            agy = AntigravityLocalClient(cfg)
            res = dispatch_action(
                agy,
                action,
                eff_params,
                started_at="direct",
                uptime_sec=0.0,
                config=cfg,
            )
            res["transport"] = "direct_env_fallback"
            return res
        if action == "health":
            diag: dict[str, Any] = {
                "ok": False,
                "status": "unreachable",
                "sidecar_running": False,
                "bridge_reachable": False,
                "conversation_service_reachable": False,
                "messaging_ready": False,
                "socket_path": str(cfg.socket_path),
                "socket_exists": cfg.socket_path.exists(),
                "config_file": str(cfg.config_file),
                "error": str(sock_err),
                "next_action": (
                    "Run `antigravity-bridge install-sidecar`, enable 'antigravity-bridge' in Antigravity, "
                    "and restart the Antigravity desktop app."
                ),
            }
            if cfg.state_path.is_file():
                try:
                    diag["last_known_state"] = json.loads(cfg.state_path.read_text(encoding="utf-8"))
                except Exception:
                    pass
            return diag
        raise
