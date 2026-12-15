<!-- mcp-name: io.github.Zhenqiang-Weng/antigravity-bridge -->

# antigravity-bridge

[English](README.md) | [中文](README_zh.md)

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-zhenqiang-weng-antigravity-bridge-eed8e8ef/badge.svg)](https://www.tensorblock.co/mcp/servers/github-zhenqiang-weng-antigravity-bridge-eed8e8ef)

[![CI](https://github.com/Zhenqiang-Weng/antigravity-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/Zhenqiang-Weng/antigravity-bridge/actions/workflows/ci.yml) [![antigravity-bridge MCP server](https://glama.ai/mcp/servers/Zhenqiang-Weng/antigravity-bridge/badges/score.svg)](https://glama.ai/mcp/servers/Zhenqiang-Weng/antigravity-bridge)

![antigravity-bridge](docs/social-preview.png)

**Let Codex CLI, Claude Code, Cursor, OpenCode, or local scripts inspect your running Google Antigravity sessions, read transcripts, and send follow-up messages — with zero third-party runtime dependencies.**

## Who This Is For

- Developers running **Google Antigravity** alongside another coding agent (**Codex CLI**, **Claude Code**, **Cursor**, **OpenCode**) who want both tools to coordinate without manual copy-paste.
- Automations and scripts that need to check active Antigravity conversations, read progress, start new sessions, or wake idle sessions.

## 60-Second Quick Start

### 1. Install (no clone needed)

Requires **Python `>= 3.10`** (zero runtime dependencies).

```bash
uv tool install --python 3.12 git+https://github.com/Zhenqiang-Weng/antigravity-bridge.git
```

*(Alternatively: `pip install git+https://github.com/Zhenqiang-Weng/antigravity-bridge.git`)*

### 2. Register the Antigravity Sidecar

```bash
antigravity-bridge install-sidecar
```

Enable **`antigravity-bridge`** in Antigravity (`Settings -> Sidecars` or `~/.gemini/config/config.json`) and restart the Antigravity desktop app so Antigravity launches the sidecar with its managed `ConversationService` context.

### 3. Verify It Works

```bash
antigravity-bridge doctor
```

Expected output:

```text
antigravity-bridge doctor (OK) — v0.3.0
- Config file: ~/.config/antigravity-bridge/config.json (exists=False)
- MCP binary:  ~/.local/bin/antigravity-bridge-mcp
- Socket path: ~/.local/share/antigravity-bridge/bridge.sock (61 bytes, ok=True)
- Sidecar:     installed=True, executable=True
- agentapi:    ~/.gemini/antigravity/bin/agentapi
- Live bridge: status=ready, conversation_service=True, messaging=True
```

### 4. Connect Your MCP Client (1 Command, Safe Backup)

Preview changes first with `--dry-run`, then apply safely (creates a timestamped backup and preserves existing servers/comments):

```bash
# Codex CLI (~/.codex/config.toml)
antigravity-bridge install-mcp --client codex --dry-run
antigravity-bridge install-mcp --client codex

# Antigravity / Claude Code / Cursor / OpenCode
antigravity-bridge install-mcp --client antigravity
antigravity-bridge install-mcp --client claude
antigravity-bridge install-mcp --client cursor
antigravity-bridge install-mcp --client opencode
```

Or print a snippet without touching disk:

```bash
antigravity-bridge mcp-config --client codex
antigravity-bridge mcp-config --client opencode --schema v2
```

To remove only this registration later:

```bash
antigravity-bridge uninstall-mcp --client codex
```

## First Useful Example

From any terminal (or via MCP tools in Codex / Claude Code / Cursor / OpenCode):

```bash
antigravity-bridge running
antigravity-bridge tail <conversation_id> --limit 6
antigravity-bridge send <conversation_id> "Unit tests passed; ready for review." --sender codex
antigravity-bridge send <conversation_id> "Continue with step 2." --as-user
```

## Troubleshooting

| Symptom | Likely cause | Resolution |
| :--- | :--- | :--- |
| `command not found` | Tool bin dir not on `PATH` | Run `uv tool update-shell` and reopen your terminal |
| `status=unreachable` | Sidecar not installed or Antigravity not restarted | Run `antigravity-bridge install-sidecar`, enable it in Antigravity, restart Antigravity |
| `status=degraded` (`conversation_service=False`) | Sidecar launched manually instead of by Antigravity | Stop standalone sidecar and let Antigravity launch it so `ANTIGRAVITY_LS_ADDRESS` / `ANTIGRAVITY_CSRF_TOKEN` are injected |
| `socket_path_length_ok=False` | macOS `AF_UNIX` 104-byte path limit exceeded | Run `antigravity-bridge config set socket_path /tmp/agb.sock` and re-run `install-sidecar` |
| Works in terminal but not GUI IDE | GUI client lacks shell `PATH` | Use `install-mcp` (writes resolved absolute executable path automatically) |

## Companion Repositories

`antigravity-bridge` and [`astra-subagent`](https://github.com/Zhenqiang-Weng/astra-subagent) are independent and complementary:

| I want to… | Install |
| :--- | :--- |
| Inspect / message Antigravity from Codex, Claude Code, Cursor, or OpenCode | `antigravity-bridge` |
| Delegate deep reasoning from Antigravity (or any MCP client) to local `codex` CLI | [`astra-subagent`](https://github.com/Zhenqiang-Weng/astra-subagent) |
| Coordinate both directions | Install both |

## MCP Tool Reference (8 Tools)

| Tool | Purpose |
| :--- | :--- |
| `antigravity_health` | Check sidecar liveness, `ConversationService` readiness, `agentapi`, and running session count |
| `antigravity_list_projects` | List configured local Antigravity projects, workspaces, and environments |
| `antigravity_list_sessions` | List conversations (`only_running`, `project`, `query`, `tags`, `parent_conversation_id`) |
| `antigravity_get_session` | Inspect a single conversation's live state, git/workspace metadata, and optional messages |
| `antigravity_read_recent_messages` | Read recent user prompts & assistant replies from local transcripts |
| `antigravity_send_message` | Send an agent notification (`as_user=false`) or wake/continue a session (`as_user=true`) |
| `antigravity_start_session` | Create a new Antigravity conversation (optionally in a project) with an initial prompt |
| `antigravity_update_session` | Update `title`, `archived`, `pinned`, `starred`, or `tags` |

## Advanced Configuration

Precedence: **CLI flags > Environment variables > `~/.config/antigravity-bridge/config.json` > Built-in defaults**. Timeouts default to `null` (no forced timeout cap).

```bash
antigravity-bridge config init
antigravity-bridge config show
antigravity-bridge config set default_sender codex
antigravity-bridge config set client_timeout_s 60   # or `null` for unlimited
antigravity-bridge config keys
```

| Config Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `bridge_home` | `ANTIGRAVITY_BRIDGE_HOME` | `~/.local/share/antigravity-bridge` | Socket & diagnostics state directory |
| `socket_path` | `ANTIGRAVITY_BRIDGE_SOCKET` | `<bridge_home>/bridge.sock` | Unix domain socket path |
| `gemini_dir` | `ANTIGRAVITY_GEMINI_DIR` | `~/.gemini` | Antigravity config root |
| `app_data_dir` | `ANTIGRAVITY_APP_DATA_DIR` | `<gemini_dir>/antigravity` | Antigravity app data & transcripts dir |
| `agentapi_bin` | `ANTIGRAVITY_AGENTAPI_BIN` | auto-discovered | Explicit path to `agentapi` binary |
| `client_timeout_s` | `ANTIGRAVITY_BRIDGE_TIMEOUT_S` | `null` (unlimited) | Optional IPC read timeout in seconds |
| `send_timeout_s` | `ANTIGRAVITY_BRIDGE_SEND_TIMEOUT_S` | `null` (unlimited) | Optional IPC send/start timeout in seconds |
| `max_rpc_bytes` | `ANTIGRAVITY_BRIDGE_MAX_RPC_BYTES` | `16777216` | Max JSON-RPC message size (bytes) |
| `default_sender` | `ANTIGRAVITY_BRIDGE_DEFAULT_SENDER` | `null` | Default sender tag for `send_message` |
| `default_list_limit` | `ANTIGRAVITY_BRIDGE_LIST_LIMIT` | `25` | Default `list_sessions` limit (`1-100`) |
| `default_max_chars_per_message` | `ANTIGRAVITY_BRIDGE_MAX_CHARS` | `2000` | Default transcript truncation limit |

## Security Model

- `ANTIGRAVITY_CSRF_TOKEN` is **never** written to disk (`state.json` only stores boolean `has_csrf_token`).
- `bridge_home` uses `0700` permissions and `bridge.sock` uses `0600` (same-user local access only).
- Watchdog exits cleanly if the parent Antigravity process terminates or a newer sidecar takes over.

## Development & Testing

```bash
git clone https://github.com/Zhenqiang-Weng/antigravity-bridge.git
cd antigravity-bridge
uv sync
uv run pytest -v
```

## Inspect on Glama

View `antigravity-bridge` on the [Glama MCP Server Directory](https://glama.ai/mcp/servers/Zhenqiang-Weng/antigravity-bridge) to:

- browse the server's tools and check its quality score
- test the server online using [MCP Inspector](https://glama.ai/mcp/inspector)

## License

[MIT](LICENSE)
