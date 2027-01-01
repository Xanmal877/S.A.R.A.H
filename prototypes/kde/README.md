# Disposable KDE Wayland seating probe (#174)

Nothing in S.A.R.A.H. imports or starts this. It uses a private virtual Plasma 6 KWin, not a logged-in desktop. Do not point it at an existing display or bus. Run it only on the lead-approved isolated host.

## Offline fixture

Requires Python 3.10+ and Node.js 16+; no GI, display or bus is used. From the repository root:

```sh
PYTHONPATH=prototypes/kde /usr/bin/python3 -B prototypes/kde/tests/test_offline.py -v
# Deliberate fault: this invocation must exit nonzero on unrelated geometry access.
PYTHONPATH=prototypes/kde KDE_PROBE_PLANT_CLASS=1 /usr/bin/python3 -B prototypes/kde/tests/test_offline.py \
    OfflineFixture.test_kwin_script_in_a_synthetic_workspace
```

The fixture drives the real JS with a synthetic KWin workspace: ignore unrelated windows, report move/minimize/restore/remove and class loss, cease at expiry. Python checks sender and schema rejection, top-edge math, explicit detachment and the shared paint/input mask. Neither invocation proves real KWin or Wayland behavior.

## Private virtual KWin

On the lead's test host, make Plasma 6 `kwin_wayland`, `dbus-daemon`, `gdbus`, GNU `timeout`, and `/usr/bin/python3` with GI, GTK3, Pycairo/`gi._gi_cairo`, and `GtkLayerShell-0.1` with keyboard-mode support available. The launcher does not install anything and preserves library/typelib/Python paths for local extraction. KWin must support `--virtual` and have a render path on this host. Use a short writable `TMPDIR` (Unix sockets have a path limit).

```sh
timeout --kill-after=4s 70s bash prototypes/kde/run-virtual.sh --exercise
```

This starts a fresh private session bus, runtime and HOME, no XWayland, one 1024×768 output, no desktop shell. Only a native GTK window with that run's exact dedicated fixture app ID can be acquired. It starts detached. The exercise asks GTK to attach, resize the fixture, detach, reattach, minimize, and destroy the fixture. A completed exercise should print `exercise: attach resize detach minimize loss (GTK state only)`, counts with `ready=1 frame>=2 hidden>=1 lost>=1` (numbers, not the comparison symbols), and `temporary script unload accepted`. A timeout, unavailable dependency, missing event, or rejected unload is not success. The launcher disposes of its exact child compositor/bus and temporary files even on probe failure; the script stops emitting after its deadline. If the whole launcher is forcibly killed before its exit trap can run, clean up only the disposable processes/runtime from that run.

### A decision without conversation (#175)

Install only the [offline VRM preview](../vrm/README.md) dependencies locally first. From the repository root:

```sh
timeout 30s /usr/bin/python3 -B -m prototypes.kde.test_life -v
timeout 30s /usr/bin/python3 -B -m prototypes.kde.test_disconnect -v
timeout --kill-after=4s 70s bash prototypes/kde/run-virtual.sh --life
timeout --kill-after=4s 70s bash prototypes/kde/run-virtual.sh --life-thirsty
```

These are two controlled trials, not two personalities. `presence.py` uses disposable home state, the authored traits and explicit test inputs. Only thirst changes between the runs. A synthetic frame makes `seat.json` available alongside the existing home activities. The normal `InnerLife` planner gets one decision, not a request. Fixture values are not runtime defaults. The activity's estimated effects are not awarded for selecting it.

The screen body is registered for the experiment only. The chosen operation and a single fixture edge travel over inherited pipes to a local Node child. No listener, screenshot, chat, model, or owner state. Only a matching measured contact places the GTK marker. On resize the skeletal rig tracks the midpoint. Hiding the support must release it without recording successful rest. After the rig closes the home clock advances again. The other trial should produce no rig operations. If the planner changes, inspect its ranking instead of scripting either result.

This measures synthetic skeletal contact and GTK state, not a rendered avatar on a desktop. One window, one decision, no repeated autonomous loop or runtime installation. The synchronous receipt exchange is bounded but only suitable for this probe. A production host still needs a cancellable asynchronous link, lease expiry, revocation, multi-output placement, and input and visual verification.

