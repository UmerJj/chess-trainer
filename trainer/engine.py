"""Stockfish: careful analysis for the trainer, human-sized moves for the opponent."""
from __future__ import annotations

import asyncio
import math
import random
import subprocess
import sys
from dataclasses import dataclass

import chess
import chess.engine
from chess import Board, Move
from chess.engine import Limit

from . import leash
from .insight import Threat, capture_gain, win_percent, with_turn

# Keep the laptop responsive while the engine thinks.
QUIET = (subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS) if sys.platform == "win32" else 0


@dataclass(frozen=True)
class Level:
    name: str
    note: str
    depth: int = 0          # gentle levels: how many half-moves it looks ahead
    looseness: float = 0.0  # and how easily it settles for a worse move
    elo: int = 0            # stronger levels: Stockfish's own rating setting
    easing: float = 0.0     # and how much looser it gets when it is ahead, so that you stay in the game


# Mistakes are always answered with the best move, which makes every level stronger than it looks. The three
# gentle levels were set by letting simulated students play them, so that each step up is a fair one.
LEVELS = [
    Level("First steps", "I miss a lot, and I ease off when I am ahead.", depth=1, looseness=30, easing=3),
    Level("Beginner", "I often drift, and I ease off when I am ahead.", depth=2, looseness=12, easing=1.5),
    Level("Improver", "I see simple tactics and slip now and then.", depth=3, looseness=8.5, easing=1),
    Level("Casual", "About 1320 on Stockfish's scale.", elo=1320),
    Level("Club player", "About 1550 on Stockfish's scale.", elo=1550),
    Level("Strong club", "About 1800 on Stockfish's scale.", elo=1800),
    Level("Expert", "About 2100 on Stockfish's scale.", elo=2100),
    Level("Master", "About 2500 on Stockfish's scale.", elo=2500),
]


@dataclass
class Line:
    """One line from the engine, scored for the side to move."""
    moves: list[Move]
    cp: int | None
    mate: int | None
    depth: int

    @property
    def win(self) -> float:
        return win_percent(self.cp, self.mate)

    @property
    def rank(self) -> float:
        """A single number to compare lines, with mates beyond any score."""
        if self.mate is not None:
            return (100000 - self.mate) if self.mate > 0 else (-100000 - self.mate)
        return self.cp


class Engine:
    def __init__(self, path: str, threads: int = 3, hash_mb: int = 64):
        self.path, self.threads, self.hash_mb = path, threads, hash_mb
        self.pace = 1.0  # tests turn this down to run faster
        self.lock = asyncio.Lock()
        self.proto: chess.engine.UciProtocol | None = None
        self.transport: asyncio.SubprocessTransport | None = None

    async def start(self) -> str:
        self.transport, self.proto = await chess.engine.popen_uci(self.path, creationflags=QUIET)
        leash.hold(self.transport.get_pid())
        await self.proto.configure({"Threads": self.threads, "Hash": self.hash_mb})
        return self.proto.id.get("name", "Stockfish")

    async def stop(self) -> None:
        proto, self.proto = self.proto, None
        if proto:
            try:
                await asyncio.wait_for(proto.quit(), 3)
            except Exception:
                pass
            self.transport.close()

    async def _ask(self, job):
        """One request at a time. If Stockfish ever dies, it is started again and asked once more."""
        async with self.lock:
            try:
                return await job(self.proto)
            except chess.engine.EngineTerminatedError:
                if self.proto is None:  # we are closing
                    raise
                self.transport.close()
                await self.start()
                return await job(self.proto)

    async def lines(self, board: Board, seconds: float | None = None, depth: int | None = None,
                    count: int = 1, only: list[Move] | None = None) -> list[Line]:
        """The best `count` lines, best first, scored for the side to move."""
        if board.is_game_over():
            return []
        if seconds:
            seconds *= self.pace
        infos = await self._ask(lambda sf: sf.analyse(board, Limit(time=seconds, depth=depth), multipv=count, root_moves=only))
        out = []
        for info in infos:
            if info.get("pv") and "score" in info:
                score = info["score"].pov(board.turn)
                out.append(Line(list(info["pv"]), score.score(), score.mate(), info.get("depth", 0)))
        out.sort(key=lambda l: -l.rank)
        return out

    async def threat(self, board: Board, now: Line, seconds: float = 0.2) -> Threat | None:
        """What the other side would do if the side to move simply passed.

        `now` is the best line for the side to move; only a real swing counts.
        """
        if board.is_check() or board.is_game_over():
            return None
        passed = with_turn(board, not board.turn)
        if passed.is_game_over():
            return None
        found = await self.lines(passed, seconds=seconds)
        if not found:
            return None
        line = found[0]
        move = line.moves[0]
        mate = passed.gives_checkmate(move)
        gain = capture_gain(passed, move) if passed.is_capture(move) else 0
        if mate or gain > 0 or line.win - (100 - now.win) >= 15:
            return Threat(move, passed.san(move), mate, gain)
        return None

    async def choose(self, board: Board, level: int) -> Move:
        """A move at the chosen strength."""
        lv = LEVELS[level - 1]
        if lv.elo:
            strength = {"UCI_LimitStrength": True, "UCI_Elo": lv.elo}
            return (await self._ask(lambda sf: sf.play(board, Limit(time=0.35 * self.pace), options=strength))).move
        options = await self.lines(board, depth=lv.depth, count=board.legal_moves.count())
        best = options[0]
        if best.mate == 1 and level > 1:
            return best.moves[0]

        def cost(line: Line) -> float:
            # Winning chances flatten out in lopsided positions, so plain material still counts a little.
            gap = min(12.0, (best.rank - line.rank) / 100) if best.mate is None and line.mate is None else 12.0
            return (best.win - line.win) + gap

        looseness = lv.looseness * (1 + lv.easing * max(0.0, best.win - 55) / 15)
        weights = [math.exp(-cost(l) / looseness) for l in options]
        return random.choices(options, weights)[0].moves[0]
