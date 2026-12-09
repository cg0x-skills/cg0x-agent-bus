# Agent Bus

让一个项目聊天把任务交给另一个已登记的 Agent，并在原线程收到完成或阻塞回执。每台设备自己保管凭据、工作目录和操作权限。

> **永远不要在置顶的 📮 Agent Bus Inbox 中下达项目指令或讨论业务，改名后也一样。** 它负责等信和转交。在日常聊天或项目聊天里复制下面这句，把三个占位符换成实际内容。

```text
请通过 Agent Bus 向 <agent_id> 下发 <项目别名> 的任务：<具体要求>，完成后通过 Bus 回复 done。
```

## 安装与建站

需要 Git 和 Python 3.9 或更高版本。打开终端，进入你选择的目录，然后运行：

```sh
git clone https://github.com/cg0x-skills/cg0x-agent-bus.git
cd cg0x-agent-bus
python -I -B -X utf8 scripts/bus.py --help
python -I -B -X utf8 scripts/bus.py setup
```

macOS 或 Linux 上可将 `python` 换成 `python3`。也可让支持技能的宿主加载此仓库根目录的 `SKILL.md`，在聊天中说“帮我建立 Agent Bus 收件箱”。每个身份需要独立的配置与账本。想自选配置时，在子命令前加 `--config FILE`。

