# Personal Service Tools

Small Linux user services from a personal workstation. These are source and service configurations, not a ready-to-run installer.

- [`prompt-completion/`](prompt-completion/): watches AT-SPI text events on X11 and opens a non-activating `&` prompt completion menu in Codex, Antigravity, or explicitly configured DSH tabs. Requires GTK 3, AT-SPI 2, `python3-gi`, and `python-xlib`.
- [`antigravity-mentions/`](antigravity-mentions/): refreshes local Antigravity Desktop conversation reference files for Codex `@` search every 30 seconds, plus an optional X11 `Ctrl+click` jump service back to Antigravity Desktop. Requires Python 3.12, X11, `python3-gi`, AT-SPI 2, `python-xlib`, `wmctrl`, and `gtk-launch`.
- [`codex-mentions/`](codex-mentions/): refreshes local Codex Desktop conversation reference files for Antigravity `@` search every 30 seconds, plus an optional X11 `Ctrl+click` jump service back to Codex Desktop. Requires Python 3.12, X11, `python3-gi`, AT-SPI 2, `python-xlib`, `wmctrl`, and `gtk-launch`.

Service paths and dependencies must be adapted to the target machine. This repository contains no conversation transcripts, account credentials, or runtime state.
