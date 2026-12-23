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
        self.folder = self.base / ".anti-refs"
        self.folder.mkdir(mode=0o700)
        (self.folder / ".gitignore").write_text("*\n")
        (self.folder / ".ignore").write_text("!*.txt\n")
        self.db = sqlite3.connect(self.base / "conversation_summaries.db")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE conversation_summaries(conversation_id, title, step_count, nesting_depth);
            CREATE TABLE conversations_fts(conversation_id, archived);
        """)

    def add(self, title="Topic", depth=0, flags=(0,)):
        cid = str(uuid4())
        self.db.execute("insert into conversation_summaries values(?,?,3,?)", (cid, title, depth))
        self.db.executemany("insert into conversations_fts values(?,?)", [(cid, f) for f in flags])
        self.db.commit()
        return cid

    def run_sync(self):
        return sync.sync(self.folder)

    def test_active_and_archive(self):
        cid = self.add()
        self.add("mixed", flags=(0, 1))
        self.add("child", depth=1)
        self.add("missing", flags=())
        self.assertEqual(self.run_sync(), (1, 1, 0))
        self.assertEqual(self.run_sync(), (1, 0, 0))
        self.db.execute("update conversation_summaries set title='New' where conversation_id=?", (cid,))
        self.db.commit()
        self.assertEqual(self.run_sync(), (1, 1, 1))
        self.assertTrue((self.folder / ("New" + sync.SUFFIX)).is_file())
        self.db.execute("update conversations_fts set archived=1")
        self.db.commit()
        self.assertEqual(self.run_sync(), (0, 0, 1))
        with self.assertRaisesRegex(ValueError, "active"):
            read.lookup(cid)

    def test_same_title_and_unsafe_characters(self):
        for _ in range(2):
            self.add("../a\n" + "字" * 100)
        self.assertEqual(self.run_sync(), (2, 2, 0))
        self.assertEqual(self.run_sync(), (2, 0, 0))
        for path in self.folder.glob("*.txt"):
            self.assertNotIn("\n", path.name)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_private_edits_and_links(self):
        self.add()
        self.run_sync()
        old = self.folder / ("Topic" + sync.SUFFIX)
        old.write_text("edited")
        self.add("Link")
        link = self.folder / ("Link" + sync.SUFFIX)
        link.symlink_to(old)
        self.assertEqual(self.run_sync(), (2, 2, 0))
        self.assertEqual(old.read_text(), "edited")
        self.assertTrue(link.is_symlink())
        (self.folder / ".gitignore").write_text("")
        with self.assertRaises(ValueError):
            self.run_sync()

    def test_read(self):
        cid = self.add()
        log = self.base / "brain" / cid / ".system_generated/logs/transcript.jsonl"
        log.parent.mkdir(parents=True)
        log.write_text("".join(json.dumps(dict(step_index=i, type=t, status="DONE", content=text))+"\n"
                               for i, (t,text) in enumerate([
                                   ("USER_INPUT", "<USER_REQUEST>hello</USER_REQUEST>hidden"),
                                   ("TOOL", "private"), ("PLANNER_RESPONSE", "token: private")])))
        self.assertEqual([m["text"] for m in read.read(cid)["messages"]], ["hello", "[redacted]"])
        self.assertEqual(len(read.read(cid, 0, 0)["messages"]), 1)
        self.run_sync()
        self.assertNotIn("hello", next(self.folder.glob("*.txt")).read_text())
        log.unlink()
        log.symlink_to(self.folder / ".ignore")
        with self.assertRaises(ValueError):
            read.lookup(cid)
