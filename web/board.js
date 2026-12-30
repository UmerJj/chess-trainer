// The chess board: drawing, dragging, clicking, keyboard, arrows.
// It knows how to move pieces around but leaves the rules to the server.

const FILES = "abcdefgh";
const NAMES = { P: "pawn", N: "knight", B: "bishop", R: "rook", Q: "queen", K: "king" };
const SVG = "http://www.w3.org/2000/svg";

export function readFen(fen) {
  const position = new Map();
  fen.split(" ")[0].split("/").forEach((row, r) => {
    let f = 0;
    for (const ch of row) {
      if (/\d/.test(ch)) f += Number(ch);
      else position.set(FILES[f++] + (8 - r), (ch === ch.toUpperCase() ? "w" : "b") + ch.toUpperCase());
    }
  });
  return position;
}

// Plays a move that is already known to be legal.
export function applyMove(position, uci) {
  const next = new Map(position);
  const from = uci.slice(0, 2), to = uci.slice(2, 4);
  const piece = next.get(from);
  if (!piece) return next;
  next.delete(from);
  if (piece[1] === "P" && from[0] !== to[0] && !next.has(to)) next.delete(to[0] + from[1]); // en passant
  if (piece[1] === "K" && Math.abs(FILES.indexOf(from[0]) - FILES.indexOf(to[0])) === 2) { // castling
    const [a, b] = to[0] === "g" ? ["h", "f"] : ["a", "d"];
    next.set(b + from[1], next.get(a + from[1]));
    next.delete(a + from[1]);
  }
  next.set(to, uci[4] ? piece[0] + uci[4].toUpperCase() : piece);
  return next;
}

export class Board {
  constructor(root, onMove) {
    this.root = root;
    this.onMove = onMove;
    this.flipped = false;
    this.position = new Map();
    this.legal = {};
    this.selected = null;
    this.pieces = []; // {square, code, el}
    this.squares = new Map();

    this.grid = document.createElement("div");
    this.grid.className = "squares";
    this.layer = document.createElement("div");
    this.layer.className = "pieces";
    this.arrows = document.createElementNS(SVG, "svg");
    this.arrows.setAttribute("viewBox", "0 0 8 8");
    this.arrows.setAttribute("class", "arrows");
    this.arrows.setAttribute("aria-hidden", "true");
    root.append(this.grid, this.layer, this.arrows);
    this.buildSquares();

    root.addEventListener("pointerdown", (e) => this.down(e));
    root.addEventListener("pointermove", (e) => this.move(e));
    root.addEventListener("pointerup", (e) => this.up(e));
    root.addEventListener("pointercancel", () => this.dropBack());
    root.addEventListener("keydown", (e) => this.key(e));
    root.addEventListener("click", (e) => this.press(e));
  }

  buildSquares() {
    this.grid.replaceChildren();
    this.squares.clear();
    for (let row = 0; row < 8; row++) {
      for (let col = 0; col < 8; col++) {
        const file = this.flipped ? 7 - col : col, rank = this.flipped ? row + 1 : 8 - row;
        const name = FILES[file] + rank;
        const el = document.createElement("button");
        el.type = "button";
        el.className = `sq ${(file + rank) % 2 ? "dark" : "light"}`;
        el.tabIndex = -1;
        if (row === 7) el.dataset.file = FILES[file];
        if (col === 0) el.dataset.rank = rank;
        this.squares.set(name, el);
        this.grid.append(el);
      }
    }
    this.squares.get(this.flipped ? "e7" : "e2").tabIndex = 0;
  }

  place(square) {
    const file = FILES.indexOf(square[0]), rank = Number(square[1]);
    return this.flipped ? [7 - file, rank - 1] : [file, 8 - rank];
  }

  // Everything the board shows. `position` is a Map from readFen or applyMove.
  show(view) {
    const { position, flipped = false, legal = {}, last = null, check = null, arrows = [], ring = null } = (this.view = view);
    if (flipped !== this.flipped) {
      this.flipped = flipped;
      this.buildSquares();
      this.pieces.forEach((p) => this.put(p, true));
    }
    this.legal = legal;
    this.root.classList.toggle("live", Object.keys(legal).length > 0);
    if (this.selected && !legal[this.selected]) this.selected = null;
    this.setPieces(position);
    for (const [name, el] of this.squares) {
      el.classList.toggle("last", !!last && last.includes(name));
      el.classList.toggle("check", name === check);
      el.classList.toggle("ring", name === ring);
      const code = position.get(name);
      el.setAttribute("aria-label", code ? `${name}, ${code[0] === "w" ? "white" : "black"} ${NAMES[code[1]]}` : name);
    }
    this.markTargets();
    this.drawArrows(arrows);
  }

