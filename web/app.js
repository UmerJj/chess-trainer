import { Board, applyMove, readFen } from "./board.js";
import { accuracyChart, winChart } from "./charts.js";

const START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
const LABELS = {
  great: ["!", "Great find", "good"], best: ["✓", "Best move", "good"], good: ["", "Good", "plain"], book: ["", "Book move", "plain"],
  inaccuracy: ["?!", "Inaccuracy", "warning"], mistake: ["?", "Mistake", "serious"], blunder: ["??", "Blunder", "critical"],
};
const BAD = ["inaccuracy", "mistake", "blunder"];
const VALUE = { P: 1, N: 3, B: 3, R: 5, Q: 9 };

// Everything the page knows. `picked` is a past move being looked at, `demo` a line being played on the board.
const S = { tab: "play", hello: null, game: null, cards: new Map(), coach: "off", due: 0, picked: null, demo: null, setup: false,
  practice: null, tried: null, progress: null, flip: false, choice: null, leaving: false };

const $ = (id) => document.getElementById(id);
function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat(3).filter((x) => x != null && x !== false && x !== ""));
  return el;
}
const btn = (text, onclick, kind = "", more = {}) => h("button", { type: "button", class: `btn ${kind}`, onclick, ...more }, text);
const big = (text) => text.charAt(0).toUpperCase() + text.slice(1);
const told = (move) => `${move.san}${move.clause ? ` ${move.clause}` : ""}.`;
const colorOf = (side) => (side === "white" ? "w" : "b");

// ---------------------------------------------------------------- talking to the trainer

let ws;
function connect() {
  ws = globalThis.onlineTrainer?.() ?? new WebSocket(`ws://${location.host}/ws`); // see online/online.js
  ws.onopen = () => ($("offline").hidden = true);
  ws.onmessage = (e) => receive(JSON.parse(e.data));
  ws.onclose = () => {
    $("offline").hidden = false;
    setTimeout(connect, 1500);
  };
}
const ask = (what, more = {}) => ws.readyState === 1 && ws.send(JSON.stringify({ do: what, ...more }));

function receive(m) {
  switch (m.t) {
    case "hello":
      Object.assign(S, { hello: m, coach: m.coach, due: m.due, cards: new Map(m.cards.map((c) => [c.id, c])), game: m.state });
      S.choice = { ...m.prefs };
      if (S.tab === "progress") ask("progress");
      break;
    case "state":
      if (S.game && m.moves.length !== S.game.moves.length) {
        S.picked = null;
        S.leaving = false;
        stopDemo();
      }
      S.game = m;
      break;
    case "card": S.cards.set(m.card.id, m.card); break;
    case "cards": S.cards = new Map(m.cards.map((c) => [c.id, c])); break;
    case "say": {
      const card = S.cards.get(m.id);
      if (!card) return;
      card.say = { text: m.text, by: m.by, done: m.done };
      return fillSay(`say-${m.id}`, card.say, card);
    }
    case "review_say":
      if (S.game?.result) S.game.result.say = { text: m.text, by: m.by, done: m.done };
      return fillSay("say-review", m);
    case "coach": S.coach = m.status; return renderCoach();
    case "due": S.due = m.due; break;
    case "progress": S.progress = m; break;
    case "practice": S.practice = m; S.tried = m.tried || null; S.due = m.due; stopDemo(); break;
  }
  render();
}

// ---------------------------------------------------------------- the board

const board = new Board($("board"), (uci) => {
  if (S.tab === "practice") return ask("practice_move", { uci });
  S.picked = null;
  ask("move", { uci });
});

function playDemo(kind, fen, line, owner) {
  if (S.demo && S.demo.kind === kind && S.demo.owner === owner) {
    stopDemo();
    return render();
  }
  stopDemo();
  S.demo = { kind, owner, start: readFen(fen), line, step: 0 };
  const next = () => {
    if (!S.demo || S.demo.step >= S.demo.line.length) return;
    S.demo.step++;
    renderBoard();
    S.demo.timer = setTimeout(next, 1100);
  };
  S.demo.timer = setTimeout(next, 900);
  render();
}
function stopDemo() {
  clearTimeout(S.demo?.timer);
  S.demo = null;
}

