# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""The shared resume and erase paths must respect a private CLI opening."""
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from modules.evals.sandbox import isolated
from modules.memory import conversation as chat
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID as OWNER


class PrivateOpeningCleanup(unittest.TestCase):
    def setUp(self):
        self.enterContext(isolated(self.enterContext(TemporaryDirectory())))

    def test_interruption_cannot_copy_the_owners_answer_to_shared_voice_recall(self):
        with chat.private_opening_reply():
            chat.save_checkpoint('sarah', OWNER, 'That private sundial?', [], 'answer it', local=True)
        self.assertIsNone(chat.take_checkpoint('sarah', OWNER, local_model=True))
        chat.save_checkpoint('sarah', OWNER, 'ordinary request', [], 'answer it', local=True)
        self.assertEqual(chat.take_checkpoint('sarah', OWNER, local_model=True)['asked'], 'ordinary request')

    def test_selective_erase_removes_expired_words_from_disk_too(self):
        with patch.object(chat, 'now', return_value=100.):
            chat.begin_opening('sarah', 'test')
            chat.record_opening('sarah', 'test', 'private sundial', local=True)
        path = chat._path('sarah')
        self.assertIn('sundial', path.read_text())
        with patch.object(chat, 'now', return_value=401.):
            chat.erase_turns_where('sarah', lambda turn: 'sundial' in turn['reply'])
        self.assertNotIn('sundial', path.read_text())
