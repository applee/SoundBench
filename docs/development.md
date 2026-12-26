# 开发与验证

## 结构

- `app/records.py` 校验记录、路径和外部配方。`app/projects.py` 管理稳定项目 ID 和项目内标注。
- `app/store.py` 维护工作区、原件、任务和导出。活跃素材的 `project_id` 与 `project_ids` 决定关联关系，标注按项目和素材 ID 独立保存。只修改标注不会重写原声。
- `app/catalog.py` 将有效记录派生为 SQLite 索引，按素材与各项目视图建立检索文档。短中文词使用相邻双字，较长文字使用 FTS5 trigram 和字面复核，单字使用子串查询。SQLite 缺少相应全文扩展时回退到字面匹配。普通修改只更新一条素材的文档。打开工作区仍需读取清单并与索引指纹比较。
- `app/mixer.py` 和 `app/spatial.py` 渲染受限的数值配方。`app/production.py` 管理只增不改的合成版本和选版历史。`app/reviews.py` 管理本地视频、音轨和逐点审核。`app/delivery.py` 校验交付计划并发布包。
- `app/model_catalog.json` 仅包含支持文件的相对路径、固定修订、体积和 SHA-256。`model_catalog.py` 解析清单，`model_download.py` 处理显式 HTTPS 请求、重定向限制与断点。目录和生成路径不应发起网络请求。
- `app/model_library.py` 负责本机检查、预览和复用决策。`model_transfers.py` 管理安装任务。`model_store.py` 在模型库独占锁下登记完整目录并一次写入启用指针。`model_manager.py` 提供界面和 CLI 共用的操作与独立试音。
- `app/models.py` 注册任务能力、文件检查和项目偏好。`app/music.py` 在整采样帧上计算分段、交叉淡化和接缝试听。`app/static/music.js` 使用 Web Audio 播放服务器渲染的实际结果。
- `app/transfer.py` 处理旧库预检、复制、校验、工作区备份和恢复。迁移代码与具体游戏、角色和目录无关。
- `app/agent_service.py` 托管独立的 `app/mcp_gateway.py`。MCP SDK 只在可选进程中导入。`app/agents.py` 按设备授权分派，`app/agent_tools.py` 定义参数。`agent_libraries.py` 只读登记库并将授权项目操作转给同一安装下的工作台。`agent_files.py` 发放短期下载编号。`agent_jobs.py` 复用原任务持久化和队列。`agent_devices.py` 的配对窗口在内存中运行，`agent_keys.py` 单独持久化授权和使用统计。`agent_discovery.py` 和 `agent_startup.py` 负责可选的 Bonjour 发布和登录恢复。
- `agent_pairing.py` 根据当前监听地址导出接入包。开发机端 `soundbench_client.py`、`soundbench_install.py`、`soundbench_discovery.py` 和 `soundbench_projects.py` 只依赖标准库，必须一起交付。在本机处理 `soundbench_local_*` 请求，远程目录不得提供同名工具。绑定和历史属于开发机本地状态，游戏仓库只同步项目配置和经选择的交付物。
- `app/server.py` 只监听本机地址。`app/control.py` 检查工作区和端口身份，`app/cli.py` 复用 HTTP 接口。离线维护命令直接处理工作区。`service` 和 `soundbench` 读取本机配置。
- `app/static/` 为原生 HTML、CSS、JavaScript，无前端构建步骤。`core.js` 提供状态、图标和请求函数，`player.js` 负责播放编辑，`generator.js` 负责生成，`inspector.js` 负责关系与标注，`app.js` 负责检索、项目和页面启动。
- `app/dsp.py` 负责本地 WAV 处理。`app/prompts.py` 提供本地词表与可选翻译。`app/jobs.py` 串行管理批次，`app/engine.py` 在独立子进程加载可选推理库。

