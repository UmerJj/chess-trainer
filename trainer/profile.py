"""What the trainer remembers about the student, kept in one local SQLite file."""
from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
from pathlib import Path

from .insight import THEMES

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS games (
    id INTEGER PRIMARY KEY, started TEXT, ended TEXT, colour TEXT, level INTEGER,
    result TEXT, reason TEXT, accuracy REAL, moves INTEGER, pgn TEXT, review TEXT);
CREATE TABLE IF NOT EXISTS moves (
    id INTEGER PRIMARY KEY, game_id INTEGER REFERENCES games(id), ply INTEGER, fen TEXT, san TEXT, uci TEXT,
    label TEXT, loss REAL, theme TEXT, idea TEXT, best_san TEXT, best_uci TEXT, phase TEXT, taken_back INTEGER DEFAULT 0,
    box INTEGER DEFAULT 0, due TEXT);
CREATE INDEX IF NOT EXISTS moves_by_game ON moves(game_id);
"""

BAD = ("inaccuracy", "mistake", "blunder")
# Doing this well is the opposite of that weakness.
GOOD_AT = {
    "free": "missed_capture", "wins": "missed_capture", "recapture": "missed_capture",
    "fork": "missed_tactic", "skewer": "missed_tactic", "discovered": "missed_tactic", "trap": "missed_tactic", "pin": "missed_tactic", "safe_take": "missed_tactic",
    "mate": "missed_mate", "mate_in": "missed_mate",
    "escape": "ignored_threat", "protect": "ignored_threat", "stops": "ignored_threat",
    "castle": "king_safety", "develop": "development",
}
GAPS = [1, 3, 7, 16, 35]  # days until a practised position comes back
ORDINAL = {2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth"}
WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}


def word(n: int) -> str:
    return WORDS.get(n, str(n))


def now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


class Profile:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ---- settings
    def get(self, key: str, default=None):
        row = self.db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key: str, value) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, json.dumps(value)))

    # ---- recording
    def start_game(self, colour: str, level: int) -> int:
        with self.db:
            return self.db.execute("INSERT INTO games (started, colour, level) VALUES (?, ?, ?)", (now(), colour, level)).lastrowid

    def add_move(self, game_id: int, facts: dict, phase: str) -> int:
        best = facts["best"] or {}
        due = now() if facts["practice"] else None
        with self.db:
            return self.db.execute(
                "INSERT INTO moves (game_id, ply, fen, san, uci, label, loss, theme, idea, best_san, best_uci, phase, due)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (game_id, facts["ply"], facts["fen"], facts["san"], facts["uci"], facts["label"], facts["loss"], facts["theme"],
                 facts["played"]["kind"], best.get("san"), best.get("uci"), phase, due)).lastrowid

    def mark_taken_back(self, move_id: int) -> None:
        with self.db:
            self.db.execute("UPDATE moves SET taken_back = 1 WHERE id = ?", (move_id,))

    def finish_game(self, game_id: int, result: str, reason: str, accuracy: float | None, moves: int, pgn: str) -> None:
        with self.db:
            self.db.execute("UPDATE games SET ended=?, result=?, reason=?, accuracy=?, moves=?, pgn=? WHERE id=?",
                            (now(), result, reason, accuracy, moves, pgn, game_id))

    def save_review(self, game_id: int, text: str) -> None:
        with self.db:
            self.db.execute("UPDATE games SET review = ? WHERE id = ?", (text, game_id))

    # ---- looking back
    def _recent(self, before: int | None, count: int = 5) -> list[int]:
        """The last few finished games, newest first, leaving out the current one."""
        rows = self.db.execute("SELECT id FROM games WHERE ended IS NOT NULL AND moves >= 5 AND id != ? ORDER BY id DESC LIMIT ?",
                               (before or 0, count))
        return [r[0] for r in rows]

    def _theme_counts(self, games: list[int]) -> dict[str, int]:
        if not games:
            return {}
        marks = ",".join("?" * len(games))
        rows = self.db.execute(f"SELECT theme, COUNT(*) FROM moves WHERE game_id IN ({marks}) AND theme IS NOT NULL"
                               f" AND label IN ('mistake','blunder') GROUP BY theme ORDER BY 2 DESC", games)
        return {r[0]: r[1] for r in rows if r[0] in THEMES}

    def note(self, game_id: int, facts: dict) -> str:
        """One true sentence linking this move to the student's own history, or ''."""
        theme = facts["theme"]
        recent = self._recent(game_id)
        if facts["label"] in BAD and theme and theme != "positional":
            same = self.db.execute("SELECT COUNT(*) FROM moves WHERE game_id = ? AND theme = ? AND label IN ('inaccuracy','mistake','blunder')",
                                   (game_id, theme)).fetchone()[0]
            title = THEMES[theme][0].lower()
            if same >= 2:
                return f"This is the {ORDINAL.get(same, str(same) + 'th')} time this game you have run into the same problem: {title}."
            games = [g for g in recent if theme in self._theme_counts([g])]
            if len(games) >= 2:
                return f"The same problem, {title}, cost you in {word(len(games))} of your last {word(len(recent))} games."
        if facts["label"] in ("best", "great", "good"):
            weak = GOOD_AT.get(facts["played"]["kind"])
            before = self._theme_counts(recent).get(weak, 0) if weak else 0
            if before >= 2:
                times = "twice" if before == 2 else f"{word(before)} times"
                return f"{THEMES[weak][0]} cost you {times} in your recent games, and this time you got it right."
        return ""

    def focus(self) -> dict | None:
        """The habit that has cost the student most in recent games."""
        recent = self._recent(None)
        counts = {t: n for t, n in self._theme_counts(recent).items() if t != "positional"}
        if not counts:
            return None
        theme, n = next(iter(counts.items()))
        return {"theme": theme, "title": THEMES[theme][0], "habit": THEMES[theme][1], "times": n, "games": len(recent)}

    def accuracy(self, game_id: int) -> float | None:
        """Average move accuracy on first tries, on the Lichess scale."""
        rows = self.db.execute("SELECT loss FROM moves WHERE id IN (SELECT MIN(id) FROM moves WHERE game_id = ? GROUP BY ply)", (game_id,)).fetchall()
        if not rows:
            return None
        each = [min(100.0, max(0.0, 103.1668 * math.exp(-0.04354 * r[0]) - 3.1669)) for r in rows]
        return round(sum(each) / len(each), 1)

    def game_moves(self, game_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM moves WHERE game_id = ? ORDER BY id", (game_id,))]

    def progress(self) -> dict:
        games = [dict(r) for r in self.db.execute(
            "SELECT id, started, colour, level, result, reason, accuracy, moves, review FROM games"
            " WHERE ended IS NOT NULL AND moves >= 5 ORDER BY id DESC LIMIT 60")]
        ids = [g["id"] for g in games]
        new, old = self._theme_counts(ids[:5]), self._theme_counts(ids[5:10])
        habits = [{"theme": t, "title": THEMES[t][0], "habit": THEMES[t][1], "now": new.get(t, 0), "before": old.get(t, 0)}
                  for t in sorted(set(new) | set(old), key=lambda t: (-new.get(t, 0), -old.get(t, 0)))]
        return {"games": games, "habits": habits, "recent": min(5, len(ids)), "earlier": len(ids[5:10]), "due": self.due_count()}

    # ---- practice from the student's own mistakes
    def due_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM moves WHERE due IS NOT NULL AND due <= ?", (now(),)).fetchone()[0]

    def next_practice(self, skip: list[int]) -> dict | None:
        marks = ",".join("?" * len(skip)) or "0"
        row = self.db.execute(f"SELECT m.*, g.started FROM moves m JOIN games g ON g.id = m.game_id WHERE m.due IS NOT NULL AND m.due <= ?"
                              f" AND m.id NOT IN ({marks}) ORDER BY m.box, m.loss DESC LIMIT 1", (now(), *skip)).fetchone()
        return dict(row) if row else None

    def practised(self, move_id: int, solved: bool) -> None:
        """Solved positions come back later and later; missed ones come back tomorrow."""
        box = self.db.execute("SELECT box FROM moves WHERE id = ?", (move_id,)).fetchone()[0]
        box = min(box + 1, len(GAPS)) if solved else 0
        due = dt.datetime.now() + dt.timedelta(days=GAPS[box - 1] if box else 1)
        with self.db:
            self.db.execute("UPDATE moves SET box = ?, due = ? WHERE id = ?", (box, due.isoformat(timespec="seconds"), move_id))
