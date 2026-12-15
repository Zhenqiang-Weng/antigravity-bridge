# antigravity-bridge

[English](README.md) | [中文](README_zh.md)

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-zhenqiang-weng-antigravity-bridge-eed8e8ef/badge.svg)](https://www.tensorblock.co/mcp/servers/github-zhenqiang-weng-antigravity-bridge-eed8e8ef)

[![CI](https://github.com/Zhenqiang-Weng/antigravity-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/Zhenqiang-Weng/antigravity-bridge/actions/workflows/ci.yml) [![antigravity-bridge MCP server](https://glama.ai/mcp/servers/Zhenqiang-Weng/antigravity-bridge/badges/score.svg)](https://glama.ai/mcp/servers/Zhenqiang-Weng/antigravity-bridge)

![antigravity-bridge](docs/social-preview.png)

**零第三方运行时依赖的本地 Unix-Socket Sidecar + Stdio MCP Server + CLI，让 Codex CLI、Claude Code、Cursor、OpenCode 或本地脚本直接查看正在运行的 Google Antigravity 会话、读取对话进度并发送消息。**

## 60 秒快速上手

### 1. 一行安装（无需 clone）

需要 **Python `>= 3.10`**（纯标准库，零运行时依赖）：

```bash
uv tool install --python 3.12 git+https://github.com/Zhenqiang-Weng/antigravity-bridge.git
```

### 2. 注册 Antigravity Sidecar

```bash
antigravity-bridge install-sidecar
```

在 Antigravity（`Settings -> Sidecars` 或 `~/.gemini/config/config.json`）中启用 **`antigravity-bridge`** 并重启 Antigravity，让 Antigravity 注入托管的 `ConversationService` 上下文。

### 3. 一键自检

```bash
antigravity-bridge doctor
```

看到 `status=ready, conversation_service=True, messaging=True` 即表示完全就绪。

### 4. 一键接入 MCP 客户端（自动备份，安全幂等）

```bash
# 先预览变更，再写入（自动创建 0600 备份，不破坏原有其他 MCP 与 TOML 注释）
antigravity-bridge install-mcp --client codex --dry-run
antigravity-bridge install-mcp --client codex

# 其他客户端
antigravity-bridge install-mcp --client antigravity
antigravity-bridge install-mcp --client claude
antigravity-bridge install-mcp --client cursor
antigravity-bridge install-mcp --client opencode
```

随时可以只卸载本服务配置：`antigravity-bridge uninstall-mcp --client codex`。

## 常用示例

```bash
antigravity-bridge running
antigravity-bridge tail <conversation_id> --limit 6
antigravity-bridge send <conversation_id> "测试已全部通过，可以继续下一步。" --sender codex
antigravity-bridge send <conversation_id> "请继续执行第二步" --as-user
```

## 常见问题排查

| 现象 | 常见原因 | 解决方法 |
| :--- | :--- | :--- |
| `command not found` | uv tool 目录不在 `PATH` | 执行 `uv tool update-shell` 并重开终端 |
| `status=unreachable` | 未安装 Sidecar 或未重启 Antigravity | 执行 `antigravity-bridge install-sidecar`，启用后重启 Antigravity |
| `status=degraded` | 手动独立启动了 Sidecar 而非由 Antigravity 拉起 | 退出手动进程，由 Antigravity 启动以注入 `ANTIGRAVITY_LS_ADDRESS`/`ANTIGRAVITY_CSRF_TOKEN` |
| `socket_path_length_ok=False` | macOS Unix Socket 路径超过 104 字节 | 执行 `antigravity-bridge config set socket_path /tmp/agb.sock` 并重跑 `install-sidecar` |

## 配套项目

| 需求 | 安装 |
| :--- | :--- |
| 从 Codex / Claude Code / Cursor / OpenCode 查看并给 Antigravity 发消息 | `antigravity-bridge` |
| 从 Antigravity（或任意 MCP 客户端）把深度推理任务委派给本地 `codex` CLI | [`astra-subagent`](https://github.com/Zhenqiang-Weng/astra-subagent) |

## 高级配置

优先级：**CLI 参数 > 环境变量 > `~/.config/antigravity-bridge/config.json` > 内置默认**。IPC 超时默认 `null`（不设强杀超时上限）。

```bash
antigravity-bridge config init
antigravity-bridge config show
antigravity-bridge config set default_sender codex
antigravity-bridge config keys
```

## 在 Glama 上浏览与测试

访问 [Glama MCP 服务器页面](https://glama.ai/mcp/servers/Zhenqiang-Weng/antigravity-bridge) 即可：

- 浏览全部工具定义并查看质量评分
- 使用 [MCP Inspector](https://glama.ai/mcp/inspector) 在线检查工具结构

## 开源协议

[MIT](LICENSE)
