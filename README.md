# Agent Bus（`cg0x-agent-bus`）

> **面向普通人的轻量、异步、本地优先多宿主 AI Agent 任务总线。**
>
> **先说定位：** 这个项目重在展示一套清晰、克制、能跑通的多客户端协作思路与参考原型——它的设计思路和边界取舍就是核心本身。全套技能包仅由 13 个零第三方依赖文件构成（包含 8 个 Python 模块及配套规范、模板与单测），你可以直接拿来连接日常工具，也可以基于这个版本随意裁剪、魔改或演化成任何你想要的形态。

```mermaid
flowchart LR
  S["Master Sender (项目/日常聊天)"] -->|"bus.py send --wait-reply"| H["Transport: local-dir / HTTPS Hub / SSH Tunnel"]
  H -->|"watch / poll / OS daemon"| M["Worker Mailroom 或 Native CLI Adapter"]
  M -->|"dispatch 到授权 workspace"| E["Worker Executor (独立项目会话 / 无头进程)"]
  E -->|"done / answer / blocked (--reply-to 原单)"| H
  H -->|"回执直达原派单线程"| S
```

---

## 一、为什么需要多 Agent 协作？

剥离掉概念包装，多 Agent 协作在现实工作里本质上解决**两件事**：**信息传递** + **自动化**。缺少自动化的“协作”，就只剩下一块带格式的高级剪贴板；把这两件事真正连起来，你就能在日常使用中拿到六项实实在在的收益：

1. **模型与宿主各有所长**：让擅长规划、架构拆解、审美判断和人类沟通的模型坐在主入口统领全局，把改代码、跑测试、翻仓库、执行脚本交给擅长干活的执行端。
2. **后台全自动实施与交付**：人类只和自己的主聊天框对话，任务发出去以后由执行端在后台独立跑完并返回回执，减少在不同客户端和窗口之间来回切换、手动复制粘贴的打断。
3. **打通跨设备环境壁垒**：当主节点和执行节点分处不同机器（例如 Windows 主力机 ↔ macOS 工作机、本地主机 ↔ 远端计算节点），通过总线就能把指令与产物准确送到有对应硬件、操作系统、编译环境或服务登录态的机器上自动执行。
4. **上下文隔离与真正并行**：大任务拆成多条互不干扰的工单，把成百上千行的试错日志、全量单测和排查过程消化在执行端自己的工作区与上下文里，主聊天只收回精炼结果与产物引用，保证主会话思路清爽且支持多路并行推进。
5. **模型成本与额度路由**：把高价强推理模型留给关键决策与独立验收，把耗时、机械、大吞吐的巡检或常规改造路由给包月额度更宽裕的客户端或更经济的无头模型。
6. **职责分离与安全审计闭环**：天然形成“主节点出方案 + 执行节点实施 + 独立复核 + 高危红线暂停人工拍板”的小团队结构——涉及 `git-push`、删库、外发、凭据、资金或越界写入时原地停下报 `blocked`，人为确认只留在真正高危的一步。

---

## 二、我用的 Harness 适配到什么程度？（完整对照表与用法说明）

不同 AI 客户端在“程序化创建/置顶会话、跨聊天转交、命令退出自动唤醒、终端最长阻塞时间、原生无头 CLI”上的能力差距很大。`cg0x-agent-bus` **如实承认这些差异**，不同宿主会对应到不同接入方式：

