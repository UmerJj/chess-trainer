// Two small line charts, both with a crosshair, a tooltip and keyboard access.
const SVG = "http://www.w3.org/2000/svg";

const make = (tag, attrs = {}, text) => {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (text != null) el.textContent = text;
  return el;
};

// points: [{x, y, title, detail, mark, label, pick}] with y in percent, in order of x
function lineChart({ points, low = 0, high = 100, ticks, height = 132, baseline, name, onPick, endLabel }) {
  const box = document.createElement("div");
  box.className = "chart";
  const tip = document.createElement("div");
  tip.className = "tip";
  tip.hidden = true;
  const svg = make("svg", { role: "img", tabindex: 0, "aria-label": name });
  box.append(svg, tip);
  let width = 0, at = -1, cursor, sx, sy;

  function draw() {
    width = box.clientWidth;
    if (!width) return;
    const left = 34, right = endLabel ? 40 : 10, top = 12, bottom = 8;
    const first = points[0]?.x ?? 0, span = (points.at(-1)?.x ?? 1) - first || 1;
    sx = (x) => left + ((x - first) / span) * (width - left - right);
    sy = (y) => top + ((high - y) / (high - low)) * (height - top - bottom);
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("height", height);
    svg.replaceChildren();
    for (const t of ticks) {
      svg.append(make("line", { class: "grid", x1: left, x2: width - right, y1: sy(t), y2: sy(t) }));
      svg.append(make("text", { class: "tick", x: left - 8, y: sy(t) + 4, "text-anchor": "end" }, t));
    }
    if (points.length > 1) {
      const path = points.map((p, i) => `${i ? "L" : "M"}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join("");
      const floor = sy(baseline ?? low);
      svg.append(make("path", { class: "wash", d: `${path}L${sx(points.at(-1).x)},${floor}L${sx(first)},${floor}Z` }));
      svg.append(make("path", { class: "line", d: path }));
    }
    const placed = [];
    for (const p of points) {
      if (!p.mark) continue;
      const cx = sx(p.x), cy = sy(p.y);
      svg.append(make("circle", { class: `dot ${p.mark}`, cx, cy, r: 5 }));
      if (!p.label) continue;
      // The line falls into these points from the upper left, so the space to the right is free.
      const wide = p.label.length * 7.5, before = cx + 9 + wide > width - right;
      const from = before ? cx - 9 - wide : cx + 9, y = cy + (before ? 4 : -7);
      if (placed.some((q) => Math.abs(q.y - y) < 15 && from < q.from + q.wide + 5 && from + wide > q.from - 5)) continue;
      placed.push({ from, wide, y });
      svg.append(make("text", { class: "name", x: before ? cx - 9 : cx + 9, y, "text-anchor": before ? "end" : "start" }, p.label));
    }
    if (endLabel && points.length) {
      const p = points.at(-1);
      svg.append(make("text", { class: "name", x: sx(p.x) + 10, y: sy(p.y) + 4 }, endLabel));
    }
    cursor = make("line", { class: "cursor", y1: top, y2: height - bottom, visibility: "hidden" });
    svg.append(cursor);
  }

  function point(i) {
    at = i;
    const p = points[i];
    if (!p || !sx) return;
    cursor.setAttribute("x1", sx(p.x));
    cursor.setAttribute("x2", sx(p.x));
    cursor.setAttribute("visibility", "visible");
    tip.replaceChildren();
    const value = document.createElement("b"), title = document.createElement("span");
    value.textContent = `${Math.round(p.y)}%`;
    title.textContent = p.title;
    tip.append(value, title);
    if (p.detail) {
      const detail = document.createElement("span");
      detail.textContent = p.detail;
      tip.append(detail);
    }
    tip.hidden = false;
    const x = sx(p.x), half = tip.offsetWidth / 2;
    tip.style.left = `${Math.min(width - half, Math.max(half, x))}px`;
  }
  function leave() {
    at = -1;
    tip.hidden = true;
    cursor?.setAttribute("visibility", "hidden");
  }
  const nearest = (e) => {
    const x = e.clientX - svg.getBoundingClientRect().left;
    return points.reduce((best, p, i) => (Math.abs(sx(p.x) - x) < Math.abs(sx(points[best].x) - x) ? i : best), 0);
  };
  if (points.length) {
    svg.addEventListener("pointermove", (e) => point(nearest(e)));
    svg.addEventListener("pointerleave", leave);
    svg.addEventListener("blur", leave);
    svg.addEventListener("focus", () => at < 0 && point(points.length - 1));
    svg.addEventListener("keydown", (e) => {
      const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (step) {
        e.preventDefault();
        e.stopPropagation();
        point(Math.min(points.length - 1, Math.max(0, at + step)));
      } else if (e.key === "Enter" && at >= 0) onPick?.(points[at]);
    });
    if (onPick) {
      svg.classList.add("pickable");
      svg.addEventListener("click", (e) => onPick(points[nearest(e)]));
    }
  }
  new ResizeObserver(draw).observe(box);
  return box;
}

export function winChart(points, onPick) {
  return lineChart({ points, ticks: [0, 50, 100], baseline: 50, name: "Your winning chances after each move, in percent", onPick });
}

export function accuracyChart(points) {
  const low = Math.max(0, Math.floor((Math.min(...points.map((p) => p.y)) - 5) / 20) * 20);
  const ticks = [];
  for (let t = low; t <= 100; t += 20) ticks.push(t);
  return lineChart({ points, low, ticks, height: 180, name: "Your accuracy in each game, in percent",
    endLabel: points.length ? `${Math.round(points.at(-1).y)}%` : "" });
}
