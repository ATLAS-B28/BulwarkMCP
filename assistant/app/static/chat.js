// Model output is untrusted: it is rendered with textContent / createElement only, and links are limited to http(s).
const $ = (id) => document.getElementById(id);
const SUGGESTIONS = ["Write a polite email asking to reschedule a meeting",
                     "Plan a 3-day study schedule for learning Go",
                     "Explain how OAuth works in simple terms"];
let history = [], busy = false, enabled = false;

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function safeHttpUrl(raw) {
  try { const u = new URL(raw); return u.protocol === "http:" || u.protocol === "https:" ? u.href : null; } catch { return null; }
}
function linkify(text, parent) {
  const re = /https?:\/\/[^\s<>"'`]+/g;
  let last = 0, m;
  while ((m = re.exec(text)) !== null) {
    let url = m[0], trail = "";
    const cut = /[.,;:!?)\]}]+$/.exec(url);
    if (cut) { trail = cut[0]; url = url.slice(0, -trail.length); }
    const href = safeHttpUrl(url);
    parent.append(document.createTextNode(text.slice(last, m.index)));
    if (href) { const a = el("a", url); a.href = href; a.target = "_blank"; a.rel = "noopener noreferrer nofollow"; parent.append(a); }
    else parent.append(document.createTextNode(url));
    if (trail) parent.append(document.createTextNode(trail));
    last = m.index + m[0].length;
  }
  parent.append(document.createTextNode(text.slice(last)));
  return parent;
}
function bubble(cls, text) {
  const b = el("div", null, "msg " + cls);
  linkify(text, b); $("log").append(b); window.scrollTo({ top: document.body.scrollHeight }); return b;
}
function setBusy(on) {
  busy = on; $("send").disabled = on || !enabled; $("input").disabled = on || !enabled;
  if (!on && enabled) $("input").focus();
}

async function send(text) {
  text = text.trim();
  if (!text || busy || !enabled) return;
  $("suggestions").replaceChildren();
  bubble("user", text); $("input").value = "";
  const pending = bubble("note", "Thinking…");
  setBusy(true);
  try {
    const r = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" },
                                         body: JSON.stringify({ message: text, history: history.slice(-30) }) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request failed (" + r.status + ")");
    pending.remove(); bubble("assistant", data.reply);
    history.push({ role: "user", content: text }, { role: "assistant", content: data.reply });
    history = history.slice(-30);
  } catch (err) {
    pending.remove(); bubble("note error", "Sorry: " + err.message);
  } finally { setBusy(false); }
}

function resetChat() { history = []; $("log").replaceChildren(); showSuggestions(); }
function showSuggestions() {
  const box = $("suggestions"); box.replaceChildren();
  SUGGESTIONS.forEach((s) => { const b = el("button", s); b.type = "button"; b.addEventListener("click", () => send(s)); box.append(b); });
}

async function init() {
  try {
    const st = await (await fetch("/api/status")).json();
    enabled = st.enabled;
    $("model").textContent = st.enabled ? st.model + " via " + st.provider : "";
    if (!st.enabled) { $("banner").hidden = false; $("banner").textContent = "The assistant is not configured: " + st.problems.join("; ") + ". Set the environment variable, then restart."; }
  } catch (e) { $("banner").hidden = false; $("banner").textContent = "Cannot reach the assistant API."; }
  showSuggestions(); setBusy(false);
}
$("composer").addEventListener("submit", (e) => { e.preventDefault(); send($("input").value); });
$("input").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send($("input").value); } });
$("reset").addEventListener("click", resetChat);
init();