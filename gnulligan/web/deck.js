"use strict";

// The deck the server suggests from a draft's picks (/api/build): a panel beside the pack while
// drafting and a full page (#/drafts/<id>/deck). Clicking a card forces it in or out of the deck.

const deckHref = (id) => draftHref(id, "deck");
const builds = new Map(); // draft id -> {data, text, url, asked, before, error, stamp, focus, timer, retry}
let deckEpoch = 0; // raised when the server says picks or ratings changed
let deckPageHtml = ""; // the full page as last drawn

const LOCK = `<svg class="lock" viewBox="0 0 10 12" role="img" aria-label="Locked by you"><path d="M2.5 5.5v-2a2.5 2.5 0 0 1 5 0v2" fill="none" stroke="currentColor" stroke-width="1.6"/><rect x="0.5" y="5" width="9" height="6.5" rx="1.2" fill="currentColor"/></svg>`;
const MV_LABELS = ["0–1", "2", "3", "4", "5", "6+"];
const BASIC_NAMES = { W: "Plains", U: "Island", B: "Swamp", R: "Mountain", G: "Forest" };

// ---------- what is asked for ----------

const noPrefs = () => ({ colors: "", in: [], out: [] });

// Forced cards and pinned colors are kept per draft, so a reload doesn't lose them.
function deckPrefs(id) {
  try {
    return { ...noPrefs(), ...JSON.parse(localStorage.getItem("deck:" + id)) };
  } catch {
    return noPrefs();
  }
}

function savePrefs(id, p) {
  if (p.colors || p.in.length || p.out.length) localStorage.setItem("deck:" + id, JSON.stringify(p));
  else localStorage.removeItem("deck:" + id);
}

function buildUrl(id) {
  const p = deckPrefs(id);
  return "/api/build?" + new URLSearchParams({ id, ...(p.colors && { colors: p.colors }),
    ...(p.in.length && { in: p.in.join() }), ...(p.out.length && { out: p.out.join() }) });
}

// What we have for a draft now. `stamp` is whatever else the caller knows would change the answer;
// anything newer is fetched in the background and drawn when it comes.
function buildOf(id, stamp) {
  if (!builds.has(id)) builds.set(id, {});
  const b = builds.get(id);
  if (stamp !== undefined) b.stamp = stamp;
  clearTimeout(b.timer);
  b.timer = setTimeout(() => fetchBuild(id, b), 30); // a pick's "live" and "stats" events come together
  return b;
}

async function fetchBuild(id, b) {
  const url = buildUrl(id), asked = `${url} ${b.stamp} ${deckEpoch}`;
  if (asked === b.asked) return;
  b.asked = asked;
  let text = null, error = null;
  try {
    const res = await fetch(url);
    text = await res.text();
    if (!res.ok) error = `the server answered ${res.status}`;
  } catch {
    error = "gnulligan isn't running";
  }
  if (b.asked !== asked) return; // a newer question is on its way
  if (error) {
    b.error = error;
    // After a draft nothing else would make us ask again.
    clearTimeout(b.retry);
    b.retry = setTimeout(() => { b.asked = null; syncBuilds(); }, 3000);
  } else {
    if (text === b.text && url === b.url && !b.error) return;
    const data = JSON.parse(text);
    // Cards are marked against the deck shown before the last pick or click.
    if (b.data && (b.url !== url || b.data.picks !== data.picks)) b.before = b.data.deck;
    Object.assign(b, { data, text, url, error: null });
  }
  drawBuild(id);
}

// Only the deck is redrawn, so the rest of the page keeps its place.
function drawBuild(id) {
  for (const el of document.querySelectorAll("[data-build]")) {
    if (el.dataset.build !== id) continue;
    if (el.dataset.kind === "page") el.outerHTML = deckPageHtml = deckPage(id);
    else el.outerHTML = deckPanel(id);
  }
  const b = builds.get(id);
  if (b.focus) {
    document.querySelector(`button[data-move="${b.focus}"]`)?.focus({ preventScroll: true });
    b.focus = null;
  }
}

