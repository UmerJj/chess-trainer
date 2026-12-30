"""Runs the small local language model through llama.cpp's server, on this PC only."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import socket
import subprocess
from pathlib import Path
from typing import AsyncIterator

import aiohttp

from . import leash
from .engine import QUIET

log = logging.getLogger("trainer")
PLAIN = {"chat_template_kwargs": {"enable_thinking": False}}


class LocalModel:
    """Starts on demand, answers one request at a time, and frees its memory when stopped.

    status: "missing" (files not there), "off", "starting", "ready" or "failed"
    """

    def __init__(self, server: str, model: str, threads: int = 4, context: int = 4096, folder: Path | None = None):
        """`folder` is where its log and its saved memory of the instructions go."""
        self.server, self.model = Path(server), Path(model)
        self.threads, self.context, self.folder = threads, context, folder
        self.status = "off" if self.server.exists() and self.model.exists() else "missing"
        self.key = secrets.token_hex(16)  # so other local programs and web pages cannot use it
        self.process: asyncio.subprocess.Process | None = None
        self.http: aiohttp.ClientSession | None = None
        self.on_status = lambda status: None
        self._busy = asyncio.Lock()

    @property
    def name(self) -> str:
        return self.model.stem

    @property
    def died(self) -> bool:
        return self.status == "ready" and self.process is not None and self.process.returncode is not None

    def _set(self, status: str) -> None:
        self.status = status
        self.on_status(status)

    async def start(self, primer: list[dict]) -> None:
        """Loads the model and has it read `primer`, the messages that every request begins with."""
        if self.status in ("starting", "ready", "missing"):
            return
        self._set("starting")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        out, keep = subprocess.DEVNULL, []
        if self.folder:
            self.folder.mkdir(parents=True, exist_ok=True)
            out, keep = (self.folder / "model.log").open("wb"), ["--slot-save-path", str(self.folder)]
        try:
            self.process = await asyncio.create_subprocess_exec(
                str(self.server), "-m", str(self.model), "--host", "127.0.0.1", "--port", str(port), "--api-key", self.key,
                "-t", str(self.threads), "-c", str(self.context), "-np", "1", "--reasoning", "off", "--no-ui", "--offline",
                "--cache-ram", "0", "--poll", "0",
                "--prio", "1",  # just above other programs, for the few seconds somebody waits for a comment
                "--no-repack",  # a little slower, but it halves the memory of its own: the rest is the model file, which Windows can drop and read again
                *keep,
                stdout=out, stderr=out, stdin=subprocess.DEVNULL, creationflags=QUIET)
        except OSError:
            self._set("failed")
            return
        finally:
            if self.folder:
                out.close()
        leash.hold(self.process.pid)
        self.http = aiohttp.ClientSession(headers={"Authorization": f"Bearer {self.key}"})
        if not await self._answers():
            await self.stop()
            self._set("failed")
            return
        try:
            await self._prime(primer)
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, ValueError, OSError) as e:
            log.info("the coach will read its instructions later: %s", e)
        if self.process:
            self._set("ready")

    async def _answers(self) -> bool:
        for _ in range(240):  # a cold start reads over a gigabyte from disk
            if self.process.returncode is not None:
                return False
            try:
                async with self.http.get(self.url + "/health", timeout=aiohttp.ClientTimeout(total=2)) as r:
                    if r.status == 200:
                        return True
            except (aiohttp.ClientError, asyncio.TimeoutError):
                pass
            await asyncio.sleep(0.5)
        return False

    async def _prime(self, primer: list[dict]) -> None:
        """Reading the instructions takes this PC half a minute. The model's memory of them is kept on disk, so that happens only once."""
        shown = await self._post("/apply-template", {"messages": primer + [{"role": "user", "content": "?"}], **PLAIN})
        text = shown["prompt"][:shown["prompt"].rindex("<|im_start|>")]
        made_of = f"{text}|{self.model.name}|{self.model.stat().st_size}|{self.server.stat().st_mtime_ns}|{self.context}"
        saved = hashlib.sha256(made_of.encode()).hexdigest()[:16] + ".memory"
        if self.folder and (self.folder / saved).exists():
            try:
                await self._post("/slots/0?action=restore", {"filename": saved})
                return
            except RuntimeError:
                pass  # damaged, so read again
        await self._post("/completion", {"prompt": text, "n_predict": 0, "cache_prompt": True, "id_slot": 0})
        if self.folder:
            for old in self.folder.glob("*.memory"):
                old.unlink()
            await self._post("/slots/0?action=save", {"filename": saved})

    async def _post(self, path: str, body: dict) -> dict:
        async with self.http.post(self.url + path, json=body, timeout=aiohttp.ClientTimeout(total=300)) as r:
            if r.status != 200:
                raise RuntimeError(f"model answered {r.status}: {(await r.text())[:300]}")
            return await r.json()

    async def stop(self) -> None:
        if self.http:
            await self.http.close()
            self.http = None
        if self.process and self.process.returncode is None:
            self.process.kill()
            await self.process.wait()
        self.process = None
        if self.status != "missing":
            self._set("off")

    async def stream(self, messages: list[dict], max_tokens: int = 120, temperature: float = 0.2) -> AsyncIterator[str]:
        """Yields pieces of text. Cancelling the caller stops the model right away."""
        if self.status != "ready":
            return
        body = {
            "messages": messages, "stream": True, "max_tokens": max_tokens, "temperature": temperature,
            "top_p": 0.9, "min_p": 0.05, "cache_prompt": True, **PLAIN,  # no repeat penalty: it has to repeat the notes
        }
        async with self._busy:
            async with self.http.post(self.url + "/v1/chat/completions", json=body,
                                      timeout=aiohttp.ClientTimeout(total=120)) as r:
                if r.status != 200:
                    raise RuntimeError(f"model answered {r.status}: {(await r.text())[:300]}")
                async for raw in r.content:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:") or line == "data: [DONE]":
                        continue
                    choice = (json.loads(line[5:]).get("choices") or [{}])[0]
                    piece = (choice.get("delta") or {}).get("content")
                    if piece:
                        yield piece