- `app/speech.py` 维护角色版本、读音词典和分段预览。`app/voice_refs.py` 校验并封存项目样声和逐字稿。`app/speech_engine.py` 在生成子进程分派 CustomVoice、VoiceDesign 和带参考音频的 Base，音频按实际采样帧拼接。`app/speech_output.py` 校验分段、导出包和字幕。`voice.js` 处理角色、草稿和任务，`voice_takes.js` 处理录音与播放。`voice_sources.js` 管理样声设计、授权与选择。
- `app/pronunciation.py` 在原文坐标上编译读音，分段时不拆开命中的词。`app/voice_refs.py` 从同版本原始样声排练，`voice_direction.js` 展示读法和表演样声。批量、单条和重试使用同一份音频及逐字稿校验。
- `app/acting.py` 校验分句、重音、停顿和按版本保存的预设。`app/voice_protection.py` 在请求内重绑定 Base 参考路径的指定方法，使用原声或归一化混合特征。不要改动共享模型，升级推理库时要验证实际调用了特征替换，并比对前后两次自然表演的 WAV。
- `app/audition.py` 冻结单行的角色对照组和候选偏移。推理与任务进程使用同一版触发规则，先保留 2 个名额，发现风险时总数变为 4。中断恢复要同时校验偏移、种子、已完成素材、对照组和上限。
- `voice_director.js` 编辑分句和预设。`voice_blind.js` 用浏览器 Web Audio 在整组中匹配有效帧的 RMS，分段沿用整句的增益。听评分数只由使用者下载，勿写回素材。
- `app/voice_assessment.py` 固定录音、原始样声和模型修订。`app/voice_scores.py` 在独立进程提取特征并返回相似度，勿持久化向量。`voice_assessment.js` 仅提供对比和复听筛选。调整打分规则或取样方法时同步更新 `METHOD` 或 `SEGMENT_METHOD`，保留历史报告的校验能力。
- `app/voice_batches.py` 和 `voice_batch.js` 负责台词预检、排队、进度和选版。批次来自原任务以及 `retry_of` 链。补录时按历史候选数偏移种子并校验音色、模型和文件快照。备份须覆盖 `voice-references`、`voice-directions`、`voice-assessments`、`voice-deliveries`、`voice-mixes`、任务、素材和角色记录。

## 本地回归

在仓库根目录运行。使用与应用相同的环境，`DATA` 取 [README](../README.md) 配置的绝对路径。测试只在独立临时工作区写入，若希望临时文件也在数据盘，可按下面的方式设置。

```bash
mkdir -p "$DATA/test-tmp"
export TMPDIR="$DATA/test-tmp"
export SOUNDBENCH_DATA="$DATA"
export SOUNDBENCH_PYTHON="$DATA/.venv/bin/python"
"$SOUNDBENCH_PYTHON" -B -m unittest discover -s tests -v
```

安装[可选 MCP 环境](agents.md)后，设置 `export SOUNDBENCH_MCP_PYTHON="$DATA/.mcp-venv/bin/python"` 再执行上述命令。可仅测试新模块：

```bash
"$SOUNDBENCH_PYTHON" -B -m unittest discover -s tests -p 'test_agent*.py' -v
"$SOUNDBENCH_PYTHON" -B -m unittest tests.test_mcp_client tests.test_mcp_projects tests.test_client_setup -v
```

协议测试在临时工作区通过回环地址同时运行官方 SDK 的多个客户端，检查授权范围、跨库访问、项目资源、HTTPS、stdio、传输和撤销。未设置可选解释器时跳过相应测试。实机模型加载、局域网防火墙和另一台物理设备的连接需分别验证。

核心测试用标准库合成 WAV，覆盖音频边界、搜索、关联、项目剪辑、导出、异常恢复、只读预检、重复迁移、工作区锁、服务和 CLI。仅真实离线翻译用例需要本机已安装的翻译模型。常规测试不加载音效权重，也不能代替生成试听。模型管理回归通过小型本机样本和模拟响应检查断点、离线缺件、同长度损坏、断电恢复、版本切换、排队快照和旧任务重试。验证真实下载和切换时，请使用独立的 `SOUNDBENCH_HOME`、`SOUNDBENCH_MODELS` 和 `SOUNDBENCH_PORT`。切勿在生产模型或素材唯一副本上模拟故障。

