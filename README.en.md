# Experiment Watcher

[简体中文](README.md) · **English**　|　macOS · Windows · Python 3.9+ · [MIT](LICENSE)

**When training finishes, let Codex pick up in the same thread.** A small Python process checks your experiment in the background. Waiting makes no model calls. Normal model usage resumes when Codex handles the message.

![Simulated run finishing, followed by Codex comparing accuracy with a baseline in the original thread](docs/demo-en.gif)

*Illustration with simulated data and compressed time. The chart explains the sequence. No dashboard is required.*

Experiment Watcher is an independent Codex Skill. Each batch gets one temporary worker. On completion, failure, a sustained stall or a deadline, it sends a message to the owning thread via `codex queue`, checks for a receipt and exits. The notification grants no additional permissions.

## Before you start

- Install Git and Python 3.9+ on the computer running Codex. No third-party Python packages are required. Use macOS with `launchctl` or native Windows with PowerShell. WSL is unsupported.
- Keep the computer awake and logged in, the desktop app running and the network available. Sleep delays checks. Verify the watcher after a restart.
- You need a local Codex thread with `CODEX_THREAD_ID`, a readable local transcript and a CLI whose `codex queue --help` lists `--thread` and `--message`. CLI versions, transcript formats and desktop behavior can vary.
- A receipt confirms that the message appeared in the local transcript. It cannot confirm that the model finished the analysis.

## Install

Choose one platform. The examples assume the default `~/.codex` directory. Adjust the paths if you use a custom `CODEX_HOME`. Check for an existing installation before cloning.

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

## Try a one-minute run without a GPU

Open a new local Codex thread and paste the prompt below. This sends a real test message to that thread.

> Use `$experiment-watcher` in a fresh temporary directory. Install the bundled `examples/demo.py` probe with a unique job ID and `--simulation --hours 0.1 --interval 10`. Verify the first check returns `running`. Schedule a separate background task to create `.demo-complete` in that directory after 60 seconds. Tell me the directory and job ID, then end this turn. Do not start training.

Look for a **Codex reply** containing the same `EW-` marker as the incoming test message, without sending a follow-up yourself. If you only see a queued message, check that the desktop app is open, the CLI shares its session directory and the worker is still running.

## Watch your own experiment

In the thread responsible for the experiment, tailor this prompt to your success criteria and allowed next steps.

> Use `$experiment-watcher` to monitor this training batch. Check for an existing watcher first. Write a read-only probe based on the training script and output directory. Once all jobs have exited successfully and all metrics are present, summarize the results in this thread. Diagnose failures before taking action. Do not restart training automatically.

Review the probe before running it. It runs with your user permissions and Python isolated mode does not sandbox it. Each check prints one word from the [probe contract](SKILL.md) — `running`, `complete`, `failed`, `stalled` or `unknown`. The bundled Skill instructions and automatic reminder text are in Chinese.

## Platform behavior

| Platform | Background worker | Local files |
|---|---|---|
| [macOS](scripts/platforms/macos.py) | One-shot launchd job | `~/Library/Logs/ExperimentWatcher/` |
| [Windows](scripts/platforms/windows.py) | Hidden Python process in your login session | `%LOCALAPPDATA%\ExperimentWatcher` |

The [shared entry point](scripts/watch.py) selects the platform automatically. Keep the folder intact. Each worker gets its own copies of the runner, platform module and probe.

Windows support is experimental. When available, the CLI’s `--resume` option requests session recovery. A message can be queued even if recovery fails. Some shells or sandboxes clean up child processes when the command ends. Try the one-minute test on your desktop before relying on unattended runs. Automated tests use a simulated CLI.

## Check the probe without sending messages

These checks simulate a result file in a temporary directory. They do not start a worker.

**macOS**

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

**Windows · PowerShell**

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

## Inspect or cancel a watcher

Use the original thread and working directory. Replace `run-id` with your job ID. Cancel stops a watcher before dispatch and leaves training untouched.

**macOS**

```bash
W="$HOME/.codex/skills/experiment-watcher/scripts/watch.py"
python3 -B "$W" status run-id
# To stop the watcher, run python3 -B "$W" cancel run-id
```

**Windows · PowerShell**

```powershell
$W = "$HOME\.codex\skills\experiment-watcher\scripts\watch.py"
python -B $W status run-id
# To stop the watcher, run python -B $W cancel run-id
```

- Checks run every 90 seconds by default. Temporary loss of access yields `unknown` until recovery or the deadline. A definite rejection gets up to two retries. An ambiguous result triggers receipt checks only.
- After about a minute without a receipt, the worker tries to open the thread. After about ten minutes, it attempts a system notification. In `state.json`, distinguish experiment `status` from message `delivery`. On Windows, cancellation may wait for a probe to finish.
- The local directories above contain runner copies, probes, session IDs, paths and logs. Keep them private. Never put credentials in a probe. Queue messages omit raw training logs.
- To uninstall, let workers finish or cancel them individually, then move the Skill folder out of the skills directory. Existing worker copies and historical logs remain separate.

## Tests

From the repository root run `python3 -B -m unittest discover -s tests -v` (use `python` on Windows). The tests use temporary files and a mock queue, leaving actual threads and experiments untouched.

## License

Released under the [MIT License](LICENSE).
