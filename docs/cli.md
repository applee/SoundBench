# 本地命令行与 HTTP API

从仓库根目录使用 `./soundbench --help`。命令行按需启动本工作区的服务，输出 JSON。导入 WAV 的相对路径以调用时的当前目录为准。CLI 只向回环地址发请求。仅手动检查更新和显式下载或续传时，服务会访问公开模型源。

## 智能体连接

以下 `./soundbench mcp` 命令在**制作主机**的仓库根目录运行。`./soundbench mcp --help` 可列出子命令。管理页面在本机工作台的「智能体连接」。原有固定地址、SSH 转发、stdio 和设备授权在 v0.11 仍然可用。权限和工作区示例见[主机接入说明](agents.md)。

### 启动并配对开发机

下例适用于可信局域网。将 IP 换成主机实际的私有 IPv4，`DATA` 指向已挂载的数据目录。接入包写到仓库外的新文件。

```bash
DATA="$(cat .soundbench-data)"
./soundbench mcp start --host 192.168.1.20 --port 8897 --self-signed
./soundbench mcp kit --out "$DATA/SoundBench-Client.zip"
```

把接入包交给开发机。主机打开 5 分钟配对窗口后，在开发机运行包内的 `Connect.command`、`Connect.cmd` 或 `python3 soundbench_client.py install`。等开发机显示短码后，在主机查看 `pairing.requests`。

```bash
./soundbench mcp pair-open
# 等开发机发起申请
./soundbench mcp status
```

逐字核对两端短码，确认是预期设备后，将 `CODE` 替换为匹配的短码再批准。下面的示例允许在「渡口防线」生成，另外还可查询和下载授权时已登记的所有库。

```bash
./soundbench mcp pair-approve CODE --name 开发机A --scope generate --project 渡口防线 --all-assets --hours 720
# 等开发机领取凭据并完成检查
./soundbench mcp pair-close
```

不认识的申请用 `./soundbench mcp pair-deny CODE` 拒绝。关闭配对或超时将使未领取的申请失效。开发机安装、更新和检查见[客户端说明](client.md)。让 Codex 自动取回成品，还需在**开发机**确认各游戏的[项目绑定和输出目录](binding.md)。

### 主机命令速查

表中命令都以 `./soundbench mcp` 开头。`DEVICE_ID` 取自 `status` 的 `keys[].id`。`WORKSPACE_ID` 为登记的工作区编号。

| 子命令 | 用途 |
| --- | --- |
| `status` | 查看服务地址、工作区、配对请求、设备授权及最近活动 |
| `start [--host IP] [--port PORT]` | 默认仅监听 `127.0.0.1`。非回环地址须加 `--self-signed` 或 `--cert FILE --key FILE` |
| `start --host IP --port PORT --self-signed --discovery` | 在 macOS 的指定私有局域网接口启用 Bonjour。需要重新下载接入包 |
| `autostart enable`、`autostart status`、`autostart disable` | 可选的 Mac 登录恢复，启用前须启动发现模式。限制及换网处理见[自动发现与登录恢复](discovery.md) |
| `stop` | 结束当前网络监听和配对。保留本机 stdio、已有设备授权和登录设置 |
| `attach --name NAME --path DIR [--port PORT]`、`detach WORKSPACE_ID` | 登记或移除工作区。省略制作工作台端口时只读。新登记的库需新授权 |
| `kit --out FILE` | 导出当前服务的开发机接入包，不含设备密钥 |
| `pair-open`、`pair-close`、`pair-deny CODE` | 开放、结束配对或拒绝指定申请 |
| `pair-approve CODE --name NAME` | 批准首次配对，权限参数同 `issue` |
| `pair-renew CODE DEVICE_ID [--hours 720]` | 在开发机运行 `install --renew` 后，核对短码和 `renew_id` 再批准。领取时旧凭据失效，权限和任务归属不变 |
| `rename DEVICE_ID --name NAME`、`pause DEVICE_ID`、`resume DEVICE_ID` | 改名或临时停用、恢复访问。暂停期间有效期照常计算 |
| `revoke DEVICE_ID` | 撤销访问，不取消已提交的任务。再次授权将分配新的设备编号 |
| `issue --name NAME --out FILE` | 手动签发密钥，写入仓库外的新私有文件。不要将密钥写在命令行中 |
| `stdio [--token-file FILE]` | 本机 stdio 连接。省略文件时从 `SOUNDBENCH_TOKEN` 读取 |

