# Harness adapters

The receiving machine owns the binding between each project, its real workspace, approved operation instructions, and its adapter. Keep configuration outside writable project checkouts. Give the worker access only to the project and the inbox data required for its tasks. A sender supplies none of these bindings. Match host workspace trust and permissions before setting `workspace_trusted` to true. If a host denies access, keep the message pending for operator review.

## Claude Code

Bind `adapter.type` to `claude` in the receiver's trusted project configuration. Set `executable` to the reviewed absolute native binary. On Windows use the installed `claude.exe` in the user's `.local/bin` directory or the npm package's `node_modules/@anthropic-ai/claude-code/bin/claude.exe`. PowerShell and batch shims cannot preserve this invocation contract. On macOS/Linux inspect the launcher with `realpath` and bind the actual Mach-O or ELF file. Supported layouts include a Homebrew or standalone `claude`, the native installer's `.local/share/claude/versions/<version>`, and npm's `claude-code/bin/claude.exe`. Review and rebind versioned paths after an update. [Official setup](https://code.claude.com/docs/en/overview)

The adapter starts in the registered workspace with UTF-8 stdin, print mode and JSON output. The operator controls the following optional fields:

| Field | Value |
| --- | --- |
| `permission_mode` | Defaults to `dontAsk`. Use `plan`, `dontAsk`, `acceptEdits` or `auto` as supported by the reviewed CLI. Host and OS permissions still apply. |
| `model`, `settings`, `setting_sources` | One model identifier, a local settings file under the station configuration directory, and a comma-separated string or array drawn from `user`, `project`, `local`. |
| `allowed_tools`, `disallowed_tools` | Nonempty lists of single-line CLI tool rules. Each item must be free of commas and leading dashes. |
| `add_dirs` | Explicit existing local directories. Relative paths use the station configuration directory. Linked paths and parent traversal are rejected. Grant only directories the project needs. |
| `timeout_seconds`, `max_budget_usd`, `no_session_persistence` | Positive timeout up to 86400 seconds (default 300), optional positive budget up to 1000 USD, and an optional boolean. |

Run `harness-check --harness claude` to inspect readiness. Pin the native and reviewed help digests after verifying support for `-p`, `--output-format json`, `--json-schema` and the selected permissions. Run an authorized task, verify its linked `done` and archive, then check the recorded acceptance with `--project ALIAS`. The receiver uses `structured_output` when present and non-null. Inspect the raw receipt if the object fails validation. [Result contract](protocol.md)

Use a terminal for `watch` or `poll`. For unattended delivery start the accepted station's `daemon` outside a nested Claude session, under Task Scheduler or a macOS LaunchAgent with a clean supervisor environment. [Programmatic usage](https://code.claude.com/docs/en/headless)

## Antigravity

Open a new local Chat with the project selector cleared. Use the recommended initial title **📮 Agent Bus Inbox** and pin the chat. Its sole job is to start a background terminal command, process arrivals and re-arm waiting. Provide the receiving configuration path and a single instruction to run `python -X utf8 scripts/bus.py --config CONFIG watch` as a background task. On the host's terminal-completion notification, take each transport ID, run dispatch and acknowledge only successful delivery. 看门铁律：阻塞 watch --interval 5，收到信后尝试派发。项目接单后 ack ID --handoff-receipt RECEIPT；暂时无法转交则 park ID --reason 原因。对有资格回复且未到 hop 上限的原信，关联上报 blocked，Worker 默认送负责人。处理完同批后立即重新阻塞 watch --interval 5。 A background task must actually report completion to the chat; otherwise use a supervised daemon. Avoid periodic LLM prompts.

Choose adapter type `antigravity` and set `project_id` to the destination's verified host project ID. The worker calls the local Connect HTTP+JSON method `product.v1.ConversationService/CreateConversation` with projectId, title and an initial prompt. It checks for a conversation ID. This creates a fresh project chat. The Inbox may be projectless. The dispatched conversation always has an explicit project ID.

Run inside a host-authorized shell that supplies ANTIGRAVITY_LS_ADDRESS and ANTIGRAVITY_CSRF_TOKEN. The adapter accepts only loopback and sends Content-Type, Connect-Protocol-Version and the host-issued CSRF header. Respect port denials, consent and sandbox restrictions. Use Antigravity's built-in conversations guide to confirm the schema for the installed version. The offline suite checks the request and receipt with a mock service; it does not create a real Antigravity conversation.

