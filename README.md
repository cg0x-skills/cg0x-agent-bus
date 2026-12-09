# Agent Bus（`cg0x-agent-bus`）

> 轻量、异步、本地优先的多宿主 AI Agent 任务总线。让任意项目聊天把任务交给另一台设备或另一款客户端里的已登记 Agent，并在原对话线程收回 `done`、`answer` 或带高危红线说明的 `blocked` 回执。每台设备独立保管自己的凭据、工作目录与执行权限。

```mermaid
flowchart LR
  S["Master Sender (项目/日常聊天)"] -->|"bus.py send --wait-reply"| H["Transport: local-dir / HTTPS Hub / SSH Tunnel"]
  H -->|"watch / poll / OS daemon"| M["Worker Mailroom 或 Native CLI Adapter"]
  M -->|"dispatch 到授权 workspace"| E["Worker Executor (独立项目会话 / 无头进程)"]
  E -->|"done / answer / blocked (--reply-to 原单)"| H
  H -->|"回执直达原派单线程"| S
```

---

## 一、`hub.token` 什么时候需要？（传输安全模型）

先把最核心的传输鉴权边界说清楚：**`local-dir` 模式完全零密钥、零服务端、零端口**。是否需要 `hub.token` 取决于你的传输形态：

| 部署场景 | 传输类型 (`transport.type`) | 是否需要 `hub.token` | 说明与密钥存放 |
| --- | --- | --- | --- |
| **同机多宿主 / 多客户端协作**（默认推荐） | `local-dir`（共享目录队列） | **不需要** | 直接依托本机共享目录读写与 SQLite 本地账本完成投递、防重与回执归档，无网络端口、无守护进程、无密钥。 |
| **同机多窗口实时 HTTP 看板或 Hub** | `http-hub`（`127.0.0.1` 回环） | **本机自动生成（无需跨机分发）** | `setup` 可生成回环静态配置与本地随机密钥文件，仅限本机回环访问；日常同机轻量协作优先直接用 `local-dir`。 |
| **跨设备协作**（Windows / macOS / 云主机） | `http-hub`（可信 HTTPS Hub 或 SSH 隧道映射 `127.0.0.1:<PORT>`） | **需要（共享组密钥）** | 由管理员或建站端持有并在入网时通过私密渠道下发；各节点将密钥写入本机私有文件，通过 `transport.token_file` 引用（禁止写进公开仓库或聊天消息）。 |

> 密钥安全边界：共享 `hub.token` 证明 HTTP 请求来自该信任组，因此组内持钥者可在网络层声明任意发件人身份。高风险写入、跨区授权与红线审批仍依赖**各接收端本机的 `projects` / `workspace_scope` 白名单与安全拦截**。

---

## 二、满血状态能力全景

当主节点（Coordinator）与工作节点（Worker）均以完整能力接入时，`cg0x-agent-bus` 提供以下完整能力闭环：

1. **跨宿主、跨设备异步工单总线**：
   - 使用统一的标准库 Python CLI（`scripts/bus.py`）与精简 `SKILL.md` 协议，打破 IDE、桌面端与 CLI 工具之间的墙。
   - **一次命令发单并阻塞等回执**：Sender 调用 `send ... --wait-reply` 默认最长等待 8 小时（上限 24 小时），内部仅做只读 `history` 轮询；收到 `blocked` 时人工介入处理后直接用 `wait-reply --reply-to TASK_ID --after-id BLOCKED_ID` 续等，无需重发任务。
2. **线程血缘与防环状态机**：
   - 每条任务绑定唯一 `message_id` 与 `thread_id`，`send --reply-to` 与 `--rework-of` 自动从本机原信继承 `--project` 与收件人。
   - 内置 `hop` / `max_hops` 跳数边界、`distinct_fields` 严格 JSON 信封校验、16 KiB 短消息门限（超长产物通过离线传递或私有 Artifact Ref 交接），以及 `park` / `held list` / `held retry` / `held discard` 暂存重试队列。
3. **传达室（Mailroom）+ 执行会话（Executor）角色分权**：
   - 置顶独立 **📮 Agent Bus Inbox** 专职守信（`watch --interval 5`）、分拣、派发与 `ack ID --handoff-receipt RECEIPT` 归档，严禁在 Inbox 中混入具体业务上下文。
   - Executor 在明确登记的授权工作区中接收独立项目聊天或无头进程，新任务自动创建独立项目聊天，同线程返工优先复用原承接聊天。
   - 支持精确别名直投、模糊别名 `dispatch --target-project ALIAS` 转投、授权时 `--create-project` 新建工程，以及未绑定专项时的 `_general` 通用任务池。
