"""There is one of her: the chat answers from her current mind and writes no needs or drives (#182)."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from modules.hive import config as hive_config
from modules.inner_world import daemon
from modules.inner_world.config import inner_world_enabled
from modules.memory import conversation
from modules.reflection import initiative
from modules.soul import attended, feelings, persistence
from modules.soul.mental_state.mental_state import MentalState


class OneSarah(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(folder), "SARAH_STATE_DIR": str(folder / ".sarah")}))
        self.enterContext(patch.object(attended, "inner_world_enabled", lambda: False))
        self.daemon = self.mind()
        persistence.save_mental_state(self.daemon)
        self.chat = self.mind()
        self.agent = SimpleNamespace(character_id="sarah", soul=SimpleNamespace(mental_state=self.chat))

    def mind(self):
        result = MentalState()
        result.startup(False, persistence.load_mental_state())
        return result

    def on_disk(self):
        return json.loads(Path(persistence._state_path("sarah")).read_text(encoding="utf-8"))

    def live(self):
        self.daemon.needs.fatigue, self.daemon.drives.purpose = 0.93, 0.11

    def assert_both(self):
        attended.message(self.agent)
        for mind in (self.daemon, self.chat):
            self.assertEqual([row["feeling"] for row in mind.feelings], ["hurt"])
            self.assertEqual((mind.needs.fatigue, mind.drives.purpose), (0.93, 0.11))
        self.assertEqual([row["feeling"] for row in self.on_disk()["feelings"]], ["hurt"])
        self.assertEqual(self.on_disk()["needs"]["fatigue"], 0.93)

    def test_a_feeling_left_in_the_chat_then_the_daemon_saves(self):
        self.live()
        feelings.keep(self.chat, "a harsh word", "hurt")
        persistence.save_mental_state(self.daemon)
        self.assert_both()

    def test_the_daemon_saves_then_a_feeling_is_left_in_the_chat(self):
        self.live()
        persistence.save_mental_state(self.daemon)
        feelings.keep(self.chat, "a harsh word", "hurt")
        persistence.save_mental_state(self.daemon)
        self.assert_both()

    def test_the_chats_next_answer_has_what_the_daemon_lived_through(self):
        attended.message(self.agent)
        before = self.chat.get_summary()
        self.live()
        self.daemon.needs.sanity = 0.2
        persistence.save_mental_state(self.daemon)
        attended.message(self.agent)
        self.assertEqual(self.chat.needs.fatigue, 0.93)
        self.assertNotEqual(self.chat.get_summary(), before)

    def test_the_chat_writes_no_needs_or_drives(self):
        saved = self.on_disk()
        self.chat.needs.fatigue, self.chat.drives.purpose = 0.99, 0.99
        attended.message(self.agent)
        feelings.keep(self.chat, "a harsh word", "hurt")
        self.assertEqual({k: v for k, v in self.on_disk().items() if k != "feelings"}, saved)

    def test_with_nothing_saved_a_feeling_writes_only_itself(self):
        os.remove(persistence._state_path("sarah"))
        feelings.keep(self.chat, "a harsh word", "hurt")
        self.assertEqual(list(self.on_disk()), ["feelings"])

    def test_an_old_save_does_not_change_who_she_is(self):
        who = self.chat.mbti.to_dict(), self.chat.enneagram.to_dict()
        self.daemon.mbti.nature, self.daemon.enneagram.type, self.daemon.needs.fatigue = 97, "HELPER", 0.93
        persistence.save_mental_state(self.daemon)
        attended.message(self.agent)
        self.assertEqual((self.chat.mbti.to_dict(), self.chat.enneagram.to_dict()), who)
        self.assertEqual(self.chat.needs.fatigue, 0.93)

    def test_an_unreadable_file_is_left_alone(self):
        path = Path(persistence._state_path("sarah"))
        path.write_text("{broken", encoding="utf-8")
        attended.message(self.agent)
        self.assertEqual(path.read_text(encoding="utf-8"), "{broken")


class HerLifeIsOn(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(folder), "SARAH_STATE_DIR": str(folder / ".sarah")}))
        self.path = folder / "hive_config.json"
        self.enterContext(patch.object(hive_config, "CONFIG_PATH", str(self.path)))

    def enabled(self, text=None):
        if text is not None:
            self.path.write_text(text, encoding="utf-8")
        return inner_world_enabled()

    def test_on_when_nothing_is_configured(self):
        self.assertTrue(self.enabled())
        for text in ("{}", '{"inner_world": {}}', '{"inner_world": {"enabled": true}}'):
            self.assertTrue(self.enabled(text), text)

    def test_off_when_he_says_so_or_it_cannot_be_understood(self):
        for text in ('{"inner_world": {"enabled": false}}', "{broken", "[]", '{"inner_world": null}',
                     '{"inner_world": true}', '{"inner_world": {"enabled": "yes"}}'):
            self.assertFalse(self.enabled(text), text)

    def test_it_switches_on_nothing_else(self):
        section = hive_config.load_config().get("inner_world")
        self.assertFalse(conversation.owner_opening_granted(section))
        world = daemon.start("sarah")
        agent = SimpleNamespace(character_id="sarah", inner_world=world, isProcessingState=False)
        self.assertIsNotNone(world)
        self.assertIsNone(world._session)
        self.assertIsNone(initiative.choose(agent))
        self.assertIsNone(conversation.take_owner_cli_opening("sarah", "local:operator", model_route="local"))


if __name__ == "__main__":
    unittest.main()
