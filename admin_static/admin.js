/* Conversation monitor: filters, KPIs, daily chart, paginated table and conversation drawer. */
"use strict";

const PAGE_SIZE = 50;
const TZ = "Asia/Gaza";
const $ = (id) => document.getElementById(id);
const state = { offset: 0, total: 0 };

const fmtTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: TZ, day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit",
});
const pct = (part, whole) => (whole ? `${Math.round((100 * part) / whole)}%` : "–");
const secs = (ms) => (ms == null ? "–" : `${(ms / 1000).toFixed(1)} s`);
const RATING = { 1: "👍", "-1": "👎" };

function escapeText(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  return div.innerHTML;
}

function filterParams() {
  const params = new URLSearchParams();
  for (const [key, value] of new FormData($("filters"))) if (value) params.set(key, value);
  return params;
}

async function getJSON(path) {
  const response = await fetch(path, { headers: { Accept: "application/json" } });
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
  return response.json();
}

function renderKpis(t) {
  const cards = [
    ["Questions", t.questions, `${t.conversations} conversations`],
    ["Visitors", t.visitors, "unique (hashed IP)"],
    ["Answered", t.answered, pct(t.answered, t.questions)],
    ["Incomplete (cut off)", t.incomplete, pct(t.incomplete, t.questions), t.incomplete > 0],
    ["Refused (off-topic)", t.refused, pct(t.refused, t.questions), t.refused > 0],
    ["Errors", t.errors, pct(t.errors, t.questions), t.errors > 0],
    ["Feedback", `👍 ${t.helpful} · 👎 ${t.not_helpful}`, pct(t.helpful, t.helpful + t.not_helpful) + " helpful"],
    ["Paid fallback", t.paid, `$${Number(t.cost_usd).toFixed(4)} spent`],
    ["Saved model calls", t.saved, "cache + local answers"],
    ["Avg response time", secs(t.avg_latency_ms), "successful answers"],
    ["Languages", `AR ${t.arabic} · EN ${t.english}`, pct(t.arabic, t.questions) + " Arabic"],
  ];
  $("kpis").innerHTML = cards.map(([label, value, sub, warn]) =>
    `<div class="kpi${warn ? " warn" : ""}"><div class="label">${label}</div>` +
    `<div class="value">${escapeText(String(value))}</div><div class="sub">${escapeText(sub)}</div></div>`).join("");
}

function renderChart(daily) {
  if (!daily.length) { $("chart").innerHTML = '<div class="empty">No data yet</div>'; return; }
  const max = Math.max(...daily.map((d) => d.questions));
  $("chart").innerHTML = daily.map((d) => {
    const answered = d.questions - d.refused - d.errors;
    const h = (n) => `${(100 * n) / max}%`;
    const tip = `${d.day}: ${d.questions} (refused ${d.refused}, errors ${d.errors})`;
    return `<div class="bar" style="height:100%" data-tip="${tip}">` +
      `<span class="answered" style="height:${h(answered)}"></span>` +
      `<span class="refused" style="height:${h(d.refused)}"></span>` +
      `<span class="error" style="height:${h(d.errors)}"></span></div>`;
  }).join("");
}

function renderModels(models) {
  $("models").innerHTML = models.length
    ? models.map((m) => `<li><span>${escapeText(m.model)}</span><strong>${m.n}</strong></li>`).join("")
    : '<li class="empty">–</li>';
}

function renderRows(items) {
  if (!items.length) { $("rows").innerHTML = '<tr><td colspan="7" class="empty">No questions match these filters</td></tr>'; return; }
  $("rows").innerHTML = items.map((m) =>
    `<tr data-conv="${escapeText(m.conversation_id)}">` +
    `<td class="nowrap">${fmtTime.format(new Date(m.created_at))}</td>` +
    `<td>${m.lang.toUpperCase()}</td>` +
    `<td><span class="badge ${m.status}">${m.status}</span>${m.tier === "paid" ? ' <span class="badge paid">paid</span>' : ""}</td>` +
    `<td>${RATING[m.rating] || ""}</td>` +
    `<td class="text" dir="auto"><div>${escapeText(m.question)}</div></td>` +
    `<td class="text" dir="auto"><div>${escapeText(m.answer)}</div></td>` +
    `<td class="nowrap">${secs(m.latency_ms)}</td></tr>`).join("");
}

function renderPager() {
  const page = Math.floor(state.offset / PAGE_SIZE) + 1;
  const pages = Math.max(1, Math.ceil(state.total / PAGE_SIZE));
  $("page").textContent = `${page} / ${pages}`;
  $("count").textContent = `(${state.total})`;
  $("prev").disabled = state.offset === 0;
  $("next").disabled = state.offset + PAGE_SIZE >= state.total;
}

async function load() {
  const params = filterParams();
  $("export").href = `/api/export.csv?${params}`;
  const [stats, list] = await Promise.all([
    getJSON(`/api/stats?${params}`),
    getJSON(`/api/messages?${params}&limit=${PAGE_SIZE}&offset=${state.offset}`),
  ]);
  state.total = list.total;
  renderKpis(stats.totals);
  renderChart(stats.daily);
  renderModels(stats.models);
  renderRows(list.items);
  renderPager();
}

async function openConversation(id) {
  const turns = await getJSON(`/api/conversations/${encodeURIComponent(id)}`);
  $("conv-id").textContent = `${id} · ${turns.length} question(s)`;
  $("conversation").innerHTML = turns.map((m) =>
    `<div class="turn"><div class="q" dir="auto">${escapeText(m.question)}</div>` +
    `<div class="a" dir="auto">${m.answer ? renderMarkdown(m.answer) : "<em>(no answer)</em>"}</div>` +
    `<div class="meta"><span>${fmtTime.format(new Date(m.created_at))}</span>` +
    `<span class="badge ${m.status}">${m.status}</span><span>${RATING[m.rating] || ""}</span>` +
    `<span>${secs(m.latency_ms)}</span><span>${escapeText(m.model || "")}</span>` +
    `${m.tier === "paid" ? `<span class="badge paid">paid $${Number(m.cost_usd || 0).toFixed(5)}</span>` : ""}` +
    `</div></div>`).join("");
  $("drawer").hidden = false;
}

$("filters").addEventListener("submit", (e) => { e.preventDefault(); state.offset = 0; load(); });
$("reset").addEventListener("click", () => { $("filters").reset(); state.offset = 0; load(); });
$("prev").addEventListener("click", () => { state.offset = Math.max(0, state.offset - PAGE_SIZE); load(); });
$("next").addEventListener("click", () => { state.offset += PAGE_SIZE; load(); });
$("rows").addEventListener("click", (e) => {
  const row = e.target.closest("tr[data-conv]");
  if (row) openConversation(row.dataset.conv);
});
$("close").addEventListener("click", () => { $("drawer").hidden = true; });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("drawer").hidden = true; });

load().catch((err) => { $("rows").innerHTML = `<tr><td colspan="7" class="empty">Failed to load: ${escapeText(err.message)}</td></tr>`; });
setInterval(() => { if ($("drawer").hidden && state.offset === 0) load().catch(() => {}); }, 60000);
