import asyncio


class StreamListener:
    """Own accepted streams as well as the listening socket."""

    def __init__(self):
        self._server = None
        self._clients = set()
        self._stopping = False

    async def _handle_client(self, reader, writer):
        if self._stopping:
            writer.close()
            return
        task = asyncio.current_task()
        self._clients.add(task)
        try:
            await self._serve_client(reader, writer)
        finally:
            self._clients.discard(task)
            writer.close()

    async def _serve_client(self, reader, writer):
        raise NotImplementedError

    @property
    def serving(self) -> bool:
        return self._server is not None

    async def stop(self):
        self._stopping = True
        server, self._server = self._server, None
        if server is not None:
            server.close()
        clients = tuple(self._clients)
        for task in clients:
            task.cancel()
        if clients:
            await asyncio.gather(*clients, return_exceptions=True)
        if server is not None:
            await server.wait_closed()
