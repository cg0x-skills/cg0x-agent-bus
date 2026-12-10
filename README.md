<div align="center">

# Agent Bus

轻量、异步、本地优先的多宿主 AI Agent 任务总线

![Version](https://img.shields.io/badge/version-v4.9-blue?style=flat-square)
![Python](https://img.shields.io/badge/python-3.9+-3776AB?style=flat-square&logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-0-2ea44f?style=flat-square)
[![License](https://img.shields.io/badge/license-Apache--2.0-orange?style=flat-square)](LICENSE)

</div>

---

## 快速部署

前置条件：**Python 3.9+**、**Git**。

**1. 安装并建立主节点**（发给主端 Agent）

```text
请帮我安装 https://github.com/cg0x-skills/cg0x-agent-bus.git 这个技能，并建立 Agent Bus 主节点（Master Node）与置顶收件箱。
```

**2. 生成入网邀请**（发给主端 Agent）

```text
请通过 Agent Bus 为 <worker_id> 生成一条一次性入网邀请，并等待对方接通。
```

**3. 接入工作节点**：把第 2 步生成的邀请原文发给工作端 Agent，按提示确认安装与可接单目录，双方显示 `connected` 即连通（新节点默认生成一机一密签名升级密钥，支持 `--no-auto-upgrade` 关闭）。

**4. 日常派单**：置顶 `📮 Agent Bus Inbox` 只守信不讨论业务；在普通或项目聊天里用自然语言派单即可，例如：

```text
请通过 Agent Bus 让 reviewer 核对一下 demo 项目的文档，完成后回复给我。
```

---

## 两种工作场景与两种派发模式

### 两种工作场景

- **纯本地（`local-dir`）**：同机共享目录队列，免服务端、免端口、免 `hub.token`。
- **跨设备（`http-hub`）**：HTTPS Hub 或 SSH 隧道，需共享 `hub.token` 与一次入网配对。

### 两种派发模式

**1. 满血模式（GUI 传达室）**

![Full GUI Mode Architecture Diagram](https://raw.githubusercontent.com/cg0x-skills/cg0x-agent-bus/docs-assets/arch-gui.jpg)

**2. 无头模式（后台 `OS daemon`）**

![Headless CLI Mode Architecture Diagram](https://raw.githubusercontent.com/cg0x-skills/cg0x-agent-bus/docs-assets/arch-headless.jpg)

### 各 Harness 适配情况

核心解决两个问题：
1. **规范传交**：精确传达任务描述，超长文本与大任务包通过制品引用交接。
2. **自动闭环**：按宿主能力提供从手工半自动到全自动的派发与验收。

| Harness 产品 | 适合角色 | 可解决的问题 |
| --- | --- | --- |
| **Antigravity Desktop** | `Master` / `Worker` | **问题 1 + 问题 2（全自动 GUI）**：建聊置顶、后台 `watch` 唤醒、跨聊派发与验收 |
| **Codex Desktop** | `Worker` / `Master` | **问题 1 + 问题 2（阻塞式 GUI）**：置顶 `watch` 守信、按项目建聊与本地确认 |
| **Grokbot Desktop** | `Master` / `Worker` | **问题 1 + 问题 2（全自动 GUI）**：建聊、跨聊派发与验收；配 Webhook 门铃实现空闲 0 token 秒醒 |
| **Claude Desktop**（没测过） | `Master` / `Worker`（待验证） | 桌面端交互能力尚待实测（无头执行见下方 **Claude Code CLI**） |
| **Codex CLI (`codex`)** | `Worker`（后台） | **问题 1 + 问题 2（全自动无头）**：OS `daemon` 直拉无头进程、红线 `blocked` 与回执 |
| **Claude Code CLI (`claude`)** | `Worker`（后台） | **问题 1 + 问题 2（全自动无头）**：OS `daemon` 校验原生二进制并回收回执 |
| **CodeBuddy Code CLI (`codebuddy`)** | `Worker`（后台） | **问题 1 + 问题 2（全自动无头）**：原生 `workbuddy` 适配器直连无头执行与红线拦截 |
| **WorkBuddy Desktop 5.x** | `Master` / 手工 `Worker` | **问题 1 + 手工闭环**：规范传交与手工 `poll`；需全自动收单请换用 **CodeBuddy CLI** |
| **DeepSeek Harness Desktop** | 手工 / CLI `Worker` | **问题 1**（桌面手工 `poll`）；配好 `DEEPSEEK_API_KEY` 改走无头 CLI `daemon` 可解 **问题 2** |
| **Kimi / ZCode** | 手工 `Worker` | **问题 1**：规范任务描述、产物传交与手工 `poll` 回执 |

> 不确定当前宿主档位？直接让 Agent 运行 `harness-check` 即可。

---

## 延伸文档

- 工作流与安全边界：[SKILL.md](SKILL.md)
- 信封协议、跨机入网与升级：[references/protocol.md](references/protocol.md)
- 宿主 CLI 绑定与权限：[references/harness-adapters.md](references/harness-adapters.md)
- 离线单元测试：[tests/test_bus.py](tests/test_bus.py)
- 开源协议：[Apache License 2.0](LICENSE)（`v4.9`，欢迎自由演化）
