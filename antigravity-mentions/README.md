# Antigravity Desktop conversation references

Codex's native file search finds these local references by title or by
`@anti`. The source is all active, top-level Antigravity Desktop conversations,
regardless of project. The destination is the Wiki workspace only. A reference
contains a title, ID and a local command. It contains no transcript. Titles
are visible to local file search. Avoid indexing this directory for publication.

The local Desktop database is opened read-only. A conversation with any
archived search chunks is excluded. Recheck against Desktop ListConversations
after database format changes. The reader verifies membership again when
a reference is used. It defaults to four visible messages and supports
inclusive `--start` and `--end` step bounds. Redaction is best effort.

## Local installation

Use Python 3.12 and a user systemd session. Inspect existing files before
updating. The resolved `~/.agents/wiki/.anti-refs` directory must be private
(mode 0700), with a .gitignore containing only `*` and a .ignore containing
only `!*.txt`. Verify git check-ignore before populating it. These rules keep
references local while exposing their names to Codex.

```sh
/usr/bin/python3 -B -m unittest -v test_mentions
install -d -m700 ~/.local/share/antigravity-mentions
install -m600 read.py sync.py ~/.local/share/antigravity-mentions/
install -m644 antigravity-mentions.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now antigravity-mentions.timer
systemctl --user start antigravity-mentions.service
```

The timer refreshes every 30 seconds. For troubleshooting use
`journalctl --user -u antigravity-mentions.service`. Disable refresh with
`systemctl --user disable --now antigravity-mentions.timer`. This retains
existing references. Only exact generated files recognized by sync.managed
should be removed during rollback. Preserve manual edits and independent files.

## Desktop jump (X11)

Ctrl + left click opens the active original in Antigravity Desktop. Plain
click keeps its Codex behavior. The listener only grabs the modified click
on Codex windows and replays unrecognized clicks. It matches the candidate
directory and filename, or the exact generated filename and mention styling
for draft and sent mentions where Chromium omits the path. A different file
with exactly the same generated basename in a mention can be ambiguous.

The installed service expects this workstation's X11 desktop, Python Xlib,
python3-gi, Atspi 2, wmctrl and gtk-launch. Both clients need accessibility.
Check executable paths and the user Python package path before installing
on another host. From this directory:

```sh
PYTHONPATH="$HOME/.local/lib/python3.11/site-packages" /usr/bin/python3 -B -m unittest -v
install -m600 jump.py ~/.local/share/antigravity-mentions/
install -m644 antigravity-jump.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now antigravity-jump.service
```

Navigation uses the English desktop sidebar, expands the target project if
necessary and verifies the exact local /c/<id> route before raising the window.
It can mark a conversation as viewed and leave a group expanded. No prompt
or conversation is created. Multiple local documents, unavailable accessibility
or changes to the two clients' UI may prevent navigation. Check the service
with `journalctl --user -u antigravity-jump.service`. To remove the click
binding independently of search, use
`systemctl --user disable --now antigravity-jump.service`.