4. **零信任盲入 / 点名入网与自愈运维**：
   - 支持点名预批一次性邀请：内含 SHA-256 树指纹校验、TTL 有效期与原子回退，`invite claim` 支持 `--ssh-host` 自动渲染平台常驻隧道模板并完成 `report` → `pong` 双向握手验证（双方显示 `connected`）。
   - 提供 `doctor` 本机体检、`board` JSON 工单与活跃心跳、`dashboard --open` 本地只读回环看板、`dashboard --snapshot` 离线 HTML 快照、`tunnel status` 隧道状态检查，以及 `inbox heal --harness antigravity` 孤立监听恢复。
   - 支持基于独立审核与 SHA-256 校验包的可回滚 `skill upgrade`；工作节点默认关闭协调端自升级（`allow_coordinator_skill_upgrade: false`），显式开启并在本机配置中登记经独立核验的 `coordinator_skill_upgrade_grant`（含原信 `envelope_sha256`、`artifact_ref`、制品 `sha256`、基线 `installed_tree_sha256`、`install_dir` 及 `upgrade-artifacts/<artifact_ref>.zip` 暂存包）后，可由受控更新器完成经 `_general` 下发的 `skill-upgrade` 并自动回报 `done`；缺少本机授权或任一摘要不符时仍转项目内人工确认（六类高危操作红线完整保留）。
5. **原生无头 CLI 后台守信（OS `daemon`）与原生红线保护**：
   - 对已验证的原生 CLI（`codex`、`claude`、`workbuddy` 即 CodeBuddy CLI），可直接运行后台 `daemon`：空闲仅轮询，来单后在授权目录内拉起受控原生子进程并自动回收结构化回执回传 Sender。
   - 全链路内置六类保护效果枚举（`git-push`、`delete-data`、`external-send`、`credentials`、`funds`、`outside-workspace`）：未获本地确认前必须原地停下，向发件人/协调者回报 `blocked` 及对应 `safety_effect`。

---

## 三、不同 Worker 宿主的适配与功能降级矩阵

不同 AI 宿主在“创建/置顶会话、跨聊天转交、命令退出自动唤醒、终端最长阻塞时间、原生无头 CLI”五个底层能力上差异明显。`cg0x-agent-bus` 会通过 `harness-check` 如实判定宿主档位，缺失的宿主能力会按明确边界平滑降级，不会强行模拟不可靠的后台唤醒：

| 宿主（Harness） | 能力档位 | 可用全套功能 | 会消失 / 降级的能力与表现 | 推荐接入模式 |
| --- | --- | --- | --- | --- |
| **Antigravity Desktop** | **满血 GUI 协调 + 工作节点** | 程序化建聊、置顶默认 Inbox 标题、命令退出自动唤醒聊天、孤立 Inbox 一键恢复（`inbox heal`） | 当作纯无头执行时，亦可将具体项目绑定外部 CLI 适配器 | Headed 置顶 Inbox（后台 `watch` 退出唤醒） |
| **Codex Desktop + Codex CLI (`codex`)** | **满血工作节点（GUI / 无头双修）** | 独立置顶 Inbox 阻塞 `watch`；按项目建聊分派；搭配原生 `codex` CLI 可用 `exec`/`queue` 无头自动执行与沙箱隔离 | Desktop GUI 新建项目聊天与高危动作仍保留本机确认提示；部分宿主终端需要显式长阻塞等待而非短超时退出 | GUI 长阻塞 `watch` 或 OS `daemon`（`codex` CLI） |
| **Claude Code CLI (`claude` / `claude.exe`)** | **原生无头全自动执行 (`headless-auto`)** | 验收原生 PE/Mach-O 后直接走 OS `daemon`；`dontAsk` 权限模式 + 本地配置文件内 `settings` 授权 + `--json-schema` 强结构化回执；撞六类红线自动转 `blocked` | 无独立 GUI Inbox 侧边栏窗口；无法在桌面侧边栏里人工“看着挑项目”，由已配置 `projects` 与 `harness-check` 验收范围决定接单边界 | 原生 OS `daemon`（Windows `.exe` / macOS 真实 `realpath` 二进制） |
| **CodeBuddy Code CLI (`codebuddy` / `codebuddy.exe`)** | **原生无头全自动执行 (`headless-auto`)** | 原生 `workbuddy` CLI 适配器；支持隔离 `TEMP` 原生探针校验、`--permission-mode dontAsk`、`--settings` 配置目录授权与结构化 JSON 数组回执解析，`done`/`blocked` 自动上行 | 无常驻 Desktop GUI 传达室；需先通过 `codebuddy` 独立登录认证并配置站点内白名单工具权限 | 原生 OS `daemon`（`adapter.type = "workbuddy"`） |
| **WorkBuddy Desktop 5.x** | **守信半自动 (`watch-manual`)** | 正常发单、手动执行 `poll` 领单、在当前聊天直接执行并按 `--reply-to` 回报。成功交接后用 `ack ID --handoff-receipt RECEIPT` 归档，弃件才用 `--discard` | **桌面端降级项**：无程序化建聊、无置顶 API、无跨聊天投递工具；终端默认超时 120 秒、硬上限 600 秒，且后台进程退出不能可靠唤醒已结束对话。**无法维持 7×24 常驻 GUI Inbox** | 桌面发单 / 按需手动 `poll`；需要无人值守自动收单时改用 CodeBuddy CLI 跑 OS `daemon` |
| **DeepSeek Harness Desktop (0.2.1.0)** | **手动 / CLI 双轨 (`watch-manual` → OS `daemon`)** | 桌面版可按需 `poll` 与发单；配置 `DEEPSEEK_API_KEY` 并在本地验证 Windows `DeepSeek Harness.exe` + `app.asar` 指纹后支持原生 OS `daemon` | 桌面 GUI 缺少跨聊天派单与建聊置顶，循环输出约每 10 分钟唤醒一次模型并消耗 token，**禁用作常驻带头 Inbox** | 按需手动 `poll`，或配好凭据运行 OS `daemon` |
| **Kimi / ZCode** | **手动接单 (`watch-manual`)** | 可通过 Inbox 手动 `poll` 收单与手工回报 | Kimi Work 侧重幻灯片与群聊工具；ZCode 无头 CLI 尚待验证。两者均缺少内置一键自动化无头适配器，需手工接单或自配项目桥接 | 手动 `poll` / 外部人工交接 |

