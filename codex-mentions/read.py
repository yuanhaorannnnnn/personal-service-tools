"""Resolve explicit Codex Desktop references against the current active list."""
import argparse
import json
from pathlib import Path
import re
import sqlite3
import uuid

BASE = Path.home() / ".codex"

_SYSTEM_PREFIXES = (
    "# AGENTS.md",
    "<environment_context>",
    "<permissions",
    "<INSTRUCTIONS>",
)


def _valid_rollout(raw_path):
    if not raw_path:
        return None
    sessions = (BASE / "sessions").resolve()
    path = Path(raw_path)
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        return None
    if path.is_symlink() or resolved != path or not path.is_file():
        return None
    try:
        resolved.relative_to(sessions)
    except ValueError:
        return None
    return path


def _projected_ids():
    hist = BASE / "thread_history_1.sqlite"
    if not hist.is_file() or hist.is_symlink():
        return set()
    db = sqlite3.connect(hist.as_uri() + "?mode=ro", uri=True, timeout=2)
    try:
        return {row[0] for row in db.execute("SELECT thread_id FROM thread_history_projection_state")}
    except sqlite3.Error:
        return set()
    finally:
        db.close()


def active():
    """Return active, top-level Codex Desktop threads keyed by canonical UUID."""
    db = sqlite3.connect((BASE / "state_5.sqlite").as_uri() + "?mode=ro",
                         uri=True, timeout=2)
    try:
        rows = db.execute("""
            SELECT id,
                   COALESCE(NULLIF(trim(name), ''), NULLIF(trim(title), ''), NULLIF(trim(preview), '')) AS display_title,
                   rollout_path
            FROM threads
            WHERE archived = 0
              AND source IN ('vscode', 'cli')
              AND attached_thread_parent_id IS NULL
              AND COALESCE(NULLIF(trim(name), ''), NULLIF(trim(title), ''), NULLIF(trim(preview), '')) IS NOT NULL
        """).fetchall()
    finally:
        db.close()
    projected = _projected_ids()
    result = {}
    for tid, title, rollout_path in rows:
        try:
            if str(uuid.UUID(tid)) != tid:
                continue
        except ValueError:
            continue
        if tid in projected or _valid_rollout(rollout_path):
            result[tid] = (title, rollout_path)
    return result


def lookup(tid):
    try:
        canonical = str(uuid.UUID(tid))
    except ValueError:
        raise ValueError("Expected a canonical thread ID") from None
    if canonical != tid:
        raise ValueError("Expected a canonical thread ID")
    item = active().get(tid)
    if not item:
        raise ValueError("Not an active Codex Desktop conversation")
    title, rollout_path = item
    hist = BASE / "thread_history_1.sqlite"
    has_hist = False
    if hist.is_file() and not hist.is_symlink():
        db = sqlite3.connect(hist.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            has_hist = db.execute(
                "SELECT 1 FROM thread_items WHERE thread_id=? LIMIT 1", (tid,)
            ).fetchone() is not None
        finally:
            db.close()
    rollout = _valid_rollout(rollout_path)
    if not has_hist and not rollout:
        raise ValueError("No local transcript")
    return title, has_hist, rollout


def redact(text):
    text = re.sub(r"(?im)^.*(?:token|api[_-]?key|secret|authorization|password|密码|密钥|令牌|口令|bearer)[^\n]*",
                  "[redacted]", text)
    return re.sub(r"(?<![\w-])[A-Za-z0-9_+/=-]{30,}", "[redacted]", text)


def _extract_item_text(obj):
    item_type = obj.get("type")
    if item_type == "userMessage":
        parts = []
        for block in obj.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text":
                txt = block.get("text") or ""
                if txt.strip():
                    parts.append(txt.strip())
        return ("user", "\n".join(parts)) if parts else (None, "")
    if item_type == "agentMessage":
        text = obj.get("text")
        if isinstance(text, str) and text.strip():
            return "assistant", text.strip()
        parts = []
        for block in obj.get("content") or []:
            if isinstance(block, dict) and isinstance(block.get("text"), str) and block["text"].strip():
                parts.append(block["text"].strip())
        return ("assistant", "\n".join(parts)) if parts else (None, "")
    return None, ""


def _read_from_history(tid, start, end):
    db = sqlite3.connect((BASE / "thread_history_1.sqlite").as_uri() + "?mode=ro",
                         uri=True, timeout=2)
    try:
        row = db.execute(
            "SELECT MAX(rollout_ordinal) FROM thread_items WHERE thread_id=?", (tid,)
        ).fetchone()
        recorded_steps = int(row[0]) if row and row[0] is not None else 0
        rows = db.execute(
            "SELECT rollout_ordinal, item_json FROM thread_items "
            "WHERE thread_id=? ORDER BY rollout_ordinal",
            (tid,),
        ).fetchall()
    finally:
        db.close()
    messages = []
    for ordinal, raw in rows:
        if (start is not None and ordinal < start) or (end is not None and ordinal > end):
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            raise ValueError("Incomplete local transcript, retry later") from None
        role, text = _extract_item_text(obj)
        if role and text:
            messages.append(dict(step=ordinal, role=role, text=redact(text)))
    return recorded_steps, messages


def _read_from_rollout(path, start, end):
    messages = []
    recorded_steps = 0
    with path.open(encoding="utf8") as stream:
        for index, line in enumerate(stream, 1):
            recorded_steps = index
            if (start is not None and index < start) or (end is not None and index > end):
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                raise ValueError("Incomplete local transcript, retry later") from None
            if event.get("type") != "response_item":
                continue
            payload = event.get("payload") or {}
            if payload.get("type") != "message":
                continue
            role = payload.get("role")
            if role not in ("user", "assistant"):
                continue
            parts = []
            for block in payload.get("content") or []:
                if isinstance(block, dict) and block.get("type") in ("input_text", "output_text", "text"):
                    txt = (block.get("text") or "").strip()
                    if not txt or txt.startswith(_SYSTEM_PREFIXES):
                        continue
                    parts.append(txt)
            if parts:
                messages.append(dict(step=index, role=role, text=redact("\n".join(parts))))
    return recorded_steps, messages


def read(tid, start=None, end=None):
    title, has_hist, rollout = lookup(tid)
    if has_hist:
        steps, messages = _read_from_history(tid, start, end)
    else:
        steps, messages = _read_from_rollout(rollout, start, end)
    if start is None and end is None:
        messages = messages[-4:]
    return dict(thread_id=tid, title=redact(title), recorded_steps=steps, messages=messages)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("id")
    parser.add_argument("--start", type=int)
    parser.add_argument("--end", type=int)
    args = parser.parse_args()
    try:
        out = read(args.id, args.start, args.end)
    except (ValueError, sqlite3.Error, OSError) as error:
        parser.error(str(error))
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
