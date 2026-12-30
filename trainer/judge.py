"""Judges the student's moves and gathers every fact the trainer may use."""
from __future__ import annotations

from dataclasses import dataclass

import chess
from chess import Board, Move

from .engine import Engine, Line
from .insight import (THEMES, Mistake, Threat, clause_for, diagnose, drawn, ideas, last_capture_square, plan_for,
                      play_out)
from .openings import Book

BAD = ("inaccuracy", "mistake", "blunder")


@dataclass
class Look:
    """What the trainer knows about a position before the student moves."""
    board: Board
    lines: list[Line]
    threat: Threat | None


async def study(engine: Engine, board: Board, seconds: float = 1.2) -> Look:
    lines = await engine.lines(board, seconds=seconds, count=4)
    threat = await engine.threat(board, lines[0]) if lines else None
    return Look(board, lines, threat)


def teachable(look: Look, trainer: chess.Color) -> Line:
    """Of the moves that are as good as the best one, the easiest to learn from."""
    top = look.lines[0]
    if top.mate is not None:
        return top
    close = [l for l in look.lines if l.mate is None and top.win - l.win <= 1.5]
    def appeal(line: Line) -> float:
        found = ideas(look.board, line.moves[0], trainer, threat=look.threat)
        return (found[0].weight if found else 0) - 6 * (top.win - line.win)
    best = max(close, key=appeal)
    return best if appeal(best) > appeal(top) + 5 else top


def explain(board: Board, line: list[Move], trainer: chess.Color, mate: int | None = None,
            threat: Threat | None = None) -> dict:
    """A move with its purpose in words, for showing and for the coach to talk about."""
    move = line[0]
    found = ideas(board, move, trainer, mate_in=mate if mate and mate > 0 else None, threat=threat, line=line)
    return {
        "san": board.san(move),
        "uci": move.uci(),
        "clause": clause_for(found) or plan_for(board, line) or "is a quiet move",
        "credit": clause_for([i for i in found if i.kind not in ("sacrifice", "draw")], most=1),
        "kind": found[0].kind if found else None,
        "weight": found[0].weight if found else 0,
        "line": _sans(board, line[:5]),
        "line_uci": [m.uci() for m in line[:5]],
    }


def _sans(board: Board, line: list[Move]) -> list[str]:
    b, out = board.copy(stack=False), []
    for mv in line:
        if not b.is_legal(mv):
            break
        out.append(b.san(mv))
        b.push(mv)
    return out