`issue` 和 `pair-approve` 都默认只读且有效期为 24 小时。可用 `--hours` 设置 1 至 8760 小时，用 `--max-pending` 设置 1 至 8 个排队名额，默认 4 个。按以下范围授权。

- `--scope read --project 项目名` 可查询和下载。可重复传入 `--project`，也可用 `--all-assets` 读取现有登记库的全部素材。
- `--scope generate --project 项目名` 可在指定项目生成。`--all-assets` 只扩大读取范围。
- `--scope studio` 适合可信的自有开发机，可读取已登记库的全部素材，在可写工作区创建项目、添加预设声线并在已有或后续新建项目中生成。

以下工作台 API 仅供可信本机使用，不要转发管理端口。`/api/agents` 用于本机管理，`/api/agent-bridge` 和 `/api/agent-peer` 用于本机进程通信。独立网络端口提供 `/mcp` 和有时效的 `/files/<download_id>`，另在配对窗口内接受 `POST /pair` 发起申请和查询结果。授权操作只在主机完成。

## 复用原声并追溯外部加工

假设本地有石块落水、溅水两份原料，以及用其他软件混好的成品。先导入原料。下面用 Python 从返回的 JSON 中提取 ID，也可直接复制结果里的 `id`。

```bash
read_id() { python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])'; }
A=$(./soundbench import ./stone.wav --project 山谷 --title 石块 --collection 环境 | read_id)
B=$(./soundbench import ./splash.wav --project 山谷 --title 水花 --collection 环境 | read_id)
M=$(./soundbench import ./mix.wav --project 山谷 --title 石块落水 --usage game \
  --parent "$A" --parent "$B" --ref production/pond.json | read_id)

./soundbench update "$A" --also 剧场
./soundbench annotate "$A" --project 剧场 --collection 道具 --role 船夫 \
  --action 落水 --tag 近景 --tag 石头 --notes '第二场' --rights '使用范围待核实'
./soundbench annotate "$M" --target audio/pond.wav
./soundbench show "$A" --project 剧场
./soundbench show "$M"
```

`show` 的 `sources` 是直接原料，`outputs` 是直接引用它的成品。`parents` 保留原料 ID。`--ref` 只登记说明或路径。可浏览的只读配方来自迁移时显式校验并复制的档案。

`--project` 设主项目，空字符串代表通用素材。`update --also` 和 `annotate --tag` 各自替换整组值，可重复传入，清空使用 `--clear-also` 和 `--clear-tags`。解除关联后保留该项目的标注，再次关联时恢复。

## 查找与导出

```bash
./soundbench projects
./soundbench status
./soundbench search '船夫 石头' --project 剧场
./soundbench search '落水' --field tags
./soundbench search 'audio/pond.wav' --field path
./soundbench search 'rain' --field prompt --kind generated --limit 25 --offset 0
./soundbench search 1234 --field seed
./soundbench search --usage game --collection 环境
./soundbench search --clip take01 --at 1.95 --tolerance 0.1
./soundbench favorite "$M"
./soundbench list --favorites
./soundbench export "$M" --name pond --start 0 --fade-in 3 --fade-out 50 \
  --normalize --gain-db -2 --channels 2 --rate 48000
./soundbench history
```

- `search` 返回 `total`、`limit`、`offset` 和 `items`，默认每页 50 条，上限 100。`list` 保留原有数组格式，默认收集全部分页。列表不传波形。
- `--field all` 以空白分词，各词须出现在同一项目视图中。`prompt` 搜原文或实际输入，`tags` 搜分组、角色、动作或标签，`event` 搜事件与片段编号，`path` 搜目标和配方。`id`、`batch`、`sha256`、`revision`、`weights_sha256`、`seed` 与 `prompt_id` 适合精确检索。`prompt_id` 由原文和实际输入共同确定。
- `--usage` 支持 `source` 生成音效、`music` 背景音乐、`voice` 角色配音、`narration` 语音旁白、`game` 游戏成品、`take` 加工候选、`baseline` 基准录音和 `import` 普通导入。`--kind` 只区分 `generated` 和 `import`。
- 起止时间按秒，淡入淡出按毫秒。默认导出整段。已在“剧场”保存剪辑后，运行 `./soundbench export "$A" --project 剧场 --saved-edit`。命令中的显式参数会覆盖已存值。找不到剪辑就停止，避免误用整段。
- `./soundbench evidence "$M" 0` 读取关联的第一份已归档文本。支持的序号见详情中的 `archived_refs`，从 0 开始。

