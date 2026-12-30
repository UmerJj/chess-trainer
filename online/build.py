"""Puts the online version together in dist/, ready for any plain web host.

    python online/build.py
"""
import shutil
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DIST = ROOT / "dist"
SOURCE = "https://github.com/UmerJj/chess-trainer"
FOOTER = f"""  <footer class="about">Everything runs in your browser, and your games are saved only there.
    Free software under the <a href="LICENSE.txt">GPL-3.0</a>: <a href="{SOURCE}">source code</a>,
    with <a href="https://github.com/nmrugg/stockfish.js/tree/v19.0.2">Stockfish.js 19.0.2</a> and
    <a href="https://github.com/niklasf/python-chess">python-chess</a>.</footer>
"""
STYLE = """
/* online version */
.about { padding: 0 24px 24px; color: var(--ink-2); font-size: 0.82rem; text-align: center; }
.about a { color: inherit; }
"""
PARTS = [f"trainer/{n}.py" for n in ("__init__", "coach", "engine", "insight", "judge", "leash", "openings", "profile", "session")]
PARTS += [f"vendor/chess/{n}.py" for n in ("__init__", "engine", "pgn")] + ["data/openings.json", "LICENSE"]


def swap(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"expected this once: {old}"
    return text.replace(old, new)


shutil.rmtree(DIST, ignore_errors=True)
shutil.copytree(ROOT / "web", DIST)
shutil.copytree(HERE / "stockfish", DIST / "stockfish")
for name in ("online.js", "worker.js"):
    shutil.copy(HERE / name, DIST)
shutil.copy(ROOT / "LICENSE", DIST / "LICENSE.txt")
(DIST / ".nojekyll").touch()

page = (DIST / "index.html").read_text(encoding="utf-8")
page = swap(page, '<script type="module" src="app.js"></script>', '<script type="module" src="online.js"></script>')
page = swap(page, '  <p class="offline"', FOOTER + '\n  <p class="offline"')
(DIST / "index.html").write_text(page, encoding="utf-8", newline="\n")
with open(DIST / "style.css", "a", encoding="utf-8", newline="\n") as f:
    f.write(STYLE)

with zipfile.ZipFile(DIST / "trainer.zip", "w", zipfile.ZIP_DEFLATED) as z:
    z.write(HERE / "trainer_online.py", "trainer_online.py")
    for part in PARTS:
        z.write(ROOT / part, part)
print(f"dist/ is ready, {sum(f.stat().st_size for f in DIST.rglob('*') if f.is_file()) / 1e6:.1f} MB")