  setPieces(position) {
    this.position = position;
    const todo = new Map(position);
    const loose = [];
    for (const p of this.pieces) {
      if (todo.get(p.square) === p.code) todo.delete(p.square);
      else loose.push(p);
    }
    for (const [square, code] of todo) {
      // Slide a matching piece over if there is one, otherwise put a new one down.
      const i = loose.findIndex((p) => p.code === code);
      if (i >= 0) {
        const [p] = loose.splice(i, 1);
        p.square = square;
        this.put(p);
      } else {
        const el = document.createElement("div");
        el.className = "piece";
        el.innerHTML = `<svg viewBox="0 0 45 45" aria-hidden="true"><use href="#${code}"/></svg>`;
        const p = { square, code, el };
        this.put(p, true);
        this.layer.append(el);
        this.pieces.push(p);
      }
    }
    for (const p of loose) p.el.remove();
    this.pieces = this.pieces.filter((p) => !loose.includes(p));
  }

  put(p, instantly = false) {
    const [x, y] = this.place(p.square);
    p.el.classList.toggle("still", instantly);
    p.el.style.transform = `translate(${x * 100}%, ${y * 100}%)`;
    if (instantly) requestAnimationFrame(() => p.el.classList.remove("still"));
  }

  markTargets() {
    const targets = this.selected ? this.legal[this.selected] || [] : [];
    for (const [name, el] of this.squares) {
      el.classList.toggle("selected", name === this.selected);
      el.classList.toggle("can", targets.includes(name) && !this.position.has(name));
      el.classList.toggle("take", targets.includes(name) && this.position.has(name));
    }
  }

  drawArrows(list) {
    this.arrows.replaceChildren();
    for (const { from, to, kind } of list) {
      const [x1, y1] = this.place(from).map((v) => v + 0.5), [x2, y2] = this.place(to).map((v) => v + 0.5);
      const length = Math.hypot(x2 - x1, y2 - y1), ux = (x2 - x1) / length, uy = (y2 - y1) / length;
      const tip = [x2 - ux * 0.08, y2 - uy * 0.08], neck = [x2 - ux * 0.46, y2 - uy * 0.46];
      const start = [x1 + ux * 0.28, y1 + uy * 0.28];
      const at = (p, side, out) => `${p[0] - uy * side * out},${p[1] + ux * side * out}`;
      const shape = document.createElementNS(SVG, "polygon");
      shape.setAttribute("class", `arrow ${kind}`);
      shape.setAttribute("points", [at(start, 1, 0.09), at(neck, 1, 0.09), at(neck, 1, 0.25), `${tip[0]},${tip[1]}`,
        at(neck, -1, 0.25), at(neck, -1, 0.09), at(start, -1, 0.09)].join(" "));
      this.arrows.append(shape);
    }
  }

  // ---- input

  squareAt(e) {
    const box = this.root.getBoundingClientRect();
    const col = Math.floor(((e.clientX - box.left) / box.width) * 8), row = Math.floor(((e.clientY - box.top) / box.height) * 8);
    if (col < 0 || col > 7 || row < 0 || row > 7) return null;
    return this.flipped ? FILES[7 - col] + (row + 1) : FILES[col] + (8 - row);
  }

  down(e) {
    if (e.button || e.target.closest(".promote")) return;
    const square = this.squareAt(e);
    if (!square) return;
    e.preventDefault();
    this.squares.get(square).focus({ preventScroll: true });
    if (this.selected && this.legal[this.selected]?.includes(square)) return this.tryMove(this.selected, square);
    if (!this.legal[square]) {
      this.selected = null;
      return this.markTargets();
    }
    this.wasSelected = this.selected === square;
    this.selected = square;
    this.markTargets();
    this.drag = { square, piece: this.pieces.find((p) => p.square === square), x: e.clientX, y: e.clientY, moving: false };
    this.root.setPointerCapture(e.pointerId);
  }

