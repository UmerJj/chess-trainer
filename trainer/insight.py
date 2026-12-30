"""Turns positions and engine lines into plain facts a coach can say out loud.

Everything here is worked out from legal moves on the board or from lines that
Stockfish supplied. Nothing is guessed, so the language model only has to put
these facts into friendly words.

Voice: the trainer is the opponent. The trainer's pieces are "my", the
student's pieces are "your".
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import chess
from chess import BISHOP, KING, KNIGHT, PAWN, QUEEN, ROOK, Board, Move

VALUE = {PAWN: 1, KNIGHT: 3, BISHOP: 3, ROOK: 5, QUEEN: 9, KING: 0}
NAME = {t: chess.piece_name(t) for t in range(1, 7)}
SLIDERS = (BISHOP, ROOK, QUEEN)
CENTRE = {chess.D4, chess.E4, chess.D5, chess.E5}
WIDE_CENTRE = {chess.C4, chess.C5, chess.F4, chess.F5}
DIAGONAL = [(1, 1), (1, -1), (-1, 1), (-1, -1)]
STRAIGHT = [(1, 0), (-1, 0), (0, 1), (0, -1)]
RAYS = {BISHOP: DIAGONAL, ROOK: STRAIGHT, QUEEN: DIAGONAL + STRAIGHT}

# What each kind of mistake is called, and the habit that prevents it.
THEMES = {
    "hanging": ("Leaving pieces loose", "Before you let go of a piece, ask what can take it there."),
    "ignored_threat": ("Missing my threats", "After every move I make, ask what it attacks."),
    "left_guard": ("Moving a defender away", "Before you move a piece, check what it was protecting."),
    "opened_line": ("Opening lines for me", "Before you move a piece, look at what stands behind it."),
    "bad_trade": ("Losing trades", "Before you capture, count who can take back."),
    "allowed_fork": ("Walking into forks", "Watch for squares where one of my pieces could hit two of yours."),
    "allowed_tactic": ("Walking into tactics", "Look at my checks, captures and threats before you settle on a move."),
    "allowed_mate": ("King in danger", "Look at every check I have before you move."),
    "missed_mate": ("Missing checkmates", "When my king is short of squares, look at every check."),
    "missed_capture": ("Missing free material", "Start each turn by looking for anything of mine that is unprotected."),
    "missed_tactic": ("Missing tactics", "Each turn, look at checks, captures and threats first."),
    "calculation": ("Stopping the calculation early", "Follow a forcing line one move further than feels necessary."),
    "king_safety": ("Loosening your king", "Keep your king sheltered and leave the pawns in front of it at home."),
    "development": ("Slow development", "In the opening, bring out a new piece with almost every move."),
    "endgame": ("Endgame technique", "In the endgame, use your king and push your passed pawns."),
    "stalemate": ("Letting me escape by stalemate", "When you are far ahead, check that I still have a legal move."),
    "repetition": ("Repeating won positions", "When you are winning, look for something new instead of repeating moves."),
    "positional": ("Quiet positions", "When nothing is forced, improve your worst placed piece."),
}


# ---------------------------------------------------------------- basics

def win_percent(cp: int | None, mate: int | None) -> float:
    """Chance of winning in percent, using the curve Lichess fitted to real games."""
    if mate is not None:
        return 100.0 if mate > 0 else 0.0
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def phase_of(board: Board) -> str:
    heavy = sum(VALUE[t] * len(board.pieces(t, c)) for t in (KNIGHT, BISHOP, ROOK, QUEEN) for c in chess.COLORS)
    if heavy <= 26:
        return "endgame"
    return "opening" if board.fullmove_number <= 10 else "middlegame"


def with_turn(board: Board, color: chess.Color) -> Board:
    """The same position with `color` to move."""
    b = board.copy(stack=False)
    if b.turn != color:
        b.turn = color
        b.ep_square = None
    return b


def captured_square(board: Board, move: Move) -> int | None:
    if board.is_en_passant(move):
        return chess.square(chess.square_file(move.to_square), chess.square_rank(move.from_square))
    if board.is_castling(move):
        return None
    return move.to_square if board.piece_at(move.to_square) else None


def captured_type(board: Board, move: Move) -> int | None:
    sq = captured_square(board, move)
    return board.piece_type_at(sq) if sq is not None else None


def captures_on(board: Board, sq: int) -> list[Move]:
    """Legal captures onto a square, cheapest capturing piece first."""
    found = []
    for mv in board.generate_legal_captures(chess.BB_ALL, chess.BB_SQUARES[sq]):
        if mv.promotion in (None, QUEEN):
            found.append((VALUE[board.piece_type_at(mv.from_square)] or 100, mv.from_square, mv))
    return [mv for _, _, mv in sorted(found, key=lambda x: x[:2])]


def exchange(board: Board, sq: int) -> int:
    """Material the side to move wins by capturing on `sq`, if it does so sensibly."""
    options = captures_on(board, sq)
    return max(0, capture_gain(board, options[0])) if options else 0


def capture_gain(board: Board, move: Move) -> int:
    """Net material of one move after the best recaptures on its square."""
    victim = captured_type(board, move)
    gain = VALUE[victim] if victim else 0
    if move.promotion:
        gain += VALUE[move.promotion] - VALUE[PAWN]
    board.push(move)
    gain -= exchange(board, move.to_square)
    board.pop()
    return gain


def price_of_return(board: Board, move: Move) -> str:
    """For a capture that seems to give up material: what taking back would cost, or '' if it costs nothing."""
    paid = VALUE[board.piece_type_at(move.from_square)] - VALUE[captured_type(board, move)]
    mover = board.turn
    after = board.copy(stack=False)
    after.push(move)
    already = winnable(after, mover)
    price = ""
    for back in captures_on(after, move.to_square):
        b = after.copy(stack=False)
        b.push(back)
        if any(b.gives_checkmate(mv) for mv in b.legal_moves):
            price = price or "the game"
            continue
        # Only what taking back itself gives away counts, and only if nothing big can be won in return.
        prizes = {sq: g for sq, g in winnable(b, mover).items() if sq not in already and sq != move.to_square}
        sq = max(prizes, key=prizes.get, default=None)
        if sq is None or prizes[sq] <= paid:
            return ""
        c = b.copy(stack=False)
        c.push(captures_on(b, sq)[0])
        if prizes[sq] - max(winnable(c, not mover).values(), default=0) <= paid:
            return ""
        price = price or NAME[b.piece_type_at(sq)]
    return price


def winnable(board: Board, by: chess.Color) -> dict[int, int]:
    """Enemy pieces `by` could win if it were their turn: {square: material won}."""
    b = with_turn(board, by)
    out = {}
    for sq, piece in b.piece_map().items():
        if piece.color != by and piece.piece_type != KING:
            gain = exchange(b, sq)
            if gain > 0:
                out[sq] = gain
    return out


def last_capture_square(board: Board) -> int | None:
    """Where the previous move captured something, or None."""
    if not board.move_stack:
        return None
    b = board.copy(stack=1)
    last = b.pop()
    return last.to_square if last and b.is_capture(last) else None


DRAWS = {  # what the move that ended the game did
    "stalemate": "is stalemate",
    "insufficient material": "leaves too little on the board for a checkmate",
    "repetition": "brings the same position up for the third time",
    "the fifty-move rule": "is the fiftieth in a row without a capture or a pawn move",
}


def drawn(board: Board) -> str | None:
    """By which rule the game has just ended in a draw, or None."""
    if board.is_stalemate():
        return "stalemate"
    if board.is_insufficient_material():
        return "insufficient material"
    if board.is_repetition(3):
        return "repetition"
    if board.halfmove_clock >= 100 and not board.is_checkmate():
        return "the fifty-move rule"
    return None


def is_passed(board: Board, sq: int, color: chess.Color) -> bool:
    file, rank = chess.square_file(sq), chess.square_rank(sq)
    for enemy in board.pieces(PAWN, not color):
        ahead = chess.square_rank(enemy) > rank if color else chess.square_rank(enemy) < rank
        if ahead and abs(chess.square_file(enemy) - file) <= 1:
            return False
    return True


def lines_from(board: Board, sq: int):
    """For a bishop, rook or queen: the first two pieces met along each line."""
    file, rank = chess.square_file(sq), chess.square_rank(sq)
    for df, dr in RAYS.get(board.piece_type_at(sq), []):
        met, f, r = [], file + df, rank + dr
        while 0 <= f < 8 and 0 <= r < 8 and len(met) < 2:
            if board.piece_at(chess.square(f, r)):
                met.append(chess.square(f, r))
            f, r = f + df, r + dr
        if len(met) == 2:
            yield met[0], met[1]


def join(parts: list[str]) -> str:
    if len(parts) < 2:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


# ---------------------------------------------------------------- what a move does

@dataclass
class Idea:
    kind: str
    clause: str  # carries on from the move: "Nf3" + "protects your pawn on e5"
    weight: int
    squares: list[int] = field(default_factory=list)


@dataclass
class Threat:
    """What the opponent would play if the student simply passed."""
    move: Move
    san: str
    mate: bool
    gain: int


def why_loose(board: Board, sq: int, trainer: chess.Color) -> str:
    """Why the piece on `sq` can be won, as a clause."""
    piece = board.piece_at(sq)
    b = with_turn(board, not piece.color)
    takers = captures_on(b, sq)
    if not takers:
        return "it can be taken"
    taker = b.piece_type_at(takers[0].from_square)
    b.push(takers[0])
    protected = bool(captures_on(b, sq))
    whose = "my" if (not piece.color) == trainer else "your"
    theirs = "your" if whose == "my" else "my"
    if not protected:
        guards = list(board.attackers(piece.color, sq))
        if not guards:
            return "nothing protects it"
        if all(board.piece_type_at(g) == KING for g in guards):
            return f"only {theirs} king protects it, and it cannot take back"
        if len(guards) == 1 and board.is_pinned(piece.color, guards[0]):
            return f"the {NAME[board.piece_type_at(guards[0])]} protecting it is pinned"
        return f"{theirs} pieces cannot take back"
    if VALUE[taker] < VALUE[piece.piece_type]:
        back, winner = ("you take back", "I win") if whose == "my" else ("I take back", "you win")
        return f"{whose} {NAME[taker]} can take it, and even if {back}, {winner} a {NAME[piece.piece_type]} for a {NAME[taker]}"
    return "it is attacked more times than it is protected"


def is_trapped(board: Board, sq: int) -> bool:
    """The piece on `sq` is about to be won, and no reply saves it."""
    piece = board.piece_at(sq)
    b = with_turn(board, piece.color)
    if VALUE[piece.piece_type] < 3 or b.is_check() or exchange(with_turn(board, not piece.color), sq) < 2:
        return False
    for mv in list(b.legal_moves):
        if mv.from_square == sq:
            saved = capture_gain(b, mv) > -2
        else:  # protecting it, blocking, or taking the attacker
            b.push(mv)
            saved = exchange(b, sq) < 2
            b.pop()
        if saved:
            return False
    return True


def ideas(board: Board, move: Move, trainer: chess.Color, mate_in: int | None = None,
          threat: Threat | None = None, line: list[Move] | None = None) -> list[Idea]:
    """Everything worth saying about a move, most important first. `line` is how play goes on, starting with the move."""
    mover, other = board.turn, not board.turn
    own, opp = ("my", "your") if mover == trainer else ("your", "my")
    recapture = last_capture_square(board) == move.to_square and board.is_capture(move)
    before = board.copy(stack=False)
    after = board.copy(stack=False)
    after.push(move)
    frm, to = move.from_square, move.to_square
    was, now = before.piece_type_at(frm), after.piece_type_at(to)
    victim, vsq = captured_type(before, move), captured_square(before, move)
    phase = phase_of(before)
    found: list[Idea] = []

    def add(kind, weight, clause, *squares):
        found.append(Idea(kind, clause, weight, list(squares)))

    def thing(sq, on=after):
        p = on.piece_at(sq)
        return f"{own if p.color == mover else opp} {NAME[p.piece_type]}" + (
            "" if p.piece_type in (KING, QUEEN) else f" on {chess.square_name(sq)}")

    if after.is_checkmate():
        return [Idea("mate", "is checkmate", 100, [to])]
    whole = board.copy(stack=board.halfmove_clock + 1)  # as far back as a position can repeat
    whole.push(move)
    if how := drawn(whole):
        return [Idea("draw", f"{DRAWS[how]}, so the game is a draw", 10, [to])]
    if mate_in:
        add("mate_in", 95, f"forces checkmate in {mate_in}", to)

    checks = after.is_check()
    with_check = " with check" if checks else ""
    view = with_turn(after, mover)

    # Captures and promotions
    if move.promotion:
        add("promotes", 80, f"turns {own} pawn into a {NAME[move.promotion]}{with_check}", to)
    if victim:
        gain = capture_gain(before, move)
        what = thing(vsq, before)
        if recapture:
            add("recapture", 46, f"takes back {opp} {NAME[victim]} on {chess.square_name(vsq)}{with_check}", vsq)
        elif gain > 0 and VALUE[was] >= VALUE[victim] and won_back(before, line, gain):
            add("take", 34, f"takes {what}{with_check}", vsq)
        elif gain >= VALUE[victim] and not captures_on(after, to):
            add("free", 40 + 4 * gain, f"takes {what} for free{with_check}", vsq)
        elif gain > 0 and VALUE[was] < VALUE[victim]:
            add("wins", 40 + 4 * gain, f"takes {what} with just a {NAME[was]}{with_check}", vsq)
        elif gain > 0:
            add("wins", 40 + 4 * gain, f"wins {what}{with_check}", vsq)
        elif gain == 0 and (price := price_of_return(before, move)) not in ("", "pawn"):
            them = "you" if opp == "your" else "me"
            add("safe_take", 60, f"takes {what}{with_check}, and taking back would cost {them} "
                + (price if price == "the game" else f"{opp} {price}"), vsq)
        elif gain == 0:
            deal = f"trades {NAME[was]}s" if victim == was else f"trades {own} {NAME[was]} for {what}"
            add("trade", 30 if was == QUEEN else 24, deal + with_check, vsq)
        elif not move.promotion and (price := price_of_return(before, move)):
            them = "you" if opp == "your" else "me"
            add("safe_take", 60, f"takes {what}{with_check}, and taking back would cost {them} "
                + (price if price == "the game" else f"{opp} {price}"), vsq)
        else:
            takers = captures_on(after, to)
            why = f" to drag {opp} king out" if takers and after.piece_type_at(takers[0].from_square) == KING else ""
            add("sacrifice", 44, f"gives up {own} {NAME[was]} for {what}{with_check}{why}", vsq)

    # Double attacks
    def attack_gain(a, t):
        promo = QUEEN if view.piece_type_at(a) == PAWN and chess.square_rank(t) in (0, 7) else None
        mv = Move(a, t, promotion=promo)
        return capture_gain(view, mv) if view.is_legal(mv) else 0

    safe = exchange(after, to) == 0
    hits = []
    for t in after.attacks(to):
        p = after.piece_at(t)
        if p and p.color == other:
            worth = 100 if p.piece_type == KING else attack_gain(to, t)
            if worth > 0:
                hits.append((worth, t))
    hits.sort(reverse=True)
    forked: set[int] = set()
    if safe and len(hits) >= 2 and hits[0][0] >= 3:
        top = [t for _, t in hits[:3]]
        forked = set(top)
        names = join([thing(t) for t in top])
        clause = f"attacks {names} at the same time" if now == QUEEN else f"forks {names}"
        add("fork", 62 + min(hits[1][0], 9), clause, *top)

    # Pins and skewers by the piece that moved
    if now in SLIDERS and not before.is_castling(move):
        for front, behind in lines_from(after, to):
            pf, pb = after.piece_at(front), after.piece_at(behind)
            if pf.color != other or pb.color != other:
                continue
            strikes_back = to in after.attacks(front)
            if pb.piece_type == KING:
                if VALUE[pf.piece_type] >= 3 and not before.is_pinned(other, front):
                    add("pin", 32, f"pins {thing(front)} to {opp} king", front, behind)
            elif VALUE[pb.piece_type] > VALUE[pf.piece_type] >= 3 and VALUE[pb.piece_type] > VALUE[now] \
                    and pf.piece_type != KING and not strikes_back:
                add("pin", 27, f"pins {thing(front)} to {thing(behind)}", front, behind)
            elif safe and (pf.piece_type == KING or (VALUE[pf.piece_type] > VALUE[pb.piece_type]
                                                     and VALUE[pf.piece_type] > VALUE[now])):
                guards = after.attackers(other, behind)
                guards.discard(front)
                if VALUE[pb.piece_type] >= 3 and (VALUE[pb.piece_type] > VALUE[now] or not guards):
                    add("skewer", 58, f"skewers {thing(front)} and {thing(behind)}", front, behind)

    # Attacks uncovered by stepping aside
    if not before.is_castling(move):
        for t_slider in SLIDERS:
            for s in after.pieces(t_slider, mover):
                if s == to:
                    continue
                for t in after.attacks(s) & ~before.attacks(s):
                    p = after.piece_at(t)
                    if not p or p.color != other:
                        continue
                    if p.piece_type == KING:
                        add("discovered", 58, f"uncovers a check from {own} {NAME[t_slider]}", s, t)
                    elif attack_gain(s, t) >= 2:
                        add("discovered", 48 + attack_gain(s, t), f"uncovers an attack from {own} {NAME[t_slider]} on {thing(t)}", s, t)

    # Threatening checkmate next move
    if not checks:
        killer = next((mv for mv in view.legal_moves if view.gives_checkmate(mv)), None)
        if killer:
            add("mate_threat", 72, f"threatens checkmate with {view.san(killer)}", killer.to_square)

    # New threats, trapped pieces, lost defenders
    loose_before, loose_after = winnable(before, mover), winnable(after, mover)
    fresh = {t: g for t, g in loose_after.items() if t not in loose_before and t not in forked}
    for t in sorted(fresh, key=fresh.get, reverse=True)[:1]:
        if is_trapped(after, t) and not is_trapped(before, t):
            add("trap", 52, f"traps {thing(t)}", t)
        elif vsq is not None and vsq in before.attackers(other, t):
            add("guard", 36 + fresh[t], f"leaves {thing(t)} without its defender", t)
        else:
            bare = not after.attackers(other, t) and after.piece_type_at(t) != QUEEN
            add("threat", 26 + 2 * fresh[t], f"attacks {thing(t)}".replace(f" {opp} ", f" {opp} unprotected ", 1) if bare
                else f"attacks {thing(t)}", t)

    # Looking after its own side
    if before.is_check():
        add("answers_check", 16, f"gets {own} king out of check", to)
    elif not checks:
        danger_before, danger_after = winnable(before, other), winnable(after, other)
        if frm in danger_before and to not in danger_after and not victim:
            add("escape", 32 + danger_before[frm], f"moves {own} {NAME[was]} out of danger", to)
        for t, g in sorted(danger_before.items(), key=lambda x: -x[1]):
            p = after.piece_at(t)
            if t != frm and t not in danger_after and p and p.color == mover:
                guards = after.attackers(mover, t)
                fresh = [d for d in guards if d not in before.attackers(mover, t)]
                if to in guards:
                    text = f"protects {thing(t)}"
                elif fresh:
                    text = f"lets {own} {NAME[after.piece_type_at(fresh[0])]} protect {thing(t)}"
                elif any(to in chess.SquareSet.between(a, t) for a in before.attackers(other, t)):
                    text = f"blocks the attack on {thing(t)}"
                else:
                    text = f"takes the pressure off {thing(t)}"
                add("protect", 28 + g, text, t)
                break
        covered = any(i.kind in ("escape", "protect") for i in found)
        if threat and (threat.mate or (threat.gain > 0 and not covered)) and not _still_works(after, threat):
            what = f"the checkmate I was threatening with {threat.san}" if threat.mate else f"my threat of {threat.san}"
            if mover == trainer:
                what = what.replace("I was", "you were").replace("my threat", "your threat")
            add("stops", 60 if threat.mate else 38 + min(threat.gain, 9), f"stops {what}", threat.move.to_square)

    # Good housekeeping
    if before.is_castling(move):
        add("castle", 26, f"brings {own} king to safety and {own} rook into play", to)
    elif was in (KNIGHT, BISHOP) and phase != "endgame" and chess.square_rank(frm) == (0 if mover else 7) \
            and chess.square_file(frm) in ((1, 6) if was == KNIGHT else (2, 5)):
        add("develop", 22, f"brings {own} {NAME[was]} into play", to)
    elif was == PAWN and phase == "opening" and not victim:
        if to in CENTRE:
            add("centre", 22, "takes a share of the centre", to)
        elif to in WIDE_CENTRE:
            add("centre", 15, "fights for the centre", to)
    if was == ROOK and not victim:
        file = chess.square_file(to)
        if file != chess.square_file(frm):
            pawns = [p for p in after.pieces(PAWN, chess.WHITE) | after.pieces(PAWN, chess.BLACK) if chess.square_file(p) == file]
            if not pawns:
                add("file", 18, f"puts {own} rook on the open {chess.FILE_NAMES[file]}-file", to)
            elif all(after.color_at(p) == other for p in pawns):
                add("file", 16, f"puts {own} rook on the half-open {chess.FILE_NAMES[file]}-file", to)
    if was == PAWN and not move.promotion and is_passed(after, to, mover) and phase == "endgame":
        add("passer", 24, f"pushes {own} passed pawn closer to becoming a queen", to)
    if was == KING and phase == "endgame" and not before.is_check():
        middle = lambda s: min(chess.square_distance(s, c) for c in CENTRE)
        if middle(to) < middle(frm):
            add("king_walk", 20, f"brings {own} king towards the middle, where it is strong in an endgame", to)

    if now in (KNIGHT, BISHOP, ROOK, QUEEN) and phase != "endgame" and safe:
        zone = after.attacks(after.king(other))
        if len(after.attacks(to) & zone) >= 2 and len(before.attacks(frm) & zone) < len(after.attacks(to) & zone):
            add("king_attack", 19, f"aims {own} {NAME[now]} at {opp} king", to)
    backed = [t for t in after.attacks(to) if after.color_at(t) == mover and after.piece_type_at(t) != KING
              and t not in before.attacks(frm) and after.is_attacked_by(other, t)]
    if backed and not before.is_castling(move):
        add("support", 12, f"backs up {thing(max(backed, key=lambda s: VALUE[after.piece_type_at(s)]))}", to)
    if was == PAWN and not victim and chess.square_rank(to) == (4 if mover else 3) and phase != "endgame":
        add("space", 11, "gains space", to)

    # Gentle pressure, only when there is nothing sharper to say
    if not forked and not fresh:
        eyed = [t for t in after.attacks(to) if after.color_at(t) == other and after.piece_type_at(t) != KING]
        old = before.attacks(frm)
        eyed = [t for t in eyed if t not in old]
        if eyed:
            t = max(eyed, key=lambda s: VALUE[after.piece_type_at(s)])
            add("pressure", 11 + VALUE[after.piece_type_at(t)], f"puts pressure on {thing(t)}", t)
    if checks and not victim and not move.promotion:
        add("check", 15, f"checks {opp} king", to)

    found.sort(key=lambda i: -i.weight)
    return found


def _still_works(after: Board, threat: Threat) -> bool:
    """Whether a threat seen before a move is still there after it."""
    if not after.is_legal(threat.move):
        return False
    if threat.mate:
        return after.gives_checkmate(threat.move)
    return capture_gain(after, threat.move) > 0


def plan_for(board: Board, line: list[Move]) -> str:
    """For a quiet move: the follow-up the engine has in mind."""
    if len(line) < 3:
        return ""
    b = board.copy(stack=False)
    for mv in line[:2]:
        if not b.is_legal(mv):
            return ""
        b.push(mv)
    return f"gets ready for {b.san(line[2])}" if b.is_legal(line[2]) else ""


def clause_for(found: list[Idea], most: int = 2) -> str:
    """The best one or two ideas as a single clause."""
    picked: list[Idea] = []
    for idea in found:
        if any(set(idea.squares) & set(p.squares) for p in picked):
            continue  # one thing said about a square is enough
        if picked and (idea.weight < 14 or picked[0].weight - idea.weight > 45):
            break
        if picked and idea.kind == "safe_take":  # long enough to stand alone
            continue
        picked.append(idea)
        if len(picked) == most or idea.kind in ("mate", "mate_in", "safe_take"):
            break
    return " and ".join(i.clause for i in picked)


# ---------------------------------------------------------------- where a line ends up

@dataclass
class Outcome:
    """Material lost along a line, counted at the last quiet moment."""
    lost: dict[bool, list[int]]
    gained: dict[bool, int]
    plies: int

    def net(self, side: chess.Color) -> int:
        worth = lambda c: sum(VALUE[t] for t in self.lost[c])
        return worth(not side) - worth(side) + self.gained[side] - self.gained[not side]

    def words(self, side: chess.Color) -> tuple[str, str]:
        """(what `side` lost, what it won) once equal pieces are cancelled out."""
        mine, theirs = sorted(self.lost[side], reverse=True), sorted(self.lost[not side], reverse=True)
        minor = lambda t: KNIGHT if t == BISHOP else t
        for t in list(mine):
            match = next((u for u in theirs if minor(u) == minor(t)), None)
            if match is not None:
                mine.remove(t)
                theirs.remove(match)
        return _count(mine), _count(theirs)


def _count(types: list[int]) -> str:
    numbers = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}
    parts = []
    for t in sorted(set(types), key=lambda x: -VALUE[x]):
        n = types.count(t)
        parts.append(f"a {NAME[t]}" if n == 1 else f"{numbers.get(n, n)} {NAME[t]}s")
    return join(parts)


def play_out(board: Board, line: list[Move], limit: int = 9) -> Outcome | None:
    """Follow a line and count material at the last point where nothing is hanging."""
    b = board.copy(stack=False)
    lost: dict[bool, list[int]] = {True: [], False: []}
    gained = {True: 0, False: 0}
    settled = None
    for n, mv in enumerate(line[:limit], 1):
        if not b.is_legal(mv):
            break
        victim = captured_type(b, mv)
        if victim:
            lost[not b.turn].append(victim)
        if mv.promotion:
            gained[b.turn] += VALUE[mv.promotion] - VALUE[PAWN]
        b.push(mv)
        if b.is_game_over() or (not b.is_check() and not winnable(b, b.turn)):
            settled = Outcome({k: list(v) for k, v in lost.items()}, dict(gained), n)
    return settled


def won_back(board: Board, line: list[Move] | None, gain: int) -> bool:
    """The first move of the line takes something, but the other side gets it back soon after, as in most gambits."""
    end = play_out(board, line) if line and len(line) >= 3 else None
    if not end or end.plies < 3:
        return False
    mover, other = board.turn, not board.turn
    already = winnable(board, other)  # taking these was possible anyway, so it is no price for the capture
    b, anyway = board.copy(stack=False), 0
    for mv in line[:end.plies]:
        if b.turn == other and captured_square(b, mv) in already:
            anyway += VALUE[captured_type(b, mv)]
        b.push(mv)
    return end.net(mover) + anyway < gain


# ---------------------------------------------------------------- why a move was wrong

@dataclass
class Mistake:
    """Everything needed to explain one of the student's moves."""
    before: Board
    move: Move
    reply_line: list[Move]          # the trainer's best answer and what follows
    best_line: list[Move]           # what the student should have played
    mate_for: int | None = None     # the student had mate in n
    mate_kept: bool = False         # and still has one after the move played
    mate_against: int | None = None  # the move allows mate in n
    threat: Threat | None = None
    loss: float = 0.0  # winning chances given away, in percent


