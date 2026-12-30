"""One student at one board: the training game, and practice from past mistakes."""
from __future__ import annotations

import asyncio
import random
from typing import Awaitable, Callable

import chess
import chess.pgn

from .coach import Coach, comment_points, review_points
from .engine import LEVELS, Engine
from .insight import THEMES, drawn, hint_for, ideas, phase_of
from .judge import BAD, Look, explain, judge, study, teachable
from .openings import Book
from .profile import Profile, word

STOP_ON = {"mistakes": ("mistake", "blunder"), "blunders": ("blunder",), "never": ()}
COLOUR = {chess.WHITE: "white", chess.BLACK: "black"}
# Good moves worth remembering after the game. The checkmate itself is left out: the result already tells it.
TELLING = ("free", "wins", "safe_take", "fork", "skewer", "discovered", "trap", "mate_in", "mate_threat", "promotes")
Send = Callable[[dict], Awaitable[None]]


def legal_map(board: chess.Board) -> dict[str, list[str]]:
    """{from square: [to squares]}, with promotions listed once."""
    out: dict[str, list[str]] = {}
    for mv in board.legal_moves:
        to = chess.square_name(mv.to_square)
        targets = out.setdefault(chess.square_name(mv.from_square), [])
        if to not in targets:
            targets.append(to)
    return out


def why_drawn(how: str, stuck: str) -> str:
    """What the rule means. `stuck`: who has to move, "I" or "you"."""
    return {"stalemate": f"{stuck} had no legal move and {'was' if stuck == 'I' else 'were'} not in check",
            "insufficient material": "neither of us had enough left to give checkmate",
            "repetition": "the same position came up three times", "the fifty-move rule": "fifty moves went by without a capture or a pawn move"}[how]


