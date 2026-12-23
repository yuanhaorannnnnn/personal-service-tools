import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import read
import sync


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.enterContext(patch.object(read, "BASE", self.base))
        self.folder = self.base / ".codex-refs"
        self.folder.mkdir(mode=0o700)
        (self.folder / ".gitignore").write_text("*\n")
        (self.folder / ".ignore").write_text("!*.txt\n")
        (self.base / "sessions").mkdir(mode=0o700)

        self.state = sqlite3.connect(self.base / "state_5.sqlite")
        self.addCleanup(self.state.close)
        self.state.executescript("""
            CREATE TABLE threads(
                id TEXT PRIMARY KEY,
                rollout_path TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'vscode',
                archived INTEGER NOT NULL DEFAULT 0,
                name TEXT,
                title TEXT NOT NULL DEFAULT '',
                preview TEXT NOT NULL DEFAULT '',
                attached_thread_parent_id TEXT
            );
        """)

        self.hist = sqlite3.connect(self.base / "thread_history_1.sqlite")
        self.addCleanup(self.hist.close)
        self.hist.executescript("""
            CREATE TABLE thread_history_projection_state(thread_id TEXT PRIMARY KEY);
            CREATE TABLE thread_items(
                thread_id TEXT NOT NULL,
                rollout_ordinal INTEGER NOT NULL,
                item_json TEXT NOT NULL
            );
        """)

    def add(self, name="Topic", title="", source="vscode", archived=0, parent=None,
            projected=True, rollout_path=""):
        tid = str(uuid4())
        self.state.execute(
            "INSERT INTO threads(id, rollout_path, source, archived, name, title, preview, attached_thread_parent_id) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (tid, rollout_path, source, archived, name, title, title, parent),
        )
        self.state.commit()
        if projected:
            self.hist.execute("INSERT INTO thread_history_projection_state VALUES(?)", (tid,))
            self.hist.commit()
        return tid

    def run_sync(self):
        return sync.sync(self.folder)

    def test_active_archive_and_filters(self):
        tid = self.add(name="Topic")
        self.add(name="Archived", archived=1)
        self.add(name="Subagent", source='{"subagent":"review"}')
        self.add(name="Exec", source="exec")
        self.add(name="Attached", parent=str(uuid4()))
        self.add(name="Ghost", projected=False)
        self.add(name="", title="", projected=True)
        self.assertEqual(self.run_sync(), (1, 1, 0))
        self.assertEqual(self.run_sync(), (1, 0, 0))

        self.state.execute("UPDATE threads SET name='Renamed' WHERE id=?", (tid,))
        self.state.commit()
        self.assertEqual(self.run_sync(), (1, 1, 1))
        self.assertTrue((self.folder / ("Renamed" + sync.SUFFIX)).is_file())

        self.state.execute("UPDATE threads SET archived=1 WHERE id=?", (tid,))
        self.state.commit()
        self.assertEqual(self.run_sync(), (0, 0, 1))
        with self.assertRaisesRegex(ValueError, "active"):
            read.lookup(tid)

    def test_same_title_and_unsafe_characters(self):
        for _ in range(2):
            self.add(name="../a\n" + "字" * 100)
        self.assertEqual(self.run_sync(), (2, 2, 0))
        self.assertEqual(self.run_sync(), (2, 0, 0))
        for path in self.folder.glob("*.txt"):
            self.assertNotIn("\n", path.name)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_private_edits_and_links(self):
        self.add(name="Topic")
        self.run_sync()
        old = self.folder / ("Topic" + sync.SUFFIX)
        old.write_text("edited")
        self.add(name="Link")
        link = self.folder / ("Link" + sync.SUFFIX)
        link.symlink_to(old)
        self.assertEqual(self.run_sync(), (2, 2, 0))
        self.assertEqual(old.read_text(), "edited")
        self.assertTrue(link.is_symlink())
        (self.folder / ".gitignore").write_text("")
        with self.assertRaises(ValueError):
            self.run_sync()

    def test_read_from_history_and_redaction(self):
        tid = self.add(name="Topic")
        items = [
            (1, {"type": "userMessage", "content": [{"type": "text", "text": "hello"}]}),
            (2, {"type": "commandExecution", "command": "ls"}),
            (3, {"type": "reasoning", "summary": "hidden"}),
            (4, {"type": "agentMessage", "text": "token: secret-value", "phase": "commentary"}),
            (5, {"type": "userMessage", "content": [{"type": "text", "text": "next"}]}),
            (6, {"type": "agentMessage", "text": "reply 2", "phase": "final_answer"}),
            (7, {"type": "userMessage", "content": [{"type": "text", "text": "last"}]}),
            (8, {"type": "agentMessage", "text": "done", "phase": "final_answer"}),
        ]
        self.hist.executemany(
            "INSERT INTO thread_items VALUES(?,?,?)",
            [(tid, ord_, json.dumps(obj)) for ord_, obj in items],
        )
        self.hist.commit()

        out = read.read(tid)
        self.assertEqual(out["recorded_steps"], 8)
        self.assertEqual([m["text"] for m in out["messages"]], ["next", "reply 2", "last", "done"])

        bounded = read.read(tid, 1, 4)
        self.assertEqual([m["text"] for m in bounded["messages"]], ["hello", "[redacted]"])

        self.run_sync()
        self.assertNotIn("hello", next(self.folder.glob("*.txt")).read_text())

    def test_read_fallback_rollout_and_symlink_rejection(self):
        rollout = self.base / "sessions" / "rollout-test.jsonl"
        rollout.write_text("".join(json.dumps(ev) + "\n" for ev in [
            {"type": "response_item", "payload": {"type": "message", "role": "user",
             "content": [{"type": "input_text", "text": "# AGENTS.md\nignored"},
                         {"type": "input_text", "text": "hi codex"}]}},
            {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "shell"}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant",
             "content": [{"type": "output_text", "text": "api_key=12345"}]}},
        ]))
        tid = self.add(name="Legacy", projected=False, rollout_path=str(rollout))
        out = read.read(tid)
        self.assertEqual([m["text"] for m in out["messages"]], ["hi codex", "[redacted]"])

        rollout.unlink()
        rollout.symlink_to(self.folder / ".ignore")
        with self.assertRaises(ValueError):
            read.lookup(tid)