const arrow = (uci, kind) => ({ from: uci.slice(0, 2), to: uci.slice(2, 4), kind });
const ends = (uci) => (uci ? [uci.slice(0, 2), uci.slice(2, 4)] : null);

function boardView() {
  const side = S.tab === "practice" ? S.practice?.you : S.game?.you;
  const flipped = (side === "black") !== (S.flip && S.tab === "play");
  if (S.demo) {
    const { start, line, step, kind } = S.demo;
    const position = line.slice(0, step).reduce(applyMove, start);
    const ahead = step === 0 ? line[0] : null;
    return { position, flipped, last: ends(line[step - 1]), arrows: ahead ? [arrow(ahead, kind)] : [] };
  }
  if (S.tab === "practice") {
    const p = S.practice;
    if (!p || p.status === "empty") return { position: readFen(START), flipped };
    if (S.tried) return { position: readFen(S.tried.fen), flipped, last: ends(S.tried.uci), arrows: S.tried.reply ? [arrow(S.tried.reply.uci, "counter")] : [] };
    const arrows = p.best ? [arrow(p.best.uci, "better")] : [];
    return { position: readFen(p.fen), flipped, legal: p.legal, check: p.check, arrows };
  }
  const g = S.game;
  if (!g) return { position: readFen(START) };
  if (S.picked != null) {
    const n = S.picked, move = g.moves[n], card = S.cards.get(move.card);
    const arrows = card && BAD.includes(card.label) && card.reply ? [arrow(card.reply.uci, "counter")] : [];
    return { position: readFen(move.fen), flipped, last: ends(move.uci), arrows };
  }
  const arrows = [];
  const card = latestCard();
  if (g.status === "paused" && card?.reply) arrows.push(arrow(card.reply.uci, "counter"));
  if (g.hint.to) arrows.push({ from: g.hint.from, to: g.hint.to, kind: "hint" });
  return { position: readFen(g.fen), flipped, legal: g.legal, last: ends(g.moves.at(-1)?.uci), check: g.check, arrows, ring: g.hint.from };
}

function renderBoard() {
  board.show(boardView());
  renderStrips();
}

function taken(position, side) {
  // Pieces this side has captured, and how far ahead it is.
  const start = { P: 8, N: 2, B: 2, R: 2, Q: 1 }, foe = colorOf(side) === "w" ? "b" : "w";
  const count = (c, t) => [...position.values()].filter((p) => p === c + t).length;
  const icons = Object.keys(start).map((t) => [foe + t, Math.max(0, start[t] - count(foe, t))]).filter(([, n]) => n);
  const worth = (c) => Object.keys(VALUE).reduce((sum, t) => sum + VALUE[t] * count(c, t), 0);
  return { icons, lead: worth(colorOf(side)) - worth(foe) };
}

function strip(el, name, note, side, status) {
  const { icons, lead } = side ? taken(board.position, side) : { icons: [], lead: 0 };
  const pieces = h("span", { class: "taken" });
  pieces.innerHTML = icons.map(([c, n]) => `<i>${`<svg viewBox="0 0 45 45" aria-hidden="true"><use href="#${c}"/></svg>`.repeat(n)}</i>`).join("");
  if (lead > 0) pieces.append(h("span", {}, `+${lead}`));
  el.replaceChildren(h("b", {}, name), note ? h("small", {}, note) : "", pieces, status || "");
}

function renderStrips() {
  const g = S.game, name = S.hello?.prefs.name || "You";
  const live = g && !["idle", "over"].includes(g.status);
  if (S.tab === "practice") {
    const side = S.practice?.you || "white";
    strip($("topStrip"), "Practice", "from your own games");
    strip($("bottomStrip"), name, "", null, S.practice?.status === "try" && !S.tried ? h("span", { class: "say-now go" }, `Find a better move for ${side}`) : null);
    $("chance").style.visibility = "hidden";
    return;
  }
  const you = g?.you || "white", foe = you === "white" ? "black" : "white";
  const back = S.demo || S.picked != null
    ? btn("Back to the game", () => { S.picked = null; stopDemo(); render(); }) : null;
  const thinking = { my_turn: "Choosing a move", checking: "Looking at your move" }[g?.status];
  const [mine, theirs] = S.flip ? ["topStrip", "bottomStrip"] : ["bottomStrip", "topStrip"];
  strip($(theirs), "Trainer", g ? g.level_name : "", foe, back || (thinking ? h("span", { class: "say-now" }, thinking) : null));
  strip($(mine), name, g?.opening && live ? g.opening : "", you,
    g?.status === "your_turn" ? h("span", { class: "say-now go" }, g.check ? "You are in check" : "Your move") : null);
  const wins = g?.wins || [], now = wins.slice(0, S.picked != null ? S.picked + 2 : undefined).findLast((w) => w != null) ?? 50;
  const bar = $("chance");
  bar.style.visibility = "";
  bar.className = `chance ${S.flip ? foe : you}`; // the colour that fills it from the bottom
  bar.title = `Your winning chances: ${Math.round(now)}%`;
  bar.firstElementChild.style.height = `${S.flip ? 100 - now : now}%`;
}

