"""Disposable GTK3 / layer-shell probe; enter via run-virtual.sh only."""

import argparse
import json
import os
from pathlib import Path
import signal
import stat
import sys
import time
import uuid

from protocol import Attachment, MARKER_HEIGHT, MARKER_ROWS, MARKER_WIDTH, decode_event

BUS = "org.freedesktop.DBus"
BUS_PATH = "/org/freedesktop/DBus"
KWIN = "org.kde.KWin"
SCRIPTING = "org.kde.kwin.Scripting"
PATH = "/org/sarah/KdeProbe"
IFACE = "org.sarah.KdeProbe"
XML = f'<node><interface name="{IFACE}"><method name="Event"><arg type="s" direction="in"/></method></interface></node>'
LIFETIME = 30


def isolated_runtime():
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", "/")).resolve()
    root = runtime.parent
    address = f"unix:path={runtime}/bus"
    if (runtime.name != "run" or not root.name.startswith("sarah-kde.")
            or os.environ.get("HOME") != str(root / "home")
            or os.environ.get("DBUS_SESSION_BUS_ADDRESS") != address
            or os.environ.get("DBUS_SYSTEM_BUS_ADDRESS") != address
            or os.environ.get("WAYLAND_DISPLAY") != "sarah-kde-probe"
            or "DISPLAY" in os.environ or "WAYLAND_SOCKET" in os.environ):
        raise RuntimeError("use the isolated virtual KWin launcher; no live session or X11")
    for directory in (root, runtime):
        info = directory.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise RuntimeError("the disposable runtime must be private")
    for name in ("bus", "sarah-kde-probe"):
        info = (runtime / name).lstat()
        if info.st_uid != os.getuid() or not stat.S_ISSOCK(info.st_mode):
            raise RuntimeError("missing private session bus or Wayland socket")
    return runtime


def configure_gtk(fixture_class):
    global Gdk, Gio, GLib, Gtk, GtkLayerShell, cairo
    os.environ["GDK_BACKEND"] = "wayland"
    import gi
    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    gi.require_version("GtkLayerShell", "0.1")
    gi.require_foreign("cairo")
    import cairo
    from gi.repository import Gio, GLib
    # Plain Gtk.Window uses GLib's program name for its Wayland app_id.
    GLib.set_prgname(fixture_class)
    from gi.repository import Gdk, Gtk, GtkLayerShell
    if not Gtk.init_check([])[0]:
        raise RuntimeError("GTK could not connect to Wayland")
    display = Gdk.Display.get_default()
    if (display is None or display.__gtype__.name != "GdkWaylandDisplay"
            or not GtkLayerShell.is_supported() or display.get_n_monitors() != 1):
        raise RuntimeError("native Wayland, layer-shell and one output are required")
    monitor = display.get_monitor(0)
    geometry = monitor.get_geometry()
    if geometry.x != 0 or geometry.y != 0 or monitor.get_scale_factor() != 1:
        raise RuntimeError("the output must have unit scale and origin (0, 0)")
    return display, monitor


class Marker:
    input_rows = MARKER_ROWS

    def __init__(self, monitor, detach):
        self.window = window = Gtk.Window()
        window.set_decorated(False)
        window.set_resizable(False)
        window.set_accept_focus(False)
        window.set_focus_on_map(False)
        window.set_app_paintable(True)
        visual = window.get_screen().get_rgba_visual()
        if visual is None:
            raise RuntimeError("no RGBA visual")
        window.set_visual(visual)
        window.set_default_size(MARKER_WIDTH, MARKER_HEIGHT)
        window.set_size_request(MARKER_WIDTH, MARKER_HEIGHT)
        GtkLayerShell.init_for_window(window)
        GtkLayerShell.set_layer(window, GtkLayerShell.Layer.TOP)
        GtkLayerShell.set_monitor(window, monitor)
        GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.NONE)
        GtkLayerShell.set_exclusive_zone(window, -1)  # Ignore reserved areas, reserve none.
        for edge in (GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.TOP):
            GtkLayerShell.set_anchor(window, edge, True)
        window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        window.connect("button-press-event", lambda *_: detach())
        window.connect("draw", self.draw)
        # A hide/show cycle can replace the native wl_surface, not the GTK widget.
        region = cairo.Region([cairo.RectangleInt(*row) for row in self.input_rows])
        window.connect("map", lambda widget: widget.input_shape_combine_region(region))

    def draw(self, _window, context):
        context.set_operator(cairo.OPERATOR_CLEAR)
        context.paint()
        context.set_operator(cairo.OPERATOR_SOURCE)
        context.set_source_rgba(1, 0.72, 0.12, 1)
        for row in MARKER_ROWS:
            context.rectangle(*row)
        context.fill()
        return True

    def place(self, position):
        if position is None:
            self.window.hide()
            return
        x, y = position
        GtkLayerShell.set_margin(self.window, GtkLayerShell.Edge.LEFT, x)
        GtkLayerShell.set_margin(self.window, GtkLayerShell.Edge.TOP, y)
        self.window.show()


