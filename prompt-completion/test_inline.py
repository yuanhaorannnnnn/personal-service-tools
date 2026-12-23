import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import inline


class ClipboardTest(unittest.TestCase):
    def setUp(self):
        self.picker = inline.Picker.__new__(inline.Picker)
        self.picker.x = Mock()
        self.picker.clipboard_atom = 1
        self.picker.clipboard_busy = False
        self.picker.timer = 0
        self.state = (SimpleNamespace(id=1), None, 1, "", object())
        self.picker.read = Mock(return_value=self.state)
        self.picker.x.get_input_focus.return_value.focus = "composer"
        self.clipboard = Mock()
        self.owner = 10
        self.text = "original"
        self.picker.x.get_selection_owner.side_effect = lambda _: self.owner
        self.clipboard.wait_for_text.side_effect = lambda: self.text
        self.clipboard.set_text.side_effect = self.set_text
        self.clipboard.wait_for_targets.return_value = (True, [self.atom("UTF8_STRING")])
        self.timer = Mock()
        self.keys = Mock()
        self.enterContext(patch.object(inline.Gtk, "Clipboard", Mock(**{"get.return_value": self.clipboard})))
        self.enterContext(patch.object(inline.Gdk, "Display", Mock()))
        self.enterContext(patch.object(inline.GLib, "timeout_add", self.timer))
        self.enterContext(patch.object(inline.xtest, "fake_input", self.keys))

    @staticmethod
    def atom(name):
        return SimpleNamespace(name=lambda: name)

    def set_text(self, text, _length):
        self.text = text
        self.owner = 20

    def paste(self):
        self.picker.paste_suffix("交接", self.state, "composer")

    def restore(self):
        self.timer.call_args.args[1]()

    def test_image_file_and_rich_text_are_never_replaced(self):
        for name in ("image/png", "text/uri-list", "text/html"):
            with self.subTest(name=name):
                self.clipboard.wait_for_targets.return_value = (True, [self.atom(name), self.atom("UTF8_STRING")])
                self.paste()
                self.clipboard.set_text.assert_not_called()
                self.keys.assert_not_called()
                self.assertFalse(self.picker.clipboard_busy)

    def test_plain_text_is_restored(self):
        self.paste()
        self.assertEqual(self.text, "交接")
        self.assertEqual(self.keys.call_count, 4)
        self.restore()
        self.assertEqual(self.text, "original")
        self.assertFalse(self.picker.clipboard_busy)

    def test_empty_clipboard_is_cleared_after_paste(self):
        self.owner = inline.X.NONE
        self.paste()
        self.restore()
        self.clipboard.clear.assert_called_once()

    def test_new_clipboard_owner_is_left_alone(self):
        self.paste()
        self.owner, self.text = 30, "copied later"
        self.restore()
        self.clipboard.set_text.assert_called_once_with("交接", -1)
        self.assertEqual(self.text, "copied later")

    def test_changed_editor_does_not_paste(self):
        self.picker.read.return_value = None
        self.paste()
        self.clipboard.set_text.assert_not_called()
        self.keys.assert_not_called()

    def test_new_text_from_same_owner_is_left_alone(self):
        self.paste()
        self.text = "copied later"
        self.restore()
        self.assertEqual(self.text, "copied later")
        self.assertFalse(self.picker.clipboard_busy)

    def test_second_completion_waits_for_restore_and_rechecks_focus(self):
        self.picker.names = ["交接"]
        self.picker.token = (1, *self.state[2:])
        self.picker.hide = Mock()
        self.picker.x.query_keymap.return_value = bytes(32)
        for switch in (False, True):
            with self.subTest(switch=switch):
                self.keys.reset_mock()
                self.picker.clipboard_busy = True
                self.picker.choose(0, confirm_key=36)
                retry = self.timer.call_args.args[1]
                self.assertTrue(retry())
                self.keys.assert_not_called()
                self.picker.clipboard_busy = False
                if switch:
                    self.picker.x.get_input_focus.return_value.focus = "other"
                self.assertFalse(retry())
                if switch:
                    self.keys.assert_not_called()
                else:
                    self.assertEqual(self.keys.call_count, 4)
                    self.restore()
                self.assertEqual(self.text, "original")


