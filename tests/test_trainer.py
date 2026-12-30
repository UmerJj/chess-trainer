"""Fast checks of the trainer. Run from the project folder:  python -m unittest -v tests.test_trainer

Uses the real Stockfish, a temporary database and no language model.
"""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import trainer  # noqa: E402,F401  (makes the bundled chess library importable)
import chess  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from trainer import server  # noqa: E402
from trainer.coach import Checker, Coach, brief_of, comment_points, review_points, short, split_ready  # noqa: E402
from trainer.engine import Engine  # noqa: E402
from trainer.insight import Mistake, capture_gain, clause_for, diagnose, drawn, ideas, price_of_return, winnable  # noqa: E402
from trainer.judge import judge, study  # noqa: E402
from trainer.llm import LocalModel  # noqa: E402
from trainer.openings import Book  # noqa: E402
from trainer.profile import Profile  # noqa: E402
from trainer.session import Session  # noqa: E402

CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


def says(fen: str, san: str, trainer_side=chess.BLACK) -> str:
    board = chess.Board(fen)
    return clause_for(ideas(board, board.parse_san(san), trainer_side))


class Facts(unittest.TestCase):
    """What the trainer claims about a move, without any engine."""

    def test_counts_exchanges(self):
        b = chess.Board("4k3/8/2p5/3p4/4P3/8/8/3RK3 w - - 0 1")
        self.assertEqual(capture_gain(b, b.parse_san("exd5")), 1)   # cxd5 Rxd5
        self.assertEqual(capture_gain(b, b.parse_san("Rxd5")), -3)  # a rook for two pawns
        self.assertEqual(winnable(b, chess.WHITE), {chess.D5: 1})

    def test_names_the_point_of_a_move(self):
        self.assertIn("forks my king and my rook on a8", says("r3k3/8/8/1N6/8/8/8/4K3 w - - 0 1", "Nc7+"))
        self.assertIn("takes my knight on d5 for free", says("4k3/8/8/3n4/8/8/8/3RK3 w - - 0 1", "Rxd5"))
        self.assertIn("pins my knight on c6 to my king", says("4k3/8/2n5/8/8/8/8/4KB2 w - - 0 1", "Bb5"))
        self.assertEqual(says("6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1", "Ra8#"), "is checkmate")

    def test_explains_draws(self):
        b = chess.Board("7k/8/6K1/8/8/8/5Q2/8 w - - 0 1")
        self.assertEqual(says(b.fen(), "Qf7"), "is stalemate, so the game is a draw")
        mistake = Mistake(b, b.parse_san("Qf7"), [], [b.parse_san("Qf8#")], mate_for=1, loss=50)
        self.assertEqual(diagnose(mistake), ("stalemate", "That is stalemate: it leaves me without a legal move, so the game is a draw."))
        for san in "Qe2 Kg8 Qf2 Kh8 Qe2 Kg8 Qf2".split():
            b.push_san(san)
        third = b.parse_san("Kh8")
        self.assertEqual(ideas(b, third, chess.BLACK)[0].clause, "brings the same position up for the third time, so the game is a draw")
        self.assertIsNone(drawn(b))
        b.push(third)
        self.assertEqual(drawn(b), "repetition")

    def test_names_opening_habits(self):
        def why(line: str, best: str, fen: str = chess.STARTING_FEN) -> tuple[str, str]:
            b = chess.Board(fen)
            moves = [b.push_san(san) for san in line.split()]
            start = chess.Board(fen)
            return diagnose(Mistake(start, moves[0], moves[1:], [start.parse_san(best)], loss=7))
        self.assertEqual(why("f3 e5", "e4"), ("king_safety", "That opens the diagonal to your king while it is still in the middle."))
        self.assertEqual(why("a3 e5", "e4"), ("development", "A pawn move on the edge does not help your pieces come out."))
        self.assertEqual(why("Na3 e5", "e4")[0], "positional")  # not slow development: a knight did come out
        self.assertEqual(why("h5 e4 d6", "d5", "rnbqkbnr/pppppppp/8/8/3P4/8/PPP1PPPP/RNBQKBNR b KQkq - 0 1")[0], "development")

    def test_sees_through_false_protection(self):
        # The pawn on e3 cannot take back on d4 because the queen behind it would fall.
        b = chess.Board("4r1kr/2R2pp1/p4n2/1p6/1p1Bq2p/4P2P/P3QPPK/2R5 b - - 1 31")
        self.assertEqual(price_of_return(b, b.parse_san("Qxd4")), "queen")


