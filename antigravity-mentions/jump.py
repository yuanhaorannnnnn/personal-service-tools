"""Ctrl+left click on a Codex Antigravity reference opens the existing local Desktop chat."""
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import threading
from urllib.parse import parse_qs, urlsplit

import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi as A, GLib
from Xlib import X, display, error

import read
import sync

REFS = sync.ROOT / ".anti-refs"
CODEX = "/usr/lib/chatgpt/ChatGPT"
ANTI = str(Path.home() / "Downloads/Antigravity/Antigravity-x64/antigravity")
ROLE = A.Role


def children(a):
    for index in range(a.get_child_count()):
        child = a.get_child_at_index(index)
        if child:
            yield child


def matches(a, *roles):
    m = A.CollectionMatchType
    rule = A.MatchRule.new(A.StateSet.new([]), m.ALL, {}, m.ALL, list(roles), m.ANY, [], m.ALL, False)
    return A.Collection.get_matches(a, rule, A.CollectionSortOrder.CANONICAL, 0, True)


def application(pid, name):
    return next((a for a in children(A.get_desktop(0))
                 if a.get_name().lower() == name and a.get_process_id() == pid), None)


def contains(node, x, y):
    r = node.get_extents(A.CoordType.SCREEN)
    return r.x <= x < r.x + r.width and r.y <= y < r.y + r.height


def candidate(name, css):
    for parent in ("wiki/.anti-refs", ".anti-refs", str(REFS)):
        if name.endswith(sync.SUFFIX + " " + parent):
            return name[:-len(parent)-1]
    if name.endswith(sync.SUFFIX) and "InlineMentionFocusRing" in css:
        return name
    return None


def reference(name):
    if not name or "/" in name or not name.endswith(sync.SUFFIX) or REFS.resolve() != REFS:
        return None
    path = REFS / name
    data = sync.managed(path)
    if data:
        return data.decode().splitlines()[1].removeprefix("ID　")
    return None


def draft_reference(entry, x, y):
    if "ProseMirror" not in entry.get_attributes().get("class", "") or not contains(entry, x, y):
        return None
    # Chromium exposes the icon and name as siblings within the editor.
    for paragraph in children(entry):
        if not contains(paragraph, x, y):
            continue
        icon = None
        for node in children(paragraph):
            if icon and node.get_role() == ROLE.STATIC and node.get_name().endswith(sync.SUFFIX):
                if contains(node, x, y) or contains(icon, x, y):
                    return reference(node.get_name())
            icon = node if (node.get_role() == ROLE.SECTION
                            and "IconContainer-" in node.get_attributes().get("class", "")) else None
    return None


def hit(pid, x, y):
    app = application(pid, "codex")
    if not app:
        return None
    for frame in children(app):
        if not contains(frame, x, y):
            continue
        for node in matches(frame, ROLE.PUSH_BUTTON, ROLE.ENTRY):
            if node.get_role() == ROLE.ENTRY:
                if cid := draft_reference(node, x, y):
                    return cid
                continue
            name = node.get_name()
            if sync.SUFFIX not in name or not contains(node, x, y):
                continue
            target = candidate(name, node.get_attributes().get("class", ""))
            if target:
                return reference(target)
    return None


def uri(node):
    return urlsplit(node.get_hyperlink().get_uri(0) or "")


def local(url):
    return url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost", "::1")


def target_link(node, origin, cid):
    link = uri(node)
    return local(link) and link.netloc == origin.netloc and link.path == "/c/" + cid


def project_id(cid):
    if cid not in read.active():
        raise ValueError("这条对话已归档或不在活动列表中")
    db = sqlite3.connect((read.BASE / "conversation_summaries.db").as_uri() + "?mode=ro", uri=True)
    try:
        return db.execute("select project_id from conversation_summaries where conversation_id=?",
                          (cid,)).fetchone()[0]
    finally:
        db.close()