| 宿主与形态 | 适配档位 | 空闲期有没有 0-token Python 常驻？ | 来信后如何触发执行？ | 实际可用能力与功能降级说明 | 普通用户推荐用法 |
| --- | --- | --- | --- | --- | --- |
| **Antigravity Desktop** | **满血 GUI 协调 + 工作节点** | **有**（后台 `watch`） | `watch` 收到信后打印 JSON 并退出，宿主捕获退出通知**自动唤醒**置顶 Inbox 会话，再自动转交到项目聊 | 支持程序化建聊、置顶、跨聊转交与 `inbox heal` 恢复；同时胜任主节点与工作节点 | 开一个独立置顶 **📮 Agent Bus Inbox** 长期自动收单、派单 |
| **Codex Desktop** | **满血 GUI 工作节点（阻塞式）** | **有**（长阻塞 `watch`） | 会话阻塞在终端 `watch` 调用中（空闲 0 token）；来信退出后当前回合自然醒来，派发并新建项目聊 | 支持独立置顶 Inbox 与按项目建聊；建聊与跨工作区敏感操作会保留本机确认提示，需确保终端保持阻塞等待 | 开独立置顶 **📮 Agent Bus Inbox** 长期阻塞值守（也适合写代码执行端） |
| **Codex CLI (`codex`)** | **原生无头全自动 (`headless-auto`)** | **有**（OS 后台 `daemon`） | `daemon` 收信后拉起 `codex` 无头运行（`exec` 直接返回结构化回执；`queue` 先确认入队，结果待承接会话落盘后再转发），完全不用打开聊天 UI | 无侧边栏与置顶窗口；通过沙箱参数（`read-only` / `workspace-write`）或独立 `queue` 线程约束能力边界 | 适合在常驻机或无显示器环境跑纯后台无人值守执行 |
| **Claude Code CLI (`claude` / `claude.exe`)** | **原生无头全自动 (`headless-auto`)** | **有**（OS 后台 `daemon`） | `daemon` 收信后通过 `dontAsk` 权限模式与 `--json-schema` 拉起原生可执行文件并收回 `structured_output` | 无侧边栏与人工目视分拣窗口；仅接已配置并验收通过的项目（注：Claude 桌面版 UI 目前尚未做专项适配实测） | 验收原生可执行文件（`.exe` / `realpath` 真实二进制）后跑 OS `daemon` 全自动接单 |
| **CodeBuddy Code CLI (`codebuddy` / `codebuddy.exe`)** | **原生无头全自动 (`headless-auto`)** | **有**（OS 后台 `daemon`） | v4.7 原生 `workbuddy` 适配器：隔离 `TEMP` 校验通过后，`daemon` 拉起 `codebuddy` 并解析 JSON 数组回执，遇到红线正常报 `blocked` | 无常驻桌面侧边栏；须先独立完成 `codebuddy` 登录认证，并在站点目录内的 `--settings` JSON 中写明工具白名单 | 当你需要让腾讯云 WorkBuddy/CodeBuddy 真正做到无人值守全自动接单时，**请用这一形态** |
| **WorkBuddy Desktop 5.x** | **守信半自动 (`watch-manual`)** | **无**（无法常驻） | **叫不醒已结束的桌面聊天**，退化为需要人在桌面窗口里手工触发一次 `bus.py poll` 领单 | **功能降级明显**：缺少程序化建聊、置顶与跨聊投递工具；终端单次最长 600 秒（默认 120 秒），且后台退出不能唤醒旧对话，只能当前会话原地处理。因为依赖手工触发，丢失了“自动化”一半的价值 | 仅建议用来**顺手发单**或极偶尔应急手工 `poll`；真想自动接单请切上面的 **CodeBuddy CLI + OS `daemon`** |
| **DeepSeek Harness Desktop (0.2.1.0) / 原生无头 CLI** | **手动 / 无头 CLI 双轨** | 桌面版 **无** / CLI 版 **有** | 桌面版退化为手工 `poll`；配好 `DEEPSEEK_API_KEY` 与原生校验后，改由后台 `daemon` 直接拉起无头 CLI 自动执行 | 桌面版缺少跨聊派单与建聊置顶，且后台输出循环约每 10 分钟唤醒一次模型空烧 token，**禁用作常驻带头 Inbox** | **不要用桌面版挂常驻 Inbox**；要自动执行直接配好 `DEEPSEEK_API_KEY` 走 OS `daemon` |
| **Kimi / ZCode** | **手动接单 (`watch-manual`)** | **无**（默认手工模式） | 手工 `poll` 取信，人工或自配项目桥接处理 | Kimi Work 偏幻灯片与群聊工具（Kimi Code CLI 支持流式非交互但尚待一键集成）；ZCode 仅核实桌面技能导入，无头接口待确认 | 目前作为手工接单节点或轻量发单端 |

