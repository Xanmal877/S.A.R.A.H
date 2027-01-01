# Offline VRM body feasibility (#173)

Opt in by building and opening this standalone page. Nothing starts from S.A.R.A.H., and no model is loaded until you pick a local `.vrm`. The page does not persist files, use a service, or connect to the Python runtime. Runtime is offline; only initial npm dependency acquisition needs the registry (or a populated local cache).

Build on Linux x86-64 with Node 20+ and npm; the resulting page is not platform-specific. The lock is a dependency-only subset of the Uvi lock at the revision below (including registry integrity digests).

```sh
cd prototypes/vrm
npm ci --ignore-scripts --no-audit --no-fund
npm run build
```

Open `dist/index.html` as a local file in a WebGL 2 browser. The single HTML file embeds the bundle; no HTTP server or CDN is needed. Pick a self-contained binary VRM 0.x or 1.0 up to 64 MiB that you are allowed to use. Plain glTF, externally referenced buffers/textures and decoder-dependent assets are not supported. Untrusted models can still consume local CPU/GPU resources; use a trusted file. No avatars or animations are distributed here.

## Uvi provenance

`logic/ledge.js` adapts the fit and offset-follow portions of [`src/main/seat/ledge.ts`](https://github.com/uviapp/uvi/blob/4ddcce67bd39bbb988bddec4557602de3eedae24/src/main/seat/ledge.ts#L20-L116) at `4ddcce67bd39bbb988bddec4557602de3eedae24`. It uses world-space synthetic spans, clamps both ends, and has no window enumeration, occlusion policy, automatic selection, or Electron types. Copyright (c) 2026 Eldar Latypov; full MIT notice in `LICENSE-Uvi.txt` and in the built page. No Uvi assets or application code beyond the selective geometry adaptation.
