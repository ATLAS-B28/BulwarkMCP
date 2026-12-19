// Everything from the API is untrusted text (client-chosen tool names, reasons, ...),
// so this page only ever uses textContent / createElement, never innerHTML.
const $ = (id) => document.getElementById(id);
const SVGNS = "http://www.w3.org/2000/svg";
const DECISIONS = ["allow", "deny", "block", "flag", "rate_limited", "unauthenticated", "error"];
const INTERVENTIONS = new Set(["deny", "block", "flag", "rate_limited", "unauthenticated"]);
const LABEL = { allow: "Allowed", deny: "Denied", block: "Blocked", flag: "Flagged",
                rate_limited: "Rate limited", unauthenticated: "Unauthenticated", error: "Errors" };

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function svg(tag, attrs) {
  const e = document.createElementNS(SVGNS, tag);
  Object.entries(attrs || {}).forEach(([k, v]) => e.setAttribute(k, v));
  return e;
}
const known = (d) => (DECISIONS.includes(d) ? d : "error");
const num = (n) => (n >= 10000 ? (n / 1000).toFixed(1) + "k" : String(n));
function ago(iso) {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 5) return "just now";
  if (s < 90) return Math.round(s) + "s ago";
  if (s < 5400) return Math.round(s / 60) + "m ago";
  if (s < 129600) return Math.round(s / 3600) + "h ago";
  return Math.round(s / 86400) + "d ago";
}
function chip(decision) { return el("span", LABEL[decision] || decision, "chip " + known(decision)); }

// "scan: a,b,c" becomes one chip per matched rule; any other reason stays plain text.
function reasonNode(reason) {
  const box = el("span");
  if (!reason) return box;
  const m = /^scan:\s*(.+)$/.exec(reason);
  if (!m) { box.textContent = reason; return box; }
  const wrap = el("span", null, "chips");
  m[1].split(",").map((r) => r.trim()).filter(Boolean).forEach((r) => wrap.append(el("span", r.replace(/_/g, " "), "chip rule")));
  return wrap;
}

function renderTiles(s) {
  const box = $("tiles"); box.replaceChildren();
  const d = s.decisions || {};
  const iv = DECISIONS.filter((k) => INTERVENTIONS.has(k)).reduce((n, k) => n + (d[k] || 0), 0);
  const pct = (n) => (s.total ? Math.round((n / s.total) * 100) + "% of requests" : "no traffic yet");
  const tile = (label, value, sub, tone) => {
    const t = el("div", null, "tile"); if (tone) t.style.setProperty("--tone", "var(--" + tone + ")");
    t.append(el("small", label), el("b", value), el("em", sub)); box.append(t);
  };
  tile("Requests", num(s.total), "last " + s.window_minutes + " min", "accent");
  tile("Allowed", num(d.allow || 0), pct(d.allow || 0), "allow");
  tile("Interventions", num(iv), pct(iv), "deny");
  tile("Scanner blocks", num(d.block || 0), (d.flag || 0) + " flagged", "block");
  tile("Rate limited", num(d.rate_limited || 0), (d.unauthenticated || 0) + " unauthenticated", "rate_limited");
  tile("p95 latency", s.latency_ms.p95 === null ? "-" : s.latency_ms.p95 + " ms", "median " + (s.latency_ms.p50 === null ? "-" : s.latency_ms.p50 + " ms"), "accent");
}

function renderDonut(s) {
  const box = $("donut"); box.replaceChildren();
  const R = 60, C = 2 * Math.PI * R;
  const g = svg("svg", { viewBox: "0 0 160 160", class: "donut", role: "img", "aria-label": "Breakdown of gateway decisions" });
  g.append(svg("circle", { cx: 80, cy: 80, r: R, class: "track" }));
  let offset = 0;
  DECISIONS.forEach((d) => {
    const n = (s.decisions || {})[d] || 0;
    if (!n || !s.total) return;
    const len = (C * n) / s.total;
    const seg = svg("circle", { cx: 80, cy: 80, r: R, class: "seg " + d, "stroke-dasharray": len + " " + (C - len),
                                "stroke-dashoffset": -offset, transform: "rotate(-90 80 80)" });
    const tip = svg("title"); tip.textContent = LABEL[d] + ": " + n; seg.append(tip);
    g.append(seg); offset += len;
  });
  const big = svg("text", { x: 80, y: 82, class: "big" }); big.textContent = num(s.total);
  const sub = svg("text", { x: 80, y: 98, class: "sub" }); sub.textContent = s.total ? "requests" : "no data";
  g.append(big, sub);

  const legend = el("ul", null, "legend");
  DECISIONS.forEach((d) => {
    const n = (s.decisions || {})[d] || 0; if (!n) return;
    const li = el("li"); li.append(el("i", null, "dot " + d), el("div", LABEL[d]),
      el("span", n + " · " + Math.round((n / s.total) * 100) + "%")); legend.append(li);
  });
  box.append(g, legend);
}