### 选型与用法三句话说明

1. **想挂一个看得见的桌面传达室来分派多个项目**：主用 **Antigravity Desktop** 或 **Codex Desktop**（它们支持“0-token `watch` + 来信唤醒 + 独立项目聊天”）。
2. **想要 7×24 纯后台无人值守干活、根本不用开客户端窗口**：主用 **Codex CLI**、**Claude Code CLI** 或 **CodeBuddy Code CLI**（以及配好密钥的 **DeepSeek 无头 CLI**），让系统后台运行 `bus.py daemon` 即可。
3. **对于 WorkBuddy Desktop / DeepSeek Desktop 这类半能力桌面 UI**：手工 `poll` 会让你回到“还要自己去另一个客户端里点收件”的半人工状态；平时主要用它们做对话发单端即可，真正需要它们充当自动化 Worker 时，推荐直接使用对应生态的无头 CLI 跑 OS `daemon`。

> **一行命令现场自检**：随时在终端运行 `python -I -B -X utf8 scripts/bus.py --config CONFIG harness-check --harness workbuddy`（将末项替换为 `claude` / `codex` / `antigravity` / `deepseek-harness` / `kimi` / `zcode`），就能直接看到当前机器实际落入的 `mode`、`cli_status` 与 `binding_status`。

---

## 三、`hub.token` 什么时候需要？（纯本机免密 vs 跨设备配对）

| 部署场景 | 传输类型 (`transport.type`) | 是否需要 `hub.token` | 说明与密钥存放 |
| --- | --- | --- | --- |
| **同机多宿主 / 多客户端协作**（默认推荐） | `local-dir`（共享目录队列） | **不需要** | 直接依托本机共享目录读写与 SQLite 本地账本完成投递、防重与回执归档，**零密钥、零服务端、零端口**。 |
| **同机多窗口实时 HTTP 看板或本地 Hub** | `http-hub`（`127.0.0.1` 回环） | **本机自动生成（无需跨机分发）** | `setup` 可生成回环静态配置与本地随机密钥文件，仅限本机回环访问；日常同机轻量协作优先直接用 `local-dir`。 |
| **跨设备协作**（Windows / macOS / 云主机） | `http-hub`（可信 HTTPS Hub 或 SSH 隧道映射 `127.0.0.1:<PORT>`） | **需要（共享组密钥）** | 由建站端持有并在入网时通过私密渠道下发；配合一次点名入网完成 `report` → `pong` 双向握手验证（显示 `connected`），密钥写入本地私有文件并用 `transport.token_file` 引用。 |

> 密钥安全边界：共享 `hub.token` 证明 HTTP 请求来自该信任组，因此组内持钥者可在网络层声明任意发件人身份。高风险写入、跨区授权与红线审批依然严格依靠**各接收端本机的 `projects` / `workspace_scope` 白名单与安全拦截**。

---

## 四、满血状态能力全景

当主节点（Coordinator）与工作节点（Worker）均以完整能力接入时，`cg0x-agent-bus` 提供以下完整能力闭环：

1. **跨宿主、跨设备异步工单总线**：
   - 使用统一的标准库 Python CLI（`scripts/bus.py`）与精简 `SKILL.md` 规范，打破 IDE、桌面端与 CLI 工具之间的隔阂。
   - **一次命令发单并阻塞等回执**：Sender 调用 `send ... --wait-reply` 默认最长等待 8 小时（上限 24 小时），等待期间仅做只读 `history` 轮询；收到 `blocked` 时人工介入处理后直接用 `wait-reply --reply-to TASK_ID --after-id BLOCKED_ID` 续等，无需重发任务。
