# 在开发机上连接 SoundBench

只使用从可信工作台取回的接入包。解压到自己的固定目录，保留旁边的地址文件及公开证书。密钥单独发放，每台设备使用一把。目录放在游戏仓库和共享云盘以外。Python 3.11 及以上即可，无需安装音频模型或额外 Python 包。

1. 如果 `soundbench.json` 中是 `127.0.0.1`，请先将此机同一端口通过 SSH 转发至工作台。局域网 HTTPS 连接可直接继续。
2. 在解压目录运行 `python3 soundbench_client.py setup`。Windows 可用 `py -3 soundbench_client.py setup`。按提示粘贴设备密钥，输入不回显。也可事先把单独收到的 `soundbench.token` 放在同一目录，macOS 和 Linux 运行 `chmod 600 soundbench.token`。Windows 请使用仅本用户可读的目录。
3. 命令会核对证书、读取项目并将 `soundbench` 加到本机 Codex。重新打开客户端或新建会话。可先请智能体「列出 SoundBench 的工作区和项目，只读检查」。在多台电脑上新建同名项目时，请说清目标工作区。
4. 以后可用 `python3 soundbench_client.py doctor` 检查连接。没有 Codex CLI 时在客户端手动添加 stdio MCP，程序填 Python 的绝对路径，参数依次填本脚本的绝对路径、`stdio`。如果本机有同名服务，可在首次 setup 时指定 `--name soundbench2`。

## 交给 Codex 的工作说明

先调用 `soundbench_list_projects`，确认工作区、授权和目标项目。需要跨库查找时，调用 `soundbench_search_library`，按条目返回的 `library` 和 `id` 使用 `soundbench_download_library`。生成时用 `project` 传项目名，其他工作区另传其 `workspace` 编号。每次生成分配新的 `request_id`，超时后原样重发。用 `soundbench_get_job` 等待任务完成，取 `ids` 准备单个 WAV 或多个文件的 ZIP。

文件请在解压目录运行下列命令。把大写占位符换成下载工具返回的 `download_id` 和 `sha256`。不要把密钥发给智能体或作为参数传递。脚本从本机密钥文件读取凭据，校验摘要，只写入新文件。

```bash
python3 soundbench_client.py fetch DOWNLOAD_ID --sha256 SHA256 --out take.wav
```

临时文件最长保留 15 分钟。过期后再按素材编号申请。服务停止、设备密钥撤销或到期后，需要在主机检查连接。更换凭据时请先移走旧的密钥文件。更换地址或证书后用新包里的地址、脚本及证书替换原文件，保留私有密钥文件。不要跳过证书验证。

项目管理权限允许创建项目以及在可写工作区中的已有项目生产素材。已有素材会保留。只读设备只可查询和交付授权内容。不同设备互相看得到授权项目的成果，任务操作只限本设备提交的任务。