// ---------------------------------------------------------------- the trainer's panel

const latestCard = () => [...S.cards.values()].at(-1);

function badge(label) {
  const [sign, text, tone] = LABELS[label];
  return h("span", { class: `badge ${tone}` }, sign && h("i", { "aria-hidden": "true" }, sign), text);
}

function lineRow(kind, title, move, fen, owner) {
  const on = S.demo?.kind === kind && S.demo.owner === owner;
  return h("button", { type: "button", class: `line-row ${kind}`, "aria-pressed": String(on), onclick: () => playDemo(kind, fen, move.line_uci, owner) },
    h("span", {}, h("span", { class: "key" }, title), h("b", {}, move.san), move.clause ? ` ${move.clause}.` : ""),
    h("span", { class: "play" }, on ? "Stop" : "Show me"));
}

const after = (card) => boardToFen(applyMove(readFen(card.fen), card.uci));
function boardToFen(position) {
  let out = "";
  for (let r = 8; r; r--) {
    let gap = 0;
    for (const f of "abcdefgh") {
      const p = position.get(f + r);
      if (!p) gap++;
      else {
        out += (gap || "") + (p[0] === "w" ? p[1] : p[1].toLowerCase());
        gap = 0;
      }
    }
    out += (gap || "") + (r > 1 ? "/" : "");
  }
  return out;
}

function sayBox(id, say) {
  const el = h("div", { class: "say", id });
  fillSay(id, say, null, el);
  return el;
}
function fillSay(id, say, card, el = $(id)) {
  if (!el) return;
  el.hidden = say.done && !say.text;
  el.classList.toggle("waiting", !say.done);
  const who = say.by === "notes" ? "Trainer's notes" : "Your coach";
  if (!el.firstChild) el.append(h("p", { class: "who" }), h("p", { class: "text", "aria-live": "polite" }));
  el.firstChild.textContent = who;
  el.lastChild.textContent = say.text + (say.done ? "" : " ");
}

function moveCard(card, live) {
  const bad = BAD.includes(card.label);
  const reason = bad ? card.reason
    : card.label === "book" ? (card.opening ? `This is the ${card.opening}.` : "A well known opening move.")
    : card.label === "great" ? `${card.played.clause ? `This ${card.played.clause}. ` : ""}No other move came close.`
    : card.played.clause ? `This ${card.played.clause}.`
    : card.label === "best" ? "That is what I would have played too." : "A sound move.";
  const rows = [];
  if (bad && card.reply) rows.push(lineRow("counter", card.answer ? "How I countered" : "How I will counter", card.reply, after(card), card.id));
  if (bad && card.best) rows.push(lineRow("better", "What you should have played", card.best, card.fen, card.id));
  if (!bad && card.answer) rows.push(lineRow("answer", "My answer", card.answer, after(card), card.id));
  return h("section", { class: "card" },
    h("header", {}, h("h2", {}, `${card.number} ${card.san}`), badge(card.label)),
    h("p", {}, reason),
    rows.length ? h("div", { class: "lines" }, rows) : null,
    card.choice && live ? h("div", { class: "actions" },
      btn("Take it back", () => ask("take_back"), "main"), btn("Play on", () => ask("play_on"))) : null,
    card.taken_back ? h("p", { class: "muted small" }, "You took this move back, so it is your turn again.") : null,
    sayBox(`say-${card.id}`, card.say));
}

