"""One spoken conversation: idle, listening, confirming, thinking, speaking.

Everything that touches a device or a model is injected:
  recorder.record(wait_s=None, max_s=None) -> audio, or None if nothing started within wait_s
  transcriber.transcribe(audio) -> Heard
  speaker.speak(text), speaker.stop()
  clock() -> seconds; waker.wait(); think(text) -> reply; stop_all(reason)
  notes.add(kind, text) -> (item, added), notes.remove(id), notes.replace(id, text)
  keys.wait() returns on a key press; quiet() is truthy during quiet hours

While she thinks or speaks the microphone only acts on stop, never mind or the
wake word (commands.interruption).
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
BARGE_S = 3.0
BUSY = (commands.STOP, commands.STOP_ALL, commands.NEVER_MIND)
SPEAKING_TOO = (*BUSY, commands.WAKE)


class Session:
    def __init__(self, recorder, transcriber, speaker, clock, *, think, waker, stop_all, notes,
                 keys=None, quiet=lambda: None, show=print):
        self.recorder, self.transcriber, self.speaker, self.clock = recorder, transcriber, speaker, clock
        self.think, self.waker, self.stop_all, self.show = think, waker, stop_all, show
        self.notes, self.keys, self.quiet = notes, keys, quiet
        self._woken = False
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
        await self._take_utterances()
        self.state = IDLE

    async def _take_utterances(self):
        """One utterance, and another each time she is interrupted by the wake word."""
        while True:
            self._woken = False
            heard = await self._listen()
            if heard:
                await self.handle(heard)
            else:
                self.show("(heard nothing usable)")
            if not self._woken:
                return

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
        elif name != commands.NOTE and commands.asks_approval(heard.text):
            await self._say(NO_APPROVAL)
        elif (heard.doubt or commands.unknown_word(heard.text)) and not await self._confirmed(heard):
            return
        elif name == commands.NOTE:
            await self._note(command)
        else:
            await self._request(heard.text)

    async def _confirmed(self, heard) -> bool:
        """Say what was heard and ask once. Only a yes goes on."""
        await self._say(f'I heard: "{heard.text[:SPOKEN_CHARS]}". Is that right?', listen=False)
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
            await self._say("I did not get an answer, so I dropped it.", prompted=False)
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
        cut = await self._say(f"Saved {command.kind}: {item['text'][:SPOKEN_CHARS]}")
        if cut and cut.name == commands.NEVER_MIND:
            await self._change_note(item["id"], None)
        elif not cut or cut.name == commands.STOP:
            await self._review_note(item["id"])

    async def _ask_words(self, question) -> str:
        """The words said in answer, '' for silence or a command that drops it."""
        await self._say(question, listen=False)
        reply = await self._reply()
        if not reply:
            await self._say("I heard nothing, so I saved nothing.", prompted=False)
            return ""
        command = commands.match(reply.text)
        if command and command.name in (commands.STOP, commands.NEVER_MIND, commands.STOP_ALL):
            if command.name == commands.STOP_ALL:
                await self._stop_everything()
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
        await self._change_note(item_id, None if dropped else new)

    async def _change_note(self, item_id, new):
        """`new` None removes the note."""
        try:
            if new is None:
                self.notes.remove(item_id)
            else:
                self.notes.replace(item_id, new)
        except (OSError, ValueError) as error:
            logger.warning("A voice note was not changed: %s", type(error).__name__)
            await self._say("I could not change it.")
            return
        await self._say("Removed." if new is None else f"Changed to: {new[:SPOKEN_CHARS]}")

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

    async def _say(self, text, *, listen=True, prompted=True):
        """Show and speak `text`; return the command that cut it short, if any.
        Unprompted words stay text during quiet hours."""
        self.show(f"S.A.R.A.H.: {text}")
        if not prompted and self.quiet():
            return None
        self.state = SPEAKING
        speech = asyncio.create_task(self.speaker.speak(text))
        try:
            interrupt = await self._watch(speech, text, SPEAKING_TOO if listen else ())
            if interrupt:
                self.speaker.stop()
            try:
                await speech
            except Exception as error:  # noqa: BLE001 - the text above is still the answer
                self.show(f"(speech failed: {type(error).__name__}; text only)")
        finally:
            speech.cancel()
        if interrupt:
            await self._interrupted(interrupt)
        return interrupt

    async def _interrupted(self, command):
        if command.name == commands.NEVER_MIND:
            self.last = ""
        elif command.name == commands.WAKE:
            self._woken = True
        elif command.name == commands.STOP_ALL:
            await self._stop_everything()

    async def _watch(self, task, saying, accept):
        """Wait for `task`, or for an interruption, which is returned."""
        watchers = []
        if accept:
            watchers.append(asyncio.create_task(self._barge_in(saying, accept)))
        if self.keys:
            watchers.append(asyncio.create_task(self._key()))
        try:
            done, _ = await asyncio.wait([task, *watchers], return_when=asyncio.FIRST_COMPLETED)
            return next((watcher.result() for watcher in watchers if watcher in done), None)
        finally:
            for watcher in watchers:
                watcher.cancel()
            await asyncio.gather(*watchers, return_exceptions=True)

    async def _key(self):
        try:
            await self.keys.wait()
        except Exception as error:  # noqa: BLE001
            logger.warning("Cannot read the keyboard: %s", type(error).__name__)
            await asyncio.Event().wait()
        return commands.Command(commands.STOP)

    async def _barge_in(self, saying, accept):
        self.show("[microphone open: say 'stop' to interrupt]")
        try:
            while True:
                audio = await self.recorder.record(wait_s=BARGE_S, max_s=BARGE_S)
                if audio is not None:
                    heard = await self.transcriber.transcribe(audio)
                    command = commands.interruption(heard.text, saying)
                    if command and command.name in accept:
                        return command
                await asyncio.sleep(0)
        except Exception as error:  # noqa: BLE001
            self.show(f"(I cannot listen for an interruption: {type(error).__name__})")
            await asyncio.Event().wait()
        finally:
            self.show("[microphone closed]")

    async def _stop_everything(self):
        self.speaker.stop()
        await self._say(STOP_QUESTION, listen=False)
        heard = await self._reply()
        if not heard or commands.plain(heard.text) not in STOP_WORDS:
            await self._say("I did not stop anything.", prompted=bool(heard))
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
        task = asyncio.create_task(self.think(text))
        try:
            stopped = await self._watch_thought(task)
            try:
                reply = await task
            except Exception as error:  # noqa: BLE001
                logger.warning("Voice request failed: %s", type(error).__name__)
                await self._say("That request failed.")
                return
        finally:
            task.cancel()
        if commands.NEVER_MIND in stopped:
            self.last = ""
            self.show("(answer dropped)")
            return
        if reply == "":
            return
        self.last = reply
        if stopped:
            self.show(f"S.A.R.A.H.: {reply}")
            return
        await self._say(reply)

    async def _watch_thought(self, task) -> set:
        """What was said while the model worked. The work is not cancelled, only its answer."""
        stopped = set()
        while not task.done():
            interrupt = await self._watch(task, "", BUSY)
            if interrupt:
                stopped.add(interrupt.name)
                self.show(f"(heard: {interrupt.name.replace('_', ' ')})")
                await self._interrupted(interrupt)
                self.state = THINKING
        return stopped
