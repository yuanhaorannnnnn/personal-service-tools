"""Non-activating X11 prompt suggestions backed by AT-SPI text events."""
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gdk, GLib, Gtk, Pango

from Xlib import X, XK, display, error
from Xlib.ext import xtest

PROMPTS = Path.home() / ".agents/prompts"
TRIGGER = re.compile(r"(?:^|\s)&([^\s&]{0,80})$")
WINDOW = re.compile(r"chatgpt.*codex|antigravity|dsh desktop|\bDSH\b|DeepSeek Harness", re.I)
CHROME_CLASSES = {"google-chrome", "google-chrome-stable", "chromium", "chromium-browser"}
DSH_ORIGINS = set(os.environ.get("AGENT_PROMPT_DSH_ORIGINS", "").split())
DSH_EDITOR_CLASS = "uV2eYG_input"  # DSH Web's bundled InputBar input class.
KEYS = ("Up", "Down", "Return", "KP_Enter", "ISO_Enter", "Escape")
PLAIN_CLIPBOARD_TARGETS = {
    "targets", "timestamp", "multiple", "save_targets",
    "utf8_string", "string", "text", "compound_text",
    "text/plain", "text/plain;charset=utf-8",
}
CSS = b"""
#menu { background-color: #fff; border: 1px solid #d7d9de; border-radius: 9px; padding: 4px; }
#prompt-list { background-color: transparent; }
#prompt-list row { background-color: #fff; color: #24262c; border-radius: 5px; }
#prompt-list row:selected { background-color: #e9edf5; color: #172440; }
#prompt-list label { color: inherit; font: 14px sans-serif; padding: 5px 8px; }
#prompt-list .preview { color: #565e69; font-size: 12px; }
"""


def preview(name):
    try:
        with (PROMPTS / f"{name}.md").open(encoding="utf-8") as source:
            excerpt = source.read(1200)
    except (OSError, UnicodeError):
        return ""
    if excerpt.startswith("---\n"):
        front, divider, body = excerpt[4:].partition("\n---\n")
        if divider:
            excerpt = body
    for line in excerpt.splitlines():
        line = line.strip().lstrip("> ").strip()
        if line and not line.startswith(("#", "```", "---")):
            return line.replace("`", "").replace("**", "")[:100]
    return ""


def is_dsh_web_editor(editor):
    if DSH_EDITOR_CLASS not in editor.get_attributes().get("class", "").split():
        return False
    document = None
    node = editor.get_parent()
    while node is not None:
        if node.get_role() == Atspi.Role.DOCUMENT_WEB:
            if document is not None:  # Never activate inside an embedded page.
                return False
            document = node
        node = node.get_parent()
    if document is None or not document.get_state_set().contains(Atspi.StateType.SHOWING):
        return False
    interface = document.get_document_iface()
    uri = Atspi.Document.get_document_attribute_value(interface, "URI") if interface else None
    try:
        address = urlsplit(uri or "")
    except ValueError:
        return False
    return (address.scheme in {"http", "https"} and address.hostname and not address.username
            and f"{address.scheme}://{address.netloc}" in DSH_ORIGINS)


