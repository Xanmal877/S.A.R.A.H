# Offline diagnostic frame peer (#173 / #174)

This opt-in Node peer is for the isolated GTK trial only. It loads one generated VRM0 fixture through the existing local VRM loader, applies `seatRig` to the decoded normalized bones, and draws only joint and segment markers. It accepts no asset paths or appearance/behavior commands. It is not an avatar renderer, a permission door, or a desktop client.

Use Node 20+, the already-installed locked dependencies under `prototypes/vrm/node_modules` (including the Linux x64 esbuild binary), and the lead's local `playwright-core` (1.58.2 for the lead's browser setup). No Playwright browser discovery, download, or runtime dependency install is performed. Set both paths explicitly:

```sh
cd prototypes/vrm
export NODE_PATH=/absolute/path/to/node_modules_containing_playwright_core
export SARAH_CHROMIUM=/absolute/path/to/chromium_or_chrome-headless-shell
timeout 40s node frame-probe.mjs
timeout 15s node attention-probe.mjs
timeout 40s node attention-frame-probe.mjs
```

The probe starts the real peer, sends ten pipe requests, checks the contact receipts, decodes three PNGs, and checks their dimensions, transparency, and the positions of both hips, knees and feet. It also checks invalid support, mismatch, release and support loss, with no frame on nonseated receipts. Expect one `FRAME PROBE OK` line on success. A useful fault check for lead review is to make the clear alpha opaque in a disposable copy and confirm that the probe fails on transparency.

## Stretch and recline checks

From the repository root, with the same browser environment and Python Cairo available, run `PYTHONPATH=. timeout 45 unshare -rn /usr/bin/python3 -B prototypes/kde/tests/motion_frames.py`. This decodes only the peer's PNGs. `timeout 15 node prototypes/vrm/recline-probe.mjs` separately checks contact on the normalized VRM0 diagnostic joints, not a finished mesh.

`stretch` takes the same `{id,step}` as `walk`. A successful sample reports `handHeight` (lower wrist minus head Y) instead of distance. It raises the arms until step 24 and lowers them through step 48. Use `leave` with the matching ID even on cancellation. `recline` takes `{t}` from standing (0) through seated (0.5) to lying on the back (1); seek backwards to rise and `reset` to release. Its fixed camera offset fits the entire motion. Reclining is a separate explicit control, not a planner opportunity. Neither operation may interrupt another motion or use a seated anchor.

The [paced rest test](../kde/README.md#a-rest-with-no-extra-frames) sends `rest` with the same `{id, step}` payload as walking. A matching `leave` releases the rig. Each sample returns `grounded`, `headHeight` and `hipHeight` relative to the origin, plus the frame. The host owns the hold. This differs from the manual `recline` control: it samples both lowering and rising in one visit. `prototypes/kde/tests/rest_frames.py` checks the offline frames with Cairo.

## Pipe contract

```sh
printf '%s\n' \
  '{"op":"sit","ledge":{"id":19,"x":-0.75,"y":0.75,"z":0.125,"width":1.5}}' \
  '{"op":"follow","ledge":{"id":19,"x":0.5,"y":1,"z":0.25,"width":1}}' \
  '{"op":"release","ledge":null}' | node frame-body.mjs
```

One UTF-8 JSON receipt line per request, stdout only. Seat requests are `sit`, `follow`, and `release`; `release` always takes `null`, and `follow` with `null` reports loss of support if pinned. The ledge center is used for each successful sit/follow. The normal seat receipt fields remain in world units. A completed sit/follow adds only `frame`: raw base64-encoded PNG (not a data URL), 192×256, with transparent background. The measured contact is at pixel coordinates `(96,160)` at 100 px per world unit in the oblique orthographic view. Follow translates world contact but keeps it at the same pixel; the host owns placement on the test surface. Release, ignored or unsupported requests, and loss of support never carry a frame. Hide the diagnostic overlay on release or loss.

For [walking](../kde/walking.md), use `walk` and `leave`. Standing frames use a side view with the ground at `(96,224)`. Separate attention requests accept `{"op":"look","ledge":{"yaw":30,"pitch":15,"t":1}}`, `{"op":"turn","ledge":{"t":0.5}}` or `{"op":"reset","ledge":null}`. Progress `t` is absolute from 0 to 1; yaw and pitch limits are ±60 and ±30 degrees. Reset between modes. The green arrow shows measured head direction, not eye tracking. Only a look may accompany sitting; release or loss clears it. Neither command interrupts walking. No timers, pointer samples or choice rules run in this peer.

Send one request at a time. Allow 25 seconds for the first receipt (build/launch/page/frame budgets); the running peer caps each request at 3 seconds, so let the host wait slightly longer. The old 1 KiB fixture reader is too small; the peer bounds input to 4 KiB per line and output to 272 KiB per receipt, including newline. Malformed requests, startup/render failures, and timeouts terminate the peer nonzero with a stderr diagnostic; no fallback frame is emitted. Close stdin to shut down. The bundle, fixture, and page are in memory; Chromium uses Playwright's disposable profile, offline context, and blocked page requests. This does not install an OS-level network sandbox or benchmark the renderer.
