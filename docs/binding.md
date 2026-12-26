# 绑定游戏仓库，直接取回音频

请按接入包内的 README.md 在开发机安装客户端并完成配对。一个客户端可以服务多个游戏。主机负责生成，客户端负责将已授权的声音写到本机。只有使用接入包的 stdio 客户端才有下文的 5 个本地工具，直接连主机的 HTTP 或 stdio 仍可用主机工具检索、生成和下载。

## 1. 首次绑定

在要接收素材的**游戏仓库根目录**打开终端。核对项目名和目录，下面的示例假设主机默认工作区已有名为「渡口防线」的项目。若需创建新项目，拥有「项目管理」权限的设备可以在同一命令末尾加 `--create`。这需要显式填写 `--project`。

macOS 或 Linux：

```bash
client="$HOME/.soundbench/clients/soundbench/soundbench_client.py"
python3 "$client" bind . --name ford --project 渡口防线 --sfx game/audio/sfx --music game/audio/music --voice game/audio/voice
python3 "$client" bindings
```

Windows PowerShell：

```powershell
$client = "$env:LOCALAPPDATA\SoundBench\clients\soundbench\soundbench_client.py"
py -3 "$client" bind . --name ford --project 渡口防线 --sfx game/audio/sfx --music game/audio/music --voice game/audio/voice
py -3 "$client" bindings
```

- 使用 `install --name` 自定义服务名时，将 `clients` 下的 `soundbench` 替换为该服务名。使用免安装的 `setup` 时，直接指定原接入包里脚本的绝对路径。
- `--name ford` 是开发机上的绑定别名，默认使用仓库文件夹名。多个项目同名时选用不同别名。主机上的具体项目由工作区和项目名共同确定。
- `--workspace` 默认值为 `current`。其他制作工作区请填 `soundbench_list_projects` 返回的 `workspaces[].id`，并确认该工作区可写。只读存档可用于跨库取件。
- 省略输出参数时使用 `audio/sfx`、`audio/music` 和 `audio/voice`。路径相对于游戏仓库，统一写正斜杠。禁止绝对路径、上级目录、隐藏目录、符号链接、连接点和系统保留名称。
- 不要绑定磁盘根目录、包含多个游戏的父目录或保存凭据的目录。客户端和游戏应放在各自独立的目录。

首次绑定会写入游戏根目录的 `.soundbench.json`。此文件可以跟随游戏代码同步，不含密钥、服务器地址或开发机绝对路径。

```json
{
  "project": "渡口防线",
  "workspace": "current",
  "output": {
    "sfx": "game/audio/sfx",
    "music": "game/audio/music",
    "voice": "game/audio/voice"
  }
}
```

**换机只需授权一次。** 在新设备上完成配对，核对仓库中的配置后运行 `python3 "$client" bind . --name ford`，Windows 将 `python3` 换成 `py -3`。单独复制或拉取配置文件不会开放写入。已有映射与命令行参数冲突时会停止，不会改写仓库配置。若编辑了项目名或目录，检查后再次执行 `bind`。如果仓库移动到其他位置，先执行 `python3 "$client" unbind ford`，再从新位置绑定。解除绑定保留配置、已保存文件和本地取件记录。

## 2. 让 Codex 送达素材

> 使用 SoundBench 的本地绑定 ford，先找短促的刀剑格挡音。找到合适的现成素材就复用。否则生成一条 1 秒的金属格挡声，等任务完成后保存为 sword-block。报告实际保存路径、素材编号和校验结果，保留已有文件。