可选浏览器回归需要 Node.js、`playwright-core` 和本地 Chromium 系浏览器。以下示例将测试依赖放在数据盘。请按实际安装位置设置 `CHROME_PATH`。

```bash
npm install --prefix "$DATA/browser-tests" playwright-core
export NODE_PATH="$DATA/browser-tests/node_modules"
export CHROME_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
node tests/browser.cjs
```

测试会创建两个示例项目，使用临时端口，覆盖分页、事件、筛选、来源跳转、跨项目草稿、A/B、导入、合成选版、视频审核、增量交付、无模型模式、安装预览、离线目录报错、存储位置、音乐标记、音色版本、分项目台词草稿、读音替换、分段导出与窄屏操作。另起独立工作区，用本机合成波形检查固定角色分句预设、盲听、清分、评分和导出。结束时只停止测试工作区。失败时保留诊断目录。界面宽度模拟不代表移动设备实测。

配音单元测试使用本地合成波形。实测语音时，用独立工作区和有权试用的台词，至少复听两版同一句对白和一段多行旁白。逐项检查句尾、读音、音色、段间停顿、字幕文本和实际 WAV 帧边界。再用不同原创样声试读同一台词，检验角色辨识度。混合预设和固定声线录制一批，取消后补录，核对已完成候选没有重复。导出第二个候选并比较 ZIP 内的 WAV 摘要与原文字幕。用同一句和种子切换表演、分别指定同字异读。对照原始样声和不同角色，复听开头和强烈表演，核对筛选不会改选，下载的报告与保存记录一致。无模型环境可运行文本预览和检索。同一角色、样声、台词、种子下比较所选的策略对，再换新句和种子。分别报告声线、爆发力、情绪与咬字，语音过短时按证据不足处理。测试一例整句接近而收尾偏移的录音。核对实际帧边界、补录后候选总数、盲听及分段播放，确认报告不会修改录音。不要把私人台词或样片用于公开回归。

### 分句重录与混音验收

- `app/voice_modes.py` 统一声线权重，`app/audition.py` 和补录入口按配对偏移计算种子。复测第二条尚未完成就取消、重复预检令牌及追加两条的情况。
- `app/voice_edit.py` 校验来源、模型修订和锁定段，`app/voice_timing.py` 处理采样边界。至少重录一次中间段，直接比较前后 PCM。换用不同候选，核对保留区和输出字幕。对照原段、整句和尾句，区分短句和真实偏移。
- `app/voice_mix.py` 用 20 ms 窗口跟踪人声，背景提前降低并逐渐恢复。给两个候选用同一段配乐和同一命中事件。对照直混与避让，确认同位置、同余量、无削顶，核对单声道为避让版左右平均。听感仍需在设备和实际战斗中复核。
- 对保存过编辑与试听的工作区做备份，恢复到空目录后执行 `verify`，比较原声与五份试听 WAV 的摘要。在无模型环境验证预览、组合、混音、回放和分段交付。

## 维护注意事项

- 变更索引结构或规范化规则时，递增 `app/catalog.py` 的 `VERSION`。索引可从事实清单重建。更改事实格式前应明确版本、预检、迁移与回退策略。
- 原件和配方按数据处理。导入的项目路径只供登记，不自动运行脚本，也不写入游戏目录。
- 发布前检查 Git 跟踪的文件与待添加的文件。不要提交本机配置、真实素材、私有 API 响应、权重、缓存和测试录屏。勿将开发者的实际生产库用作公开演示。
- 格式检查可用 `ruff check app tests`、`ruff format --check app tests` 和 `prettier --check 'app/static/*.{js,html,css}' tests/browser.cjs`。