2. **线程血缘与防环状态机**：
   - 每条任务绑定唯一 `message_id` 与 `thread_id`，`send --reply-to` 与 `--rework-of` 自动从本机原信继承 `--project` 与收件人。
   - 内置 `hop` / `max_hops` 跳数边界、`distinct_fields` 严格 JSON 信封校验、16 KiB 短消息门限，以及 `park` / `held list` / `held retry` / `held discard` 暂存重试队列。
3. **传达室（Mailroom）+ 执行会话（Executor）角色分权**：
   - 置顶独立 **📮 Agent Bus Inbox** 专职守信（`watch --interval 5`）、分拣、派发与 `ack ID --handoff-receipt RECEIPT` 归档，严禁在 Inbox 中混入具体业务上下文。
   - Executor 在明确登记的授权工作区中接收独立项目聊天或无头进程，新任务创建独立项目聊天，同线程返工复用原承接聊天。
   - 支持精确别名直投、模糊别名 `dispatch --target-project ALIAS` 转投、授权时 `--create-project` 新建工程，以及未绑定专项时的 `_general` 通用任务池。
4. **零信任盲入 / 点名入网、可观测与受控自升级**：
   - 支持点名预批一次性邀请：内含 SHA-256 树指纹校验、TTL 有效期与原子回退，`invite claim` 支持 `--ssh-host` 复用已有或临时隧道转发并完成双向握手验证（双方显示 `connected`），常驻平台隧道模板另由 `tunnel render` 生成供操作员审阅。
   - 提供 `doctor` 本机体检、`board` JSON 工单与活跃心跳、`dashboard --open` 本地只读回环看板、`dashboard --snapshot` 离线 HTML 快照、`tunnel status` 隧道检查，以及 `inbox heal --harness antigravity` 孤立监听恢复。
   - 支持基于独立审核与 SHA-256 校验包的可回滚 `skill upgrade`；工作节点默认关闭协调端自升级（`allow_coordinator_skill_upgrade: false`），显式开启并在本机配置中登记经独立核验的 `coordinator_skill_upgrade_grant`（含原信 `envelope_sha256`、`artifact_ref`、制品 `sha256`、基线 `installed_tree_sha256`、`install_dir` 及 `upgrade-artifacts/<artifact_ref>.zip` 暂存包）后，可由受控更新器完成经 `_general` 下发的 `skill-upgrade` 并自动回报 `done`；缺少本机授权或任一摘要不符时仍转项目内人工确认。
5. **原生无头 CLI 后台守信（OS `daemon`）与六类红线拦截**：
   - 对已验证的原生 CLI（`codex`、`claude`、`workbuddy`），可直接运行后台 `daemon`：空闲仅轮询，来单后在授权目录内拉起受控原生子进程并自动回收结构化回执回传 Sender。
   - 全链路内置六类保护效果枚举（`git-push`、`delete-data`、`external-send`、`credentials`、`funds`、`outside-workspace`）：未获本地确认前必须原地停下，向发件人/协调者回报 `blocked` 及对应 `safety_effect`。

---

## 五、相比主流多 Agent 方案的优势（给普通人的轻量取舍）

市面上多数方案面向“单框架代码编排”或“重型中心网关”，而 `cg0x-agent-bus` 站在**个人开发者与普通日常用户**的角度做减法——不需要配服务器集群、不需要改写各工具源码、也不用为每款客户端重装一套重量级服务：

