"""The trainer inside a web page: the same code as on a PC, with Stockfish in a neighbouring worker.

Runs in Pyodide, started by worker.js, which provides the `bridge` module.
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import bridge
from chess.engine import UciProtocol

from trainer.coach import Coach
from trainer.engine import Engine
from trainer.openings import Book
from trainer.profile import Profile
from trainer.session import Session

log = logging.getLogger("trainer")


class Pipe:
    """Looks like a child process to python-chess, but passes lines to and from the Stockfish worker."""
    current: Pipe | None = None

    def __init__(self, protocol: UciProtocol):
        self.protocol, self.code = protocol, None
        Pipe.current = self
        bridge.start_engine()
        protocol.connection_made(self)

    def get_pid(self) -> int:
        return 0

    def get_returncode(self) -> int | None:
        return self.code

    def get_pipe_transport(self, _fd: int) -> Pipe:
        return self

    def write(self, data: bytes) -> None:
        for line in data.decode().splitlines():
            bridge.to_engine(line)

    def heard(self, text: str) -> None:
        self.protocol.pipe_data_received(1, (text.rstrip("\n") + "\n").encode())

    def close(self) -> None:
        self.lost()

    def lost(self) -> None:
        if self.code is None:
            self.code = 1
            bridge.stop_engine()
            self.protocol.connection_lost(None)


class BrowserEngine(Engine):
    async def start(self) -> str:
        self.proto = UciProtocol()
        self.transport = Pipe(self.proto)
        await asyncio.wait_for(self.proto.initialize(), 60)
        await self.proto.configure({"Hash": self.hash_mb})
        return self.proto.id.get("name", "Stockfish")


class NoModel:
    """A language model is too much for a web page, so the coach speaks in its plain notes."""
    status, name = "online", ""


class Online:
    def __init__(self):
        self.tasks: set[asyncio.Task] = set()

    async def start(self, data: str) -> None:
        engine = BrowserEngine("", hash_mb=32)
        await engine.start()
        self.session = Session(engine, Coach(NoModel()), Profile(Path(data) / "progress.db"), Book(), self.send)
        await self.send(self.session.hello())

    async def send(self, message: dict) -> None:
        bridge.to_page(json.dumps(message, ensure_ascii=False))

    def receive(self, text: str) -> None:
        t = asyncio.get_running_loop().create_task(self._handle(json.loads(text)))
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def _handle(self, m: dict) -> None:
        try:
            await self.session.handle(m)
        except Exception:
            log.exception("something went wrong")


app = Online()