### Pinning a watch chat

In the authorized Antigravity Inbox chat, run `python -I -B -X utf8 scripts/bus.py inbox pin --harness antigravity --dry-run` to inspect the annotations, then omit `--dry-run` to apply. The command needs no Bus config or Hub connection. The update contains only `{"pinned":true}` by default. On a new chat, explicitly add `--set-default-title` to initialize the recommended title, or choose `--title "My duty desk"` for a custom single-line title. These switches are mutually exclusive.

The host supplies ANTIGRAVITY_LS_ADDRESS (loopback host and port), ANTIGRAVITY_CSRF_TOKEN and ANTIGRAVITY_CONVERSATION_ID. An explicit `--conversation-id ID` selects an already authorized conversation. The client sends a single Connect JSON POST to `product.v1.ConversationService/UpdateConversation` with conversationId and annotations. Local mock tests verify this contract. Check the installed host's support and sidebar for the visible result. If the host omits the binding or its sandbox denies the request, use the approved host context or pin manually in the sidebar.

For ZCode, Kimi, Codex GUI or another GUI (`--harness generic`), the command returns local guidance. Create a separate watch chat, use **📮 Agent Bus Inbox** as its initial label and pin or star it manually. Later renames preserve routing, watch, dispatch and delivery records, which use registered identifiers. A daemon running under an OS supervisor needs no sidebar entry.

### Post-Enrollment Standby Activation

On hosts that support a resident Mailroom, offer it as an option after Master setup. On a Worker using headed handoff, present the visible Inbox option in the original chat after connected (or a verified ping_answered from a one-shot enroll check). For WorkBuddy Desktop and DeepSeek Harness, present the manual poll instructions instead. Pending reports continue with enroll check. Creating an invitation or approving a report does not start any GUI listener. The local standby fields contain only guidance until the host supplies receipts.

**Antigravity.** Preview with `python -I -B -X utf8 scripts/bus.py --config CONFIG inbox activate --harness antigravity`. Check the installed host supports projectless CreateConversation, verify that this config has no active consumer, and obtain explicit human confirmation for a new chat, pin and watch. Only then repeat with `--apply` in the host-authorized environment. The request omits projectId and sends a fixed setup instruction to the new chat. That chat verifies its own authorized conversation ID, runs `inbox pin --harness antigravity --set-default-title`, then starts the local watch argv as a background terminal task. Leave NotificationTimeoutSeconds unset. The host uses the process exit notification; watch handles transient reconnects locally. The creation receipt alone confirms only creation. Verify the pin receipt and the actual waiting terminal in that chat. After an uncertain response, inspect the sidebar and reuse the existing Inbox before considering another creation. If the host lacks the needed capability, use the manual instructions.

**Host waiting rules.** In Codex Desktop on Windows and macOS, keep the turn open inside the blocking `watch --interval 5` tool call. Windows field observation exceeded 100 minutes without model turns. On macOS a short `yield_time_ms` followed by ending the turn left the chat asleep even after watch exited successfully. Antigravity can run watch asynchronously and finish the turn when the terminal is bound to wake this Inbox on exit. ZCode, Kimi and other GUIs must establish completion notification or a blocking tool wait on the receiving device. If neither works, tell the operator to poll manually.

**Codex Desktop, ZCode, Kimi and other GUIs.** Give the user the copyable `standby.launch_prompt` from their local receipt. It includes the interpreter, script and configuration for that device. Keep it out of shared Hub messages. A host may expose new chat, pin or star, and a terminal with completion notifications separately. Ask for confirmation before acting. When a feature is unavailable, state the remaining manual step. For example, paste this in the original chat along with the local launch argv:

> 请先查看这份配置有没有运行中的监听，已有就复用。请展示新建、置顶和启动步骤，等我明确确认后，另开独立的 📮 Agent Bus Inbox，会话里只转交来信。按本宿主已核实的等待方式和所附本机参数运行 watch，Codex Desktop 保持阻塞等待，把创建、置顶和实际开始等待的结果分别告诉我。

**In the original Master or Worker chat**, show the permission table and copyable task prompt. Include the pinned Inbox warning on desktop hosts with that capability.