// The server says picks or ratings changed: ask again for whatever is on screen.
function syncBuilds() {
  for (const el of document.querySelectorAll("[data-build]")) buildOf(el.dataset.build);
}

// ---------- pieces shared by the panel and the page ----------

const copies = (rows) => rows.reduce((s, r) => s + r.n, 0);

function counted(deck) {
  const m = new Map();
  for (const r of deck?.main || []) m.set(r.card.id, (m.get(r.card.id) || 0) + r.n);
  return m;
}

// What came into the main deck and what left it since `before`.
function deckDiff(before, deck) {
  if (!before) return { added: new Set(), removed: [] };
  const was = counted(before), now = counted(deck);
  return {
    added: new Set([...now].filter(([id, n]) => n > (was.get(id) || 0)).map(([id]) => id)),
    removed: before.main.filter((r) => (now.get(r.card.id) || 0) < r.n).map((r) => r.card),
  };
}

function byMana(rows) {
  const groups = [...MV_LABELS.map((l) => [l + " mana", []]), ["Lands", []]];
  for (const r of rows) groups[r.card.land ? 6 : Math.min(5, Math.max(0, r.card.mv - 1))][1].push(r);
  return groups.filter(([, list]) => list.length);
}

const moveAttrs = (r, from) => `data-move="${esc(r.card.id)}" data-from="${from}" data-locked="${esc(r.locked || "")}"`;
const moveLabel = (r, from) => esc(`${r.card.name}: ${r.locked ? "unlock" : from === "main" ? "move to the sideboard" : "move into the deck"}`);

// A deck's or option's main colors, then what it splashes.
const deckColors = (d) => colorPips(d.colors) + (d.splash ? `<span class="faint">+</span>${colorPips(d.splash)}` : "");

function colorOptions(id, data) {
  const { colors: pinned, in: forced, out: left } = deckPrefs(id);
  const options = [...data.options];
  // A pinned combination that dropped off the list must still be there to unpin.
  if (pinned && !options.some((o) => o.colors === pinned)) options.push({ colors: pinned, splash: "", score: null, playables: null });
  return `<div class="deck-colors">${options.map((o) => {
    const on = o.colors === (pinned || data.deck?.colors);
    const about = `${o.playables == null ? "" : `${o.playables} playables. `}${o.score == null ? "" : "The number only rates these color choices against each other: higher is better. It is not your chance of winning. "}${o.colors === pinned ? "Pinned: click to go back to automatic." : "Click to pin these colors."}`;
    return `<button class="pill link${on ? " on" : ""}" data-colors="${esc(o.colors)}" aria-pressed="${o.colors === pinned}" title="${esc(about)}">${o.colors === pinned ? LOCK : ""}${deckColors(o)}${o.score != null ? `<b class="num">${Math.round(o.score * 100)}</b>` : o.playables != null ? `<b class="num">${o.playables}</b> playables` : ""}</button>`;
  }).join("")}${pinned || forced.length || left.length ? `<button class="pill link clear" data-clear>Clear changes</button>` : ""}</div>`;
}

function countsLine(deck) {
  return `<div class="deck-counts"><span><b class="num">${deck.size - deck.lands}</b> spells</span><span><b class="num">${deck.creatures}</b> creatures</span><span><b class="num">${deck.lands}</b> lands</span>${deck.rocks ? `<span><b class="num">${deck.rocks}</b> mana rock${deck.rocks > 1 ? "s" : ""}</span>` : ""}<span><b class="num">${deck.size}</b> cards</span>${deck.missing ? `<span class="warn">${deck.missing} more playable${deck.missing > 1 ? "s" : ""} needed</span>` : ""}</div>`;
}

function cameOut(diff) {
  return diff.removed.length ? `<div class="came-out"><span class="change out">Just came out</span>${diff.removed.map((c) => chip(c)).join("")}</div>` : "";
}

