# Screen awareness with consent: design proposal (#14)

**Status: built on December 24, 2026 (#14), owner's word: "fix the open ones too". The lead decided the open points with the simplest version:** (1) a grant is required, off by default; (2) a grant lasts 1 to 24 hours, default 8; (3) Spectacle stays, behind the grant, so no new dependency; (4) no per-app deny list yet. The portal route and the deny list remain possible later steps. The proposal text below is kept as written. Owner ruling (#15): the screen stays local, so with a cloud reasoning model the screen is not captured at all; this design only matters while reasoning is local. The owner decides the open points below before any implementation or live test. Live tests need his permission each time (they capture his screen and load `gemma4:e4b` on his GPU).

## How it works today

- Whenever the daemon runs with a local reasoning model, `ScreenWatcher` (`modules/perception/screen_watcher.py`) tries to capture the whole screen every 60 seconds (with a cloud model such as Luna it never captures): `spectacle -b -n -f -o <tmp>`, then `grim`. A frame that has not changed enough is not described.
- The PNG lives only in a temporary directory that is removed after the capture, and only goes to a local vision model (`gemma4:e4b`, `keep_alive=0`). Cloud models are refused for images in code.
- The model is asked to describe, not transcribe, and to leave out passwords, keys, messages and personal details. That is an instruction to a model, not an enforced mask.
- There is no grant, no visible indicator, no per-app exclusion, and no way to see from the desktop that it is happening. The operator stop (`sarah_ctl.py stop`, #1) halts it, and `SARAH_AUTONOMOUS_ROUNDS_PER_HOUR=0` turns autonomous perception off.

## Proposal

1. **A grant, off by default.** Capture runs only while a grant exists: `<state root>/screen_grant.json` with `granted_at`, `expires_at`, `by` and `method`. Only the operator creates or ends it (`sarah_ctl.py screen grant --hours N`, `screen revoke`, `screen status`); the model can never call these. No grant, an expired grant or an unreadable file means no capture, and the status line says `perception=disabled (no screen grant)`.
2. **Visible while active.** A desktop notification when a grant starts, ends or expires, and the daemon status shows `screen: granted until HH:MM`. Later, the portal route below gives KDE's own "screen is being shared" tray indicator.
3. **Supported capture method.** Move from `spectacle -b` to the `org.freedesktop.portal.ScreenCast` portal (installed on KDXDesktop: `xdg-desktop-portal-kde` 6.8.4). The user picks a screen or window once, KDE shows its sharing indicator, and a restore token lets a later grant skip the dialog. Reading frames from the PipeWire stream needs a new dependency (GStreamer or PipeWire bindings), which needs his approval. `grim` is dropped: it targets wlroots compositors, not KWin.
4. **Per-app exclusion.** Before each capture, check the focused window's class (needs the native window list, #17) and skip capture for a deny list (password managers, banking, private messengers by default; owner-editable).
5. **Unchanged:** frames stay in memory or a temporary file, never in state; only the local model sees them; the operator stop wins over a grant.

## Owner decisions

1. Should capture require a grant at all (proposal: yes, off by default)? This changes today's behaviour, where a running daemon captures without one.
2. Default grant length (proposal: until the end of the session, at most 8 hours).
3. Portal ScreenCast plus a new PipeWire/GStreamer dependency, or keep `spectacle` behind the grant?
4. The default deny list.

## Verification plan (each step needs his permission)

1. Unit tests with fakes: no grant means no capture call; expiry; revoke; the stop wins; the model cannot reach the grant commands.
2. One supervised live capture on KDXDesktop with a disposable state root: grant, one description, revoke, check that nothing further is captured. Loads `gemma4:e4b` once.