function introCard(g) {
  const first = g.moves.at(-1);
  const focus = S.hello.focus;
  return h("section", { class: "card" },
    h("h2", {}, first ? `I start with ${first.san}` : "Your move"),
    h("p", {}, "Play what you think is best. After each move I tell you what I think of it, how I will answer, and what I would have played in your place."),
    focus ? h("p", {}, h("b", {}, "Your focus today: "), focus.habit, ` ${focus.title} cost you ${times(focus.times)} in your last ${focus.games === 1 ? "game" : `${focus.games} games`}.`) : null);
}
const times = (n) => ({ 1: "once", 2: "twice" })[n] || `${n} times`;

function hintBox(hint) {
  if (!hint.stage) return null;
  const next = [null, "Which piece?", "Show the move"][hint.stage];
  return h("section", { class: "hint", role: "status" }, h("p", {}, hint.text), next ? btn(next, () => ask("hint")) : null);
}

function moveList(g) {
  if (!g.moves.length) return null;
  const list = h("section", { class: "moves", "aria-label": "Moves" });
  g.moves.forEach((m, i) => {
    if (i % 2 === 0) list.append(h("span", { class: "no" }, `${i / 2 + 1}.`));
    const [sign, text, tone] = LABELS[m.label] || [];
    list.append(h("button", { type: "button", "aria-current": S.picked === i || (S.picked == null && i === g.moves.length - 1) ? "true" : null,
      onclick: () => pick(i) }, m.san, sign ? h("i", { class: `mark ${tone}`, title: text }, sign) : null));
  });
  queueMicrotask(() => {
    const now = list.querySelector("[aria-current]");
    if (now) list.scrollTop = now.offsetTop - list.offsetTop - list.clientHeight + 48;
  });
  return list;
}

function pick(i) {
  stopDemo();
  S.picked = i === S.game.moves.length - 1 && S.game.status !== "over" ? null : i;
  render();
}

function reviewCard(r) {
  const c = r.counts;
  const tally = [["good", "good or better", "good", "✓"], ["inaccuracy", "inaccuracies", "warning", "?!"], ["mistake", "mistakes", "serious", "?"], ["blunder", "blunders", "critical", "??"]];
  const g = S.game;
  const costly = new Set(r.moments.slice(0, 2).map((m) => m.card));
  const points = g.wins.map((w, n) => {
    if (w == null) return null;
    const move = g.moves[n - 1], card = move && S.cards.get(move.card);
    const label = card && ["mistake", "blunder"].includes(card.label) ? card.label : null;
    return { x: n, y: w, title: move ? `after ${Math.ceil(n / 2)}${n % 2 ? "." : "..."} ${move.san}` : "at the start", detail: label && LABELS[label][1], mark: label,
      label: costly.has(card?.id) ? move.san : null };
  }).filter(Boolean);
  const title = { win: "You won", loss: "I won this one", draw: "A draw" }[r.result];
  return h("section", { class: "card" },
    h("header", {}, h("h2", {}, title), h("span", { class: "muted" }, `by ${r.how}`)),
    r.accuracy != null ? h("div", { class: "figures" }, h("span", { class: "big" }, `${Math.round(r.accuracy)}%`),
      h("span", {}, "accuracy on first tries", r.average != null ? h("span", { class: "muted" }, `, ${Math.round(r.average)}% in recent games`) : "")) : null,
    h("div", { class: "tally" }, tally.filter(([k]) => c[k]).map(([k, text, tone, sign]) => h("span", {}, h("i", { class: `mark ${tone}` }, sign), `${c[k]} ${c[k] === 1 && k !== "good" ? LABELS[k][1].toLowerCase() : text}`))),
    sayBox("say-review", r.say),
    points.length > 3 ? h("div", {}, h("p", { class: "small muted" }, "Your winning chances, move by move"), winChart(points, (p) => p.x && pick(p.x - 1))) : null,
    r.moments.length ? h("div", { class: "lines" }, r.moments.map((m) => h("button", { type: "button", class: "line-row counter", onclick: () => pickCard(m.card) },
      h("span", {}, h("span", { class: "key" }, `Move ${m.move}, ${LABELS[m.label][1].toLowerCase()}`), h("b", {}, m.san), ` ${m.reason}`), h("span", { class: "play" }, "Look again")))) : null,
    h("div", { class: "actions" }, btn("New game", openSetup, "main"), S.due ? btn(`Practise ${S.due} ${S.due === 1 ? "position" : "positions"}`, () => go("practice")) : null));
}