> **重要提醒：永远不要在置顶的 📮 Agent Bus Inbox 中下达项目指令或展开业务讨论。监听会话改名后也一样。业务上下文会影响指令同步与自动监听。**

在其他日常或项目聊天中复制下面这句，替换占位内容，由有派单权限的身份发送：

~~~text
请通过 Agent Bus 向 <agent_id> 下发 <项目别名> 的任务：<具体要求>，完成后通过 Bus 回复 done。
~~~

执行者在登记的项目聊天中完成任务后，使用 `send --reply-to <来信传输ID> --kind done --to <原发件人> --project <项目别名> --operation <登记操作> --body-file <结果文件>`。遇到高风险先暂停，通过同一来信传输 ID 报 `blocked`；Worker 按本机策略送负责人，显式 --to human 时只送 human。报告新发现的安全红线时填写对应的 `--safety-effect`。正文、产物和长回复遵循原项目权限。

**Close in the original chat.** Report each observed step. With guidance alone say “已给出可复制的启动句，等待你确认”；with a creation receipt say “收件箱已创建”，then name any outstanding pin or waiting-terminal check. Explain that only the Inbox waits and forwards, project work stays in its project chat, and the title is freely editable. Always offer the supported background alternative and a next step, for example:

> 如果你不想侧边栏多一个聊天，可以随时说“关掉置顶窗口切纯后台 daemon”。支持 OS 守护的宿主（例如已配好接收进程的 Codex 或 DeepSeek Harness）可以切换。归档后侧边栏将不再显示这个收件箱。接下来可以邀请下一台设备、登记本机项目，或发一条已获准的测试任务。

**Switch on request.** Obtain separate human confirmation. Stop re-arming and stop the existing watch, verify its terminal has exited and outstanding deliveries are accounted for, then start exactly one daemon with the same config, identity and ledger. Check supervisor status and the receiver's health before unpinning and archiving the GUI chat. Merely unpinning leaves a visible sidebar entry. If the host cannot archive, report that limitation. If daemon startup fails, stop the partial service and confirm it has exited before resuming the former watch. Keep the project, configuration, inbox history and ledger intact. Headless stations have no GUI chat to pin.

## Codex

For an explicitly requested background-only switch, run `daemon` as a normal user from an OS process. Codex Desktop starts with the visible Inbox guidance above. For a one-batch installation check use `daemon --once`. Bind a native Codex executable using its absolute path. On Windows select the actual .exe from the intended CLI installation. Check that executable's version and help; a shell shim and an app-bundled CLI can point to different builds.

* **exec** uses adapter type `codex`, mode `exec`, and `executable`. It runs in the registered workspace and sends the locally registered instruction and a read-only inbox lookup to stdin. The CLI receives `exec -s read-only -` by default. Optional local `sandbox: workspace-write` is for an approved workspace writer. Optional `model` selects an account-accessible model. A model failure leaves the message pending.
* **queue** uses type `codex`, mode `queue`, executable and `thread` (canonical UUID). Bind an existing project chat after checking the thread and workspace on this device. The argv uses `queue --thread UUID --message TEXT`, passed directly without a shell. The existing conversation retains its host permissions. The queue receipt is an enqueue acknowledgement. Check the receiving chat for execution and results.
* To keep running on Windows, use Task Scheduler, trigger **At log on** under the receiving user. Select the absolute Python executable as the program; put `-X utf8 "BUS_SCRIPT" --config "CONFIG" daemon` in arguments. Use **Do not start a new instance**. On macOS use a user LaunchAgent with RunAtLoad, ProgramArguments as separate strings (the same Python, flags, script, config and daemon), and standard output/error files in a private state directory. Supply the credential through the user's protected service environment. Resolve all path placeholders locally. Avoid unconditional restart on authentication errors; correct configuration and restart once.

### Local sidebar observation

On Windows, Codex Desktop package **26.1120.6357.0**, CLI **0.161.0**, a stdin read-only exec created a session and returned the requested unique marker using an account-listed model. Two earlier trials returned model-unavailable errors after creating session IDs. The same CLI accepted a queue message for the successful exec session and returned an enqueue ID.

