# SoundBench

**给独立游戏开发者的本地音频制作与资产管理工作台。**

听到一声撞击，可以从游戏事件找到成品、试听它用到的原料、查看录入的制作配方，再用原提示词和种子试制新声音。多个项目可共用一个 WAV，各自保存剪辑、分组、标签和用途。

SoundBench is a local audio workbench for game developers. Search by prompt, seed, file or gameplay cue, audition a mix and its sources, and reuse one immutable recording in multiple projects. The core runs without a model or cloud account. On Apple silicon you can also generate sound effects, instrumental music, Mandarin character dialogue and narration locally. Design original voices or reuse authorized samples, then record a script and select takes by line ID. Direct each phrase, compare acting guides against the original voice, and audition level-matched takes in random order. Retake a single phrase, combine takes without regenerating locked audio and compare the dialogue against music and sound effects. A separate, opt-in MCP server lets Codex clients search, generate, mix and download audio across workspaces using scoped device keys. Pair each developer machine once, bind repositories and let Codex deliver verified files directly into their audio folders. The current interface is in Chinese.

## v0.11 · 从开发机配对到游戏目录取件

1. **[配对开发机](docs/client.md)**　在主机下载接入包，开发机解压运行启动脚本。核对短码后授权，客户端检查连接并注册到 Codex。可选装随包提供的 [Skill](skills/soundbench/SKILL.md)。
2. **[查找主机](docs/discovery.md)**　在可信局域网可选用 Bonjour，地址变化后按原证书认出主机。固定的 Mac 制作主机还可设置登录后启动。
3. **[管理设备](docs/agents.md)**　独立命名、查看最近使用、暂停、恢复、续期或撤销。续期保留设备身份和任务。v0.10 的现有设备不需要重新授权。
4. **[绑定项目](docs/binding.md)**　用 `.soundbench.json` 共享工作区、项目和相对输出路径。每台开发机分别授权写入。
5. **[取回成品](docs/binding.md)**　Codex 可按任务或素材编号取件。自动校验摘要，保存 WAV、字幕或 ZIP，保留来源和本机版本。可将旧版恢复成新文件。

## 多台开发机共用工作台

