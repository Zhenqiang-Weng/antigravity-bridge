# antigravity-bridge

[English](README.md) | [中文](README_zh.md)

一个**零第三方运行时依赖**的 Python 本地 Unix-Socket Sidecar、Stdio **MCP Server** 与 **CLI**，用于将正在运行的 [Google Antigravity](https://antigravity.google) 会话状态、对话记录与 `agentapi` 发消息能力安全地桥接给本机任意 AI 编程工具（**Codex CLI**、**OpenCode**、**Claude Code**、**Cursor**、Antigravity 自身或本地脚本）。

## 解决什么问题？

当你同时使用多个 AI 编程工具（例如终端里跑 Codex CLI，桌面端开着 Antigravity）时，外部 Agent 通常无法感知哪些 Antigravity 会话正在运行、也无法读取其进展或直接发消息唤醒会话。

`antigravity-bridge` 运行在 Antigravity 托管的 Sidecar 生命周期内：
- 仅在**内存中**持有 Antigravity 的 `ConversationService` 凭据（`ANTIGRAVITY_LS_ADDRESS` / `ANTIGRAVITY_CSRF_TOKEN`），绝不将 CSRF Token 写入磁盘。
- 通过 `0600` 权限的本地 Unix Domain Socket（`~/.local/share/antigravity-bridge/bridge.sock`）为同用户本地客户端提供服务。
- 提供纯标准库实现的 JSON-RPC 2.0 Stdio MCP Server（`antigravity-bridge-mcp`），同时兼容换行分隔 JSON 与 `Content-Length` 帧格式。

## 核心能力

- **零第三方依赖**：纯 Python 标准库（`Python >= 3.10`）。
- **8 个 MCP 工具**：
  | 工具名 | 说明 |
  | :--- | :--- |
  | `antigravity_health` | 检查 Sidecar、`ConversationService`、`agentapi` 与运行中会话数量 |
  | `antigravity_list_projects` | 列出本机配置的 Antigravity 项目、工作区路径与环境 |
  | `antigravity_list_sessions` | 列出对话（支持 `only_running`、`project`、`query`、`tags`、`parent_conversation_id`） |
  | `antigravity_get_session` | 获取单个对话的实时状态、Git/工作区元信息及可选近期消息 |
  | `antigravity_read_recent_messages` | 从本地 transcript 读取最近的用户提问与助手回复 |
  | `antigravity_send_message` | 向已有对话发送通知（`as_user=false`）或以用户身份唤醒/继续对话（`as_user=true`） |
  | `antigravity_start_session` | 创建新 Antigravity 对话（可绑定指定项目）并发送初始提示 |
  | `antigravity_update_session` | 更新对话的 `title`、`archived`、`pinned`、`starred` 或 `tags` |
- **灵活可配置**：支持 JSON 配置文件（`~/.config/antigravity-bridge/config.json`）、环境变量与 CLI 参数，内置 `config` / `install-sidecar` / `mcp-config` 快捷命令。

## 快速上手

### 1. 安装

```bash
# 使用 uv（推荐）
uv tool install .

# 或使用 pip
pip install .
```

### 2. 注册 Antigravity Sidecar

```bash
# 预览将生成的 sidecar.json
antigravity-bridge install-sidecar --dry-run

# 写入 ~/.gemini/config/sidecars/antigravity-bridge/sidecar.json
antigravity-bridge install-sidecar
```

在 Antigravity 中启用 `antigravity-bridge` Sidecar 并重启 Antigravity，随后验证：

```bash
antigravity-bridge health
antigravity-bridge running
```

### 3. 接入 MCP 客户端

直接生成各客户端的配置片段：

```bash
antigravity-bridge mcp-config --client antigravity
antigravity-bridge mcp-config --client codex
antigravity-bridge mcp-config --client opencode
antigravity-bridge mcp-config --client claude
```

## 配置说明

配置优先级（从高到低）：**CLI 参数 > 环境变量 > `~/.config/antigravity-bridge/config.json` > 内置默认值**。

常用配置管理命令：

```bash
# 生成默认配置文件
antigravity-bridge config init

# 查看当前生效配置
antigravity-bridge config show

# 修改任意配置项（带类型与范围校验）
antigravity-bridge config set default_sender codex
antigravity-bridge config set client_timeout_s 45
antigravity-bridge config set socket_path ~/.local/share/antigravity-bridge/custom.sock

# 移除覆盖项（回退到默认/环境变量）
antigravity-bridge config unset default_sender

# 查看全部配置项与对应环境变量
antigravity-bridge config keys
```

### 配置项与环境变量对照表

| 配置键 | 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `bridge_home` | `ANTIGRAVITY_BRIDGE_HOME` | `~/.local/share/antigravity-bridge` | Socket 与诊断状态文件目录 |
| `socket_path` | `ANTIGRAVITY_BRIDGE_SOCKET` | `<bridge_home>/bridge.sock` | Unix Socket 文件路径 |
| `gemini_dir` | `ANTIGRAVITY_GEMINI_DIR` | `~/.gemini` | Antigravity 配置根目录 |
| `app_data_dir` | `ANTIGRAVITY_APP_DATA_DIR` | `<gemini_dir>/antigravity` | Antigravity 数据与 transcript 目录 |
| `agentapi_bin` | `ANTIGRAVITY_AGENTAPI_BIN` | 自动探测 | `agentapi` 可执行文件路径 |
| `client_timeout_s` | `ANTIGRAVITY_BRIDGE_TIMEOUT_S` | `30.0` | 查询类请求超时（秒） |
| `send_timeout_s` | `ANTIGRAVITY_BRIDGE_SEND_TIMEOUT_S` | `60.0` | 发送/新建会话超时（秒） |
| `max_rpc_bytes` | `ANTIGRAVITY_BRIDGE_MAX_RPC_BYTES` | `16777216` | 单条 RPC 最大字节数 |
| `default_sender` | `ANTIGRAVITY_BRIDGE_DEFAULT_SENDER` | `null` | `send_message` 默认发送方标签 |
| `default_list_limit` | `ANTIGRAVITY_BRIDGE_LIST_LIMIT` | `25` | 默认列表返回条数（`1-100`） |
| `default_max_chars_per_message` | `ANTIGRAVITY_BRIDGE_MAX_CHARS` | `2000` | 单条消息默认截断字数 |

也可通过 `ANTIGRAVITY_BRIDGE_CONFIG=/path/to/config.json` 或 `--config` 指定自定义配置文件路径。

## 测试与开发

```bash
pytest -v
```

## 开源协议

[MIT](LICENSE)
