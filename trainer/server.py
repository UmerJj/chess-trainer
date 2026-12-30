"""The local web server: one page, one WebSocket, nothing leaves this PC."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import socket
import time
import urllib.request
import webbrowser
from pathlib import Path

from aiohttp import WSMsgType, web

from . import ROOT
from .coach import Coach
from .engine import Engine
from .llm import LocalModel
from .openings import Book
from .profile import Profile
from .session import Session

log = logging.getLogger("trainer")
WEB = ROOT / "web"
REST_AFTER = 180        # seconds without an open page before the model is unloaded
QUIET_AFTER = 15 * 60   # or with a page open that nobody uses
QUIT_AFTER = 30 * 60    # and before the whole program closes
CHECK_EVERY = 15


def load_config() -> dict:
    if not (ROOT / "config.json").exists():
        raise SystemExit("There is no config.json yet. Copy config.example.json to config.json and fill in the paths, as README.md explains.")
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


class App:
    def __init__(self, config: dict, stay: bool, data: Path):
        self.config, self.stay, self.data = config, stay, data
        self.pages: set[web.WebSocketResponse] = set()
        self.last_seen = self.last_used = time.monotonic()
        self.tasks: set[asyncio.Task] = set()

    # ---- life cycle
    async def start(self, _app) -> None:
        c, data = self.config, self.data
        self.engine = Engine(c["stockfish"], c["engine_threads"], c["engine_hash_mb"])
        log.info("%s is ready", await self.engine.start())
        self.model = LocalModel(c["llama_server"], c["model"], c["model_threads"], folder=data / "coach")
        self.model.on_status = lambda status: self.spawn(self.send({"t": "coach", "status": status, "model": self.model.name}))
        self.coach = Coach(self.model)
        self.session = Session(self.engine, self.coach, Profile(data / "progress.db"), Book(), self.send)
        self.spawn(self.watch())

    async def close(self, _app) -> None:
        for page in list(self.pages):
            await page.close()
        self.session.close()
        for t in list(self.tasks):
            t.cancel()
        await self.model.stop()
        await self.engine.stop()

    def spawn(self, job) -> asyncio.Task:
        async def guarded():
            try:
                await job
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("something went wrong")
        t = asyncio.get_running_loop().create_task(guarded())
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        return t

    async def wake_model(self) -> None:
        if self.model.status == "off":
            began = time.monotonic()
            await self.model.start(self.coach.primer())
            log.info("coach model: %s after %.1f s", self.model.status, time.monotonic() - began)

    async def watch(self) -> None:
        """Gives memory back when nobody is playing."""
        while True:
            await asyncio.sleep(CHECK_EVERY)
            if self.model.died:
                log.warning("the coach model stopped by itself, it starts again with the next move")
                await self.model.stop()
            now = time.monotonic()
            if self.pages:
                self.last_seen = now
            idle = now - self.last_seen
            if self.model.status == "ready" and (idle > REST_AFTER or now - self.last_used > QUIET_AFTER):
                log.info("nobody is playing, unloading the coach model")
                await self.model.stop()
            if idle > QUIT_AFTER and not self.stay:
                log.info("no page open for a while, closing")
                asyncio.get_running_loop().call_soon(leave)
                return

    # ---- talking to the page
    async def page(self, _request: web.Request) -> web.FileResponse:
        return web.FileResponse(WEB / "index.html")

    async def ping(self, _request: web.Request) -> web.Response:
        return web.Response(text="chess trainer")

    async def send(self, message: dict) -> None:
        text = json.dumps(message, ensure_ascii=False)
        for page in list(self.pages):
            try:
                await page.send_str(text)
            except (ConnectionError, RuntimeError):
                self.pages.discard(page)

    async def socket(self, request: web.Request) -> web.WebSocketResponse:
        page = web.WebSocketResponse(heartbeat=30)
        await page.prepare(request)
        await page.send_str(json.dumps(self.session.hello(), ensure_ascii=False))
        self.pages.add(page)
        self.last_used = time.monotonic()
        self.spawn(self.wake_model())
        try:
            async for msg in page:
                if msg.type == WSMsgType.TEXT:
                    self.spawn(self.handle(json.loads(msg.data)))
        finally:
            self.pages.discard(page)
            self.last_seen = time.monotonic()
        return page

    async def handle(self, m: dict) -> None:
        s = self.session
        self.last_used = time.monotonic()
        if m.get("do") == "new_game" and self.model.status == "failed":
            self.model.status = "off"  # the PC may have been too busy, so try again
        if m.get("do") in ("new_game", "move"):
            self.spawn(self.wake_model())
        match m.get("do"):
            case "new_game": await s.new_game(m)
            case "move": await s.play(str(m["uci"]))
            case "take_back": await s.take_back()
            case "play_on": await s.play_on()
            case "hint": await s.give_hint()
            case "resign": await s.resign()
            case "progress": await self.send({"t": "progress", **s.profile.progress()})
            case "practice_next": await s.practice.next()
            case "practice_move": await s.practice.attempt(str(m["uci"]))
            case "practice_show": await s.practice.show()


def leave() -> None:
    raise web.GracefulExit


def local_only(port: int):
    """Other websites must not be able to talk to the trainer."""
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    @web.middleware
    async def check(request: web.Request, handler):
        origin = request.headers.get("Origin")
        if request.host not in hosts or (origin and origin.removeprefix("http://") not in hosts):
            raise web.HTTPForbidden(text="This page is only for this computer.")
        response = await handler(request)
        if not isinstance(response, web.WebSocketResponse):
            response.headers["Cache-Control"] = "no-store"
        return response
    return check


def build(config: dict, stay: bool, data: Path) -> web.Application:
    trainer = App(config, stay, data)
    app = web.Application(middlewares=[local_only(config["port"])])
    app.router.add_get("/", trainer.page)
    app.router.add_get("/ping", trainer.ping)
    app.router.add_get("/ws", trainer.socket)
    app.router.add_static("/", WEB)
    app.on_startup.append(trainer.start)
    app.on_shutdown.append(trainer.close)
    return app


def already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/ping", timeout=1) as r:
            return r.read() == b"chess trainer"
    except OSError:
        return False


def main() -> None:
    ask = argparse.ArgumentParser(description="Chess Trainer")
    ask.add_argument("--no-browser", action="store_true", help="do not open the page")
    ask.add_argument("--stay", action="store_true", help="keep running when no page is open")
    args = ask.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    logging.getLogger("chess.engine").setLevel(logging.ERROR)

    config = load_config()
    port = config["port"]
    url = f"http://localhost:{port}"
    if already_running(port):
        print(f"Chess Trainer is already running at {url}")
        if not args.no_browser:
            webbrowser.open(url)
        return

    if not Path(config["stockfish"]).exists():
        raise SystemExit(f"Stockfish is not at {config['stockfish']}\nPlease correct the path in config.json.")
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            raise SystemExit(f"Another program is using port {port}. You can pick another port in config.json.") from None
    print("\n  Starting Chess Trainer...", flush=True)
    app = build(config, args.stay, ROOT / "data")

    async def opened(_app) -> None:
        print(f"\n  Chess Trainer is running at {url}\n  Close this window to stop it.\n", flush=True)
        if not args.no_browser:
            asyncio.get_running_loop().call_later(0.5, webbrowser.open, url)
    app.on_startup.append(opened)
    web.run_app(app, host="127.0.0.1", port=port, print=None, access_log=None)
