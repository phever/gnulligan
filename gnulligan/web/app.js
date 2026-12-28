"use strict";

const state = { live: null, view: "live", param: null, sort: { key: "gih", asc: false }, cardMode: "compare" };
const $ = (sel) => document.querySelector(sel);

// ---------- formatting ----------

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
const pct = (x, digits = 1) => (x == null ? "—" : (x * 100).toFixed(digits) + "%");
const signedPct = (x) => (x == null ? "—" : (x >= 0 ? "+" : "−") + Math.abs(x * 100).toFixed(1) + "pp");

function mana(symbols) {
  if (!symbols || !symbols.length) return "";
  return `<span class="mana">${symbols.map((s) => {
    if (/^\d+$/.test(s) || s === "X") return `<span class="pip C">${esc(s)}</span>`;
    const parts = s.split("/").filter((p) => "WUBRG".includes(p));
    if (parts.length > 1) {
      const css = { W: "#f8f6d8", U: "#6fb6e8", B: "#4a4340", R: "#f0846b", G: "#7cc394" };
      return `<span class="pip" style="background:linear-gradient(135deg,${css[parts[0]]} 50%,${css[parts[1]]} 50%)"></span>`;
    }
    return `<span class="pip ${esc(parts[0] || "C")}">${s.includes("P") ? "φ" : ""}</span>`;
  }).join("")}</span>`;
}

function colorPips(colors) {
  if (!colors) return `<span class="faint">colorless</span>`;
  return `<span class="colors" title="${esc(colors)}">${[...colors].map((c) => `<span class="pip ${c}"></span>`).join("")}</span>`;
}

function wrCell(t, { n = true } = {}) {
  if (!t || t.wr == null) return `<span class="faint">—</span>${n && t ? `<span class="n">${t.games}</span>` : ""}`;
  const w = t.wr;
  const left = w >= 0.5 ? 50 : w * 100;
  const width = Math.abs(w - 0.5) * 100;
  const color = w >= 0.5 ? "var(--win)" : "var(--loss)";
  return `<span class="wr"><span class="meter"><i style="left:${left}%;width:${width}%;background:${color}"></i></span>` +
    `<span class="num">${pct(w)}</span>${n ? `<span class="n">${t.games}</span>` : ""}</span>`;
}

function result(won, reason) {
  if (won == null && reason === "Disconnected") return `<span class="res D" title="Arena's log doesn't say how this match counted">?</span>`;
  if (won === true) return `<span class="res W">W</span>`;
  if (won === false) return `<span class="res L">L</span>`;
  return `<span class="res D">D</span>`;
}

function when(epoch) {
  if (!epoch) return "";
  const d = new Date(epoch * 1000);
  const today = new Date();
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (d.toDateString() === today.toDateString()) return time;
  return d.toLocaleDateString([], { month: "short", day: "numeric" }) + " " + time;
}

// A card's name, showing its picture on hover. The empty title keeps a row's own tooltip off the picture.
const cardName = (c) => `<span data-card="${esc(c.id ?? c.grp ?? c.name)}" title="">${esc(c.name)}</span>`;

// The stripe that tells a card's color in lists.
const cardColor = (c) => (c.colors ? (c.colors.length > 1 ? "#e6c35c" : { W: "#f8f6d8", U: "#6fb6e8", B: "#8a8380", R: "#f0846b", G: "#7cc394" }[c.colors]) : "#6f6f6f");

function chip(card, extra = "") {
  return `<span class="card-chip${card.land ? " land" : ""}" data-card="${esc(card.id)}"><span class="bar" style="background:${cardColor(card)}"></span>${esc(card.name)}${extra}</span>`;
}

// Links that search published decklists for a constructed opponent's name. Plain links, so
// the name is only sent to a site when one is clicked.
function deckSearch(g) {
  if (g.format !== "Constructed" || !g.opponent || g.opponent_bot) return "";
  const day = (d) => [d.getMonth() + 1, d.getDate(), d.getFullYear()].map((n) => String(n).padStart(2, "0")).join("/");
  const now = new Date(), from = new Date(now);
  from.setFullYear(now.getFullYear() - 2);
  // MTGGoldfish finds nothing unless the deck types and a date range are given.
  const goldfish = "https://www.mtggoldfish.com/deck_searches/create?" + new URLSearchParams([
    ["search_mode", "simple"], ["deck_search[player]", g.opponent],
    ["deck_search[date_range]", `${day(from)} - ${day(now)}`],
    ["deck_search[types][]", "tournament"], ["deck_search[types][]", "user"]]);
  const top8 = "https://www.mtgtop8.com/search?" + new URLSearchParams({ player: g.opponent });
  return [["MTGGoldfish", goldfish], ["MTGTop8", top8]].map(([site, url]) =>
    `<a class="pill link" href="${esc(url)}" target="_blank" rel="noreferrer" title="Search ${site} for decklists by ${esc(g.opponent)}">Decklists: ${site} ↗</a>`).join(" ");
}

function tally(t) {
  if (!t || !t.games) return "0–0";
  return `${t.wins}–${t.losses}`;
}

// ---------- tooltip ----------