- 配音可用 `--character` 精确筛选角色名，`--profile` 指定音色版本 ID，`--scene` 筛选台词用途。按原文或实际读法查找时使用 `--field prompt`。默认全文搜索也可查情绪名称、表演样声 ID 或读音设置，如 `jiang4`。

## 管理本机模型

`models` 返回音效和配乐列表 `models`、项目默认值 `defaults` 和语音模型状态 `speech`（预设）、`design`（原创样声）和 `clone`（固定声线）。`model list` 查询模型库本身，包含翻译模型、安装位置、空间、修订、各安装版本与传输任务。两者均不联网。

```bash
./soundbench model list
./soundbench model verify medium
./soundbench model test medium
./soundbench model test translation
```

准备模型时，先用以下任一命令预览。`download` 会优先复用校验通过的本机文件，`install` 仅从本机复制。`--activate` 表示本次安装完成后立即启用，省略时只登记版本。

```bash
./soundbench model download small-sfx --activate
./soundbench model install small-music "/path/to/stable-audio-3-small-music"
```

核对 `revision`、`origin`、`inputs`、`target`、`download_bytes`、`reuse_bytes`、`source_bytes` 和 `fits`。确认后，保留相同参数并追加 `--apply` 和刚才返回的 `token`，例如下方第一行。目录、来源、修订或启用选项变化时请重新预览。`token` 用于确认计划，无需将 Hugging Face 凭据传入工作台。

```bash
./soundbench model download small-sfx --activate --apply "<预览返回的 token>"
./soundbench model status "<安装任务 ID>"
./soundbench model pause "<安装任务 ID>"
./soundbench model resume "<安装任务 ID>"
./soundbench model wait "<安装任务 ID>" --timeout 3600
```

`resume` 也可重试失败的传输。`wait` 在安装完成时返回成功码，暂停、取消、失败和等待超时均返回非零。`model cancel ID` 取消未完成的任务并清理其暂存文件。请区分这里的安装任务和 `jobs` 列出的音频生成任务。

```bash
./soundbench model check medium
./soundbench model download medium --revision "<检查返回的 40 位修订号>"
./soundbench model verify medium --slot "<安装任务 ID>"
./soundbench model test medium --slot "<安装任务 ID>"
./soundbench model use medium "<安装任务 ID>"
./soundbench model use medium original
./soundbench model storage "/path/to/existing-folder"
./soundbench model storage --default
```

只有 `check` 会主动查询上游版本。新版本也须预览并显式安装。`use` 校验后更新共享模型库的启用版本，`model-default` 只修改单个项目的默认型号。`storage` 不迁移已安装版本。安装位置、断点续传、兼容范围和离线准备见[模型管理](models.md)。

## 可选本地生成

```bash
./soundbench translate '一声短促的金属碰撞声，近距离，无音乐'
./soundbench generate '金属碰撞' --caption 'One dry metal impact, close up' \
  --project 剧场 --collection 道具 --duration 1.5 --count 2 --seed 100 --steps 8
./soundbench models --project 剧场
./soundbench models --verify
./soundbench model-default sfx small-sfx --project 剧场
./soundbench model-default music small-music --project 剧场
./soundbench generate '古琴、竹笛与琵琶，稀疏的战鼓，无人声' --task music \
  --project 剧场 --duration 48 --model small-music --bpm 80 --meter 4/4 --structure loop
./soundbench search --usage music --model small-music --project 剧场
./soundbench jobs
```

不指定 `--task` 时为 `sfx`。音效时长 0.3 至 60 秒，背景音乐从 4 秒起，Small Music 最长 120 秒，Medium 最长 380 秒。每批 1 至 8 条。默认等待批次结束。`--no-wait` 立即返回任务 ID。`job ID` 查询单次任务，`wait ID` 继续等待，`cancel ID` 取消未完成部分。超时只结束等待。重启不会自动重跑未完成任务。`retry ID` 只补齐未完成的变体，保留旧记录，新任务从缺失的种子开始。旧工作台的归档任务无法重试。更换权重后需重新核对参数。种子相同也不保证跨模型修订和运行库逐样本相同。

## 角色与旁白

用 `voice list` 查看预设、项目样声和版本，`voice save` 保存完整音色，`voice plan` 预览读法。`generate --task voice` 和 `generate --task narration` 接受 `--profile` 指定的版本，批次大小为 1–4。时长由朗读内容决定，无需设置时长、步数或英文输入。`voice export` 按素材 ID 输出原声、逐段 WAV、字幕与参数清单。`voice design` 生成样声，`voice reference` 保存有权使用的本项目原件和逐字稿，`voice save --reference` 绑定样声。`voice batch` 预检剧本，带 `--apply` 提交。`voice batches`、`status`、`cancel`、`retry` 和 `deliver` 用于批次管理和选版。参见[完整命令示例](voice.md)。

