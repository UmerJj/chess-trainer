# Chess Trainer

Play chess against a trainer that explains your moves while you play.

**[Play it in your browser](https://umerjj.github.io/chess-trainer/)**, or install it on your PC to get
the coach that puts everything into personal words.

| | In your browser | On your PC |
|---|---|---|
| Reason, counter, better move, hints, practice, progress | yes | yes |
| Coach | plain notes | a small language model |
| Opponent and analysis | Stockfish 19 lite | full Stockfish 19 |
| Your games are kept in | that browser only | `data/progress.db` |

Neither needs an account, and your games are not sent anywhere. The rest of this page is about the PC
version, unless it says otherwise.

## Set up on a new computer

Made for Windows with Python 3.11 or newer; tested only on Windows 11.

1. `python -m pip install -r requirements.txt`
2. Download [Stockfish](https://stockfishchess.org/download/).
3. For the coach (optional): download [llama.cpp](https://github.com/ggml-org/llama.cpp/releases) and
   `Qwen3.5-2B-Q4_K_M.gguf` from [Hugging Face](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF) (1.3 GB).
   Without them you get plain notes.
4. Copy `config.example.json` to `config.json` and fill in where those files are.

## Start and stop

Double-click `Chess Trainer.bat`. Your browser opens at <http://localhost:8642>.
To stop, close the black window. It also closes itself half an hour after you close the page.

The coach needs a few seconds to wake up, or longer when the PC is busy or short of memory. You can
already play during that time: until it is ready, you get its notes in plain words.

## What you get

- **After each move**: how good it was, how I will counter it, and what you should have played, with
  a "Show me" button that plays the line on the board.
- **After a mistake** the game pauses. Take the move back and find a better one, or play on and see
  the counter happen: I always play exactly the move I announced.
- **Your coach** puts it into personal words, and remembers which habits keep costing you.
- **Eight levels**, from first steps to master. I answer every mistake with my best move, because
  that is the lesson, but on the first three levels I ease off when I am ahead, so you get your chances.
- **Hints** in three steps: an idea, then the piece, then the move.
- **After the game**: your accuracy, a chart of your winning chances, the moments that mattered, and
  one habit for the next game.
- **Practise** brings your own mistakes back after 1, 3, 7, 16 and 35 days, until you solve them.
- **Progress** shows your accuracy over time and which habits are getting better.

You can play with the mouse or the keyboard. The arrow keys step through the moves of a game.

## How it works

| Part | Job |
|---|---|
| Stockfish 19 | Plays against you at the level you choose, and measures every move |
| `trainer/insight.py` | Finds out *why* a move was good or bad: loose pieces, forks, pins, missed mates and so on |
| Qwen3.5 2B (language model) | Says those facts in personal words |

A language model this small does not understand chess, so it is never asked to. It only gets facts
that were worked out from the board, and every sentence it writes is checked against them before
you see it. A sentence that fails the check is replaced with a plain one.

While the coach is awake, the program uses about 1.5 GB of memory. Half of that is the model file,
which Windows can drop whenever other programs need the room. The coach goes to sleep after 15
minutes without a move, or 3 minutes after you close the page, and gives the memory back.

A comment takes about 10 seconds, and longer when other programs keep the processor busy. You never
have to wait for it: the reason, my counter and the better move are there after a second or two.

## Settings

`config.json` holds the paths of Stockfish, llama.cpp and the model, and how many processor threads
they may use. To try another model, point `model` at another chat model in GGUF format; its first
start takes about half a minute longer, because it reads its instructions once. If the model is
missing, the trainer still works and shows its plain notes.

Your games and progress are in `data/progress.db`. Delete that file to start from zero.
`data/coach` is the coach's saved memory of its instructions (about 70 MB). It is made again if you
delete it.

## Tests

    python -W ignore -m unittest tests.test_trainer

## The online version

`online/` runs the same Python code in the browser with [Pyodide](https://pyodide.org), next to a small
Stockfish. `python online/build.py` puts it together in `dist/`, which any plain web host can serve;
`sh online/publish.sh` also puts it on GitHub Pages. To try it on your own PC:

    python -m http.server 8650 --bind 127.0.0.1 --directory dist

The first visit downloads about 16 MB. Clearing the browser's site data deletes the games.

## Credits

- [Stockfish](https://stockfishchess.org) (GPL-3.0) and [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT), installed separately
- [Qwen3.5 2B](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF) (Apache-2.0), installed separately
- [Stockfish.js](https://github.com/nmrugg/stockfish.js) 19.0.2 (GPL-3.0), in `online/stockfish/`; [Pyodide](https://pyodide.org) (MPL-2.0), loaded from jsDelivr
- [python-chess](https://github.com/niklasf/python-chess) by Niklas Fiekas (GPL-3.0), in `vendor/`
- Piece drawings by Colin M.L. Burnett (GFDL, BSD and GPL)
- Opening names from [Lichess](https://github.com/lichess-org/chess-openings) (CC0)

Because python-chess is included, this program is under the GPL-3.0, see `LICENSE`.