const tip = $("#tip");
function showTip(html, ev) {
  tip.innerHTML = html;
  tip.classList.add("on");
  const x = Math.min(ev.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
  tip.style.left = x + "px";
  tip.style.top = ev.clientY + 14 + "px";
}
function hideTip() { tip.classList.remove("on"); }

// ---------- card pictures ----------

const pic = $("#card-pic");
const picUrls = new Map(); // card -> its addresses at Scryfall, the working one first once known
let picFor = null; // the element whose card is showing or about to

function hidePic() {
  picFor = null;
  pic.classList.remove("on");
}

async function showPic(el) {
  const card = el.dataset.card;
  picFor = el;
  pic.classList.remove("on");
  // Passing over a list shouldn't ask Scryfall for every card in it.
  await new Promise((done) => setTimeout(done, 120));
  if (picFor !== el) return;
  try {
    if (!picUrls.has(card)) picUrls.set(card, await getJSON("/api/images?card=" + encodeURIComponent(card)));
  } catch (err) {
    return; // the server is gone, which the header says
  }
  if (picFor !== el) return;
  const urls = picUrls.get(card);
  let i = 0;
  pic.onerror = () => { if (++i < urls.length) pic.src = urls[i]; };
  pic.onload = () => {
    picUrls.set(card, urls.slice(i));
    const at = el.getBoundingClientRect();
    const right = at.right + 12, left = at.left - pic.offsetWidth - 12;
    pic.style.left = (right + pic.offsetWidth + 8 <= window.innerWidth ? right : Math.max(8, left)) + "px";
    pic.style.top = Math.max(8, Math.min(at.top - 40, window.innerHeight - pic.offsetHeight - 8)) + "px";
    pic.classList.add("on");
  };
  pic.src = urls[0];
}

document.addEventListener("mouseover", (ev) => {
  const el = ev.target.closest("[data-card]");
  if (el === picFor) return;
  if (el && picFor && !picFor.isConnected && el.dataset.card === picFor.dataset.card && pic.classList.contains("on")) {
    picFor = el; // the page was redrawn under the pointer: leave the picture up
    return;
  }
  if (el?.dataset.card) showPic(el);
  else hidePic();
});
document.documentElement.addEventListener("mouseleave", hidePic);

// ---------- header ----------

function renderHeader() {
  const live = state.live;
  const conn = $("#conn");
  if (live) {
    const dot = conn.querySelector(".dot");
    const label = conn.querySelector("span");
    if (live.detailed_logs === false) { dot.className = "dot warn"; label.textContent = "Detailed logs off"; }
    else if (!live.ready) { dot.className = "dot warn"; label.textContent = "Reading log…"; }
    else if (live.dropped && !live.dropped.settled) { dot.className = "dot bad"; label.textContent = "Connection lost"; }
    else if (live.game) { dot.className = "dot ok"; label.textContent = "In game"; }
    else { dot.className = "dot ok"; label.textContent = "Watching"; }
    $("#today").innerHTML = live.today && live.today.games ? `Today <b class="num">${tally(live.today)}</b>` : "";
    const r = live.rank;
    $("#rank").innerHTML = r ? `Constructed <b>${esc(r.constructedClass || "—")} ${esc(r.constructedLevel ?? "")}</b> · Limited <b>${esc(r.limitedClass || "—")} ${esc(r.limitedLevel ?? "")}</b>` : "";
  }
  document.querySelectorAll("nav a, .cog").forEach((a) => a.classList.toggle("active", a.dataset.view === state.view));
}

// ---------- live view ----------

function byTurn(items) {
  const turns = new Map();
  for (const it of items) {
    if (!turns.has(it.turn)) turns.set(it.turn, []);
    turns.get(it.turn).push(it);
  }
  return [...turns.entries()].sort((a, b) => a[0] - b[0]);
}

function turnline(items, empty) {
  if (!items.length) return `<div class="faint">${empty}</div>`;
  return `<div class="turnline">${byTurn(items).map(([t, its]) =>
    `<div class="t">${t === 0 ? "start" : "T" + t}</div><div class="cards">${its.map((it) => chip(it.card)).join("")}</div>`).join("")}</div>`;
}

function renderLiveGame(g) {
  const turnLabel = g.started ? `Turn ${g.turn} · ${g.my_turn_now ? "yours" : "theirs"}` : "Mulligan";
  const lib = g.library_rows.filter((r) => r.total > 0);
  const spells = lib.filter((r) => !r.land), lands = lib.filter((r) => r.land);
  const libRows = (rows) => rows.map((r) => `
    <tr class="${r.left ? "" : "dim"}">
      <td>${mana(r.mana)}</td><td>${cardName(r)}</td>
      <td class="r num">${r.left}<span class="faint">/${r.total}</span></td>
      <td class="r"><div class="prob"><span class="num">${pct(r.p1, 0)}</span><span class="track"><i style="width:${(r.p1 * 100).toFixed(1)}%"></i></span></div></td>
      <td class="r num muted">${pct(r.p3, 0)}</td>
    </tr>`).join("");
  const landsLeft = lands.reduce((s, r) => s + r.left, 0);
  const seenOnly = g.opp_seen.filter((s) => !g.opp_played.some((p) => p.grp === s.grp));
  return `
  <div class="live-head">
    <div>
      <div class="title">vs ${esc(g.opponent || "opponent")}</div>
      <div class="meta">${esc(g.event || "")} · ${esc(g.deck_name || "deck")}${g.version ? ` v${g.version}` : ""} · Game ${g.game_number}${g.best_of > 1 ? ` of ${g.best_of} · ${g.game_number > 1 ? "postboard" : "preboard"}` : ""}</div>
      ${g.boarded.length ? `<div class="meta">Sideboarded: ${changes(g.boarded)}</div>` : ""}
    </div>
    <div class="chips">
      <a class="pill link" href="${replayHref(g)}">▶ Live replay</a>
      ${g.score.length ? `<span class="pill">Match <b class="num">${score(g.score)}</b></span>` : ""}
      <span class="pill"><b>${turnLabel}</b></span>
      ${g.on_play == null ? "" : `<span class="pill">On the <b>${g.on_play ? "play" : "draw"}</b></span>`}
      <span class="pill">Mulligans <b class="num">${g.mulligans}</b> · opp <b class="num">${g.opp_mulligans}</b></span>
    </div>
  </div>
  <div class="grid cols-3">
    <section class="panel">
      <h2>Library · <span class="num">${g.library ?? "?"}</span> cards · <span class="num">${landsLeft}</span> lands</h2>
      ${g.unknown_out ? `<div class="notice" style="margin-bottom:10px">${g.unknown_out} card${g.unknown_out > 1 ? "s" : ""} left the library unseen (face down, or a message Arena summarized), so the counts below are approximate.</div>` : ""}
      ${g.companion.length ? `<div style="display:flex;align-items:center;gap:8px;margin-bottom:10px"><span class="muted">Companion</span>${g.companion.map((c) => chip(c)).join("")}</div>` : ""}
      <div class="scroll"><table class="lib">
        <thead><tr><th></th><th>Card</th><th class="r">Left</th><th class="r">Next draw</th><th class="r">In 3</th></tr></thead>
        <tbody>${libRows(spells)}${lands.length ? `<tr><td colspan="5" class="faint" style="padding-top:12px">Lands</td></tr>` + libRows(lands) : ""}</tbody>
      </table></div>
    </section>
    <section class="stack">
      <div class="panel">
        <div class="life">
          <div class="box"><div class="muted">You</div><div class="v">${g.life.me ?? "—"}</div></div>
          <div class="box"><div class="muted">${esc(g.opponent || "Opponent")}</div><div class="v">${g.life.opp ?? "—"}</div></div>
        </div>
      </div>
      <div class="panel"><h2>Hand · ${g.hand.length}</h2><div class="cards" style="display:flex;flex-wrap:wrap;gap:4px">${g.hand.map((c) => chip(c)).join("") || `<span class="faint">empty</span>`}</div></div>
      <div class="panel"><h2>Opening hand</h2><div style="display:flex;flex-wrap:wrap;gap:4px">${g.opening_hand.map((c) => chip(c)).join("") || `<span class="faint">not kept yet</span>`}</div></div>
      <div class="panel"><h2>Your plays</h2>${turnline(g.played, "Nothing played yet.")}</div>
    </section>
    <section class="stack">
      <div class="panel">
        <h2>Opponent</h2>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <div style="font-size:18px;font-weight:600">${esc(g.opponent || "Opponent")}</div>${colorPips(g.opp_colors)}
        </div>
        <div class="muted" style="margin-top:4px">Library <span class="num">${g.opp_library ?? "?"}</span></div>
        <div class="chips" style="margin-top:8px">${deckSearch(g)}</div>
      </div>
      <div class="panel"><h2>Opponent's plays</h2>${turnline(g.opp_played, "Nothing yet.")}</div>
      ${g.match_opp_seen.length ? `<div class="panel"><h2>Seen earlier this match</h2><div style="display:flex;flex-wrap:wrap;gap:4px">${g.match_opp_seen.map((c) => chip(c)).join("")}</div></div>` : ""}
      <div class="panel"><h2>Also seen</h2>${seenOnly.length ? `<div style="display:flex;flex-wrap:wrap;gap:4px">${seenOnly.map((s) => chip(s.card)).join("")}</div>` : `<div class="faint">Nothing else revealed.</div>`}</div>
    </section>
  </div>`;
}

// ---------- draft ratings (17Lands' public data; see gnulligan/ratings.py) ----------

// Who the numbers are about, at the level the slider is set to.
const players = (i) => (i.level ? `${pct(i.level, 0)}+ players` : "players");

// The time period Refresh gets: the one chosen, or the usual one (ratings.py's usual_period).
const refreshPeriod = (i) => i.period || (i.key.includes("Cube") ? "LATEST_EVENT" : "ALL_TIME");

function cardPage(i) {
  const [set, kind] = i.key.split("/");
  return "https://www.17lands.com/card_data?" + new URLSearchParams({ expansion: set === "Powered Cube" ? "Cube - Powered" : set, format: kind + "Draft",
    time_period: refreshPeriod(i) });
}

// One request to 17Lands per press.
let refreshing = null;
const refreshButton = (i) => (refreshing === i.key
  ? `<span class="pill">Getting card data…</span>`
  : `<button class="pill link" data-refresh="${esc(i.key)}">Refresh card data from 17Lands</button>`);
window.addEventListener("click", async (ev) => {
  const key = ev.target.closest("[data-refresh]")?.dataset.refresh;
  if (!key || refreshing) return;
  refreshing = key;
  render();
  let error = null;
  try {
    const res = await fetch("/api/refresh?set=" + encodeURIComponent(key), { method: "POST" });
    if (!res.ok) error = (await res.json()).error;
  } catch { error = "gnulligan isn't running."; }
  refreshing = null;
  render();
  if (error) alert(error);
});

// The file input isn't part of the page, which may be redrawn while the file dialog is open.
window.addEventListener("click", (ev) => {
  const button = ev.target.closest("[data-import]");
  if (!button) return;
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".csv";
  input.addEventListener("change", async () => {
    const file = input.files[0]; // its date is about when it was exported
    const res = await fetch(`/api/import?set=${encodeURIComponent(button.dataset.import)}&saved=${file.lastModified / 1000}`, { method: "POST", body: file });
    if (!res.ok) alert((await res.json()).error);
  });
  input.click();
});

const periodName = (p) => p.toLowerCase().split("_").map((w) => w[0].toUpperCase() + w.slice(1)).join(" ");
const pageLink = (i, text) => `<a href="${esc(cardPage(i))}" target="_blank" rel="noreferrer">${text}</a>`;

const STALE_DAYS = 3; // 17Lands adds new games to its card data page every day
const daysOld = (date) => Math.max(0, Math.round((new Date().setHours(0, 0, 0, 0) - new Date(date + "T00:00")) / 864e5));
function age(date) {
  const days = daysOld(date);
  return days === 0 ? "today" : days === 1 ? "yesterday" : days < 60 ? `${days} days ago` : days < 731 ? `${Math.round(days / 30.44)} months ago` : `${Math.floor(days / 365.25)} years ago`;
}

// How old the numbers on screen are, and a nudge to refresh them when that would help.
function dataAge(i) {
  const got = i.periods.find((p) => p.name === refreshPeriod(i)).date;
  const newest = i.shown || i.period || got > i.to ? got : i.to;
  const stale = !newest || (daysOld(newest) >= STALE_DAYS && !(i.shown && i.period === "FIRST_WEEK")); // that week is over
  const publicAge = `public data that ended ${age(i.to)}`;
  const text = i.shown ? `<b>Card data from ${age(got)}.</b>${stale ? " It's getting old: press Refresh for the latest win rates." : ""}`
    : i.period ? `<b>No card data for ${esc(periodName(i.period))} yet.</b> You're seeing ${publicAge}. Press Refresh to get it.`
    : `<b>You're seeing ${publicAge}.</b>${got ? ` The card data page was last refreshed ${age(got)}.` : ""}${stale
      ? " Press Refresh to get the latest, then choose a time period for current win rates on every card."
      : got ? " Choose a time period for current win rates on every card." : ""}`;
  return `<div class="data-age${stale ? " notice" : ""}"><span>${text}</span>${refreshButton(i)}</div>`;
}

// What the numbers are, then what can be done about them.
function credit(i, picking = true) {
  const chosen = i.periods.find((p) => p.name === i.period);
  const publicData = `<a href="${esc(i.source)}" target="_blank" rel="noreferrer">17Lands</a>' public data for ${esc(i.set)} (CC BY 4.0), worked out by gnulligan, ${esc(i.from)} to ${esc(i.to)}`;
  const gap = i.imported && Math.abs(i.imported.gap) >= 0.005 ? `; the other cards' run about ${Math.abs(i.imported.gap * 100).toFixed(0)} points ${i.imported.gap > 0 ? "higher" : "lower"}` : "";
  const about = i.shown
    ? `Win rates and pick timing are from 17Lands' ${pageLink(i, "card data page")} for ${esc(periodName(i.period))}, as of ${esc(chosen.date)}, and count all players. The rest uses ${publicData}.${picking ? ` "Would take" follows the player win rate and is nudged by the newer numbers.` : ""}`
    : `Card data from ${publicData}. ${i.imported
      ? `${i.imported.cards} newer cards, marked <span class="tag">card page</span>, are from 17Lands' ${pageLink(i, "card data page")}, as of ${esc(i.imported.date)}. Their win rates count all players${gap}.`
      : `Cards added since show "no data"; 17Lands' ${pageLink(i, "card data page")} can fill them in.`}`;
  return `<div class="credit">${dataAge(i)}<div class="note">${about}</div>
  <div class="credit-actions"><button class="pill link" data-import="${esc(i.key)}" title="Add a CSV you exported on 17Lands' card data page, as the time period chosen here">Import CSV</button></div>
  <label class="level" title="17Lands' own time periods. Those with a date have been downloaded."><span class="muted">Time period</span>
    <select data-period>${[{ name: "" }, ...i.periods].map((p) => `<option value="${p.name}"${p.name === (i.period || "") ? " selected" : ""}>${p.name ? periodName(p.name) + (p.date ? ` (${esc(p.date)})` : "") : "Public data"}</option>`).join("")}</select></label>
  ${levelSlider(i)}</div>`;
}

window.addEventListener("change", (ev) => {
  if (!ev.target.matches?.("[data-period]")) return;
  fetch("/api/period" + (ev.target.value ? "?name=" + ev.target.value : ""), { method: "POST" });
});

const levelText = (l) => `<b>${l.min ? `${pct(l.min, 0)} or more` : "all players"}</b> <span class="n">${l.drafts.toLocaleString()} drafts</span>`;
function levelSlider(i) {
  const at = i.levels.findIndex((l) => l.min === i.level);
  return `<label class="level" title="Count only drafts by players who win at least this share of their games in 17Lands' data (and have 50+ games). Fewer drafts make the numbers less certain."><span class="muted">Player win rate</span>
    <input type="range" min="0" max="${i.levels.length - 1}" value="${at}" data-levels="${esc(JSON.stringify(i.levels))}">
    <span class="num level-now">${levelText(i.levels[at])}</span></label>`;
}

// While dragging, only the label follows; the server switches level when the slider is let go.
for (const kind of ["input", "change"]) {
  window.addEventListener(kind, (ev) => {
    if (!ev.target.dataset?.levels) return;
    const level = JSON.parse(ev.target.dataset.levels)[+ev.target.value];
    ev.target.parentElement.querySelector(".level-now").innerHTML = levelText(level);
    if (kind === "change") fetch("/api/level?min=" + level.min, { method: "POST" });
  });
}

// Why a draft has no ratings (yet).
function noRatings(fetching) {
  const why = {
    working: "Getting 17Lands' data for this set. It takes a minute or two, and the ratings appear here by themselves.",
    none: "17Lands has no public data for this set yet. It usually comes out about two weeks after release.",
    failed: "Couldn't get 17Lands' data for this set. gnulligan tries again after a restart.",
    done: "", }[fetching ?? "x"] ?? "17Lands has no public data for this kind of draft.";
  return why && `<div class="notice" style="margin-bottom:16px">${why}</div>`;
}

// What cards like Urza's Saga find among your picks, and which of your picks find this card, from their text.
const affinityNames = (names) => [...new Set(names)].map((name) => {
  const n = names.filter((x) => x === name).length;
  return cardName({ name }) + (n > 1 ? ` ×${n}` : "");
}); // joined by dots: names have commas
const affinityAll = (names) => affinityNames(names).join(" · ");
// Tinker finds every artifact, so the pack list names only a few.
const affinityFew = (names) => {
  const all = affinityNames(names);
  return all.slice(0, 4).join(" · ") + (all.length > 4 ? ` and ${all.length - 4} more` : "");
};
const affinityTags = ({ affinity: a }) => (!a ? "" : `${a.finds ? ` <span class="tag">finds ${esc(a.finds)}: ${a.have.length ? affinityFew(a.have) : "none picked yet"}</span>` : ""}${a.by.length ? ` <span class="tag">found by your ${affinityFew(a.by)}</span>` : ""}`);
const affinityLines = ({ affinity: a }) => (!a ? "" : `${a.finds ? `<div class="tp-mates"><span class="muted">Finds ${esc(a.finds)}:</span> ${a.have.length ? affinityAll(a.have) : `<span class="faint">none picked yet</span>`}</div>` : ""}${a.by.length ? `<div class="tp-mates"><span class="muted">Found by your</span> ${affinityAll(a.by)}</div>` : ""}`);

const rateCell = (t) => (!t ? `<span class="faint">—</span>` : t.wr == null ? `<span class="faint" title="Too few games">— <span class="n">${t.games}</span></span>` : `${pct(t.wr)} <span class="n">${t.games.toLocaleString()}</span>`);
const pickNo = (x) => (x == null ? "—" : x.toFixed(1));

// The three cards strong players would most likely take here, with the numbers behind them.
// `took` marks our pick when looking back at a draft.
function topPicks(top, pack, rated, info, took = [], title = "Top picks") {
  if (!top.length) return `<div class="panel"><h2>${title}</h2><div class="faint">No data for the cards in this pack.</div></div>`;
  const cards = new Map(pack.map((c) => [c.id, c]));
  const unrated = pack.filter((c) => !rated.has(c.id) && !/^(Plains|Island|Swamp|Mountain|Forest)$/.test(c.name)).length;
  const line = (label, value, about = "") => `<div${about ? ` title="${esc(about)}"` : ""}><span class="muted">${label}</span><span class="num">${value}</span></div>`;
  const box = (r, i) => {
    const c = cards.get(r.id);
    const drawn = r.gih.wr != null && r.gns.wr != null ? r.gih.wr - r.gns.wr : null;
    return `<div class="top-pick${took.includes(r.id) ? " on" : ""}">
      <div class="tp-head"><span class="muted num">${i + 1}</span><b>${cardName(c)}</b>${mana(c.mana)}</div>
      ${r.imported ? `<div><span class="tag">card page</span></div>` : ""}
      <div class="muted">${esc(c.types.join(" "))}${r.in_colors && r.off.length ? ` · <span class="tag">off-color</span>` : ""}${took.includes(r.id) ? ` · <span class="tag">you took it</span>` : ""}</div>
      <div class="tp-share"><b class="num">${pct(r.strong, 0)}</b> <span class="muted">of ${players(info)} would take it</span></div>
      <div class="tp-lines">
        ${line("Win rate in hand", rateCell(r.gih))}
        ${r.in_colors ? line("In your colors", rateCell(r.in_colors)) : ""}
        ${line("Opening hand / drawn later", `${pct(r.oh.wr)} / ${pct(r.gd.wr)}`)}
        ${line("Better when drawn", signedPct(drawn), "Win rate with the card in hand minus win rate when it stayed in the library")}
        ${line("Fit with your picks", signedPct(r.fit))}
        ${line("Usually taken / last seen", `${pickNo(r.ata)} / ${pickNo(r.alsa)}`)}
        ${r.wheel.p == null ? "" : line("Wheels", pct(r.wheel.p, 0))}
        ${line("Makes the deck", pct(r.played, 0))}
      </div>
      ${r.mates.length ? `<div class="tp-mates"><span class="muted">Does better with your</span> ${r.mates.map(([name, gain]) => `${cardName({ name })} <span class="n">${signedPct(gain)}</span>`).join(", ")}</div>` : ""}
      ${affinityLines(c)}
    </div>`;
  };
  return `<div class="panel"><h2>${title}</h2>
    <div class="note">Ranked by what ${players(info)} would take, given your picks. In testing their pick was one of the three ${pct(info.top3, 0)} of the time.${unrated > 0 ? ` <b>${unrated} card${unrated > 1 ? "s" : ""} in this pack ${unrated > 1 ? "have" : "has"} no data and can't be ranked.</b>` : ""}</div>
    <div class="top-picks">${top.map(box).join("")}</div></div>`;
}

function liveTop(ratings) {
  const ids = Object.keys(ratings.cards).map(Number);
  const top = ids.sort((a, b) => ratings.cards[b].strong - ratings.cards[a].strong).slice(0, 3).map((id) => ({ id, ...ratings.cards[id] }));
  return top;
}

const DRAFT_COLUMNS = [
  ["strong", "Would take", "How often players at the chosen win rate would take this card from the rated cards in this pack, given your picks", (r) => r.strong, (r) => pct(r.strong, 0)],
  ["gih", "Win rate", "Games won when the card was in hand at some point, and how many games that is", (r) => r.gih.wr, (r) => rateCell(r.gih)],
  ["colors", "In your colors", "The same win rate in decks of your two main colors", (r) => r.in_colors?.wr, (r) => rateCell(r.in_colors)],
  ["fit", "Fit", "How much better decks holding your picks did with this card in them. A small nudge, not a verdict", (r) => r.fit, (r) => signedPct(r.fit)],
  ["ata", "Avg pick", "Average pick the card is taken at", (r) => (r.ata == null ? null : -r.ata), (r) => pickNo(r.ata)],
  ["alsa", "Last seen", "Average last pick the card is still around", (r) => (r.alsa == null ? null : -r.alsa), (r) => pickNo(r.alsa)],
  ["wheel", "Wheels", "Chance the card comes back to you 8 picks later if you pass it, and how often it was passed at this pick", (r) => r.wheel.p, (r) => (r.wheel.p == null ? `<span class="faint">—</span>` : `${pct(r.wheel.p, 0)} <span class="n">${r.wheel.passed.toLocaleString()}</span>`)],
];

// Cards missing from a pack that came back, greyed out below what is left of it.
function goneRows(gone, columns) {
  if (!gone.length) return "";
  return `<tr><td colspan="${columns}" class="fate">Taken since you last saw this pack · ${gone.length}</td></tr>${gone.map((c) => `<tr class="dim"><td>${mana(c.mana)}</td>
    <td colspan="${columns - 1}">${cardName(c)}${c.mine ? ` <span class="tag">you took it</span>` : ""}</td></tr>`).join("")}`;
}

function packTable(pack, ratings, gone) {
  const cols = DRAFT_COLUMNS.filter(([key]) => key !== "colors" || ratings.main);
  const value = (cols.find(([key]) => key === state.draftSort) || cols[0])[3];
  const at = (c) => (ratings.cards[c.id] ? value(ratings.cards[c.id]) ?? -98 : -99);
  const rows = [...pack].sort((a, b) => at(b) - at(a));
  const detail = (r) => `Opening hand ${pct(r.oh.wr)} · drawn later ${pct(r.gd.wr)} · not seen ${pct(r.gns.wr)} · in deck ${pct(r.gp.wr)} · played after ${pct(r.played, 0)} of ${r.picked.toLocaleString()} picks`;
  return `<div class="scroll"><table><thead><tr><th></th><th>Card</th>${cols.map(([key, label, about]) => `<th class="r sortable${key === (state.draftSort || "strong") ? " sorted" : ""}" data-dsort="${key}" title="${esc(about)}">${label}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((c) => {
      const r = ratings.cards[c.id];
      return `<tr${r ? ` title="${esc(detail(r))}"` : ""}><td style="width:84px">${mana(c.mana)}</td><td>${cardName(c)}${r?.imported ? ` <span class="tag">card page</span>` : ""}${affinityTags(c)}</td>${r ? cols.map((col) => `<td class="r num">${col[4](r)}</td>`).join("") : `<td class="r faint" colspan="${cols.length}">no data</td>`}</tr>`;
    }).join("")}${goneRows(gone, cols.length + 2)}</tbody></table></div>`;
}

function openColors(open) {
  if (!open) return `<div class="faint">Shows after the first few picks of pack 1.</div>`;
  return `<div class="note">Good cards to expect in pack 3 compared with usual, from what your neighbor passed in pack 1. A nudge, not a verdict.</div>
    <table><tbody>${open.map((o) => `<tr><td>${colorPips(o.color)}</td><td class="r num">${o.supply >= 0 ? "+" : "−"}${Math.abs(o.supply * 100).toFixed(0)}%</td></tr>`).join("")}</tbody></table>`;
}

function deckShape(ratings) {
  return `<div class="note">Win rate of finished decks by count, with what you have picked so far outlined. Basic lands count as lands. Low land counts are mostly cheap aggressive decks.</div>
    ${Object.entries(ratings.shape).map(([kind, bins]) => `<div class="shape-row"><div>${{ lands: "Lands", rocks: "Mana rocks", creatures: "Creatures" }[kind]}<div class="faint num">you: ${ratings.mine[kind]}</div></div>
      <div class="bins">${bins.map((b) => `<span class="bin num${b.count === ratings.mine[kind] ? " on" : ""}" title="${b.games.toLocaleString()} games">${b.count}<b>${pct(b.wr, 0)}</b></span>`).join("")}</div></div>`).join("")}`;
}

// ---------- looking back at the live draft's earlier packs ----------

let past = { id: null, stamp: null, picks: [] }; // the live draft's picks, as /api/draft gives them
let lookBack = null; // {id, at, left}: the earlier pack on screen, and the pack that was current when we left it

const packAt = (d) => `${d.pack_number}.${d.pick_number}`;

// The packs before the current one, oldest first. Asked for again after each pick and each new pack.
function pastPacks(d) {
  const stamp = `${d.draft_id} ${packAt(d)} ${d.picks.length}`;
  if (d.draft_id && packAt(d) !== "1.1" && past.stamp !== stamp) {
    past = { id: d.draft_id, stamp, picks: past.id === d.draft_id ? past.picks : [] };
    getJSON("/api/draft?id=" + encodeURIComponent(d.draft_id)).then((got) => {
      if (past.stamp !== stamp) return; // another pack came meanwhile
      past.picks = got.picks;
      if (state.view === "live") $("#view").innerHTML = renderLive();
    }, () => {}); // none of this draft's picks are known, or the server is gone, which the header says
  }
  if (past.id !== d.draft_id) return [];
  return past.picks.filter((p) => p.pack < d.pack_number || (p.pack === d.pack_number && p.pick < d.pick_number));
}

function packButtons(d, packs, at) {
  const button = (to, label, title, off, css = "") => `<button data-look="${to}" title="${title}"${css}${off ? " disabled" : ""}>${label}</button>`;
  const fresh = at < packs.length && lookBack.left !== packAt(d);
  return `<div class="chips">${button(at - 1, "◀", "Previous pack", at === 0)}${button(at + 1, "▶", "Next pack", at === packs.length)}${
    button(packs.length, fresh ? "New pack" : "Current pack", fresh ? "A new pack has arrived: go to it" : "Return to the current pack", at === packs.length, fresh ? ` class="fresh"` : "")}</div>`;
}

window.addEventListener("click", (ev) => {
  const to = ev.target.closest?.("button[data-look]")?.dataset.look;
  const d = state.live?.draft;
  if (to === undefined || !d) return;
  const p = pastPacks(d)[to];
  lookBack = p ? { id: d.draft_id, at: `${p.pack}.${p.pick}`, left: lookBack?.left ?? packAt(d) } : null;
  hidePic();
  $("#view").innerHTML = renderLive();
  if (ev.detail === 0) $(`button[data-look="${p ? +to + 1 : to - 1}"]`)?.focus(); // from the keyboard: stay on the buttons
});

function renderDraft(d) {
  const picked = d.picks.flatMap((p) => p.picked);
  const counts = {};
  for (const c of picked) for (const k of c.colors || "C") counts[k] = (counts[k] || 0) + 1;
  const pack = [...d.pack].sort((a, b) => (a.colors || "Z").localeCompare(b.colors || "Z") || a.mv - b.mv);
  const r = d.ratings;
  const packs = pastPacks(d);
  if (lookBack && lookBack.id !== d.draft_id) lookBack = null;
  const found = lookBack ? packs.findIndex((p) => `${p.pack}.${p.pick}` === lookBack.at) : -1;
  if (found < 0) lookBack = null;
  const at = found < 0 ? packs.length : found; // packs.length: the current pack
  const old = packs[at];
  return `
  <div class="live-head"><div><div class="title">Drafting · Pack ${d.pack_number} Pick ${d.pick_number}</div><div class="meta">${esc(d.event || "")}</div></div></div>
  ${r ? credit(r.info) : noRatings(d.fetching)}
  ${r?.bots ? `<div class="notice" style="margin-bottom:16px">These numbers come from drafts between people. Bots pick differently, so wheel chances are left out and pick timing is only a rough guide.</div>` : ""}
  <div class="grid ${r ? "cols-draft" : "cols-2"}">
    <section class="stack">${r ? topPicks(liveTop(r), d.pack, new Set(Object.keys(r.cards).map(Number)), r.info, [], old ? "Top picks · current pack" : "Top picks") : ""}<div class="panel">
      <div class="deck-head"><h2>${old ? `Pack ${old.pack} Pick ${old.pick} · ${old.cards.length}` : `Current pack · ${pack.length}`} cards</h2>${packButtons(d, packs, at)}</div>
      ${old ? draftPack(old, old.pack === d.pack_number) : r ? packTable(pack, r, d.gone) : `<table><tbody>${pack.map((c) => `<tr><td style="width:90px">${mana(c.mana)}</td><td>${cardName(c)}${affinityTags(c)}</td><td class="muted">${esc(c.types.join(" "))}</td><td class="muted">${esc(c.rarity)}</td></tr>`).join("")}${goneRows(d.gone, 4)}</tbody></table>`}
    </div>
    ${r ? `<div class="grid cols-2"><div class="panel"><h2>Open colors</h2>${openColors(r.open)}</div>
      <div class="panel"><h2>Color pairs</h2><table><tbody>${r.decks.map((x) => `<tr><td>${colorPips(x.colors)}</td><td class="r num">${rateCell(x)}</td></tr>`).join("")}</tbody></table></div></div>
    <div class="panel"><h2>Deck shape</h2>${deckShape(r)}</div>` : ""}
    </section>
    <section class="stack">${d.draft_id ? deckPanel(d.draft_id, `${picked.length} ${d.fetching} ${JSON.stringify(r?.info)}`) : ""}<div class="panel"><h2>Your picks · ${picked.length}</h2>
      <div class="muted" style="margin-bottom:10px">${Object.entries(counts).map(([k, v]) => `${k === "C" ? "Colorless" : `<span class="pip ${k}" style="width:12px;height:12px;display:inline-block;vertical-align:-1px"></span>`} <span class="num">${v}</span>`).join(" &nbsp; ")}</div>
      <div class="turnline">${d.picks.map((p) => `<div class="t">P${p.pack_number}p${p.pick_number}</div><div class="cards">${p.picked.map((c) => chip(c)).join("")}</div>`).join("")}</div>
    </div></section>
  </div>`;
}

// Our picks against everyone's.
function youVsEveryone(c) {
  if (!c.cards.length) return "";
  const about = { early: "2+ picks earlier than most", usual: "About when most do", late: "2+ picks later than most" };
  return `<div class="panel"><h2>You vs. ${c.info.level && !c.info.shown ? players(c.info) : "everyone"} · ${esc(c.info.set)} · ${c.drafts} drafts</h2>${credit(c.info)}
    <table><thead><tr><th>You took it</th><th class="r">Picks</th><th class="r">Your win rate with it in hand</th><th class="r">Theirs, same cards</th></tr></thead>
    <tbody>${Object.entries(c.groups).map(([k, g]) => `<tr><td>${about[k]}</td><td class="r num">${g.picks}</td><td class="r num">${pct(g.wr)} <span class="n">${g.games}</span></td><td class="r num">${pct(g.usual)}</td></tr>`).join("")}</tbody></table>
    <div class="note" style="margin-top:8px">The small numbers count each card seen in each game, so one game counts several times.</div>
    <div class="scroll" style="max-height:420px"><table><thead><tr><th></th><th>Card</th><th class="r">Your pick</th><th class="r">Theirs</th><th class="r">Earlier by</th><th class="r">Your games</th><th class="r">Their win rate</th></tr></thead>
    <tbody>${c.cards.map((x) => `<tr><td>${colorPips(x.colors)}</td><td>${cardName(x)}${x.taken > 1 ? ` <span class="n">×${x.taken}</span>` : ""}</td><td class="r num">${pickNo(x.ata)}</td><td class="r num">${pickNo(x.their_ata)}</td><td class="r num">${x.ahead >= 0 ? "+" : "−"}${Math.abs(x.ahead).toFixed(1)}</td><td class="r num">${x.wins}–${x.games - x.wins}</td><td class="r num">${rateCell(x.gih)}</td></tr>`).join("")}</tbody></table></div></div>`;
}

window.addEventListener("click", (ev) => {
  const th = ev.target.closest?.("th[data-dsort]");
  if (!th) return;
  state.draftSort = th.dataset.dsort;
  $("#view").innerHTML = renderLive();
});

const replayHref = (g) => `#/replay/${encodeURIComponent(g.match_id)}/${g.game_number}`;
const score = (won) => `${won.filter((w) => w === true).length}–${won.filter((w) => w === false).length}`;
const changes = (list) => list.map((c) => `<span class="change ${c.n > 0 ? "in" : "out"}">${c.n > 0 ? "+" : "−"}${Math.abs(c.n)} ${cardName(c)}</span>`).join(" ");

// Between games of a match: what the opponent has shown, for sideboarding.
function renderBetween(b) {
  return `
  <div class="live-head">
    <div><div class="title">Sideboarding vs ${esc(b.opponent || "opponent")}</div><div class="meta">Match ${score(b.score)} · game ${b.game_number + 1} is next</div></div>
    <div class="chips">${deckSearch(b)}<a class="pill link" href="${replayHref(b)}">▶ Replay game ${b.game_number}</a></div>
  </div>
  <section class="panel"><h2>Opponent's cards seen this match · ${b.opp_seen.length}</h2>
    <table><tbody>${b.opp_seen.map((c) => `<tr><td style="width:110px">${mana(c.mana)}</td><td>${cardName(c)}</td><td class="muted">${esc(c.types.join(" "))}</td></tr>`).join("") || `<tr><td class="faint">Nothing seen.</td></tr>`}</tbody></table>
  </section>`;
}

const CARD_TYPES = [["Creature", "Creatures"], ["Planeswalker", "Planeswalkers"], ["Battle", "Battles"], ["Instant", "Instants"], ["Sorcery", "Sorceries"], ["Artifact", "Artifacts"], ["Enchantment", "Enchantments"]];

// [type, its cards] for the types there are, each card once: an artifact creature is a creature.
function byType(cards) {
  const groups = new Map([...CARD_TYPES.map(([, label]) => [label, []]), ["Other", []], ["Lands", []]]);
  for (const c of cards) {
    const type = CARD_TYPES.find(([type]) => c.types.includes(type));
    groups.get(c.land ? "Lands" : type ? type[1] : "Other").push(c);
  }
  return [...groups].filter(([, list]) => list.length);
}

// 17Lands' numbers for a card of a finished deck: [label, what it means, its cell].
const DECK_COLUMNS = [
  ["Win rate", "Games won when the card was in hand at some point, and how many games that is", (r) => rateCell(r.gih)],
  ["In your colors", "The same win rate in decks of your two main colors", (r) => rateCell(r.in_colors)],
  ["OH WR", "Win rate with the card in the opening hand", (r) => pct(r.oh.wr)],
  ["GD WR", "Win rate with the card drawn after the opening hand", (r) => pct(r.gd.wr)],
  ["IWD", "Improvement when drawn: win rate with the card in hand minus win rate when it stayed in the library", (r) => signedPct(r.gih.wr != null && r.gns.wr != null ? r.gih.wr - r.gns.wr : null)],
  ["In decks", "How often players who took the card put it in their deck", (r) => pct(r.played, 0)],
  ["Avg pick", "Average pick the card is taken at", (r) => pickNo(r.ata)],
  ["Last seen", "Average last pick the card is still around", (r) => pickNo(r.alsa)],
];

// The whole deck with what is known about each card. The server sends the cards in mana order.
function deckStats(d) {
  const { main, companion } = d.list, side = withoutCompanion(d.list);
  const cols = d.ratings ? DECK_COLUMNS.filter(([label]) => label !== "In your colors" || d.ratings.main) : [];
  const mine = d.all.total.games ? new Map(d.cards.all.map((c) => [c.grp, c.gih])) : null;
  const width = 3 + cols.length + (mine ? 1 : 0);
  const row = (c) => {
    const r = d.ratings?.cards[c.id];
    return `<tr><td class="r num">${c.n}</td><td>${mana(c.mana)}</td><td>${cardName(c)}${r?.imported ? ` <span class="tag">card page</span>` : ""}</td>${
      r ? cols.map(([, , cell]) => `<td class="r num">${cell(r)}</td>`).join("") : cols.length ? `<td class="r faint" colspan="${cols.length}">${Object.values(BASIC_NAMES).includes(c.name) ? "" : "no data"}</td>` : ""}${
      mine ? `<td class="r num">${mine.get(c.id)?.games ? tally(mine.get(c.id)) : `<span class="faint">—</span>`}</td>` : ""}</tr>`;
  };
  const groups = (cards) => byType(cards).map(([type, list]) => `<tr><td colspan="${width}" class="fate">${type} · ${copies(list)}</td></tr>${list.map(row).join("")}`).join("");
  const part = (title, cards, rows) => (cards.length ? `<tr><td colspan="${width}" class="part">${title} · ${copies(cards)}</td></tr>${rows}` : "");
  const spells = main.filter((c) => !c.land), curve = MV_LABELS.map(() => 0);
  for (const c of spells) curve[Math.min(5, Math.max(0, c.mv - 1))] += c.n;
  const size = copies(main), of = (test) => copies(main.filter(test));
  return `<section class="panel"><h2>Deck list · v${d.versions.find((v) => v.current).number}</h2>
    <div class="deck-summary"><div>${countsLine({ size, lands: size - copies(spells), creatures: of((c) => !c.land && c.types.includes("Creature")), rocks: of((c) => c.rock) })}
      <div class="deck-counts"><span>Average mana value <b class="num">${spells.length ? (spells.reduce((s, c) => s + c.mv * c.n, 0) / copies(spells)).toFixed(2) : "—"}</b></span></div>
      ${mine ? `<div class="chips"><a class="pill link" href="#/decks/${encodeURIComponent(d.key)}">All your stats with this deck</a></div>` : ""}</div>
      ${curveBars(curve)}</div>
    <div class="wide"><table class="deck-table deck-stats"><thead><tr><th></th><th></th><th>Card</th>${cols.map(([label, about]) => `<th class="r" title="${esc(about)}">${label}</th>`).join("")}${mine ? `<th class="r" title="Your wins and losses with this deck when you had the card in hand">Yours</th>` : ""}</tr></thead>
      <tbody>${groups(main)}${part("Companion", companion, companion.map(row).join(""))}${part("Sideboard", side, groups(side))}</tbody></table></div></section>`;
}

// Between games of a draft: the deck, how it is doing and every game played with it.
function draftPanels(d) {
  return `<div class="stack">
    ${d.draft_id ? `<div class="chips"><a class="pill link" href="${deckHref(d.draft_id)}">Deck builder for this draft</a></div>` : ""}
    ${d.all.total.games ? tiles(d.record, d) : ""}
    ${d.ratings ? credit(d.ratings.info, false) : d.draft_id || d.all.total.games ? noRatings(d.fetching) : ""}
    ${deckStats(d)}
    <section class="panel"><h2>This draft's games · ${tally(d.all.total)}</h2>${gamesTable(d.games, { deck: false })}</section>
  </div>`;
}

// A match Arena lost its connection to: cut off just now, or over without us.
function droppedNotice(live) {
  const d = live.dropped;
  if (!d) return "";
  const last = `Arena last heard from your match vs ${esc(d.opponent || "your opponent")} at <b>${when(d.at)}</b>${d.turn ? `, on turn ${d.turn}` : ""}`;
  const [title, text] = !d.settled
    ? ["Connection lost.", `${last}. ${live.game ? "This is the table as it was then; it carries on here if Arena reconnects." : "If the match is still going, Arena rejoins it once you are logged in."}`]
    : [d.won === false ? "Match lost to a dropped connection." : "A match ended while you were disconnected.",
      `${last}. ${d.won == null ? "Its log doesn't say how the match counted." : `The match ended without you and counted as a <b>${d.won ? "win" : "loss"}</b>.`}`];
  return `<div class="notice bad" style="margin-bottom:16px"><b>${title}</b> ${text}</div>`;
}

function renderIdle(live) {
  const last = live.last_game, draft = live.current_draft;
  const logsOff = live.detailed_logs === false ? `<div class="notice">Arena's Detailed Logs are off. Turn on Options → Account → Detailed Logs (Plugin Support), then restart Arena.</div>` : "";
  if (draft) {
    return `${logsOff}
  <div class="live-head"><div>
    <div class="title">${esc(draft.event || draft.name)} ${colorPips(draft.colors)} <span class="num">${tally(draft.matches)}</span></div>
    <div class="meta">Waiting for the next game</div>
  </div></div>
  ${draftPanels(draft)}`;
  }
  return `
  ${logsOff}
  <div class="big-empty">
    <div class="title">Waiting for a game</div>
    <div class="muted" style="margin-top:6px">Start a match in Arena; this page switches to it on its own.</div>
  </div>
  <div class="grid cols-2" style="max-width:1100px;margin:0 auto">
    <section class="tile"><div class="label">Today</div><div class="value num">${tally(live.today)}</div><div class="sub">${live.today && live.today.wr != null ? pct(live.today.wr) + " win rate" : "no games yet"}</div></section>
    <section class="tile"><div class="label">Last game</div>${last ? `
      <div class="value" style="font-size:20px;margin-top:6px">${result(last.won, last.reason)} vs ${esc(last.opponent || "?")} ${colorPips(last.opp_colors)}</div>
      <div class="sub">${esc(last.deck)} · ${esc(last.event || "")} · ${last.on_play ? "play" : "draw"} · ${last.turns} turns · ${esc(last.reason)} · ${when(last.end)}${last.replay ? ` · <a href="${replayHref(last)}">▶ Replay</a>` : ""}</div>` : `<div class="sub">none yet</div>`}
    </section>
  </div>`;
}

function renderLive() {
  const live = state.live;
  if (!live) return `<div class="big-empty"><div class="title">Connecting…</div></div>`;
  if (live.game) return droppedNotice(live) + renderLiveGame(live.game);
  if (live.between) return droppedNotice(live) + renderBetween(live.between) + (live.current_draft ? `<div style="margin-top:16px">${draftPanels(live.current_draft)}</div>` : "");
  if (live.draft) return renderDraft(live.draft);
  if (live.building) return deckPage(live.building); // picked, not yet submitted
  return droppedNotice(live) + renderIdle(live);
}

// ---------- stats views ----------

async function getJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(url + " " + res.status);
  return res.json();
}

function tiles(rec, deck) {
  const streak = rec.streak ? (rec.streak > 0 ? `W${rec.streak}` : `L${-rec.streak}`) : "—";
  const t = (label, value, sub = "") => `<div class="tile"><div class="label">${label}</div><div class="value">${value}</div><div class="sub">${sub}</div></div>`;
  return `<div class="tiles">
    ${t("Win rate", pct(rec.total.wr), `${tally(rec.total)} in ${rec.total.games} games`)}
    ${deck && deck.post.games ? t("Matches", pct(deck.matches.wr), tally(deck.matches)) + t("Preboard", pct(deck.pre.wr), tally(deck.pre)) + t("Postboard", pct(deck.post.wr), tally(deck.post)) : ""}
    ${t("On the play", pct(rec.play.wr), tally(rec.play))}
    ${t("On the draw", pct(rec.draw.wr), tally(rec.draw))}
    ${t("Streak", streak)}
    ${t("Avg turns", rec.avg_turns != null ? rec.avg_turns.toFixed(1) : "—", "per game")}
    ${t("Avg length", rec.avg_minutes != null ? rec.avg_minutes.toFixed(1) + "m" : "—", "per game")}
  </div>`;
}

// Opponent color combinations: the eight most played, the rest folded into "Other".
function topColors(rows, keep = 8) {
  if (rows.length <= keep) return rows;
  const rest = rows.slice(keep - 1);
  const other = { colors: "other", games: 0, wins: 0, losses: 0 };
  for (const r of rest) { other.games += r.games; other.wins += r.wins; other.losses += r.losses; }
  other.wr = other.wins + other.losses ? other.wins / (other.wins + other.losses) : null;
  return [...rows.slice(0, keep - 1), other];
}

function colorLabel(r) {
  if (r.colors === "other") return `<span class="muted">Other</span>`;
  if (r.colors === "?") return `<span class="faint">unknown</span>`;
  return colorPips(r.colors);
}

function splitTable(title, rows, label) {
  return `<section class="panel"><h2>${title}</h2><table>
    <thead><tr><th>${label[0]}</th><th class="r">Record</th><th>Win rate</th></tr></thead>
    <tbody>${rows.map((r) => `<tr><td>${label[1](r)}</td><td class="r num">${tally(r)}</td><td>${wrCell(r, { n: false })}</td></tr>`).join("") || `<tr><td colspan="3" class="faint">No games</td></tr>`}</tbody></table></section>`;
}

function dailyChart(days) {
  days = days.slice(-30);
  if (!days.length) return `<div class="faint">No games yet.</div>`;
  // Draw at the panel's real width so 1 SVG unit is 1px and text stays 11px.
  const W = Math.max(600, $("#view").clientWidth - 82), H = 190, pad = { l: 28, r: 6, t: 10, b: 22 };
  const max = Math.max(1, ...days.map((d) => Math.max(d.wins, d.losses)));
  const mid = pad.t + (H - pad.t - pad.b) / 2;
  const half = (H - pad.t - pad.b) / 2;
  const step = (W - pad.l - pad.r) / days.length;
  const bw = Math.max(4, Math.min(28, step - 2));
  let bars = "";
  days.forEach((d, i) => {
    const x = pad.l + i * step + (step - bw) / 2;
    const hw = (d.wins / max) * half, hl = (d.losses / max) * half;
    // wins grow up from the baseline, losses down; 4px rounded data ends, 2px gap at the baseline
    if (hw) bars += `<path d="M${x},${mid - 1} v${-(hw - 4)} a4,4 0 0 1 4,-4 h${bw - 8} a4,4 0 0 1 4,4 v${hw - 4} z" fill="var(--win)"/>`;
    if (hl) bars += `<path d="M${x},${mid + 1} v${hl - 4} a4,4 0 0 0 4,4 h${bw - 8} a4,4 0 0 0 4,-4 v${-(hl - 4)} z" fill="var(--loss)"/>`;
    bars += `<rect x="${pad.l + i * step}" y="${pad.t}" width="${step}" height="${H - pad.t - pad.b}" fill="transparent" data-i="${i}"/>`;
  });
  const labelEvery = Math.ceil(days.length / 8);
  const ticks = days.map((d, i) => (i % labelEvery ? "" : `<text class="tick" x="${pad.l + i * step + step / 2}" y="${H - 4}" text-anchor="middle">${d.day.slice(5)}</text>`)).join("");
  setTimeout(() => {
    document.querySelectorAll(".chart rect[data-i]").forEach((r) => {
      const d = days[+r.dataset.i];
      r.addEventListener("mousemove", (ev) => showTip(`<b>${d.day}</b><br>${d.wins} wins · ${d.losses} losses<br>${pct(d.wr)} win rate`, ev));
      r.addEventListener("mouseleave", hideTip);
    });
  });
  return `<div class="legend"><span><i style="background:var(--win)"></i>Wins</span><span><i style="background:var(--loss)"></i>Losses</span></div>
    <div class="chart"><svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Wins and losses per day">
      <line x1="${pad.l}" x2="${W - pad.r}" y1="${mid}" y2="${mid}" stroke="var(--axis)"/>
      <text class="tick" x="${pad.l - 6}" y="${pad.t + 8}" text-anchor="end">${max}</text>
      <text class="tick" x="${pad.l - 6}" y="${H - pad.b}" text-anchor="end">${max}</text>
      ${bars}${ticks}</svg></div>`;
}

function gamesTable(games, { deck = true } = {}) {
  return `<table><thead><tr><th></th><th>When</th>${deck ? "<th>Deck</th>" : ""}<th>Event</th><th>Opponent</th><th></th><th>Game</th><th>Play</th><th class="r">Mull</th><th class="r">Turns</th><th>End</th><th></th></tr></thead>
  <tbody>${games.map((g) => `<tr${deck ? ` class="click" data-deck="${esc(g.deck_key)}"` : ""}>
    <td>${result(g.won, g.reason)}</td><td class="muted num">${when(g.start)}</td>
    ${deck ? `<td>${colorPips(g.colors)} ${esc(g.deck)}</td>` : ""}
    <td class="muted">${esc(g.event || "")}</td><td>${esc(g.opponent || "")}${g.opponent_bot ? ` <span class="tag">bot</span>` : ""}</td><td>${colorPips(g.opp_colors)}</td>
    <td class="muted">${g.best_of > 1 ? `G${g.game_number} ${g.game_number > 1 ? "post" : "pre"}` : ""}</td>
    <td class="muted">${g.on_play == null ? "" : g.on_play ? "play" : "draw"}</td>
    <td class="r num">${g.mulligans}${g.opp_mulligans ? `<span class="n">/${g.opp_mulligans}</span>` : ""}</td>
    <td class="r num">${g.turns ?? ""}</td><td class="muted">${esc(g.reason)}</td>
    <td>${g.replay ? `<a class="pill link" href="${replayHref(g)}">▶ Replay</a>` : ""}</td></tr>`).join("") || `<tr><td colspan="12" class="faint">No games yet.</td></tr>`}</tbody></table>`;
}

function bindDeckRows(root) {
  root.querySelectorAll("tr[data-deck]").forEach((tr) => tr.addEventListener("click", (ev) => { if (!ev.target.closest("a")) location.hash = "#/decks/" + encodeURIComponent(tr.dataset.deck); }));
}

async function renderOverview(root) {
  const s = await getJSON("/api/summary");
  const rec = s.record;
  root.innerHTML = `<div class="stack">
    ${tiles(rec)}
    <section class="panel"><h2>Last 30 days</h2>${dailyChart(s.daily)}</section>
    <div class="grid cols-2">
      ${splitTable("By event", s.events, ["Event", (r) => esc(r.event)])}
      ${splitTable("By opponent colors", topColors(rec.opp_colors), ["Opponent", colorLabel])}
      ${splitTable("By mulligans", Object.entries(rec.mulligans).map(([k, v]) => ({ k, ...v })), ["Mulligans", (r) => r.k])}
      ${splitTable("By format", s.formats, ["Format", (r) => esc(r.format)])}
    </div>
    <section class="panel"><h2>Decks</h2><table><thead><tr><th>Deck</th><th>Event</th><th class="r">Record</th><th>Win rate</th><th>Last played</th></tr></thead>
      <tbody>${s.decks.map((d) => `<tr class="click" data-deck="${esc(d.key)}"><td>${colorPips(d.colors)} ${esc(d.name)}</td><td class="muted">${esc(d.event || "")}</td><td class="r num">${tally(d)}</td><td>${wrCell(d, { n: false })}</td><td class="muted">${when(d.last_played)}</td></tr>`).join("")}</tbody></table></section>
    <section class="panel"><h2>Recent games</h2>${gamesTable(s.recent)}</section>
  </div>`;
  bindDeckRows(root);
}

const CARD_COLS = [
  { key: "name", label: "Card", get: (c) => c.name, str: true },
  { key: "copies", label: "#", get: (c) => c.copies, r: true },
  { key: "gp", label: "GP WR", get: (c) => c.gp.wr, wr: (c) => c.gp, title: "Win rate of games with the card in the deck" },
  { key: "oh", label: "OH WR", get: (c) => c.oh.wr, wr: (c) => c.oh, title: "In the kept opening hand" },
  { key: "gd", label: "GD WR", get: (c) => c.gd.wr, wr: (c) => c.gd, title: "Drawn after the opening hand" },
  { key: "gih", label: "GIH WR", get: (c) => c.gih.wr, wr: (c) => c.gih, title: "Opening hand or drawn" },
  { key: "gns", label: "GNS WR", get: (c) => c.gns.wr, wr: (c) => c.gns, title: "In the deck but never seen" },
  { key: "iwd", label: "IWD", get: (c) => c.iwd, fmt: (c) => signedPct(c.iwd), r: true, title: "GIH WR minus GNS WR" },
  { key: "kept", label: "Kept", get: (c) => c.kept, fmt: (c) => (c.kept == null ? "—" : pct(c.kept, 0) + `<span class="n">${c.offered}</span>`), r: true, title: "Hands offered with the card that were kept" },
  { key: "played", label: "Played WR", get: (c) => c.played.wr, wr: (c) => c.played, title: "Games where the card was cast or played" },
  { key: "avg_turn_played", label: "Turn", get: (c) => c.avg_turn_played, fmt: (c) => c.avg_turn_played ?? "—", r: true, title: "Average turn (yours) first played" },
  { key: "avg_turns_held", label: "Held", get: (c) => c.avg_turns_held, fmt: (c) => c.avg_turns_held ?? "—", r: true, title: "Average turns held before playing" },
];

// Pre- and postboard side by side; "In" and "Out" count the postboard games it was sided in or out.
const COMPARE_COLS = [
  { key: "name", label: "Card", get: (c) => c.name, str: true },
  { key: "main", label: "Main", get: (c) => c.main, r: true, title: "Copies in this version's main deck" },
  { key: "side", label: "Side", get: (c) => c.side, r: true, title: "Copies in this version's sideboard" },
  { key: "in", label: "In", get: (c) => c.in, r: true, title: "Postboard games where copies were sided in" },
  { key: "out", label: "Out", get: (c) => c.out, r: true, title: "Postboard games where copies were sided out" },
  ...[["pre", "Pre"], ["post", "Post"]].flatMap(([k, label]) => [
    { key: k + "_gp", label: label + " GP WR", get: (c) => c[k]?.gp.wr, wr: (c) => c[k]?.gp, title: "Games with the card in the deck" },
    { key: k + "_oh", label: label + " OH WR", get: (c) => c[k]?.oh.wr, wr: (c) => c[k]?.oh, title: "In the kept opening hand" },
    { key: k + "_gih", label: label + " GIH WR", get: (c) => c[k]?.gih.wr, wr: (c) => c[k]?.gih, title: "Opening hand or drawn" },
  ]),
];

const CARD_MODES = [["compare", "Pre vs post"], ["pre", "Preboard"], ["post", "Postboard"], ["all", "All games"]];

// Every card of the 75, played or not, with its pre- and postboard rows.
function compareRows(d) {
  const rows = new Map();
  const row = (id, card) => {
    if (!rows.has(id)) rows.set(id, { id, name: card.name, mana: card.mana, land: card.land, main: 0, side: 0, in: d.boarding[id]?.in ?? 0, out: d.boarding[id]?.out ?? 0 });
    return rows.get(id);
  };
  for (const part of ["main", "side"]) for (const c of d.list[part]) row(c.id, c)[part] = c.n;
  for (const k of ["pre", "post"]) for (const c of d.cards[k]) row(c.grp, c)[k] = c;
  return [...rows.values()];
}

function cardPanel(d) {
  const compare = state.cardMode === "compare";
  const tabs = CARD_MODES.map(([k, label]) => `<button data-mode="${k}" class="${state.cardMode === k ? "active" : ""}">${label}</button>`).join("");
  return `<div class="tabs">${tabs}</div>
    <div class="muted" style="margin:0 0 10px;font-size:12px">Small numbers are game counts. ${compare ? "In and Out count the postboard games it was sided in or out." : "Turn and Held count your own turns."}</div>
    <div class="wide">${compare ? cardTable(compareRows(d), COMPARE_COLS, "pre_gih") : cardTable(d.cards[state.cardMode], CARD_COLS, "gih")}</div>`;
}

function cardTable(cards, cols, fallback) {
  const col = cols.find((c) => c.key === state.sort.key) || cols.find((c) => c.key === fallback);
  const dir = state.sort.asc ? 1 : -1;
  const sorted = [...cards].sort((a, b) => {
    const x = col.get(a), y = col.get(b);
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    return col.str ? dir * String(x).localeCompare(String(y)) : dir * (x - y);
  });
  return `<table class="cards-table"><thead><tr><th></th>${cols.map((c) =>
    `<th class="sortable${c.r ? " r" : ""}${c === col ? " sorted" + (state.sort.asc ? " asc" : "") : ""}" data-key="${c.key}" title="${esc(c.title || "")}">${c.label}</th>`).join("")}</tr></thead>
    <tbody>${sorted.map((c) => `<tr><td style="width:84px">${mana(c.mana)}</td>${cols.map((col) => {
      if (col.key === "name") return `<td>${cardName(c)}${c.land ? ` <span class="tag">land</span>` : ""}</td>`;
      if (col.wr) return `<td>${wrCell(col.wr(c))}</td>`;
      if (col.fmt) return `<td class="r num">${col.fmt(c)}</td>`;
      return `<td class="r num">${col.get(c) ?? "—"}</td>`;
    }).join("")}</tr>`).join("")}</tbody></table>`;
}

function versionsPanel(d) {
  const href = (id) => `#/decks/${encodeURIComponent(d.key)}${id ? "/" + id : ""}`;
  const row = (v, label, id) => `<tr class="click${(d.version || null) === (id || null) ? " on" : ""}" data-href="${href(id)}">
      <td><b>${label}</b>${v.current ? ` <span class="tag">current</span>` : ""}</td>
      <td class="muted">${v.first_played ? when(v.first_played) : id ? "not played" : ""}</td>
      <td class="r num">${tally(v.matches)}</td><td class="r num">${tally(v.total)}</td><td>${wrCell(v.pre)}</td><td>${wrCell(v.post)}</td>
      <td class="changes">${v.changes ? changes(v.changes.main) + (v.changes.side.length ? ` <span class="faint">side</span> ${changes(v.changes.side)}` : "") : ""}</td></tr>`;
  const all = { total: d.all.total, pre: d.all.pre, post: d.all.post, matches: d.all.matches };
  return `<section class="panel"><h2>Versions</h2><table>
    <thead><tr><th>Version</th><th>First played</th><th class="r">Matches</th><th class="r">Games</th><th>Preboard</th><th>Postboard</th><th>Changes</th></tr></thead>
    <tbody>${row(all, "All versions", null)}${[...d.versions].reverse().map((v) => row(v, "v" + v.number, v.id)).join("")}</tbody></table></section>`;
}

// The companion is one of the sideboard cards, so it is listed once, on its own.
const withoutCompanion = (list) => list.side.map((c) => ({ ...c, n: c.n - (list.companion.find((x) => x.id === c.id)?.n ?? 0) })).filter((c) => c.n > 0);

function listPanel(d) {
  const shown = d.versions.find((v) => v.id === d.version) || d.versions.find((v) => v.current);
  const count = (cards) => cards.reduce((s, c) => s + c.n, 0);
  const part = (title, cards) => `<div><div class="muted" style="margin-bottom:6px">${title} · ${count(cards)}</div>${cards.map((c) => `<div class="listrow"><span class="num">${c.n}</span><span>${cardName(c)}</span>${mana(c.mana)}</div>`).join("")}</div>`;
  const { main, companion } = d.list, side = withoutCompanion(d.list);
  const rest = (companion.length ? part("Companion", companion) : "") + (side.length ? part("Sideboard", side) : "");
  return `<section class="panel"><h2>Deck list · v${shown.number}</h2><div class="decktext">${part("Main", main)}${rest ? `<div class="stack">${rest}</div>` : ""}</div></section>`;
}

// How popular an archetype is, as a tag. No tag without published decks to go by.
function metaShare(a) {
  if (a.share == null) return "";
  return ` <span class="tag" title="Its share of the decks Magic Online recently published for Standard events">${a.share ? pct(a.share) + " of meta" : "off-meta"}</span>`;
}

// The Standard decks under their meta archetypes (see gnulligan/archetypes.py), then all other decks.
function deckGroups(s, row) {
  const decks = new Map(s.decks.map((d) => [d.key, d]));
  const groups = s.archetypes.map((a) => `<div class="deck-group"><span><b>${esc(a.name ?? "No known archetype")}</b>${metaShare(a)}</span><span class="num muted">${tally(a.tally)}</span></div>
    ${a.decks.map((key) => { const d = decks.get(key); decks.delete(key); return row(d); }).join("")}`).join("");
  const link = (repo, text) => `<a href="https://github.com/${repo}" target="_blank" rel="noreferrer">${text}</a>`;
  const { meta } = s;
  const about = `Archetypes as defined by ${link("Badaro/MTGOFormatData", "MTGOFormatData")}.${meta.decks ? ` Meta share is of ${meta.decks.toLocaleString()} decks from Magic Online's Standard events, ${esc(meta.from)} to ${esc(meta.to)}, by way of ${link("Jiliac/MTGODecklistCache", "MTGODecklistCache")}.` : ""}`;
  return `<h2>Standard decks</h2><div class="note">${about}</div>${groups}
    ${decks.size ? `<h2 class="deck-others">Other decks</h2>${[...decks.values()].map(row).join("")}` : ""}`;
}

async function renderDecks(root, key, version) {
  const s = await getJSON("/api/summary");
  if (!key && s.decks.length) key = s.decks[0].key;
  const row = (d) =>
    `<a href="#/decks/${encodeURIComponent(d.key)}" class="${d.key === key ? "active" : ""}"><span><span class="dn">${esc(d.name)}</span>${d.versions > 1 ? ` <span class="tag">v${d.versions}</span>` : ""}<br><span class="faint" style="font-size:12px">${colorPips(d.colors)} ${esc(d.event || "")}</span></span><span class="num muted">${tally(d)}</span></a>`;
  const list = `<section class="panel decklist">${s.archetypes.length ? deckGroups(s, row) : `<h2>Decks</h2>${s.decks.map(row).join("") || `<div class="faint">No decks yet.</div>`}`}</section>`;
  if (!key) { root.innerHTML = `<div class="grid cols-side">${list}<div></div></div>`; return; }
  const d = await getJSON("/api/deck?key=" + encodeURIComponent(key) + (version ? "&version=" + encodeURIComponent(version) : ""));
  const rec = d.record;
  root.innerHTML = `<div class="grid cols-side">${list}<div class="stack">
    <div class="live-head"><div><div class="title">${esc(d.name)} ${colorPips(d.colors)}</div><div class="meta">${esc(d.event || "")}${d.archetype?.name ? ` · ${esc(d.archetype.name)}${metaShare(d.archetype)}` : ""}</div></div></div>
    ${versionsPanel(d)}
    ${tiles(rec, d)}
    <section class="panel"><h2>Cards</h2><div id="cards">${cardPanel(d)}</div></section>
    ${listPanel(d)}
    <div class="grid cols-2">
      ${splitTable("By mulligans", Object.entries(rec.mulligans).map(([k, v]) => ({ k, ...v })), ["Mulligans", (r) => r.k])}
      ${splitTable("By opponent colors", topColors(rec.opp_colors), ["Opponent", colorLabel])}
    </div>
    <section class="panel"><h2>Games</h2>${gamesTable(d.games, { deck: false })}</section>
  </div></div>`;
  root.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", () => { location.hash = tr.dataset.href; }));
  bindCards(root.querySelector("#cards"), d);
}

function bindCards(panel, d) {
  const redraw = () => { panel.innerHTML = cardPanel(d); bindCards(panel, d); };
  panel.querySelectorAll("th.sortable").forEach((th) => th.addEventListener("click", () => {
    const k = th.dataset.key;
    state.sort = { key: k, asc: state.sort.key === k ? !state.sort.asc : k === "name" };
    redraw();
  }));
  panel.querySelectorAll("button[data-mode]").forEach((b) => b.addEventListener("click", () => { state.cardMode = b.dataset.mode; redraw(); }));
}

async function renderDrafts(root) {
  const s = await getJSON("/api/drafts");
  root.innerHTML = `<div class="grid cols-2">
    <section class="stack">${s.drafts.map((d) => `<div class="panel"><h2>${esc(d.event || "Draft")} · ${when(d.time)} · ${d.picks.length} picks</h2>
      <div class="chips" style="margin-bottom:10px"><a class="pill link" href="${draftHref(d.draft_id)}">▶ Replay draft</a><a class="pill link" href="${deckHref(d.draft_id)}">Deck builder</a></div>
      <div class="turnline">${d.picks.map((p) => `<div class="t">P${p.pack}p${p.pick}</div><div class="cards">${p.picked.map((c) => chip(c)).join("")}</div>`).join("")}</div></div>`).join("") || `<div class="panel faint">No drafts in the logs yet.</div>`}</section>
    <section class="stack">${s.compare.map(youVsEveryone).join("")}<div class="panel"><h2>Your pick order</h2><div class="muted" style="margin:-4px 0 10px;font-size:12px">ATA: average pick you took the card at. ALSA: average last pick it was still in a pack you saw. From your drafts only.</div>
      <div class="scroll"><table><thead><tr><th></th><th>Card</th><th class="r">ATA</th><th class="r">Taken</th><th class="r">ALSA</th><th class="r">Seen</th></tr></thead>
      <tbody>${s.cards.map((c) => `<tr class="${c.taken ? "" : "dim"}"><td style="width:84px">${mana(c.mana)}</td><td>${cardName(c)}</td><td class="r num">${c.ata ?? "—"}</td><td class="r num">${c.taken}</td><td class="r num">${c.alsa ?? "—"}</td><td class="r num">${c.seen}</td></tr>`).join("")}</tbody></table></div>
    </div></section></div>`;
}

async function renderGames(root) {
  const s = await getJSON("/api/summary");
  root.innerHTML = `<section class="panel"><h2>Recent games</h2>${gamesTable(s.recent)}</section>`;
  bindDeckRows(root);
}

// ---------- routing ----------

async function render() {
  const root = $("#view");
  renderHeader();
  try {
    if (state.view === "live") root.innerHTML = renderLive();
    else if (state.view === "overview") await renderOverview(root);
    else if (state.view === "decks") await renderDecks(root, state.param, state.param2);
    else if (state.view === "drafts" && state.param && state.param2 === "deck") renderDeck(root, state.param);
    else if (state.view === "drafts" && state.param) await renderDraftReplay(root, state.param, state.param2);
    else if (state.view === "drafts") await renderDrafts(root);
    else if (state.view === "games") await renderGames(root);
    else if (state.view === "replay") await renderReplay(root, state.param, state.param2);
    else if (state.view === "settings") await renderSettings(root);
  } catch (err) {
    root.innerHTML = `<div class="notice">Couldn't load this view: ${esc(err.message)}</div>`;
  }
}

function route() {
  const [, view, param, param2] = (location.hash || "#/live").split("/");
  state.view = view || "live";
  state.param = param ? decodeURIComponent(param) : null;
  state.param2 = param2 ? decodeURIComponent(param2) : null;
  if (state.view !== "replay") closeReplay();
  render();
}

window.addEventListener("hashchange", route);

function connect() {
  const es = new EventSource("/api/stream");
  es.addEventListener("live", (ev) => {
    const prev = state.live;
    state.live = JSON.parse(ev.data);
    const started = state.live.game && !(prev && prev.game);
    if (started && state.view !== "live" && state.view !== "replay") { location.hash = "#/live"; return; }
    renderHeader();
    if (state.view === "live") $("#view").innerHTML = renderLive();
  });
  es.addEventListener("stats", () => {
    deckEpoch++;
    if (state.view === "live") syncBuilds();
    else if (state.view !== "replay") render();
    else if (!state.live?.game) replayGrew(null);
  });
  es.addEventListener("replay", (ev) => replayGrew(JSON.parse(ev.data)));
  es.onerror = () => {
    const conn = $("#conn");
    conn.querySelector(".dot").className = "dot bad";
    conn.querySelector("span").textContent = "Disconnected";
  };
}

// Started once replay.js, which this file's routes use, has loaded too.
window.addEventListener("DOMContentLoaded", () => { route(); connect(); });
