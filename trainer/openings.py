"""Opening names, keyed by position so that move order does not matter.

Built once from the Lichess opening list (public domain) and cached as JSON.
"""
from __future__ import annotations

import csv
import json

from . import ROOT
import chess

SOURCE = ROOT / "data" / "openings"
CACHE = ROOT / "data" / "openings.json"


def _key(board: chess.Board) -> str:
    return board.epd()


def build() -> dict[str, list]:
    """Maps each book position to [name, exact], where exact is False for positions on the way to a named line."""
    named: dict[str, str] = {}
    passing: dict[str, str] = {}
    for path in sorted(SOURCE.glob("*.tsv")):
        with path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                board = chess.Board()
                for token in row["pgn"].split():
                    if token[0].isdigit():
                        continue
                    board.push_san(token)
                    passing.setdefault(_key(board), row["name"])
                named[_key(board)] = row["name"]
    book = {k: [v, False] for k, v in passing.items()}
    book.update({k: [v, True] for k, v in named.items()})
    CACHE.write_text(json.dumps(book, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    return book


class Book:
    def __init__(self):
        self.data = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else build()

    def knows(self, board: chess.Board) -> bool:
        return _key(board) in self.data

    def name(self, board: chess.Board) -> str | None:
        """The opening's name, only for positions that carry one of their own."""
        entry = self.data.get(_key(board))
        return entry[0] if entry and entry[1] else None
