# SoundBench

**给独立游戏开发者的本地音频制作与资产管理工作台。**

听到一声撞击，可以从游戏事件找到成品、试听它用到的原料、查看录入的制作配方，再用原提示词和种子试制新声音。多个项目可共用一个 WAV，各自保存剪辑、分组、标签和用途。

SoundBench is a local audio workbench for game developers. Search by prompt, seed, file or gameplay cue, audition a mix and its sources, and reuse one immutable recording in multiple projects. The core runs without a model or cloud account. The current interface is in Chinese.

## v0.3

- **素材库**　项目、分组、角色、动作、标签、收藏、授权备注和跨项目引用。检索中英文提示词、种子、批次、素材 ID、SHA-256 和路径。
- **制作记录**　成品能反查原料，原料能列出引用它的成品。按相同的原文与实际输入归组，保留批次、变体和已知模型修订。
- **事件反查**　载入片段、秒数和事件记录，区分瞬间触发与贯穿片段的环境声。关联信息来自导入清单或本地 API。
- **试听与交付**　波形选区、循环、A/B、增益、淡入淡出、峰值归一化、单声道或立体声导出。WAV 与同名 JSON 成对保存。
- **按项目选择模型**　Apple 芯片 Mac 上可使用本地 Stable Audio 3 Medium、Small SFX 和 Small Music。按任务选模型，或分别记住项目的音效与配乐默认值。支持离线中英转换、权重校验和补生成。
- **本机优先**　浏览器、命令行和本地 HTTP API 共用同一工作区。JSON 和 WAV 可独立备份，SQLite 索引可重建。
- **分层合成和选版**　将原声切片、合成音色和拟音母线组成新版本，按项目保存、独听、对比和选用。
- **视频复听**　载入视频和外部音轨，逐帧定位、盲听、标注，跳回对应的事件和合成配方。
- **批量交付**　预检路径和实际 WAV 摘要，生成全量或增量包。输出始终留在本地工作区。
- **配乐台**　按实际波形标记循环区、校准节拍网格、试听跨接点，叠加项目音效检查听感。将前奏、循环和尾奏分开导出，附采样帧数和来源清单。

v0.3 支持音效、循环配乐和纯器乐主题曲。角色配音、旁白、歌词演唱和云端服务未接入。生成只在本机运行，仓库不含权重。

从 v0.1 或 v0.2 升级时先停服务并按[迁移指南](docs/migration.md)备份。沿用原工作区，无需重新导入。

## 启动

建议使用 Python 3.12。以下流程在 macOS 和 Bash 下验证。服务使用 POSIX 文件锁，Windows 原生启动器尚未提供。

在仓库根目录执行以下命令。将 `DATA` 替换为你自己选择的**源码以外的绝对路径**。外置盘用户请先确认磁盘已挂载。已有旧版资料时，先读[迁移指南](docs/migration.md)，选择一个新的数据目录。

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

## 从一段音乐开始

1. 打开[生成音频](http://127.0.0.1:8797/?create=music)，选择“背景音乐”和保存项目。可以切换可用模型、选择预设，或输入自己的描述。需要先按[本地模型配置](docs/models.md)准备权重。
2. 没有模型时，打开[背景音乐素材库](http://127.0.0.1:8797/?usage=music)，导入 WAV。任意已有素材也可从“素材操作”菜单打开配乐台。
3. 在[配乐台](http://127.0.0.1:8797/music)拖动标记。先试听原始接缝，再试交叉淡化。导出后可逐段下载 WAV，或用访达打开包含清单的目录。

## 深入使用

- [配乐台](docs/music.md) 包括提示词、节拍、小节、循环衔接和分段导出。
- [合成、视频复听和交付](docs/production.md) 包括配方、版本审核、片段和增量包。
- [CLI 和 HTTP API](docs/cli.md) 包括登记外部混音结果、反查和按项目交付。
- [工作区与迁移](docs/migration.md) 包括只读预检、原料映射、备份、恢复和重建索引。
- [本地模型与来源](docs/models.md) 包括可选的 Stable Audio 与 OPUS-MT 目录结构。
- [开发和验收](docs/development.md) 包括核心测试和浏览器回归。

工作台面向受信任的单用户设备。HTTP 服务不提供用户认证。不要对公网或局域网转发端口。不要把真实项目、音频、权重、日志、任务快照、备份或包含个人路径的配置提交到仓库。

## 许可

本仓库代码采用 [MIT 许可证](LICENSE)。请单独核对依赖、模型、参考资料与输出的使用条件。仓库不附带模型权重、商业游戏素材或私有生产记录。

可选音频生成模块 · Powered by Stability AI.