| 本地 MCP 工具 | 工作方式 |
| --- | --- |
| `soundbench_local_bindings` | 不带参数列出本机绑定。可传 `binding` 查询单个别名。检查 `enabled` 及对应的工作区、项目与输出路径。`cwd_match` 仅反映客户端进程所在目录，不能代替仓库和项目核对。 |
| `soundbench_local_search` | 用 `binding` 和 `q` 在绑定项目检索，可用 `limit`、`offset` 分页。显式加 `library` 可以在另一个已授权库检索。 |
| `soundbench_local_pull` | 传 `binding`、可选的文件基础名 `name` 和 `id`、`ids`、`job` 三者之一。只在批准的目录写入。 |
| `soundbench_local_history` | 用 `binding` 和 `name` 列出本机同名版本、相对路径和摘要。 |
| `soundbench_local_restore` | 另传正整数 `version`。先校验旧版，再作为新版本保存，保留原文件。 |

生成时，把绑定给出的 `workspace` 和 `project` 原样传给主机的生成工具。提交同一请求时沿用 `request_id`。取件示例中的编号需要换成实际返回的任务编号。

```json
{
  "binding": "ford",
  "job": "0123456789abcdefabcd",
  "name": "sword-block",
  "wait_seconds": 10
}
```

任务取件默认轮询 5 秒，每次可设置 0 至 20 秒。返回 `pending: true` 时，智能体继续使用原参数调用取件工具。任务完成后自动申请下载、校验、写入，返回 `status: "saved"` 和仓库相对路径。取消或失败的任务不会自动重跑。关闭智能体会话后没有后台取件进程，重新打开会话可用原任务编号继续。同设备任务可用 `job` 取件，其他设备的成品用素材编号 `id` 取件。

从全库复用时先调用 `soundbench_search_library`，再把选中条目的 `library` 和 `id` 同时传给本地工具。别名决定写到哪个游戏，库编号决定从哪里读取，不会改变主机的项目归属或扩大设备权限。

```json
{
  "binding": "ford",
  "library": "current",
  "id": "abcdef0123456789abcd",
  "name": "gate-open"
}
```

## 3. 文件、版本与安全

- 单条交付为 WAV，带分句信息的配音另附按采样帧计算的 SRT。绑定项目的单条素材也能用 `bundle: true` 取回 ZIP。跨库单条只用 WAV。多条或多候选任务默认交付 ZIP，最多 24 条，每次不超过 256 MiB。客户端核对 ZIP 内的音频摘要、清单和字幕，不会自动解压。需要将候选直接放入引擎时，分别按单个素材编号取回。
- 音效放入 `sfx`，配乐放入 `music`，配音及旁白放入 `voice`，混合类型的 ZIP 放入 `sfx`。每次交付附带同名的 `.soundbench.json` 来源记录，含素材编号、来源工作区与项目、SHA-256，以及主机提供的提示词、模型、种子等。历史导入素材可能没有提示词。提交游戏源码或公开分发前，请检查来源记录中的项目名、提示词和台词是否适合公开。
- `name` 为文件基础名，例如 `sword-block`。省略后用任务编号或首个素材编号。再次取回同一批素材时，会核对主机元数据和本地最新版本，未发生变化就复用已有文件。同名新内容以 `sword-block-v002.wav` 等文件名保留。恢复旧版同样生成新的文件名，游戏场景不会自动切换引用。遇到重名、文件被手工改动或校验失败会停止，请换一个新名称，勿删除原件。
- 如果切换分支后最新版本的媒体、字幕及来源记录全部缺失，用相同的名称和素材编号重新取件即可。客户端会分配新版本，保留旧索引。如果仅缺少部分文件，请用新名称取件，避免覆盖手工改动。版本索引写入失败时会撤回本次写出的文件，已有版本仍可使用。恢复时按索引中的实际版本号查找，编号缺失时会停止。
- 切换项目或输出目录并重新绑定后，新映射使用独立版本记录。版本索引和批准的目录仅保存在本机客户端的 `bindings` 目录中。其他开发机可通过主机素材编号重新取件，不能从别的设备读取本地文件。版本恢复需要本机保留相应媒体、来源记录及索引。主机下载凭据过期时，客户端会尝试按原素材重新申请，无需重复推理。
