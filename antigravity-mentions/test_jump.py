import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

import jump


class ReferenceTests(TestCase):
    def test_exact_candidate(self):
        file = "同名测试" + jump.sync.SUFFIX
        self.assertEqual(jump.candidate(file + " wiki/.anti-refs", ""), file)
        self.assertEqual(jump.candidate(file + " .anti-refs", ""), file)
        self.assertEqual(jump.candidate(file, "InlineMentionFocusRing-test"), file)
        for other in [file, file+" other/.anti-refs", file+" wiki/.anti-refs2", "test.txt wiki/.anti-refs"]:
            self.assertIsNone(jump.candidate(other, ""))

    def test_only_managed_local_refs(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(jump, "REFS", Path(directory)):
            cid = str(uuid4())
            p = Path(directory) / ("Topic" + jump.sync.SUFFIX)
            p.write_bytes(jump.sync.render(cid, "Topic"))
            self.assertEqual(jump.reference(p.name), cid)
            self.assertIsNone(jump.reference("../" + p.name))
            p.write_bytes(p.read_bytes() + b"modified")
            self.assertIsNone(jump.reference(p.name))
            p.unlink()
            p.symlink_to("elsewhere")
            self.assertIsNone(jump.reference(p.name))

    def test_exact_local_id(self):
        current = urlsplit("http://127.0.0.1:3000/")
        cid = str(uuid4())
        for u, valid in [(f"http://127.0.0.1:3000/c/{cid}?project=a", True),
                         (f"http://127.0.0.1:3000/c/{cid}1", False),
                         (f"http://127.0.0.1:3001/c/{cid}", False),
                         (f"https://example.org/c/{cid}", False)]:
            with patch.object(jump, "uri", return_value=urlsplit(u)):
                self.assertEqual(jump.target_link(None, current, cid), valid)

    def test_inactive_rejected(self):
        with patch.object(jump.read, "active", return_value={}):
            with self.assertRaises(ValueError):
                jump.project_id(str(uuid4()))


class DesktopTests(TestCase):
    def test_show_more_after_row_menu(self):
        from unittest.mock import Mock
        def button(name, expandable=False):
            n = Mock()
            n.get_name.return_value = name
            n.get_role.return_value = jump.ROLE.PUSH_BUTTON
            n.get_state_set.return_value.contains.return_value = expandable
            n.get_parent.return_value.get_role.return_value = jump.ROLE.SECTION
            return n

        origin = urlsplit("http://127.0.0.1:9000/")
        project = Mock()
        project.get_role.return_value = jump.ROLE.LINK
        extra = button("Show 5 More")
        menu = button("More options", True)
        link = urlsplit(origin.geturl()+"?project=carla")
        with patch.object(jump, "uri", return_value=link), patch.object(
            jump, "matches", side_effect=[[project, menu, extra], []]
        ):
            self.assertEqual(jump.find_action(None, origin, "cid", "carla"), ("more", extra))

    def test_draft_icon_and_text(self):
        from unittest.mock import Mock
        entry = Mock()
        entry.get_attributes.return_value = {"class": "ProseMirror ProseMirror-focused"}
        icon = Mock()
        icon.get_role.return_value = jump.ROLE.SECTION
        icon.get_attributes.return_value = {"class": "IconContainer-K62H88"}
        name = Mock()
        name.get_role.return_value = jump.ROLE.STATIC
        name.get_name.return_value = "Title" + jump.sync.SUFFIX
        for elements, expected in [([name], None), ([icon, name], "ref")]:
            with patch.object(jump, "children", side_effect=[[Mock()], elements]), patch.object(
                jump, "contains", return_value=True
            ), patch.object(jump, "reference", return_value="ref"):
                self.assertEqual(jump.draft_reference(entry, 100, 200), expected)
