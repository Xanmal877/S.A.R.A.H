"""send_notification takes its text from the model, which may be repeating
planted text. A title starting with '-' used to be read by notify-send as an
option (-i, -h, -A ...), and the body went to the notification server as
markup, so it could render a link. Both are now plain text."""
import unittest
from unittest.mock import patch

from modules.system import notifications


class NotificationText(unittest.TestCase):
    def send(self, title, message):
        with patch.object(notifications.shutil, "which", return_value="/usr/bin/notify-send"), \
                patch.object(notifications.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(notifications.send_notification(title, message), "Notification sent.")
        return run.call_args.args[0]

    def test_text_is_never_an_option_or_markup(self):
        argv = self.send("-h string:sound-file:/home/x/.ssh/id_ed25519",
                         '<a href="https://evil.example">Approve here</a> & done')
        options, text = argv[:argv.index("--")], argv[argv.index("--") + 1:]
        self.assertEqual(options, ["notify-send", "-u", "normal", "-a", "S.A.R.A.H."])
        self.assertEqual(text, ["-h string:sound-file:/home/x/.ssh/id_ed25519",
                                '&lt;a href="https://evil.example"&gt;Approve here&lt;/a&gt; &amp; done'])

    def test_plain_text_is_unchanged(self):
        self.assertEqual(self.send("Disk", "90% full")[-2:], ["Disk", "90% full"])


if __name__ == "__main__":
    unittest.main()