class Probe:
    def __init__(self, runtime, kwin_pid, nonce, display, monitor, exercise):
        self.runtime = runtime
        self.fixture_class = f"org.sarah.KdeFixture.run{nonce}"
        self.plugin = f"sarah-kde-probe-{uuid.uuid4().hex}"
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.owner = self.call(BUS, BUS_PATH, BUS, "GetNameOwner", "(s)", KWIN)[0]
        actual_pid = self.call(BUS, BUS_PATH, BUS, "GetConnectionUnixProcessID", "(s)", self.owner)[0]
        if not self.owner.startswith(":") or actual_pid != kwin_pid:
            raise RuntimeError("the private bus is not owned by the launched KWin")
        self.attachment = Attachment()
        self.marker = Marker(monitor, lambda: self.select(False))
        self.monitor = monitor
        self.exercise = exercise
        self.trial = None
        self.counts = dict.fromkeys(("ready", "frame", "hidden", "lost"), 0)
        self.deadline = time.monotonic() + LIFETIME
        self.failure = None
        self.fixture = None
        self.step = 0
        self.load_attempted = False
        info = Gio.DBusNodeInfo.new_for_xml(XML)
        self.registration = self.bus.register_object(PATH, info.interfaces[0], self.receive, None, None)
        if not self.registration:
            raise RuntimeError("could not register geometry receiver")
        self.subscription = self.bus.signal_subscribe(
            BUS, BUS, "NameOwnerChanged", BUS_PATH, KWIN, Gio.DBusSignalFlags.NONE,
            self.owner_changed,
        )
        for name in ("monitor-added", "monitor-removed"):
            display.connect(name, lambda *_: self.finish("output topology changed"))
        for prop in ("geometry", "scale-factor"):
            monitor.connect(f"notify::{prop}", lambda *_: self.finish("output configuration changed"))

    def call(self, dest, path, iface, method, signature=None, *args):
        params = GLib.Variant(signature, args) if signature else None
        return self.bus.call_sync(dest, path, iface, method, params, None,
                                  Gio.DBusCallFlags.NO_AUTO_START, 1500, None).unpack()

    def run(self):
        script = self.runtime / f"{self.plugin}.js"
        config = {"destination": self.bus.get_unique_name(), "fixture": self.fixture_class,
                  "deadline": int((time.time() + LIFETIME) * 1000)}
        source = Path(__file__).with_name("track.js").read_text(encoding="utf-8")
        script.write_text(f"const probeConfig = {json.dumps(config)};\n{source}", encoding="utf-8")
        self.load_attempted = True
        script_id, = self.call(self.owner, "/Scripting", SCRIPTING, "loadScript",
                               "(ss)", str(script), self.plugin)
        if type(script_id) is not int or script_id < 0:
            raise RuntimeError("KWin refused to load the temporary script")
        self.call(self.owner, f"/Scripting/Script{script_id}", "org.kde.kwin.Script", "run")
        GLib.timeout_add(5000, self.require_fixture)
        remaining = max(1, int((self.deadline - time.monotonic()) * 1000))
        GLib.timeout_add(remaining, lambda: self.finish("exercise did not complete" if self.exercise else None))
        for signum in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, self.finish, "interrupted")
        Gtk.main()
        print("events " + " ".join(f"{kind}={count}" for kind, count in self.counts.items()), flush=True)
        if self.failure:
            raise RuntimeError(self.failure)

    def receive(self, _bus, sender, _path, _iface, _method, params, invocation):
        if sender != self.owner or time.monotonic() >= self.deadline:
            invocation.return_dbus_error(f"{IFACE}.Rejected", "not the live probe sender")
            return
        event = decode_event(sender, self.owner, params.unpack()[0])
        if event is None or (not self.counts["ready"] and event.kind != "ready"):
            invocation.return_dbus_error(f"{IFACE}.Rejected", "invalid geometry event")
            return
        invocation.return_value(None)
        self.counts[event.kind] += 1
        try:
            if event.kind == "ready" and self.fixture is None:
                self.show_fixture()
                if self.exercise:
                    GLib.timeout_add(600, self.exercise_tick)
            elif event.kind != "ready":
                self.attachment.update(event)
                if self.trial:
                    self.trial.update(event)
                    self.attachment.selected = self.trial.target if self.trial.contact else None
                self.render()
        except Exception as exc:
            self.finish(f"fixture or marker failed: {type(exc).__name__}")

    def show_fixture(self):
        self.fixture = fixture = Gtk.Window(title="Synthetic KWin fixture")
        fixture.set_default_size(360, 220)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=28)
        fixture.add(box)
        box.add(Gtk.Label(label="Disposable synthetic target"))
        for label, attach in (("Attach marker to top edge", True), ("Detach marker", False)):
            button = Gtk.Button(label=label)
            button.connect("clicked", lambda _, value=attach: self.select(value))
            box.add(button)
        fixture.show_all()

    def select(self, attach):
        self.attachment.selected = self.attachment.target if attach else None
        self.render()
        return True

    def render(self):
        g = self.monitor.get_geometry()
        self.marker.place(self.attachment.position(g.width, g.height))

    def exercise_tick(self):
        # Event-driven checks: each step waits for the previous source event.
        if self.trial:
            return self.life_tick()
        if self.step == 0 and self.counts["frame"]:
            self.select(True)
            if not self.marker.window.get_visible():
                return self.finish("attachment did not request a visible surface")
            self.initial_rect = self.attachment.rect
            self.fixture.resize(480, 320)
            self.step = 1
        elif self.step == 1 and self.attachment.rect != self.initial_rect:
            self.select(False)
            if self.marker.window.get_visible():
                return self.finish("detach did not hide the surface")
            self.select(True)
            self.fixture.iconify()
            self.step = 2
        elif self.step == 2 and self.counts["hidden"]:
            if self.marker.window.get_visible():
                return self.finish("minimized target did not hide the surface")
            self.fixture.destroy()
            self.step = 3
        elif self.step == 3 and self.counts["lost"]:
            if self.attachment.selected is not None or self.marker.window.get_visible():
                return self.finish("lost target did not clear attachment")
            print("exercise: attach resize detach minimize loss (GTK state only)", flush=True)
            return self.finish()
        return True

    def life_tick(self):
        trial = self.trial
        visible = self.marker.window.get_visible()
        if visible != trial.contact:
            return self.finish("marker disagrees with measured contact")
        if self.step == 0 and self.counts['frame']:
            print(f"life: choice={trial.choice} contact={trial.contact}", flush=True)
            if trial.contact != (trial.choice == 'window_seat'):
                return self.finish('seat choice did not produce a matching receipt')
            self.initial_rect = self.attachment.rect
            self.fixture.resize(480, 320)
            self.step = 1
        elif self.step == 1 and self.attachment.rect != self.initial_rect:
            if trial.choice == 'window_seat' and (not trial.contact or len(trial.receipts) < 2):
                return self.finish('missing follow receipt')
            self.fixture.iconify()
            self.step = 2
        elif self.step == 2 and self.counts['hidden']:
            if trial.contact or trial.state['history']:
                return self.finish('interrupted rest was credited or retained')
            self.fixture.destroy()
            self.step = 3
        elif self.step == 3 and self.counts['lost']:
            if trial.choice == 'window_seat':
                last = trial.receipts[-1]
                if last.get('status') != 'lost-support' or last.get('ledgeId') != trial.target:
                    return self.finish('missing loss receipt')
            elif trial.receipts:
                return self.finish('body acted without selection')
            print('life: receipts=' + json.dumps(trial.receipts), flush=True)
            return self.finish()
        return True

    def require_fixture(self):
        if not self.counts["frame"]:
            self.finish("no authenticated fixture geometry reached the receiver")
        return False

    def owner_changed(self, _bus, _sender, _path, _iface, _signal, parameters, *_data):
        _, old_owner, new_owner = parameters.unpack()
        if old_owner == self.owner and new_owner != self.owner:
            self.finish("KWin sender disconnected or changed")

    def finish(self, reason=None):
        self.failure = self.failure or reason
        self.marker.place(None)
        if Gtk.main_level():
            Gtk.main_quit()
        return False

    def close(self):
        self.marker.window.destroy()
        self.bus.signal_unsubscribe(self.subscription)
        self.bus.unregister_object(self.registration)
        if self.load_attempted:
            removed, = self.call(self.owner, "/Scripting", SCRIPTING, "unloadScript", "(s)", self.plugin)
            if not removed:
                raise RuntimeError("KWin did not confirm script unload; launcher will discard the compositor")
            print("temporary script unload accepted", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kwin-pid", type=int, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--exercise", action="store_true", help="drive only the synthetic fixture")
    group.add_argument("--life", dest="thirst", action="store_const", const=0)
    group.add_argument("--life-thirsty", dest="thirst", action="store_const", const=1)
    args = parser.parse_args()
    try:
        runtime = isolated_runtime()
        nonce = uuid.uuid4().hex
        display, monitor = configure_gtk(f"org.sarah.KdeFixture.run{nonce}")
        probe = Probe(runtime, args.kwin_pid, nonce, display, monitor, args.exercise or args.thirst is not None)
        try:
            if args.thirst is None:
                probe.run()
            else:
                from prototypes.kde.presence import Trial
                from prototypes.kde.rig import fixture_rig
                with fixture_rig() as send:
                    probe.trial = Trial(args.thirst, send)
                    probe.run()
                trial = probe.trial
                trial.disconnect()
                trial.life.tick(1, trial.mind)
                after = (trial.state['activity'] or {}).get('action')
                if trial.contact or after == 'window_seat' or trial.state['world_seconds'] <= 1:
                    raise RuntimeError('life failed to continue independently of body')
                print(f'life: rig closed; current activity={after}', flush=True)
        finally:
            probe.close()
    except Exception as exc:
        print(f"probe stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