  move(e) {
    if (!this.drag) return;
    const d = this.drag;
    if (!d.moving && Math.hypot(e.clientX - d.x, e.clientY - d.y) < 5) return;
    d.moving = true;
    const box = this.root.getBoundingClientRect(), size = box.width / 8;
    d.piece.el.classList.add("dragging");
    d.piece.el.style.transform = `translate(${e.clientX - box.left - size / 2}px, ${e.clientY - box.top - size / 2}px)`;
    const over = this.squareAt(e);
    for (const [name, el] of this.squares) el.classList.toggle("over", name === over && !!this.legal[d.square]?.includes(name));
  }

  up(e) {
    if (!this.drag) return;
    const { square, moving } = this.drag;
    const target = this.squareAt(e);
    this.dropBack(moving && this.legal[square]?.includes(target) ? target : null);
    if (moving && this.legal[square]?.includes(target)) this.tryMove(square, target);
    else if (!moving && this.wasSelected) {
      this.selected = null;
      this.markTargets();
    }
  }

  dropBack(target = null) {
    if (!this.drag) return;
    const p = this.drag.piece;
    p.el.classList.remove("dragging");
    if (target) { // stay where it was dropped instead of sliding from its old square
      const [x, y] = this.place(target);
      p.el.classList.add("still");
      p.el.style.transform = `translate(${x * 100}%, ${y * 100}%)`;
    } else this.put(p);
    for (const el of this.squares.values()) el.classList.remove("over");
    this.drag = null;
  }

  key(e) {
    const names = [...this.squares.keys()];
    const now = names.findIndex((n) => this.squares.get(n) === document.activeElement);
    if (now < 0) return;
    const step = { ArrowLeft: now % 8 ? -1 : 0, ArrowRight: now % 8 < 7 ? 1 : 0, ArrowUp: now > 7 ? -8 : 0, ArrowDown: now < 56 ? 8 : 0 }[e.key];
    if (step !== undefined) {
      e.preventDefault();
      e.stopPropagation();
      this.squares.get(names[now]).tabIndex = -1;
      const el = this.squares.get(names[now + step]);
      el.tabIndex = 0;
      el.focus();
    } else if (e.key === "Escape" && this.selected) {
      this.selected = null;
      this.markTargets();
    }
  }

  // Enter, Space and screen readers click without a pointer. Real clicks were handled on the way down.
  press(e) {
    const square = [...this.squares].find(([, el]) => el === e.target)?.[0];
    if (e.detail || !square) return;
    if (this.selected && this.legal[this.selected]?.includes(square)) return this.tryMove(this.selected, square);
    this.selected = this.legal[square] && this.selected !== square ? square : null;
    this.markTargets();
  }

  async tryMove(from, to) {
    const piece = this.position.get(from);
    let uci = from + to;
    this.selected = null;
    if (piece?.[1] === "P" && (to[1] === "8" || to[1] === "1")) {
      const choice = await this.askPromotion(to, piece[0]);
      if (!choice) {
        this.pieces.forEach((p) => this.put(p)); // a dragged pawn goes back to its square
        return this.show(this.view);
      }
      uci += choice;
    }
    this.legal = {};
    this.root.classList.remove("live");
    this.setPieces(applyMove(this.position, uci));
    this.markTargets();
    this.onMove(uci);
  }

  askPromotion(square, color) {
    return new Promise((done) => {
      const box = document.createElement("div");
      box.className = "promote";
      box.setAttribute("role", "dialog");
      box.setAttribute("aria-label", "Turn the pawn into");
      const [x, y] = this.place(square);
      box.style.left = `${x * 12.5}%`;
      box.style[y === 0 ? "top" : "bottom"] = "0";
      const close = (value) => {
        box.remove();
        done(value);
      };
      for (const t of ["Q", "R", "B", "N"]) {
        const b = document.createElement("button");
        b.type = "button";
        b.setAttribute("aria-label", NAMES[t]);
        b.innerHTML = `<svg viewBox="0 0 45 45" aria-hidden="true"><use href="#${color}${t}"/></svg>`;
        b.addEventListener("click", () => close(t.toLowerCase()));
        box.append(b);
      }
      box.addEventListener("keydown", (e) => {
        if (e.key === "Escape") close(null);
        e.stopPropagation();
      });
      this.root.append(box);
      box.firstChild.focus();
    });
  }
}
