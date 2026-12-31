"""One spoken conversation: idle, listening, confirming, thinking, speaking.

Everything that touches a device or a model is injected:
  recorder.record(wait_s=None, max_s=None) -> audio, or None if nothing started within wait_s
  transcriber.transcribe(audio) -> Heard
  speaker.speak(text), speaker.stop()
  clock() -> seconds; waker.wait(); think(text) -> reply; stop_all(reason)
  notes.add(kind, text) -> (item, added), notes.remove(id), notes.replace(id, text)
"""
import asyncio
import logging

from modules.audio import commands

logger = logging.getLogger("Voice")

IDLE, LISTENING, CONFIRMING, THINKING, SPEAKING = "idle", "listening", "confirming", "thinking", "speaking"
REPLY_WINDOW_S = 8.0
STOP_WORDS = ("confirm stop", "yes stop everything")
STOP_QUESTION = ("Say 'confirm stop' to stop everything. "
                 "Only the command line or the panel can resume.")
STOPPED = "Everything is stopped. Only the command line or the panel can resume."
NO_APPROVAL = "I cannot approve anything by voice. Use the panel or the command line."
NOTE_QUESTION = "What should I write down?"
SPOKEN_CHARS = 200


class Session:
    def __init__(self, recorder, transcriber, speaker, clock, *, think, waker, stop_all, notes, show=print):
        self.recorder, self.transcriber, self.speaker, self.clock = recorder, transcriber, speaker, clock
        self.think, self.waker, self.stop_all, self.show = think, waker, stop_all, show
        self.notes = notes
        self.state = IDLE
        self.last = ""
        self.mic_failed = False

    async def run_once(self):
        """Wait for the wake word, then take one utterance."""
        self.state, self.mic_failed = IDLE, False
        self.show("[microphone open: waiting for the wake word]")
        try:
            await self.waker.wait()
        except Exception as error:  # noqa: BLE001 - a device failure must not end the program
            self._mic_broke(error)
            return
        finally:
            self.show("[microphone closed]")
        heard = await self._listen()
        if heard:
            await self.handle(heard)
        else:
            self.show("(heard nothing usable)")
        self.state = IDLE

    async def handle(self, heard):
        self.show(f"You: {heard.text}")
        command = commands.match(heard.text)
        name = command.name if command else ""
        if name == commands.STOP:
            self.speaker.stop()
        elif name == commands.STOP_ALL:
            await self._stop_everything()
        elif name == commands.NEVER_MIND:
            self.last = ""
            await self._say("Okay.")
        elif name == commands.REPEAT:
            await self._say(self.last or "I have nothing to repeat.")
        elif commands.asks_approval(heard.text):
            await self._say(NO_APPROVAL)
        elif (heard.doubt or commands.unknown_word(heard.text)) and not await self._confirmed(heard):
            return
        elif name == commands.NOTE:
            await self._note(command)
        else:
            await self._request(heard.text)

    async def _confirmed(self, heard) -> bool:
        """Say what was heard and ask once. Only a yes goes on."""
        await self._say(f'I heard: "{heard.text[:SPOKEN_CHARS]}". Is that right?')
        reply = await self._reply()
        said = commands.plain(reply.text) if reply else ""
        if said in commands.YES:
            return True
        command = commands.match(reply.text) if reply else None
        if command and command.name == commands.STOP_ALL:
            await self._stop_everything()
        elif reply:
            await self._say("Okay, I dropped it.")
        else:
            await self._say("I did not get an answer, so I dropped it.")
        return False

    async def _note(self, command):
        text = command.rest or await self._ask_words(NOTE_QUESTION)
        if not text:
            return
        try:
            item, added = self.notes.add(command.kind, text)
        except (OSError, ValueError) as error:
            logger.warning("A voice note was not saved: %s", type(error).__name__)
            await self._say("I could not save that.")
            return
        if not added:
            await self._say("That is already in your inbox.")
            return
        await self._say(f"Saved {command.kind}: {item['text'][:SPOKEN_CHARS]}")
        await self._review_note(item["id"])

    async def _ask_words(self, question) -> str:
        """The words said in answer, '' for silence or a command that drops it."""
        await self._say(question)
        reply = await self._reply()
        if not reply:
            await self._say("I heard nothing, so I saved nothing.")
            return ""
        command = commands.match(reply.text)
        if command and command.name in (commands.STOP, commands.NEVER_MIND, commands.STOP_ALL):
            if command.name == commands.STOP_ALL:
                await self._stop_everything()
            return ""
        if commands.asks_approval(reply.text):
            await self._say(NO_APPROVAL)
            return ""
        return reply.text

    async def _review_note(self, item_id):
        """For a short while "no" removes the note and "change that" records it again."""
        reply = await self._reply()
        if not reply:
            return
        command = commands.match(reply.text)
        new = commands.rewording(reply.text)
        dropped = commands.plain(reply.text) in commands.NO or (
            command and command.name == commands.NEVER_MIND)
        if not dropped and new is None:
            await self.handle(reply)
            return
        if not dropped:
            new = new or await self._ask_words("Say it again.")
            if not new:
                return
        try:
            if dropped:
                self.notes.remove(item_id)
            else:
                self.notes.replace(item_id, new)
        except (OSError, ValueError) as error:
            logger.warning("A voice note was not changed: %s", type(error).__name__)
            await self._say("I could not change it.")
            return
        await self._say("Removed." if dropped else f"Changed to: {new[:SPOKEN_CHARS]}")

    def _mic_broke(self, error):
        self.mic_failed = True
        self.show(f"The microphone failed ({type(error).__name__}).")

    async def _listen(self, wait_s=None, state=LISTENING):
        self.state = state
        self.show("[microphone open: listening]")
        try:
            audio = await self.recorder.record(wait_s=wait_s)
        except Exception as error:  # noqa: BLE001
            self._mic_broke(error)
            return None
        finally:
            self.show("[microphone closed]")
        if audio is None:
            return None
        try:
            heard = await self.transcriber.transcribe(audio)
        except Exception as error:  # noqa: BLE001
            self.show(f"I could not make out the audio ({type(error).__name__}).")
            return None
        return heard if heard.text.strip() else None

    async def _reply(self):
        """The next utterance that starts within the reply window, or None."""
        deadline = self.clock() + REPLY_WINDOW_S
        while (left := deadline - self.clock()) > 0 and not self.mic_failed:
            if heard := await self._listen(left, CONFIRMING):
                return heard
        return None

    async def _say(self, text):
        self.show(f"S.A.R.A.H.: {text}")
        self.state = SPEAKING
        try:
            await self.speaker.speak(text)
        except Exception as error:  # noqa: BLE001 - the text above is still the answer
            self.show(f"(speech failed: {type(error).__name__}; text only)")

    async def _stop_everything(self):
        self.speaker.stop()
        await self._say(STOP_QUESTION)
        heard = await self._reply()
        if not heard or commands.plain(heard.text) not in STOP_WORDS:
            await self._say("I did not stop anything.")
            return
        try:
            self.stop_all("said 'stop everything' by voice")
        except (OSError, ValueError, RuntimeError) as error:
            logger.warning("The stop could not be recorded: %s", type(error).__name__)
            await self._say("I could not record the stop. Use the command line.")
            return
        await self._say(STOPPED)

    async def _request(self, text):
        self.state = THINKING
        try:
            reply = await self.think(text)
        except Exception as error:  # noqa: BLE001
            logger.warning("Voice request failed: %s", type(error).__name__)
            await self._say("That request failed.")
            return
        self.last = reply
        await self._say(reply)
