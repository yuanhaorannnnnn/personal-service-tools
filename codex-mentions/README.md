# Codex Desktop conversation references

Antigravity's native file search finds these local references by title or by
`@codex`. The source is all active, top-level Codex Desktop conversations
(`vscode` and `cli`, excluding subagents and attached threads), regardless of
project. The destination is the Wiki workspace only. A reference contains a
title, ID and a local command. It contains no transcript. Titles are visible to
local file search. Avoid indexing this directory for publication.

The local Codex Desktop databases (`state_5.sqlite` and
`thread_history_1.sqlite`) are opened read-only. Archived threads, subagents,
attached threads and empty drafts without local history are excluded. The
reader verifies active membership again when a reference is used. It defaults
to four visible messages and supports inclusive `--start` and `--end` step
bounds. Redaction is best effort.

## Local installation

Use Python 3.12 and a user systemd session. Inspect existing files before
updating. The resolved `~/.agents/wiki/.codex-refs` directory must be private
(mode 0700), with a `.gitignore` containing only `*` and a `.ignore` containing
only `!*.txt`. Verify `git check-ignore` before populating it. These rules keep
references local while exposing their names to Antigravity.

```sh
/usr/bin/python3 -B -m unittest -v test_mentions
install -d -m700 ~/.local/share/codex-mentions
install -m600 read.py sync.py ~/.local/share/codex-mentions/
install -m644 codex-mentions.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now codex-mentions.timer
systemctl --user start codex-mentions.service
```

The timer refreshes every 30 seconds. For troubleshooting use
`journalctl --user -u codex-mentions.service`. Disable refresh with
`systemctl --user disable --now codex-mentions.timer`. This retains existing
references. Only exact generated files recognized by `sync.managed` should be
removed during rollback. Preserve manual edits and independent files.

## Desktop jump (X11)

Ctrl + left click opens the active original in Codex Desktop. Plain click keeps
its Antigravity behavior. The listener only grabs the modified click on
Antigravity windows and replays unrecognized clicks. It matches the candidate
directory and filename in the `@` typeahead menu, and the exact full path or
generated filename with `inline-pill` / `context-scope-mention` styling for
draft and sent mentions.

The installed service expects this workstation's X11 desktop, Python Xlib,
`python3-gi`, Atspi 2, `wmctrl`, `gtk-launch` and `chatgpt.desktop` handling
`codex://threads/<id>`. Both clients need accessibility. Check executable paths
and the user Python package path before installing on another host. From this
directory:

```sh
PYTHONPATH="$HOME/.local/lib/python3.11/site-packages" /usr/bin/python3 -B -m unittest -v
install -m600 jump.py ~/.local/share/codex-mentions/
install -m644 codex-jump.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now codex-jump.service
```

Navigation opens `codex://threads/<id>` through `gtk-launch chatgpt`, verifies
the exact `/local/<id>` route in `.codex-global-state.sqlite` and raises the
Codex window only if user focus has not moved to an unrelated window. No prompt
or conversation is created. Check the service with
`journalctl --user -u codex-jump.service`. To remove the click binding
independently of search, use `systemctl --user disable --now codex-jump.service`.