function renderTimeline(s) {
  const box = $("timeline"); box.replaceChildren();
  const windowSec = s.window_minutes * 60;
  const bucketSec = Math.max(60, s.window_minutes);            // at most ~60 bars
  const n = Math.ceil(windowSec / bucketSec);
  const first = Math.floor(Date.now() / 1000 / bucketSec) * bucketSec - (n - 1) * bucketSec;
  const buckets = Array.from({ length: n }, () => ({ total: 0, iv: 0 }));
  (s.timeline || []).forEach((t) => {
    const i = Math.floor((t.minute - first) / bucketSec);
    if (i >= 0 && i < n) { buckets[i].total += t.total; buckets[i].iv += t.interventions; }
  });
  const max = Math.max(1, ...buckets.map((b) => b.total));
  buckets.forEach((b, i) => {
    const when = new Date((first + i * bucketSec) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const bar = el("div", null, b.total ? "bar" : "bar empty");
    bar.title = when + ": " + b.total + " requests" + (b.iv ? ", " + b.iv + " intervened" : "");
    if (b.total) {
      bar.style.height = Math.max(4, (b.total / max) * 100) + "%";
      const ok = el("div", null, "ok"); ok.style.flexGrow = b.total - b.iv;
      const iv = el("div", null, "iv"); iv.style.flexGrow = b.iv;
      bar.append(iv, ok);
    }
    box.append(bar);
  });
  $("axis-start").textContent = new Date(first * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  $("axis-peak").textContent = "peak " + max + " per " + (bucketSec >= 3600 ? bucketSec / 3600 + " h" : bucketSec / 60 + " min");
}

function renderBars(box, rows, nameKey, countKey, emptyMsg) {
  box.replaceChildren();
  if (!rows.length) { box.append(el("div", emptyMsg, "empty")); return; }
  const max = Math.max(...rows.map((r) => r[countKey]));
  rows.forEach((r) => {
    const row = el("div", null, "brow");
    const track = el("div", null, "track"), fill = el("div", null, "fill");
    fill.style.width = Math.max(3, (r[countKey] / max) * 100) + "%";
    const ok = el("div", null, "ok"); ok.style.flexGrow = r[countKey] - r.interventions;
    const iv = el("div", null, "iv"); iv.style.flexGrow = r.interventions;
    fill.append(ok, iv); track.append(fill);
    const count = el("span", String(r[countKey]), "num");
    if (r.interventions) { count.append(" · "); count.append(el("b", r.interventions + " stopped")); }
    const name = el("span", r[nameKey], "name"); name.title = r[nameKey];
    row.append(name, track, count); box.append(row);
  });
}

function renderLatency(s) {
  const box = $("latency"); box.replaceChildren();
  const l = s.latency_ms;
  if (l.max === null) { box.append(el("div", "no latency data yet", "empty")); return; }
  [["median", l.p50], ["p95", l.p95], ["slowest", l.max]].forEach(([label, v]) => {
    const row = el("div", null, "brow"), track = el("div", null, "track"), fill = el("div", null, "fill");
    fill.style.width = Math.max(3, (v / l.max) * 100) + "%"; fill.append(el("div", null, "ok")); track.append(fill);
    row.append(el("span", label, "name"), track, el("span", v + " ms", "num")); box.append(row);
  });
}

function renderInterventions(events) {
  const box = $("interventions"); box.replaceChildren();
  if (!events.length) { box.append(el("div", "Nothing has been stopped in this view. The gateway has not had to step in.", "empty")); return; }
  events.forEach((x) => {
    const item = el("div", null, "item " + known(x.decision));
    const what = el("div", null, "what");
    what.append(el("div", (x.client || "anonymous") + " · " + (x.rpc_method || x.path || "-") + (x.tool ? " · " + x.tool : "")));
    if (x.reason) { const c = el("div", null, "chips"); c.append(reasonNode(x.reason)); what.append(c); }
    item.append(chip(x.decision), what, el("span", ago(x.ts), "meta"));
    box.append(item);
  });
}

function renderEvents(events) {
  const table = $("events"); table.replaceChildren();
  if (!events.length) {
    const tr = el("tr"), td = el("td", "no events yet — send some traffic through the gateway", "empty"); td.colSpan = 8; tr.append(td); table.append(tr); return;
  }
  const head = el("tr");
  ["time", "client", "rpc method", "tool", "decision", "status", "ms", "reason"].forEach((h) => head.append(el("th", h)));
  table.append(head);
  events.forEach((x) => {
    const tr = el("tr", null, (INTERVENTIONS.has(x.decision) ? "iv " : "") + known(x.decision));
    const reason = el("td", null, "reason"); reason.append(reasonNode(x.reason));
    const dec = el("td"); dec.append(chip(x.decision));
    [new Date(x.ts).toLocaleTimeString(), x.client || "-", x.rpc_method || "-", x.tool || ""].forEach((t) => tr.append(el("td", t)));
    tr.append(dec, el("td", String(x.status)), el("td", x.duration_ms == null ? "" : String(Math.round(x.duration_ms * 10) / 10)), reason);
    table.append(tr);
  });
}

let busy = false;
async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(url + " -> " + r.status);
  return r.json();
}
async function refresh() {
  if (busy) return; busy = true;
  try {
    const win = $("window").value, dec = $("decision-filter").value;
    const [s, ev, iv, h] = await Promise.all([
      getJSON("/api/summary?minutes=" + win),
      getJSON("/api/events?limit=100" + (dec ? "&decision=" + encodeURIComponent(dec) : "")),
      getJSON("/api/events?limit=8&interventions=true"),
      getJSON("/api/health"),
    ]);
    renderTiles(s); renderDonut(s); renderTimeline(s);
    renderBars($("tools"), s.tools, "tool", "calls", "no tool calls yet");
    renderBars($("clients"), s.clients, "client", "requests", "no clients yet");
    renderLatency(s); renderInterventions(iv.events); renderEvents(ev.events);
    $("live").className = "live ok";
    $("status").textContent = h.events + " events stored" + (h.log_exists ? "" : " · log file not found: " + h.log_path);
  } catch (err) {
    $("live").className = "live bad";
    $("status").textContent = "monitor API unreachable";
  } finally { busy = false; }
}

DECISIONS.forEach((d) => { const o = el("option", LABEL[d]); o.value = d; $("decision-filter").append(o); });
$("window").addEventListener("change", refresh);
$("decision-filter").addEventListener("change", refresh);
refresh(); setInterval(refresh, 3000);