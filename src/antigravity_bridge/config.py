"""Configuration loader and persistence helpers for antigravity-bridge.

Precedence (highest to lowest):
1. Explicit overrides passed programmatically / via CLI flags
2. Environment variables (`ANTIGRAVITY_BRIDGE_*`, `ANTIGRAVITY_GEMINI_DIR`, etc.)
3. JSON config file (`$ANTIGRAVITY_BRIDGE_CONFIG` or `~/.config/antigravity-bridge/config.json`)
4. Built-in defaults
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "antigravity-bridge" / "config.json"

DEFAULT_MAX_RPC_BYTES = 16 * 1024 * 1024  # 16 MiB
DEFAULT_CLIENT_TIMEOUT: float | None = None
DEFAULT_SEND_TIMEOUT: float | None = None
DEFAULT_LIST_LIMIT = 25
DEFAULT_MAX_CHARS_PER_MESSAGE = 2000

CONFIG_SCHEMA: dict[str, dict[str, Any]] = {
    "bridge_home": {
        "type": "path",
        "env": "ANTIGRAVITY_BRIDGE_HOME",
        "description": "Directory storing the Unix socket and diagnostics state.json.",
    },
    "socket_path": {
        "type": "path",
        "env": "ANTIGRAVITY_BRIDGE_SOCKET",
        "description": "Explicit Unix domain socket path (defaults to <bridge_home>/bridge.sock).",
    },
    "gemini_dir": {
        "type": "path",
        "env": "ANTIGRAVITY_GEMINI_DIR",
        "description": "Antigravity / Gemini user configuration root (default: ~/.gemini).",
    },
    "app_data_dir": {
        "type": "path",
        "env": "ANTIGRAVITY_APP_DATA_DIR",
        "description": "Antigravity application data directory (default: <gemini_dir>/antigravity).",
    },
    "agentapi_bin": {
        "type": "optional_path",
        "env": "ANTIGRAVITY_AGENTAPI_BIN",
        "description": "Optional explicit path to the `agentapi` binary (auto-discovered if omitted).",
    },
    "client_timeout_s": {
        "type": "optional_float",
        "env": "ANTIGRAVITY_BRIDGE_TIMEOUT_S",
        "description": "Optional IPC timeout in seconds for read/query actions (null = no timeout cap).",
    },
    "send_timeout_s": {
        "type": "optional_float",
        "env": "ANTIGRAVITY_BRIDGE_SEND_TIMEOUT_S",
        "description": "Optional IPC timeout in seconds for send_message and start_session (null = no timeout cap).",
    },
    "max_rpc_bytes": {
        "type": "int",
        "env": "ANTIGRAVITY_BRIDGE_MAX_RPC_BYTES",
        "description": "Maximum single JSON-RPC payload size in bytes.",
    },
    "default_sender": {
        "type": "optional_str",
        "env": "ANTIGRAVITY_BRIDGE_DEFAULT_SENDER",
        "description": "Optional default sender tag used when `sender` is omitted in send_message.",
    },
    "default_list_limit": {
        "type": "int",
        "env": "ANTIGRAVITY_BRIDGE_LIST_LIMIT",
        "description": "Default session list limit (1-100).",
    },
    "default_max_chars_per_message": {
        "type": "int",
        "env": "ANTIGRAVITY_BRIDGE_MAX_CHARS",
        "description": "Default max characters per transcript message (100-20000).",
    },
}


def resolve_config_path(config_path: str | Path | None = None) -> Path:
    """Resolve the active configuration JSON file path."""
    if config_path is not None and str(config_path).strip():
        return Path(config_path).expanduser()
    env_cfg = os.environ.get("ANTIGRAVITY_BRIDGE_CONFIG", "").strip()
    if env_cfg:
        return Path(env_cfg).expanduser()
    return Path.home() / ".config" / "antigravity-bridge" / "config.json"


def _parse_positive_float(raw: Any, name: str) -> float:
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive number, got {raw!r}") from exc
    if not math.isfinite(val) or val <= 0:
        raise ValueError(f"{name} must be finite and > 0, got {raw!r}")
    return val


def _parse_positive_int(raw: Any, name: str, *, minimum: int = 1, maximum: int | None = None) -> int:
    if isinstance(raw, bool):
        raise ValueError(f"{name} must be an integer, got {raw!r}")
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if val < minimum or (maximum is not None and val > maximum):
        bounds = f">={minimum}" if maximum is None else f"between {minimum} and {maximum}"
        raise ValueError(f"{name} must be {bounds}, got {val}")
    return val


def _read_config_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Config file {path} must contain a JSON object")
    return raw


def _parse_optional_positive_float(raw: Any, name: str) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, str) and raw.strip().lower() in ("", "null", "none", "unlimited"):
        return None
    return _parse_positive_float(raw, name)


@dataclass(frozen=True)
class BridgeConfig:
    """Resolved runtime configuration for antigravity-bridge."""

    bridge_home: Path
    socket_path: Path
    gemini_dir: Path
    app_data_dir: Path
    agentapi_bin: str | None = None
    client_timeout_s: float | None = DEFAULT_CLIENT_TIMEOUT
    send_timeout_s: float | None = DEFAULT_SEND_TIMEOUT
    max_rpc_bytes: int = DEFAULT_MAX_RPC_BYTES
    default_sender: str | None = None
    default_list_limit: int = DEFAULT_LIST_LIMIT
    default_max_chars_per_message: int = DEFAULT_MAX_CHARS_PER_MESSAGE
    config_file: Path = DEFAULT_CONFIG_PATH

    @property
    def state_path(self) -> Path:
        return self.bridge_home / "state.json"

    @property
    def projects_dir(self) -> Path:
        return self.gemini_dir / "config" / "projects"

    @property
    def sidecars_dir(self) -> Path:
        return self.gemini_dir / "config" / "sidecars"

    @property
    def brain_dir(self) -> Path:
        return self.app_data_dir / "brain"

    @property
    def default_agentapi_bin(self) -> Path:
        return self.app_data_dir / "bin" / "agentapi"

    def to_dict(self) -> dict[str, Any]:
        return {
            "config_file": str(self.config_file),
            "config_file_exists": self.config_file.is_file(),
            "bridge_home": str(self.bridge_home),
            "socket_path": str(self.socket_path),
            "state_path": str(self.state_path),
            "gemini_dir": str(self.gemini_dir),
            "app_data_dir": str(self.app_data_dir),
            "projects_dir": str(self.projects_dir),
            "brain_dir": str(self.brain_dir),
            "agentapi_bin": self.agentapi_bin,
            "client_timeout_s": self.client_timeout_s,
            "send_timeout_s": self.send_timeout_s,
            "max_rpc_bytes": self.max_rpc_bytes,
            "default_sender": self.default_sender,
            "default_list_limit": self.default_list_limit,
            "default_max_chars_per_message": self.default_max_chars_per_message,
        }


def default_config_template() -> dict[str, Any]:
    """Return a clean, portable default config dict suitable for writing to config.json."""
    return {
        "bridge_home": "~/.local/share/antigravity-bridge",
        "gemini_dir": "~/.gemini",
        "client_timeout_s": DEFAULT_CLIENT_TIMEOUT,
        "send_timeout_s": DEFAULT_SEND_TIMEOUT,
        "max_rpc_bytes": DEFAULT_MAX_RPC_BYTES,
        "default_sender": None,
        "default_list_limit": DEFAULT_LIST_LIMIT,
        "default_max_chars_per_message": DEFAULT_MAX_CHARS_PER_MESSAGE,
    }


def load_config(
    config_path: str | Path | None = None,
    **overrides: Any,
) -> BridgeConfig:
    """Load merged BridgeConfig from defaults < config file < env vars < overrides."""
    cfg_path = resolve_config_path(config_path)
    file_data = _read_config_file(cfg_path)

    def _pick(key: str, env_name: str, default: Any = None) -> Any:
        if key in overrides and overrides[key] is not None:
            return overrides[key]
        env_val = os.environ.get(env_name)
        if env_val is not None and env_val.strip():
            return env_val.strip()
        if key in file_data and file_data[key] is not None and str(file_data[key]).strip():
            return file_data[key]
        return default

    bridge_home_raw = _pick(
        "bridge_home",
        "ANTIGRAVITY_BRIDGE_HOME",
        str(Path.home() / ".local" / "share" / "antigravity-bridge"),
    )
    bridge_home = Path(str(bridge_home_raw)).expanduser()

    socket_raw = _pick("socket_path", "ANTIGRAVITY_BRIDGE_SOCKET", None)
    socket_path = Path(str(socket_raw)).expanduser() if socket_raw else (bridge_home / "bridge.sock")

    gemini_raw = _pick("gemini_dir", "ANTIGRAVITY_GEMINI_DIR", str(Path.home() / ".gemini"))
    gemini_dir = Path(str(gemini_raw)).expanduser()

    app_data_raw = _pick("app_data_dir", "ANTIGRAVITY_APP_DATA_DIR", None)
    app_data_dir = Path(str(app_data_raw)).expanduser() if app_data_raw else (gemini_dir / "antigravity")

    agentapi_raw = _pick("agentapi_bin", "ANTIGRAVITY_AGENTAPI_BIN", None)
    agentapi_bin = str(Path(str(agentapi_raw)).expanduser()) if agentapi_raw else None

    client_timeout_s = _parse_optional_positive_float(
        _pick("client_timeout_s", "ANTIGRAVITY_BRIDGE_TIMEOUT_S", DEFAULT_CLIENT_TIMEOUT),
        "client_timeout_s",
    )
    send_timeout_s = _parse_optional_positive_float(
        _pick("send_timeout_s", "ANTIGRAVITY_BRIDGE_SEND_TIMEOUT_S", DEFAULT_SEND_TIMEOUT),
        "send_timeout_s",
    )
    max_rpc_bytes = _parse_positive_int(
        _pick("max_rpc_bytes", "ANTIGRAVITY_BRIDGE_MAX_RPC_BYTES", DEFAULT_MAX_RPC_BYTES),
        "max_rpc_bytes",
        minimum=4096,
    )
    default_sender_raw = _pick("default_sender", "ANTIGRAVITY_BRIDGE_DEFAULT_SENDER", None)
    default_sender = str(default_sender_raw).strip() if default_sender_raw else None

    default_list_limit = _parse_positive_int(
        _pick("default_list_limit", "ANTIGRAVITY_BRIDGE_LIST_LIMIT", DEFAULT_LIST_LIMIT),
        "default_list_limit",
        minimum=1,
        maximum=100,
    )
    default_max_chars = _parse_positive_int(
        _pick(
            "default_max_chars_per_message",
            "ANTIGRAVITY_BRIDGE_MAX_CHARS",
            DEFAULT_MAX_CHARS_PER_MESSAGE,
        ),
        "default_max_chars_per_message",
        minimum=100,
        maximum=20000,
    )

    return BridgeConfig(
        bridge_home=bridge_home,
        socket_path=socket_path,
        gemini_dir=gemini_dir,
        app_data_dir=app_data_dir,
        agentapi_bin=agentapi_bin,
        client_timeout_s=client_timeout_s,
        send_timeout_s=send_timeout_s,
        max_rpc_bytes=max_rpc_bytes,
        default_sender=default_sender,
        default_list_limit=default_list_limit,
        default_max_chars_per_message=default_max_chars,
        config_file=cfg_path,
    )


def parse_config_value(key: str, raw_value: str) -> Any:
    """Validate and coerce a CLI string value for a known config key."""
    if key not in CONFIG_SCHEMA:
        valid = ", ".join(sorted(CONFIG_SCHEMA))
        raise ValueError(f"Unknown config key {key!r}. Valid keys: {valid}")
    kind = CONFIG_SCHEMA[key]["type"]
    stripped = raw_value.strip()
    if kind in ("optional_path", "optional_str") and stripped.lower() in ("", "null", "none"):
        return None
    if kind == "optional_float":
        return _parse_optional_positive_float(stripped, key)
    if kind == "float":
        return _parse_positive_float(stripped, key)
    if kind == "int":
        if key == "default_list_limit":
            return _parse_positive_int(stripped, key, minimum=1, maximum=100)
        if key == "default_max_chars_per_message":
            return _parse_positive_int(stripped, key, minimum=100, maximum=20000)
        return _parse_positive_int(stripped, key, minimum=4096)
    if not stripped:
        raise ValueError(f"Config key {key!r} cannot be empty")
    return stripped


def save_config_dict(data: dict[str, Any], config_path: str | Path | None = None) -> Path:
    """Atomically write a JSON config file."""
    path = resolve_config_path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def init_config(config_path: str | Path | None = None, *, force: bool = False) -> Path:
    """Create a starter config.json file (no-op error unless force=True if exists)."""
    path = resolve_config_path(config_path)
    if path.exists() and not force:
        raise FileExistsError(f"Config file already exists at {path} (pass --force to overwrite)")
    return save_config_dict(default_config_template(), path)


def set_config_value(key: str, raw_value: str, config_path: str | Path | None = None) -> tuple[Path, Any]:
    """Update a single setting in config.json with full validation."""
    parsed = parse_config_value(key, raw_value)
    path = resolve_config_path(config_path)
    data = _read_config_file(path) if path.is_file() else default_config_template()
    if parsed is None:
        data.pop(key, None)
    else:
        data[key] = parsed
    save_config_dict(data, path)
    # Validate the resulting merged configuration
    load_config(path)
    return path, parsed


def unset_config_value(key: str, config_path: str | Path | None = None) -> Path:
    """Remove a key override from config.json so it falls back to default/env."""
    if key not in CONFIG_SCHEMA:
        valid = ", ".join(sorted(CONFIG_SCHEMA))
        raise ValueError(f"Unknown config key {key!r}. Valid keys: {valid}")
    path = resolve_config_path(config_path)
    data = _read_config_file(path) if path.is_file() else {}
    data.pop(key, None)
    return save_config_dict(data, path)
