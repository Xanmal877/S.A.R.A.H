"""Luna review AAR-02: the avatar bridge (127.0.0.1, no auth) took any valid
JSON line, and `null`, `[]` or a non-object event raised AttributeError out
of the client handler. Such lines are now dropped; real events still pass."""
import unittest

from modules.avatar.avatar_bridge import AvatarBridge


class AvatarMessages(unittest.TestCase):
    def test_odd_lines_are_dropped_and_events_pass(self):
        events = []
        bridge = AvatarBridge("sarah", port=0, on_event=lambda name, args: events.append((name, args)))
        for line in (b"null", b"[]", b"5", b'"event"', b"{not json", b"\xff\xfe",
                     b'{"type": "event", "name": 5}', b'{"type": "event", "name": "clicked", "args": []}',
                     b'{"type": "event", "name": "clicked", "args": {"x": 1}}'):
            with self.subTest(line=line):
                bridge._handle_line(line)
        self.assertEqual(events, [("clicked", {"x": 1})])


if __name__ == "__main__":
    unittest.main()
