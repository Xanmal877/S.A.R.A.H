import unittest

from modules.system.shell import shell


class ShellLogging(unittest.TestCase):
    def test_commands_run_without_logging_their_arguments(self):
        with self.assertLogs('SystemShell', 'INFO') as logs:
            self.assertEqual(shell.run_command('printf %s private-value'), 'private-value')
            self.assertEqual(shell.run_argv(['printf', '%s', 'private-value']), 'private-value')
        self.assertEqual(len(logs.output), 2)
        self.assertNotIn('private-value', str(logs.output))
