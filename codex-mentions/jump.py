"""Ctrl+left click on an Antigravity Codex reference opens the existing local Codex Desktop chat."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata

import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi as A, GLib
from Xlib import X, display, error

import read
import sync

REFS = sync.ROOT / ".codex-refs"
ANTI = str(Path.home() / "Downloads/Antigravity/Antigravity-x64/antigravity")
CODEX = "/usr/lib/chatgpt/ChatGPT"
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


def _strip_bidi(text):
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def _ref_parents():
    parents = {"wiki/.codex-refs", ".codex-refs", str(REFS)}
    alias = Path.home() / ".agents/wiki/.codex-refs"
    parents.add(str(alias))
    return parents


def reference(name):
    if not name or "/" in name or not name.endswith(sync.SUFFIX) or REFS.resolve() != REFS:
        return None
    path = REFS / name
    data = sync.managed(path)
    if data:
        return data.decode().splitlines()[1].removeprefix("ID　")
    return None


def reference_path(raw_path):
    if not raw_path:
        return None
    cleaned = _strip_bidi(raw_path).strip()
    if not cleaned:
        return None
    p = Path(cleaned)
    if str(p.parent) not in _ref_parents():
        return None
    return reference(p.name)


def _matches_ref_parent(rest):
    rest = rest.strip()
    if not rest:
        return False
    for parent in _ref_parents():
        if rest == parent:
            return True
        if rest.startswith(parent) and rest[len(parent)] in (" ", "/"):
            return True
    return False


def candidate(name, desc="", css=""):
    clean_name = _strip_bidi(name or "").strip()
    clean_desc = _strip_bidi(desc or "").strip()
    if "inline-pill" in css or "context-scope-mention" in css:
        if clean_desc:
            p = Path(clean_desc)
            if str(p.parent) in _ref_parents() and p.name.endswith(sync.SUFFIX):
                if not clean_name or clean_name in (p.name, "@" + p.name):
                    return p.name
            return None
        bare = clean_name.removeprefix("@")
        if bare.endswith(sync.SUFFIX):
            return bare
        return None
    if sync.SUFFIX in clean_name:
        head, sep, tail = clean_name.partition(sync.SUFFIX)
        file_name = (head + sep).strip()
        if not tail.strip() and _matches_ref_parent(clean_desc):
            return file_name
        if _matches_ref_parent(tail):
            return file_name
    return None


def _collect_text(node, parts, limit=64):
    if len(parts) >= limit:
        return
    name = _strip_bidi(node.get_name() or "").strip()
    if name and node.get_role() in (ROLE.STATIC, ROLE.LABEL, ROLE.TEXT):
        parts.append(name)
    for child in children(node):
        _collect_text(child, parts, limit)
        if len(parts) >= limit:
            break


def option_reference(node, x, y):
    if not contains(node, x, y):
        return None
    name = node.get_name() or ""
    desc = node.get_description() or ""
    css = (node.get_attributes() or {}).get("class", "")
    if target := candidate(name, desc, css):
        return reference(target)
    parts = []
    _collect_text(node, parts)
    if parts:
        for joined in ("".join(parts), " ".join(parts)):
            if target := candidate(joined, desc, css):
                return reference(target)
    return None


def draft_reference(entry, x, y, depth=0):
    if depth > 8 or not contains(entry, x, y):
        return None
    attrs = entry.get_attributes() or {}
    css = attrs.get("class", "")
    if "inline-pill" in css or "context-scope-mention" in css:
        target = candidate(entry.get_name() or "", entry.get_description() or "", css)
        if target:
            return reference(target)
    for child in children(entry):
        if cid := draft_reference(child, x, y, depth + 1):
            return cid
    return None


def hit(pid, x, y):
    app = application(pid, "antigravity")
    if not app:
        return None
    for frame in children(app):
        if not contains(frame, x, y):
            continue
        for node in matches(frame, ROLE.PUSH_BUTTON, ROLE.LIST_ITEM, ROLE.MENU_ITEM, ROLE.COMBO_BOX):
            if not contains(node, x, y):
                continue
            role = node.get_role()
            if role == ROLE.COMBO_BOX:
                if tid := draft_reference(node, x, y):
                    return tid
                continue
            if role in (ROLE.LIST_ITEM, ROLE.MENU_ITEM):
                if tid := option_reference(node, x, y):
                    return tid
                continue
            attrs = node.get_attributes() or {}
            css = attrs.get("class", "")
            name = node.get_name() or ""
            desc = node.get_description() or ""
            if sync.SUFFIX not in name and sync.SUFFIX not in desc:
                continue
            target = candidate(name, desc, css)
            if target:
                return reference(target)
    return None


def windows(d, exe):
    root = d.screen().root
    prop = root.get_full_property(d.intern_atom("_NET_CLIENT_LIST_STACKING"), X.AnyPropertyType)
    if not prop:
        return
    expected = "chatgpt" if exe == CODEX else "antigravity"
    for wid in reversed(prop.value):
        w = d.create_resource_object("window", wid)
        try:
            cls = w.get_wm_class()
            if not cls or cls[-1].lower() != expected:
                continue
            pid = w.get_full_property(d.intern_atom("_NET_WM_PID"), X.AnyPropertyType).value[0]
            if os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)") == exe:
                yield w, pid
        except (OSError, AttributeError, error.BadWindow):
            continue


def active_window(d):
    prop = d.screen().root.get_full_property(d.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
    return prop.value[0] if prop else None


def current_codex_route():
    state = read.BASE / ".codex-global-state.sqlite"
    if not state.is_file() or state.is_symlink():
        return None
    db = sqlite3.connect(state.as_uri() + "?mode=ro", uri=True, timeout=1)
    try:
        rows = db.execute(
            "SELECT value FROM settings WHERE key='desktop-last-route-v1'"
        ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        db.close()
    for (raw,) in rows:
        try:
            val = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(val, str):
            return val
    return None


def _launch_codex_thread(tid):
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    subprocess.Popen(
        ["gtk-launch", "chatgpt", f"codex://threads/{tid}"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )


def navigate(tid, source=None):
    active_threads = read.active()
    if tid not in active_threads:
        raise ValueError("这条对话已归档或不在活动列表中")
    d = display.Display()
    expected_route = f"/local/{tid}"
    existing = list(windows(d, CODEX))
    launched = not existing
    if launched or current_codex_route() != expected_route:
        _launch_codex_thread(tid)
    deadline = time.monotonic() + (15 if launched else 5)
    while time.monotonic() < deadline:
        targets = list(windows(d, CODEX))
        if len(targets) > 1:
            raise ValueError("发现多个 Codex 窗口，无法确定跳转目标")
        if targets:
            win, _pid = targets[0]
            if source and active_window(d) not in (source, win.id):
                raise ValueError("焦点已切换，已取消跳转")
            if current_codex_route() == expected_route:
                if active_window(d) != win.id:
                    subprocess.run(["wmctrl", "-ia", hex(win.id)], check=True, timeout=2)
                    time.sleep(.14)
                if active_window(d) == win.id:
                    return
        time.sleep(.09)
    raise ValueError("未能确认 Codex 原对话，请检查 Codex 窗口")


class Listener:
    # Passive grabs exist only on Antigravity windows. Replay every non-reference click.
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
        current = {w.id: (w, pid) for w, pid in windows(self.d, ANTI)}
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
                print("Antigravity Ctrl+click unavailable", flush=True)
            else:
                self.bound[wid] = w, pid
                print("Listening on Antigravity", flush=True)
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

        def reply(tid=None):
            with lock:
                if replied.is_set():
                    return
                replied.set()
                if tid:
                    self.pressed = ev, tid
                self.d.allow_events(X.AsyncPointer if tid else X.ReplayPointer, ev.time)
                self.d.flush()

        # Release the pointer even if an accessibility provider stalls.
        guard = threading.Timer(.25, reply)
        guard.start()
        try:
            wid = ev.window.id
            if wid in self.bound and active_window(self.d) == wid:
                pid = self.bound[wid][1]
                tid = hit(pid, ev.root_x, ev.root_y)
                if tid and active_window(self.d) == wid:
                    reply(tid)
        finally:
            reply()
            guard.cancel()

    def release(self, ev):
        if not self.pressed:
            return
        start, tid = self.pressed
        self.pressed = None
        if (abs(start.root_x - ev.root_x) > 7 or abs(start.root_y - ev.root_y) > 7
                or ev.time - start.time > 1500 or start.window.id != active_window(self.d)):
            return
        if self.worker is None or self.worker.poll() is not None:
            self.worker = subprocess.Popen([sys.executable, "-B", __file__, tid, str(start.window.id)])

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
            print("Verified Codex conversation", flush=True)
        except Exception as exc:
            msg = str(exc) if isinstance(exc, ValueError) else "无法打开 Codex 原对话"
            print("Navigation failed:", msg, flush=True)
            subprocess.run(["notify-send", "-t", "3500", "Codex", msg], check=False)
            sys.exit(1)