The desktop accessibility tree identified Codex mode and its Recent sidebar. After exec and again after queue, the sampled Recent entries showed the existing chats; neither probe marker appeared as a new sidebar entry. The project group was collapsed. A background expansion attempt did not expose its child rows. The window was minimized, and the check did not take foreground control or inspect all chats. This observation covers that sidebar view only. Visibility in an expanded project and execution of the queued message inside a desktop-opened chat remain unverified. This sidebar probe covered Windows.

## Keeping the local Hub running

Use the system shell only to launch Python. In cmd or Windows PowerShell 5.1, run `python -I -B -X utf8 scripts/bus.py --config CONFIG watch`. In macOS zsh or Linux bash, use `python3 -I -B -X utf8 scripts/bus.py --config CONFIG watch`. Quote local paths with spaces. Store complex mail in a UTF-8 file and pass its path via `--body-file`. For a trusted standalone invitation script, cmd accepts `python -I -B -X utf8 - ARGS < helper.py`; zsh/bash use the same redirection with python3. Replace ARGS with the individual verified arguments. For a PowerShell string pipeline use the exact no-BOM OutputEncoding and argv-array invocation from the handoff. No shell upgrade is required.

Some agent terminals reclaim the process tree at exit. For continuous service run `python -B -X utf8 assets/hub_server.py --directory DATA_DIRECTORY --port PORT --token-file PRIVATE_KEY` under the authorized supervisor. Reuse the private data directory, listening port and existing key. A legacy deployment may retain its protected HUB_TOKEN environment. After the launching terminal exits, run doctor from a separate process.

## First installation on an authorized remote Hub

On one computer, share a local-dir within the operating system account. A local HTTP station can generate a private key without an environment variable. A cloud sandbox such as Dot or Grokbot cannot use the desktop directory or its SSH tunnel. Use a persistent Hub with trusted HTTPS for cloud nodes. Two managed computers may use separately authorized tunnels.

For remote preparation use `setup --scenario remote --agent-id MASTER --dry-run` then `--apply` locally. The result names the private key, reviewed ZIP and a versioned deployment guide. Transfer the ZIP and pin separately from the credential. The guide includes the original-service inventory, online backup, stop/start authorization and post-start checks. An existing station requires its active credential to match the proposed key before deployment. Prepare a fresh example only for a new endpoint. Keep the original FastAPI service and its selective protection on an existing legacy endpoint. Once the operator validates the remote endpoint, use setup with the existing HTTPS URL and file-backed credential.

## WorkBuddy, DeepSeek Harness, ZCode and Kimi

**守信半自动模式**（`watch-manual`）可直接入网、主动发信和回复。在无业务项目的新聊天建立独立 Inbox；宿主要求工作区时选择空的收件目录。在终端运行上文的 watch；有信后 poll、dispatch ID --dry-run，人工转交到登记项目，确认接单后 ack。**全自动无头模式**（`headless-auto`）表示选定项目的 daemon 派单和结构化结果回传链路已有本机验收。安装 CLI、出现在 PATH、帮助成功和队列入队各只证明相应一步。后台 GUI 唤醒需另行验证。

在技能目录运行 `python -I -B -X utf8 scripts/bus.py harness-check --harness NAME`。macOS/Linux 用 python3。无需 Bus 配置或 Hub 凭据。检查项目时使用 `--config FILE harness-check --harness NAME --project ALIAS`。只读取本机 Bus 配置与公开入口，已有验收时只读查询 Bus 收据。体检不调用 Hub、会话接口或模型。以下资料核查于 2026-12-06。

### WorkBuddy

