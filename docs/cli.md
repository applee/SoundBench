# 本地命令行与 HTTP API

从仓库根目录使用 `./soundbench --help`。命令行按需启动本工作区的服务，输出 JSON。导入 WAV 的相对路径以调用时的当前目录为准。服务与 CLI 仅访问本机回环地址。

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
- `--usage` 支持 `source` 生成音效、`music` 背景音乐、`game` 游戏成品、`take` 加工候选、`baseline` 基准录音和 `import` 普通导入。`--kind` 只区分 `generated` 和 `import`。
- 起止时间按秒，淡入淡出按毫秒。默认导出整段。已在“剧场”保存剪辑后，运行 `./soundbench export "$A" --project 剧场 --saved-edit`。命令中的显式参数会覆盖已存值。找不到剪辑就停止，避免误用整段。
- `./soundbench evidence "$M" 0` 读取关联的第一份已归档文本。支持的序号见详情中的 `archived_refs`，从 0 开始。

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
| `GET /api/models?project=Demo&verify=1` | 支持的模型、本地状态、项目默认值和可选文件校验 |
| `POST /api/models/default` | 保存 `project`、`task` 和 `model`。`model` 为 `auto` 时恢复自动选择 |
| `POST /api/translate`、`POST /api/generate`、`POST /api/cancel`、`POST /api/retry` | 翻译、生成、取消或重试。生成参数见下文，取消与重试传 `id` |
| [制作 API](production.md) 和 [配乐 API](music.md) | 合成版本、复听、交付和音乐分段 |
| `GET /api/state` | 兼容全量读取的旧脚本。新客户端建议用摘要、分页和详情 |

登记同一片段中的实录事件和环境层时，分别更新成品及环境声对应的素材。以下示例给成品登记一次触发。`events` 和 `beds` 更新时均为整组替换。`beds` 只需片段编号数组，例如 `["take01"]`。

```bash
curl --fail --noproxy '*' 'http://127.0.0.1:8797/api/annotate' \
  -H 'Content-Type: application/json' -H 'X-SoundBench: 1' \
  -d '{"id":"'"$M"'","project":"山谷","data":{"events":[{"clip":"take01","time":1.95,"cue":"stone_in_water","frame":117}]}}'
```

生成请求接受 `prompt`，可加 `caption`、`project`、`collection`、`title`、`task`、`model`、`duration`、`count`、`seed`、`steps`。音乐任务还接受 `bpm`、`meter`、`structure`。`GET /api/items` 支持 `model` 过滤，传完整 ID 或已支持的简称。

字符串查询参数需做 URL 编码。JSON 请求正文通常上限为 32 KiB，批量交付上限为 512 KiB，复听视频与 WAV 使用独立的二进制上传格式。大批历史关系建议使用[迁移清单](migration.md)。
