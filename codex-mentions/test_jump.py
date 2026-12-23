import json
import sqlite3
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import jump


class ReferenceTests(TestCase):
    def test_exact_candidate(self):
        file = "同名测试" + jump.sync.SUFFIX
        full = str(jump.REFS / file)
        self.assertEqual(jump.candidate(file + " wiki/.codex-refs"), file)
        self.assertEqual(jump.candidate(file + " .codex-refs"), file)
        self.assertEqual(jump.candidate(file + ".codex-refs"), file)
        self.assertEqual(jump.candidate(file + " .codex-refs Files"), file)
        self.assertEqual(jump.candidate(file + " .codex-refs/" + file), file)
        self.assertEqual(jump.candidate(file + " \u202b.codex-refs\u202c"), file)
        self.assertEqual(jump.candidate(file, ".codex-refs"), file)
        self.assertEqual(jump.candidate(file, full, "inline-pill text-link"), file)
        self.assertEqual(jump.candidate("@" + file, full, "inline-pill text-link"), file)
        self.assertEqual(jump.candidate(file, "", "inline-pill text-link"), file)
        self.assertIsNone(jump.candidate(file, "/tmp/other/" + file, "inline-pill text-link"))
        for other in [file, file + " other/.codex-refs", file + " wiki/.codex-refs2", "test.txt wiki/.codex-refs"]:
            self.assertIsNone(jump.candidate(other))

    def test_only_managed_local_refs(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(jump, "REFS", Path(directory).resolve()):
            tid = str(uuid4())
            p = Path(directory).resolve() / ("Topic" + jump.sync.SUFFIX)
            p.write_bytes(jump.sync.render(tid, "Topic"))
            self.assertEqual(jump.reference(p.name), tid)
            self.assertEqual(jump.reference_path(str(p)), tid)
            self.assertIsNone(jump.reference("../" + p.name))
            self.assertIsNone(jump.reference_path("/tmp/" + p.name))
            p.write_bytes(p.read_bytes() + b"modified")
            self.assertIsNone(jump.reference(p.name))
            p.unlink()
            p.symlink_to("elsewhere")
            self.assertIsNone(jump.reference(p.name))

    def test_inactive_rejected(self):
        with patch.object(jump.read, "active", return_value={}):
            with self.assertRaises(ValueError):
                jump.navigate(str(uuid4()))

    def test_current_codex_route(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            db = sqlite3.connect(base / ".codex-global-state.sqlite")
            db.execute("CREATE TABLE settings(scope TEXT, key TEXT, value TEXT)")
            tid = str(uuid4())
            db.execute("INSERT INTO settings VALUES('atom', 'desktop-last-route-v1', ?)",
                       (json.dumps(f"/local/{tid}"),))
            db.commit()
            db.close()
            with patch.object(jump.read, "BASE", base):
                self.assertEqual(jump.current_codex_route(), f"/local/{tid}")


class DesktopTests(TestCase):
    def test_option_reference_from_children(self):
        file = "示例对话" + jump.sync.SUFFIX
        option = Mock()
        option.get_name.return_value = ""
        option.get_description.return_value = ""
        option.get_attributes.return_value = {}
        label = Mock()
        label.get_role.return_value = jump.ROLE.STATIC
        label.get_name.return_value = file
        desc = Mock()
        desc.get_role.return_value = jump.ROLE.STATIC
        desc.get_name.return_value = "\u200f.codex-refs"

        def fake_children(node):
            if node is option:
                return [label, desc]
            return []

        with patch.object(jump, "contains", return_value=True), \
             patch.object(jump, "children", side_effect=fake_children), \
             patch.object(jump, "reference", return_value="tid-1"):
            self.assertEqual(jump.option_reference(option, 10, 10), "tid-1")

    def test_draft_pill_in_combobox(self):
        file = "草稿对话" + jump.sync.SUFFIX
        full = str(jump.REFS / file)
        combo = Mock()
        combo.get_attributes.return_value = {"xml-roles": "combobox"}
        combo.get_name.return_value = "Message input"
        combo.get_description.return_value = ""
        pill = Mock()
        pill.get_attributes.return_value = {"class": "inline-pill rounded-md"}
        pill.get_name.return_value = file
        pill.get_description.return_value = full

        def fake_children(node):
            return [pill] if node is combo else []

        with patch.object(jump, "contains", return_value=True), \
             patch.object(jump, "children", side_effect=fake_children), \
             patch.object(jump, "reference", return_value="tid-2"):
            self.assertEqual(jump.draft_reference(combo, 50, 50), "tid-2")

    def test_navigate_skips_relaunch_when_already_on_route(self):
        tid = str(uuid4())
        win = Mock(id=0x1234)
        with patch.object(jump.read, "active", return_value={tid: ("T", "")}), \
             patch.object(jump.display, "Display", return_value=Mock()), \
             patch.object(jump, "windows", return_value=[(win, 999)]), \
             patch.object(jump, "current_codex_route", return_value=f"/local/{tid}"), \
             patch.object(jump, "active_window", side_effect=[0x9999, 0x9999, 0x1234]), \
             patch.object(jump, "_launch_codex_thread") as launch, \
             patch.object(jump.subprocess, "run") as run:
            jump.navigate(tid, source=0x9999)
            launch.assert_not_called()
            run.assert_called_once()