def opening_habit(m: Mistake, after: Board, home: list[int]) -> tuple[str, str] | None:
    """A general opening rule that the move breaks. `home` has the student's knights and bishops still on the first rank."""
    before, frm, to = m.before, m.move.from_square, m.move.to_square
    student, kind = before.turn, before.piece_type_at(frm)
    king, moved = before.king(student), NAME[kind]
    if kind == PAWN and (frm, king) == ((chess.F2, chess.E1) if student else (chess.F7, chess.E8)) and not before.is_capture(m.move) \
            and not any(after.color_at(s) == student for s in ((chess.G3, chess.H4) if student else (chess.G6, chess.H5))):
        return "king_safety", "That opens the diagonal to your king while it is still in the middle."
    if kind == QUEEN and len(home) >= 3:
        return "development", f"Your queen is out early while {_n(len(home))} of your knights and bishops are still at home."
    homes = {KNIGHT: (1, 6), BISHOP: (2, 5), QUEEN: (3,)}.get(kind, ())
    if chess.square_rank(to) == (0 if student else 7) and chess.square_file(to) in homes and _moved_before(before, frm):
        return "development", f"That puts your {moved} back where it started, and I get a free move."
    if kind != PAWN and _moved_before(before, frm) and len(home) >= 2 and not before.is_capture(m.move):
        return "development", f"That is another move with the same {moved} while {_n(len(home))} of your knights and bishops are still at home."
    if kind == PAWN and chess.square_file(frm) in (0, 7) and len(home) >= 2:
        return "development", "A pawn move on the edge does not help your pieces come out."
    return None


