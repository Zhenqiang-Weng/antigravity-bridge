"""Unit and integration tests for antigravity-bridge."""

from __future__ import annotations

import http.server
import json
import os
import shutil
import stat
import tempfile
import threading
from pathlib import Path
from typing import Any

import pytest

from antigravity_bridge.agy_client import AntigravityLocalClient
from antigravity_bridge.cli import main as cli_main
from antigravity_bridge.client import call_bridge
from antigravity_bridge.config import (
    init_config,
    load_config,
    set_config_value,
    unset_config_value,
)
from antigravity_bridge.daemon import _BridgeUnixServer, _RequestHandler
from antigravity_bridge.mcp_server import TOOL_DEFS, handle_rpc_message


def test_config_precedence_and_mutations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / "config.json"
    monkeypatch.delenv("ANTIGRAVITY_BRIDGE_DEFAULT_SENDER", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_BRIDGE_TIMEOUT_S", raising=False)

    init_config(cfg_file)
    assert cfg_file.is_file()

    # Overwriting without force fails
    with pytest.raises(FileExistsError):
        init_config(cfg_file, force=False)

    set_config_value("default_sender", "codex", cfg_file)
    set_config_value("client_timeout_s", "42.5", cfg_file)
    cfg = load_config(cfg_file)
    assert cfg.default_sender == "codex"
    assert cfg.client_timeout_s == 42.5

    # Environment overrides config file
    monkeypatch.setenv("ANTIGRAVITY_BRIDGE_DEFAULT_SENDER", "opencode")
    cfg_env = load_config(cfg_file)
    assert cfg_env.default_sender == "opencode"

    # Explicit override beats env
    cfg_override = load_config(cfg_file, default_sender="script")
    assert cfg_override.default_sender == "script"

    # Unset removes override
    monkeypatch.delenv("ANTIGRAVITY_BRIDGE_DEFAULT_SENDER", raising=False)
    unset_config_value("default_sender", cfg_file)
    assert load_config(cfg_file).default_sender is None

    # Invalid values rejected
    with pytest.raises(ValueError):
        set_config_value("client_timeout_s", "-5", cfg_file)
    with pytest.raises(ValueError):
        set_config_value("unknown_key", "abc", cfg_file)


def test_projects_resolution_and_transcript_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in ("ANTIGRAVITY_GEMINI_DIR", "ANTIGRAVITY_APP_DATA_DIR", "ANTIGRAVITY_BRIDGE_HOME"):
        monkeypatch.delenv(var, raising=False)
    gemini_dir = tmp_path / ".gemini"
    proj_dir = gemini_dir / "config" / "projects"
    proj_dir.mkdir(parents=True)
    (proj_dir / "proj-alpha.json").write_text(
        json.dumps(
            {
                "id": "proj-alpha",
                "name": "Alpha App",
                "projectResources": {
                    "resources": [{"gitFolder": {"folderUri": "file:///workspace/alpha-app"}}]
                },
                "environments": {
                    "environments": [
                        {
                            "id": "env-1",
                            "name": "default",
                            "resources": {"resources": [{"folderUri": "file:///workspace/alpha-app"}]},
                        }
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    conv_id = "11111111-2222-3333-4444-555555555555"
    transcript_dir = gemini_dir / "antigravity" / "brain" / conv_id / ".system_generated" / "logs"
    transcript_dir.mkdir(parents=True)
    (transcript_dir / "transcript.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "USER_INPUT",
                        "step_index": 1,
                        "content": "<USER_REQUEST>\nHello bridge\n</USER_REQUEST>",
                        "created_at": "2026-12-15T01:00:00Z",
                    }
                ),
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "step_index": 2,
                        "model": "gemini",
                        "content": "Bridge reply OK",
                        "thinking": "Checked state",
                        "tool_calls": [{"name": "read_file"}],
                        "created_at": "2026-12-15T01:00:02Z",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    cfg = load_config(
        tmp_path / "missing.json",
        bridge_home=str(tmp_path / "home"),
        gemini_dir=str(gemini_dir),
    )
    client = AntigravityLocalClient(cfg)

    projects = client.list_projects()
    assert len(projects) == 1
    assert projects[0]["project_id"] == "proj-alpha"
    assert client.resolve_project_id("Alpha App") == "proj-alpha"
    assert client.resolve_project_id("/workspace/alpha-app/src") == "proj-alpha"
    assert client.resolve_project_id("alpha") == "proj-alpha"

    msgs = client.read_recent_messages(conv_id, include_tool_calls=True, include_thinking=True)
    assert msgs["ok"] is True
    assert msgs["returned_count"] == 2
    assert msgs["messages"][0]["text"] == "Hello bridge"
    assert msgs["messages"][1]["text"] == "Bridge reply OK"
    assert msgs["messages"][1]["tool_calls"] == ["read_file"]
    assert msgs["messages"][1]["thinking"] == "Checked state"

    with pytest.raises(ValueError):
        client.read_recent_messages("../escape")


def test_unix_socket_sidecar_and_mcp_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Spin up a tiny mock ConversationService HTTP server
    received: list[tuple[str, dict[str, Any]]] = []

    class MockHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            received.append((self.path, body))
            assert self.headers.get("x-antigravity-csrf-token") == "test-csrf-token"
            if self.path.endswith("/ListConversations"):
                resp = {
                    "conversations": [
                        {
                            "id": "conv-1",
                            "metadata": {"projectId": "proj-1", "createTime": "2026-12-15T00:00:00Z"},
                            "annotations": {"title": "Active Task"},
                            "state": {
                                "runState": "RUN_STATE_RUNNING",
                                "updateTime": "2026-12-15T01:00:00Z",
                            },
                        }
                    ]
                }
            else:
                resp = {}
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    http_srv = http.server.HTTPServer(("127.0.0.1", 0), MockHandler)
    http_port = http_srv.server_address[1]
    http_thread = threading.Thread(target=http_srv.serve_forever, daemon=True)
    http_thread.start()

    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", f"127.0.0.1:{http_port}")
    monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "test-csrf-token")

    # macOS AF_UNIX path limit is 104 bytes; use a short directory under /tmp
    sock_dir = Path(tempfile.mkdtemp(prefix="agb_", dir="/tmp"))
    sock_path = sock_dir / "b.sock"
    cfg = load_config(
        tmp_path / "cfg.json",
        bridge_home=str(sock_dir),
        socket_path=str(sock_path),
        gemini_dir=str(tmp_path / ".gemini"),
        app_data_dir=str(tmp_path / ".gemini" / "antigravity"),
    )
    agy = AntigravityLocalClient(cfg)
    unix_srv = _BridgeUnixServer(str(sock_path), _RequestHandler, agy, cfg, "2026-12-15T00:00:00Z")
    os.chmod(sock_path, 0o600)
    unix_thread = threading.Thread(target=unix_srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    unix_thread.start()

    try:
        assert stat.S_IMODE(sock_path.stat().st_mode) == 0o600

        # Direct IPC call
        res = call_bridge("list_sessions", {"only_running": True}, config=cfg)
        assert res["ok"] is True
        assert res["running_count"] == 1
        assert res["sessions"][0]["conversation_id"] == "conv-1"

        # MCP JSON-RPC initialize + tools/list + tools/call
        init_resp = handle_rpc_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            config=cfg,
        )
        assert init_resp is not None
        assert init_resp["result"]["serverInfo"]["name"] == "antigravity-bridge"

        tools_resp = handle_rpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, config=cfg)
        assert tools_resp is not None
        assert len(tools_resp["result"]["tools"]) == len(TOOL_DEFS) == 8

        call_resp = handle_rpc_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "antigravity_list_sessions", "arguments": {"only_running": True}},
            },
            config=cfg,
        )
        assert call_resp is not None
        assert call_resp["result"]["isError"] is False
        payload = json.loads(call_resp["result"]["content"][0]["text"])
        assert payload["running_count"] == 1
    finally:
        unix_srv.shutdown()
        unix_srv.server_close()
        http_srv.shutdown()
        http_srv.server_close()
        shutil.rmtree(sock_dir, ignore_errors=True)


def test_cli_config_and_install_sidecar_dry_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg_file = tmp_path / "config.json"
    assert cli_main(["--config", str(cfg_file), "config", "init"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True

    assert cli_main(["--config", str(cfg_file), "config", "set", "default_sender", "codex"]) == 0
    assert json.loads(capsys.readouterr().out)["value"] == "codex"

    assert (
        cli_main(
            [
                "--config",
                str(cfg_file),
                "install-sidecar",
                "--gemini-dir",
                str(tmp_path / ".gemini"),
                "--dry-run",
            ]
        )
        == 0
    )
    inst = json.loads(capsys.readouterr().out)
    assert inst["ok"] is True
    assert inst["dry_run"] is True
    assert inst["manifest"]["display_name"] == "Antigravity Bridge"
    assert not Path(inst["target"]).exists()

    assert cli_main(["mcp-config", "--client", "codex"]) == 0
    snippet = capsys.readouterr().out
    assert "[mcp_servers.antigravity-bridge]" in snippet
