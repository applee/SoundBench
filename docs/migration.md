# 工作区、迁移与恢复

一台机器可以有多个独立工作区。建议同一使用者的多个游戏放在同一工作区中，用“项目”隔离剪辑和标注。需要独立权限、不同磁盘或完全隔离的库时，再使用不同工作区。操作系统决定本地文件访问权限。

## 保留旧工作台

先按 [README](../README.md) 配置新版解释器和数据目录。以下假设 `OLD` 指向旧工作台根目录，里面有 `library`。本机服务、模型与素材目录均可独立设置。

```bash
OLD="/absolute/path/to/old-workbench"
./soundbench migrate "$OLD"
```

- 不加 `--apply` 时只读预检。源和目标必须分离，目标需位于代码仓库之外。已用 `init` 初始化的工作区含有文件，迁移请改用新的 `SOUNDBENCH_HOME`。
- 检查 `errors`、`unknown_fields`、`unlinked`。无法关联原料的录音也需要保留。未知的旧字段仍保存在原始描述档案里。
- 一次性迁移要求目标为空。迁移期间暂停往旧库增加或修改素材。旧服务可保留，使用不同端口。无需移动、删除或修改旧库，也不会接管旧服务。

```bash
./soundbench migrate "$OLD" --apply
./soundbench verify
./service open
```

迁移保留原始 ID、WAV 字节、时间和已知生成参数。旧描述文件按原样保存在 `archive/legacy/library`，活动清单使用新版结构。程序先在目标的同级临时目录复制与校验，完成后再将新目录改名为目标。中途失败不会发布半份工作区。

同一来源、相同映射和快照重复执行，会检查已迁入的文件并返回 `unchanged`，保留新版后续的编辑。源库有变化、目标文件缺失或摘要冲突时停止。两套工作台之间没有增量同步。选定主工作区后，在同一套工具里继续生产。

## 可选映射

没有映射文件时使用旧项目名。可以在数据盘准备一份私有 JSON 清单，将多个旧分类合为一个项目，或者补上外部混音的输入与用途。以下 ID 仅示意，请换成旧库 WAV 对应的真实 ID。

```json
{
  "schema": 1,
  "groups": {
    "山谷试料": {"project": "山谷", "collection": "环境原声"},
    "山谷场景": {"project": "山谷", "collection": "场景音效"}
  },
  "items": {
    "1234567890abcdef1234": {
      "type": "game",
      "parents": ["11111111111111111111", "22222222222222222222"],
      "refs": ["production/pond.json"],
      "data": {
        "role": "船夫",
        "action": "落水",
        "tags": ["环境", "近景"],
        "target": "audio/pond.wav",
        "events": [{"clip": "take01", "time": 1.95, "frame": 117, "cue": "stone_in_water"}]
      }
    }
  },
  "context": {
    "clips": {"take01": {"title": "池边"}}
  }
}
```

`items` 可选填 `sha256`，提供时会核对旧库音频。`data` 的 `beds` 字段使用片段编号数组，表示贯穿整段的声音。重复 ID、缺失原料和循环引用会阻止写入。通过映射导入的项目标注属于主项目，附加项目默认从空白标注开始。

```bash
./soundbench migrate "$OLD" --manifest "$DATA/mapping.json"
./soundbench migrate "$OLD" --manifest "$DATA/mapping.json" --apply
```

可选参数在预检、写入和重跑时应保持一致。

- `--state 文件` 接受旧工作台 `GET /api/state` 返回的完整 JSON 文件。素材 ID 集合必须与旧库相同。历史任务仅供查询，不会重新执行。旧服务已丢弃的任务无法从该快照恢复。
- `--evidence 目录` 配合 `context.evidence` 使用，后者是从相对路径到文件 SHA-256 的对象。只复制已列在某条 `refs` 中、路径合法、摘要匹配且大小不超过 2 MiB 的 UTF-8 文本。支持 `.json`、`.jsonl`、`.txt`、`.md`、`.py`。工作台只读取文本，无法执行归档脚本。
- 浏览器本地草稿与网站来源绑定，旧页面内的未保存内容留在原页面。录屏母版、复听站点、模型环境及原始游戏目录应独立保管。迁移命令不会递归复制整个旧工作台。

## 存储布局

```text
workspace/
├── workspace.json                       工作区 ID 和格式版本
├── library/<id>.wav                     共享原声
├── library/<id>.json                    来源、原料 ID、摘要和项目关联
├── projects/<project-id>/project.json   项目身份和名称
├── projects/<project-id>/items/<id>.json
│                                        项目内分组、标注、用途、事件和剪辑
├── projects/<project-id>/recipes/       已转换的原始合成配方
├── projects/<project-id>/mixes/         各素材的版本、WAV 和选版决定
├── projects/<project-id>/reviews/       录屏、对照音轨和时间点意见
├── projects/<project-id>/deliveries/    交付清单与实际写出的 WAV
├── projects/<project-id>/music/         循环设置和分段包
├── projects/<project-id>/settings/      分任务的默认模型
├── projects/common/items/               通用素材的标注
├── exports/<项目名>/                     WAV、参数和来源记录
├── jobs/                                每批任务的进度与已完成 ID
├── archive/legacy/                      旧清单、迁移收据、可选快照与配方
├── index/catalog.sqlite3                可重建的查询索引
└── runtime/                             本工作区的缓存和日志
```

