"""Space or Enter interrupts her, whatever the microphone can or cannot hear."""
import asyncio
import os
import sys
import termios
import tty

KEYS = (b" ", b"\n", b"\r")


class KeyPress:
    def __init__(self, stream=None):
        self.stream = stream or sys.stdin

    async def wait(self):
        """Return on a key press; never, when there is no terminal to read."""
        if not self.stream.isatty():
            await asyncio.Event().wait()
        fd, loop = self.stream.fileno(), asyncio.get_running_loop()
        saved = termios.tcgetattr(fd)
        pressed = loop.create_future()

        def read():
            if os.read(fd, 1) in KEYS and not pressed.done():
                pressed.set_result(None)

        try:
            tty.setcbreak(fd)
            loop.add_reader(fd, read)
            await pressed
        finally:
            loop.remove_reader(fd)
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
