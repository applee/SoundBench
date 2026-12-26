# 把 SoundBench 接入开发机的 Codex

使用从可信制作主机取得的完整接入包。包中包括客户端、启动脚本、地址和使用 HTTPS 时的公开证书。**没有设备密钥**。开发机需要 Python 3.11 或更新版本，自动注册需要 Codex CLI。无需复制模型、音频库或安装推理环境。

## 新设备

1. 在主机「智能体连接」启动 MCP 并下载接入包，传到开发机的个人目录并完整解压。若地址为 `127.0.0.1`，先将开发机同一端口通过 SSH 转发到主机。局域网 HTTPS 直接继续。
2. 在主机点「添加开发机」，窗口有效期五分钟。在开发机双击 macOS 的 `Connect.command` 或 Windows 的 `Connect.cmd`。也可让 Codex 在解压目录运行下方安装命令。
3. 核对两端出现的短码。选中匹配的申请，设置名称、权限和期限，点击「短码一致，批准配对」。**等开发机显示连接结果后**再结束配对。拒绝不认识的请求，切勿向聊天发送密钥。
4. 新建 Codex 会话或重启客户端。可先问「列出 SoundBench 中我能用的工作区和项目，只读检查」。按[项目绑定指南](binding.md)为每个游戏设置一次接收目录。

```bash
python3 soundbench_client.py install
```

Windows 可将 `python3` 换成 `py -3`。首次运行可加 `--label "书房开发机"` 指定显示名，加 `--skill` 安装随包提供的 SoundBench 操作指南。Skill 是可选项，遇到已有不同内容的同名 Skill 时保留原文件。若系统阻止脚本，先核实来源，直接在终端调用已核实的 Python 文件。

没有可用的 Codex CLI 时，安装程序会在验证后打印 stdio 服务配置。按输出中的 `command` 和 `args` 在 Codex 设置添加。确认 `CODEX_HOME` 与使用的 Codex 环境一致。安装完成后，配置和凭据保存在个人目录，可以移走解压包。

- macOS、Linux 默认使用 `~/.soundbench/clients/soundbench/`。
- Windows 默认使用 `%LOCALAPPDATA%\SoundBench\clients\soundbench\`，请使用仅当前用户可读的目录。
- 若同名 MCP 已用于其他服务，用 `install --name studio2`。不同配置分开保管凭据、绑定和历史。从解压目录运行诊断或绑定时，可在子命令前指定 `--profile studio2`。同一主机有多份配置时请明确选择。

## 让 Codex 取回素材

以下示例假设已绑定 `ford`，且需要的输出目录已经核对。

> 用 SoundBench 查找 ford 项目里已有的挡刀声。没有合适的就做一条 1.5 秒的近距离刀剑格挡声。等任务完成后自动取回到约定的音效目录，命名 sword，保留原版并报告文件位置和校验结果。

客户端在本机提供 5 个 `soundbench_local_*` 工具。`bindings` 核对授权，`search` 检索，`pull` 按素材或任务编号取件，`history` 查版本，`restore` 将旧版另存。任务未完成时，智能体按返回的任务编号继续等待。退出会话后可用原编号续取。多件按 ZIP 保存。客户端不常驻监视项目，也不会自动改写游戏脚本或覆盖已有文件。

设备拥有「项目管理」权限时可在主机创建新项目并在已接入的制作工作区生成。只读设备可以检索、交付授权内容。设备间共享有权限的成品，任务操作限提交任务的设备。请同时核对工作区和项目名。

## 维护和续期

在可信解压目录中执行，示例使用默认名称。换用自定义名称时，为 `install`、`uninstall` 增加对应的 `--name`。

```bash
python3 soundbench_client.py --profile soundbench doctor
python3 soundbench_client.py install --repair
python3 soundbench_client.py install --renew
python3 soundbench_client.py uninstall
```

- **检查**　`doctor` 测试网络、认证、工具及项目列表。连接失败先检查主机唤醒、外置盘、端口、证书与有效期。安装包启用自动发现时仅在原地址不可用后才尝试发现。不要跳过证书校验。
- **更新或修复**　新包在原服务名下重跑 `install` 会保留同一主机的凭据、绑定与历史。Python 路径变化时核实路径后使用 `--repair`。不同主机或其他同名服务不会被替换。
- **续期**　在主机打开配对窗口，开发机执行 `install --renew`。核对短码与原设备后批准。续期使用原设备凭据，领取后旧密钥失效，原任务继续归该设备。已暂停的设备先恢复。凭据丢失或已撤销时需要新授权。
- **移除**　`uninstall` 移除受管客户端的程序和 Codex 注册，保留设备凭据、历史、已安装的可选 Skill 和已交付文件。停用或转让机器前，在主机撤销设备并妥善清理开发机的私有目录。

## 保持 v0.10 连接和手动模式

原有开发机可以继续使用 v0.10 客户端。要增加本地工具，先核对主机身份，在原来的私有目录更新同一主机接入包的地址、证书和**全部四个 Python 文件**，保留 `soundbench.token`，用原 Python 执行 `python3 soundbench_client.py setup`。此模式会从当前目录运行，保留该目录。无需重发授权。若要另装独立客户端，请换名并单独配对。

手动发放的新设备也能用 `setup`，按提示输入密钥或将私有文件放在同一目录。macOS、Linux 需 `chmod 600 soundbench.token`。请勿在项目、命令参数或聊天中存放密钥。

需要手动下载时，先调用 `soundbench_download_asset` 或 `soundbench_download_library` 获取短期下载编号和摘要，再将下方大写占位符替换为返回值。文件名必须尚未使用。过期后可重新申请。

```bash
python3 soundbench_client.py fetch DOWNLOAD_ID --sha256 SHA256 --out take.wav
```
