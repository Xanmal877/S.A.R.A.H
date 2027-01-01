# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""Drive TextToSpeech.speak with disposable WAVs and a fake player, never a device."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from modules.audio import private_audio
from modules.audio.tts import TextToSpeech


class FakePlayer:
    def __init__(self, status):
        self.status = status
        self.killed = False
        self.waited = False

    def poll(self):
        return self.status

    def kill(self):
        self.killed = True
        self.status = -9

    def wait(self):
        self.waited = True
        return self.status


def synthesize(_text, wav):
    wav.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
    wav.writeframes(b'\x00\x00')


class PlaybackReceipt(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.wav = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'speech.wav'
        self.enterContext(patch.object(private_audio, 'sweep'))
        self.enterContext(patch.object(private_audio, 'new_file', return_value=str(self.wav)))
        self.allowed = self.enterContext(patch('modules.audio.tts.quiet_hours.may_speak', return_value=True))
        with patch('modules.audio.tts.shutil.which', return_value='/fake/player'):
            self.tts = TextToSpeech()
        self.synth = Mock(side_effect=synthesize)
        self.voice = self.enterContext(patch.object(self.tts, '_load_voice',
                                                    return_value=Mock(synthesize_wav=self.synth)))
        self.spawn = self.enterContext(patch('modules.audio.tts.subprocess.Popen'))

    async def test_zero_exit_reports_playback_and_reaps_player(self):
        player = FakePlayer(0)
        self.spawn.return_value = player
        self.assertIs(await self.tts.speak('An opening.'), True)
        self.synth.assert_called_once()
        self.assertEqual(self.spawn.call_args.args[0], [self.tts.player, str(self.wav)])
        self.assertTrue(player.waited)
        self.assertFalse(player.killed)
        self.assertFalse(self.wav.exists())

    async def test_failed_or_unavailable_audio_never_reports_playback(self):
        player = FakePlayer(1)
        self.spawn.return_value = player
        self.assertIs(await self.tts.speak('Nonzero exit.'), False)
        self.assertTrue(player.waited)
        self.spawn.side_effect = OSError('fake player failed to start')
        self.assertIs(await self.tts.speak('Spawn failure.'), False)
        self.spawn.reset_mock(side_effect=True)
        working_voice = self.voice.return_value
        self.voice.return_value = None
        self.assertIs(await self.tts.speak('Missing voice.'), False)
        self.voice.return_value = working_voice
        self.tts.player = None
        self.assertIs(await self.tts.speak('Missing player.'), False)
        self.allowed.return_value = False
        self.assertIs(await self.tts.speak('Quiet hours.'), False)
        self.spawn.assert_not_called()
        self.assertFalse(self.wav.exists())

    async def test_stop_beats_zero_exit(self):
        player = FakePlayer(0)

        def completed_during_stop():
            self.tts.stop()
            return 0

        player.poll = completed_during_stop
        self.spawn.return_value = player
        self.assertIs(await self.tts.speak('Stopped.'), False)
        self.spawn.assert_called_once()
        self.assertTrue(player.waited)
        self.assertFalse(self.wav.exists())

    async def test_time_limit_never_reports_even_a_zero_exit(self):
        for status in (None, 0):
            with self.subTest(exit_status=status):
                player = FakePlayer(status)
                self.spawn.return_value = player
                with patch('modules.audio.tts.PLAYBACK_LIMIT_S', 0):
                    self.assertIs(await self.tts.speak('Out of time.'), False)
                self.assertTrue(player.waited)
                self.assertEqual(player.killed, status is None)
                self.assertFalse(self.wav.exists())
