# antigravity-bridge

[English](README.md) | [中文](README_zh.md)

A **zero-dependency** Python Unix-socket sidecar, stdio **MCP server**, and **CLI** that bridges running [Google Antigravity](https://antigravity.google) conversations and `agentapi` messaging to any local AI coding agent (**Codex CLI**, **OpenCode**, **Claude Code**, **Cursor**, Antigravity itself, or shell scripts).

## Why?

When you run multiple coding agents side-by-side (e.g., Codex CLI in one terminal and Antigravity in its desktop app), other agents normally cannot see which Antigravity sessions are active, read their progress, or send follow-up instructions.

`antigravity-bridge` runs inside Antigravity's managed sidecar lifecycle:
- Holds Antigravity's `ConversationService` (`ANTIGRAVITY_LS_ADDRESS` / `ANTIGRAVITY_CSRF_TOKEN`) strictly **in memory** (never writes CSRF tokens to disk).
- Serves same-user local clients over a `0600` Unix domain socket (`~/.local/share/antigravity-bridge/bridge.sock`).
- Exposes a **pure-stdlib JSON-RPC 2.0 stdio MCP server** (`antigravity-bridge-mcp`) supporting both newline-delimited JSON and `Content-Length` framing.

## Features

- **Zero runtime dependencies**: Pure Python standard library (`Python >= 3.10`).
- **8 MCP Tools**:
  | Tool | Purpose |
  | :--- | :--- |
  | `antigravity_health` | Check sidecar, `ConversationService`, `agentapi`, and active session counts |
  | `antigravity_list_projects` | List configured local Antigravity projects, workspaces, and environments |
  | `antigravity_list_sessions` | List conversations (`only_running`, `project`, `query`, `tags`, `parent_conversation_id`) |
  | `antigravity_get_session` | Inspect a single conversation's live state, git/workspace metadata, and optional messages |
  | `antigravity_read_recent_messages` | Read recent user prompts & assistant replies from local transcripts |
  | `antigravity_send_message` | Send an agent notification (`as_user=false`) or wake/continue a session (`as_user=true`) |
  | `antigravity_start_session` | Create a new Antigravity conversation (optionally in a project) with an initial prompt |
  | `antigravity_update_session` | Update `title`, `archived`, `pinned`, `starred`, or `tags` |
- **Flexible Configuration**: JSON config file (`~/.config/antigravity-bridge/config.json`), environment variables, and CLI flags, plus built-in `config` / `install-sidecar` / `mcp-config` helpers.

## Quick Start

### 1. Install

```bash
# With uv (recommended)
uv tool install .

# Or pip
pip install .
```

### 2. Register the Antigravity Sidecar

```bash
# Preview the sidecar manifest
antigravity-bridge install-sidecar --dry-run

# Write ~/.gemini/config/sidecars/antigravity-bridge/sidecar.json
antigravity-bridge install-sidecar
```

Enable the `antigravity-bridge` sidecar in Antigravity and restart Antigravity so it launches the sidecar. Then verify:

```bash
antigravity-bridge health
antigravity-bridge running
```

### 3. Connect Your MCP Clients

Print a ready-to-paste config snippet for your client:

```bash
antigravity-bridge mcp-config --client antigravity
antigravity-bridge mcp-config --client codex
antigravity-bridge mcp-config --client opencode
antigravity-bridge mcp-config --client claude
```

Example for **Antigravity** (`~/.gemini/config/mcp_config.json`) / **Claude Code** / **Cursor**:

```json
{
  "mcpServers": {
    "antigravity-bridge": {
      "command": "antigravity-bridge-mcp",
      "args": []
    }
  }
}
```

Example for **Codex CLI** (`~/.codex/config.toml`):

```toml
[mcp_servers.antigravity-bridge]
command = "antigravity-bridge-mcp"
args = []
```

## Configuration

Precedence (highest to lowest): **CLI flags > Environment variables > `~/.config/antigravity-bridge/config.json` > Built-in defaults**.

Manage settings interactively via CLI:

```bash
# Initialize starter config file
antigravity-bridge config init

# Inspect active merged settings
antigravity-bridge config show

# Update any setting with validation
antigravity-bridge config set default_sender codex
antigravity-bridge config set client_timeout_s 45
antigravity-bridge config set socket_path ~/.local/share/antigravity-bridge/custom.sock

# Remove an override (revert to default/env)
antigravity-bridge config unset default_sender

# List all supported keys and env vars
antigravity-bridge config keys
```

### Supported Configuration Keys & Environment Variables

| Config Key | Environment Variable | Default | Description |
| :--- | :--- | :--- | :--- |
| `bridge_home` | `ANTIGRAVITY_BRIDGE_HOME` | `~/.local/share/antigravity-bridge` | Socket & diagnostics state directory |
| `socket_path` | `ANTIGRAVITY_BRIDGE_SOCKET` | `<bridge_home>/bridge.sock` | Unix domain socket path |
| `gemini_dir` | `ANTIGRAVITY_GEMINI_DIR` | `~/.gemini` | Antigravity config root |
| `app_data_dir` | `ANTIGRAVITY_APP_DATA_DIR` | `<gemini_dir>/antigravity` | Antigravity app data & transcripts dir |
| `agentapi_bin` | `ANTIGRAVITY_AGENTAPI_BIN` | auto-discovered | Explicit path to `agentapi` binary |
| `client_timeout_s` | `ANTIGRAVITY_BRIDGE_TIMEOUT_S` | `30.0` | IPC timeout (seconds) for reads |
| `send_timeout_s` | `ANTIGRAVITY_BRIDGE_SEND_TIMEOUT_S` | `60.0` | IPC timeout (seconds) for send/start |
| `max_rpc_bytes` | `ANTIGRAVITY_BRIDGE_MAX_RPC_BYTES` | `16777216` | Max JSON-RPC message size (bytes) |
| `default_sender` | `ANTIGRAVITY_BRIDGE_DEFAULT_SENDER` | `null` | Default sender tag for `send_message` |
| `default_list_limit` | `ANTIGRAVITY_BRIDGE_LIST_LIMIT` | `25` | Default `list_sessions` limit (`1-100`) |
| `default_max_chars_per_message` | `ANTIGRAVITY_BRIDGE_MAX_CHARS` | `2000` | Default transcript truncation limit |

You can also point to an alternate config file via `ANTIGRAVITY_BRIDGE_CONFIG=/path/to/config.json` or `--config /path/to/config.json`.

## CLI Examples

```bash
antigravity-bridge health
antigravity-bridge projects
antigravity-bridge list --running --project my-project
antigravity-bridge tail <conversation_id> --limit 10
antigravity-bridge send <conversation_id> "Tests passed! Ready for review." --sender codex
antigravity-bridge send <conversation_id> "Continue with step 2" --as-user
antigravity-bridge start "Audit the new API endpoints" --project my-project --title "API Audit"
```

## Security Model

- `ANTIGRAVITY_CSRF_TOKEN` is **never** written to disk (`state.json` only stores boolean `has_csrf_token`).
- `bridge_home` is created with `0700` permissions and `bridge.sock` with `0600` permissions (same-user local access only).
- Automatically shuts down via watchdog if the parent Antigravity process exits or a newer sidecar replaces the socket.

## Development & Testing

```bash
pytest -v
```

## License

[MIT](LICENSE)