def diagnose(m: Mistake) -> tuple[str, str]:
    """Returns (theme, reason) for a move that lost ground."""
    before, move = m.before, m.move
    student, trainer = before.turn, not before.turn
    after = before.copy()
    after.push(move)
    frm, to = move.from_square, move.to_square
    kind = before.piece_type_at(frm)
    moved = NAME[kind]
    phase = phase_of(before)
    reply = m.reply_line[0] if m.reply_line else None
    best = m.best_line[0]
    reply_san = after.san(reply) if reply else ""
    best_san = before.san(best)
    piece = lambda b, sq: f"{NAME[b.piece_type_at(sq)]} on {chess.square_name(sq)}"

    played = play_out(before, [move] + m.reply_line)
    ideal = play_out(before, m.best_line)
    net_played = played.net(student) if played else None
    net_best = ideal.net(student) if ideal else None
    losing_material = net_played is None or net_played < 0

    # The game is over, or I can end it
    if how := drawn(after):
        told = "is stalemate: it leaves me without a legal move" if how == "stalemate" else DRAWS[how]
        return how if how in THEMES else "endgame", f"That {told}, so the game is a draw."
    if reply and (answer := ideas(after, reply, trainer)) and answer[0].kind == "draw":
        return "repetition" if "third time" in answer[0].clause else "endgame", f"This lets me play {reply_san}, which {answer[0].clause}."

    # Checkmates first
    if m.mate_against:
        if m.mate_against == 1:
            reason = f"This lets me checkmate you right away with {reply_san}."
        else:
            reason = f"This lets me force checkmate in {m.mate_against} moves, starting with {reply_san}."
        if _boxed_in(after, m.reply_line, student):
            reason += " Your king is stuck behind its own pawns."
        return "allowed_mate", reason
    if m.mate_for and not m.mate_kept:
        if m.mate_for == 1:
            return "missed_mate", f"You had checkmate on the board with {best_san}."
        return "missed_mate", f"You had a forced checkmate in {m.mate_for} moves, starting with {best_san}."

    # Something can simply be taken
    t = captured_square(after, reply) if reply else None
    newly_loose = t is not None and (not before.is_capture(move) if t == to else t not in winnable(before, trainer))
    if t is not None and (losing_material or newly_loose) and capture_gain(after, reply) > 0:
        lost_piece = piece(after, t)
        if t == to:
            taken = captured_type(before, move)
            if taken and VALUE[taken] < VALUE[kind]:
                return "bad_trade", (f"Your {moved} took my {NAME[taken]} on {chess.square_name(to)}, but I can take back, "
                                     f"so I win a {moved} for a {NAME[taken]}.")
            if not taken:
                return "hanging", f"Your {moved} is not safe on {chess.square_name(to)}: {why_loose(after, to, trainer)}."
            return "bad_trade", f"Your {moved} took on {chess.square_name(to)}, but I win back more than you gained."
        if not before.is_check() and t in winnable(before, trainer):
            return "ignored_threat", f"Your {lost_piece} was already under attack, and this move does nothing about it."
        if frm in before.attackers(student, t) and to not in after.attackers(student, t):
            return "left_guard", f"Your {moved} was protecting your {lost_piece}. Now that it has moved, I can take it."
        for s in after.attackers(trainer, t):
            if after.piece_type_at(s) in SLIDERS and s not in before.attackers(trainer, t) and s != to:
                return "opened_line", f"Moving your {moved} opened the line from my {piece(after, s)} to your {lost_piece}."
        return "hanging", f"This leaves your {lost_piece} for me to take: {why_loose(after, t, trainer)}."

    # Or it only looked protected
    if reply and after.is_capture(reply) and losing_material and not reply.promotion and capture_gain(after, reply) <= 0:
        price = price_of_return(after, reply)
        if price and (price != "pawn" or capture_gain(after, reply) < 0):
            return ("hanging" if t == to else "allowed_tactic"), (f"I can take your {piece(after, t)}. It looks protected, but taking back "
                                                                  f"would cost you {price if price == 'the game' else 'your ' + price}.")

    # The answer is a tactic
    if reply:
        for idea in ideas(after, reply, trainer):
            if idea.kind in ("fork", "skewer", "discovered", "trap", "promotes") and losing_material:
                theme = "allowed_fork" if idea.kind == "fork" else "allowed_tactic"
                return theme, f"This lets me play {reply_san}, which {idea.clause}."

    # A chance went by
    did = ideas(before, move, trainer, threat=m.threat)
    same_piece = best.from_square == frm
    lead = next((i for i in ideas(before, best, trainer, threat=m.threat, line=m.best_line)
                 if not any(d.kind == i.kind and (set(d.squares) & set(i.squares) or d.kind == "answers_check" or (d.kind == "escape" and same_piece))
                            for d in did)), None)
    take_back = None
    if lead and lead.kind == "recapture":
        taker = NAME[before.piece_type_at(best.to_square) or PAWN]  # en passant leaves the square itself empty
        take_back = "missed_capture", f"My {taker} had just captured on {chess.square_name(last_capture_square(before))}, and you needed to take it back."
    if net_best is not None and net_best >= 1 and net_best > (net_played or 0):
        if take_back:
            return take_back
        if lead and lead.kind in ("free", "wins"):
            victim = piece(before, captured_square(before, best))
            return "missed_capture", f"You could have won my {victim}."
        if lead and lead.kind in ("fork", "skewer", "discovered", "trap", "safe_take", "pin", "guard", "threat", "promotes"):
            return "missed_tactic", f"You missed a chance: {best_san} {lead.clause}."
        won = ideal.words(student)[1]
        forcing = before.is_capture(best) or before.gives_check(best)
        if won and (forcing or net_best >= 3):
            return "missed_tactic", f"You missed a chance to win {won}, starting with {best_san}."

    # Material goes a few moves later
    if net_played is not None and net_played < 0 and played.plies > 2:
        lost, won = played.words(student)
        if lost:
            shown = before.variation_san([move] + m.reply_line[:played.plies - 1])
            cost = f"you lose {lost}" + (f" and only get {won} back" if won else "")
            return "calculation", f"A few moves later {cost}: {shown}."

    # A threat that was not a simple capture
    if m.threat and reply == m.threat.move:
        return "ignored_threat", f"I was already threatening {m.threat.san}, and this move does not stop it."

    # King safety
    king = before.king(student)
    if phase != "endgame":
        if kind == KING and not before.is_castling(move) and not before.is_check() and before.has_castling_rights(student):
            return "king_safety", "Moving the king gives up your right to castle, so it stays in the middle where I can attack it."
        shelter = (kind == PAWN and abs(chess.square_file(frm) - chess.square_file(king)) <= 1
                   and chess.square_file(king) in (0, 1, 2, 6, 7)
                   and chess.square_distance(frm, king) <= 2)
        if shelter:
            return "king_safety", "That pawn was sheltering your king, and pawns cannot move back."

    # A strong threat went by
    if m.loss >= 10 and lead and lead.kind in ("threat", "guard", "pin"):
        return "missed_tactic", f"You missed a chance: {best_san} {lead.clause}."

    # Something concrete explains a big loss better than a general rule does
    home = [s for t in (KNIGHT, BISHOP) for s in after.pieces(t, student) if chess.square_rank(s) == (0 if student else 7)]
    habit = opening_habit(m, after, home) if phase == "opening" else None
    if habit and m.loss < 10:
        return habit
    if reply and after.is_capture(reply) and capture_gain(after, reply) > 0:
        clause = clause_for(ideas(after, reply, trainer, line=m.reply_line), most=1)
        return ("bad_trade" if reply.to_square == to else "calculation"), \
            f"I can answer with {reply_san}, which {clause}, and you do not get enough in return."
    tactics = ("fork", "skewer", "discovered", "trap", "safe_take")
    answer = [i for i in ideas(after, reply, trainer, line=m.reply_line) if i.weight >= 19] if reply else []
    if answer and answer[0].kind in tactics + ("sacrifice",):
        return ("allowed_fork" if answer[0].kind == "fork" else "allowed_tactic"), f"This lets me play {reply_san}, which {answer[0].clause}."
    if lead and lead.kind in tactics + ("free", "wins"):
        return ("missed_tactic" if lead.kind in tactics else "missed_capture"), f"You missed a chance: {best_san} {lead.clause}."
    if m.loss >= 10 and take_back:
        return take_back
    if m.loss >= 10 and answer and answer[0].kind in ("threat", "guard", "pin", "mate_threat"):
        return "allowed_tactic", f"This lets me play {reply_san}, which {clause_for(answer)}."
    if habit:
        return habit
    quiet = "Nothing is lost right away, but"
    aimless = phase == "opening" and len(home) >= 2 and not any(d.kind in ("develop", "centre", "castle") for d in did)
    if aimless:
        quiet += " it does not bring out a new piece, and"
    if answer:
        return ("endgame" if phase == "endgame" else "development" if aimless else "positional"), \
            f"{quiet} it lets me play {reply_san}, which {answer[0].clause}."
    if phase == "endgame":
        return "endgame", f"{quiet} it wastes time, and in an endgame every move counts."
    return ("development" if aimless else "positional"), f"{quiet} it hands me the easier game."


