# Experiment Watcher

**简体中文** · [English](README.en.md)　|　macOS · Windows · Python 3.9+ · [MIT](LICENSE)

**训练跑完，让 Codex 回到原对话继续分析。** 等待期间，Python 在后台检查实验状态，不调用模型。Codex 收到提醒并开始分析后，会正常消耗 Token。

![模拟训练完成后，Watcher 通知原对话，Codex 对比基线并给出准确率差值](docs/demo-zh.gif)

*动图使用模拟数据并压缩了等待时间。进度曲线仅用于说明流程，工具本身无需打开仪表盘。*

Experiment Watcher 是一个独立的 Codex Skill。每批实验只启动一个临时进程。训练结束、失败、持续停滞或达到截止时间时，它通过 `codex queue` 向负责这批实验的对话投递提醒，核对回执后退出。后续分析和实验仍受原有授权限制。

## 使用前确认

- 电脑保持登录和清醒，ChatGPT 桌面端运行，网络可用。睡眠会延迟检查，重启后需要重新核实监控。
- 使用 Python 3.9+，无需安装第三方 Python 包。Mac 需要 launchctl，Windows 使用原生 Python 和 PowerShell，暂不支持从 WSL 启动。
- 需要本地 Codex 对话、CODEX_THREAD_ID、可读的本地会话记录，以及支持 `--thread` 和 `--message` 的 `codex queue`。用 `codex queue --help` 检查。不同版本的 CLI、会话格式和桌面端可能不兼容。
- 这是独立工具。投递回执只表示消息出现在本地对话记录中，无法保证后续分析成功。

## 安装

在运行 Codex 的电脑上安装 Git，按系统选择一组命令。以下示例使用默认的 `~/.codex` 目录，自定义了 `CODEX_HOME` 时请相应调整。已有同名 Skill 时先核对版本，避免覆盖。

**macOS**

```bash
python3 --version
codex queue --help
mkdir -p "$HOME/.codex/skills"
git clone https://github.com/Li-Baichuan-James/experiment-watcher.git "$HOME/.codex/skills/experiment-watcher"
```

**Windows · PowerShell**

```powershell
$Skills = Join-Path $HOME ".codex\skills"
New-Item -ItemType Directory -Force $Skills | Out-Null
git clone https://github.com/Li-Baichuan-James/experiment-watcher.git "$Skills\experiment-watcher"
python --version
codex queue --help
```

## 一分钟试用，无需 GPU

新开一个本地 Codex 对话，粘贴下面的指令。此次试用会向该对话投递一条真实的测试消息。

> 请在一个新的临时目录中，用 `$experiment-watcher` 自带的 examples/demo.py 挂载一次模拟监控。使用唯一任务 ID，加 --simulation --hours 0.1 --interval 10。首检应为 running。安排一个独立后台任务在 60 秒后在该目录创建 .demo-complete 文件。告诉我目录和任务 ID，随即结束本轮，等原对话收到 EW- 开头的回执标记。不要启动训练。

如果无需手动再发消息就看到了包含同一标记的 **Codex 回复**，说明这次唤醒成功。若只看到排队消息，检查桌面端是否打开、CLI 是否与桌面端共用会话目录，以及下方的投递状态。

## 用在自己的实验上

在负责训练的本地 Codex 对话中发送以下请求，按需修改成功条件和下一步操作。

> 用 `$experiment-watcher` 监控这批训练。先检查是否已有监控。请根据训练脚本和结果目录写一个只读探针，确认所有任务成功退出且指标文件齐全后，回到本对话汇总结果。失败时先诊断，不要自动重跑。

每个实验的完成条件由负责它的 Agent 判断。监控工具只接收一个状态词，具体约定见 [SKILL.md](SKILL.md)。请先检查探针源码，探针会以当前用户权限运行，Python 隔离模式不提供安全沙箱。

## 两个平台如何工作

| 平台 | 后台实现 | 本地目录 |
|---|---|---|
| [macOS](scripts/platforms/macos.py) | 一次性 launchd 任务 | `~/Library/Logs/ExperimentWatcher/` |
| [Windows](scripts/platforms/windows.py) | 当前用户的隐藏 Python 进程，无需安装服务 | `%LOCALAPPDATA%\ExperimentWatcher` |

[统一入口](scripts/watch.py) 自动选择平台，共用探针协议、截止时间、重试和回执逻辑。请保留整个目录。启动时会复制平台模块和探针，运行中的监控继续使用自己的副本。

Windows 版为试验性支持。CLI 帮助中有 `--resume` 时会请求恢复会话。该选项依赖可用的 Codex 后台进程，入队成功仍可能恢复失败。请确保 CLI 和桌面端使用同一用户和会话目录。某些终端或沙箱会在命令结束时清理子进程。首次使用前，务必在目标 App 中做一次上面的一分钟试用，确认结束本轮后仍能收到新回复。自动化测试使用模拟 CLI，不验证桌面端。

## 只检查探针，不发消息

macOS 下运行以下命令。示例只在临时目录中模拟结果文件出现，不会注册后台任务或向 App 发消息。

```bash
cd "$HOME/.codex/skills/experiment-watcher"
W="$PWD/scripts/watch.py"
P="$PWD/examples/demo.py"
(
  set -e
  cd "$(mktemp -d)"
  python3 -B "$W" check "$P"  # running
  touch .demo-complete
  python3 -B "$W" check "$P"  # complete
)
```

Windows PowerShell 下可做相同的本地检查：

```powershell
$Root = "$HOME\.codex\skills\experiment-watcher"
$W = "$Root\scripts\watch.py"
$P = "$Root\examples\demo.py"
$Demo = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))
Push-Location $Demo.FullName
try {
    python -B $W check $P  # running
    New-Item -ItemType File .demo-complete | Out-Null
    python -B $W check $P  # complete
} finally { Pop-Location }
```

## 查看和停止

让原对话在挂载时的工作目录运行以下命令，替换 run-id。取消只停止尚未派发的监控，不停止训练。

```bash
W="$HOME/.codex/skills/experiment-watcher/scripts/watch.py"
python3 -B "$W" status run-id
# 需要停止时再执行 python3 -B "$W" cancel run-id
```

Windows PowerShell 使用以下命令。取消时会等待正在执行的探针退出。

```powershell
$W = "$HOME\.codex\skills\experiment-watcher\scripts\watch.py"
python -B $W status run-id
# 需要停止时再执行 python -B $W cancel run-id
```

- 默认每 90 秒检查一次。临时失联返回 unknown，等待至恢复或截止。明确投递失败时最多再试两次。投递结果不明时只查回执，避免重复触发。
- 约一分钟未确认时会尝试打开原对话，约十分钟后仍未确认则尝试发出系统通知。查看 state.json 时区分实验状态 status 与消息状态 delivery。
- 运行副本、探针、会话标识、路径和日志保存在上表对应的本地目录。不要公开这些文件，探针内不要写入凭证。队列消息不附带原始训练日志。
- 卸载前等现有监控结束或逐个取消，随后移走 Skill 目录。已启动的副本和历史日志独立保留。

## 开发与测试

在仓库根目录运行 `python3 -B -m unittest discover -s tests -v`，Windows 用 `python` 替换 `python3`。离线测试使用临时文件和模拟队列，不触碰真实对话或运行中的实验。

## 许可

本项目采用 [MIT 许可证](LICENSE)。
