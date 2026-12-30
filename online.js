// Gives app.js something that looks like its WebSocket, with the trainer in a worker behind it.
const panel = document.getElementById("panel");
function note(title, text) {
  const card = Object.assign(document.createElement("section"), { className: "card" });
  card.setAttribute("role", "status");
  card.append(Object.assign(document.createElement("h2"), { textContent: title }), Object.assign(document.createElement("p"), { textContent: text }));
  panel.replaceChildren(card);
}

globalThis.onlineTrainer = () => {
  const link = { readyState: 0, send: (text) => worker.postMessage(text) };
  const worker = new Worker(new URL("worker.js", import.meta.url), { type: "module" });
  const failed = (why) => note("The trainer could not start", `Please check your connection and reload the page. It needs a recent version of Chrome, Edge, Firefox or Safari. (${why})`);
  worker.onmessage = ({ data: { kind, text } }) => {
    if (kind === "message") {
      if (!link.readyState) { link.readyState = 1; link.onopen?.(); }
      link.onmessage?.({ data: text });
    } else if (kind === "loading") note("Setting up the board", "The first visit downloads about 16 MB, so it can take a minute. After that it is quicker.");
    else if (kind === "busy") note("Already open in another tab", "Close the other Chess Trainer tab and this one will continue by itself.");
    else if (kind === "failed") failed(text);
  };
  worker.onerror = (e) => { if (!link.readyState) failed(e.message || "the trainer's files did not load"); };
  return link;
};
note("Setting up the board", "One moment.");
await import("./app.js");