def windows(d, exe):
    root = d.screen().root
    prop = root.get_full_property(d.intern_atom("_NET_CLIENT_LIST_STACKING"), X.AnyPropertyType)
    if not prop:
        return
    for wid in reversed(prop.value):
        w = d.create_resource_object("window", wid)
        try:
            cls = w.get_wm_class()
            if not cls or cls[-1].lower() != ("chatgpt" if exe == CODEX else "antigravity"):
                continue
            pid = w.get_full_property(d.intern_atom("_NET_WM_PID"), X.AnyPropertyType).value[0]
            if os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)") == exe:
                yield w, pid
        except (OSError, AttributeError, error.BadWindow):
            continue


def active_window(d):
    prop = d.screen().root.get_full_property(d.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
    return prop.value[0] if prop else None


def expanded(button):
    states = button.get_state_set()
    return states.contains(A.StateType.EXPANDABLE) and states.contains(A.StateType.EXPANDED)


def click(node):
    if not node.do_action(0):
        raise ValueError("Anti 没有执行导航操作")
    time.sleep(.15)


def find_action(sidebar, origin, cid, project):
    buttons = matches(sidebar, ROLE.LINK, ROLE.PUSH_BUTTON)
    for item in buttons:
        if item.get_role() == ROLE.LINK and target_link(item, origin, cid):
            return "open", item
    # Project rows have a sibling New Conversation link with an exact project UUID.
    # Use that URL only for identification. Never press the New Conversation button.
    standalone = project in ("", "outside-of-project")
    group = "Conversations" if standalone else "Projects"
    selected = False
    for item in buttons:
        if item.get_role() == ROLE.LINK:
            link = uri(item)
            if link.path != "/" or link.netloc != origin.netloc:
                continue
            ids = parse_qs(link.query).get("project")
            if not ids:
                continue
            selected = ids == [project]
            if selected:
                header = item.get_parent().get_parent()
                for toggle in matches(header, ROLE.PUSH_BUTTON):
                    if (toggle.get_parent().get_role() == ROLE.HEADING
                            and toggle.get_state_set().contains(A.StateType.EXPANDABLE)
                            and not expanded(toggle)):
                        return "expand", toggle
        else:
            name = item.get_name()
            if (item.get_state_set().contains(A.StateType.EXPANDABLE)
                    and item.get_parent().get_role() == ROLE.HEADING):
                selected = standalone and name == group
                if name == group and not expanded(item) and "min-w-0" in item.get_attributes().get("class", ""):
                    return "expand", item
            if selected and re.fullmatch(r"Show [0-9]+ More", name):
                return "more", item
    return None, None


def navigate(cid, source=None):
    project = project_id(cid)
    d = display.Display()
    launched = not any(windows(d, ANTI))
    if launched:
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        subprocess.Popen(["gtk-launch", "antigravity"], stdout=subprocess.DEVNULL, env=env)
    deadline = time.monotonic() + (15 if launched else 5)
    last_action = None
    while time.monotonic() < deadline:
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        targets = list(windows(d, ANTI))
        if targets:
            win, pid = targets[0]
            if source and active_window(d) not in (source, win.id):
                raise ValueError("焦点已切换，已取消跳转")
            app = application(pid, "antigravity")
            docs = [doc for doc in matches(app, ROLE.DOCUMENT_WEB) if local(uri(doc))] if app else []
            if len(docs) > 1:
                raise ValueError("发现多个 Anti 窗口，无法确定跳转目标")
            if docs:
                doc = docs[0]
                origin = uri(doc)
                if origin.path == "/c/" + cid:
                    if active_window(d) != win.id:
                        subprocess.run(["wmctrl", "-ia", hex(win.id)], check=True, timeout=2)
                        time.sleep(.14)
                    if active_window(d) == win.id:
                        return
                elif last_action != "open":
                    side = next((s for s in matches(doc, ROLE.LANDMARK) if s.get_name() == "Sidebar"), None)
                    if side:
                        action, node = find_action(side, origin, cid, project)
                    else:
                        node = next((b for b in matches(doc, ROLE.PUSH_BUTTON)
                                     if b.get_name() == "Toggle Sidebar"), None)
                        action = "sidebar"
                    if node and (action, node) != last_action:
                        if action == "open":
                            project_id(cid)
                        last_action = "open" if action == "open" else (action, node)
                        click(node)
                        continue
        time.sleep(.09)
    raise ValueError("未能确认原对话，请检查 Anti 窗口和侧栏")


class Listener:
    # Passive grabs exist only on Codex windows. Replay every non-reference click.
    masks = [X.ControlMask | m for m in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask)]

    def __init__(self):
        self.d = display.Display()
        self.bound = {}
        self.worker = None
        self.pressed = None
        self.d.set_error_handler(lambda exc, req: print(type(exc).__name__, flush=True))
        self.clients = self.d.intern_atom("_NET_CLIENT_LIST_STACKING")
        self.d.screen().root.change_attributes(event_mask=X.PropertyChangeMask)
        self.refresh()

    def refresh(self):
        current = {w.id: (w, pid) for w, pid in windows(self.d, CODEX)}
        for wid in self.bound.keys() - current.keys():
            w, _ = self.bound.pop(wid)
            for mask in self.masks:
                w.ungrab_button(1, mask, onerror=error.CatchError())
        for wid in current.keys() - self.bound.keys():
            w, pid = current[wid]
            errors = [error.CatchError() for _ in self.masks]
            for mask, handler in zip(self.masks, errors):
                w.grab_button(1, mask, False, X.ButtonPressMask | X.ButtonReleaseMask,
                              X.GrabModeSync, X.GrabModeAsync, X.NONE, X.NONE, onerror=handler)
            self.d.sync()
            if any(handler.get_error() for handler in errors):
                for mask in self.masks:
                    w.ungrab_button(1, mask, onerror=error.CatchError())
                print("Codex Ctrl+click unavailable", flush=True)
            else:
                self.bound[wid] = w, pid
                print("Listening on Codex", flush=True)
        self.d.flush()
        if self.d.pending_events():
            GLib.idle_add(self.drain)
        return True

    def drain(self):
        self.pump()
        return False

    def press(self, ev):
        self.pressed = None
        replied = threading.Event()
        lock = threading.Lock()

        def reply(cid=None):
            with lock:
                if replied.is_set():
                    return
                replied.set()
                if cid:
                    self.pressed = ev, cid
                self.d.allow_events(X.AsyncPointer if cid else X.ReplayPointer, ev.time)
                self.d.flush()

        # Release the pointer even if an accessibility provider stalls.
        guard = threading.Timer(.25, reply)
        guard.start()
        try:
            wid = ev.window.id
            if wid in self.bound and active_window(self.d) == wid:
                pid = self.bound[wid][1]
                cid = hit(pid, ev.root_x, ev.root_y)
                if cid and active_window(self.d) == wid:
                    reply(cid)
        finally:
            reply()
            guard.cancel()

    def release(self, ev):
        if not self.pressed:
            return
        start, cid = self.pressed
        self.pressed = None
        if (abs(start.root_x-ev.root_x) > 7 or abs(start.root_y-ev.root_y) > 7
                or ev.time-start.time > 1500 or start.window.id != active_window(self.d)):
            return
        if self.worker is None or self.worker.poll() is not None:
            self.worker = subprocess.Popen([sys.executable, "-B", __file__, cid, str(start.window.id)])

    def pump(self, *_):
        while self.d.pending_events():
            ev = self.d.next_event()
            try:
                if ev.type == X.PropertyNotify and ev.atom == self.clients:
                    self.refresh()
                elif ev.type == X.ButtonPress and ev.detail == 1:
                    self.press(ev)
                elif ev.type == X.ButtonRelease and ev.detail == 1:
                    self.release(ev)
            except Exception as exc:
                print("Click handling failed:", type(exc).__name__, flush=True)
        return True

    def run(self):
        GLib.io_add_watch(self.d.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN, self.pump)
        GLib.timeout_add_seconds(10, self.refresh)
        self.pump()
        GLib.MainLoop().run()


if __name__ == "__main__":
    A.set_timeout(150, 400)
    if len(sys.argv) == 1:
        Listener().run()
    else:
        try:
            navigate(sys.argv[1], int(sys.argv[2]))
            print("Verified Antigravity conversation", flush=True)
        except Exception as exc:
            msg = str(exc) if isinstance(exc, ValueError) else "无法打开 Anti 原对话"
            print("Navigation failed:", msg, flush=True)
            subprocess.run(["notify-send", "-t", "3500", "Antigravity", msg], check=False)
            sys.exit(1)