> 自检方法：随时在任意机器执行 `python -I -B -X utf8 scripts/bus.py --config CONFIG harness-check --harness workbuddy`（将末项替换为 `claude` / `codex` / `antigravity` / `deepseek-harness` / `kimi` / `zcode`），即可现场看到当前机器的 `mode`、`cli_status` 与 `binding_status`。

---

## 四、对比主流多 Agent 方案的差异与设计优势

市面上大多数多 Agent 方案聚焦“单框架内编排角色”或“中心化网关代理”，而 `cg0x-agent-bus` 解决的是**跨厂商客户端、跨操作系统、以本地用户主权为中心的多工具协作**问题：

| 对比维度 | 编排框架（AutoGen / CrewAI / LangGraph 等） | 重型代理网关 / 全互联协议（A2A / MCP Agent Mail / 常驻代理总线） | 多 Agent 共享上下文群聊 | **`cg0x-agent-bus` 设计取舍** |
| --- | --- | --- | --- | --- |
| **运行依赖与体积** | 强绑定 Python/Node 运行时与整套 SDK、状态图依赖 | 需部署网关服务端、鉴权中心及各宿主 MCP/SDK 插件 | 依赖同一套平台内多角色编排运行时 | **纯 Python 3.9+ 标准库零三方依赖**，完整技能包仅 13 个文件；同机免配置直接用 |
| **异构宿主兼容性** | 各智能体运行在同一进程/框架调用栈内 | 要求接入端支持统一 MCP/Agent Card 协议 | 通常局限于同一厂商产品内部 | **CLI + 百行精简 `SKILL.md` 通用接口**：Antigravity、Codex、Claude Code、CodeBuddy、WorkBuddy Desktop 混编互通，各自保留原生计费与模型 |
| **上下文与 Token 成本** | 流程状态随框架图传递，往往需重新适配提示词 | 常驻代理持续保活、拉取长事件流 | 所有 Agent 共享整条长历史，上下文极速膨胀且互相污染 | **工单异步通信 + 按项目独立会话 + 结果摘要回报**：待机期由零成本 `watch`/`daemon` 轮询承担，不唤醒大模型 |
| **权限与高危防线** | 工具函数通常集中配置，较难区分跨端人为确认边界 | 多围绕网络鉴权（OAuth/JWT），对接收端本机目录隔离较弱 | 共用会话环境易导致高危指令误触发 | **接收端主权优先**：本机项目白名单 + 只读/实施操作分级 + 原生态工具授权 + 六类红线原地 `blocked` 回传审批 |
| **降级诚实度与容错** | 假设全部节点同构在线 | 要求节点长连接在线、依赖心跳重连 | 一处阻塞易拖垮整条群聊链路 | **承认宿主差异**：桌面缺少跨聊能力就降级 `watch-manual`；支持 HTTP Hub 断网自动退避重连，支持离线快照排查 |

一句话总结我们的核心思路：**用最克制的邮件总线协议，把调度权和工具主权还给各客户端本机，只在大模型真正需要思考或授权时才唤醒它。**

---

## 五、3 分钟快速上手

需要 Python 3.9 及以上版本和 Git。打开终端执行：

```sh
git clone https://github.com/cg0x-skills/cg0x-agent-bus.git
cd cg0x-agent-bus
python -I -B -X utf8 scripts/bus.py --help
python -I -B -X utf8 scripts/bus.py setup
```