class KeyboardTest(unittest.TestCase):
    def test_enter_before_refresh_only_completes_one_same_trigger_match(self):
        picker = inline.Picker.__new__(inline.Picker)
        win = SimpleNamespace(id=1)
        composer = object()
        picker.token = (1, 1, "", composer)
        picker.names = ["alpha", "alpine", "beta"]
        picker.timer = 55
        picker.hide = Mock()
        picker.x = Mock()
        picker.x.query_keymap.return_value = bytes(32)
        picker.clipboard_busy = False
        picker.paste_suffix = Mock()
        with (patch.object(inline.GLib, "timeout_add") as timer,
              patch.object(inline.GLib, "source_remove") as cancel):
            for end, query, field, key in [(2, "a", composer, 36), (2, "x", composer, 36),
                                           (9, "b", composer, 36), (2, "b", object(), 36),
                                           (2, "b", composer, None)]:
                picker.read = Mock(return_value=(win, None, end, query, field))
                picker.choose(0, confirm_key=key)
                timer.assert_not_called()
            state = (win, None, 2, "b", composer)
            picker.read = Mock(return_value=state)
            picker.choose(0, confirm_key=36)
            cancel.assert_called_once_with(55)
            self.assertEqual(picker.timer, 0)
            self.assertFalse(timer.call_args.args[1]())
            picker.paste_suffix.assert_called_once_with("eta", state, picker.x.get_input_focus().focus)
            picker.read.return_value = (win, None, 5, "beta", composer)
            picker.hide.reset_mock()
            picker.refresh()
            picker.hide.assert_called_once()

    def test_async_grab_conflict_releases_every_grab(self):
        picker = inline.Picker.__new__(inline.Picker)
        picker.target = None
        picker.x = Mock()
        picker.keys, picker.masks = {36: "Return", 111: "Up"}, {0, 2}
        win = Mock()

        def resolve_x_requests():
            win.grab_key.call_args.kwargs["onerror"].error = object()

        picker.x.sync.side_effect = resolve_x_requests
        self.assertFalse(picker.grab_keys(win))
        self.assertIsNone(picker.target)
        self.assertEqual(win.ungrab_key.call_count, 4)

    def test_enter_is_consumed_when_dsh_query_changes_before_the_menu_refreshes(self):
        composer = object()
        self.check_browser_enter(composer, edited=composer, consumed=True)

    def test_enter_is_replayed_after_leaving_the_dsh_editor(self):
        self.check_browser_enter(object(), edited=None, consumed=False)

    def test_enter_is_replayed_after_switching_to_another_dsh_composer(self):
        self.check_browser_enter(object(), edited=object(), consumed=False)

    def test_enter_is_consumed_until_the_menu_closes_even_if_the_query_is_gone(self):
        composer = object()
        self.check_browser_enter(composer, edited=composer, consumed=True, has_query=False)

    def check_browser_enter(self, composer, *, edited, consumed, has_query=True):
        picker = inline.Picker.__new__(inline.Picker)
        picker.x = Mock()
        picker.x.pending_events.side_effect = [1, 0]
        picker.x.next_event.return_value = SimpleNamespace(type=inline.X.KeyPress, detail=36, time=42)
        picker.keys = {36: "Return"}
        picker.target = Mock(id=1, **{"get_wm_class.return_value": ("google-chrome",)})
        picker.window = Mock(**{"get_visible.return_value": True})
        picker.list = Mock(**{"get_selected_row.return_value.get_index.return_value": 0})
        picker.token = (1, 1, "", composer)
        picker.names = ["交接", "交付"]
        picker.focused_editor = Mock(return_value=(picker.target, edited) if edited is not None else None)
        picker.read = Mock(return_value=(picker.target, None, 2, "交", edited) if edited is not None and has_query else None)
        picker.hide = Mock()
        picker.choose = Mock(wraps=picker.choose)

        picker.keyboard()

        if consumed:
            picker.x.allow_events.assert_called_once_with(inline.X.AsyncKeyboard, 42)
            picker.choose.assert_called_once_with(0, confirm_key=36)
        else:
            picker.x.allow_events.assert_called_once_with(inline.X.ReplayKeyboard, 42)
            picker.choose.assert_not_called()
        picker.hide.assert_called_once()


class BrowserScopeTest(unittest.TestCase):
    def test_other_fields_hidden_tabs_and_embedded_pages_are_excluded(self):
        document = Mock()
        document.get_role.return_value = inline.Atspi.Role.DOCUMENT_WEB
        document.get_parent.return_value = None
        editor = Mock()
        editor.get_parent.return_value = document
        with (patch.object(inline, "DSH_ORIGINS", {"https://dsh.example.org"}),
              patch.object(inline.Atspi.Document, "get_document_attribute_value",
                           return_value="https://dsh.example.org/chat")):
            editor.get_attributes.return_value = {"class": "search"}
            self.assertFalse(inline.is_dsh_web_editor(editor))
            editor.get_attributes.return_value = {"class": inline.DSH_EDITOR_CLASS}
            document.get_state_set.return_value.contains.return_value = False
            self.assertFalse(inline.is_dsh_web_editor(editor))
            document.get_state_set.return_value.contains.return_value = True
            outer = Mock()
            outer.get_role.return_value = inline.Atspi.Role.DOCUMENT_WEB
            outer.get_parent.return_value = None
            document.get_parent.return_value = outer
            self.assertFalse(inline.is_dsh_web_editor(editor))

    def test_only_configured_dsh_origin_is_allowed(self):
        document = Mock()
        document.get_parent.return_value = None
        document.get_role.return_value = inline.Atspi.Role.DOCUMENT_WEB
        editor = Mock()
        editor.get_parent.return_value = document
        editor.get_attributes.return_value = {"class": inline.DSH_EDITOR_CLASS}
        with (patch.object(inline, "DSH_ORIGINS", {"https://dsh.example.org"}),
              patch.object(inline.Atspi.Document, "get_document_attribute_value") as uri):
            uri.return_value = "https://dsh.example.org/chat"
            self.assertTrue(inline.is_dsh_web_editor(editor))
            uri.return_value = "https://not-dsh.example.org/chat"
            self.assertFalse(inline.is_dsh_web_editor(editor))
            uri.return_value = "https://dsh.example.org@not-dsh.example.org/chat"
            self.assertFalse(inline.is_dsh_web_editor(editor))


if __name__ == "__main__":
    unittest.main()