function pickCard(id) {
  const i = S.game.moves.findIndex((m) => m.card === id);
  if (i >= 0) return pick(i);
  S.old = id; // the move was taken back, so it is not in the list of moves
  const card = S.cards.get(id);
  playDemo("counter", after(card), card.reply?.line_uci || [], id);
}

function openSetup() {
  S.setup = true;
  S.choice = { ...S.hello.prefs };
  render();
}

function setupCard() {
  const c = S.choice, levels = S.hello.levels;
  const choose = (key, options) => h("div", { class: "pick" }, options.map(([value, text]) =>
    h("label", {}, h("input", { type: "radio", name: key, value, checked: c[key] === value, onchange: () => (c[key] = value) }), h("span", {}, text))));
  const out = h("output", {}, levels[c.level - 1].name), note = h("p", { class: "small muted" }, levels[c.level - 1].note);
  const running = !["idle", "over"].includes(S.game.status);
  const form = h("form", { class: "card setup", onsubmit: (e) => {
    e.preventDefault();
    c.name = form.elements.who.value;
    S.hello.prefs = { ...S.hello.prefs, ...c };
    Object.assign(S, { setup: false, picked: null, flip: false });
    stopDemo();
    ask("new_game", c);
  } },
    h("div", {}, h("h2", {}, "New training game"), h("p", { class: "muted" }, "I play against you and coach you at the same time.")),
    h("label", { class: "field" }, h("span", {}, "Your name"), h("input", { type: "text", name: "who", value: c.name, maxlength: 24, placeholder: "Optional", autocomplete: "off" })),
    h("fieldset", { class: "field" }, h("legend", {}, "You play"), choose("colour", [["white", "White"], ["black", "Black"], ["random", "Random"]])),
    h("div", { class: "field" }, h("span", { id: "levelName" }, "How strong should I play?"),
      h("div", { class: "level-row" }, h("input", { type: "range", min: 1, max: levels.length, value: c.level, "aria-labelledby": "levelName", oninput: (e) => {
        c.level = Number(e.target.value);
        out.textContent = levels[c.level - 1].name;
        note.textContent = levels[c.level - 1].note;
        e.target.setAttribute("aria-valuetext", levels[c.level - 1].name);
      } }), out), note),
    h("fieldset", { class: "field" }, h("legend", {}, "Stop me and let me try again after"), choose("stop_on", [["mistakes", "Mistakes"], ["blunders", "Blunders only"], ["never", "Never"]])),
    h("div", { class: "actions" }, h("button", { type: "submit", class: "btn main" }, "Start game"),
      running || S.game.status === "over" ? btn("Cancel", () => { S.setup = false; render(); }, "quiet") : null));
  return form;
}

function playPanel() {
  const g = S.game;
  if (S.setup || g.status === "idle") return [setupCard()];
  const over = g.status === "over";
  let main;
  if (S.picked != null) {
    const card = S.cards.get(g.moves[S.picked].card);
    const before = S.picked > 0 ? S.cards.get(g.moves[S.picked - 1].card) : null;
    main = card ? moveCard(card, false) : before ? moveCard(before, false)
      : h("section", { class: "card" }, h("h2", {}, `I played ${g.moves[S.picked].san}`));
  } else if (over) main = reviewCard(g.result);
  else if (g.status === "checking") {
    const m = g.moves.at(-1);
    main = h("section", { class: "card" }, h("h2", {}, `${Math.ceil(g.moves.length / 2)}${g.moves.length % 2 ? "." : "..."} ${m.san}`), h("p", { class: "muted" }, "Let me look at that."));
  } else main = latestCard() ? moveCard(latestCard(), g.status === "paused") : introCard(g);
  const mine = g.status === "your_turn";
  const canUndo = g.status === "paused" || (mine && g.moves.length >= 2);
  return [
    mine && S.picked == null ? hintBox(g.hint) : null,
    main,
    S.leaving && !over ? h("div", { class: "actions controls" }, h("span", { id: "leaving" }, "Resign this game?"),
      btn("Yes, resign", () => { S.leaving = false; ask("resign"); render(); }, "main", { "aria-describedby": "leaving" }),
      btn("No", () => { S.leaving = false; render(); $("resign")?.focus(); })) :
    h("div", { class: "actions controls" },
      over ? null : btn("Hint", () => { S.picked = null; stopDemo(); ask("hint"); }, "", { disabled: !mine || g.hint.stage >= 3 }),
      over || g.status === "paused" ? null : btn("Take back", () => ask("take_back"), "", { disabled: !canUndo }),
      btn("Flip", () => { S.flip = !S.flip; render(); }, "quiet", { title: "Turn the board around", "aria-label": "Flip the board" }),
      over ? null : btn("Resign", () => { S.leaving = true; render(); $("leaving").nextSibling.focus(); }, "quiet", { id: "resign", disabled: !g.moves.length }),
      over ? null : btn("New game", openSetup, "quiet")),
    moveList(g),
  ];
}