function basicsLine(deck, before) {
  const colors = [..."WUBRG"].filter((c) => deck.basics[c] || before?.basics[c]);
  if (!colors.length) return "";
  return `<div class="deck-basics"><span class="muted">Basic lands</span>${colors.map((c) => {
    const n = deck.basics[c] || 0, change = before ? n - (before.basics[c] || 0) : 0;
    return `<span class="basic" title="${n} ${BASIC_NAMES[c]}"><span class="pip ${c}"></span> ${BASIC_NAMES[c]} <b class="num">×${n}</b>${change ? ` <span class="change ${change > 0 ? "in" : "out"}">${change > 0 ? "+" : "−"}${Math.abs(change)}</span>` : ""}</span>`;
  }).join("")}</div>`;
}

const deckNotes = (deck) => (deck.notes.length ? `<ul class="deck-notes">${deck.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : "");

const deckCombos = (deck) => (deck.combos.length ? `<div class="deck-combos"><h3 title="Known combos you have every piece of, from Commander Spellbook and cube guides">Combos in this deck</h3>${deck.combos.map((c) => `<div>${c.cards.map(cardName).join(" + ")} <span class="muted">${esc(c.what)}</span></div>`).join("")}</div>` : "");

// ---------- the panel beside the pack ----------

function compactRow(r, added) {
  const about = [r.why, r.locked && "locked, click to unlock"].filter(Boolean).join(" · ");
  return `<button class="deck-card${added ? " new" : ""}" ${moveAttrs(r, "main")} data-card="${esc(r.card.id)}" title="" aria-label="${moveLabel(r, "main")}${about ? esc(` (${about})`) : ""}">
    <span class="bar" style="background:${cardColor(r.card)}"></span><span class="dc-name">${esc(r.card.name)}</span>${r.n > 1 ? `<b class="num">×${r.n}</b>` : ""}${added ? `<span class="tag">new</span>` : ""}${r.locked ? LOCK : ""}${mana(r.card.mana)}</button>`;
}

const sideChip = (r, gone) => `<button class="card-chip side-card${gone ? " gone" : ""}${r.locked ? " locked" : ""}" ${moveAttrs(r, "side")} data-card="${esc(r.card.id)}" title="" aria-label="${moveLabel(r, "side")}"><span class="bar" style="background:${cardColor(r.card)}"></span>${esc(r.card.name)}${r.n > 1 ? ` ×${r.n}` : ""}${r.locked ? LOCK : ""}</button>`;

// Empty, and hidden, until there are enough picks to suggest a deck.
function deckPanel(id, stamp) {
  const b = buildOf(id, stamp);
  const data = b.data, deck = data?.deck;
  const attrs = `data-build="${esc(id)}" data-kind="panel"`;
  if (!deck) {
    return b.error ? `<div class="notice" ${attrs}>Couldn't ${data ? "update" : "build"} the deck: ${esc(b.error)}.</div>` : `<section class="deck-empty" ${attrs}></section>`;
  }
  const diff = deckDiff(b.before, deck);
  const gone = new Set(diff.removed.map((c) => c.id));
  return `<section class="panel deck-panel" ${attrs}>
    <div class="deck-head"><h2>Your deck so far</h2><a class="pill link" href="${deckHref(id)}">Full page</a></div>
    ${b.error ? `<div class="notice">Couldn't update the deck: ${esc(b.error)}.</div>` : ""}
    ${colorOptions(id, data)}
    ${countsLine(deck)}
    ${cameOut(diff)}
    <div class="deck-list">${byMana(deck.main).map(([label, rows]) => `<h3>${label} <span class="num">${copies(rows)}</span></h3>${rows.map((r) => compactRow(r, diff.added.has(r.card.id))).join("")}`).join("")}</div>
    ${basicsLine(deck, b.before)}
    ${deckCombos(deck)}
    ${deckNotes(deck)}
    ${data.side.length ? `<div class="deck-side"><h3>Sideboard <span class="num">${copies(data.side)}</span></h3><div class="chiprow">${data.side.map((r) => sideChip(r, gone.has(r.card.id))).join("")}</div></div>` : ""}
  </section>`;
}

// ---------- the full page ----------

function deckTable(rows, from, rated, marked) {
  return `<table class="deck-table"><thead><tr><th></th><th>Card</th>${rated ? `<th class="r" title="How much the builder wants the card: its win rate against an average card in these colors, plus how often players put it in their decks">Value</th><th title="Games won when the card was in hand, in 17Lands' data">Win rate</th>` : ""}<th>Why</th></tr></thead>
    <tbody>${rows.map(([label, list]) => `${label ? `<tr><td colspan="${rated ? 5 : 3}" class="fate">${label} · ${copies(list)}</td></tr>` : ""}${list.map((r) => {
      const mark = marked.has(r.card.id);
      return `<tr class="click${mark ? (from === "main" ? " new" : " gone") : ""}" ${moveAttrs(r, from)}><td>${mana(r.card.mana)}</td>
        <td><button class="deck-name" ${moveAttrs(r, from)} data-card="${esc(r.card.id)}" title="" aria-label="${moveLabel(r, from)}"><span class="bar" style="background:${cardColor(r.card)}"></span>${esc(r.card.name)}</button>${r.n > 1 ? ` <b class="num">×${r.n}</b>` : ""}${mark && from === "main" ? ` <span class="tag">new</span>` : ""}${r.locked ? ` ${LOCK}` : ""}</td>
        ${rated ? `<td class="r num">${signedPct(r.value)}</td><td${r.gih ? ` title="${r.gih.games.toLocaleString()} games"` : ""}>${wrCell(r.gih, { n: false })}</td>` : ""}
        <td class="why">${esc(r.why)}</td></tr>`;
    }).join("")}`).join("")}</tbody></table>`;
}

function curveBars(curve) {
  const most = Math.max(1, ...curve);
  return `<div class="curve">${curve.map((n, i) => `<div title="${n} cards at ${MV_LABELS[i]} mana"><b class="num">${n}</b><i style="height:${Math.round((n / most) * 70)}px"></i><span class="muted">${MV_LABELS[i]}</span></div>`).join("")}</div>`;
}

function sourceTable(deck) {
  const colors = [..."WUBRG"].filter((c) => deck.sources[c] || deck.pips[c]);
  return `<table><thead><tr><th>Color</th><th class="r" title="Lands and mana rocks that make this color">Sources</th><th class="r" title="Colored mana symbols in your costs">Symbols in costs</th></tr></thead>
    <tbody>${colors.map((c) => `<tr><td><span class="pip ${c}" title="${BASIC_NAMES[c]}"></span></td><td class="r num">${deck.sources[c] || 0}</td><td class="r num">${deck.pips[c] || 0}</td></tr>`).join("") || `<tr><td colspan="3" class="faint">No colored cards.</td></tr>`}</tbody></table>`;
}

function playedPanel(p) {
  const list = (title, cards) => `<div><div class="muted">${title} · ${cards.length}</div><div class="chiprow">${cards.map((c) => chip(c)).join("") || `<span class="faint">none</span>`}</div></div>`;
  return `<section class="panel played"><div class="deck-head"><h2>What you played</h2><a class="pill link" href="#/decks/${encodeURIComponent(p.deck_id)}">${esc(p.deck_name || "Your deck")}</a></div>
    <div class="note">${p.only_played.length || p.only_suggested.length ? `${p.same} nonbasic cards are in both your deck and this suggestion.` : "You played exactly the suggested nonbasic cards."}</div>
    ${p.only_played.length || p.only_suggested.length ? `<div class="grid cols-2">${list("Only in your deck", p.only_played)}${list("Only suggested here", p.only_suggested)}</div>` : ""}</section>`;
}

function deckPage(id) {
  const b = buildOf(id);
  const data = b.data, deck = data?.deck;
  const head = `<div class="live-head"><div><div class="title">${data?.played ? "Suggested deck" : "Your deck"} ${deck ? deckColors(deck) : ""}</div>
      ${data ? `<div class="meta">${esc(data.event || "Draft")} · ${when(data.time)} · ${data.picks} picks${data.complete ? "" : " · still drafting"}</div>` : ""}</div>
    <div class="chips"><a class="pill link" href="${draftHref(id)}">▶ Replay draft</a><a class="pill link" href="#/drafts">All drafts</a></div></div>`;
  const page = (body) => `<div class="deck-page" data-build="${esc(id)}" data-kind="page">${head}${b.error ? `<div class="notice">Couldn't ${data ? "update" : "build"} the deck: ${esc(b.error)}.</div>` : ""}${body}</div>`;
  if (!data) return page(b.error ? "" : `<div class="big-empty"><div class="muted">Building your deck…</div></div>`);
  const ratings = data.info ? credit(data.info) : noRatings(data.fetching);
  if (!deck) return page(`${ratings}<div class="panel faint">Too few picks so far to suggest a deck.</div>`);
  const rated = !!data.info;
  const diff = deckDiff(b.before, deck);
  const lands = deck.main.filter((r) => r.card.land);
  return page(`${ratings}
    <div class="deck-bar">${colorOptions(id, data)}${countsLine(deck)}</div>
    ${cameOut(diff)}
    <div class="deck-cols">
      <section class="panel"><h2>Spells · ${deck.size - deck.lands}</h2>${deckTable(byMana(deck.main.filter((r) => !r.card.land)), "main", rated, diff.added)}</section>
      <div class="stack">
        <section class="panel"><h2>Lands · ${deck.lands}</h2>${basicsLine(deck, b.before)}${lands.length ? deckTable([["", lands]], "main", rated, diff.added) : ""}</section>
        ${deck.combos.length ? `<section class="panel">${deckCombos(deck)}</section>` : ""}
        <section class="panel"><h2>Mana curve</h2>${curveBars(deck.curve)}</section>
        <section class="panel"><h2>Colors</h2>${sourceTable(deck)}${deckNotes(deck)}</section>
      </div>
      <section class="panel side"><h2>Sideboard · ${copies(data.side)}</h2>${data.side.length ? deckTable([["", data.side]], "side", rated, new Set(diff.removed.map((c) => c.id))) : `<div class="faint">Every pick is in the deck.</div>`}</section>
    </div>
    ${data.played ? playedPanel(data.played) : ""}`);
}

// Redrawn only when something differs, so hovering and focus survive unrelated updates.
function renderDeck(root, id) {
  const html = deckPage(id);
  const shown = root.querySelector(".deck-page")?.dataset.build === id;
  if (!shown || html !== deckPageHtml) root.innerHTML = deckPageHtml = html;
}

// ---------- clicks ----------

window.addEventListener("click", (ev) => {
  const el = ev.target.closest?.("[data-move], [data-colors], [data-clear]");
  const id = el?.closest("[data-build]")?.dataset.build;
  if (!id) return;
  let p = deckPrefs(id);
  if (el.dataset.colors !== undefined) {
    p.colors = p.colors === el.dataset.colors ? "" : el.dataset.colors;
  } else if (el.dataset.move !== undefined) {
    const grp = +el.dataset.move;
    const [list, other] = el.dataset.from === "main" ? [p.out, p.in] : [p.in, p.out];
    if (el.dataset.locked) {
      p.in = p.in.filter((g) => g !== grp);
      p.out = p.out.filter((g) => g !== grp);
    } else {
      // One copy: a lock the other way is taken back first.
      if (other.includes(grp)) other.splice(other.indexOf(grp), 1);
      list.push(grp);
    }
    if (ev.detail === 0) builds.get(id).focus = grp; // from the keyboard: stay on the card
  } else {
    p = noPrefs();
  }
  savePrefs(id, p);
  hidePic();
  buildOf(id);
});
