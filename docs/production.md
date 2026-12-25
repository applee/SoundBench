# 从合成到交付

先运行 `./service start`。以下示例把项目称为 `Demo`。将示例的素材、版本和片段 ID 换成自己的。所有原声、合成版本和交付结果都可以在服务关闭时随同工作区备份。

## 合成台

在素材库选一条声音，打开合成台。A 听原件，B 听当前版本或草稿，空格播放或暂停。拖动图层可调整起点。M 静音，S 独听。**保存会应用当前静音和独听状态**。浏览器草稿可以撤销或重做，切换浏览器前先保存新版本。保存不会自动取代交付版，选用或退回会写一条新决定。可随时点回原件并恢复。

`mix.json` 可从下例起步。使用素材 ID 引用同项目或通用原声。所有时间为秒，图层淡入淡出为毫秒，增益为 dB，滤波频率为 Hz。缺省 48 kHz 立体声，自动取最长图层的结束位置。按最终峰值整体衰减防止削波，归一化目标为 −1 dBFS，最后再应用总增益。

```json
{
  "rate": 48000,
  "layers": [
    {"id":"0123456789abcdefabcd", "start":0.05, "length":0.4, "gain_db":-3, "fade_out":40},
    {"kind":"body", "at":0.03, "length":0.22, "freq":128, "half":0.042, "gain_db":-14}
  ]
}
```

单次 1–32 层，最长 120 秒。`sample` 为原声切片，可设置速度、声像、低切和高切。`body`、`air`、`line` 分别合成撞击低频、气流和弦振。短窗匹配或合成音色限 30 秒内使用。需要还原复杂配方时可用 `groups` 编排 48 kHz 移动声像子混音，用 `wrap` 和 `phase` 建立周期纹理，或为短拟音设置 `bus` 反射和能量。参数与上限见 [mixer.py](../app/mixer.py) 及 [测试配方](../tests/test_production.py)。输入为数值和资产 ID，工作台不执行配方脚本。旧成品只有在已有可用数值配方时才显示可编辑的原始分层，其他素材从单层开始。

```bash
./soundbench mix ITEM_ID mix.json --project Demo --note '短尾撞击'
./soundbench mixes ITEM_ID --project Demo
./soundbench mixes ITEM_ID --version VERSION_ID --project Demo
./soundbench select ITEM_ID VERSION_ID --project Demo --note '已复听'
./soundbench select ITEM_ID original --project Demo
```

`POST /api/mix/preview` 和 `POST /api/mix` 均接收 `id`、`project`、`recipe`。前者只返回临时 WAV，后者还可传 `parent` 和 `note`。`POST /api/mix/select` 接收 `version` 与 `status`（`approved`、`rejected` 或 `original`）。附带 `expected` 可防止覆盖其他页面刚做的选择。`GET /api/mixes/ID?project=Demo` 读历史。`GET /api/peaks/ID?bins=2048&start=0&end=1` 读取局部波形，允许 16–16384 个采样区间。

## 视频复听

导入浏览器可以解码的 MP4 或 WebM，视频不超过 1 GiB，另可加 0–6 条 WAV。导入会复制文件，请预留空间。外部音轨按片头同步，长度不一致时请先对齐音频。帧位置按填入的固定帧率换算，可变帧率录屏应先转换。盲听时隐藏轨道名称并调整顺序。画面时间用于定位和校正，实际播放同步精度还受浏览器解码、音频设备和录屏影响。

```bash
./soundbench review-import take01 scene.mp4 --project Demo --fps 60 \
  --track '基础版=a.wav' --track '候选版=b.wav'
./soundbench reviews --project Demo
./soundbench review REVIEW_ID
./soundbench review-note REVIEW_ID --time 1.95 --track 1 --status revise --text '撞击提前一帧'
```

`clip` 与素材事件清单里的片段名一致时，复听页会显示相关事件。方向键逐帧定位。外部轨序从 0 开始，−1 表示视频原声。`GET /api/reviews/ID/video` 和 `GET /api/reviews/ID/0` 接受单个字节范围请求。导入 API 的分段格式见 [CLI](../app/cli.py) 的 `attach_review`。`POST /api/reviews/note` 保存意见和审核状态。

## 批量交付

`plan.json` 列出本次**完整**目标集。默认 `auto` 选用已批准版本，无选版时用原件。`original` 强制使用原件，`edit` 应用已保存的项目剪辑，`selected` 要求已有选版。文件名是相对路径，不允许上级目录、绝对路径和重复目标。提交前检查授权备注、来源和试听结果，工具不能替你做使用授权判断。

```json
{"project":"Demo","changed_only":true,"items":[
  {"id":"0123456789abcdefabcd","target":"sfx/impact.wav","mode":"auto"}
]}
```

```bash
./soundbench deliver plan.json
./soundbench deliver plan.json --apply TOKEN_FROM_PREVIEW
./soundbench deliveries --project Demo
```

`POST /api/deliver` 先返回预检结果和 `token`。在原请求中再加 `apply: true` 及该令牌才会写入。选版或内容发生变化时需要重新预检。`changed_only` 按相对路径与上一次交付清单的 WAV 摘要比较，首次等同全量。标记移出的目标仅列入 `removed`，不会删除文件。变更包须和此前的完整包及中间增量一起使用。不同交付范围建议生成全量以免混淆。输出在 `projects/<项目 ID>/deliveries/<包 ID>/`，包含 `manifest.json` 与 `audio/`，不会写入游戏工程。
