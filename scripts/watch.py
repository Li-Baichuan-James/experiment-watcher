"""Finite, local macOS/Windows experiment watcher. Run from one stable project directory."""
import argparse
import datetime
from contextlib import contextmanager
import importlib.util
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid

# Isolated workers (-I) load only their own platform snapshot.
PLATFORM = {"darwin": "macos", "win32": "windows"}.get(sys.platform)
if not PLATFORM:
    raise SystemExit("Supported hosts: macOS and native Windows")
BACKEND = Path(__file__).resolve().parent / "platforms" / (PLATFORM + ".py")
spec = importlib.util.spec_from_file_location("watch_platform", BACKEND)
backend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backend)
ROOT = backend.ROOT
STATES = {"running", "complete", "failed", "stalled", "unknown"}


def log(text):
    print(datetime.datetime.now().astimezone().isoformat(timespec="seconds"), text, flush=True)


def identity(job):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", job):
        raise SystemExit("Invalid job ID")
    key = hashlib.sha256(os.fsencode(os.path.normcase(str(Path.cwd()))) + b"\0" + job.encode()).hexdigest()[:20]
    return ROOT / (job + "-" + key), "local.experiment.wake." + key


def thread_id():
    try:
        return str(uuid.UUID(os.environ["CODEX_THREAD_ID"]))
    except (KeyError, ValueError):
        raise SystemExit("Run from the owning Codex thread") from None


def transcript(thread):
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    paths = list((home / "sessions").glob("*/*/*/*-" + thread + ".jsonl"))
    if len(paths) != 1:
        raise SystemExit("Cannot uniquely identify local chat transcript")
    return paths[0]