class Session:
    def __init__(self, engine: Engine, coach: Coach, profile: Profile, book: Book, send: Send):
        self.engine, self.coach, self.profile, self.book, self.send = engine, coach, profile, book, send
        self.prefs = {"name": "", "colour": "white", "level": 2, "stop_on": "mistakes", **(profile.get("prefs") or {})}
        self.token = 0
        self.look: asyncio.Task[Look] | None = None
        self.talk: asyncio.Task | None = None
        self.practice = Practice(self)
        self._clear()
        self._reopen()

    async def handle(self, m: dict) -> None:
        """Does what the page asks for."""
        match m.get("do"):
            case "new_game": await self.new_game(m)
            case "move": await self.play(str(m["uci"]))
            case "take_back": await self.take_back()
            case "play_on": await self.play_on()
            case "hint": await self.give_hint()
            case "resign": await self.resign()
            case "progress": await self.send({"t": "progress", **self.profile.progress()})
            case "practice_next": await self.practice.next()
            case "practice_move": await self.practice.attempt(str(m["uci"]))
            case "practice_show": await self.practice.show()

    def _clear(self) -> None:
        self.board = chess.Board()
        self.you = chess.WHITE
        self.status = "idle"
        self.cards: list[dict] = []
        self.wins: dict[int, float] = {}  # the student's winning chances after each half-move
        self.hint = {"stage": 0, "text": "", "from": None, "to": None}
        self.opening = None
        self.result = None
        self.game_id = 0

    # ---------------------------------------------------------------- an unfinished game survives closing the program

    def _save(self) -> None:
        if self.status in ("idle", "over"):
            self.profile.set("game", None)
        elif self.status in ("your_turn", "paused") and self.board.move_stack:
            self.profile.set("game", {"moves": [m.uci() for m in self.board.move_stack], "you": COLOUR[self.you], "cards": self.cards,
                                      "wins": self.wins, "opening": self.opening, "game_id": self.game_id})

    def _reopen(self) -> None:
        saved = self.profile.get("game")
        if not saved:
            return
        for uci in saved["moves"]:
            self.board.push_uci(uci)
        self.you = chess.WHITE if saved["you"] == "white" else chess.BLACK
        self.cards, self.opening, self.game_id = saved["cards"], saved["opening"], saved["game_id"]
        for card in self.cards:
            card["say"]["done"] = True
        if self.board.turn != self.you:  # it was waiting for "take it back" or "play on"
            self.board.pop()
            self._drop(self.cards[-1])
        self.wins = {int(n): w for n, w in saved["wins"].items() if int(n) <= self.board.ply()}
        self.status = "your_turn"
        self._study()

    # ---------------------------------------------------------------- what the page sees

    def state(self) -> dict:
        b = self.board
        replay, moves = chess.Board(), []
        by_ply = {c["ply"]: c for c in self.cards if not c["taken_back"]}
        for mv in b.move_stack:
            san = replay.san(mv)
            replay.push(mv)
            card = by_ply.get(replay.ply())
            moves.append({"san": san, "uci": mv.uci(), "fen": replay.fen(), "label": card and card["label"], "card": card and card["id"]})
        return {
            "t": "state", "status": self.status, "fen": b.fen(), "you": COLOUR[self.you], "turn": COLOUR[b.turn],
            "level": self.prefs["level"], "level_name": LEVELS[self.prefs["level"] - 1].name,
            "check": chess.square_name(b.king(b.turn)) if b.is_check() else None,
            "legal": legal_map(b) if self.status == "your_turn" else {},
            "moves": moves, "wins": [self.wins.get(n) for n in range(b.ply() + 1)], "opening": self.opening, "hint": self.hint, "result": self.result,
        }

    async def push(self) -> None:
        self._save()
        await self.send(self.state())

    async def _show(self, card: dict) -> None:
        await self.send({"t": "card", "card": card})

    def hello(self) -> dict:
        """Everything a page needs when it connects."""
        return {
            "t": "hello", "prefs": self.prefs, "focus": self.profile.focus(), "due": self.profile.due_count(),
            "levels": [{"name": l.name, "note": l.note} for l in LEVELS],
            "coach": self.coach.model.status, "model": self.coach.model.name, "cards": self.cards, "state": self.state(),
        }

    # ---------------------------------------------------------------- playing

    def _interrupt(self) -> int:
        """Anything still in flight for the old position gives up."""
        self.token += 1
        if self.talk:
            self.talk.cancel()
        return self.token

    def _study(self) -> None:
        if self.look:
            self.look.cancel()
        self.look = asyncio.create_task(study(self.engine, self.board.copy()))  # a copy: the next move may come at once

    def close(self) -> None:
        for task in (self.look, self.talk, self.practice.look):
            if task:
                task.cancel()

    async def new_game(self, prefs: dict) -> None:
        token = self._interrupt()
        level = prefs.get("level", self.prefs["level"])
        self.prefs.update(
            name=str(prefs.get("name", self.prefs["name"])).strip()[:24],
            colour=prefs["colour"] if prefs.get("colour") in ("white", "black", "random") else self.prefs["colour"],
            level=min(len(LEVELS), max(1, int(level))),
            stop_on=prefs["stop_on"] if prefs.get("stop_on") in STOP_ON else self.prefs["stop_on"])
        self.profile.set("prefs", self.prefs)
        self._clear()
        colour = self.prefs["colour"]
        self.you = chess.WHITE if colour == "white" else chess.BLACK if colour == "black" else random.choice(chess.COLORS)
        self.game_id = self.profile.start_game(COLOUR[self.you], self.prefs["level"])
        await self.send({"t": "cards", "cards": []})
        if self.you == chess.WHITE:
            self.status = "your_turn"
            self._study()
            await self.push()
        else:
            self.status = "my_turn"
            await self.push()
            await self._answer(None, [], token)

    async def play(self, uci: str) -> None:
        if self.status != "your_turn":
            return
        try:
            move = self.board.parse_uci(uci)
        except ValueError:
            await self.push()
            return
        token = self._interrupt()
        hinted = self.hint["stage"]
        self.hint = {"stage": 0, "text": "", "from": None, "to": None}
        phase = phase_of(self.board)
        look_task = self.look
        self.board.push(move)
        self.status = "checking"
        await self.push()

        look = await look_task
        facts, replies = await judge(self.engine, look, move, self.book)
        if token != self.token:
            return
        if hinted >= 2 and facts["label"] == "great":
            facts["label"] = "best"
        move_id = self.profile.add_move(self.game_id, facts, phase)
        note = self.profile.note(self.game_id, facts)
        card = {**facts, "id": move_id, "note": note, "answer": None, "choice": False, "taken_back": False,
                "say": {"text": "", "by": None, "done": True}, "looks": None}
        self.cards.append(card)
        self.wins[self.board.ply() - 1] = round(look.lines[0].win, 1)
        self.wins[self.board.ply()] = facts["win"]
        self.opening = facts["opening"] or self.opening
        self._kept = look, replies

        over = self.board.is_checkmate() or drawn(self.board)
        pause = not over and facts["label"] in STOP_ON[self.prefs["stop_on"]]
        talk = not over and (facts["label"] in BAD or facts["label"] == "great" or bool(note))
        card["say"]["done"] = not talk
        card["choice"] = pause
        await self._show(card)
        if talk:
            self.talk = asyncio.create_task(self._comment(card))
        if over:
            await self._finish()
        elif pause:
            self.status = "paused"
            await self.push()
        else:
            await self._answer(card, replies, token)

    async def _comment(self, card: dict) -> None:
        async def emit(text: str, done: bool) -> None:
            card["say"] = {"text": text, "by": card["say"]["by"], "done": done}
            await self.send({"t": "say", "id": card["id"], **card["say"]})
        try:
            text, by = await self.coach.comment(card, card["note"], emit)
            card["say"] = {"text": text, "by": by, "done": True}
            self._save()
        except asyncio.CancelledError:  # the game has moved on
            text = card["say"]["text"]
            card["say"] = {"text": self.coach.finish(text, comment_points(card, card["note"])[1]), "by": "model" if text else "notes", "done": True}
            raise
        finally:
            await self.send({"t": "say", "id": card["id"], **card["say"]})

    async def _answer(self, card: dict | None, replies: list, token: int) -> None:
        """The trainer's move. After a mistake it is always the counter that was announced."""
        self.status = "my_turn"
        await self.push()
        if card and card["label"] in BAD and replies:
            move = replies[0].moves[0]
        else:
            move = await self.engine.choose(self.board, self.prefs["level"])
        if token != self.token:
            return
        known = next((l.moves for l in replies if l.moves[0] == move), [move])
        told = explain(self.board, known, not self.you)
        self.board.push(move)
        self.opening = self.book.name(self.board) or self.opening
        if card:
            card["answer"], card["choice"] = told, False
            await self._show(card)
        if self.board.is_checkmate() or drawn(self.board):
            await self._finish()
            return
        self.status = "your_turn"
        self._study()
        await self.push()
        look = await self.look  # fills in the winning chances once known
        if token == self.token and look.lines:
            self.wins[self.board.ply()] = round(look.lines[0].win, 1)
            await self.push()

    async def play_on(self) -> None:
        if self.status == "paused":
            self.token += 1  # the coach may finish talking while the game continues
            await self._answer(self.cards[-1], self._kept[1], self.token)

    async def take_back(self) -> None:
        if self.status == "paused":
            self.token += 1  # the coach may finish talking
            self.board.pop()
            self._drop(self.cards[-1])
            self.look = asyncio.get_running_loop().create_future()  # the position was studied already
            self.look.set_result(self._kept[0])
        elif self.status == "your_turn" and self.board.ply() >= 2:
            self.token += 1  # the coach may finish talking
            self.board.pop()
            self.board.pop()
            live = [c for c in self.cards if not c["taken_back"]]
            if live:
                self._drop(live[-1])
            self._study()
        else:
            return
        self.hint = {"stage": 0, "text": "", "from": None, "to": None}
        self.wins = {n: w for n, w in self.wins.items() if n <= self.board.ply()}
        self.status = "your_turn"
        if self.cards:
            await self._show(self.cards[-1])
        await self.push()

    def _drop(self, card: dict) -> None:
        card["taken_back"], card["choice"] = True, False
        self.profile.mark_taken_back(card["id"])

    async def give_hint(self) -> None:
        if self.status != "your_turn":
            return
        token = self.token
        look = await self.look
        if token != self.token or not look.lines:
            return
        best = teachable(look, not self.you)
        move = best.moves[0]
        stage = min(3, self.hint["stage"] + 1)
        mate = best.mate if (best.mate or 0) > 0 else None
        if stage == 1:
            text = hint_for(ideas(look.board, move, not self.you, mate_in=mate, threat=look.threat, line=best.moves))
        elif stage == 2:
            text = f"Look at your {chess.piece_name(look.board.piece_type_at(move.from_square))} on {chess.square_name(move.from_square)}."
        else:
            told = explain(look.board, best.moves, not self.you, mate=mate, threat=look.threat)
            text = f"{told['san']} {told['clause']}".strip() + "."
        self.hint = {"stage": stage, "text": text,
                     "from": chess.square_name(move.from_square) if stage >= 2 else None,
                     "to": chess.square_name(move.to_square) if stage >= 3 else None}
        await self.push()

    async def resign(self) -> None:
        if self.status in ("your_turn", "paused", "my_turn", "checking") and self.board.ply() > 0:
            await self._finish(resigned=True)

    # ---------------------------------------------------------------- after the game

    async def _finish(self, resigned: bool = False) -> None:
        self._interrupt()  # the review matters more now than a comment still being written
        b = self.board
        side = "White" if self.you else "Black"
        count = (b.ply() + 1) // 2
        if resigned:
            result, how = "loss", "resignation"
            line = f"You resigned on move {count}, playing {side}."
        elif b.is_checkmate():
            won = b.turn != self.you
            result, how = ("win" if won else "loss"), "checkmate"
            line = f"You {'won' if won else 'lost'} by checkmate, playing {side}, in {count} moves."
        else:
            result, how = "draw", drawn(b)
            line = f"You drew by {how}, playing {side}, in {count} moves: {why_drawn(how, 'you' if b.turn == self.you else 'I')}."
        accuracy = self.profile.accuracy(self.game_id)
        earlier = [g["accuracy"] for g in self.profile.progress()["games"][:5] if g["accuracy"] is not None]
        self.profile.finish_game(self.game_id, result, how, accuracy, len([c for c in self.cards if not c["taken_back"]]), self._pgn(result))

        tries = list({c["ply"]: c for c in reversed(self.cards)}.values())  # first tries only, like the accuracy
        counts = {k: sum(1 for c in tries if c["label"] == k) for k in BAD}
        counts["good"] = len(tries) - sum(counts.values())
        costly = sorted((c for c in self.cards if c["label"] in ("mistake", "blunder")), key=lambda c: -c["loss"])[:3]
        themes: dict[str, int] = {}
        for c in self.cards:
            if c["label"] in ("mistake", "blunder") and c["theme"]:
                themes[c["theme"]] = themes.get(c["theme"], 0) + 1
        top = max(themes, key=lambda t: (themes[t], t == costly[0]["theme"])) if themes else None  # on a tie, the one that cost most
        highs = [c for c in self.cards if not c["taken_back"] and (c["label"] == "great" or (c["label"] == "best" and c["played"]["kind"] in TELLING))]
        high = max(highs, key=lambda c: c["played"].get("weight", 0) + 20 * (c["label"] == "great"), default=None)
        review = {
            "result_line": line, "result": result, "how": how, "accuracy": accuracy,
            "average": round(sum(earlier) / len(earlier), 1) if len(earlier) >= 2 else None, "average_games": word(len(earlier)),
            "counts": counts, "taken_back": sum(1 for c in self.cards if c["taken_back"]),
            "high": {"san": high["san"], "clause": high["played"]["clause"], "card": high["id"],
                     "only": high["label"] == "great"} if high and high["played"]["clause"] else None,
            "top_level": self.prefs["level"] == len(LEVELS),
            "moments": [{"card": c["id"], "move": (c["ply"] + 1) // 2, "san": c["san"], "label": c["label"], "reason": c["reason"]} for c in costly],
            "problem": f"{THEMES[top][0].lower()}, {'twice' if themes[top] == 2 else word(themes[top]) + ' times'} this game" if top and themes[top] > 1 else "",
            "habit": THEMES[top][1] if top else "",
            "say": {"text": "", "by": None, "done": False},
        }
        self.result = review
        self.status = "over"
        await self.push()
        self.talk = asyncio.create_task(self._review(review))

    async def _review(self, review: dict) -> None:
        async def emit(text: str, done: bool) -> None:
            review["say"] = {"text": text, "by": review["say"]["by"], "done": done}
            await self.send({"t": "review_say", **review["say"]})
        game_id = self.game_id
        try:
            text, by = await self.coach.review(review, emit)
        except asyncio.CancelledError:  # a new game has begun
            self.profile.save_review(game_id, self.coach.finish(review["say"]["text"], review_points(review)[1]))
            raise
        review["say"] = {"text": text, "by": by, "done": True}
        self.profile.save_review(game_id, text)
        await self.send({"t": "review_say", **review["say"]})
        await self.send({"t": "due", "due": self.profile.due_count()})

    def _pgn(self, result: str) -> str:
        game = chess.pgn.Game.from_board(self.board)
        me = f"Trainer ({LEVELS[self.prefs['level'] - 1].name})"
        you = self.prefs["name"] or "You"
        game.headers["Event"] = "Training game"
        game.headers["White"], game.headers["Black"] = (you, me) if self.you else (me, you)
        game.headers["Result"] = {"draw": "1/2-1/2", "win": "1-0" if self.you else "0-1", "loss": "0-1" if self.you else "1-0"}[result]
        return str(game)


class Practice:
    """Positions where the student went wrong before, to be solved again."""

    def __init__(self, session: Session):
        self.s = session
        self.item: dict | None = None
        self.look: asyncio.Task[Look] | None = None
        self.seen: list[int] = []
        self.busy = False

    async def _tell(self, **more) -> None:
        if not self.item:
            await self.s.send({"t": "practice", "status": "empty", "due": self.s.profile.due_count()})
            return
        b = chess.Board(self.item["fen"])
        await self.s.send({
            "t": "practice", "status": self.status, "fen": b.fen(), "you": COLOUR[b.turn], "legal": legal_map(b) if self.status == "try" else {},
            "check": chess.square_name(b.king(b.turn)) if b.is_check() else None, "played": self.item["san"], "played_uci": self.item["uci"],
            "when": self.item["started"][:10], "due": self.s.profile.due_count(), **more})

    async def next(self) -> None:
        self.item = self.s.profile.next_practice(self.seen)
        if not self.item and self.seen:
            self.seen = []
        self.tries = 0
        self.status = "try"
        if self.item:
            self.look = asyncio.create_task(study(self.s.engine, chess.Board(self.item["fen"])))
        await self._tell()

    async def attempt(self, uci: str) -> None:
        if not self.item or self.status != "try" or self.busy:
            return
        b = chess.Board(self.item["fen"])
        try:
            move = b.parse_uci(uci)
        except ValueError:
            return
        self.busy = True
        item = self.item
        try:
            look = await self.look
            facts, _ = await judge(self.s.engine, look, move, self.s.book)
        finally:
            self.busy = False
        if item is not self.item:
            return
        b.push(move)
        if facts["label"] in BAD:
            self.tries += 1
            await self._tell(tried={"san": facts["san"], "uci": uci, "fen": b.fen(), "good": False, "reason": facts["reason"],
                                    "reply": facts["reply"], "tries": self.tries})
            return
        self.s.profile.practised(item["id"], self.tries == 0)
        self.seen.append(item["id"])
        self.status = "solved"
        await self._tell(tried={"san": facts["san"], "uci": uci, "fen": b.fen(), "good": True, "clause": facts["played"]["clause"],
                                "tries": self.tries})

    async def show(self) -> None:
        if not self.item or self.status != "try":
            return
        look = await self.look
        trainer = not look.board.turn
        best = teachable(look, trainer)
        mate = best.mate if (best.mate or 0) > 0 else None
        self.s.profile.practised(self.item["id"], False)
        self.seen.append(self.item["id"])
        self.status = "shown"
        await self._tell(best=explain(look.board, best.moves, trainer, mate=mate, threat=look.threat))
