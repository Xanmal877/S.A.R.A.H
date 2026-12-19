import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.soul.identity_state import get_identity_state


class IdentityOwner(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        self.sarah = get_identity_state('sarah')
        self.sarah.add_interest('only Sarah')
        self.path = Path(self.sarah.storage_path)
        self.tama = get_identity_state('tama')
        self.other = Path(self.tama.storage_path)
        self.other.parent.mkdir()

    def test_file_alias_is_refused_before_read_or_edit_even_on_cached_handle(self):
        before = self.path.read_bytes()
        for kind in ('symbolic', 'hard'):
            if kind == 'symbolic':
                self.other.symlink_to(self.path)
            else:
                self.other.hardlink_to(self.path)
            for handle in (self.tama, get_identity_state('tama')):
                with self.subTest(kind=kind, op='read'), self.assertRaises((OSError, ValueError)):
                    handle.to_dict(require_persisted=True)
                with self.subTest(kind=kind, op='edit'), self.assertRaises((OSError, ValueError)):
                    handle.add_interest('redirected')
            self.other.unlink()
        self.assertEqual(self.path.read_bytes(), before)

    def test_misplaced_record_rejected_and_legacy_owner_bound_at_next_real_write(self):
        self.other.write_text(json.dumps({'character_id': 'sarah', 'interests': ['private']}))
        with self.assertRaises(ValueError):
            self.tama.to_dict()
        with self.assertRaises(ValueError):
            self.tama.add_interest('overwrite')
        self.other.write_text(json.dumps({'interests': ['legacy'], 'revision': 7}))
        before = self.other.read_bytes()
        self.assertEqual(self.tama.interests, ['legacy'])
        self.tama.add_interest('legacy')
        self.assertEqual(self.other.read_bytes(), before)
        self.tama.add_interest('new')
        saved = json.loads(self.other.read_bytes())
        self.assertEqual((saved['character_id'], saved['revision']), ('tama', 8))
        self.assertEqual(saved['interests'], ['legacy', 'new'])
