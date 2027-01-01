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

From the repository root, without KWin, Node, models or desktop access:

```sh
python3 -B -m unittest -v prototypes.kde.test_activity_session prototypes.kde.test_life
```
