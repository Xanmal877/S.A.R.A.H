import asyncio
import threading


async def stoppable(function, *args):
    """Run a blocking microphone loop off the event loop. `function` gets a last
    argument, a threading.Event; cancelling sets it and waits for the loop to
    end, so the device is closed before anything else happens."""
    stop = threading.Event()
    task = asyncio.ensure_future(asyncio.to_thread(function, *args, stop))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        stop.set()
        await asyncio.wait({task})
        raise
