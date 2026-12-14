// Everything from the API is untrusted text (client-chosen tool names, reasons, ...),
// so the page only ever uses textContent / createElement, never innerHTML.
const $ = (id) => document.getElementById(id);
const DECISIONS = ["allow", "deny", "block", "flag", "rate_limited", "unauthenticated", "error"];

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function chip(decision) {
  const known = DECISIONS.includes(decision) ? decision : "error";
  return el("span", decision, "chip " + known);
}
function setRows(table, header, rows, emptyMsg) {
  table.replaceChildren();
  if (!rows.length) { const tr = el("tr"); const td = el("td", emptyMsg, "empty"); td.colSpan = header.length; tr.append(td); table.append(tr); return; }
  const head = el("tr"); header.forEach((h) => head.append(el("th", h))); table.append(head);
  rows.forEach((cells) => { const tr = el("tr"); cells.forEach((c) => { if (c instanceof Node) { const td = el("td"); td.append(c); tr.append(td); } else tr.append(el("td", c ?? "")); }); table.append(tr); });
}

function renderCards(s) {
  const box = $("cards"); box.replaceChildren();
  const add = (label, n, cls) => { const c = el("div", null, "card"); c.append(el("b", String(n)), el("small", label)); if (cls) c.style.borderLeft = "4px solid var(--" + cls + ")"; box.append(c); };
  add("requests", s.total);
  DECISIONS.forEach((d) => { if (s.decisions[d]) add(d.replace("_", " "), s.decisions[d], d); });
}
function renderTimeline(s) {
  const box = $("timeline"); box.replaceChildren();
  if (!s.timeline.length) { box.append(el("div", "no data in this window", "empty")); return; }
  const max = Math.max(...s.timeline.map((t) => t.total));
  s.timeline.forEach((t) => {
    const bar = el("div", null, "bar"); bar.style.height = Math.max(4, (t.total / max) * 100) + "%";
    bar.title = new Date(t.minute * 1000).toLocaleTimeString() + ": " + t.total + " requests, " + t.interventions + " interventions";
    if (t.interventions) { const i = el("i"); i.style.height = (t.interventions / t.total) * 100 + "%"; bar.append(i); }
    box.append(bar);
  });
}
function renderLatency(s) {
  const box = $("latency"); box.replaceChildren();
  [["p50", s.latency_ms.p50], ["p95", s.latency_ms.p95], ["max", s.latency_ms.max]].forEach(([k, v]) => {
    const row = el("div"); row.append(el("span", k), el("b", v === null ? "-" : v + " ms")); box.append(row);
  });
}

async function refresh() {
  try {
    const win = $("window").value, dec = $("decision-filter").value;
    const [s, e, h] = await Promise.all([
      fetch("/api/summary?minutes=" + win).then((r) => r.json()),
      fetch("/api/events?limit=100" + (dec ? "&decision=" + encodeURIComponent(dec) : "")).then((r) => r.json()),
      fetch("/api/health").then((r) => r.json()),
    ]);
    renderCards(s); renderTimeline(s); renderLatency(s);
    setRows($("clients"), ["client", "requests", "interventions"], s.clients.map((c) => [c.client, c.requests, c.interventions]), "no clients yet");
    setRows($("tools"), ["tool", "calls", "interventions"], s.tools.map((t) => [t.tool, t.calls, t.interventions]), "no tool calls yet");
    setRows($("events"), ["time", "client", "rpc method", "tool", "decision", "status", "ms", "reason"],
      e.events.map((x) => [new Date(x.ts).toLocaleTimeString(), x.client || "-", x.rpc_method || "-", x.tool || "", chip(x.decision), x.status, x.duration_ms == null ? "" : Math.round(x.duration_ms * 10) / 10, (() => { const r = el("span", x.reason || ""); return r; })()]),
      "no events yet — send some traffic through the gateway");
    $("status").textContent = h.events + " events stored" + (h.log_exists ? "" : " (log file not found: " + h.log_path + ")") + " · updated " + new Date().toLocaleTimeString();
  } catch (err) {
    $("status").textContent = "monitor API unreachable";
  }
}

DECISIONS.forEach((d) => { const o = el("option", d); o.value = d; $("decision-filter").append(o); });
$("window").addEventListener("change", refresh);
$("decision-filter").addEventListener("change", refresh);
refresh(); setInterval(refresh, 3000);