class Picker:
    def __init__(self):
        self.x = display.Display()
        self.root = self.x.screen().root
        self.active = self.x.intern_atom("_NET_ACTIVE_WINDOW")
        self.pid = self.x.intern_atom("_NET_WM_PID")
        self.clipboard_atom = self.x.intern_atom("CLIPBOARD")
        self.clipboard_busy = False
        self.keys = {code: ("Return" if key.endswith("Enter") else key)
                     for key in KEYS if (code := self.x.keysym_to_keycode(XK.string_to_keysym(key)))}
        lock_codes = {self.x.keysym_to_keycode(XK.string_to_keysym(k))
                      for k in ("Num_Lock", "Scroll_Lock", "Caps_Lock")} - {0}
        self.masks = {0}
        for bit, codes in enumerate(self.x.get_modifier_mapping()):
            if lock_codes.intersection(codes):
                self.masks |= {mask | (1 << bit) for mask in self.masks}
        self.window = Gtk.Window(type=Gtk.WindowType.POPUP)
        self.window.set_accept_focus(False)
        self.window.set_focus_on_map(False)
        self.window.set_type_hint(Gdk.WindowTypeHint.TOOLTIP)
        self.anchor = None
        self.window.connect("size-allocate", self.position_menu)
        box = Gtk.Box()
        box.set_name("menu")
        self.window.add(box)
        self.list = Gtk.ListBox()
        self.list.set_name("prompt-list")
        self.list.set_size_request(385, -1)
        self.list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.list.connect("row-activated", lambda _, row: self.choose(row.get_index()))
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_max_content_height(270)
        self.scroll.set_propagate_natural_height(True)
        self.scroll.add(self.list)
        box.add(self.scroll)
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider, 600)
        self.source = self.target = self.token = self.dismissed = None
        self.names = []
        self.timer = 0
        self.listener = Atspi.EventListener.new(self.on_event)
        for name in ("object:state-changed:focused", "object:text-changed", "object:text-caret-moved"):
            self.listener.register(name)
        GLib.timeout_add(20, self.keyboard)

    def active_window(self):
        prop = self.root.get_full_property(self.active, X.AnyPropertyType)
        if prop is None or not prop.value[0]:
            return None
        win = self.x.create_resource_object("window", int(prop.value[0]))
        classes = win.get_wm_class() or ()
        if classes and classes[-1].casefold() in CHROME_CLASSES | {"chatgpt"}:
            return win
        return win if WINDOW.search(" ".join(classes)) else None

    def on_event(self, event):
        try:
            win = self.active_window()
            if self.target is not None and self.target != win:
                self.hide()
            pid = win.get_full_property(self.pid, X.AnyPropertyType) if win else None
            if not pid or int(pid.value[0]) != event.source.get_process_id():
                return
        except (GLib.Error, error.XError):
            return
        if event.type.startswith("object:state-changed:focused") and not event.detail1:
            self.hide()
            return
        self.source = event.source
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(40, self.refresh)

    def focused_editor(self):
        win = self.active_window()
        node = self.source
        if win is None or node is None:
            return None
        pid = win.get_full_property(self.pid, X.AnyPropertyType)
        if not pid or int(pid.value[0]) != node.get_process_id():
            return None

        editor = None
        for _ in range(14):
            if node is None:
                break
            states = node.get_state_set()
            if states.contains(Atspi.StateType.EDITABLE) and states.contains(Atspi.StateType.FOCUSED):
                editor = node
                break
            node = node.get_parent()
        if editor is None or editor.get_role() == Atspi.Role.PASSWORD_TEXT:
            return None
        classes = win.get_wm_class() or ()
        if classes and classes[-1].casefold() in CHROME_CLASSES and not is_dsh_web_editor(editor):
            return None
        if editor.get_application().get_name() == "Codex":
            classes = editor.get_attributes().get("class", "").split()
            if "ProseMirror" not in classes:
                return None
        return win, editor

    def read(self):
        focused = self.focused_editor()
        if focused is None:
            return None
        win, editor = focused
        nodes = [editor]
        if self.source != editor:
            nodes.insert(0, self.source)
        for index in range(min(editor.get_child_count(), 12)):
            child = editor.get_child_at_index(index)
            if child is not None:
                nodes.append(child)
        for node in nodes:
            text = node.get_text_iface()
            if text is None:
                continue
            end = Atspi.Text.get_caret_offset(text)
            length = Atspi.Text.get_character_count(text)
            if end <= 0 and length <= 81 and editor.get_name() == "Message input":
                line = Atspi.Text.get_text(text, 0, length)
                if line and line[0] == "&" and TRIGGER.fullmatch(line):
                    end = length
            if end <= 0:
                continue
            start = max(0, end - 82)
            match = TRIGGER.search(Atspi.Text.get_text(text, start, end))
            if match and (not start or match.start() > 0):
                return win, text, end, match.group(1), editor
        return None

    def refresh(self):
        self.timer = 0
        try:
            state = self.read()
            if state is None:
                self.dismissed = None
                self.hide()
                return False
            win, text, end, query, editor = state
            token = (win.id, end, query, editor)
            if token == self.dismissed:
                self.hide()
                return False
            if token == self.token and self.window.get_visible():
                return False
            self.token = token
            folded = query.casefold()
            writable = text == editor and editor.get_editable_text_iface() is not None
            self.names = sorted((p.stem for p in PROMPTS.glob("*.md")
                                 if p.is_file() and ((writable and folded in p.stem.casefold())
                                                     or p.stem.startswith(query))),
                                key=lambda n: (not n.casefold().startswith(folded), n))
            if not self.names:
                self.hide()
                return False
            rect = Atspi.Text.get_character_extents(text, max(0, end - 1), Atspi.CoordType.SCREEN)
            if rect.width <= 0 or rect.height <= 0 or min(rect.x, rect.y) < 0:
                self.hide()
                return False
            for row in self.list.get_children():
                self.list.remove(row)
            for name in self.names:
                row = Gtk.Box()
                title = Gtk.Label(label=name, xalign=0)
                title.set_size_request(136, -1)
                title.set_ellipsize(Pango.EllipsizeMode.END)
                description = Gtk.Label(label=preview(name), xalign=1)
                description.get_style_context().add_class("preview")
                description.set_ellipsize(Pango.EllipsizeMode.END)
                row.pack_start(title, False, False, 0)
                row.pack_start(description, True, True, 0)
                self.list.add(row)
            self.scroll.set_min_content_height(min(270, 38 * len(self.names)))
            self.list.show_all()
            self.list.select_row(self.list.get_row_at_index(0))
            if win != self.target and not self.grab_keys(win):
                self.hide()
                return False
            self.anchor = rect
            self.window.show_all()
            self.position_menu()
        except (GLib.Error, error.XError, AttributeError) as exc:
            print(f"Prompt position unavailable: {exc}", file=sys.stderr)
            self.hide()
        return False

    def position_menu(self, *_):
        if self.anchor is None or not self.window.get_visible():
            return
        rect = self.anchor
        area = Gdk.Display.get_default().get_monitor_at_point(rect.x, rect.y).get_workarea()
        width, height = self.window.get_size()
        below = rect.y + rect.height + 5
        y = below if below + height <= area.y + area.height else max(area.y, rect.y - height - 5)
        x = max(area.x, min(rect.x, area.x + area.width - width))
        self.window.move(x, y)

    def release_keys(self):
        if self.target is None:
            return
        for key in self.keys:
            for mask in self.masks:
                self.target.ungrab_key(key, mask, onerror=error.CatchError(error.BadWindow))
        self.target = None
        self.x.flush()

    def grab_keys(self, win):
        self.release_keys()
        if "Return" not in self.keys.values():
            return False
        self.target = win
        failed = error.CatchError(error.BadAccess, error.BadWindow)
        for key in self.keys:
            for mask in self.masks:
                win.grab_key(key, mask, False, X.GrabModeAsync, X.GrabModeSync, onerror=failed)
        self.x.sync()
        if failed.get_error() is not None:
            self.release_keys()
            return False
        return True

    def hide(self):
        self.window.hide()
        self.release_keys()

    def paste_suffix(self, suffix, state, focus):
        if self.clipboard_busy:
            return
        self.clipboard_busy = True
        restoring = False
        try:
            clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            original_owner = self.x.get_selection_owner(self.clipboard_atom)
            previous = None
            if original_owner != X.NONE:
                success, targets = clipboard.wait_for_targets()
                if not success or any(atom.name().lower() not in PLAIN_CLIPBOARD_TARGETS
                                      for atom in targets):
                    print("Prompt paste skipped to preserve non-text clipboard data", file=sys.stderr)
                    return
                previous = clipboard.wait_for_text()
                if previous is None:
                    return

            current = self.read()
            if (current is None or current[0].id != state[0].id or current[2:] != state[2:]
                    or self.x.get_input_focus().focus != focus
                    or self.x.get_selection_owner(self.clipboard_atom) != original_owner):
                return
            clipboard.set_text(suffix, -1)
            Gdk.Display.get_default().sync()
            owner = self.x.get_selection_owner(self.clipboard_atom)

            def restore():
                try:
                    if (owner != X.NONE and self.x.get_selection_owner(self.clipboard_atom) == owner
                            and clipboard.wait_for_text() == suffix
                            and self.x.get_selection_owner(self.clipboard_atom) == owner):
                        if previous is None:
                            clipboard.clear()
                        else:
                            clipboard.set_text(previous, -1)
                finally:
                    self.clipboard_busy = False
                return False

            GLib.timeout_add(700, restore)
            restoring = True
            if owner != X.NONE:
                for code, symbol in ((X.KeyPress, "Control_L"), (X.KeyPress, "v"),
                                     (X.KeyRelease, "v"), (X.KeyRelease, "Control_L")):
                    xtest.fake_input(self.x, code, self.x.keysym_to_keycode(XK.string_to_keysym(symbol)))
                self.x.flush()
        finally:
            if not restoring:
                self.clipboard_busy = False

    def choose(self, index, confirm_key=None):
        try:
            state = self.read()
            if state is None:
                return
            win, text, end, query, composer = state
            if (win.id, end, query, composer) == self.token:
                name = self.names[index]
            else:
                # Enter can beat the debounced menu refresh. Only finish an
                # unambiguous extension of the same trigger in the same field.
                old_win, old_end, old_query, old_composer = self.token
                if (confirm_key is None or (win.id, composer) != (old_win, old_composer)
                        or end - len(query) != old_end - len(old_query)
                        or not query.startswith(old_query)):
                    return
                matches = [name for name in self.names if name.startswith(query)]
                if len(matches) != 1:
                    return
                name = matches[0]
            if self.timer:
                GLib.source_remove(self.timer)
                self.timer = 0
            self.dismissed = (state[0].id, end - len(query) + len(name), name, composer)
            editor = composer.get_editable_text_iface() if text == composer else None
            start = end - len(query)
            if name.startswith(query):
                suffix = name[len(query):]
                if suffix and editor is not None:
                    Atspi.EditableText.insert_text(editor, end, suffix, len(suffix.encode("utf-8")))
                elif suffix:
                    focus = self.x.get_input_focus().focus
                    attempts = 0
                    def paste():
                        nonlocal attempts
                        held = False
                        if confirm_key is not None:
                            pressed = self.x.query_keymap()
                            held = pressed[confirm_key // 8] & (1 << (confirm_key % 8))
                        # A second completion can arrive before the first
                        # clipboard restore. paste_suffix rechecks focus and text.
                        if held or self.clipboard_busy:
                            attempts += 1
                            return attempts < 100
                        try:
                            self.paste_suffix(suffix, state, focus)
                        except (GLib.Error, error.XError):
                            pass
                        return False
                    GLib.timeout_add(35, paste)
            elif editor is not None and Atspi.EditableText.delete_text(editor, start, end):
                if not Atspi.EditableText.insert_text(editor, start, name, len(name.encode("utf-8"))) and query:
                    Atspi.EditableText.insert_text(editor, start, query, len(query.encode("utf-8")))
        except (GLib.Error, error.XError):
            pass
        finally:
            self.hide()

    def keyboard(self):
        while self.x.pending_events():
            event = self.x.next_event()
            if event.type != X.KeyPress:
                continue
            key = self.keys.get(event.detail)
            consume = self.target is not None and self.window.get_visible() and key is not None
            if consume:
                try:
                    classes = self.target.get_wm_class() or ("",)
                    if classes[-1].casefold() in CHROME_CLASSES:
                        if key == "Return":
                            focused = self.focused_editor()
                            consume = focused == (self.target, self.token[3])
                        else:
                            state = self.read()
                            consume = state is not None and (state[0].id, *state[2:]) == self.token
                except (GLib.Error, error.XError):
                    consume = False
                if not consume:
                    self.hide()
            self.x.allow_events(X.AsyncKeyboard if consume else X.ReplayKeyboard, event.time)
            self.x.flush()
            if not consume:
                continue
            index = self.list.get_selected_row().get_index()
            if key == "Return":
                self.choose(index, confirm_key=event.detail)
            elif key == "Escape":
                self.dismissed = self.token
                self.hide()
            else:
                index = (index + (1 if key == "Down" else -1)) % len(self.names)
                row = self.list.get_row_at_index(index)
                self.list.select_row(row)
                position = row.get_allocation()
                adjustment = self.scroll.get_vadjustment()
                adjustment.clamp_page(position.y, position.y + position.height)
        return True


if __name__ == "__main__":
    Gtk.init([])
    Atspi.init()
    picker = Picker()
    Gtk.main()
