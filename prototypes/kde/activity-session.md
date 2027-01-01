# Continuous activity in the isolated KDE fixture

Construct `ActivitySession(InnerLife(home, state), mind, send)` from a disposable
`load_home()` and `initial_state(home)` and an in-memory mind. The session installs
`seat.json` into that home; do not share the home or state with another driver.
It does not load or save anyone's state. `Trial` remains the one-shot probe.

- Feed validated events from one fixture stream to `update(event)`. A frame offers
  support; it cannot start an activity. IDs increase when the fixture is replaced.
- Drive `tick(elapsed_seconds)` independently of geometry or conversation. Each
  call advances at most one simulated second; missed time is not replayed. In a
  synthetic test, deliver repeated small ticks to reach a natural end. The same
  planner can choose ordinary home activities or choose nothing.
- Supply synchronous, bounded `send(op, ledge)`. A completed `sit` or `follow` must
  echo the operation and ledge ID and report contact at the current ledge center.
  `release` takes `None` and must acknowledge completion for the released ID,
  without a contact point. The wire has no nonce: receipt matching assumes one
  in-flight request and that the transport does not replay replies.
- Call `pause()` to halt the clock and release contact. After `resume()`, supply
  a fresh validated frame before seating is possible. Call `stop()` before closing
  a healthy body, or `disconnect()` if the transport is already gone; disconnection
  clears support but leaves the simulated home running. The transport owner is
  responsible for discarding a body whose release cannot be confirmed.

## Virtual compositor checks

Use `bash prototypes/kde/run-virtual.sh --ongoing` or `--ongoing-thirsty` with the private KWin dependencies in [README](README.md). Both advance the same full home in accelerated one-second steps. No model, conversation or real saved state. The first check requires the chair to be left while the window still exists, the second requires no body commands. Each requires another outcome after the fixture disappears.

For **diagnostic bones**, set `NODE_PATH` and `SARAH_CHROMIUM` as in [the frame probe](../vrm/FRAME-BODY.md) and run `timeout -k 4s 65s unshare -rn bash prototypes/kde/run-virtual.sh --render` and `--render-thirsty` separately. These modes do not start the browser until a body command is issued. The fixture surface takes no keyboard focus and requests an empty pointer region. The host checks receipt coordinates before decoding a bounded PNG, places the contact point at the ledge center, waits for GTK to draw after seating and resizing, and hides the layer on release. The first tick can block for browser startup, so this is not a production transport. GTK paint and mapped state are not a compositor screenshot, real pointer event or a character mesh. No ordinary desktop input or screen capture is used.

From the repository root, without KWin, Node, models or desktop access:

```sh
python3 -B -m unittest -v prototypes.kde.test_activity_session prototypes.kde.test_life
```
