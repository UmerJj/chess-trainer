"""The trainer's voice.

The chess facts come from Stockfish and the board (see insight.py). They are
written down as short points, and the local model says those points in its own
words. A small model slips now and then: it swaps "my" and "your", or praises
something that was never good. So every sentence is checked against the points
before the student sees it. If it fails, the same point is made in plain words
instead. Without the model, the plain words are all there is.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Awaitable, Callable

if TYPE_CHECKING:  # the online version has no language model
    from .llm import LocalModel

BAD = ("inaccuracy", "mistake", "blunder")
ONLY = ", and no other move came close"  # what makes a find great
VERDICT = {"great": "a great find", "inaccuracy": "an inaccuracy", "mistake": "a mistake", "blunder": "a blunder"}
PATIENCE = 25  # seconds to wait for the next good sentence before the plain notes step in
HURRY = 12     # the same when the last answer was too slow already
Emit = Callable[[str, bool], Awaitable[None]]

VOICE = """You are the voice of a friendly chess coach who plays against the student. "I" and "my" mean the coach. "You" and "your" mean the student.
You get notes about the student's last move, or about a whole game. Tell them to the student in your own warm, simple words.
Start with credit if the notes give a reason for it. Then say what went wrong, and end with the habit to work on.
Write two or three short sentences about a move, and three or four about a game. Say only what is in the notes. Never add moves, pieces, reasons, praise or advice of your own."""

EXAMPLES = [
    ("""The move Qh5 was an inaccuracy.
- Good for: it attacks my unprotected pawn on e5.
- Problem: Your queen is out early while four of your knights and bishops are still at home.
- Habit: In the opening, bring out a new piece with almost every move.""",
     "I see the idea: Qh5 attacks my unprotected pawn on e5. But your queen is out there alone while four of your knights and bishops are still at home. "
     "In the opening, try to bring out a new piece with almost every move."),
    ("""The move Bd3 was a blunder.
- Problem: Your knight on e5 was already under attack, and this move does nothing about it.
- History: The same problem, missing my threats, cost you in three of your last five games.
- Habit: After every move I make, ask what it attacks.""",
     "Your knight on e5 was already under attack, and Bd3 left it there for me. "
     "This has cost you in three of your last five games, so let's fix it together: after every move I make, ask what it attacks."),
    ("""The move Nxc7+ was a great find.
- Good for: it forks my king and my rook on a8, and no other move came close.
- History: Missing tactics cost you three times in your recent games, and this time you got it right.""",
     "What a find! Nxc7+ forks my king and my rook on a8, and no other move came close. "
     "Missing tactics cost you three times in your recent games, and this time you got it right."),
    ("""The move Rad1 was a mistake.
- Good for: it puts your rook on the open d-file.
- Problem: You missed a chance: Bxh7+ takes my pawn on h7 for free with check.
- Habit: Start each turn by looking for anything of mine that is unprotected.""",
     "Putting your rook on the open d-file makes sense, but you walked past a gift: Bxh7+ takes my pawn on h7 for free with check. "
     "Start each turn by looking for anything of mine that is unprotected."),
    ("""The game is over.
- Best moment: Nxe5 takes my pawn on e5 for free.
- Costliest moment: Bg5 on move 14. Your bishop is not safe on g5: nothing protects it.
- Most common problem: leaving pieces loose, twice this game.
- Habit for next game: Before you let go of a piece, ask what can take it there.""",
     "I liked Nxe5, which takes my pawn on e5 for free. The moment that cost you most was Bg5 on move 14, because nothing protected your bishop there. "
     "Leaving pieces loose happened twice this game, so take one habit into the next one: before you let go of a piece, ask what can take it there."),
    ("""The game is over.
- Costliest moment: Kh7 on move 21. You missed a chance: Nf3+ forks my king and my queen on d2.
- Habit for next game: Each turn, look at checks, captures and threats first.""",
     "The chance that got away was on move 21: instead of Kh7, Nf3+ forks my king and my queen on d2. "
     "In the next game, look at checks, captures and threats first on each turn."),
    ("""The game is over.
