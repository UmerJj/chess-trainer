// Runs the Python trainer (Pyodide) and starts Stockfish in a worker of its own.
import { loadPyodide } from "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs";

const DATA = "/data";
const tell = (kind, text) => postMessage({ kind, text });
const waiting = [];
let py, app, Pipe, engine;

// ---- games and progress are kept in this browser
let saveTimer, saving = false, again = false;
function save() {
  if (saving) return void (again = true);
  saving = true;
  py.FS.syncfs(false, (error) => {
    saving = false;
    if (error) console.error("could not save", error);
    if (again) { again = false; save(); }
  });
}
const saveSoon = () => { clearTimeout(saveTimer); saveTimer = setTimeout(save, 200); };

const bridge = {
  to_page(text) { tell("message", text); saveSoon(); },
  start_engine() {
    engine = new Worker(new URL("stockfish/stockfish-19-lite-single.js", import.meta.url));
    const mine = engine;
    mine.onmessage = (e) => { if (mine === engine) Pipe.current.heard(String(e.data)); };
    mine.onerror = (e) => { console.error("Stockfish stopped", e.message); if (mine === engine) Pipe.current?.lost(); };
  },
  to_engine(line) { engine?.postMessage(line); },
  stop_engine() { engine?.terminate(); engine = null; },
};

async function start() {
  const files = fetch(new URL("trainer.zip", import.meta.url)).then((r) => {
    if (!r.ok) throw new Error(`trainer.zip: ${r.status}`);
    return r.arrayBuffer();
  });
  files.catch(() => {}); // reported below, once Python is there
  py = await loadPyodide();
  py.unpackArchive(await files, "zip", { extractDir: "/app" });
  py.FS.mkdirTree(DATA);
  py.FS.mount(py.FS.filesystems.IDBFS, {}, DATA);
  await new Promise((done, fail) => py.FS.syncfs(true, (error) => (error ? fail(error) : done())));
  py.registerJsModule("bridge", bridge);
  py.runPython("import sys; sys.path.insert(0, '/app'); import trainer, trainer_online");
  const online = py.pyimport("trainer_online");
  app = online.app;
  Pipe = online.Pipe;
  await app.start(DATA);
  for (const text of waiting.splice(0)) app.receive(text);
}

onmessage = (e) => (app && !waiting.length ? app.receive(e.data) : waiting.push(e.data));

// Two open tabs would overwrite each other's games, so the second one waits for the first to close.
const late = setTimeout(() => tell("busy"), 1500);
navigator.locks.request("chess-trainer", async () => {
  clearTimeout(late);
  tell("loading");
  try {
    await start();
  } catch (error) {
    console.error(error);
    tell("failed", String(error?.message || error));
  }
  await new Promise(() => {}); // keep the lock until this tab closes
});
