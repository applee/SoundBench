# 背景音乐与器乐主题曲

v0.3 的配乐台既能处理已有 WAV，也能使用本地生成的音乐。原声始终保留。每个关联项目各自保存循环标记、备注和独立的导出记录。

## 制作一首可循环的配乐

1. 在“生成音频”中切到“背景音乐”。选择目标项目和可用模型，或点“本地模型”查看检查结果。可以分别填写场景、乐器、情绪、时长和目标节奏。第一次建议生成一个短版本，确认音色后再增加时长。
2. “英文预览”可编辑基础描述。服务会根据结构、拍号和 BPM 加上音乐指令再提交。`loop` 以持续循环为目标，`theme` 需要乐句发展和收束，`ambient` 更偏向铺底的氛围。均为器乐目标。模型可能偏离预期，请在素材详情核对实际输入和成品。
3. 从音乐详情进入“配乐台”。已有 WAV 可在素材库将类型设为“背景音乐”再导入。其他类型也可通过“素材操作”打开配乐台，无需复制或改动原声。
4. 点击波形定位，拖动两个把手，或按 I、O 设置起点和终点。聚焦把手后用方向键微调 1 ms，按住 Shift 每次调整 100 ms。空格播放或暂停。节拍网格使用填写的第一拍、四分音符 BPM 和拍号。6/8 拍每小节按三个四分音符计算。速度属于参考值，未进行自动节拍检测。
5. 先选择“试听接缝”，再对比原始接缝和交叉淡化结果。可以试 80–200 ms 作为起点，持续的铺底声可试更长淡化。打击乐要优先对准节拍，检查是否出现重音叠加、相位抵消或听感断裂。点击“选择音效”可叠加试听长度在 20 秒内的原声。这条音效不会写入配乐。
6. “保存标记”保留项目设置，不保存浏览器的试播状态。“导出分段”按当前设置生成独立目录，清单附来源、设置、帧数、采样率、峰值和每份 WAV 的 SHA-256。导出不会自动改写之前保存的标记。可从历史记录载入任一版本的设置。

## 分段与时长

起止位置先按原采样率舍入到整数帧，区间为左闭右开。合成结果保持原采样率和声道数，编码为 PCM16。总增益对各段一起应用，峰值超限时等比衰减。不会自动做响度标准化或恢复原件中已有的削波。

| 处理方式 | 循环帧数 | 处理规则 |
| --- | --- | --- |
| `cut` | `E − S` | 交叉淡化为 0，按标记直接切分 |
| `pre` | `E − S` | 循环前有足够余量，将循环末端平滑过渡到起点之前的原声，在尾奏入口过渡回原曲 |
| `post` | `E − S` | 仅循环后有足够余量，将后续原声过渡到循环开头，同时处理前奏出口 |
| `overlap` | `E − S − N` | 两边余量均不足，首尾在循环内部重叠，此时界面显示缩短后的实际循环长度 |

`S`、`E` 和 `N` 分别是起点帧、终点帧和交叉淡化帧数。过渡采用互补的余弦曲线。循环至少 50 ms，淡化最长 5 秒且严格短于循环的一半。需要维持整小节长度时，至少在一端保留足够的区间外原声并核对实际帧数。

例如 96 秒素材，原采样率 44.1 kHz，选择 12–84 秒，交叉淡化 160 ms。前奏和尾奏各 529,200 帧，循环 3,175,200 帧。若实际速度稳定为 80 BPM、4/4 拍，循环是 24 个小节。游戏里先播放前奏，循环区完整重复，结束时接尾奏。播放器需无间隙调度，移植到引擎或转码后还应实测。只导出整曲时可在素材页使用“导出 WAV”。

## 命令行

```bash
./soundbench import ./score.wav --usage music --project Demo
./soundbench generate '国风背景音乐，古琴、竹笛与琵琶，稀疏的战鼓，无人声' \
  --task music --model small-music --project Demo --duration 96 --seed 1234 \
  --bpm 80 --meter 4/4 --structure loop --count 1
./soundbench search --project Demo --usage music
./soundbench music ITEM_ID --project Demo --start 12 --end 84 --crossfade-ms 160 --bpm 80 --meter 4/4
./soundbench music ITEM_ID --project Demo --start 12 --end 84 --crossfade-ms 160 --bpm 80 --meter 4/4 --save
./soundbench music ITEM_ID --project Demo --gain-db -3 --export
./soundbench music-history ITEM_ID --project Demo
```

`music` 默认只计算分段计划。未传的参数沿用已保存标记，若还没有保存则沿用最近导出，没有历史时从全曲开始。`--reset` 以全曲为起点。命令的时间单位是秒，交叉淡化用毫秒，`--grid` 设第一拍。导出位置为 `projects/<项目 ID>/music/<素材 ID>/exports/<版本 ID>/`，其中包含 `manifest.json` 与非空的 `intro.wav`、`loop.wav`、`outro.wav`。

## HTTP

- `GET /api/music/ID?project=Demo` 获取设置、并发检查令牌和历史包。
- `POST /api/music/plan`、`/api/music/save`、`/api/music/preview`、`/api/music/export` 接收 `id`、`project` 和 `settings`。`settings` 支持 `start`、`end`、`crossfade_ms`、`gain_db`、`bpm`、`meter`、`grid`、`notes`。省略 `bpm` 时采用原素材的目标速度，显式传 `null` 可清除参考速度。保存时可用 `expected` 指定上次读取的令牌。
- 试听额外接收 `part`，支持 `intro`、`loop`、`outro`、`full` 和 `seam`。接缝试听取循环末端和开头各最多两秒，组合成一次真实过渡。
- `GET /api/music/ID/VERSION/loop?project=Demo` 读取已导出的循环 WAV，替换末尾名称可读取其他非空分段。
