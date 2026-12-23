# Agent prompt completion

Type `&` in a supported editor to list the Markdown filenames in `~/.agents/prompts/`. While the menu is visible, Up and Down wrap through the list, Enter inserts the name into the draft and Esc dismisses the menu. Outside the menu, Enter keeps its usual meaning in the app. The selected agent handles any `&name` lookup after you send it.

If Enter arrives before filtering finishes, the picker completes only a unique prefix match for the same trigger and editor. If another app owns the Enter shortcut, no menu opens. Once the shortcut is available, edit the query to retry.

The tool requires an X11 desktop session with GTK 3, AT-SPI, Python GObject and python-xlib. On Debian or Ubuntu the packages are `python3-gi`, `gir1.2-gtk-3.0`, `gir1.2-atspi-2.0` and `python3-xlib`. Start supported Chromium-based apps with `ACCESSIBILITY_ENABLED=1` and `--force-renderer-accessibility` if the editor is missing from AT-SPI.

From this directory, install and start the user service:

```sh
install -Dm644 inline.py ~/.local/share/agent-prompt-completion/inline.py
install -Dm644 agent-prompt-inline.service ~/.config/systemd/user/agent-prompt-inline.service
systemctl --user daemon-reload
systemctl --user enable --now agent-prompt-inline.service
```

To use DSH in Chrome, put its exact origin in `~/.config/agent-prompt-completion/env` and restart the service. Separate multiple origins with spaces and omit trailing slashes. Browser completion is disabled until configured, and only targets the recognised DSH composer on an allowed top-level page.

```ini
AGENT_PROMPT_DSH_ORIGINS="https://dsh.example.org"
```

The DSH editor check uses the currently supported build's CSS class. A DSH frontend update can require updating that class.

If an editor needs a paste, the picker skips completion while the clipboard holds an image, file or rich text. It restores empty and plain-text clipboards after 700 ms unless another copy intervenes. A second completion waits for that restore and rechecks focus and the draft before pasting. Clipboard sharing tools can see the temporary suffix. Without an X11 clipboard manager, restored text can disappear if the picker exits while it still owns the clipboard.

Run the checks with `/usr/bin/python3 -B -m unittest -v` from this directory.