class FakeModel:
    """Says a fixed text, in small pieces like the real one."""
    status, name = "ready", "fake"

    def __init__(self, text: str, then_wait: float = 0):
        self.text, self.then_wait = text, then_wait

    async def stream(self, _messages, max_tokens=0):
        for i in range(0, len(self.text), 7):
            yield self.text[i:i + 7]
        await asyncio.sleep(self.then_wait)


class Words(unittest.IsolatedAsyncioTestCase):
    """The language model may only say what the notes say."""

    habit = "Before you let go of a piece, ask what can take it there."
    history = "This is the second time this game you have run into the same problem: leaving pieces loose."
    facts = {"san": "Bg5", "label": "blunder", "reason": "Your bishop is not safe on g5: nothing protects it.", "habit": habit,
             "played": {"credit": "attacks my knight on f6", "clause": "attacks my knight on f6"}}

    def test_checker(self):
        check = Checker(brief_of(*comment_points(self.facts, self.history)), self.habit, bad=True, moved=("Bg5",))
        for fine in ("Bg5 attacks my knight on f6, but nothing protects your bishop there.",
                     "Your bishop on g5 is all alone.",
                     "This has happened twice this game, so before you let go of a piece, always ask what can take it there.",
                     "Ask what can take it there before you let go of a piece."):
            self.assertEqual(check.problem(fine), "", fine)
        for wrong in ("I will play Qh4 next.", "Your rook is in danger.", "My bishop on g5 is not safe.", "Bg5 attacks your knight on f6.",
                      "You lost 9 points.", "That is the third time this game.", "Great move!", "You are improving.", "This loses by force.",
                      "Before you take a piece, ask what lets go of it.", "Bg5 attacks my knight on f6, so your bishop is not safe on g5: nothing protects it."):
            self.assertNotEqual(check.problem(wrong), "", wrong)

        shelter = "Keep your king sheltered and leave the pawns in front of it at home."
        f3 = Checker(f"The move f3 was an inaccuracy.\n- Problem: That opens the diagonal to your king while it is still in the middle.\n- Habit: {shelter}", shelter,
                     bad=True, moved=("f3",))
        self.assertEqual(f3.problem("f3 opens the diagonal to your king while it is still in the middle, so keep your king sheltered and leave the pawns in front of it at home."), "")
        self.assertNotEqual(f3.problem("Opening the diagonal to your king is a mistake, but leaving your pawns in front of it is the real problem."), "")
        missed = Checker("The move Ra3 was an inaccuracy.\n- Good for: it threatens checkmate with Qxf7#.\n- Problem: You could have won my rook on h6.", bad=True, moved=("Ra3",))
        for fine in ("Ra3 threatens checkmate with Qxf7#.", "You could have won my rook on h6 instead of playing it safe.", "With Ra3 you missed my rook on h6."):
            self.assertEqual(missed.problem(fine), "", fine)
        for wrong in ("You could have won my rook on h6 with Ra3.", "Ra3 could have won my rook on h6.", "Ra3 was a forced checkmate."):
            self.assertNotEqual(missed.problem(wrong), "", wrong)
        back = Checker("The move Nxf2 was a blunder.\n- Problem: My bishop had just captured on d7, and you needed to take it back.", bad=True, moved=("Nxf2",))
        self.assertEqual(back.problem("Nxf2 was a blunder because my bishop had just captured on d7."), "")
        self.assertNotEqual(back.problem("Nxf2 was a blunder because it left me with no way to respond."), "")
        stuck = Checker("The game is over.\n- Costliest moment: Qe6 on move 10. That is stalemate: it leaves me without a legal move, so the game is a draw.",
                        moved=("Qe6",), wrong=("Qe6",))
        self.assertEqual(stuck.problem("Qe6 on move 10 was stalemate, because it left me without a legal move."), "")
        self.assertNotEqual(stuck.problem("Qe6 on move 10 left you in stalemate, so the game ended in a draw."), "")
        again = Checker("The move cxb5 was a blunder.\n- Good for: it takes back my pawn on b5.\n- Problem: A few moves later you lose a knight.", bad=True, moved=("cxb5",))
        for fine in ("Taking back my pawn on b5 loses a knight a few moves later.", "Your pawn on b5 is fine, but a few moves later you lose a knight."):
            self.assertEqual(again.problem(fine), "", fine)
        for wrong in ("Taking back your pawn on b5 loses a knight.", "cxb5 takes back your pawn on b5.", "You took your pawn on b5."):
            self.assertNotEqual(again.problem(wrong), "", wrong)
        lets = Checker("The move g4 was a mistake.\n- Problem: This lets me force checkmate in 2 moves, starting with Qh4+.", bad=True, moved=("g4",))
        self.assertEqual(lets.problem("Your move g4 lets me force checkmate in 2 moves."), "")
        self.assertNotEqual(lets.problem("Your move g4 lets you force checkmate in 2 moves."), "")
        mate = Checker("The move Kc2 was a mistake.\n- Problem: You had a forced checkmate in 2 moves, starting with Nf5.", bad=True, moved=("Kc2",))
        self.assertEqual(mate.problem("You had a forced checkmate in 2 moves, starting with Nf5."), "")
        self.assertNotEqual(mate.problem("I had a forced checkmate in 2 moves, starting with Nf5."), "")
        no_credit = Checker("The move a3 was a mistake.\n- Problem: I was already threatening Nxe5, and this move does not stop it.", bad=True, moved=("a3",))
        self.assertEqual(no_credit.problem("I was already threatening Nxe5, and a3 does not stop it."), "")
        self.assertNotEqual(no_credit.problem("I see the idea: a3 does not stop my threat of Nxe5."), "")

    def test_gives_the_model_only_the_point(self):
        self.assertEqual(short("Nothing is lost right away, but it hands me the easier game. Your winning chances drop from 64 to 40 percent."), "It hands me the easier game.")
        self.assertEqual(short("A few moves later you lose a pawn: 8. c3 Qc6 9. Ng3 gxh3."), "A few moves later you lose a pawn.")

    def test_splits_sentences_but_not_move_numbers(self):
        self.assertEqual(split_ready("One. Two! And 12. Bg5 was"), (["One.", "Two!"], "And 12. Bg5 was"))

    async def comment(self, says: str, then_wait: float = 0) -> tuple[str, str]:
        shown = []

        async def emit(text, _done):
            shown.append(text)
        coach = Coach(FakeModel(says, then_wait))
        coach.patience = 0.2
        text, by = await coach.comment(self.facts, self.history, emit)
        self.assertEqual(shown[-1], text)
        return text, by

    async def test_mentions_the_history_only_once(self):
        facts = {"san": "Nc3", "label": "best", "reason": "", "habit": "", "played": {"credit": "brings your knight into play", "clause": "brings your knight into play"}}
        history = "Slow development cost you three times in your recent games, and this time you got it right."
        avoided = ", and you avoided the slow development that cost you three times recently."

        async def emit(*_):
            pass
        text, by = await Coach(FakeModel(f"Your knight on c3 brings your knight into play{avoided} {history}")).comment(facts, history, emit)
        self.assertEqual((text, by), (f"Your knight on c3 comes into play{avoided}", "model"))

    def test_finishes_an_interrupted_comment(self):
        points = comment_points(self.facts, self.history)[1]
        self.assertEqual(Coach.finish("", points), f"I see your idea: Bg5 attacks my knight on f6. {self.history} {self.habit}")
        begun = "Bg5 attacks my knight on f6, but nothing protects your bishop there."
        self.assertEqual(Coach.finish(begun, points), f"{begun} {self.history} {self.habit}")

    def test_review_ends_with_fitting_advice(self):
        game = {"high": {"san": "dxe6", "clause": "trades pawns", "only": True}, "moments": [], "problem": "", "habit": "", "result": "win", "top_level": False}
        self.assertEqual([p.plain for p in review_points(game)[1]],
                         ["Your best moment was dxe6: it trades pawns, and no other move came close.",
                          "There was no big mistake to point at, so try a stronger level next time."])
        for change in ({"result": "loss"}, {"top_level": True}):
            self.assertIn("play the same level again", review_points({**game, **change})[1][-1].plain)

    async def test_adds_what_the_model_leaves_out(self):
        good = "Bg5 attacks my knight on f6, but nothing protects your bishop there."
        self.assertEqual(await self.comment(good), (f"{good} {self.history} {self.habit}", "model"))

    async def test_does_not_wait_forever(self):
        good = "Bg5 attacks my knight on f6, but nothing protects your bishop there."
        self.assertEqual(await self.comment(good + " Before", 5), (f"{good} {self.history} {self.habit}", "model"))
        self.assertEqual((await self.comment("", 5))[1], "notes")

    async def test_replaces_what_the_model_gets_wrong(self):
        plain = "I see your idea: Bg5 attacks my knight on f6."
        self.assertEqual(await self.comment(f"Bg5 attacks your knight on f6. {self.habit}"), (f"{plain} {self.habit} {self.history}", "model"))
        self.assertEqual(await self.comment("Bg5 attacks your knight on f6. My queen wins."), (f"{plain} {self.history} {self.habit}", "notes"))


