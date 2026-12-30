"""Chess Trainer: play Stockfish, get coached by a small local model."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "vendor"))  # the python-chess library ships with the app
