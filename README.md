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
- **接通后**在原聊天确认创建独立可见的 **📮 Agent Bus Inbox**、置顶并运行 `watch`。可从回执分别核对创建、置顶、开始等待三个动作。Worker 在登记项目中处理任务，用来信传输 ID 关联 `done` 或 `blocked`。[收件箱与回报流程](SKILL.md)

## 宿主怎么选

在克隆目录运行 `python -I -B -X utf8 scripts/bus.py harness-check --harness workbuddy`。可将最后一个参数换成下表的名称。没有通过项目级验收时，可用独立 Inbox 收信，由操作员转交项目。

| 宿主参数 | 已核对的能力与安装入口 |
| --- | --- |
| `workbuddy` | 已查 Windows 桌面版附带的 CLI 缺少依赖。可单独安装腾讯 CodeBuddy Code，再验收无头派单。[安装与登录](https://cloud.tencent.com/document/product/1831/137000) |
| `deepseek-harness` | 已查 Windows 桌面版的原生启动器和 headless 帮助会初始化 profile。项目级自动派单还需实际往返与归档回执。[官方安装](https://github.com/deepseek-ai/deepseek-harness) |
| `zcode` | 已核实桌面技能导入。独立无头接口尚待确认，使用 Inbox 人工转交。[桌面安装](https://zcode.z.ai/en/docs/install) |
| `kimi` | 已查 Kimi Work 的工具用于幻灯片和群聊。独立的 Kimi Code CLI 提供非交互提示词和流式输出，需单独配置项目桥接。[CLI 安装](https://www.kimi.com/en/help/kimi-code/preparation) |

完整的宿主参数、受控适配器和验收条件见[宿主指南](references/harness-adapters.md)。在克隆目录运行 `python -B -X utf8 tests/test_bus.py` 可执行离线单测。内嵌邀请只分发经校验的 11 个技能文件。通过邀请安装的 Worker 可用经独立核验的 ZIP 升级；Git 克隆目录由 Git 管理。[升级与恢复](references/protocol.md#station-maintenance)

按 [Apache License 2.0](LICENSE) 分发。
