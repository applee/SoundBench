# 可选的本地生成

不配置权重时，素材库、项目、事件查询、原声试听、编辑、对比、导入和导出仍可使用。模型与依赖独立安装。运行时不提供自动下载。

## 模型管理

从工作台顶栏或 [模型管理](http://127.0.0.1:8797/models) 进入。可按用途选择 Medium、Small SFX、Small Music、配音用 Qwen3-TTS 或用于中文提示词的 OPUS-MT。管理文件只需核心环境，生成与翻译依赖需单独安装。模型文件体积不能用于估算峰值内存。

### 选择来源

| 现有条件 | 操作 | 结果 |
| --- | --- | --- |
| 已使用 v0.3 的标准模型目录 | 在「本机版本」中校验原目录，再试音 | 直接使用原文件，不复制，不改写 |
| 模型在另一块盘或另一台机器的副本中 | 点击「离线安装」，选择已解压的文件夹 | 从本机复制到独立版本，缺文件时停止 |
| 本机没有模型或文件受损 | 点击「手动下载」或「修复文件」 | 核对本机可复用的内容，确认预览后从公开来源补齐 |
| 希望尝试另一个修订 | 点击「检查更新」，选择「预览更新」 | 本次只读取来源元数据，安装仍需另行确认 |

首次安装默认勾选「校验通过后启用」。已装同型号时，默认让新旧版本并存，建议先试音，再选择「启用此版」。即使当前可用版本在别的磁盘上，安装新副本也不会把旧目录移走。切换仅影响使用该模型库的后续任务。正在排队的生成和可重试的批次仍核对原来的版本、修订和文件快照。原文件已变动时，需重新发起生成。

「校验文件」会读取整个支持清单。对照摘要成功后仍需通过试音验证当前硬件、依赖和模型能否共同运行。「生成试音」以固定描述和种子生成短 WAV，翻译测试则直接运行中文模型。测试结果保存在工作区的 `runtime/cache`，不创建生产任务、素材或交付记录。不要依赖试音缓存长期保存作品。正式生产请回到「生成音频」或「配音台」。

### 手动下载与恢复

1. 先检查页面右上角的安装位置和磁盘余量。打开页面、生成、试音和切换版本都不会主动查询网络。只有「检查更新」、确认涉及缺失文件的下载或继续这种下载时，服务才会请求公开模型源。点击外部链接会由浏览器打开相应网站。
2. 核对来源版本、许可说明和文件明细。预览会读取本机候选文件，对照大小和摘要后再计算复用量。预览本身不下载模型。两套 Small 的内置版本共用约 1.22 GB 的编码器文件，可从同版本内容的本机副本复用。文件名相同不足以复用。
3. 确认后单个模型库每次只写入一个任务。每个文件会先写入暂存区，再校验内容。下载支持暂停、继续和手动重试。服务器不支持断点时，会从头下载当前文件。断网、服务重启或校验失败都不会自动重试。完成的文件会再次核验，未完成的本机复制会从当前文件开头重做。
4. 缺少本机来源时，重新连接原磁盘再继续。若要改变来源，请取消任务再重新预览。取消仅清理该任务暂存区。安装结束后可在「安装记录」查看结果。旧版本不会自动清理，长期保留多个版本需要预留空间。

### 离线准备

在可联网的机器上核对来源和许可，按下面的修订取齐 [文件清单](../app/model_catalog.json) 中该型号的文件，保留相对路径和大小写。复制真实文件，保留随附的许可和说明。不要使用软链接、指向缓存的快照、Git LFS 文本指针、压缩包或脚本。离线安装无需提供来源 API 响应或访问令牌。

- 音频模型可选择包含 `config.json` 和 `model.safetensors` 的目录，或其上方包含标准目录名的父目录。翻译模型选择包含 `config.json` 与 `model.bin` 的目录，或包含 `translation` 或 `opus-mt-zh-en` 的父目录。
- 缺少辅助文件时，仅允许复用已安装版本中通过当前清单校验的文件。来源中已有的文件校验失败时直接停止。不会把来源目录里的额外文件复制进推理目录。
- 断网环境可直接使用内置固定修订。已手动检查过的兼容新修订可在同一次服务运行中选择。下载或安装任务开始后会保存该次清单，恢复时沿用它。已装过的修订可以从本机读取清单，重启后仍可按原修订预览修复或离线安装。新修订必须仍有所有受支持的文件，额外或改变布局的模型需要单独适配。
- 新机器还需提前准备解释器和依赖。此处的离线安装只处理模型文件，不会运行安装脚本或自动安装 Python 包。

### 存储与回退

`SOUNDBENCH_MODELS` 指向模型库根目录，默认是数据目录下的 `models`。原有目录标识为 `original`。管理页右上角可指定**已经存在**的后续安装位置。控制文件仍放在根目录，因此该目录也要保持可用。换盘前请先暂停任务并停止服务。

```text
<模型库根目录>/.soundbench/
├── library.json                 已安装版本、启用指针与后续安装位置
├── library.lock                 跨工作区写锁
└── transfers/<任务 ID>.json     任务状态与固定文件清单

<安装位置>/.soundbench/
├── incoming/<任务 ID>/          未完成文件
└── packages/<任务 ID>/          完整模型、修订和文件摘要
```

复用可减少网络传输。预览按完整副本检查磁盘空间。在同一 macOS 卷上，复制大文件会优先尝试写时复制，其他情况以普通复制为准。每个版本有独立文件，切换指针不会覆盖先前版本。切回原版时，在对应版本行选择「切回原版」，或使用[命令行](cli.md)。模型库和素材工作区应[分别备份](migration.md)。

## Stable Audio 3 · MLX

Powered by Stability AI

本地生成入口适用于 Apple 芯片 Mac。使用 Python 3.12。`requirements-mlx.lock` 记录验证环境中使用的 Python 依赖版本，包含核心、推理与翻译依赖。按 [README](../README.md) 设好 `DATA` 后，可在自己的独立环境中安装。

```bash
"$DATA/.venv/bin/python" -m pip install -r requirements-mlx.lock
```

按需取得下面的模型文件。下表列出本地验证过的 MLX 修订，推理包为 `mlx-audio 0.6.13`。时间上限来自使用的模型配置和工作台任务限制，实际可运行长度取决于设备资源。

| 模型文件 | 简称 | 任务 | 验证修订 |
| --- | --- | --- | --- |
| [Medium](https://huggingface.co/mlx-community/stable-audio-3-medium) | `medium` | 音效 0.3–60 秒、音乐 4–380 秒 | `834efd1f09288051f1b58e05de705ca298863da8` |
| [Small SFX](https://huggingface.co/mlx-community/stable-audio-3-small-sfx) | `small-sfx` | 音效 0.3–60 秒 | `ca6c38718d27cd2b446a4661c8851f1f3d0a3870` |
| [Small Music](https://huggingface.co/mlx-community/stable-audio-3-small-music) | `small-music` | 音乐 4–120 秒 | `48bf34ca57d6f5a2e37282602066210dc6ff3eac` |

每个模型使用独立目录，目录名为 `stable-audio-3-` 加简称。保留原始配置、编码器、分词器、权重、随附的许可文件和来源说明。不同模型包内提供的材料可能不同。下方以 Medium 为例。

```text
models/
├── stable-audio-3-medium.manifest.json
├── stable-audio-3-medium/
│   ├── config.json
│   ├── model_config.json
│   ├── model.safetensors
│   ├── t5gemma-b-b-ul2/
│   │   ├── config.json
│   │   ├── model.safetensors
│   │   ├── tokenizer.model
│   │   └── tokenizer.json ...
│   ├── LICENSE.md
│   ├── LICENSE_GEMMA.md
│   └── NOTICE
└── translation/
    ├── config.json
    ├── model.bin
    ├── shared_vocabulary.json
    ├── source.spm
    └── target.spm
```

## 来源与校验

对于沿用的原始目录，可在权重目录旁放同名 `.manifest.json`。使用 Hugging Face 对应仓库、对应修订的文件元数据，至少含完整 `id` 和 40 位提交号 `sha`。可使用该修订的 `/api/models/<仓库>/revision/<修订>?blobs=true` 取得含文件大小和摘要的清单。不要把未经核实的权重标成某个修订。模型目录或内部文件不使用软链接，本地推理不会访问外部仓库。

- `./soundbench models --project Demo` 显示任务、上限、可用性、运行环境、修订和项目默认值。快速检查不代表推理通过。
- `./soundbench models --verify` 会读取配置、主权重、编码器权重和分词器文件，计算 SHA-256，并按可用的清单记录核验文件大小、LFS SHA-256 或普通 Git 文件摘要。`verified` 表示主权重可与来源清单中的 SHA-256 对照且校验通过。无清单时仍能使用受支持的本地目录，修订为空，不能据此证明模型身份。清单本身需来自可信来源。
- 每个批次在独立子进程串行推理。第一次加载会核验输入文件。后续批次仅在同一服务进程、同一模型、清单和文件状态均相同时复用核验结果。运行中请勿替换权重。权重发生变化时已排队任务会停止并提示重新核对。
- 在“生成音频”里按任务选一次模型或点“设为默认”。自动选择优先 Medium 制作音效、Small Music 制作音乐，在没有可用首选且未指定默认值时尝试另一种受支持型号。已明确指定的模型缺失时会报错。`./soundbench model-default music auto --project Demo` 取消音乐默认值。
- 生成记录含原始提示词、基础英文描述、实际完整输入、种子、任务与变体、模型 ID、可得的修订、实际权重摘要、运行库版本和 WAV 摘要。相同输入和种子不保证跨型号或跨环境得到相同声音。

首次安装后先试短样本。确认音频质量、内存占用和磁盘空间后再生成长曲或多个变体。`elapsed_s` 从每条推理开始计时，不包括排队、权重校验和模型加载。

## Qwen3-TTS · 角色配音和旁白

在 Apple 芯片 Mac 上共用上文的 `requirements-mlx.lock` 环境。三个版本的用途不同，可分别安装。表中链接指向 [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS#voice-design-then-clone) 的 MLX 1.7B、12 Hz、8bit 转换版本固定修订。每套清单包含 13 个文件。

| 模型与内置修订 | 命令行名称 | 安装量 | 用途 |
| --- | --- | --- | --- |
| [CustomVoice](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit/tree/41d3337e8b7f2843a75841595fc14e4b9a7a4b96) | `qwen3-tts-customvoice` | 约 3.08 GB | 九个预设，支持表演指令 |
| [VoiceDesign](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit/tree/f90d617701d9f7f4ca499291e0b57f2b3c2fd2ee) | `qwen3-tts-voicedesign` | 约 3.08 GB | 用原创描述和试读原文设计新样声 |
| [Base](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit/tree/e7dd0585652209fa0d7783659aad4e8a324de11c) | `qwen3-tts-base` | 约 3.10 GB | 使用项目样声和逐字稿为固定角色录制新对白和旁白 |

- [模型管理](http://127.0.0.1:8797/models?model=qwen3-tts-voicedesign)提供手动下载、离线安装、校验、试音和修订切换。离线目录应包含清单中的全部文件以及完整的 `speech_tokenizer/`。三种主权重不可混用。下载预览只复用核对过文件大小和 SHA-256 的内容，网络传输量和安装占用分别计算。
- 使用未托管目录时，分别命名为 `qwen3-tts-12hz-1.7b-customvoice-8bit`、`qwen3-tts-12hz-1.7b-voicedesign-8bit`、`qwen3-tts-12hz-1.7b-base-8bit`，仅识别内置修订。三套模型的启用版本独立，均不影响音效或音乐的项目默认值。
- 已有获准使用的样声时，固定声线录制、情绪排练和声线评估都复用同一套 Base。评估使用其说话人编码器，无需另装模型。本句读法预览只需核心依赖。生成原创样声另需 VoiceDesign。管理页的 Base 通用试音只检查模型能否发声。请在[配音台](voice.md)绑定真实要用的样声试听。中文台词直接使用原文和读音词典。
- 模型卡标注 Apache-2.0。请分别核对原始模型、转换版本、样声和文本的许可与用途。随代码发布时请排除私人样声和授权资料。

## 中文提示词

英文直接使用。中文优先匹配本地音效与乐器词表，再由可选的 OPUS-MT 转换自由描述。生成和翻译是独立组件。未装翻译模型时，可以使用词表覆盖的短语，也可以直接输入英文或通过 `--caption` 提供实际输入。

- 原始 [OPUS-MT zh → en](https://huggingface.co/Helsinki-NLP/opus-mt-zh-en/tree/cf109095479db38d6df799875e34039d4938aaa6) 由赫尔辛基大学 Language Technology Research Group 提供。
- 验证使用 [hoahoang62729 转换的 CTranslate2 INT8 版本](https://huggingface.co/hoahoang62729/opus-mt-ct2-int8/tree/e0cca28d6434371125ad2a02f9e2a98cb65f2c8c/opus-mt-zh-en)。随附来源记录标注 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。如另行取得或再分发，请保留相应的署名、许可与改动说明。

## 使用前核对

代码许可见 [LICENSE](../LICENSE)。模型、文本编码器、翻译权重、参考素材和最终输出请分别核对。请查阅取得的 `LICENSE.md`、`LICENSE_GEMMA.md`、`NOTICE`、[模型许可文本](https://huggingface.co/mlx-community/stable-audio-3-medium/blob/main/LICENSE.md)及 [Gemma 使用条款](https://ai.google.dev/gemma/terms)。可以在每个项目的“授权记录”中登记依据和适用范围。应用不会替用户完成授权登记、审批或发布。