- **[Codex 与原生 MCP](docs/agents.md)**　支持本机 stdio、SSH 隧道和局域网 HTTPS。主机继续保管模型、声线和素材。其他开发机可以使用轻量[接入包](docs/client.md)。
- **[按设备授权](docs/agents.md#3-接入工作区按设备授权)**　可只读、只允许指定项目生成，也可让可信设备新建项目并在已有项目中制作。每台设备分配独立的时效密钥，随时撤销。
- **共享制作**　跨库查找原件、按摘要去重、按角色生成台词、排队、取消、补录和防重复提交。按编号下载 WAV 或带校验清单及字幕的 ZIP。
- **共用推理设备**　多个工作区使用同一数据目录时，生成进程串行运行。已有工作台和生成历史可以继续使用。

网络服务默认关闭。先完成下方的本地启动，再按[安装说明](docs/agents.md)配置独立 MCP 环境。进入[智能体连接](http://127.0.0.1:8797/agents)管理设备和工作区。

## v0.9 · 台词编辑与混音

- **[局部重录](docs/voice.md#局部重录)**　只让模型重读选中的分句。起句和其他已满意的片段保留原始采样，随时可以返回来源。
- **[角色表演对照](docs/voice.md#声线保护)**　用六档权重控制原声与排练的影响，按角色版本保存首选和对照档。同一对候选共用种子。
- **[组合与停顿](docs/voice.md#组合与停顿)**　逐段选取候选，对照波形缩短近静音。试听后另存，字幕和批量交付跟随新时间轴。
- **[盲听选版](docs/voice.md#盲听选版)**　揭晓前单听尾句，独立评价声线、爆发力、情绪和咬字，揭晓后复核原段和新版本。
- **[战场混音](docs/voice.md#战场混音)**　加入已有配乐和音效，同位置切换干声、背景、直混、背景避让和单声道，按项目保存试听。

## 工作台功能

- **[情绪排练](docs/voice.md#情绪排练)**　让固定角色先试演一句，试听满意后用同一段表演录制多条台词。随时可以切回原声。
- **[多音字与读法](docs/voice.md#多音字与读法)**　同一个字在一句里可以分开选音。预览送入模型的文字，交付字幕保留原文。
- **[声线对比](docs/voice.md#声线对比)**　把候选与角色原始样声和其他角色并排试听。按需评估单条或整批，优先复听可能混淆的版本。

- **[固定声线与声音克隆](docs/voice.md#固定声线)**　用文字设计原创样声，或从本项目选择有授权的人声。按版本绑定样声和逐字稿，为角色复用同一种声音。
- **[批量台词](docs/voice.md#批量台词)**　导入 CSV、TSV 或 JSONL，核对角色、版本、模型和读法。逐行生成候选，可取消、补录、试听并按编号交付 WAV、SRT 和来源清单。
- **[角色配音和语音旁白](docs/voice.md)**　按项目保存角色音色和版本。用预设音色试读中文台词，调整情绪、语速和读音，按行或空行分段，导出整轨、分段 WAV 和原文字幕。

- **素材库**　项目、分组、角色、动作、标签、收藏、授权备注和跨项目引用。检索中英文提示词、种子、批次、素材 ID、SHA-256 和路径。
- **制作记录**　成品能反查原料，原料能列出引用它的成品。按相同的原文与实际输入归组，保留批次、变体和已知模型修订。
- **事件反查**　载入片段、秒数和事件记录，区分瞬间触发与贯穿片段的环境声。关联信息来自导入清单或本地 API。
- **试听与交付**　波形选区、循环、A/B、增益、淡入淡出、峰值归一化、单声道或立体声导出。WAV 与同名 JSON 成对保存。
- **[模型管理](docs/models.md)**　预览来源、磁盘空间和复用量，手动下载或从本机文件夹离线安装。支持断点续传、校验、修复、试音、并存版本和回退。
- **按项目选择模型**　Apple 芯片 Mac 上可使用本地 Stable Audio 3 Medium、Small SFX 和 Small Music。按任务选模型，或分别记住项目的音效与配乐默认值。支持离线中英转换、权重校验和补生成。
- **本机优先**　浏览器、命令行和本地 HTTP API 共用同一工作区。JSON 和 WAV 可独立备份，SQLite 索引可重建。
- **分层合成和选版**　将原声切片、合成音色和拟音母线组成新版本，按项目保存、独听、对比和选用。
- **视频复听**　载入视频和外部音轨，逐帧定位、盲听、标注，跳回对应的事件和合成配方。
- **批量交付**　预检路径和实际 WAV 摘要，生成全量或增量包。输出始终留在本地工作区。
- **配乐台**　按实际波形标记循环区、校准节拍网格、试听跨接点，叠加项目音效检查听感。将前奏、循环和尾奏分开导出，附采样帧数和来源清单。

v0.11 支持音效、循环配乐、纯器乐主题曲、中文角色台词和旁白。生成在本机运行，未接入歌词演唱或云端推理。仓库不含模型权重或真人声音。请确认有权使用样声及文本，备份中的样声和授权记录需妥善保管。

从 v0.1 到 v0.9 的任一版本升级时先停服务并按[迁移指南](docs/migration.md)备份。沿用原工作区和模型目录，无需重新导入。模型库独立于工作区备份，请另行保留。

## 启动

建议使用 Python 3.12。以下流程在 macOS 和 Bash 下验证。服务使用 POSIX 文件锁，Windows 原生启动器尚未提供。

在仓库根目录执行以下命令。将 `DATA` 替换为你自己选择的**源码以外的绝对路径**。外置盘用户请先确认磁盘已挂载。从更早的临时工作台迁入时，先读[迁移指南](docs/migration.md)，选择一个新的数据目录。

```bash
DATA="$HOME/SoundBenchData"
python3.12 -m venv "$DATA/.venv"
"$DATA/.venv/bin/python" -m pip install -r requirements.txt
printf '%s\n' "$DATA" > .soundbench-data
./soundbench init
./service open
```

打开 [本地工作台](http://127.0.0.1:8797/)。macOS 也可双击 [启动音效工作台.command](启动音效工作台.command) 和 [停止音效工作台.command](停止音效工作台.command)。拔出外置盘前先停止服务。

```bash
./service start
./service status
./service stop
```

`.soundbench-data` 仅保存一行路径，已被 Git 忽略。环境变量优先，支持多个独立工作区。不要把旧工作台根目录设为新工作区。

| 环境变量 | 缺省值 | 用途 |
| --- | --- | --- |
| `SOUNDBENCH_DATA` | `.soundbench-data` 指向的目录，未设置时用 `~/SoundBenchData` | 本机数据根目录 |
| `SOUNDBENCH_HOME` | 数据根目录下的 `workspace` | 独立工作区，含清单、原声、导出、任务和索引 |
| `SOUNDBENCH_MODELS` | 数据根目录下的 `models` | 可选权重与来源说明 |
| `SOUNDBENCH_PYTHON` | 数据根目录下的 `.venv/bin/python`，缺失时用 `python3` | Python 解释器 |
| `SOUNDBENCH_PORT` | `8797` | 服务仅监听 `127.0.0.1` |

## 第一次使用

1. 从左上角新建项目，拖入一段 WAV。也可以把可复用的音频放进通用素材。
2. 在“项目标注”里填写分组、角色、动作、标签或用途。切换“素材库”左侧的分组与类型筛选，按 `/` 搜索。全部字段模式用空格组合关键词。
3. 选择声音，按空格播放或暂停，点击波形定位，拖动两端裁剪。先选一条声音开启 A/B，再选择第二条，按 A 或 B 切换。
4. 选择“保存剪辑”把参数写入当前项目。未保存的试听草稿仅保存在当前浏览器。编辑名称和收藏会影响共享原声的显示。
5. 通过编辑名称旁的按钮将这条声音同时关联到另一项目。切换项目后，可以给同一份 WAV 设置不同的选区。
6. 导出 WAV 时，输出目录和剪辑来源分别记录。同名文件自动编号。仅登记游戏文件路径不会改写游戏目录。

支持单声道或立体声未压缩 WAV，单文件最多 128 MiB、380 秒、3,800 万个采样值，以先达到的限制为准。普通导入在库内保存 PCM16 工作副本。需要保留 24 位或浮点母带时，请另存原始文件。旧库迁移按字节复制，无转码。

## 第一次安装模型

打开 [模型管理](http://127.0.0.1:8797/models)，或点击顶栏的本地模型状态。在小屏窗口中，入口显示为芯片图标。可先管理文件，实际生成还需要[本地推理依赖](docs/models.md)。

- 有现成模型时，先看「本机版本」。原目录可直接校验和试音。其他位置的模型可用「离线安装」，预览应显示预计下载 0 B。
- 没有权重时，选择所需型号，点击「手动下载」。先核对修订、来源许可、下载量与安装目录，确认后才开始传输。
- 使用外置盘时，把 `SOUNDBENCH_DATA` 或 `SOUNDBENCH_MODELS` 设在已挂载的卷上。管理页可调整后续安装的位置。已有版本和工作区素材不会随之移动。

## 从一句台词开始

1. 进入[配音台](http://127.0.0.1:8797/voice)，选择项目，再点「新建音色」。为角色起名，选择预设、情绪和语速。未安装语音模型时可以先保存角色、检查读音和分段。
2. 在模型管理中准备 CustomVoice 使用预设。要固定声线，可在配音台点「设计或克隆声线」。用 VoiceDesign 制作样声，或从素材库选择获授权的原件，再用 Base 试读另一句话并保存音色。
3. 固定角色可点「排练新情绪」，听过示范后再用于台词。输入台词，在「多音字与读法」中逐字选音，录两个候选，比较停顿与重音。多角色可打开「批量台词」，按行预检、录制、评估声线和选版。
4. 切换到「语音旁白」，按空行划分镜头。用「分段导出」获取完整声音、逐段 WAV、SRT 与参数清单。详见[配音台指南](docs/voice.md)。

## 从一段音乐开始

1. 打开[生成音频](http://127.0.0.1:8797/?create=music)，选择“背景音乐”和保存项目。可以切换可用模型、选择预设，或输入自己的描述。需要先按[本地模型配置](docs/models.md)准备权重。
2. 没有模型时，打开[背景音乐素材库](http://127.0.0.1:8797/?usage=music)，导入 WAV。任意已有素材也可从“素材操作”菜单打开配乐台。
3. 在[配乐台](http://127.0.0.1:8797/music)拖动标记。先试听原始接缝，再试交叉淡化。导出后可逐段下载 WAV，或用访达打开包含清单的目录。

## 深入使用

- [MCP 和多机接入](docs/agents.md) 包括权限、部署、工作区、工具参数、队列和下载。

- [配乐台](docs/music.md) 包括提示词、节拍、小节、循环衔接和分段导出。
- [合成、视频复听和交付](docs/production.md) 包括配方、版本审核、片段和增量包。
- [CLI 和 HTTP API](docs/cli.md) 包括登记外部混音结果、反查和按项目交付。
- [工作区与迁移](docs/migration.md) 包括只读预检、原料映射、备份、恢复和重建索引。
- [本地模型与来源](docs/models.md) 包括 Stable Audio、Qwen3-TTS 与 OPUS-MT 的手动下载、离线安装和版本回退。
- [开发和验收](docs/development.md) 包括核心测试和浏览器回归。

工作台面向受信任的单用户设备。HTTP 服务不提供用户认证。不要对公网或局域网转发端口。不要把真实项目、音频、权重、日志、任务快照、备份或包含个人路径的配置提交到仓库。

## 许可

本仓库代码采用 [MIT 许可证](LICENSE)。请单独核对依赖、模型、参考资料与输出的使用条件。仓库不附带模型权重、商业游戏素材或私有生产记录。

可选音效与配乐模块 · Powered by Stability AI. 语音模块使用 [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS)。