### Try an unauthenticated sender

This command starts a separate detached run on the same isolated host. It finds the receiver only on the new private bus and submits an otherwise valid event from a different connection. Use Bash from the repository root:

```bash
scratch=$(mktemp -d "${TMPDIR:-/tmp}/kde-lead.XXXXXXXX")
TMPDIR="$scratch" timeout --kill-after=4s 70s bash prototypes/kde/run-virtual.sh &
launcher=$!
(
    for ((i=0; i<100; i++)); do
        for socket in "$scratch"/sarah-kde.*/run/bus; do
            [[ -S $socket ]] || continue
            address="unix:path=$socket"
            names=$(gdbus call --timeout 1 --address "$address" --dest org.freedesktop.DBus \
                --object-path /org/freedesktop/DBus --method org.freedesktop.DBus.ListNames) || continue
            for name in $(printf '%s\n' "$names" | grep -oE ':[0-9]+\.[0-9]+'); do
                if timeout 1s gdbus introspect --address "$address" --dest "$name" \
                    --object-path /org/sarah/KdeProbe 2>/dev/null | grep -F 'interface org.sarah.KdeProbe' >/dev/null; then
                    reply=$(gdbus call --timeout 1 --address "$address" --dest "$name" \
                        --object-path /org/sarah/KdeProbe --method org.sarah.KdeProbe.Event \
                        '{"event":"frame","id":1,"rect":[20,80,321,200]}' 2>&1)
                    code=$?
                    printf '%s\n' "$reply"
                    [[ $code != 0 && $reply == *org.sarah.KdeProbe.Rejected* ]]
                    exit $?
                fi
            done
        done
        sleep 0.1
    done
    printf 'receiver not reached\n' >&2
    exit 1
)
spoof_rc=$?
wait "$launcher"; launcher_rc=$?
rmdir -- "$scratch"
printf 'sender check=%s launcher=%s\n' "$spoof_rc" "$launcher_rc"
```

Both codes should be zero. The rejected frame must not add to the accepted event counts. The receiver checks the bus-assigned unique sender, pinned to the owner of `org.kde.KWin` and to the compositor child PID from the launcher. That PID is never read from or sent about any window. The JS sends only `ready`, opaque per-run IDs and frame rectangles or hidden/lost events, via `callDBus` to the receiver's unique connection. There is no desktop journal, listing, title, process, resource class or content export, and no S.A.R.A.H. state/model access.

## A visit without a window

With the [offline frame peer](../vrm/FRAME-BODY.md) prerequisites, including `NODE_PATH` and `SARAH_CHROMIUM`, use `timeout 65 unshare -rn bash prototypes/kde/run-virtual.sh --walk` from the repository root. Repeat with `--walk-thirsty`. These use a private compositor, no KWin tracking script, application window, user prompt, model or microphone. [Protocol](walking.md).

The same planner gets the same available output. In the first fixture the body should appear on its own, complete 49 measured and painted samples, and leave. In the thirsty control the first outcome should be tea without starting the renderer. This checks GTK draw callbacks and requested layer offsets, not a screen capture. The current synchronous PNG exchange is diagnostic only. For the seated equivalent use `--render` and `--render-thirsty` with the synthetic window.

### Two available motions, one choice

Run `--motion-walk`, `--motion-stretch` and `--motion-thirsty` separately with the same launcher and private prerequisites. Each mode offers **both** walking and stretching alongside the complete home. The flag selects the starting needs and expected result, not a command to the renderer. The first two checks require 49 painted frames, a hidden layer and one completed activity. The third requires tea without starting the renderer. All check that the outcome survives restart but the desktop grant does not.

`ActivitySession.set_stretch(True)` makes room to stretch available independently of `set_walkway(True)`. The same visit clock and [departure protocol](walking.md) serve both. On a stretch the host stays in place. It validates the measured lower wrist relative to the head at rest, overhead and back at rest, with both feet supported. Neither a missed frame nor an unacknowledged departure earns relief.

### One life tick per second