- Best moment: Rxd2 takes my queen on d2 for free.
- Next game: There was no big mistake, so try a stronger level.""",
     "Rxd2 was your best moment, because it takes my queen on d2 for free. There was no big mistake this time, so try a stronger level in the next game."),
]


# ---------------------------------------------------------------- what there is to say

@dataclass
class Point:
    """One thing the coach wants to say."""
    note: str              # how the model gets it
    plain: str = ""        # how to say it without the model; empty when the page shows it anyway
    must: bool = False     # said in plain words if the model leaves it out
    about: str = ""        # the words that show a sentence is about this
    mark: str = ""         # or a pattern that gives it away at once
    exact: bool = False    # a sentence about this has to contain the mark
    said: bool = False

    def in_sentence(self, sentence: str) -> float:
        """How much of this point a sentence tells, from 0 to 1."""
        if self.mark and re.search(self.mark, sentence):
            return 1.0
        return told(self.about, stems(sentence))


def brief_of(headline: str, points: list[Point]) -> str:
    return "\n".join([headline] + [f"- {p.note}" for p in points])


def move_mark(san: str) -> str:
    """Finds a move by its name, or as "knight on f3"."""
    name = rf"(?<![\w-]){re.escape(san.rstrip('+#'))}(?![\w-])"
    squares = re.findall(r"[a-h][1-8]", san)
    return name + (rf"|\b[Yy]our {LETTER.get(san[0], 'pawn')} (?:on|to) {squares[-1]}\b" if squares else "")


def comment_points(facts: dict, history: str) -> tuple[str, list[Point]]:
    san, bad = facts["san"], facts["label"] in BAD
    points = []
    credit = (facts["played"].get("credit") or "") if bad else facts["played"]["clause"]
    if credit:
        only = ONLY if facts["label"] == "great" else ""
        points.append(Point(f"Good for: it {credit}{only}.", f"I see your idea: {san} {credit}." if bad else "", about=credit))
    if bad:
        problem = short(facts["reason"])
        points.append(Point(f"Problem: {problem}", about=problem))
    if history:
        mark = re.search(r"\b(second|third|fourth|fifth|sixth|seventh|eighth|\d+th) time\b|\blast \w+ games\b|\bcost you (?:twice|\w+ times)\b", history)
        points.append(Point(f"History: {history}", history, must=True, about=history, mark=mark.group(0) if mark else ""))
    if bad:
        points.append(Point(f"Habit: {facts['habit']}", facts["habit"], must=True, about=facts["habit"]))
    return f"The move {san} was {VERDICT.get(facts['label'], 'a good move')}.", points


def result_words(facts: dict) -> str:
    """How the game went. Always said like this, so it comes at once and is never garbled."""
    if facts["accuracy"] is None:
        return facts["result_line"]
    here, line = round(facts["accuracy"]), ""
    if facts["average"] is not None:
        usual = round(facts["average"])
        line = (f", close to your recent average of {usual} percent" if abs(here - usual) < 3 else
                f", up from your recent average of {usual} percent" if here > usual else f", below your recent average of {usual} percent")
    return f"{facts['result_line']} Your accuracy was {here} percent{line}."


def review_points(facts: dict) -> tuple[str, list[Point]]:
    points = []
    if facts["high"]:
        san, clause = facts["high"]["san"], facts["high"]["clause"]
        only = ONLY if facts["high"].get("only") else ""
        points.append(Point(f"Best moment: {san} {clause}{only}.", f"Your best moment was {san}: it {clause}{only}.",
                            must=True, about=clause, mark=move_mark(san)))
    if facts["moments"]:
        worst = facts["moments"][0]
        reason = short(worst["reason"])
        points.append(Point(f"Costliest moment: {worst['san']} on move {worst['move']}. {reason}",
                            f"The moment that cost you most was {worst['san']} on move {worst['move']}. {reason}",
                            must=True, about=reason, mark=move_mark(worst["san"]) + rf"|\bmove {worst['move']}\b", exact=True))
    if facts["problem"]:
        points.append(Point(f"Most common problem: {facts['problem']}.", about=facts["problem"].split(",")[0]))
    if facts["habit"]:
        habit = facts["habit"]
        points.append(Point(f"Habit for next game: {habit}", f"Next game, work on one thing: {habit[0].lower() + habit[1:]}", must=True, about=habit))
    elif not facts["moments"]:
        next_step = "try a stronger level" if facts["result"] == "win" and not facts.get("top_level") else "play the same level again"
        points.append(Point(f"Next game: There was no big mistake, so {next_step}.",
                            f"There was no big mistake to point at, so {next_step} next time.", must=True, about=next_step))
    return "The game is over.", points


def short(reason: str) -> str:
    """Only the point itself. The page shows the rest: the lead-in, the moves and the numbers."""
    s = re.sub(r": \d+\..*$", ".", reason.split(" Your winning chances")[0]).removeprefix("Nothing is lost right away, but ")
    return s[0].upper() + s[1:]


def plain(points: list[Point]) -> str:
    """What the trainer says when the model is not available."""
    return " ".join(p.plain for p in points if p.plain)


# ---------------------------------------------------------------- checking what the model says

PIECES = "pawn|knight|bishop|rook|queen|king"
LETTER = {"K": "king", "Q": "queen", "R": "rook", "B": "bishop", "N": "knight", "O": "king"}
CHESS_TOKEN = re.compile(r"\b(?:O-O-O|O-O|[KQRBN]?[a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?[+#]?)")
ADJECTIVE = r"(?:(?:own|other|poor|loose|unprotected|undefended|passed|precious|important|open) )*"
META = re.compile(r"\b(the student|the notes?|the facts?|as an ai|language model|verdict|good for:|problem:|habit:|history:)\b|[*#_`{}\[\]<>]", re.I)
STRAY_FILE = re.compile(r"\b(?:on|to|at|from|the|takes|with) [b-h]\b(?!-)", re.I)
IMPROVED = re.compile(r"\b(improv(?:ed|ing|ement)\w*|progress\w*|step up|better than|paying off|growing|getting better)\b", re.I)
SUPERB = re.compile(r"\b(perfect\w*|flawless\w*|brilliant\w*|excellent|amazing|incredible|outstanding|superb|fantastic|remarkable|wonderful|genius|masterful|congrat\w+|what a find)\b", re.I)
PRAISE = re.compile(r"\b(great|good|nice|strong|lovely|clever|smart|solid) (move|job|choice|work|play|find|decision|start)\b|\bwell (done|played)\b", re.I)
CREDIT = re.compile(r"\b(?:see|like|liked|love|understand|get) (?:the|your|that|this|what|why|where) ?(?:idea|thinking|plan|you)?\b|\bmakes? sense\b|\b(?:good|nice|natural|right) idea\b|\btempting\b", re.I)
SCOLD = re.compile(r"\b(blunder|mistake|unfortunately|wrong|bad|careless|but|however)\b", re.I)
# These say something definite about the game, so the notes must say it too.
CLAIMS = "mate checkmate fork pin skewer trap stalemate sacrifice free castle promote trade exchange win lose resign draw endgame force".split()
COUNTS = "twice three four five six seven eight nine ten third fourth fifth sixth seventh eighth".split()
SAME_COUNT = [("second", "twice"), ("third", "three"), ("fourth", "four"), ("fifth", "five"), ("sixth", "six"), ("seventh", "seven")]
STOP = """a about after all also am an and any anything are as at away back be because been before being but by can could did do does each even ever every
    everything for from get gets getting give given go goes going gone got had has have here him how i if in instead into is it its itself just let lets me
    more most much my myself nothing no not now of off on once one only or other our out over own really right s same she so some something still than that
    the their them then there these they thing this those to too until up us use very was we were what when where which while who why will with without
    would yet you your yours yourself mine her his ll re ve d t don didn isn wasn doesn""".split()
# Everyday words for talking to somebody, which claim nothing about the position.
TALK = """actually again ahead along already always avoid begin breath bring build busy careful chance clear close come comes cost costs decide decision
    easy enough exactly expensive eye feel feels felt fine finish first fix focus follow forget found game games gift glad good great habit happen hard help
    hurt idea important instinct interesting keep kind know last learn leave leaves left like little long look looked lot love make makes making matter maybe
    mean means mind miss mistake moment move moves natural naturally need needs never next nice notice often part past pause pay plan play played please
    point practice pressing problem put quick quickly quiet reason remember rest safe second see seems sense set settle show simple simply slip slow small
    step stop straight strong sure take talk tempting thing things think thinking thought time times together trouble true try trying turn turns
    understand urge useful usual wait walk want watch way whole wish wonder word work worked working worry worth instead spot spotted slipped""".split()
IRREGULAR = {"each": "every", "took": "take", "taken": "take", "taking": "take", "lost": "lose", "losing": "lose", "loss": "lose", "left": "leave", "leaving": "leave", "won": "win",
             "winning": "win", "gave": "give", "brought": "bring", "bringing": "bring", "made": "make", "making": "make", "thought": "think", "found": "find",
             "saw": "see", "seen": "see", "kept": "keep", "came": "come", "went": "go", "forgot": "forget", "stood": "stand", "undefended": "unprotected",
             "defends": "protect", "defended": "protect", "defending": "protect", "defend": "protect", "guards": "protect", "guarded": "protect", "guarding": "protect",
             "captured": "take", "captures": "capture", "center": "centre", "opponent": "me", "dying": "die", "ran": "run", "castling": "castle", "castled": "castle"}


def stem(word: str) -> str:
    w = IRREGULAR.get(word, word)
    for end in ("ing", "ed", "est", "es", "s", "ly"):
        if w.endswith(end) and len(w) - len(end) >= 3 and not w.endswith("ss"):
            w = w[:-len(end)]
            break
    if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "ls":
        w = w[:-1]
    return w.rstrip("e")


def stems(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[a-z]+", CHESS_TOKEN.sub(" ", text).lower().replace("'", " "))]


COMMON = {stem(w) for w in STOP + TALK}
CLAIMED = {stem(w) for w in CLAIMS}
ADVICE = {stem(w) for w in "ask check look count watch start follow keep leave bring use push improve".split()}
FILLER = {stem(w) for w in STOP}


def in_order(wanted: list[str], said: list[str]) -> float:
    """How much of `wanted` appears in `said`, in the same order (longest common subsequence)."""
    row = [0] * (len(said) + 1)
    for w in wanted:
        last = 0
        for j, s in enumerate(said, 1):
            last, row[j] = row[j], last + 1 if w == s else max(row[j], row[j - 1])
    return row[-1] / max(1, len(wanted))


def told(what: str, said: list[str]) -> float:
    """How faithfully `said` tells `what`. Parts split by a comma may come in any order."""
    parts = [stems(part) for part in what.split(",")]
    size = sum(map(len, parts))
    return sum(in_order(part, said) * len(part) for part in parts) / size if size else 0.0


def told_whole(habit: str, said: list[str]) -> bool:
    """Whether every part of the habit is there, such as "in the opening"."""
    for part in habit.split(","):
        words = stems(part)
        core = {w for w in words if w not in FILLER}
        if in_order(words, said) < 0.75 or len(core & set(said)) < len(core) / 2:
            return False
    return True


class Checker:
    """Accepts only sentences that the notes back up."""

    def __init__(self, brief: str, habit: str = "", bad: bool | None = None, moved: tuple[str, ...] = (), wrong: tuple[str, ...] = (), praise: bool = False):
        """`bad`: whether the notes are about a bad move (None for a whole game). `moved`: the student's moves, and `wrong` those that
        went wrong. `praise`: strong praise is deserved."""
        self.brief, self.bad, self.praise, self.moved, self.wrong = brief, bad, praise, moved, moved if bad else wrong
        self.better = bool(re.search(r"above your recent average|this time you got it right", brief))
        self.tokens = {t.rstrip("+#") for t in CHESS_TOKEN.findall(brief)}
        self.tokens |= {t[-2:] for t in self.tokens if len(t) > 2 and t[-1].isdigit()}
        self.known = set(stems(brief))
        self.habit = habit
        self.others = {w for line in brief.split("\n") if not line.startswith("- Habit") for w in stems(line)}
        self.owned = self._owned(brief)
        self.placed = self._placed(brief)
        self.pieces = set(re.findall(rf"\b({PIECES})s?\b", brief.lower()))
        for san in moved:
            piece = LETTER.get(san[0], "pawn")
            self.owned.setdefault(piece, set()).add("your")
            self.pieces.add(piece)
            squares = re.findall(r"[a-h][1-8]", san)
            if squares:
                self.placed.add(("your", piece, squares[-1]))
        self.actors = self._actors(brief)
        self.ends = [m.group(1) if (m := re.search(rf"- {name}: (.*)", brief)) else "" for name in ("Good for", "Problem")]
        plain = CHESS_TOKEN.sub(" ", brief)
        self.numbers = set(re.findall(r"\d+", plain))
        self.counts = set(re.findall(rf"\b(second|{'|'.join(COUNTS)})\b", plain.lower()))
        self.counts |= {same for pair in SAME_COUNT for same in pair if self.counts & set(pair)}

    @staticmethod
    def _owned(text: str) -> dict[str, set[str]]:
        """{thing: {"my", "your"}} for everything that belongs to somebody."""
        out: dict[str, set[str]] = {}
        for who, first in re.findall(rf"\b(my|your) {ADJECTIVE}(\w+)", text.lower()):
            out.setdefault(stem(first), set()).add(who)
        for who, second in re.findall(rf"\b(my|your) {ADJECTIVE}(?:{PIECES})s?(?: on [a-h][1-8])? and ({PIECES})s?\b", text.lower()):
            out.setdefault(stem(second), set()).add(who)  # "my queen and rook"
        return out

    @staticmethod
    def _placed(text: str) -> set[tuple[str, str, str]]:
        return set(re.findall(rf"\b(my|your) {ADJECTIVE}({PIECES}) (?:(?:is|was) not safe )?(?:on|at) ([a-h][1-8])\b", text.lower()))

    @staticmethod
    def _actors(text: str) -> dict[str, set[str]]:
        """{verb: {"i", "you"}} for who does what, with "has ..." for what somebody has and "... whom" for whom it happens to."""
        out: dict[str, set[str]] = {}
        low = CHESS_TOKEN.sub(" ", text).lower()
        for short_form, full in (("'d", " would"), ("'ll", " will"), ("'ve", " have"), ("'m", " am"), ("'re", " are")):
            low = low.replace(short_form, full)
        helpers = r"(?:(?:can|could|will|would|was|were|am|are|had|have|already|just|also|then|did|do|not|never|really|always) )*"
        for who, verb in re.findall(rf"\b(i|you) {helpers}(\w+)", low):
            out.setdefault(stem(verb), set()).add(who)
        for who, thing in re.findall(r"\b(i|you) (?:still |already |also |just )*(?:have|had) (?:still |no |not |a |an |any |the )*(\w+)", low):
            out.setdefault(f"has {stem(thing)}", set()).add(who)
        for who in re.findall(r"\b(i|you) (?:am|are|was|were) (?:not |still )*in check\b", low):
            out.setdefault("is in check", set()).add(who)
        for verb, whom in re.findall(r"\b(leav\w+|left|lets?|letting|giv\w+|gave|puts?|putting|allow\w*|stop\w*) (me|you)\b", low):
            out.setdefault(f"{stem(verb)} whom", set()).add("i" if whom == "me" else "you")
        return out

    def problem(self, sentence: str) -> str:
        """Why a sentence cannot be shown, or '' when it is fine."""
        low = sentence.lower()
        if META.search(CHESS_TOKEN.sub(" ", sentence)):  # the # of a checkmate is fine
            return "talks about its instructions"
        for t in CHESS_TOKEN.findall(sentence):
            if t.rstrip("+#") not in self.tokens:
                return f"mentions {t}, which is not in the notes"
        if STRAY_FILE.search(sentence):
            return "has a broken square name"

        for san in self.wrong:  # "you could have won my rook with Ra3", when Ra3 was the move that missed it
            it = rf"(?:{move_mark(san)})[+#]?"
            if re.search(r"\b(?:could|would|might|should)(?: have|'ve)\b", low) and re.search(
                    rf"\b(?:[Ww]ith|[Bb]y|[Uu]sing|[Tt]hrough|[Pp]laying) {it}|{it} (?:could|would|might)\b", sentence):
                return f"mixes up {san} and the move that was missed"
            m = re.search(rf"{it} (?:was|is|had|has|gave|gives|forced|forces)((?: \w+){{0,4}}? (?:checkmate|mate|chance|win|fork))\b", sentence)
            if m and "miss" not in m.group(m.lastindex) and "mistake" not in m.group(m.lastindex):
                return f"mixes up {san} and the move that was missed"

        by_you = "|".join([r"(?:^|, )(?:[Bb]y )?(?:[Tt]aking|[Cc]apturing)", r"\b[Yy]ou(?: just| have|'ve)? (?:took|take|captured?)",
                           *(rf"(?:{move_mark(san)})[+#]? (?:takes|took|captures|captured)" for san in self.moved)])
        if re.search(rf"(?:{by_you})(?: back)? your\b", sentence):
            return "lets you take your own piece"

        for who, piece, square in self._placed(sentence):
            if (who, piece, square) not in self.placed:
                return f"puts {who} {piece} on {square}, which is not in the notes"
        for thing, who in self._owned(sentence).items():
            theirs = self.owned.get(thing)
            if theirs and not who <= theirs:
                return f"mixes up whose {thing} it is"
            if not theirs and re.fullmatch(PIECES, thing):
                return f"mentions {'/'.join(who)} {thing}, which is not in the notes"
        for piece in re.findall(rf"\b({PIECES})s?\b", low):
            if piece not in self.pieces:
                return f"mentions a {piece}, which is not in the notes"
        for verb, who in self._actors(sentence).items():
            theirs = self.actors.get(verb)
            if theirs and verb not in FILLER and not who <= theirs:
                return f"mixes up who does it ({verb})"

        plain = CHESS_TOKEN.sub(" ", low)
        for n in re.findall(r"\b\d+\b", plain):
            if n not in self.numbers:
                return f"makes up the number {n}"
        for n in re.findall(rf"\b({'|'.join(COUNTS)})\b", plain):
            if n not in self.counts:
                return f"makes up the count '{n}'"
        said = stems(sentence)
        for w in said:
            if w in CLAIMED and w not in self.known:
                return f"claims something new ({w})"
        if re.search(r"\b(with|gives?|giving|in) check\b", low) and not re.search(r"\bcheck\b", self.brief.lower()):
            return "claims something new (check)"

        if not self.better and any(m.group(0).lower() not in self.brief.lower() for m in IMPROVED.finditer(sentence)):
            return "praises progress that is not in the notes"
        if SUPERB.search(sentence) and not self.praise:
            return "praises too much"
        if self.bad is True and PRAISE.search(sentence):
            return "praises a mistake"
        if CREDIT.search(sentence) and not re.search(r"- (Good for|Best moment):", self.brief):
            return "gives credit that is not in the notes"
        if self.bad and re.search(r",? so\b", low) and not re.search(r"\b(but|although|though|while|yet|however|even if)\b", low) and \
                min(told(line, said) for line in self.ends) >= 0.5:
            return "blames the good part for the problem"
        for reason in re.findall(r"\b(?:because|since) ([^,;:.!?]*)", CHESS_TOKEN.sub(" ", low)):
            words = [w for w in stems(reason) if w not in FILLER]
            if sum(w in self.known for w in words) < len(words) / 2:
                return "makes up a reason"
        if self.bad is False and SCOLD.search(sentence):
            return "scolds a good move"

        if self.habit:
            core = {w for w in stems(self.habit) if w not in FILLER}
            own = core - self.others  # a sentence may share the rest with another line of the notes
            if ADVICE & core & set(said) and len(own & set(said)) >= max(2, len(own) / 2) and not told_whole(self.habit, said):
                return "bends the habit"
        new = {w for w in said if w not in self.known and w not in COMMON}
        if len(new) > 2:
            return f"adds things that are not in the notes ({', '.join(sorted(new))})"
        return ""


def tidy(sentence: str) -> str:
    """Smooths a phrase the small model likes: "Your knight on c3 brings your knight into play"."""
    return re.sub(rf"\b([Yy]our ({PIECES}) on [a-h][1-8]) brings your \2 into play\b", r"\1 comes into play", sentence)


def split_ready(buffer: str) -> tuple[list[str], str]:
    """Takes finished sentences off the front of a growing text."""
    done, rest = [], buffer
    while True:
        m = re.search(r"[.!?][\"')]?(?=\s)", rest)
        if not m or re.search(r"\b\d+\.$", rest[:m.end()]):
            return done, rest
        done.append(rest[:m.end()].strip())
        rest = rest[m.end():].lstrip()


# ---------------------------------------------------------------- talking

class Coach:
    def __init__(self, model: LocalModel):
        self.model = model
        self.patience = PATIENCE
        self.rejected: list[tuple[str, str]] = []  # kept for tests and tuning

    @staticmethod
    def primer() -> list[dict]:
        """What every request begins with."""
        chat = [{"role": "system", "content": VOICE}]
        for notes, said in EXAMPLES:
            chat += [{"role": "user", "content": notes}, {"role": "assistant", "content": said}]
        return chat

    async def _talk(self, headline: str, points: list[Point], checker: Checker, emit: Emit, max_tokens: int, opening: str = "") -> tuple[str, str]:
        """Streams the coach's words sentence by sentence. Returns (text, who wrote it)."""
        text = [opening] if opening else []
        by = "notes"
        buffer = ""

        async def add(words: str) -> None:
            text.append(words)
            await emit(" ".join(text), False)

        async def take(sentences: list[str]) -> None:
            nonlocal by
            for s in map(tidy, sentences):
                if not text:  # nothing before it to connect to
                    s = re.sub(r"^(?:However|But|So|And|Instead|Still|Also),? (\w)", lambda m: m[1].upper(), s)
                about = [p for p in points if p.in_sentence(s) >= 0.6]
                if about and all(p.said for p in about):
                    continue  # the same thing again
                why = checker.problem(s) or next(("does not say which move it means" for p in about if p.exact and not re.search(p.mark, s)), "")
                if not why:
                    by = "model"
                    for p in about:
                        p.said = True
                    await add(s)
                    continue
                self.rejected.append((why, s))
                open_points = [p for p in points if p.plain and not p.said and p.in_sentence(s) >= 0.35]
                if open_points:
                    p = max(open_points, key=lambda p: p.in_sentence(s))
                    p.said = True
                    await add(p.plain)

        if opening:
            await emit(opening, False)
        if self.model.status == "ready" and points:
            messages = self.primer() + [{"role": "user", "content": brief_of(headline, points)}]
            clock = asyncio.get_running_loop().time
            try:
                async with asyncio.timeout(self.patience) as limit:
                    async for piece in self.model.stream(messages, max_tokens=max_tokens):
                        buffer += piece
                        ready, buffer = split_ready(buffer)
                        length = len(text)
                        await take(ready)
                        if len(text) > length:
                            limit.reschedule(clock() + self.patience)
                    if re.search(r"[.!?][\"')]?$", buffer.strip()):
                        await take([buffer.strip()])
                self.patience = max(self.patience, PATIENCE)
            except Exception as e:  # the game goes on without the model
                self.patience = min(self.patience, HURRY)
                self.rejected.append((f"model error: {e!r}", ""))
        if by == "model":
            for p in points:
                if p.must and not p.said:
                    await add(p.plain)
        said = " ".join(text) if by == "model" else f"{opening} {plain(points)}".strip()
        await emit(said, True)
        return said, by

    @staticmethod
    def finish(text: str, points: list[Point]) -> str:
        """Completes in plain words what the model had no time to say."""
        said = split_ready(text + " ")[0]
        rest = [p.plain for p in points if p.plain and (p.must or not said) and not any(p.in_sentence(s) >= 0.6 for s in said)]
        return " ".join(said + rest)

    async def comment(self, facts: dict, history: str, emit: Emit) -> tuple[str, str]:
        """Talks about one move."""
        headline, points = comment_points(facts, history)
        bad = facts["label"] in BAD
        checker = Checker(brief_of(headline, points), facts["habit"] if bad else "", bad=bad, moved=(facts["san"],), praise=facts["label"] == "great")
        return await self._talk(headline, points, checker, emit, max_tokens=110)

    async def review(self, facts: dict, emit: Emit) -> tuple[str, str]:
        """Talks about a finished game."""
        headline, points = review_points(facts)
        moved = tuple(m["san"] for m in [facts["high"], *facts["moments"][:1]] if m)
        checker = Checker(brief_of(headline, points), facts["habit"], moved=moved, wrong=tuple(m["san"] for m in facts["moments"][:1]))
        return await self._talk(headline, points, checker, emit, max_tokens=170, opening=result_words(facts))