> macOS 或 Linux 请将示例中的 `python` 替换为 `python3`。支持加载技能目录的 AI 宿主也可直接加载仓库根目录的 `SKILL.md`，在对话中说明“帮我建立 Agent Bus 收件箱”。

### 收发室铁律与标准派单句

> **永远不要在置顶的 📮 Agent Bus Inbox 中下达项目指令或讨论业务，改名后也一样。**
> 它专职守信与转交；请始终在日常聊天或项目聊天里使用下面这句模板发起派单：

```text
请通过 Agent Bus 向 <agent_id> 下发 <项目别名> 的任务：<具体要求>，完成后通过 Bus 回复 done。
```

### 按角色快速配置要点

1. **同机多宿主建站（免密钥）**：运行 `setup` 选择 `local-dir` 共享目录、设置本机 `identity` 与角色即可；随后通过 `workspace suggest` 和 `workspace scope ... --apply` 勾选允许接收任务的项目根目录（默认包含只读 `review` 与仓内 `implement`）。
2. **跨设备点名入网（需私密渠道传递入网参数）**：
   - Master 开启预批策略为指定身份签发一次性邀请，生成受校验码与 TTL 保护的入网包裹；
   - Worker 预览后在操作员确认下安装并认领；经 SSH 隧道连接时可带 `--ssh-host HOST`，等待双方同时返回 `connected`；
   - 将跨设备共享密钥独立存放在本机私有文件中，在配置中通过 `transport.token_file` 引用。
3. **绑定原生无头 CLI（Claude Code / CodeBuddy CLI / Codex CLI）**：
   - 先用 `harness-check --harness <NAME>` 确认环境处于候选可绑定状态，按指导核对原生可执行文件（Windows 仅限原生 `.exe`，macOS 须先 `realpath` 解析真实二进制，不绑定脚本包装器与符号链接）；
   - 在站点配置的 `harness_checks.<NAME>` 中登记已独立核验的 `executable`、`sha256` 与 `help_sha256` 指纹，并用 `harness-check --harness <NAME> --project ALIAS` 验证原生就绪与验收状态；
   - 在目标项目的 `adapter` 中配置 `type`（`"claude"` / `"workbuddy"` / `"codex"`）、`executable` 与站点配置目录内的只读/最小权限 `settings` 文件；
   - 若使用 `workbuddy`（CodeBuddy CLI），请确认原生 `codebuddy` 已完成账号登录，并在站点授权的 `--settings` JSON 中写入显式工具白名单（例如 `{"permissions": {"allow": ["Bash", "Read", "Glob", "Grep"]}}`）。

---

## 六、常用命令速查

所有子命令前均可加 `--config FILE` 指定站点配置：

```sh
# 1. 发送工单并等待回执（默认等 8 小时，无需模型轮询）
python -I -B -X utf8 scripts/bus.py --config CONFIG send --to reviewer --project demo --operation review --body "核对项目文档" --wait-reply

# 2. 收到 blocked 并在本地/目标端授权处理后，直接从该阻塞回执继续等待
python -I -B -X utf8 scripts/bus.py --config CONFIG wait-reply --reply-to TASK_ID --after-id BLOCKED_ID

# 3. 节点健康与宿主适配器验收检查
python -I -B -X utf8 scripts/bus.py --config CONFIG doctor
python -I -B -X utf8 scripts/bus.py --config CONFIG harness-check --harness workbuddy --project demo

# 4. 收件箱监听与后台无头守护（同一站点仅运行一个消费者）
python -I -B -X utf8 scripts/bus.py --config CONFIG watch --interval 5
python -I -B -X utf8 scripts/bus.py --config CONFIG daemon --interval 5

# 5. 工单看板与离线 HTML 快照（快照包含消息正文，请按敏感度保管）
python -I -B -X utf8 scripts/bus.py --config CONFIG board
python -I -B -X utf8 scripts/bus.py --config CONFIG dashboard --open
python -I -B -X utf8 scripts/bus.py --config CONFIG dashboard --snapshot board.html
```

---

## 七、延伸阅读与离线测试

- 完整通信信封、传输恢复、暂存队列与升级机制：[协议规范 (`references/protocol.md`)](references/protocol.md)
- 各宿主 CLI 绑定规则、权限模型与适配器参数参考：[宿主适配指南 (`references/harness-adapters.md`)](references/harness-adapters.md)
- 收发室工作流与六类高风险动作约束：[技能定义 (`SKILL.md`)](SKILL.md)

在仓库根目录执行完整离线单元测试（零网络、零外部 LLM 调用）：

```sh
python -B -X utf8 tests/test_bus.py
```

按 [Apache License 2.0](LICENSE) 分发。