function practicePanel() {
  const p = S.practice;
  if (!p) return [h("section", { class: "card" }, h("p", { class: "muted" }, "Looking for a position."))];
  if (p.status === "empty") {
    return [h("section", { class: "card" }, h("h2", {}, "Nothing to practise right now"),
      h("p", {}, "When you make a mistake in a game, the position comes here so you can solve it. Solved positions come back after a few days, to make sure they stick."),
      h("div", { class: "actions" }, btn("Play a game", () => go("play"), "main")))];
  }
  const t = S.tried;
  const more = btn("Next position", () => ask("practice_next"), "main");
  const parts = [h("header", {}, h("h2", {}, p.status === "solved" ? `Yes, ${t.san}` : p.status === "shown" ? `The move was ${p.best.san}` : t ? `Not ${t.san}` : "Find a better move"))];
  if (p.status === "solved") parts.push(h("p", {}, t.clause ? `It ${t.clause}.` : "That holds everything together."), h("p", { class: "muted" }, `In your game you played ${p.played}.`), h("div", { class: "actions" }, more));
  else if (p.status === "shown") parts.push(h("div", { class: "lines" }, lineRow("better", "What works here", p.best, p.fen, "practice")), h("div", { class: "actions" }, more));
  else if (t) {
    parts.push(h("p", {}, t.reason), t.reply ? h("div", { class: "lines" }, lineRow("counter", "How I would counter", t.reply, t.fen, "practice")) : "",
      h("div", { class: "actions" }, btn("Try again", () => { S.tried = null; stopDemo(); render(); }, "main"), btn("Show me", () => { S.tried = null; ask("practice_show"); })));
  } else {
    parts.push(h("p", {}, `On ${new Date(p.when).toLocaleDateString(undefined, { day: "numeric", month: "long" })} you played ${p.played} here, and it went wrong. What would you play now?`),
      h("div", { class: "actions" }, btn("Show me", () => ask("practice_show")), btn("Skip", () => ask("practice_next"), "quiet")));
  }
  return [h("section", { class: "card" }, parts), h("p", { class: "muted small" }, `${p.due} ${p.due === 1 ? "position" : "positions"} waiting`)];
}