| 对比维度 | 编排框架（AutoGen / CrewAI / LangGraph 等） | 重型代理网关 / 全互联协议（A2A / MCP Agent Mail / 常驻代理总线） | 多 Agent 共享上下文群聊 | **`cg0x-agent-bus` 的轻量取舍** |
| --- | --- | --- | --- | --- |
| **体积、依赖与上手门槛** | 强绑定 Python/Node 运行时与整套 SDK、状态图依赖 | 需部署中心网关、鉴权系统或各宿主复杂 MCP/SDK 插件 | 依赖特定平台内部多角色运行时 | **纯 Python 3.9+ 标准库零三方依赖**，全套核心仅 13 个文件；同机用共享目录零配置起步 |
| **跨客户端与自由度** | 各 Agent 运行在同一框架调用栈内，切换成本高 | 要求接入端遵守完整服务端协议与 Agent Card 注册 | 通常局限于单个工具或单一供应商内部 | **CLI + 百行 `SKILL.md`**：让手头现有的 Antigravity、Codex、Claude Code、CodeBuddy、WorkBuddy Desktop 直接对话，各自保留原计费与原生态，也方便按需二开 |
| **Token 消耗与上下文污染** | 流程状态随框架图传递，提示词复用成本高 | 常驻代理保活或长事件流持续消费上下文 | 所有 Agent 共用整条长对话，token 急剧膨胀且彼此带偏注意力 | **异步工单 + 独立工作区会话 + 摘要回执**：待机轮询由 0-token Python 脚本承担，执行过程留在独立工作区 |
| **安全边界与本地主权** | 工具权限集中配置，跨端确认粒度较粗 | 偏重网络层 OAuth/JWT 鉴权，对接收端目录隔离偏弱 | 共用会话权限容易连带触发高危命令 | **接收端主权优先**：本机项目白名单 + 只读/实施分级 + 原生态最小授权 + 六类红线停下问主人 |
| **诚实度与容错** | 默认假设全部 Agent 能力同构在线 | 依赖节点长连与中心调度器 | 单个环节卡死容易拖垮整条群聊 | **有啥能力用啥档位**：支持不了后台唤醒就直接标为 `watch-manual`，配合断网重连与离线 HTML 快照让排查见底 |

一句话总结这套思路：**用最克制的邮差协议，把选择客户端、保管凭据和审批红线的主权留给个人本机，只在大模型真正需要思考或动手时才唤醒它。**

---

## 六、3 分钟快速上手与常用命令速查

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

### 按角色配置要点与常用命令

1. **同机多宿主建站（免密钥）**：运行 `setup` 选择 `local-dir` 共享目录、设置本机 `identity` 与角色；随后运行 `workspace suggest` 与 `workspace scope ... --apply` 勾选允许接收任务的项目根目录（默认包含只读 `review` 与仓内 `implement`）。
2. **跨设备点名入网（需私密渠道传参）**：Master 为指定身份签发一次性邀请，Worker 预览确认后认领（SSH 隧道可带 `--ssh-host HOST`），双方显示 `connected` 即可；跨设备共享密钥独立存在私有文件中，用 `transport.token_file` 引用。
3. **绑定原生无头 CLI（Codex / Claude Code / CodeBuddy）**：
   - 先用 `harness-check --harness <NAME>` 查看候选状态，按提示核验原生可执行文件（Windows 仅限原生 `.exe`，macOS 须先 `realpath` 解析真实二进制）；
   - 在站点配置的 `harness_checks.<NAME>` 中登记 `executable`、`sha256` 与 `help_sha256` 指纹，并用 `harness-check --harness <NAME> --project ALIAS` 验证验收状态；
   - 如使用 `workbuddy`（CodeBuddy CLI），请确认原生 `codebuddy` 已完成登录，并在站点配置目录内的 `--settings` JSON 文件中写明工具白名单（例如 `{"permissions": {"allow": ["Bash", "Read", "Glob", "Grep"]}}`）。

```sh
# 1. 发送工单并等待回执（默认等 8 小时，无需模型轮询）
python -I -B -X utf8 scripts/bus.py --config CONFIG send --to reviewer --project demo --operation review --body "核对项目文档" --wait-reply

# 2. 收到 blocked 并在本地授权处理后，直接从该阻塞回执继续等待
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

按 [Apache License 2.0](LICENSE) 分发，欢迎在此轻量设计之上自由扩展与二次创作。