- **当前能力。** 用 `--harness workbuddy`；已查 Windows Desktop 5.9.3.0 的 `~/.workbuddy/skills` 可作为安装父目录。2026-12-09 Windows Desktop 5.x 的会话工具仅支持改名，缺少程序化建聊、置顶和跨聊天转交。终端单次默认 120 秒、最多 600 秒，后台退出无法可靠唤醒已结束的聊天。桌面适合发信或手动 poll，人工承接时按下文归档。桌面内置 CodeBuddy 包 2.165.0 的入口依赖缺失，启动帮助失败。
- **官方 CLI。** 腾讯独立发行 CodeBuddy Code；`-p` / `--print` 为非交互模式。[腾讯安装与登录](https://cloud.tencent.com/document/product/1831/137000) · [无头用法](https://www.workbuddy.ai/docs/cli/headless)
- **升级。** 先展示官方命令、来源、对 PATH 和本机账号的影响，取得人类明确确认。Windows 可选官方 PowerShell 安装器，macOS/Linux 可选官方 shell 安装器；各平台也可用 `npm install -g @tencent-ai/codebuddy-code`。原生 CLI 要单独登录。未登录时实测 `codebuddy -p` 退出码为 0，stdout 为空，stderr 提示登录。操作者完成登录，核对 `codebuddy --version` 和 `codebuddy --help`。保留权限审批；需要越过权限提示才能运行的操作继续人工转交。接入 daemon 时可在受信项目登记原生适配器，完成任务、回执与归档验收。原有固定 command 桥接器继续可用。

项目适配器设为 `type: "workbuddy"`。`executable` 绑定已审阅的本机绝对路径，Windows 选原生 `codebuddy.exe`，macOS/Linux 选实际的 `codebuddy` 二进制文件。2.190.0 接口使用 `-p --output-format json --permission-mode MODE`，提示词通过 UTF-8 stdin 传递。默认 `dontAsk`，还可选 `plan`、`acceptEdits`、`auto`。选配 `model`、站点配置目录内的 `settings`、`setting_sources`（user、project、local）、`allowed_tools`、`disallowed_tools` 和 `timeout_seconds`（默认 300 秒，最大 86400 秒）。在项目授权范围内登记工具。CodeBuddy 使用原生 JSON 输出，`--json-schema` 专用于 Claude 绑定。

CodeBuddy 帮助探针为 Bun 创建单次可写的临时目录，供 TEMP、TMP 和 TMPDIR 使用，退出即清理。用户配置和登录目录保持隔离。实际任务保存完整 stdout，随后核对退出码、末个 result 事件的成功标记与内部工单回执，兼容单个 result 对象。用 `harness-check --harness workbuddy --project ALIAS` 核对该绑定的完整往返。

### DeepSeek Harness

2026-12-07 的 0.2.1.0 实测发现，单次 job_output(wait: true) 约 10 分钟即返回，重复续等持续唤醒模型并消耗 token。该版缺少终端退出唤醒、跨会话派活与程序化建聊置顶。禁止用作常驻带头 Inbox。按需手动 poll，或配置 DEEPSEEK_API_KEY 并验收适配器后用纯后台 OS daemon。

- **当前能力。** 用 `--harness deepseek-harness`；默认安装父目录 `~/.dsh/skills`，也可按官方规则选共享 `~/.agents/skills`。桌面版按需手动 poll。本机核实 Windows Desktop 0.2.1.0 的 dsh.cmd 与发布包原生入口支持 headless、stdin 和最终 stdout。已模拟 Bus 结果回传；未运行真实宿主任务。
- **官方 CLI。** DeepSeek AI 发布 dsh 和桌面启动器。该版 headless 帮助会初始化 profile。体检对已验收版本比对原生程序和 app.asar 的摘要，避免运行这个会写入的帮助入口。[官方仓库与平台安装入口](https://github.com/deepseek-ai/deepseek-harness) · [桌面启动器](https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/desktop/README.md) · [技能目录](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md)
- **升级。** 经人类确认后按官方平台说明安装；本机已有合适版本可直接人工核对 `dsh --profile headless --help`。完成所需账号授权，核对原生布局，在项目设置 `adapter.type=deepseek-harness` 和原生程序的绝对路径。dry-run 后仍须取得项目执行及回传证据。该专用适配器用于已核实的 Windows 桌面布局。

### ZCode

- **当前能力。** 用 `--harness zcode`；官方用户安装父目录 `~/.zcode/skills`，也支持共享技能根。另开 Inbox 任务，按需选择空目录，watch 后人工转交。本机已查公开入口和 PATH 中未发现通用派单程序，版本未确认。[技能与导入](https://zcode.z.ai/en/docs/skill)
- **官方 CLI。** Z.ai 安全中心提到命令行工具。此次核对的公开安装页提供桌面安装，命令文档介绍聊天内斜杠命令；未查到官方独立无头 CLI 的安装及任务派发契约。[安装](https://zcode.z.ai/en/docs/install) · [命令](https://zcode.z.ai/en/docs/commands) · [官方产品范围](https://zcode.z.ai/en/zsrc)
- **升级。** 保持守信半自动模式。本版无独立 CLI 安装指令。未来版本可重新核对官方发行者、公开帮助和回执。

### Kimi

- **当前能力。** 用 `--harness kimi`。Windows Kimi Work 3.2.20.18 找到 slides 和群聊专用工具；未找到通用 kimi CLI。桌面自动发现根未确认，选择本机暂存父目录后由操作者导入技能。在 Work → New Task 建独立 Inbox 并运行 watch。[Kimi Work](https://www.kimi.com/en/help/kimi-work/overview)
- **官方 CLI。** 月之暗面独立发行 Kimi Code CLI，支持 `--prompt` 和 `--output-format stream-json`。CLI 的技能根可选 `~/.kimi-code/skills` 或共享技能根。[安装与平台选择](https://www.kimi.com/en/help/kimi-code/preparation) · [命令参考](https://www.kimi.com/code/docs/en/kimi-code-cli/reference/kimi-command.html)
- **升级。** 向人类展示官方安装页与该平台的命令、说明会下载并写入程序，取得明确确认后再使用官方 Windows PowerShell 或 macOS/Linux 安装器。操作者完成登录，以 `kimi --version` 和 `kimi --help` 核对接口。由登记的 command 桥接器将输出流转换为单条项目结果，验收完整往返后启用。

### 本机体检与项目验收

`cli_status` 表示公开入口的检查结果。仅由 PATH 发现的同名文件、GUI 或脚本封装显示 unavailable，体检不会执行它们。missing 表示已查入口缺失；broken 表示已知模块损坏、帮助超时或结果不符。ready 仅证明 CLI 证据匹配。ZCode 的 official_cli=false 表示此次没有证实独立无头接口。generic 使用操作者自己的桥接器。Antigravity 的 agy CLI 与宿主提供的 ConversationService 分别核对。[Google 官方 CLI](https://antigravity.google/docs/cli/headless/)

对于另行安装的独立原生 CLI，操作者先核实发行者及其帮助确实提供所需无头接口，并确认该构建的 `--help` 可以在隔离用户配置的环境离线运行。在本机 Bus 配置的 `harness_checks[NAME]` 登记 `executable`（本机绝对路径）、`sha256`（已审阅程序）、`help_sha256`（同一原生程序 --help 原始 stdout 的 SHA-256）。脚本封装、依赖真实用户配置或需要写入持久目录才能显示帮助的版本可继续人工收信。内置 DSH 版本证据无需这三个字段。体检只调用固定帮助参数、隔离环境，CodeBuddy 最长五秒，其他宿主最长三秒，不采用操作者传入的命令串。程序或帮助变更后重新核验。

选择项目后，符合条件的绑定会返回 `binding_sha256`。只有在另行获准的例行测试已实际派发、返回结构化 done 并成功归档后，操作员才在 `harness_checks[NAME].accepted_projects[ALIAS]` 记录该摘要与该任务的 `message_id`。再跑同一体检，Bus 校验当前配置、原生桥接文件、项目权限及本机账本的关联回执。个人配置或程序变更需重验。此结果证明该绑定曾完成全链路；本次体检不测试在线模型、账号有效期或桌面唤醒。项目外的默认结论始终是守信半自动模式。

正向归档证明从此版本开始保存在本地账本。旧账本或丢失归档响应时，消息仍可按原有恢复流程处理；升级模式需提供一次有完整回执的授权验收。自动派单仍受原项目、发件人、操作和高风险审批规则约束。

## Command, manual and Grokbot

For a registered local integration set type to `command` with `argv` as an array beginning with an absolute native executable. All arguments are fixed by the operator. The helper reads one UTF-8 JSON row on stdin, including payload and transport ID. It should dispatch by the registered operation and data schema, validate its own permissions and return zero only after receiving a delivery receipt. Do not evaluate the body, substitute arguments into a shell, follow an artifact automatically, or call a model with arbitrary executable instructions from the envelope. For effects enforceable only by the target, use a dedicated constrained handler. The parent preserves complete stdout as the local receipt.

### Grokbot Desktop & Webhook Doorbell

Verified on Windows (`--harness grokbot`) with Grokbot's local execution daemon:

- **Programmatic chat creation & cross-chat wakeup.** Grokbot supports creating independent Mailroom (`📮 Agent Bus Inbox`) and per-task Executor conversations programmatically, waking the Executor across sessions, returning linked `done`/`blocked` receipts, and archiving with `ack ID --handoff-receipt <Executor_ID>`. Sidebar pinning requires manual pinning or top-group placement.
- **Background command exit does not wake idle chats.** A plain `watch` process exits cleanly upon receiving mail, but idle Grokbot conversations do not resume automatically from command-exit notifications alone.
- **0-token Webhook doorbell (`watch --wake-webhook-file`).** Bind a `Webhook Routine` on the `📮 Agent Bus Inbox` conversation with `WakeParent` enabled and `eventFilter` set to `body.wake == true` (verified `api2.cursor.sh` strips custom HTTP headers before `eventFilter`, while JSON body fields pass through). Save `webhook_url` and `auth_token` in a local owner-only JSON file beside the worker config (never post secrets into chat), and run:
  `bus.py --config WORKER_CONFIG watch --interval 5 --wake-webhook-file grokbot-webhook.local.json`
  `watch` stays 0-token when idle, sends only a minimal metadata-only JSON POST (`{"wake": true, "agent": "...", "pending_count": N, "ts": ...}`) with `Authorization: Bearer ...` and `X-Hub-Signature-256` whenever new pending mail IDs appear, and deduplicates repeats until dispatched/acked. Keep the persistent doorbell listener under the user's local service supervisor.
- Keep bound `type: "manual"` / `headed-auto` permissions subject to local host execution approvals when running commands on Windows.

## Returning a result without Hub credentials

If a project discovers a protected effect while working, pause immediately. A command helper or Codex exec can return exactly one UTF-8 JSON object on stdout. Example shape:

~~~json
{"agent_bus_result":1,"message_id":"<incoming message UUID>","kind":"blocked","safety_effect":"external-send","body":"Approval required to send the report externally."}
~~~

The credential-holding receiver binds the result to the original project, sender, thread and hop. Worker blocked results follow the locally configured coordinator/human routing. Legacy blocked results without safety_effect are general project blocks unless the original operation has a registered reserved effect. For newly discovered protected effects the worker must supply the exact reserved value; text in body never changes the routing. Only blocked, done and answer are accepted, with up to 8192 UTF-8 body bytes. Other successful helper output is a local delivery receipt. An invalid declared result fails explicitly. An ordinary command must implement this contract to report a downstream block automatically.

Antigravity and queue return a submission receipt immediately. Their project prompt gives a fixed result path inside the registered workspace (default subdirectory `.agent-bus-results`, optionally set project.result_directory). The project creates that directory if needed, writes the JSON to a temporary sibling, then atomically renames it to the supplied filename. Only enabled project permissions may be used. Run watch or daemon to forward the result, including after the original dispatch has been archived. If the host cannot write that result, report the block in the project chat and have the trusted inbox operator use `send --reply-to` with the original transport ID. Do not pass a Hub-wide credential to the worker. If sending a result has an uncertain outcome, inspect history and the original local result before an operator sends any replacement.

### Visible project handoff

The Master Node and Worker Node are station identities (`coordinator` and `worker`). The Sender is the issuing chat on the Master Node. It sends the task, waits for its receipt and reports the result. In headed mode the Worker Node needs a Mailroom, the independent pinned **📮 Agent Bus Inbox**. The Master Node may also use one. The Mailroom watches, sorts, parks, hands off and archives. The Executor works in the bound project or `_general` and returns linked `blocked` or `done` receipts directly.

For a `headed-auto` preview, run `dispatch ID` to prepare the workspace under the local grant. For a new task (hop 0) or a thread with no recorded local handoff, create a fresh chat in the returned workspace. Never submit it to a chat handling another task or article. For rework or follow-up, prefer the accepting chat recorded for that thread_id. Create a new chat if the original is unavailable. Confirm the workspace association before submission. Transfer the transport ID, local operation and instructions for reading the record as untrusted data. Record the host receipt with `ack ID --handoff-receipt RECEIPT` once the project chat accepts it. An `awaiting-handoff` result calls for checking the previous submission before retrying. For a manually accepted _general task, run `dispatch ID`, finish the work in the accepting chat, send the linked done and run `ack ID --handoff-receipt <CHAT_LABEL>` with its actual label. Reserve discard for abandoned or misrouted mail. Park pending handoffs. Review held list, then use held retry ID after authorization or held discard ID after the operator chooses archival. If the host cannot associate a chat with the workspace, preserve the pending item and report the limitation. A private paired Agent Relay is the routine channel for authorized plans, bundles and artifact references. Public distribution and other protected effects require project-side approval.

**Host probes (2026-12-07).** Codex exec creates a headless session without a confirmed visible project chat. A queue invocation with `--resume` produced a warning; an enqueue ID alone does not establish delivery to a visible project. DeepSeek Harness 0.2.1.0 explicitly disables desktop account and local credential modules in `--profile headless`. Without DEEPSEEK_API_KEY the probe returned MISSING_CREDENTIAL. WorkBuddy with @tencent-ai/codebuddy-code 2.189.0 installs npm .cmd/.ps1 shims. Use `codebuddy install` for its native executable. CLI login is independent of the desktop. When unauthenticated, `codebuddy -p` returned zero, empty stdout and an error on stderr. A bridge must require a valid nonempty structured project result. Set `adapter.harness = "workbuddy"` on its fixed command bridge to enforce this check. With desktop login only, use manual poll on WorkBuddy or DeepSeek Harness.

**Private SSH Hub.** Bind the remote service to loopback port 56000. Each managed client uses a trusted local SSH alias and a loopback http-hub URL. Run `tunnel render --ssh-host ALIAS --platform windows|macos|linux` to view the SSH argv and the matching login-service template. `tunnel status` checks the listener and authenticated health locally. Install the template only on the intended device under the authorized user. A cloud client needs its own network path to the Hub.

### Waiting in the issuing project chat

An authorized implement operation covers Git repository refactoring, rewriting or shortening Markdown (including DECISION.MD), and cleaning temporary directories created by this task within its authorized workspace. Preserve unrelated changes and data. Irreversible deletion of user data, production databases or external assets/files, and unversioned deletion beyond the workspace, require a delete-data block. Outside-workspace writes still require separate approval. Before dispatch, the Sender reviews the requested effects in context. For a request combining local development and a reserved effect, assign the approved local work, tests and paired private Relay delivery under implement. Obtain a separate decision before the reserved step. For an unfamiliar remote refactor, review can first establish the impact. Preserve each receiver's local grants.

Use one host tool call for `bus.py --config CONFIG send ... --wait-reply`. The flushed sent receipt appears on stderr while the process waits. Read the combined JSON on stdout at completion. After a timeout or interrupted wait, resume with `wait-reply --reply-to TASK_ID`. Use a host-bound completion notification or keep the tool call blocking; a five-second read interval sets the polling cadence. Host delivery and network time affect actual wake latency. After blocked, surface the decision and resume with `wait-reply --reply-to TASK_ID --after-id BLOCKED_ID`. Ordinary timeouts are clean exits. The Executor reports blocked before pausing and done after completion against the original task, directly or through its credential-isolated result bridge. The Mailroom may archive independently.

## Worker project matching

Exact local bindings and exact directory names use their normal dispatch path. A missing scoped project returns `match-project` with up to 200 sorted direct-child candidates and their total count. The Inbox reads the requested alias and task as data. For a single clear match run `dispatch ID --target-project ALIAS --dry-run`, verify the existing workspace, then repeat without `--dry-run`. Duplicate targets across roots require operator resolution. For a general task the preview includes `workspace_candidates` when a scope exists. Explicit bindings retain their own authorization.

For ambiguous, incomplete or unmatched choices, park the item, send a linked blocked report with only shareable candidate aliases and immediately resume watch. Daemon parks unresolved matches. Only a task explicitly requesting a new project can use `dispatch ID --create-project` under local creation permission in headed-auto mode. On transfer record the receiving project's receipt with `ack ID --handoff-receipt RECEIPT`. The selected directory is local handoff metadata. Reply with `send --reply-to ID` and omit `--project` to inherit the original envelope project.

## 安装收尾权限

在原聊天展示 safety_policy_table，包含本机六项权限和跨目录约束。具备置顶收件箱的 GUI 同时展示置顶提醒。claude、codex-cli、codebuddy、headless、daemon、workbuddy 和 deepseek-harness 展示派单模板、回执、项目范围及各自的值守方式。执行者根据本机项目指令工作，遇到待确认动作时向原单回复 blocked。
