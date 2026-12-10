<div align="center">

# Agent Bus

轻量、异步、本地优先的多宿主 AI Agent 任务总线

![Version](https://img.shields.io/badge/version-v4.7-blue?style=flat-square)
![Python](https://img.shields.io/badge/python-3.9+-3776AB?style=flat-square&logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-0-2ea44f?style=flat-square)
[![License](https://img.shields.io/badge/license-Apache--2.0-orange?style=flat-square)](LICENSE)

</div>

---

## 快速部署

前置条件：**Python 3.9+**、**Git**（macOS / Linux 请将命令中的 `python` 替换为 `python3`）。全程无需手改配置文件，**4 步即可跑通**：

**1. 安装技能并建立主节点（`Master Node`）**：克隆仓库（支持技能加载的客户端直接读取仓库根目录 `SKILL.md`）：

```sh
git clone https://github.com/cg0x-skills/cg0x-agent-bus.git
cd cg0x-agent-bus
python -I -B -X utf8 scripts/bus.py --help
```

然后向主端 Agent 发送指令完成建站（同机默认直连共享目录，跨设备引导配置 Hub / 隧道）：

```text
请根据 cg0x-agent-bus 的 SKILL.md 帮我建立 Agent Bus 主节点（Master Node）与置顶收件箱。
```

**2. 生成入网邀请**：让主端 Agent 为待接入的工作端签发一次性邀请。复制发给主端：

```text
请通过 Agent Bus 为 <worker_id> 生成一条一次性入网邀请，并等待对方接通。
```

**3. 接入工作节点（`Worker Node`）**：把第 2 步生成的**完整邀请原文**直接复制发给工作端 Agent，它会自动校验指纹、安装技能、完成 `connected` 双向握手，并引导你勾选允许接单的工作目录。

**4. 日常对话派单**：置顶 `📮 Agent Bus Inbox` 只用于等信与转交；平时在普通或项目聊天里直接用自然语言说清**“用 Agent Bus + 派给谁 + 哪个项目 + 做什么”**即可，例如：

```text
请通过 Agent Bus 让 reviewer 核对一下 demo 项目的文档，完成后回复给我。
```

可选离线自测（零网络、零模型调用）：

```sh
python -B -X utf8 tests/test_bus.py
```

---

## 两种工作场景与两种派发模式

### 两种工作场景

- **纯本地**：同机多宿主协作默认使用 `local-dir`（共享目录队列）。无需服务端、无需端口、无需 `hub.token`，也无需额外网络握手，两边站点指向同一目录即可互通。
- **跨设备**：跨机协作（如 Windows ↔ macOS）使用 `http-hub`（HTTPS Hub 或 SSH 隧道）。需要共享 `hub.token`（本地通过 `transport.token_file` 引用私有文件），并通过一次点名配对握手确认接入。

### 两种派发模式

**1. 满血模式（GUI 传达室分发）**

![Full GUI Mode Architecture Diagram](https://raw.githubusercontent.com/cg0x-skills/cg0x-agent-bus/docs-assets/arch-gui.jpg)

**2. 无头模式（后台 `OS daemon` 替代传达室）**

![Headless CLI Mode Architecture Diagram](https://raw.githubusercontent.com/cg0x-skills/cg0x-agent-bus/docs-assets/arch-headless.jpg)

### 各 Harness 适配情况

本质上，这个 Skill 重点解决两个实际问题：
1. **任务精准描述与大任务文件包的自动传交**（统一工单信封、线程血缘与产物引用交接）；
2. **根据 Harness 自身能力，实现从半自动到全自动的任务派发与验收闭环**。

| Harness 产品 | 适合充当的角色 | 可解决的核心问题 |
| --- | --- | --- |
| **Antigravity Desktop** | `Master Node` / `Worker Node` | **问题 1 + 问题 2（全自动 GUI）**：支持程序化建聊置顶、后台 `watch` 唤醒、跨聊派发与自动验收回收 |
| **Codex Desktop** | `Worker Node` / `Master Node` | **问题 1 + 问题 2（长阻塞 GUI）**：支持独立置顶 `watch` 守信与按项目建聊执行，建聊与敏感操作保留本地确认 |
| **Codex CLI (`codex`)** | `Worker Node`（纯后台） | **问题 1 + 问题 2（全自动无头）**：OS `daemon` 直接拉起无头进程完成执行、红线拦截（`blocked`）与自动回执 |
| **Claude Code CLI (`claude`)** | `Worker Node`（纯后台） | **问题 1 + 问题 2（全自动无头）**：OS `daemon` 校验原生二进制并提取结构化回执（注：Claude 桌面端 UI 尚未实测） |
| **CodeBuddy Code CLI (`codebuddy`)** | `Worker Node`（纯后台） | **问题 1 + 问题 2（全自动无头）**：v4.7 原生 `workbuddy` 适配器直连无头执行，红线原地停下报 `blocked` |
| **WorkBuddy Desktop 5.x** | `Master`（发单） / 轻量 `Worker` | **完整解决问题 1 + 手工半自动闭环**：可精准收发工单描述、文件包与手工 `poll` 领单回报；如需全自动收单可切换 **CodeBuddy CLI** |
| **DeepSeek Harness Desktop (0.2.1.0)** | 轻量 `Worker` / CLI `Worker` | **完整解决问题 1**：桌面端可做按需手工 `poll` 交接与汇报；配好 `DEEPSEEK_API_KEY` 改走原生无头 CLI `daemon` 可同时解决 **问题 2** |
| **Kimi / ZCode** | 轻量 `Worker` / 人工交接 | **完整解决问题 1**：支持规范的任务描述、产物传交与手工 `poll` 领单回执 |

现场自检当前宿主能力档位：

```sh
python -I -B -X utf8 scripts/bus.py --config CONFIG harness-check --harness workbuddy
```

---

## 延伸文档

- 工作流与六类高风险动作约束：[SKILL.md](SKILL.md)
- 信封协议、跨机入网与升级机制：[references/protocol.md](references/protocol.md)
- 宿主 CLI 绑定与权限配置：[references/harness-adapters.md](references/harness-adapters.md)
- 开源协议：[Apache License 2.0](LICENSE)（`v4.7 阶段性封板原型`，欢迎自由裁剪与演化）