async def judge(engine: Engine, look: Look, move: Move, book: Book) -> tuple[dict, list[Line]]:
    """Returns the facts about one move, plus the engine's lines for the reply."""
    before = look.board
    student, trainer = before.turn, not before.turn
    after = before.copy()
    after.push(move)

    top = look.lines[0]
    best = teachable(look, trainer)
    known = next((l for l in look.lines if l.moves[0] == move), None)
    over = drawn(after)  # Stockfish would play on after a third repetition
    replies = [] if over else await engine.lines(after, seconds=0.6, count=3)

    if after.is_checkmate():
        win_after, mate_after, cp_after = 100.0, 1, None
    elif not replies:  # a draw on the board
        win_after, mate_after, cp_after = 50.0, None, 0
    else:
        r = replies[0]
        win_after = 100 - r.win
        mate_after = -r.mate if r.mate is not None else None
        cp_after = -r.cp if r.cp is not None else None

    is_top = move in (top.moves[0], best.moves[0])
    loss = 0.0 if is_top else max(0.0, top.win - win_after)
    if known and not is_top:  # same search, so a fairer comparison unless the reply uncovered something
        fair = max(0.0, top.win - known.win)
        loss = fair if loss - fair < 10 else loss
    reply_line = replies[0].moves if replies else []
    best_line = best.moves

    # Look twice before calling something a mistake.
    if loss >= 5 and replies:
        pair = await engine.lines(before, seconds=0.8, count=2, only=[top.moves[0], move])
        mine = next((l for l in pair if l.moves[0] == move), None)
        ideal = next((l for l in pair if l.moves[0] == top.moves[0]), None)
        if mine and ideal:
            loss = max(0.0, ideal.win - mine.win)
            win_after, cp_after = mine.win, mine.cp
            if mine.mate is not None:
                mate_after = mine.mate
            if mine.moves[1:2] == reply_line[:1] and len(mine.moves) > len(reply_line):
                reply_line = mine.moves[1:]
            if best is top and len(ideal.moves) > len(best_line):
                best_line = ideal.moves
        reply_line = await _longer(engine, after, reply_line)
        best_line = await _longer(engine, before, best_line)

    mate_for = top.mate if (top.mate or 0) > 0 else None
    mate_kept = bool(mate_after and mate_after > 0)
    mate_against = -mate_after if (mate_after or 0) < 0 and not (top.mate or 0) < 0 else None
    if mate_for and best is not top:
        best, best_line = top, top.moves

    label = _label(loss)
    if mate_for and not mate_kept and mate_for <= 4 and label not in BAD:
        label = "mistake" if mate_for <= 2 else "inaccuracy"
    if mate_against and mate_against <= 3 and not is_top:  # however bad things were already
        label = "blunder" if mate_against == 1 or label == "blunder" else "mistake"
    if label in ("good", "inaccuracy") and not is_top:
        # Winning chances barely move in lopsided games, but dropping a piece still deserves a word.
        a, b = play_out(before, [move] + reply_line), play_out(before, best_line)
        dropped = b.net(student) - a.net(student) if a and b and a.net(student) < 0 else 0
        if dropped >= 3:
            label = "blunder" if dropped >= 5 else "mistake"
    # Having a name does not make a move good, but a gambit gives something up on purpose.
    if book.knows(after) and loss < (10 if "Gambit" in (book.name(after) or "") else 5):
        label = "book"
    elif is_top:
        label = "best"
        second = look.lines[1] if len(look.lines) > 1 else None
        if (second and top.win - second.win >= 12 and before.legal_moves.count() > 5
                and last_capture_square(before) != move.to_square and top.moves[0] == move):
            label = "great"

    facts = {
        "ply": after.ply(),
        "number": f"{before.fullmove_number}{'.' if student else '...'}",
        "san": before.san(move),
        "uci": move.uci(),
        "piece": chess.piece_name(before.piece_type_at(move.from_square)),
        "fen": before.fen(),
        "label": label,
        "loss": round(loss, 1),
        "win": round(win_after, 1),
        "cp": cp_after,
        "mate": mate_after,
        "opening": book.name(after),
        "theme": None, "reason": "", "habit": "",
        "played": explain(before, [move] + reply_line, trainer, mate=mate_after if mate_kept else None, threat=look.threat),
        "reply": explain(after, reply_line, trainer, mate=mate_against) if reply_line else None,
        "best": None, "practice": False,
    }
    if label in BAD:
        theme, reason = diagnose(Mistake(before, move, reply_line, best_line, mate_for=mate_for, mate_kept=mate_kept,
                                         mate_against=mate_against, threat=look.threat, loss=loss))
        if loss >= 10 and reason.startswith("Nothing is lost right away"):  # then the numbers have to show why it matters
            reason += f" Your winning chances drop from {round(min(100, win_after + loss))} to {round(win_after)} percent."
        end = after.copy()
        if reply_line:
            end.push(reply_line[0])
        facts.update(theme=theme, reason=reason, habit=THEMES[theme][1],
                     best=explain(before, best_line, trainer, mate=mate_for, threat=look.threat),
                     practice=label != "inaccuracy" and not end.is_repetition(3))  # a repetition is only wrong because of the moves before it
    return facts, replies


async def _longer(engine: Engine, board: Board, line: list[Move], want: int = 7) -> list[Move]:
    """Stockfish's lines sometimes stop short. This adds the moves that would follow."""
    end = board.copy(stack=False)
    for mv in line:
        end.push(mv)
    if len(line) >= want or end.is_game_over():
        return line
    more = await engine.lines(end, seconds=0.12)
    return line + more[0].moves[:want - len(line)]


def _label(loss: float) -> str:
    if loss >= 15:
        return "blunder"
    if loss >= 10:
        return "mistake"
    if loss >= 5:
        return "inaccuracy"
    return "good"
