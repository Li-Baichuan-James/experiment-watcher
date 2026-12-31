"""macOS one-shot launch agent."""
import fcntl
import os
from pathlib import Path
import plistlib
import signal
import subprocess

ROOT = Path.home() / "Library/Logs/ExperimentWatcher"
DOMAIN = f"gui/{os.getuid()}"


def lock(file):
    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


def active(folder, label):
    return subprocess.run(["launchctl", "print", DOMAIN + "/" + label], capture_output=True).returncode == 0


def start(folder, label, command, home):
    plist = folder / "once.plist"
    config = dict(Label=label, ProgramArguments=command, WorkingDirectory=str(Path.cwd()),
                  RunAtLoad=True, KeepAlive=False, LaunchOnlyOnce=True,
                  EnvironmentVariables={"HOME": str(Path.home()), "PATH": os.environ["PATH"],
                                        "CODEX_HOME": str(home)},
                  StandardOutPath=str(folder / "events.log"), StandardErrorPath=str(folder / "errors.log"))
    plist.write_bytes(plistlib.dumps(config))
    subprocess.run(["launchctl", "bootstrap", DOMAIN, str(plist)], check=True)


def stop(folder, label):
    subprocess.run(["launchctl", "bootout", DOMAIN + "/" + label], check=True)


def kill_probe(p):
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def open_thread(thread):
    subprocess.run(["/usr/bin/open", "-g", "-a", "ChatGPT", "codex://threads/" + thread],
                   capture_output=True, timeout=20, check=True)


def notify():
    subprocess.run(["/usr/bin/osascript", "-e",
                    'display notification "请核对原对话队列及 ExperimentWatcher 日志" with title "实验唤醒未确认"'],
                   capture_output=True, timeout=20)