def _n(n: int) -> str:
    return {1: "one", 2: "two", 3: "three", 4: "four"}.get(n, str(n))


def _moved_before(board: Board, sq: int) -> bool:
    """Whether the piece now on `sq` got there by moving during this game."""
    return any(mv.to_square == sq for mv in board.move_stack)


def _boxed_in(after: Board, line: list[Move], student: chess.Color) -> bool:
    """The line ends in a back-rank mate."""
    b = after.copy(stack=False)
    for mv in line:
        if not b.is_legal(mv):
            return False
        b.push(mv)
    if not b.is_checkmate() or b.turn != student:
        return False
    king = b.king(student)
    rank = 0 if student else 7
    if chess.square_rank(king) != rank:
        return False
    front = [chess.square(f, rank + (1 if student else -1)) for f in range(max(0, chess.square_file(king) - 1), min(7, chess.square_file(king) + 1) + 1)]
    blocked = sum(1 for s in front if b.piece_at(s) == chess.Piece(PAWN, student))
    along = any(b.piece_type_at(s) in (ROOK, QUEEN) and chess.square_rank(s) == rank for s in b.checkers())
    return along and blocked >= 2


# ---------------------------------------------------------------- hints

HINTS = {
    "mate": "My king is in real trouble. Look at every check you have.",
    "mate_in": "My king is in real trouble. Look at every check you have.",
    "promotes": "One of your pawns is very close to something big.",
    "free": "Something of mine is not protected.",
    "wins": "Something of mine is not protected well enough.",
    "safe_take": "Something of mine only looks protected.",
    "take": "There is something you can take.",
    "recapture": "I just took something. Can you take back?",
    "fork": "One of your pieces can attack two things at once.",
    "skewer": "Two of my pieces are standing on the same line.",
    "pin": "Two of my pieces are standing on the same line.",
    "discovered": "One of your pieces is hiding a strong attack behind it.",
    "trap": "One of my pieces is running out of squares.",
    "guard": "One of my pieces depends on a single defender.",
    "threat": "You can attack something of mine that is hard to defend.",
    "stops": "I am threatening something. Find it first, then stop it.",
    "escape": "One of your pieces is in danger.",
    "protect": "One of your pieces is in danger.",
    "castle": "Think about where your king wants to live.",
    "develop": "Which of your pieces is still asleep?",
    "centre": "The middle of the board matters most right now.",
    "file": "Your rooks like open lines.",
    "mate_threat": "You can set up a checkmate threat.",
    "king_attack": "My king is a little short of company. Can you point something at it?",
    "passer": "You have a pawn that wants to run.",
    "king_walk": "Your king can help out now.",
    "answers_check": "You are in check. Which way out leaves you best placed?",
    "draw": "Winning is out of reach here, but you can still save a draw.",
}


def hint_for(found: list[Idea]) -> str:
    for idea in found:
        if idea.kind in HINTS:
            return HINTS[idea.kind]
    return "Nothing is forced here. Which of your pieces is doing the least?"
