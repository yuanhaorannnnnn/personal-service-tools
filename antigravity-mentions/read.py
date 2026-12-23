"""Resolve explicit Antigravity Desktop references against the current active list."""
import argparse
import json
from pathlib import Path
import re
import sqlite3
import uuid

BASE = Path.home() / ".gemini/antigravity"


def active():
    # A conversation can have both active-looking and archived search chunks.
    # Match the Desktop list by rejecting the entire conversation if any are archived.
    db = sqlite3.connect((BASE / "conversation_summaries.db").as_uri() + "?mode=ro",
                         uri=True, timeout=2)
    try:
        rows = db.execute("""
            SELECT s.conversation_id, s.title, s.step_count
            FROM conversation_summaries s
            JOIN (SELECT conversation_id FROM conversations_fts
                  GROUP BY conversation_id HAVING max(archived) = 0) f
            USING (conversation_id)
            WHERE s.nesting_depth = 0
        """).fetchall()
    finally:
        db.close()
    return {cid: (title, steps) for cid, title, steps in rows if str(uuid.UUID(cid)) == cid}


def lookup(cid):
    if str(uuid.UUID(cid)) != cid:
        raise ValueError("Expected a canonical conversation ID")
    if not (item := active().get(cid)):
        raise ValueError("Not an active Antigravity Desktop conversation")
    path = BASE / "brain" / cid / ".system_generated/logs/transcript.jsonl"
    if path.resolve() != path or not path.is_file():
        raise ValueError("No local transcript")
    return *item, path


def redact(text):
    text = re.sub(r"(?im)^.*(?:token|api[_-]?key|secret|authorization|password|密码|密钥|令牌|口令|bearer)[^\n]*",
                  "[redacted]", text)
    return re.sub(r"(?<![\w-])[A-Za-z0-9_+/=-]{30,}", "[redacted]", text)


def read(cid, start=None, end=None):
    title, steps, path = lookup(cid)
    messages = []
    with path.open(encoding="utf8") as stream:
        for line in stream:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                raise ValueError("Incomplete local transcript, retry later") from None
            i = event["step_index"]
            if (start is not None and i < start) or (end is not None and i > end):
                continue
            content = event.get("content") or ""
            if event["type"] == "USER_INPUT":
                role = "user"
                content = content.partition("</USER_REQUEST>")[0].removeprefix("<USER_REQUEST>")
            elif (event["type"] == "PLANNER_RESPONSE" and event.get("status") == "DONE"
                  and not event.get("tool_calls")):
                role = "assistant"
            else:
                continue
            if content.strip():
                messages.append(dict(step=i, role=role, text=redact(content.strip())))
    if start is None and end is None:
        messages = messages[-4:]
    return dict(conversation_id=cid, title=redact(title), recorded_steps=steps, messages=messages)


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
