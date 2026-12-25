# 可选的本地生成

不配置权重时，素材库、项目、事件查询、原声试听、编辑、对比、导入和导出仍可使用。模型与依赖独立安装。运行时不提供自动下载。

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

可在权重目录旁放同名 `.manifest.json`。使用 Hugging Face 对应仓库、对应修订的文件元数据，至少含完整 `id` 和 40 位提交号 `sha`。可使用该修订的 `/api/models/<仓库>/revision/<修订>?blobs=true` 取得含文件大小和摘要的清单。不要把未经核实的权重标成某个修订。模型目录或内部文件不使用软链接，运行时不会访问外部仓库。

- `./soundbench models --project Demo` 显示任务、上限、可用性、运行环境、修订和项目默认值。快速检查不代表推理通过。
- `./soundbench models --verify` 会读取配置、主权重、编码器权重和分词器文件，计算 SHA-256，并按可用的清单记录核验文件大小、LFS SHA-256 或普通 Git 文件摘要。`verified` 表示主权重可与来源清单中的 SHA-256 对照且校验通过。无清单时仍能使用受支持的本地目录，修订为空，不能据此证明模型身份。清单本身需来自可信来源。
- 每个批次在独立子进程串行推理。第一次加载会核验输入文件。后续批次仅在同一服务进程、同一模型、清单和文件状态均相同时复用核验结果。运行中请勿替换权重。权重发生变化时已排队任务会停止并提示重新核对。
- 在“生成音频”里按任务选一次模型或点“设为默认”。自动选择优先 Medium 制作音效、Small Music 制作音乐，在没有可用首选且未指定默认值时尝试另一种受支持型号。已明确指定的模型缺失时会报错。`./soundbench model-default music auto --project Demo` 取消音乐默认值。
- 生成记录含原始提示词、基础英文描述、实际完整输入、种子、任务与变体、模型 ID、可得的修订、实际权重摘要、运行库版本和 WAV 摘要。相同输入和种子不保证跨型号或跨环境得到相同声音。

首次安装后先试短样本。确认音频质量、内存占用和磁盘空间后再生成长曲或多个变体。`elapsed_s` 从每条推理开始计时，不包括排队、权重校验和模型加载。

## 中文提示词

英文直接使用。中文优先匹配本地音效与乐器词表，再由可选的 OPUS-MT 转换自由描述。生成和翻译是独立组件。未装翻译模型时，可以使用词表覆盖的短语，也可以直接输入英文或通过 `--caption` 提供实际输入。

- 原始 [OPUS-MT zh → en](https://huggingface.co/Helsinki-NLP/opus-mt-zh-en/tree/cf109095479db38d6df799875e34039d4938aaa6) 由赫尔辛基大学 Language Technology Research Group 提供。
- 验证使用 [hoahoang62729 转换的 CTranslate2 INT8 版本](https://huggingface.co/hoahoang62729/opus-mt-ct2-int8/tree/e0cca28d6434371125ad2a02f9e2a98cb65f2c8c/opus-mt-zh-en)。随附来源记录标注 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。如另行取得或再分发，请保留相应的署名、许可与改动说明。

## 使用前核对

代码许可见 [LICENSE](../LICENSE)。模型、文本编码器、翻译权重、参考素材和最终输出请分别核对。请查阅取得的 `LICENSE.md`、`LICENSE_GEMMA.md`、`NOTICE`、[模型许可文本](https://huggingface.co/mlx-community/stable-audio-3-medium/blob/main/LICENSE.md)及 [Gemma 使用条款](https://ai.google.dev/gemma/terms)。可以在每个项目的“授权记录”中登记依据和适用范围。应用不会替用户完成授权登记、审批或发布。
