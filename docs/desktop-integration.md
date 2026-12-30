# Desktop integration on KDXDesktop

Audited December 24, 2026 against `dev` `5e41900`. Inventory only: no screenshot, clipboard read, window list, media query or input was taken. Source: `~/XT/notes/sarah-1224/audit-desktop-models.md` on the Mini.

## The desktop

KDE Plasma 6.8.4 (KWin 6.8.4) on Wayland, CachyOS, Python 3.14. `xdg-desktop-portal` 1.22.2 and `xdg-desktop-portal-kde` 6.8.4 are installed. Installed tools: `spectacle`, `grim`, `wmctrl`, `wl-copy`/`wl-paste`, `playerctl`, `notify-send`, `paplay`/`aplay`/`ffplay`, `qdbus`/`qdbus6`/`gdbus`, `systemctl`, `pacman`, `docker`, `git`. Not installed: `kdotool`, `xsel`, `gnome-screenshot`, `podman`.

## What each integration uses

| Area | Module | Method | Works on Plasma Wayland? | Gate |
|---|---|---|---|---|
| Screen awareness | `modules/perception/screen_watcher.py` | `spectacle -b`, then `grim`; image goes only to a local vision model | Spectacle yes. `grim` is for wlroots compositors, not KWin. No portal grant. | Runs on the autonomous timer. No visible consent state (#14). |
| Window list | `modules/system/windows.py` | On Wayland: a temporary KWin script over D-Bus (`gdbus`), output read back from the user journal; otherwise or on any failure `wmctrl` | KWin path run live on KDXDesktop on December 24 (#17, `~/XT/notes/sarah-1224/live-kwin.sh`): 5 windows through KWin, the active one marked, 0.03 s, no temp script left and none still loaded in KWin. It returns class, PID, desktops and active, no titles, so titles never land in the journal. The wmctrl fallback is XWayland-only and says so (#13). | readonly |
| Clipboard | `modules/system/clipboard.py` | `wl-paste` / `wl-copy` | Yes | Read is readonly for interactive requests and no longer allowed in the unattended loop (#5). Write needs approval. |
| Media | `modules/system/media.py` | `playerctl` (MPRIS over D-Bus) | Yes | Status readonly; control needs approval. |
| Notifications | `modules/system/notifications.py` | `notify-send` | Yes | ordinary |
| Shell, packages, services, containers | `modules/system/*.py` | `subprocess`, `pacman`, `systemctl`, `docker` | n/a | approval required |
| Browser | `modules/browser/browser_controller.py` | Playwright Firefox, own profile `~/.sarah/browser_profile` | n/a (not desktop input) | Read readonly; navigate, click, type, screenshot, trace need approval. |
| Voice | `modules/audio/*`, `sarah_voice.py` | PortAudio, OpenWakeWord, faster-whisper, Piper | n/a | Only when `sarah_voice.py` is started; no stop control besides Ctrl-C. |
| Avatar | `modules/avatar/*` | loopback TCP to the Godot avatar | n/a | ordinary; now reports when nothing was delivered (#12). |
| Desktop input (keyboard/mouse) | none | none | — | Not implemented. No tool can type or click on the desktop. |

Screen exclusions (#80): captures are skipped while an excluded application's window is open (second KWin script, verdict only); tested with fakes, and live on KDXDesktop on December 30 (`~/XT/notes/sarah-1230/live-exclusions.sh`): a term no window can match answered no, a term any window matches answered yes, each in 0.03 s or less; the user journal held only the verdicts, and no script was left behind. No capture was taken, and a minimized window was not tried live.

Since #6, any tool that is not in one of the three risk tables needs approval.

## Supported methods for the next steps (not built, need owner approval to test live)

- **All windows, native Wayland included:** built (#17): a KWin script loaded over D-Bus (`org.kde.KWin /Scripting`) enumerates windows and prints marker lines that are read back from `journalctl --user`; `kdotool` uses the same mechanism but is not installed. Checked live on KWin 6.8.4: script output reaches the user journal at the default log level. Titles would need a D-Bus callback into Sarah (a new dependency), not the journal.
- **Screen capture with consent (#14):** the `org.freedesktop.portal.Screenshot` / `ScreenCast` portal (installed) asks the user and shows that capture is active. Design: capture only under an explicit, revocable grant that the operator can see, and fail closed without one.
- **Desktop input:** the `RemoteDesktop` portal is the supported route on Plasma Wayland. Nothing should be built here before the stop latch (#1), the approval surface and an owner decision.

## Live checks that need the owner

Each needs his permission first, because it touches his screen, microphone or GPU:

1. One spectacle capture and a local vision description with a disposable state home (loads `gemma4:e4b` on his GPU).
2. The KWin window listing (#17): open Kate or Dolphin, run `python3 -c 'from modules.system.windows import list_windows; print(list_windows())'` in the checkout, expect the `Windows (KWin, ...)` header with those apps, then `ls /tmp/sarah-kwin-*` shows nothing left.
3. A voice wake/stop check (opens the microphone).
4. The Phase 1 reboot test (#16).
