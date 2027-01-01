# Offline VRM body feasibility (#173)

Opt in by building and opening this standalone page. Nothing starts from S.A.R.A.H., and no model is loaded until you pick a local `.vrm`. The page does not persist files, use a service, or connect to the Python runtime. Runtime is offline; only initial npm dependency acquisition needs the registry (or a populated local cache).

Build on Linux x86-64 with Node 20+ and npm; the resulting page is not platform-specific. The lock is a dependency-only subset of the Uvi lock at the revision below (including registry integrity digests).

```sh
cd prototypes/vrm
timeout 120s npm ci --ignore-scripts --no-audit --no-fund --fetch-retries=0 --fetch-timeout=30000
timeout 60s npm run build
```

Open `dist/index.html` as a local file in a WebGL 2 browser. The single HTML file embeds the bundle; no HTTP server or CDN is needed. Pick a self-contained binary VRM 0.x or 1.0 up to 64 MiB that you are allowed to use. Plain glTF, externally referenced buffers/textures and decoder-dependent assets are not supported. Untrusted models can still consume local CPU/GPU resources; use a trusted file. No avatars or animations are distributed here.

## Lead verification

After the install above, run `timeout 30s node probe.mjs` in `prototypes/vrm`. It creates only synthetic Three.js bones, without WebGL, files, a server, or Python. It exercises the same rig math as the page and checks both positive and refusal paths. The final line should start `VRM PROBE OK`; `seated` logs the actual proxy measurement. This is not a VRM decode or render check.

For a separate browser smoke (five minutes, one trusted local rig), go offline, open `dist/index.html`, and check that there is no avatar or motion before opting in. With no file, Sit should report `unsupported`. Select a local rig with face expressions, choose a ledge, and click Sit: expect horizontal thighs, hanging shins, and a `completed` receipt whose target and measured contact agree within 0.1 mm. Move the occupied ledge, then select and move the other ledge: only the occupied ledge should carry the figure. Release restores its loaded rest pose and removes the pin. Set one advertised expression's weight and clear it; check for no automatic expressions on load, sit, move or release. Inspect the browser Network panel for no HTTP(S) requests; model-internal blob/data resource loads are expected. A non-VRM or non-embedded file must be refused. No Python suite or desktop integration is needed for this cut.

## Presentation boundary

`seatRig` consumes an explicitly selected `{id, x, y, z, width}` and offset; same-ID updates preserve that offset (clamped if the span shrinks). Missing or unusable support releases the constraint, never selects a substitute. Receipts are renderer outcomes, not intent or physical proof: the contact point is a skeletal hip proxy, not mesh collision, balance, desktop geometry, or confirmation of a real seat. Arms/torso are left in rest pose; no idle, spring, animation, gaze or expression behaviour is driven here. Expressions use only channels named by the loaded rig and weights requested by the operator.

The browser controls are the temporary command source. A future opt-in local host can translate Python-approved commands (`sit` with scoped surface/action ID, `release`/cancellation, explicit expression weights) and surface snapshots to these presentation primitives, then correlate the returned receipts to those IDs. Authorization, decisions, consent, identity and history stay in Python; no bridge, background process or new Python tool is registered by this prototype.

## Uvi provenance

`logic/ledge.js` adapts the fit and offset-follow portions of [`src/main/seat/ledge.ts`](https://github.com/uviapp/uvi/blob/4ddcce67bd39bbb988bddec4557602de3eedae24/src/main/seat/ledge.ts#L20-L116) at `4ddcce67bd39bbb988bddec4557602de3eedae24`. It uses world-space synthetic spans, clamps both ends, and has no window enumeration, occlusion policy, automatic selection, or Electron types. `visual/seat-rig.js` adapts just the thigh-length pelvic contact proxy from [`src/renderer/src/lib/interaction/seat.ts:24–38`](https://github.com/uviapp/uvi/blob/4ddcce67bd39bbb988bddec4557602de3eedae24/src/renderer/src/lib/interaction/seat.ts#L24-L38) at the same revision, without Uvi's gesture, sway, or arm systems. Copyright (c) 2026 Eldar Latypov; full MIT notice in `LICENSE-Uvi.txt` and in the built page. No Uvi assets or code beyond these geometry adaptations.
