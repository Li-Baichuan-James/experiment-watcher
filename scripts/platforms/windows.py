"""A hidden, session-local Windows worker. No service or admin rights required."""
import msvcrt
import os
from pathlib import Path
import subprocess
import time

ROOT = Path(os.environ["LOCALAPPDATA"]) / "ExperimentWatcher"


def replace_state(tmp):
    """Retry ERROR_NOT_SAME_DEVICE relative to the actual parent directory.

    Keep the flushed file intact until the rename commits. Copying over the
    live JSON would expose partial writes to status and concurrent readers.
    """
    import _winapi
    import ctypes as ct
    from contextlib import ExitStack

    name = "state.json"

    class RenameInfo(ct.Structure):
        _fields_ = [("flags", ct.c_ulong), ("root", ct.c_void_p),
                    ("length", ct.c_ulong), ("name", ct.c_wchar * len(name))]

    nt = ct.WinDLL("ntdll")
    with ExitStack() as handles:
        def open_handle(path, access, flags=0):
            # Share read/write/delete, OPEN_EXISTING.
            handle = _winapi.CreateFile(str(path), access, 7, 0, 3, flags, 0)
            handles.callback(_winapi.CloseHandle, handle)
            return ct.c_void_p(handle)

        parent = open_handle(tmp.parent, 0x20, 0x02000000)  # TRAVERSE, BACKUP_SEMANTICS
        source = open_handle(tmp, 0x10000)  # DELETE access required for rename
        # FileRenameInformationEx with REPLACE_IF_EXISTS | POSIX_SEMANTICS.
        info = RenameInfo(0x01 | 0x02, parent, len(name.encode("utf-16-le")), name)
        io_status = (ct.c_size_t * 2)()
        status = nt.NtSetInformationFile(source, io_status, ct.byref(info), ct.sizeof(info), 65)
        if status < 0:
            raise ct.WinError(nt.RtlNtStatusToDosError(status))


def lock(file):
    file.seek(0)
    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)


def active(folder, label):
    with (folder / "lock").open("a+b") as f:
        try:
            lock(f)
        except PermissionError:
            return True
    return False


def start(folder, label, command, home):
    env = dict(os.environ, CODEX_HOME=str(home), PYTHONUTF8="1")
    with (folder / "events.log").open("ab") as out, (folder / "errors.log").open("ab") as err:
        p = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                             env=env, close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW |
                             subprocess.CREATE_NEW_PROCESS_GROUP)
    for _ in range(200):
        if active(folder, label) or (folder / "dispatch").exists():
            return
        if p.poll() is not None:
            raise OSError("Worker exited during startup. Check errors.log")
        time.sleep(0.05)
    p.kill()
    p.wait()
    raise OSError("Worker startup timed out")


def stop(folder, label):
    # The worker observes the cancel flag even during a long polling interval.
    # An in-flight probe is allowed to finish within its own timeout.
    import json
    timeout = json.loads((folder / "config.json").read_bytes())["timeout"]
    end = time.monotonic() + timeout + 10
    while active(folder, label):
        if time.monotonic() >= end:
            raise SystemExit("Cancellation requested. Check status before reinstalling.")
        time.sleep(0.1)


def kill_probe(p):
    if p.poll() is None:
        try:
            subprocess.run(["taskkill.exe", "/PID", str(p.pid), "/T", "/F"],
                           capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        p.kill()


def open_thread(thread):
    os.startfile("codex://threads/" + thread)


def notify():
    # A bounded balloon notification in the logged-in user's session.
    script = """
Add-Type -AssemblyName System.Windows.Forms
$n = New-Object System.Windows.Forms.NotifyIcon
$n.Icon = [Drawing.SystemIcons]::Warning
$n.Visible = $true
$n.ShowBalloonTip(5000, 'Experiment Watcher', 'Check Codex and ExperimentWatcher logs.', 'Warning')
Start-Sleep -Seconds 6
$n.Dispose()
"""
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                   capture_output=True, timeout=15)