通用素材使用 `common` 作为项目目录。为节省空间，浏览器草稿和可重建的索引不进入备份。合成、复听、音乐导出和交付记录会占用实际空间，含视频的工作区尤其需要预留备份空间。

## 从 v0.10 升级到 v0.11

保持原有目录、端口和 `runtime/agents/`。确认队列空闲，按下文备份后升级。重启各工作区，在主工作台按原地址和方式启动 MCP。用原开发机执行 `doctor`。本次升级不会主动续期密钥、发布 Bonjour、添加登录项或打开配对。设备活动统计单独存储，从首次使用新版起记录。

旧客户端仍能使用原功能。更新时见[接入说明](client.md)。游戏内 `.soundbench.json` 只包含项目映射和相对路径，每台开发机还要[分别授权](binding.md)。开发机私有目录里的凭据、绑定和取件历史不包含在主机工作区备份中。

## 设备授权和备份边界

沿用原工作区和模型目录，无需转换声音或记录。使用跨库连接时先核对每个工作区和本机端口。旧工作台与可选 MCP 服务独立监听，网络服务默认关闭。设备密钥、证书和跨库登记保存在各自工作区的 `runtime/agents/`，恢复备份后重新按设备发放。请单独妥善保管客户端的私有密钥文件，避免把它加入素材或代码仓库。

备份包含所有已保存的生成记录，包括智能体任务的设备编号、请求编号和去重摘要。恢复时不重放已提交任务。跨库授权不会递归备份其他工作区，需要分别对每个制作库执行备份。详见[智能体连接](agents.md)。

## 备份、恢复和回退

从早期 SoundBench 版本升级时，先用原版执行下方的停服、检查和备份步骤，再更新代码并启动。首次加载会自动重建过期索引，用于查找声线策略、分句表演、重音词和智能候选。不会为旧录音重新推理。v0.11 保留既有音效、音乐、标注、任务、导出和本机模型目录。角色版本保存在项目的 `voices/`，分段交付在 `voice-exports/`，原始及表演样声和逐字稿在 `voice-references/`，分句表演预设在 `voice-directions/`，排练预检及声线报告在 `voice-assessments/`，批量选版在 `voice-deliveries/`，战场配方与试听 WAV 在 `voice-mixes/`。逐行任务与素材保留批次及补录关系，编辑版的 `speech.edit` 保留素材来源。以上内容都随工作区备份和恢复。`verify` 单列 `voice_versions`、`voice_exports`、`voice_references`、`voice_directions`、`voice_batches`、`voice_deliveries`、`voice_assessments` 和 `voice_mixes`。`voice_references` 包含排练，旧录音无需补填情绪或读音，也不会自动评估。请保护完整备份中的声音、逐字稿和授权记录，交付音频时优先使用选版包。打开模型管理页无需重新登记或下载现有模型。需要回到早期版本时，把升级前备份恢复到独立目录。请勿让旧版直接编辑含新样声、台词批次、配音或长音乐的新工作区。

检查、备份、恢复目标和重建索引均建议在对应工作区停止服务后操作。已运行的工作区由文件锁保护。备份目的地请使用新的空路径，重要备份应另外保存在独立介质上。

```bash
./service stop
./soundbench verify
./soundbench backup "$DATA/backups/before-change"
./soundbench reindex
./service start
```

备份包含清单、音频、项目、导出、任务与迁移档案，使用 `soundbench-backup.json` 保存文件摘要。`index` 和 `runtime` 可再生成。模型、解释器、外部原始录屏和其他独立存档另行保管。备份模型库时，请先停止使用该库的所有工作区服务，保留 `SOUNDBENCH_MODELS` 下的原目录、同名清单和隐藏的 `.soundbench` 子目录。如果更改过安装位置，也应备份对应位置的 `.soundbench`。自选位置按绝对路径登记，恢复时保持相同挂载路径或将模型文件夹重新离线安装。

将备份恢复到另一个目录，可另开端口验证，原库保持不变。

```bash
(
  export SOUNDBENCH_HOME="$DATA/restored"
  export SOUNDBENCH_PORT=8897
  ./soundbench restore "$DATA/backups/before-change"
  ./soundbench verify
  ./service start
  ./soundbench status
  ./service stop
)
```

恢复先验证文件列表和逐文件摘要，再从清单重建查询索引。`verify` 会核对活动素材、已登记的导出摘要、迁入原件和档案。人为同时删除一对新增的 WAV 与描述文件时，需要用之前的独立备份进行比对。摘要用于检出变化，未提供签名校验，请只使用可信来源的备份。

如需临时回退，停止新版服务并从旧工作台原入口启动即可。新版创建的内容只存在于新版工作区。
