"""Offline tests. No launchd registration, actual queues or chat access."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import watch


class WatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.chat = self.folder / "fake.jsonl"
        self.chat.touch()
        self.config = dict(thread="demo", job="demo", transcript=str(self.chat),
                           cli="fake", simulation=True)

    def state(self):
        return json.loads((self.folder / "state.json").read_text())

    @unittest.skipUnless(sys.platform == "win32", "Windows rename fallback")
    def test_state_replace_winerror_17(self):
        with patch.object(watch.os, "replace", side_effect=OSError(0, "different device", None, 17)):
            watch.save(self.folder, job="demo", status="running")
            watch.save(self.folder, status="complete")
        self.assertEqual(self.state()["job"], "demo")
        self.assertEqual(self.state()["status"], "complete")
        self.assertFalse(list(self.folder.glob("state.*.tmp")))

    def test_state_replace_other_error(self):
        watch.save(self.folder, job="demo", status="running")
        with patch.object(watch.os, "replace", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                watch.save(self.folder, status="complete")
        self.assertEqual(self.state()["status"], "running")
        self.assertFalse(list(self.folder.glob("state.*.tmp")))

    def test_probe(self):
        probe = self.folder / "probe.py"
        for state in watch.STATES:
            probe.write_text(f"print({state!r})")
            self.assertEqual(watch.probe(probe, 5, strict=True), state)
        probe.write_text("print('complete'); raise SystemExit(1)")
        self.assertEqual(watch.probe(probe, 5), "unknown")
        with self.assertRaises(SystemExit):
            watch.probe(probe, 5, strict=True)

    @patch.object(watch.time, "sleep")
    @patch.object(watch.subprocess, "run")
    def test_rejection_then_receipt(self, run, sleep):
        def queue(cmd, **kwargs):
            if run.call_count == 1:
                return subprocess.CompletedProcess(cmd, 1, b"", b"database is locked")
            self.assertEqual(cmd, run.call_args_list[0][0][0])
            row = {"type": "response_item", "payload": {
                "role": "user", "content": [{"text": cmd[-1]}]}}
            self.chat.write_text(json.dumps(row))
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        run.side_effect = queue
        watch.deliver(self.folder, self.config, "complete")
        self.assertEqual(self.state()["delivery"], "received")
        sleep.assert_called_once_with(5)
        with self.assertRaises(FileExistsError):
            watch.deliver(self.folder, self.config, "complete")
        self.assertEqual(run.call_count, 2)

    @patch.object(watch.time, "sleep")
    @patch.object(watch.subprocess, "run")
    def test_uncertain_never_resends(self, run, sleep):
        run.side_effect = subprocess.TimeoutExpired("fake", 45)
        with patch.object(watch, "notify") as notify:
            watch.deliver(self.folder, self.config, "failed")
            notify.assert_called_once()
        self.assertEqual(self.state()["delivery"], "unconfirmed")
        self.assertEqual(sum(c[0][0][0] == "fake" for c in run.call_args_list), 1)


if __name__ == "__main__":
    unittest.main()