- `voice list` 还会返回 `performances`、`rehearsals`、`directions`、`protection`、`weights`、`max_beats` 和 `polyphones`。用 `voice rehearse --profile 版本ID --emotion 紧迫 --project 海港` 排练。自定义情绪请附上单段示范台词。
- `voice plan` 和 `generate` 可传 `--pronunciation '重#1=zhong4;重#2=chong2'`。固定角色用 `--performance 表演样声ID` 或唯一的 `--emotion 情绪名` 选定排练。
- `voice plan` 与 `generate` 同时支持 `--protection natural|identity|steady|balanced|forward|open` 和 `--beats 'JSON数组'`。整句表演用 `--performance`，分句表演把样声 ID 和策略放到各段内。选择 `--audition` 时初始数量必须为 2 或省略。再加 `--contrast 策略` 可让每对候选使用相同种子。详见[分句表演](voice.md#分句表演)。
- `voice assess --project 海港 --guide 样声ID` 检查同项目的排练样声，可重复指定 `--guide`。默认不会主动检查所有排练。
- `voice assess --project 海港 --item 素材ID` 对比一条录音。换成 `--batch 批次ID` 对比整个已完成批次。加 `--saved` 只查询缓存，无结果时 `report` 为空。

- `voice editor ID` 查看同句录音、分段波形及可缩短的近静音。`voice retake ID --part 2` 只重录第二段，`--contrast` 会自动开启两档对照。`voice compose ID --parts JSON数组` 另存组合。以上命令均在原项目中使用 `--project`。
- `voice mix ID --project 海港 --layers JSON数组` 同时保存五种试听结果，`voice mixes ID --project 海港` 查看本句记录。参见[混音示例](voice.md#战场混音)。

## HTTP

地址默认为 `http://127.0.0.1:8797`。浏览器应从相同来源调用。写操作需要 `X-SoundBench: 1` 和正确的 `Content-Type`。本机脚本建议先读取 `/api/ping`，并把返回的 `instance` 值放入 `X-SoundBench-Instance`。CLI 已做校验。实例检查用于识别工作区，不能当作用户认证。

| 请求 | 内容 |
| --- | --- |
| `GET /api/ping`、`GET /api/summary?since=版本号` | 服务身份、能力、统计、项目、片段和近期任务。无变化时只返回版本 |
| `GET /api/items?q=stone&limit=50&offset=0` | 分页。查询参数与 CLI 同名，收藏用 `favorite=1` |
| `GET /api/items/ID?project=项目名` | 当前项目的标注、剪辑、原料、成品、路径与波形 |
| `GET /api/items/ID/evidence/0` | 已校验的配方文本，只按关联序号访问 |
| `GET /api/audio/ID`、`GET /api/file/导出ID` | 库中 WAV、已导出的 WAV |
| `GET /api/jobs`、`GET /api/jobs/ID`、`GET /api/history` | 所有任务、单次任务、交付记录 |
| `POST /api/import?title=名称&project=项目名` | `audio/wav` 二进制正文，查询参数可重复指定 `parent` 或 `ref` |
| `POST /api/project`、`POST /api/update` | `{"name":"剧场"}` 新建项目，按素材 ID 修改共享字段 |
| `POST /api/annotate` | `id`、`project`、`data`，仅替换提供的项目标注字段 |
| `POST /api/preview`、`POST /api/export` | `id` 和 `settings`。试听返回 WAV，导出返回路径、摘要与实际设置 |
| `GET /api/voices?project=Demo` | 本项目音色、样声、排练、表演预设、声线策略、分句上限与语音模型状态 |
| `POST /api/voices/rehearse` | `project`、`profile`、`emotion`，可选 `seed`、`prompt`。返回表演样声记录，仍通过样声接口试听 |
| `POST /api/voices/editor` | `project`、`id`。返回 `candidates` 和 `segments`，其中 `pauses` 按本段内采样帧计，`max_ms` 为最多可缩短毫秒数 |
| `POST /api/voices/retake` | `project`、`id`、从 1 开始的 `part`。可选 `performance`、`stress`、`protection`、`contrast`、`seed`、`collection`、`title`、`count`。返回录制任务 |
| `POST /api/voices/compose/preview`、`POST /api/voices/compose` | `project`、`id`、`parts`、可选 `title`。每段含 `source`，可选 `pause_ms`、`cuts`。每处缩短由从 0 开始的 `index` 和正整数 `remove_ms` 指定。预览返回 WAV，保存返回独立素材 |
| `POST /api/voices/mix/preview`、`POST /api/voices/mix` | `project`、`id`、`layers`，可选 `name`、`voice_at_ms`、`tail_ms`、`voice_db`、`duck_db`。预览可指定 `mode`，返回 WAV。保存返回版本、配方、摘要和统计 |
| `GET /api/voices/mixes?project=项目名` | 项目试听记录，加 `id=素材ID` 只看本句 |
| `GET /api/voices/mixes/版本ID?project=项目名&mode=mix` | 下载已校验的对齐 WAV。`mode` 可选 `dry`、`bed`、`direct`、`mix`、`mono`，默认 `mix` |
| `POST /api/voices/assess` | `project` 和 `item`、`batch`、`guides` 三选一。`guides` 是 1–128 个不重复的排练 ID 组成的数组。`saved=true` 只读查询。返回 `cached` 和 `report` |
| `POST /api/voices/design` | `project`、`label`、`style`、`prompt`，可选 `seed`。返回含 ID 的原创样声记录 |
| `POST /api/voices/reference` | `project`、`item`、`label`、`prompt`（逐字稿）、`rights`（授权记录）和布尔值 `consent=true` |
| `GET /api/voices/reference/ID?project=Demo` | 当前项目的样声 WAV |
| `POST /api/voices/save` | `project`、`name` 和一个声源。预设使用 `speaker`，可选 `style`、`emotion`、`pace`。固定声线使用 `reference` 样声 ID。均可传 `readings` 对象。同名音色另存新版本必须传最新 `previous` ID |
| `POST /api/voices/directions` | `project`、`profile`、`prompt`、`name`、`beats`，可选 `pronunciation`、`pause_ms`。按当前音色版本保存表演预设。返回不含台词的 `steps`，重复保存相同设置复用原记录 |
| `POST /api/voices/preview` | 传 `speaker` 或 `project` 与 `reference`，加单行 `prompt` 及可选音色设置。返回本机试听缓存地址，不创建任务 |
| `POST /api/voices/plan` | 与语音生成相同的 `project`、`task`、`profile`、`prompt` 和表演选项。返回原文、实际读法和分段 |
| `POST /api/voices/export` | `{"id":"素材ID"}`，返回分段包路径、段数和摘要 |
| `POST /api/voice-batches/plan` | `project`、`name`、`script` 字符串。查看 `rows`、`guides`、`takes`、`max_takes`、`errors`、`missing`、`ready`、`token` |
| `POST /api/voice-batches/start` | 原预检参数加 `token`。返回批次和任务，重复提交同一令牌返回原批次 |
| `GET /api/voice-batches?project=Demo` | 按创建时间倒序列出批次 |
| `GET /api/voice-batches/ID?project=Demo` | 批次详情，包括每行的候选 ID 列表和已导出选版 |
| `POST /api/voice-batches/cancel`、`POST /api/voice-batches/retry` | `project` 与批次 `id`。取消未完成任务或补录缺失候选 |
| `POST /api/voice-batches/export` | `project`、批次 `id`、可选 `choices` 对象（台词编号到候选素材 ID）。返回压缩包路径、摘要和选版记录 |
| `GET /api/models?project=Demo&verify=1` | 支持的模型、本地状态、项目默认值和可选文件校验 |
| `GET /api/model-manager` | 模型目录、版本、存储和安装任务。只查询本机 |
| `GET /api/model-manager/jobs/ID`、`GET /api/model-manager/sample/ID` | 安装进度、试音 WAV。试听支持 Range |
| `POST /api/model-manager` | 必须携带 `X-SoundBench-Instance` 和 `X-SoundBench: 1`。操作见下文 |
| `POST /api/models/default` | 保存 `project`、`task` 和 `model`。`model` 为 `auto` 时恢复自动选择 |
| `POST /api/translate`、`POST /api/generate`、`POST /api/cancel`、`POST /api/retry` | 翻译、生成、取消或重试。生成参数见下文，取消与重试传 `id` |
| [制作 API](production.md) 和 [配乐 API](music.md) | 合成版本、复听、交付和音乐分段 |
| `GET /api/state` | 兼容全量读取的旧脚本。新客户端建议用摘要、分页和详情 |

模型管理请求使用 JSON。`action` 为 `plan` 时提供 `model`、`mode`（`download` 或 `offline`）、`activate`，可加 `revision`。离线模式需附本机绝对路径 `source`。确认后将 `action` 改为 `start` 并附返回的 `token`。不要发送完整响应中的文件列表作为安装指令。`pause`、`resume`、`cancel` 接收任务 `id`。`verify`、`use`、`test`、`reveal` 接收 `model` 与 `slot`。`check` 接收 `model`。`storage` 接收 `path`，空字符串恢复默认位置。`pick` 和 `reveal` 使用 macOS 本机文件选择器和访达。

登记同一片段中的实录事件和环境层时，分别更新成品及环境声对应的素材。以下示例给成品登记一次触发。`events` 和 `beds` 更新时均为整组替换。`beds` 只需片段编号数组，例如 `["take01"]`。

```bash
curl --fail --noproxy '*' 'http://127.0.0.1:8797/api/annotate' \
  -H 'Content-Type: application/json' -H 'X-SoundBench: 1' \
  -d '{"id":"'"$M"'","project":"山谷","data":{"events":[{"clip":"take01","time":1.95,"cue":"stone_in_water","frame":117}]}}'
```

生成请求接受 `prompt`，可加 `caption`、`project`、`collection`、`title`、`task`、`model`、`duration`、`count`、`seed`、`steps`。音乐任务还接受 `bpm`、`meter`、`structure`。

[角色配音与语音旁白](voice.md)使用 `task=voice` 或 `task=narration`，传 `project`、音色版本 ID `profile` 和原文 `prompt`。可选 `scene`、`emotion`、`pace`、`direction`、`pause_ms` 和 `split`（`line` 或 `paragraph`）。固定声线省略 `pace`、`direction`。可用 `performance` 指定已排练的表演样声 ID 或用 `emotion` 指定唯一的排练名称。可选的 `pronunciation` 字符串优先于角色词典，时长取决于朗读结果，不用传 `caption`、`duration` 或 `steps`。`GET /api/items` 支持按 `character`、`scene`、`profile` 和 `model` 过滤，模型可传完整 ID 或已支持的简称。

字符串查询参数需做 URL 编码。JSON 请求正文通常上限为 32 KiB，批量交付上限为 512 KiB，复听视频与 WAV 使用独立的二进制上传格式。大批历史关系建议使用[迁移清单](migration.md)。

固定角色可选 `protection`（默认 `natural`），或为单行角色对白传入 `beats`，每段有 `text`，可带 `pause_ms`、`performance`（样声 ID）、`protection`、`contrast` 和 `stress`。表演预设的 `steps` 用于界面复用，重新提交时只传 `performance.id`，不要传服务端样声对象。`audition=true` 时，录制有排练样声的固定角色对白。任务从 2 版开始，发现风险时 `count` 会增至 4。按任务状态判断结束，勿假定首个 `count` 永远不变。`GET /api/jobs/ID` 中，`ids` 只含本次任务的结果，单条智能候选的 `audition_ids` 还包括关联的中断、补录任务。批量候选从批次的 `rows[].ids` 读取。

`speech.beats` 保留每段实际采用的样声记录与设置，`speech.segments` 记录每段采样帧边界。`speech.screening` 只随智能候选产生，存放录制时的比较结果和从零计数的候选序号。事后评估返回单独的项目报告。分段报告的 `rows[].segments` 会保留每段范围、结论与可用的分数。

`speech.edit` 记录编辑方式、基准素材及摘要。重录写入 `part`，组合写入每段 `source`、`pause_ms` 和 `cuts`。组合没有单一的录制种子，请使用 `speech.segments[].seed`。批次的 `rows[].ids` 仅含原录制候选，可选的 `rows[].edits` 列出该行的重录与组合。交付 `choices` 接受两者中的素材 ID。

`GET /api/items?usage=background` 排除配音、旁白。背景轨道传素材 `id`、`role`（`music` 或 `effect`），可加 `gain_db`（−48 至 12）、`at_ms` 和 `start_ms`。毫秒字段均为非负整数。人声增益为 −24 至 12 dB，避让为 0 至 24 dB。人声起点与尾声各最多 10 秒，试听总长最多 30 秒。`stats` 中的 `direct_margin_db` 和 `mix_margin_db` 是人声活跃窗口内人声相对背景的能量差，无可测叠加时为 `null`。`direct_louder_pct`、`mix_louder_pct` 是背景能量更高的活跃窗口比例。