With the same isolated launcher use `--paced-walk`, `--paced-stretch`, `--paced-thirsty`, `--paced-revoke` and `--paced-stall`. The last two interrupt a visible visit by withdrawing access or withholding the ninth paint. Both must hide and earn nothing. Only the tea control accelerates time. The probe counts GTK draws and measures from first paint to hide, **excluding cold start and the final tick**. A frame is not proof of screen presentation.

`PacedMotionSession` is an alternative for motion only, not a daemon default. Attach it to the same `LiveWorld` and mind and call only `world.tick(mind)` at 1 Hz. The async worker gets no mind or world. It requests one frame at a time; the host consumes and checks it, waits for GTK to draw, then returns measurements without image bytes. Allow 3 s for the first cold receipt, 0.5 s thereafter and 8 s for the whole visit. The host counts drawing toward each 1/12 s interval, with at least half an interval of dwell and no catch-up. The world reserves its final increment until all 49 frames, a hidden layer, a matching leave and at least four elapsed seconds. A slow renderer can therefore delay world progress without blocking the event loop. Never bank missed time.

Cancellation hides synchronously. Discard the single-visit peer on interruption. In cleanup call `world.detach_session()` and `await session.aclose()` before closing the pipe. `python3 -B -m unittest -v prototypes.kde.test_cadence` checks blocked and late receipts, pause, stop, owner requests, restart and the original 49-tick serial control without a desktop.

### A rest with no extra frames

`--rest` and `--rest-revoke` add `set_rest(True)` alongside the walk, stretch and full home. At step 24 the measured head and hips reach the floor. The worker holds that frame for 12 extra seconds without sending more requests; the original life clock still checks for interruption. The total duration is 16 seconds plus transport overhead, deadline 20 seconds. `--rest-revoke` withdraws access during the hold and checks for immediate hiding, unchanged needs and no history. Neither path restores grants. Run `python3 -B -m unittest -v prototypes.kde.test_rest` for all four controlled choices with identical offers and different needs. These fixtures demonstrate what the planner can select, not how often it will do so.

### Remembering an activity without restoring access

On attachment, the session rebuilds missing scores only from matching, ordered successes in the last 200 home history records. It cannot reconstruct evicted outcomes or unsuccessful attempts. Remembering a visit does not repeat it, relieve a need or make a desktop activity available. A fresh offer is required. In an isolated home, run `python3 -B -m unittest -v prototypes.kde.test_body_learning` to compare the scores before and after restart.

### Native input regions

With the dependencies and renderer environment above, run from the repository root:

```bash
SARAH_CHECK_SURFACE=1 timeout 65 unshare -rn bash prototypes/kde/run-virtual.sh --exercise
SARAH_CHECK_SURFACE=1 timeout 65 unshare -rn bash prototypes/kde/run-virtual.sh --render
```

GTK can create a new Wayland surface when a hidden layer returns. Each map must set the input region again: the diamond for the marker, an explicitly empty region for rendered frames. An unset region accepts input across the surface. The launcher pipes only the private client's protocol trace to the checker, retaining no raw trace. The checker inspects buffered commits, including the second marker mapping, and requires keyboard interactivity off, a keyboard enter on the synthetic window and none on the overlay. It does not establish uninterrupted focus, pointer delivery or visible presentation.

## What the exercise does not prove

The virtual launcher is headless. The exercise checks real geometry IPC and requested GTK visibility, not pixels, pointer delivery, keyboard focus, or a compositor-driven move. If the lead has an approved viewer/input harness for **this isolated output**, launch without `--exercise`. Use the fixture's Attach button, then drag from outside the marker, resize, minimize, restore, detach and close it. The marker's top row should stay centered on the fixture's top frame edge. Inside the diamond, a click should detach; a click in its transparent corners should reach the surface below. Compare keyboard focus before and after attachment; the layer surface requests `KeyboardMode.NONE`. Do not count those checks as exercised without a suitable harness.

The prototype deliberately covers one unit-scale output and a synthetic window only. It does not solve actual application selection, occlusion, fullscreen, lock, virtual desktops, multiple/fractionally scaled outputs or compositor restart. It cannot authorize anything, read content, or express personality. No X11/XWayland fallback, installed KWin plugin, autostart or server remains after a normal run.