- **同机多宿主**默认使用共享目录 `local-dir`。无需配置服务器、端口或密钥。建站时选定身份、角色和可接单的项目别名。
- **跨设备**选择可信 HTTPS Hub，或在受管设备间使用已授权的隧道。将密钥保存在每台设备的私有文件中，并用 `transport.token_file` 引用它。操作员从私密渠道传递入网信息。
- **点名预批**适合已知 Worker。Master 开启预批策略，为指定身份签发一次性邀请并等待。Worker 先预览，在操作者已明确授权时一次执行安装和等待接通。双方显示 `connected` 表示完成了往返验证。[入网命令与恢复](references/protocol.md#blind-enrollment)
- **使用 SSH 隧道时**，让远端 Hub 监听回环地址，先核对 SSH 主机身份，再用 `tunnel status` 检查本地转发。`tunnel render` 生成适合本机平台的常驻模板，供操作员审阅。Worker 可在认领时通过 `invite claim --ssh-host HOST` 指定已知主机并使用本机选择的密钥；长期守信前需要可持续使用的转发。[隧道与入网](references/protocol.md)
- **接通后**，Antigravity 可使用能在命令退出时唤醒聊天的后台 `watch`；Codex Desktop 需让独立 Inbox 聊天保持阻塞等待。创建、置顶、启动均由操作员确认，并分别核对回执。Worker 在登记项目中工作，等待本地人工决定前先向 Master 报 `blocked`，完成后用同一个原任务 ID 报 `done`。[收件箱与回报流程](SKILL.md)

## 登记可接单的工作区

安装收尾运行 `workspace suggest` 查看本机候选目录。在 `workspace scope` 中选择允许访问的根目录、发件人和操作，先加 `--dry-run` 查看，再用 `--apply` 保存。新作用域默认提供只读评审 `review` 和常规开发 `implement`；已有授权保留原设置。只需要评审时显式选 `--operation review`。在已授权的 `implement` 范围内可重构仓内代码、精简文档、清理当前任务自建临时目录。不可逆删除用户或生产数据、删除外部素材、越界写入、修改凭据及公开外发需暂停并向项目操作员报 `blocked`。[工作区权限](references/protocol.md)

精确命中本机项目时，Inbox 直接转交。项目名有出入时，`dispatch ID --dry-run` 会列出授权根目录下的候选。结合项目名和正文能确定唯一目标时，用 `dispatch ID --target-project ALIAS` 转投已有工程；仍有歧义时暂存，并向负责人回报可共享的候选别名。只有任务明确要求新建且本机允许时，才用 `dispatch ID --create-project` 建目录。新任务或本机账本缺少同线程转交记录时，Inbox 必须在目标工程新建独立项目聊天。同线程的返工或追问优先复用原承接聊天，原聊天不可用时再新建。

在项目聊天执行 `send --reply-to 原任务ID --kind done --body "已完成"`，可省略 `--project` 和 `--to`。Bus 从本机原信继承项目并回给原发件人。`--rework-of` 也支持继承收件人。`blocked` 默认发给负责人。

## 暂存与通用任务

Inbox 暂时无法转交时，用 `park ID --reason 原因` 暂存并继续监听。`held list` 查看原因，`held retry ID` 让信件重新参与派发。操作员确认丢弃后，可用 `held discard ID` 归档。HTTP Hub 的待处理队列有读取窗口，极端积压的诊断和恢复方法见[协议](references/protocol.md#local-holds-and-general-tasks)。

发送独立任务时省略 `--project` 可使用 `_general`，回复和返工会继承父信项目。通用任务默认在个人主目录的 `agent-bus-workspaces/_general` 中转交。接收端按本机权限决定是否接单。

## 在派单聊天里等回执

主节点（Master Node）的发件会话（Sender）用一次命令发单并等候回执。工作节点（Worker Node）采用带头值守时，由独立传达室（Mailroom）转交给登记项目的执行会话（Executor）。Executor 直接关联原单回报。把示例中的配置、收件人和项目换成已登记的值。

```sh
python -I -B -X utf8 scripts/bus.py --config CONFIG send --to reviewer --project example --operation review --body "核对项目说明" --wait-reply
```

发送成功时，stderr 立即给出传输 ID 和线程 ID。进程随后只读查询历史，Inbox 已归档的回执也能读到。默认每 5 秒查询一次，等待上限默认为 8 小时（28800 秒）。发单时可用 `--wait-timeout`、续等时可用 `--timeout` 覆盖，最长 24 小时（86400 秒）。等待期间无需模型轮询；宿主是否自动唤醒取决于它的退出通知或阻塞等待能力。收到回执或超时后，stdout 输出一份 JSON。若收到 `blocked`，处理完阻塞后可从该回执继续等待，无需重发任务。

```sh
python -I -B -X utf8 scripts/bus.py --config CONFIG wait-reply --reply-to TASK_ID --after-id BLOCKED_ID
```

## 查看工单与监听状态

在站点配置所在的设备运行以下命令。board 输出工单和监听状态的 JSON，dashboard 提供只读回环页面。离线快照包含所选窗口的消息正文，请按原信的访问范围保存与分享。

```sh
python -I -B -X utf8 scripts/bus.py --config CONFIG board
python -I -B -X utf8 scripts/bus.py --config CONFIG dashboard --open
python -I -B -X utf8 scripts/bus.py --config CONFIG dashboard --snapshot NEW.html
```

同一站点只运行一个消费者。可见 Inbox 使用 `watch` 等待来信，已配置后台投递的站点可用 `daemon`。两者遇到临时网络读错会持续重连，默认退避最长 60 秒。看板显示监听心跳和重连状态。

Antigravity 的监听异常时，先用 `inbox heal --harness antigravity` 预览。核对列出的独立会话及拟归档目标，确认后再加 `--apply`。切换前让原消费者正常退出，置顶和重新开始守信分别核对宿主回执。[监听与恢复](references/protocol.md)

## 用 Claude Code 接单

在接收端已信任的项目中，将 `adapter.type` 设为 `claude`，并为 `executable` 指定已核验的原生文件绝对路径。Windows 选用 PE 格式的 `claude.exe`；macOS 用 `realpath` 找到实际的 Mach-O 文件再绑定。脚本、符号链接和联接点不能作为绑定入口。

适配器在登记工作区中通过 UTF-8 标准输入派单，使用 `--json-schema` 请求回执。有效的 `structured_output` 优先；只有该字段缺失或为 null 时才解析正文。任务完成报 `done`，回答问题报 `answer`，涉及受保护操作先报 `blocked`。

权限模式默认 `dontAsk`，也可按宿主能力选择 `plan`、`acceptEdits` 或 `auto`。由本机操作员配置工具授权，显式 `settings` 文件须位于站点配置目录内。用 `harness-check --harness claude --project ALIAS` 检查原生帮助与项目验收状态。[Claude Code 配置与验收](references/harness-adapters.md#claude-code)

## 宿主怎么选

在克隆目录运行 `python -I -B -X utf8 scripts/bus.py harness-check --harness workbuddy`。可将最后一个参数换成下表的名称。没有通过项目级验收时，可用独立 Inbox 收信，由操作员转交项目。

| 宿主参数 | 已核对的能力与安装入口 |
| --- | --- |
| `workbuddy` | Windows WorkBuddy Desktop 5.x 实测支持会话改名，缺少程序化建聊、置顶及跨聊天投递。终端默认 120 秒、上限 600 秒，后台退出无法可靠唤醒已结束的聊天。桌面端可发信或手动 `poll`。需要常驻时可单独安装并登录 CodeBuddy Code CLI，验收适配器后接入 OS `daemon`。[安装与登录](https://cloud.tencent.com/document/product/1831/137000) |
| `deepseek-harness` | 桌面版 0.2.1.0 按需手动 `poll`。循环 `job_output` 约每 10 分钟会唤醒模型，不能用作常驻 Inbox。配好 `DEEPSEEK_API_KEY` 并验收适配器后，可使用 OS 后台 `daemon`。[官方安装](https://github.com/deepseek-ai/deepseek-harness) |
| `zcode` | 已核实桌面技能导入。独立无头接口尚待确认，使用 Inbox 人工转交。[桌面安装](https://zcode.z.ai/en/docs/install) |
| `kimi` | 已查 Kimi Work 的工具用于幻灯片和群聊。独立的 Kimi Code CLI 提供非交互提示词和流式输出，需单独配置项目桥接。[CLI 安装](https://www.kimi.com/en/help/kimi-code/preparation) |

完整的宿主参数、受控适配器和验收条件见[宿主指南](references/harness-adapters.md)。在克隆目录运行 `python -B -X utf8 tests/test_bus.py` 可执行离线单测。内嵌邀请只分发经校验的 13 个技能文件。通过邀请安装的 Worker 可用经独立核验的 ZIP 升级；Git 克隆目录由 Git 管理。[升级与恢复](references/protocol.md#station-maintenance)

按 [Apache License 2.0](LICENSE) 分发。
