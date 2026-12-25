# 可选的本地生成

不配置权重时，素材库、项目、事件查询、原声试听、编辑、对比、导入和导出仍可使用。模型与依赖独立安装。运行时不提供自动下载。

## Stable Audio 3 Medium

Powered by Stability AI

v0.1 的生成入口适用于 Apple 芯片 Mac。使用 Python 3.12。`requirements-mlx.lock` 记录验证环境中使用的 Python 依赖版本，包含核心、推理与翻译依赖。按 [README](../README.md) 设好 `DATA` 后，可在自己的独立环境中安装。

```bash
"$DATA/.venv/bin/python" -m pip install -r requirements-mlx.lock
```

自行核对并取得适用的 [MLX 模型文件](https://huggingface.co/mlx-community/stable-audio-3-medium)。验证时使用的修订为 `834efd1f09288051f1b58e05de705ca298863da8`，推理包为 `mlx-audio 0.6.13`。保留原始配置、编码器、分词器、权重、授权文件与来源说明。以下只列出关键路径。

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

建议随模型保留来源清单 `stable-audio-3-medium.manifest.json`，`id` 填 `mlx-community/stable-audio-3-medium`，`sha` 填实际取得的修订号。无来源清单时修订保留为空。清单用于来源记录，不提供对权重本身的验证。不要给未经确认的其他模型套用这份修订。

使用 `./soundbench status` 查看环境、模型文件和翻译组件的检测结果。检测通过后仍需实际生成一条短样本，以验证内存、文件完整性和推理环境。任务串行处理，每个批次在单独进程运行。可在生成前检查或手改英文输入。不要只凭相同种子推定音频完全一致。

## 中文提示词

英文直接使用。中文优先匹配本地音效词表，再由可选的 OPUS-MT 转换自由描述。生成和翻译是独立组件。未装翻译模型时，可以使用词表覆盖的短语，也可以直接输入英文或通过 `--caption` 提供实际输入。

- 原始 [OPUS-MT zh → en](https://huggingface.co/Helsinki-NLP/opus-mt-zh-en/tree/cf109095479db38d6df799875e34039d4938aaa6) 由赫尔辛基大学 Language Technology Research Group 提供。
- 验证使用 [hoahoang62729 转换的 CTranslate2 INT8 版本](https://huggingface.co/hoahoang62729/opus-mt-ct2-int8/tree/e0cca28d6434371125ad2a02f9e2a98cb65f2c8c/opus-mt-zh-en)。随附来源记录标注 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。如另行取得或再分发，请保留相应的署名、许可与改动说明。

## 使用前核对

代码许可见 [LICENSE](../LICENSE)。模型、文本编码器、翻译权重、参考素材和最终输出请分别核对。请查阅取得的 `LICENSE.md`、`LICENSE_GEMMA.md`、`NOTICE`、[模型许可文本](https://huggingface.co/mlx-community/stable-audio-3-medium/blob/main/LICENSE.md)及 [Gemma 使用条款](https://ai.google.dev/gemma/terms)。可以在每个项目的“授权记录”中登记依据和适用范围。应用不会替用户完成授权登记、审批或发布。
