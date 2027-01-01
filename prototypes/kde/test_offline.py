"""Offline fixture for issue #174 (stdlib + Node.js; no compositor, GTK or bus).

Do not modify this verification file without owner approval.
"""

import json
import os
from pathlib import Path
import subprocess
import unittest

from protocol import Attachment, MARKER_ROWS, decode_event

NODE_FIXTURE = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[1], 'utf8');
const needle = 'window.resourceClass !== probeConfig.fixture) return;';
assert(source.includes(needle), 'class-filter fault plant no longer matches');
const script = process.env.KDE_PROBE_PLANT_CLASS === '1'
    ? source.replace(needle, 'false) return;') : source;

function signal() {
    const subscribers = new Set();
    return {
        connect: f => subscribers.add(f),
        disconnect: f => subscribers.delete(f),
        emit: x => [...subscribers].forEach(f => f(x)),
        count: () => subscribers.size,
    };
}
const fixture = 'org.sarah.KdeFixture.run' + 'a'.repeat(32);
const workspace = {windowAdded: signal(), windowRemoved: signal(),
    windowList() { throw Error('must not enumerate existing windows'); }};
const events = [];
let now = 2000;
const context = {workspace, Date: {now: () => now}, callDBus: (dest, path, iface, method, raw) => {
    assert.deepEqual([dest, path, iface, method],
        [':1.7', '/org/sarah/KdeProbe', 'org.sarah.KdeProbe', 'Event']);
    events.push(JSON.parse(raw));
}};
vm.runInNewContext(script, context);
assert.equal(events.length, 0, 'script must not do anything without opt-in config');
assert.equal(workspace.windowAdded.count(), 0);
context.probeConfig = {destination: ':1.7', fixture, deadline: 3000};
vm.runInNewContext(script, context);
assert.deepEqual(events.splice(0), [{event: 'ready'}]);

function makeWindow(resourceClass, normalWindow = true) {
    return {resourceClass, normalWindow, minimized: false,
        frameGeometry: {x: 20, y: 80, width: 321, height: 200},
        frameGeometryChanged: signal(), minimizedChanged: signal(), windowClassChanged: signal(),
        get caption() { throw Error('must not touch title'); },
        get pid() { throw Error('must not touch PID'); },
        get internalId() { throw Error('must not touch KWin IDs'); }};
}
const decoy = makeWindow(fixture + '0');
Object.defineProperty(decoy, 'frameGeometry', {
    get() { throw Error('must not read unrelated window geometry'); },
});
workspace.windowAdded.emit(decoy);
workspace.windowAdded.emit(makeWindow(fixture, false));
assert.deepEqual(events.splice(0), []);
assert.equal(decoy.frameGeometryChanged.count(), 0);

const target = makeWindow(fixture);
workspace.windowAdded.emit(target);
workspace.windowRemoved.emit(decoy);
target.frameGeometryChanged.emit(); // Identical geometry: no duplicate.
target.frameGeometry.x = 60.5;
target.frameGeometryChanged.emit();
target.minimized = true;
target.minimizedChanged.emit();
target.frameGeometry.x = 100;
target.frameGeometryChanged.emit(); // No hidden geometry.
target.minimized = false;
target.minimizedChanged.emit();
workspace.windowRemoved.emit(target);
assert.deepEqual(events.splice(0), [
    {event: 'frame', id: 1, rect: [20, 80, 321, 200]},
    {event: 'frame', id: 1, rect: [60.5, 80, 321, 200]},
    {event: 'hidden', id: 1},
    {event: 'frame', id: 1, rect: [100, 80, 321, 200]},
    {event: 'lost', id: 1},
]);
assert.equal(target.frameGeometryChanged.count(), 0);
assert.equal(target.minimizedChanged.count(), 0);

const next = makeWindow(fixture);
workspace.windowAdded.emit(next);
next.resourceClass = 'unrelated';
next.windowClassChanged.emit();
workspace.windowRemoved.emit(next);
assert.deepEqual(events.splice(0), [
    {event: 'frame', id: 2, rect: [20, 80, 321, 200]}, {event: 'lost', id: 2},
]);
now = 3000;
workspace.windowAdded.emit(makeWindow(fixture));
assert.deepEqual(events, [], 'no geometry after the deadline');
"""


class OfflineFixture(unittest.TestCase):
    def test_kwin_script_in_a_synthetic_workspace(self):
        script = Path(__file__).with_name("track.js")
        result = subprocess.run(["node", "-e", NODE_FIXTURE, str(script)], env=os.environ,
                                check=False, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_sender_and_payload_rejection(self):
        frame = {"event": "frame", "id": 1, "rect": [20, 80, 321, 200]}
        self.assertIsNone(decode_event(":1.8", ":1.7", json.dumps(frame)))
        self.assertIsNone(decode_event("org.kde.KWin", "org.kde.KWin", json.dumps(frame)))
        self.assertIsNone(decode_event(":1.7", None, json.dumps(frame)))
        self.assertIsNotNone(decode_event(":1.7", ":1.7", json.dumps(frame)))
        invalid = [
            dict(frame, caption="secret"), dict(frame, id=True), dict(frame, id=0),
            dict(frame, rect=[float("nan"), 80, 321, 200]), dict(frame, rect=[1, 2, 3, 0]),
            dict(frame, rect=[0, 0, "1", 100]), dict(frame, rect=[0, 0, 99999, 100]),
            dict(frame, rect=[0, 0, 1]), dict(frame, event="hidden"),
        ]
        for payload in [*(json.dumps(value) for value in invalid), "[", " " * 257]:
            with self.subTest(payload=payload):
                self.assertIsNone(decode_event(":1.7", ":1.7", payload))

    def test_top_edge_follow_detach_minimize_restore_and_loss(self):
        attachment = Attachment()

        def update(kind, target=1, rect=None):
            event = {"event": kind, "id": target}
            if rect is not None:
                event["rect"] = rect
            attachment.update(decode_event(":1.7", ":1.7", json.dumps(event)))

        update("frame", rect=[20, 80, 321, 200])
        self.assertIsNone(attachment.position(1024, 768))
        attachment.selected = attachment.target
        self.assertEqual(attachment.position(1024, 768), (160, 80))
        update("frame", rect=[50, 210, 321, 200])
        self.assertEqual(attachment.position(1024, 768), (190, 210))
        update("hidden")
        self.assertIsNone(attachment.position(1024, 768))
        update("frame", rect=[50, 210, 321, 200])
        self.assertEqual(attachment.position(1024, 768), (190, 210))
        attachment.selected = None
        self.assertIsNone(attachment.position(1024, 768))
        attachment.selected = attachment.target
        update("frame", rect=[50, -1, 321, 200])
        self.assertIsNone(attachment.position(1024, 768))
        update("lost")
        self.assertIsNone(attachment.selected)
        update("frame", 2, [20, 80, 321, 200])
        self.assertIsNone(attachment.position(1024, 768))

    def test_marker_region_has_transparent_corners(self):
        pixels = {(x, y) for left, y, width, _ in MARKER_ROWS for x in range(left, left + width)}
        self.assertIn((20, 10), pixels)
        self.assertIn((0, 10), pixels)
        self.assertIn((40, 10), pixels)
        for corner in ((0, 0), (40, 0), (0, 20), (40, 20)):
            self.assertNotIn(corner, pixels)
        self.assertEqual(pixels, {(40 - x, 20 - y) for x, y in pixels})


if __name__ == "__main__":
    unittest.main()