function progressView() {
  const p = S.progress;
  if (!p) return [h("section", { class: "card" }, h("p", { class: "muted" }, "Collecting your games."))];
  if (!p.games.length) {
    return [h("section", { class: "card" }, h("h2", {}, "No finished games yet"), h("p", {}, "Finish a game of at least five moves and your accuracy and habits will show up here."),
      h("div", { class: "actions" }, btn("Play a game", () => go("play"), "main")))];
  }
  const day = (g) => new Date(g.started).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  const scored = p.games.filter((g) => g.accuracy != null).reverse();
  const mean = (list) => list.reduce((s, g) => s + g.accuracy, 0) / list.length;
  const now = scored.slice(-5), then = scored.slice(-10, -5);
  const change = then.length ? Math.round(mean(now) - mean(then)) : null;
  const most = Math.max(1, ...p.habits.map((x) => x.now));
  return [
    h("section", { class: "card" }, h("h2", {}, "Accuracy"),
      h("div", { class: "figures" }, h("span", { class: "big" }, `${Math.round(mean(now))}%`),
        h("span", {}, now.length > 1 ? `average over your last ${now.length} games` : "in your first game",
          change != null ? h("span", { class: "muted" }, change === 0 ? ", the same as the games before" : `, ${Math.abs(change)} points ${change > 0 ? "up" : "down"} on the ones before`) : "")),
      scored.length > 1 ? accuracyChart(scored.map((g, i) => ({ x: i, y: g.accuracy, mark: "game", title: `${day(g)}, ${S.hello.levels[g.level - 1].name}`, detail: { win: "Won", loss: "Lost", draw: "Drawn" }[g.result] }))) : null),
    h("section", { class: "card" }, h("h2", {}, "What costs you the most"),
      p.habits.length ? h("p", { class: "muted small" }, `Mistakes and blunders in your last ${p.recent === 1 ? "game" : `${p.recent} games`}, by cause`) : h("p", {}, "No mistakes or blunders on record. Try a stronger level."),
      p.habits.map((x) => h("div", { class: "habit" },
        h("div", {}, h("b", {}, x.title), h("p", { class: "small muted" }, x.habit, p.earlier ? ` ${big(times(x.before)).replace("0 times", "Never")} in the ${p.earlier === 1 ? "game" : `${p.earlier} games`} before.` : "")),
        h("div", { class: "bar" }, h("i", { style: `width:${(x.now / most) * 70}%` }), x.now)))),
    h("section", { class: "card" }, h("h2", {}, "Games"),
      h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Date", "You played", "Level", "Result"].map((x) => h("th", {}, x)), h("th", { class: "num" }, "Moves"), h("th", { class: "num" }, "Accuracy"))),
        h("tbody", {}, p.games.map((g) => h("tr", {}, h("td", {}, day(g)), h("td", {}, big(g.colour)), h("td", {}, S.hello.levels[g.level - 1].name),
          h("td", {}, `${{ win: "Won", loss: "Lost", draw: "Drawn" }[g.result]} by ${g.reason}`), h("td", { class: "num" }, g.moves), h("td", { class: "num" }, g.accuracy == null ? "" : `${Math.round(g.accuracy)}%`))))))),
  ];
}

// ---------------------------------------------------------------- putting it on the page

function renderCoach() {
  const el = $("coachStatus");
  el.dataset.status = S.coach;
  el.textContent = { ready: "Coach is ready", starting: "Coach is waking up", off: "Coach is asleep", missing: "Coach model not installed, using notes", online: "Running in your browser", failed: "Coach could not start, using notes" }[S.coach] || "";
  el.title = S.hello?.model ? `Language model: ${S.hello.model}, running on this computer` : "";
}

function go(tab) {
  S.tab = tab;
  S.tried = null;
  stopDemo();
  if (tab === "progress") ask("progress");
  if (tab === "practice") ask("practice_next");
  render();
}

function render() {
  if (!S.hello) return;
  $("main").dataset.tab = S.tab;
  for (const b of document.querySelectorAll("[data-tab]")) if (b.tagName === "BUTTON") b.toggleAttribute("aria-current", b.dataset.tab === S.tab);
  $("due").hidden = !S.due;
  $("due").textContent = S.due;
  const progress = S.tab === "progress";
  $("table").hidden = $("panel").hidden = progress;
  $("progress").hidden = !progress;
  renderCoach();
  if (progress) return $("progress").replaceChildren(...progressView());
  renderBoard();
  $("panel").replaceChildren(...(S.tab === "practice" ? practicePanel() : playPanel()).filter(Boolean));
}

for (const b of document.querySelectorAll("nav [data-tab]")) b.addEventListener("click", () => go(b.dataset.tab));
document.addEventListener("keydown", (e) => {
  if (S.tab !== "play" || !S.game?.moves.length || e.target.matches("input, select, svg")) return;
  const last = S.game.moves.length - 1, at = S.picked ?? last;
  if (e.key === "ArrowLeft" && at > 0) pick(at - 1);
  else if (e.key === "ArrowRight" && S.picked != null) pick(Math.min(last, at + 1));
  else if (e.key === "Escape" && (S.picked != null || S.demo)) {
    S.picked = null;
    stopDemo();
    render();
  }
});

const sprite = document.createElement("div");
sprite.hidden = true;
sprite.innerHTML = await (await fetch("pieces.svg")).text();
document.body.prepend(sprite);
board.show({ position: readFen(START) });
connect();
