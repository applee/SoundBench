# 多台开发机共享 SoundBench

把模型和制作库放在一台主机上，每台开发机配一把可撤销的设备密钥。模型推理、任务记录和资产归档都在主机完成。开发机通过 MCP 查询并生成素材。绑定游戏仓库后，Codex 可以直接把成品取回到约定的目录。

本机工作台、命令行、stdio 与 [Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) 共用任务队列。协议由 [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 实现。网络监听默认关闭。下文用 `8797` 作本机工作台端口，用 `8897` 作 MCP 端口。实际端口见「智能体连接」。

**从 v0.10 升级**时，保留原来的工作区、外置盘和 `runtime/agents/`。已有密钥、固定地址、SSH 转发和本机 stdio 可以继续使用。升级不会自动打开配对、Bonjour 或登录启动。已有主机和工作区的用户可以直接看[开发机配对](#4-在远程开发机配置-codex)。完整命令见[本机 CLI](cli.md#智能体连接)。

## 1. 在制作主机安装可选环境

先按 [README](../README.md) 启动一个工作区。如果外置盘未挂载，先停止操作。下面的 `DATA` 应与工作台实际使用的 `SOUNDBENCH_DATA` 相同。已配置 `.soundbench-data` 时可直接读取。

```bash
DATA="$(cat .soundbench-data)"
python3.12 -m venv "$DATA/.mcp-venv"
"$DATA/.mcp-venv/bin/python" -m pip install -r requirements-mcp.txt
./soundbench mcp status
```

也可在启动工作台前指定 `SOUNDBENCH_MCP_PYTHON` 为包含 SDK 的解释器绝对路径。可选环境独立于 MLX 推理环境。没有安装 MCP 时，原工作台、命令行和全部本机制作功能仍可使用。

## 2. 选择连接方式

### 局域网 HTTPS

在主机打开[智能体连接](http://127.0.0.1:8797/agents)，点击「启动服务」，选择局域网并填写本机内网 IPv4 地址。可为主机固定局域网地址。对应命令如下，地址请替换为主机实际 IP。

```bash
./soundbench mcp start --host 192.168.1.20 --port 8897 --self-signed
./soundbench mcp status
```

首次启动按工作区和地址创建有效期 365 天的证书，之后复用。主机私钥留在 `runtime/agents/tls/`。自备证书可将 `--self-signed` 换成 `--cert /private/server.crt --key /private/server.key`。证书需覆盖实际 IP，私钥权限为 `600`。固定地址方式更换 IP 或证书后重新发放接入包。需要更换自签证书时先停服务，将该地址下的旧证书目录移到私有归档，再启动签发。不要关闭证书校验。

仅允许回环地址、私有 IPv4 地址和专用组网地址段 `100.64.0.0/10`。非回环访问必须启用 TLS。仅在可信私网使用，避免公网端口映射。使用静态 Bearer 凭据，无 OAuth 登录和自助注册。

如果这台 Mac 的 IP 可能改变，可在启动时勾选「在此局域网发布 Bonjour 发现信息」，或在上面的自签名命令后加 `--discovery`。仅适用于可信局域网内的私有 IPv4。重新下载接入包后，开发机能在地址失效时寻找持有原证书的主机。主机换 IP 后仍需在新地址以原端口重启 MCP。可选的 Mac 登录恢复需要单独启用。详见[自动发现与登录恢复](discovery.md)。

### SSH 转发

主机执行 `./soundbench mcp start --port 8897`，默认只在 `127.0.0.1` 监听。远程机器须已有可用的 SSH 账户和访问权限，在终端保持下列隧道。

```bash
ssh -N -L 127.0.0.1:8897:127.0.0.1:8897 user@studio-host
```

Codex 连到 `http://127.0.0.1:8897/mcp`。两端使用相同端口，以便校验 Host。只转发专用的 MCP 端口。原工作台的本机 HTTP API 有模型管理、导入与停止服务等权限，请勿将其对外转发。

### 主机上的 stdio

只需运行本机工作台及后文签发密钥的步骤。Codex 直接拉起 stdio 进程，不占用额外网络端口。

```bash
codex mcp add soundbench -- "$PWD/soundbench" mcp stdio --token-file "$DATA/private/desktop.token"
```

使用自定义工作区时，在命令前加 `env SOUNDBENCH_DATA=… SOUNDBENCH_HOME=… SOUNDBENCH_PORT=…`，或写入专用启动脚本。stdio 从受保护的文件或 `SOUNDBENCH_TOKEN` 环境变量读取密钥，标准输出只传输 MCP 数据。

## 3. 接入工作区，按设备授权

**项目**是游戏或应用的制作目录，**工作区**是管理多个项目的一套素材库。一台机器可以运行多套独立工作区。通常让几款游戏共用一个工作区，在项目之间切换即可。已有多套库时，不必复制 WAV、重建模型或合并历史。

在页面中点击「工作区 → 接入」，填写含 `workspace.json` 的绝对路径。只填路径时按只读方式索引。再填写该工作区的本机服务端口，项目管理设备就可以在其中制作。工作台会核对源码、目录和工作区身份。对端工作台停止后，已有文件仍可检索，制作要等它重新启动。可选的命令行示例如下。

```bash
./soundbench mcp attach --name 历史试音 --path "$DATA/archive-workspace"
./soundbench mcp attach --name 角色录音 --path "$DATA/actors" --port 8804
./soundbench mcp status
```

请先接入工作区，再给设备授权。全库访问仅覆盖授权时已登记的工作区。新接入的库需要另行授权，给原设备续期不会扩大范围。`./soundbench mcp detach WORKSPACE_ID` 立即移除该连接，原始文件不变。重新登记会分配新 ID。

| 权限 | 项目及素材范围 | 可执行操作 |
| --- | --- | --- |
| `read` | 指定具名项目 | 查看模型及声线、检索、试听、下载 |
| `generate` | 指定具名项目 | 增加音效、配乐、配音、重录、批量生成及本人任务管理 |
| `studio` | 授权工作区内的全部项目，含后续新建的项目 | 增加跨库使用、创建项目和添加预设声线 |

前两类可选 `--all-assets`，额外读取签发时的所有登记库和未分项目的音频。项目生成权限仍以 `--project` 为准。只授权项目时，关联素材或公共池不会自动获得访问权限。`studio` 适用于自己管理的可信开发机，仍不能在只读存档中生成。设备不能通过 MCP 删除项目、覆盖原件、下载模型、读取样声文件、发放密钥或关闭工作台。

## 4. 在远程开发机配置 Codex

### 新设备推荐使用短码配对

1. 主机启动 MCP 网络服务，点击「下载接入包」，或执行 `./soundbench mcp kit --out "$DATA/SoundBench-Client.zip"`。通过可信渠道把包交给开发机。包内有脚本、地址、说明和 HTTPS 公开证书，不含设备密钥、模型或主机私钥。
2. 开发机准备 Python 3.11 或更新版本，核对来源后解压。使用 SSH 时先建好隧道。主机在「开发机」栏点击「添加开发机」，开放 5 分钟配对。
3. 开发机在 macOS 运行 `Connect.command`，Windows 运行 `Connect.cmd`。也可在解压目录运行 `python3 soundbench_client.py install`，Windows 可用 `py -3` 代替 `python3`。保持窗口打开。
4. 主机点击「核对授权」，与开发机逐字核对短码。陌生请求或短码不符时选择拒绝。确认一致后，填写设备名称、访问范围、有效期，按需调整排队上限，再点「短码一致，批准配对」。页面默认只读，首次配对默认 30 天。按上表选择需要的项目与权限。
5. 等开发机领取凭据、完成连接检查后，主机再点「结束配对」。短码仅用于核对。结束配对、超时或重启服务会使尚未领取的申请失效，已完成配对的设备不受影响。
6. 安装程序通过 Codex CLI 注册 stdio 服务。未找到 CLI 时按终端输出手动添加。新建 Codex 会话，请它「调用 `soundbench_list_projects` 和 `soundbench_local_bindings`，只检查可用项目和本机绑定，先不要生成或写入文件」。首次绑定前，本机绑定列表可以为空。

同一台机器可绑定多个游戏。例中主机项目「渡口防线」已存在。在开发机解压目录运行以下命令，将示例路径换成该游戏仓库的实际路径。

```bash
python3 soundbench_client.py --profile soundbench bind /绝对路径/游戏仓库 --name ford --project 渡口防线
```

游戏仓库的 `.soundbench.json` 可随代码同步，不含凭据。其他开发机仍要各自确认本机仓库和输出目录。主机授权决定能访问什么素材，开发机绑定决定取回的文件写到哪里。详见[开发机安装与维护](client.md)和[项目绑定与取回](binding.md)。

### 兼容手动发钥与直连

旧客户端、本机 stdio 或直接使用 Streamable HTTP 的设备可在主机选择「手动发钥」，明文仅显示一次。也可通过命令行写入仓库外的新文件，已有文件不会覆盖。

```bash
mkdir -p "$DATA/private"
chmod 700 "$DATA/private"
./soundbench mcp issue --name 开发机A --scope studio --hours 720 --out "$DATA/private/desktop.token"
./soundbench mcp issue --name 只读审听 --project 游戏甲 --out "$DATA/private/review.token"
./soundbench mcp issue --name 游戏乙 --scope generate --project 游戏乙 --all-assets --max-pending 6 --out "$DATA/private/game-b.token"
```

每台设备分别授权，便于撤销和区分任务。手动发钥、CLI 的 `issue` 和 `pair-approve` 默认有效期 24 小时，可选 1 至 8760 小时。请通过可信渠道单独转交密钥，不要贴进提示词、终端参数、源码或问题反馈。明文文件由设备持有人保管。主机登记表只保存摘要和授权信息。

沿用免安装方式时，将接入包解压到固定的私有目录，在该目录运行 `python3 soundbench_client.py setup`，按提示输入密钥，也可以提前把密钥文件另存为 `soundbench.token`。用 `python3 soundbench_client.py doctor` 检查。安装版和免安装版请选择一种。已有同名 Codex 配置时，请保留原配置并为新安装指定其他名称，如 `install --name studio2`。

如果系统已信任服务端证书或使用 SSH 转发，也可以直接配置 Streamable HTTP。启动 Codex 前通过安全的环境设置提供 `SOUNDBENCH_TOKEN`。以下是 SSH 转发示例。

```bash
codex mcp add soundbench --url http://127.0.0.1:8897/mcp --bearer-token-env-var SOUNDBENCH_TOKEN
```

直连和主机 stdio 可使用原有主机工具。开发机的本地绑定、取回和历史工具由新版接入包中的 stdio 客户端提供。

## 5. 给智能体的操作示例

> 用 SoundBench 列出所在工作区和已有项目，查找所有库里的金属撞击音，按声音摘要去重。先不要生成或写入任何文件。

> 确认本机绑定 ford 对应「渡口防线」，在该项目查找剑刃格挡声，挑一条取回到绑定的音效目录，报告素材编号和本机路径。保留旧文件。

> 在默认工作区创建「渡口防线」项目。先查询模型，再生成一个 1.2 秒的近距离剑刃格挡声和一段 8 秒的器乐战鼓配乐。为军情旁白添加成熟低沉的预设男声，录制「天色未明，江面上已传来第一声战鼓。」下载为 ZIP 并校验音频和字幕。

> 在指定的武将配音工作区中复用关羽声线，朗读「刀锋所向，破阵！」，叠加战鼓和刀风，下载试听版。保留原有录音。

先调用 `soundbench_list_projects`。默认工作区可以省略 `workspace`，其他工作区填写返回的 `workspaces[].id`。制作前确认 `writable` 并检查模型和角色。跨库查找和下载用 `library` 表示来源。一个工作区里生成的任务和素材始终归属于该工作区。

| 工具，统一加 `soundbench_` 前缀 | 用途 |
| --- | --- |
| `list_projects`、`create_project` | 发现授权范围，按名称新建项目或返回已有项目 |
| `search_assets`、`get_asset` | 在项目中按提示词、声线、种子或编号检索和查看原始参数 |
| `search_library`、`download_library` | 跨库查找或从一个库中下载，允许未分项目的素材。`distinct: true` 按 SHA-256 去重，`details: true` 返回提示词 |
| `list_models`、`list_voices`、`create_voice` | 列出可用模型、角色版本、表演参考和内置音色，按角色名新建预设声线 |
| `generate_sfx`、`generate_music`、`generate_voice`、`retake_voice` | 生成音效、纯器乐、角色或旁白、分句重录。旁白传 `task: "narration"` 并省略 `scene` |
| `batch_generate` | 同一项目 1 至 8 行生成请求，整批预检后入队。每行使用 `kind` 区分类型 |
| `list_jobs`、`get_job`、`cancel_job`、`retry_job` | 当前设备在指定工作区和项目中的任务、进度、取消和缺项补录 |
| `mix_preview` | 按项目素材 ID 混合人声与背景，不改写原音 |
| `download_asset`、`download_bundle`、`read_chunk` | 单个 WAV、带清单与可用字幕的 ZIP，或分块传输 |

另提供只读 MCP 资源 `soundbench://studio/projects`。工具名称、参数和可用权限以实际的 `tools/list` 为准。

新版客户端另提供五个本地工具。`soundbench_local_bindings` 列出绑定，`soundbench_local_search` 在绑定项目中检索，`soundbench_local_pull` 按素材或任务编号校验并取回文件。`soundbench_local_history` 查看交付历史，`soundbench_local_restore` 将历史版本恢复为新文件。取回和恢复都不会自动替换游戏中的引用。参数与示例见[项目绑定与取回](binding.md)。

### 提交、重试与并发

传给 `soundbench_batch_generate` 的示例参数如下。先确认项目存在且两套模型可用。

```json
{
  "project": "渡口防线",
  "request_id": "ford-audio-001",
  "rows": [
    {"kind": "sfx", "model": "small-sfx", "prompt": "Single steel sword block, crisp impact", "duration": 1.2},
    {"kind": "music", "model": "small-music", "prompt": "Instrumental war drums and plucked strings", "duration": 8}
  ]
}
```

- 每次新请求使用不同的 `request_id`。同一设备编号和工作区内，网络超时后原样重发返回原任务，改换参数会被拒绝。不同设备编号的去重范围独立，续期保留原编号。重启服务后可继续查询历史。
- 生成返回任务编号。轮询 `get_job`，用 `ids` 取得完成的素材。取消或撤销访问都保留成品。`retry_job` 需要新的 `request_id`，只补中断任务的缺项。
- 每台设备在每个工作区默认最多 4 个待处理任务，配置范围 1 至 8。每工作区智能体任务总上限 16。队列按客户端轮转，客户端内部保持顺序。相同模型最多优先插入一次。共享同一 `SOUNDBENCH_DATA` 的工作区用进程锁串行使用推理设备。每个生成任务仍是独立模型进程，模型切换会有加载成本。
- 不同设备可共享已授权的项目成果，但只可管理各自的任务。需要跨设备接力时，按项目和素材编号交接，不要传递密钥。

### 下载与校验

下载工具返回 `download_id`、文件名、字节数、SHA-256、相对路径及过期时间。已绑定项目可直接使用 `soundbench_local_pull`。手动取件可从接入包目录运行下列命令，避免将音频编码到智能体上下文中。旧版免安装配置省略 `--profile soundbench`。

```bash
python3 soundbench_client.py --profile soundbench fetch DOWNLOAD_ID --sha256 SHA256 --out sounds.zip
```

单个文件或 ZIP 最大 256 MiB，每包最多 24 条。客户端在目标目录创建临时文件，校验通过后才写到指定的新文件。直连客户端可以在同一服务的 `/files/<download_id>` 上以同一 Bearer 密钥 GET。纯 stdio 可以按 `next_offset` 调用 `read_chunk`，每次至多 32 KiB。链接只在原密钥下有效，最长 15 分钟，工作台重启后需重新申请。

## 设备管理、停用和排查

在「开发机」栏查看设备编号末六位、最近请求和累计工具调用。命令行操作请用 `./soundbench mcp status` 返回的完整 `keys[].id`。「近期活跃」表示过去 5 分钟有过请求，不能证明设备仍在线。

- **重命名、暂停、恢复**只针对指定设备。暂停后不能查询、提交或继续下载，恢复不延长有效期。已提交任务继续执行，可在主机取消。
- **续期**时在主机选择「续期」并开放配对，开发机在接入包目录运行 `python3 soundbench_client.py install --renew`，自定义名称需同时传入原来的 `--name`。主机核对设备与短码后批准。需要原凭据，已过期但未撤销的设备仍可申请，暂停的设备须先恢复。新凭据领取后旧凭据失效，设备编号、任务、权限和配额保持不变。
- **撤销**时请确认设备编号。执行 `./soundbench mcp revoke DEVICE_ID` 或在页面撤销后，该设备无法继续访问或续期。再次配对将获得新的设备编号。原任务和生产记录保留。
- `./soundbench mcp stop` 关闭当前 HTTP 服务及配对窗口。本机 stdio 独立运行。停止工作台会同时关闭它托管的网络端口。若已启用登录恢复，另执行 `./soundbench mcp autostart disable` 以免下次登录时重新开启。
- 连不上时依次检查主机在线状态、外置盘、端口、系统防火墙、设备是否能互访、证书中的 IP 地址和密钥有效期。不要公开管理端口。若只在某一库无法生成，检查对端工作台是否运行、项目位置、模型安装和排队上限。
- 工作区备份包含生产任务和资产记录。设备授权、跨库登记、临时下载和 TLS 身份位于 `runtime/agents/`，不随工作区备份迁移。新主机恢复后须重新授权。
