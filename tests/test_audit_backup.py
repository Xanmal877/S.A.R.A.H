"""#106: the audit log in the daemon's backups, and who the panel's changes are recorded as."""
import unittest

from modules import audit_log, auto_backup, backup, operator_stop, quiet_hours, restore_drill, usage
from modules.doctor import Env, files
from tests.test_audit_log import Case
from tests.test_panel import PanelCase


class Backups(Case):
    def test_the_daemons_backups_hold_it_and_a_restore_continues_it(self):
        operator_stop.stop("x")
        operator_stop.resume()
        auto_backup.run_once()
        [made] = auto_backup.good(auto_backup.folder())
        saved = (made / audit_log.NAME).read_bytes()
        self.assertEqual(backup.verify_backup(made), [])
        self.assertIn("audit log: 2 lines", restore_drill.run(made)[1])
        operator_stop.stop("after the backup")
        backup.restore_backup(made)
        self.assertTrue(self.log.read_bytes().startswith(saved))
        self.assertEqual(self.events(), ["operator.stop", "operator.resume", "state.restored"])
        self.assertEqual(audit_log.verify(), (None, [], 3))
        self.assertEqual(len(list(self.root.glob("audit.jsonl.before-restore-*"))), 1)

    def test_a_damaged_log_is_loud_but_does_not_end_the_backups(self):
        operator_stop.stop("x")
        operator_stop.resume()
        self.log.write_bytes(self.log.read_bytes().replace(b"operator.stop", b"operator.gone"))
        auto_backup.run_once()
        [made] = auto_backup.good(auto_backup.folder())
        self.assertIn("audit log: NOT INTACT (audit.jsonl line 1: changed)", restore_drill.run(made)[1])
        found = files.audit_chain(Env())
        self.assertEqual(found.level, "problem")


class Who(PanelCase):
    def test_changes_made_in_the_panel_are_the_operators(self):
        self.client.sign_in()
        mine = self.propose("true")
        for action in ("proposal.approve", "proposal.run"):
            offered = self.client.offered("waiting", action)
            self.assertEqual(self.client.do(offered["do"], offered["args"])[0], 200)
        actors = {r["event"]: r["actor"] for r in audit_log.records() if r["subject"] == mine}
        for event in ("proposal.approved", "proposal.started", "proposal.finished"):
            self.assertEqual(actors[event], "operator", event)


class Settings(Case):
    def test_settings_are_recorded_without_their_values(self):
        quiet_hours.add("mon-fri", "22:00", "07:00")
        quiet_hours.clear()
        usage.set_limits({"all_requests": 1234})
        usage.clear_limits()
        self.assertEqual([(r["event"], r["subject"]) for r in audit_log.records()],
                         [("setting.changed", "quiet hours")] * 2 + [("setting.changed", "usage limits")] * 2)
        self.assertNotIn(b"1234", self.log.read_bytes())


if __name__ == "__main__":
    unittest.main()