class Playing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = Engine(CONFIG["stockfish"], 2, 32)
        await self.engine.start()
        self.engine.pace = 0.4
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.profile = Profile(Path(self.folder.name) / "test.db")
        self.sent = []
        self.game = self.session()

    def session(self) -> Session:
        async def send(message):
            self.sent.append(json.loads(json.dumps(message)))
        return Session(self.engine, Coach(LocalModel("none", "none")), self.profile, Book(), send)

    async def asyncTearDown(self):
        self.game.close()
        await self.engine.stop()
        self.profile.db.close()
        self.folder.cleanup()

    async def judged(self, fen: str, san: str) -> dict:
        board = chess.Board(fen)
        look = await study(self.engine, board)
        return (await judge(self.engine, look, board.parse_san(san), Book()))[0]

    async def test_explains_mistakes(self):
        f = await self.judged("rnbqkbnr/ppp1pppp/8/3p4/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2", "Qg4")
        self.assertEqual((f["label"], f["theme"], f["reply"]["san"]), ("blunder", "hanging", "Bxg4"))
        self.assertEqual(f["reason"], "Your queen is not safe on g4: nothing protects it.")
        f = await self.judged("rnbqkbnr/pp1p1ppp/4p3/2p4Q/4P3/8/PPPP1PPP/RNB1KBNR w KQkq - 0 3", "Qxf7+")
        self.assertEqual((f["label"], f["theme"], f["reply"]["san"]), ("blunder", "bad_trade", "Kxf7"))
        f = await self.judged("rnbqkb1r/pp2pp1p/3p1np1/8/3NP3/2N1B3/PPP2PPP/R2QKB1R b KQkq - 1 6", "Ng4")  # Bb5+ wins a piece or the exchange
        self.assertEqual((f["label"], f["reply"]["san"]), ("blunder", "Bb5+"))
        self.assertNotIn(f["theme"], ("positional", "development"))
        f = await self.judged("7R/2bnk3/4n1p1/2PP4/p4q1N/P1p4K/6P1/8 w - - 0 45", "Ra8")
        self.assertEqual((f["label"], f["theme"]), ("blunder", "allowed_mate"))

    async def at(self, moves: str, **prefs) -> Session:
        """A game with White that has already reached the position after these moves."""
        await self.game.new_game({"colour": "white", "level": 3, "stop_on": "mistakes", **prefs})
        for san in moves.split():
            self.game.board.push_san(san)
        self.game._study()
        return self.game

    async def test_stalemate_is_explained(self):
        g = await self.at("e3 a5 Qh5 Ra6 Qxa5 h5 h4 Rah6 Qxc7 f6 Qxd7+ Kf7 Qxb7 Qd3 Qxb8 Qh7 Qxc8 Kg6")
        await g.play("c8e6")
        self.assertEqual((g.cards[-1]["label"], g.cards[-1]["theme"], g.cards[-1]["practice"]), ("blunder", "stalemate", True))
        self.assertEqual((g.status, g.result["result"], g.result["how"]), ("over", "draw", "stalemate"))
        self.assertEqual(g.result["result_line"], "You drew by stalemate, playing White, in 10 moves: I had no legal move and was not in check.")
        await g.talk
        self.assertIn("That is stalemate", g.result["say"]["text"])

    async def test_blunder_can_be_taken_back(self):
        g = await self.at("e4 e5 Qh5 Nc6")
        before = g.board.fen()
        await g.play("h5f7")
        self.assertEqual((g.status, g.cards[-1]["label"]), ("paused", "blunder"))
        await g.take_back()
        self.assertEqual((g.board.fen(), g.status, g.cards[-1]["taken_back"]), (before, "your_turn", True))
        await g.play("f1c4")
        self.assertEqual((g.status, g.board.ply()), ("your_turn", 6))

    async def test_counter_is_the_one_announced(self):
        g = await self.at("e4 e5 Qh5 Nc6", level=1)
        await g.play("h5f7")
        told = g.cards[-1]["reply"]["san"]
        await g.play_on()
        self.assertEqual((told, g.cards[-1]["answer"]["san"], g.status), ("Kxf7", "Kxf7", "your_turn"))

    async def test_unfinished_game_comes_back(self):
        g = self.game
        await g.new_game({"colour": "black", "level": 3, "stop_on": "mistakes"})
        await g.play("e7e5")
        while g.status == "paused":
            await g.play_on()
        again = self.session()
        self.assertEqual((again.board.fen(), again.status, len(again.cards)), (g.board.fen(), "your_turn", len(g.cards)))
        again.close()

    async def test_review_and_practice(self):
        g = await self.at("e4 e5 Qh5 Nc6", stop_on="never")
        await g.play("h5f7")
        await g.resign()
        await g.talk
        self.assertEqual((g.status, g.result["result"], g.result["counts"]["blunder"]), ("over", "loss", 1))
        self.assertIn("Qxf7+ on move 3", g.result["say"]["text"])
        self.assertEqual(self.profile.due_count(), 1)
        await g.practice.next()
        await g.practice.attempt("h5f7")
        self.assertEqual((self.sent[-1]["status"], self.sent[-1]["tried"]["good"]), ("try", False))
        look = await g.practice.look
        await g.practice.attempt(look.lines[0].moves[0].uci())
        self.assertEqual((self.sent[-1]["status"], self.profile.due_count()), ("solved", 0))

    async def test_survives_an_engine_crash(self):
        self.engine.transport.kill()
        await asyncio.sleep(0.3)
        self.assertTrue(await self.engine.lines(chess.Board(), depth=6))


class Server(unittest.IsolatedAsyncioTestCase):
    async def test_only_this_computer_may_connect(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            config = {**CONFIG, "model": "none"}
            async with TestClient(TestServer(server.build(config, True, Path(folder)), host="127.0.0.1")) as client:
                good = {"Host": f"localhost:{config['port']}"}
                self.assertEqual((await client.get("/", headers=good)).status, 200)
                self.assertEqual((await client.get("/", headers={"Host": "evil.example"})).status, 403)
                self.assertEqual((await client.get("/ws", headers={**good, "Origin": "http://evil.example"})).status, 403)
                async with client.ws_connect("/ws", headers={**good, "Origin": f"http://localhost:{config['port']}"}) as ws:
                    self.assertEqual((await ws.receive_json())["t"], "hello")


if __name__ == "__main__":
    unittest.main()