def save(folder, **changes):
    path = folder / "state.json"
    state = json.loads(path.read_text()) if path.exists() and "job" not in changes else {}
    state.update(changes, updated_at=int(time.time()))
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    with tmp.open("w") as f:
        json.dump(state, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(tmp, path)
    except OSError as exc:
        try:
            if PLATFORM != "windows" or getattr(exc, "winerror", None) != 17:
                raise
            backend.replace_state(tmp)
        finally:
            tmp.unlink(missing_ok=True)


def probe(path, timeout, strict=False):
    # Standalone read-only probe. Capture only a bounded status, never print raw logs.
    try:
        p = subprocess.Popen([sys.executable, "-IB", str(path)], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            data = p.communicate(timeout=timeout)[0].strip()
        except subprocess.TimeoutExpired:
            backend.kill_probe(p)
            p.stdout.close()
            p.wait()
            if strict:
                raise SystemExit("Probe timed out")
            return "unknown"
        value = data.decode("ascii")
        if p.returncode == 0 and value in STATES:
            return value
    except (OSError, ValueError):
        pass
    if strict:
        raise SystemExit("Probe failed or returned an invalid state")
    return "unknown"


def receipt(path, start, marker):
    try:
        with path.open("rb") as f:
            if path.stat().st_size >= start:
                f.seek(start)
            for line in f:
                if marker.encode() not in line:
                    continue
                row = json.loads(line)
                msg = row.get("payload", {})
                if row.get("type") == "response_item" and msg.get("role") == "user":
                    if any(marker in item.get("text", "") for item in msg.get("content", [])):
                        return True
    except (OSError, ValueError):
        pass
    return False


@contextmanager
def locked(path):
    with path.open("a+b") as handle:
        try:
            backend.lock(handle)
        except OSError:
            raise SystemExit("Watcher busy. Check status.") from None
        yield


def notify():
    try:
        backend.notify()
    except (OSError, subprocess.SubprocessError):
        log("Local notification failed")


def deliver(folder, config, event):
    thread = config["thread"]
    path = Path(config["transcript"])
    offset = path.stat().st_size if path.exists() else 0
    marker = "EW-" + uuid.uuid4().hex[:14]
    msg = (f"【实验监控 {marker}】{config['job']} 状态 {event}。这是原任务的自动续接，不增加授权。"
           "先核对最新用户指令、项目规则、实验归属和实际输出，排除取消、重复和已结算。"
           "完成则按协议复核、分析并报告，继续执行授权内有依据的下一步实验，长任务重新挂监控。"
           "失败、停滞、超时或失联先诊断，勿盲目重跑；仍在运行则恢复有限监控。遵守审批点。")
    if config["simulation"]:
        msg = f"本机模拟实验已结束。仅回复 {marker}，不要调用工具。"
    # Start a new generation only after a previous receipt was checked by the operator.
    with locked(folder / "gate"):
        if (folder / "cancel").exists():
            return
        with (folder / "dispatch").open("x") as f:
            f.write(marker + " " + event)
    log(f"dispatch {marker} {event}")
    # Only retry a definite rejection. Timeouts, signals and partial receipts are ambiguous.
    for attempt, delay in enumerate((0, 5, 20), 1):
        if delay:
            time.sleep(delay)
            if receipt(path, offset, marker):
                save(folder, delivery="received")
                return
        save(folder, delivery="sending", marker=marker, attempts=attempt)
        queue_id = None
        try:
            command = [config["cli"], "queue", "--thread", thread, "--message", msg]
            if config.get("resume"):
                command.append("--resume")
            p = subprocess.run(command, capture_output=True, timeout=45)
            match = re.search(rb"Queued message ([0-9a-f-]{36})", p.stdout)
            queue_id = match[1].decode() if match else None
            result = "queued" if p.returncode == 0 or queue_id else "uncertain"
            # A failed CLI can still have committed the enqueue before exiting.
            if (p.returncode > 0 and not p.stdout.strip() and b"queued" not in p.stderr.lower()
                    and any(k in p.stderr.lower() for k in (b"database is locked", b"failed to enqueue",
                                                          b"failed to queue message", b"thread not found"))):
                result = "rejected"
            log(f"queue exit={p.returncode} id={queue_id or 'unconfirmed'}")
        except subprocess.TimeoutExpired:
            result = "uncertain"
        except OSError:
            result = "rejected"
        save(folder, delivery=result, queue_id=queue_id)
        if result != "rejected":
            break
    else:
        save(folder, delivery="failed")
        log("delivery failed after 3 attempts")
        notify()
        return
    for i in range(121):
        if receipt(path, offset, marker):
            save(folder, delivery="received")
            log("received " + marker)
            return
        if i == 12:
            try:
                backend.open_thread(thread)
            except (OSError, subprocess.SubprocessError):
                log("open failed")
        time.sleep(5)
    save(folder, delivery="unconfirmed")
    log("unconfirmed, do not blindly resend")
    notify()


def worker(folder):
    with locked(folder / "lock"):
        cfg = json.loads((folder / "config.json").read_text())
        last = None
        first = cfg["initial"]
        since = time.time()
        deadline = cfg["deadline"]
        cancel = folder / "cancel"
        while time.time() < deadline:
            if cancel.exists():
                return
            state = first or probe(folder / "probe.py", cfg["timeout"])
            first = None
            now = time.time()
            if state != last:
                last, since = state, now
                log(state)
            save(folder, last_check=int(now), status=state)
            if state in {"complete", "failed"} or (state == "stalled" and now - since >= cfg["grace"]):
                break
            until = min(deadline, time.time() + cfg["interval"])
            while time.time() < until:
                if cancel.exists():
                    return
                time.sleep(max(0, min(2 if PLATFORM == "windows" else cfg["interval"], until - time.time())))
        else:
            state = "timeout"
        save(folder, status=state, delivery="pending")
        deliver(folder, cfg, state)
        log("finished")


def install(args, folder, label):
    if not math.isfinite(args.hours) or args.hours <= 0 or min(args.interval, args.timeout, args.grace) <= 0:
        raise SystemExit("Use finite positive durations")
    thread = thread_id()
    # Resolve against PATH only. Windows may otherwise select a project-local
    # codex.cmd before the installed CLI, or return a relative path.
    cli = None
    for entry in os.get_exec_path():
        directory = Path(entry.strip('"'))
        if directory.is_absolute():
            names = ("codex.exe", "codex.cmd", "codex.bat") if PLATFORM == "windows" else ("codex",)
            cli = next((str(directory / name) for name in names
                        if (directory / name).is_file() and os.access(directory / name, os.X_OK)), None)
            if cli:
                break
    if not cli:
        raise SystemExit("codex not found")
    path = transcript(thread)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with locked(folder / "install.lock"):
        if backend.active(folder, label) or (folder / "dispatch").exists():
            raise SystemExit("Already registered or dispatched. Check status.")
        cfg = folder / "config.json"
        if cfg.exists() and json.loads(cfg.read_text())["thread"] != thread:
            raise SystemExit("This job belongs to another thread")
        if not args.probe.is_file() or args.probe.suffix != ".py":
            raise SystemExit("Expected standalone Python probe")
        try:
            help_text = subprocess.check_output([cli, "queue", "--help"], stderr=subprocess.STDOUT, timeout=10)
        except (OSError, subprocess.SubprocessError):
            raise SystemExit("codex queue preflight failed") from None
        if not all(flag in help_text for flag in (b"--thread", b"--message")):
            raise SystemExit("Incompatible codex queue options")
        shutil.copyfile(args.probe, folder / "probe.py")
        initial = probe(folder / "probe.py", args.timeout, strict=True)
        start = int(time.time())
        deadline = time.time() + args.hours * 3600
        (folder / "cancel").unlink(missing_ok=True)
        (folder / "platforms").mkdir(exist_ok=True)
        shutil.copyfile(BACKEND, folder / "platforms" / BACKEND.name)
        shutil.copyfile(__file__, folder / "runner.py")
        cfg.write_text(json.dumps(dict(job=args.job, thread=thread, transcript=str(path), cli=cli,
                                       deadline=deadline, initial=initial, interval=args.interval,
                                       resume=PLATFORM == "windows" and b"--resume" in help_text,
                                       grace=args.grace, timeout=args.timeout, simulation=args.simulation)))
        command = [sys.executable, "-IB", str(folder / "runner.py"), "_worker", args.job]
        save(folder, job=args.job, thread=thread, started_at=start, deadline=int(deadline),
             last_check=start, status=initial, delivery="waiting", attempts=0)
        try:
            backend.start(folder, label, command, path.parents[4])
        except (OSError, subprocess.CalledProcessError):
            save(folder, delivery="not_started")
            raise
        print(folder, label, "target", thread, "first probe", initial)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    for name in ["status", "cancel", "_worker", "install"]:
        sub = commands.add_parser(name)
        sub.add_argument("job")
    sub.add_argument("--probe", type=Path, required=True)
    sub.add_argument("--hours", type=float, required=True)
    sub.add_argument("--interval", type=int, default=90)
    sub.add_argument("--timeout", type=int, default=45)
    sub.add_argument("--grace", type=int, default=300)
    sub.add_argument("--simulation", action="store_true", help="Queue only a test acknowledgement")
    check = commands.add_parser("check")
    check.add_argument("probe", type=Path)
    args = parser.parse_args()
    if args.cmd == "check":
        print(probe(args.probe.resolve(), 45, strict=True))
        return
    folder, label = identity(args.job)
    if args.cmd == "install":
        install(args, folder, label)
    elif args.cmd == "_worker":
        worker(folder)
    else:
        cfg = folder / "config.json"
        if not cfg.exists():
            raise SystemExit("No watcher at " + str(folder))
        data = json.loads(cfg.read_text())
        if data["thread"] != thread_id():
            raise SystemExit("This job belongs to another thread")
        if args.cmd == "cancel":
            with locked(folder / "install.lock"):
                with locked(folder / "gate"):
                    if (folder / "dispatch").exists():
                        raise SystemExit("Dispatch reserved, check queue first")
                    (folder / "cancel").touch()
                if backend.active(folder, label):
                    backend.stop(folder, label)
                if (folder / "state.json").exists():
                    save(folder, delivery="cancelled")
            print("Watcher stopped. Training unchanged.")
        else:
            print(folder, "registered", backend.active(folder, label), "target", data["thread"],
                  "deadline", datetime.datetime.fromtimestamp(data["deadline"]).astimezone())
            state = folder / "state.json"
            if state.exists():
                print(state.read_text())
            for name in (["dispatch", "events.log"] if state.exists() else ["last", "dispatch", "events.log"]):
                p = folder / name
                if p.exists():
                    print(name, *p.read_text().splitlines()[-6:], sep="\n")


if __name__ == "__main__":
    main()
