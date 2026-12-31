"""Run the real launcher against a private test directory and a fake CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

REPO = Path(__file__).resolve().parents[1]
WIN = sys.platform == "win32"


class BackgroundTest(unittest.TestCase):
    def test_lifecycle(self):
        if not WIN and subprocess.run(["launchctl", "print", f"gui/{os.getuid()}"],
                                      capture_output=True).returncode:
            self.skipTest("No macOS GUI login domain")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve() / "test space"
            base.mkdir()
            thread = str(uuid.uuid4())
            home = base / ".codex"
            sessions = home / "sessions/2000/01/01"
            sessions.mkdir(parents=True)
            chat = sessions / ("demo-" + thread + ".jsonl")
            chat.touch()
            env = dict(os.environ, HOME=str(base), LOCALAPPDATA=str(base), CODEX_HOME=str(home),
                       CODEX_THREAD_ID=thread, PATH=str(base) + os.pathsep + os.environ["PATH"])
            logs = base / ("ExperimentWatcher" if WIN else "Library/Logs/ExperimentWatcher")
            fake = base / "fake.py"
            fake.write_text(f"""
import json, sys
from pathlib import Path
if '--help' in sys.argv:
    print('--thread --message --resume')
else:
    assert sys.argv[1:4] == ['queue', '--thread', {thread!r}]
    assert ('--resume' in sys.argv) == {WIN!r}
    text = sys.argv[sys.argv.index('--message')+1]
    assert 'EW-' in text
    with Path({str(chat)!r}).open('a') as f:
        print(json.dumps(dict(type='response_item', payload=dict(role='user', content=[dict(text=text)]))), file=f)
""", encoding="utf-8")
            cli = base / ("codex.cmd" if WIN else "codex")
            cli.write_text(('@' if WIN else '#!/bin/sh\nexec ') +
                           f'"{sys.executable}" "{fake}" ' + ('%*' if WIN else '"$@"') + '\n')
            cli.chmod(0o700)

            def run(*args, success=True):
                p = subprocess.run([sys.executable, "-IB", str(REPO / "scripts/watch.py"), *args],
                                   env=env, cwd=base, capture_output=True, timeout=25)
                self.assertEqual(p.returncode == 0, success, p.stderr)
                return p.stdout

            opts = ["--hours", "0.02", "--interval", "1", "--simulation",
                    "--probe", str(REPO / "examples/demo.py")]
            for job in ("stop", "finish"):
                run("install", job, *opts)
                folder = next(logs.glob(job + "-*"))
                cfg = json.loads((folder / "config.json").read_bytes())
                self.assertEqual(Path(cfg["cli"]).resolve(), cli)
                self.assertIn(b"registered True", run("status", job))
                run("install", job, *opts, success=False)
                if job == "stop":
                    self.assertIn(b"Training unchanged", run("cancel", job))
                    self.assertIn(b"cancelled", run("status", job))
                    self.assertFalse((folder / "dispatch").exists())
                    continue
                (base / ".demo-complete").touch()
                for _ in range(50):
                    state = run("status", job)
                    if b'received' in state and b'registered False' in state:
                        break
                    time.sleep(0.25)
                else:
                    self.fail((state, (folder / "errors.log").read_bytes()))
                self.assertEqual(len(chat.read_bytes().splitlines()), 1)
                run("install", job, *opts, success=False)
