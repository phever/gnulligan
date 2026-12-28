"use strict";

// Steps through a game's frames (see gnulligan/replay.py for their format). A game that is
// still being played keeps growing: while the last frame is showing, new ones are followed.

const STEP_MS = 900;
let rp = null; // the open replay

function closeReplay() {
  if (rp) clearInterval(rp.timer);
  rp = null;
}

async function renderReplay(root, matchId, number) {
  closeReplay();
  if (!matchId) {
    // No game named: the one being played, or else the latest.
    const target = state.live?.game || (await getJSON("/api/summary")).recent.find((g) => g.replay);
    if (!target) { root.innerHTML = `<div class="big-empty"><div class="title">No replays yet</div><div class="muted">Games are recorded as you play them.</div></div>`; return; }
    history.replaceState(null, "", replayHref(target));
    matchId = target.match_id; number = target.game_number;
  }
  const mine = rp = { match: matchId, game: +number, frames: [], cards: {}, counters: {}, rev: -1, at: 0, live: false, follow: false, timer: null, busy: false, open: new Set() };
  root.innerHTML = `
    <div class="live-head" id="rp-head"></div>
    <div class="replay">
      <div class="stack">
        <div class="panel rp-controls">
          <button id="rp-turn-back" title="Previous turn (↑)">⏮</button>
          <button id="rp-back" title="Step back (←)">◀</button>
          <button id="rp-play" title="Play or pause (space)">▶ Play</button>
          <button id="rp-next" title="Step forward (→)">▶</button>
          <button id="rp-turn-next" title="Next turn (↓)">⏭</button>
          <input type="range" id="rp-seek" min="0" value="0" aria-label="Position in the game">
          <span id="rp-pos" class="num muted"></span>
          <button id="rp-live" hidden>● Live</button>
        </div>
        <div id="rp-table"></div>
      </div>
      <section class="panel"><h2>What happened</h2><div id="rp-log"></div></section>
    </div>`;
  $("#rp-back").onclick = () => seek(rp.at - 1);
  $("#rp-next").onclick = () => seek(rp.at + 1);
  $("#rp-turn-back").onclick = () => seekTurn(-1);
  $("#rp-turn-next").onclick = () => seekTurn(1);
  $("#rp-play").onclick = togglePlay;
  $("#rp-seek").oninput = (ev) => { stopPlay(); seek(+ev.target.value); };
  $("#rp-live").onclick = () => { stopPlay(); seek(rp.frames.length - 1); };
  $("#rp-log").onclick = (ev) => { const row = ev.target.closest("[data-at]"); if (row) { stopPlay(); seek(+row.dataset.at); } };
  await loadHead();
  if (rp !== mine) return;
  await loadFrames();
  if (rp !== mine) return;
  // A finished game opens at its start, one being played at the current moment.
  seek(mine.live ? mine.frames.length - 1 : 0);
}

async function loadHead() {
  const mine = rp;
  const m = await getJSON("/api/match?id=" + encodeURIComponent(mine.match));
  if (rp !== mine) return;
  const g = m.games.find((x) => x.game_number === mine.game) || m.games[0];
  mine.opponent = g.opponent || "Opponent";
  const tabs = m.games.map((x) => `<a class="pill link${x.game_number === mine.game ? " on" : ""}" href="${replayHref({ match_id: mine.match, game_number: x.game_number })}">Game ${x.game_number} ${x.live ? `<span class="live-dot">● live</span>` : result(x.won, x.reason)}</a>`).join("");
  $("#rp-head").innerHTML = `<div><div class="title">vs ${esc(mine.opponent)}</div>
      <div class="meta">${esc(g.event || "")} · ${esc(g.deck || "deck")}${g.on_play == null ? "" : ` · on the ${g.on_play ? "play" : "draw"}`}${g.best_of > 1 ? ` · ${g.game_number > 1 ? "postboard" : "preboard"}` : ""}</div>
      ${g.boarded.length ? `<div class="meta">Sideboarded: ${changes(g.boarded)}</div>` : ""}</div>
    <div class="chips">${tabs}</div>`;
}

// Fetch the frames we don't have yet.
async function loadFrames() {
  const mine = rp;
  if (mine.busy) { mine.again = true; return; }
  mine.busy = true;
  try {
    do {
      mine.again = false;
      const q = `match=${encodeURIComponent(mine.match)}&game=${mine.game}&from=${mine.frames.length}&rev=${mine.rev}`;
      const data = await getJSON("/api/replay?" + q);
      if (rp !== mine) return;
      mine.frames.length = data.from;
      mine.frames.push(...data.frames);
      Object.assign(mine.cards, data.cards);
      Object.assign(mine.counters, data.counters);
      mine.rev = data.rev;
      mine.live = data.live;
      drawLog(data.from);
    } while (mine.again);
  } finally {
    mine.busy = false;
  }
}

// The server says the current game's replay changed.
async function replayGrew(now) {
  if (!rp) return;
  if (!now) {
    if (!rp.live) return;
    now = { match: rp.match, game: rp.game }; // over without us: get how it ended
  }
  if (now.match !== rp.match) {
    // A new match started: go along if we were watching live.
    if (now.live && rp.follow) location.hash = replayHref({ match_id: now.match, game_number: now.game });
    return;
  }
  if (now.game !== rp.game) {
    // The next game of the match started: go along if we were watching live.
    if (now.live && now.game > rp.game && rp.follow) location.hash = replayHref({ match_id: now.match, game_number: now.game });
    else if (now.live && rp.head !== now.game) { rp.head = now.game; loadHead(); }
    return;
  }
  const mine = rp;
  const wasLive = mine.live;
  try {
    await loadFrames();
    if (rp !== mine) return;
    if (wasLive && !mine.live) await loadHead();
  } catch (err) {
    return; // the next change tries again
  }
  if (rp !== mine) return;
  if (mine.follow && !mine.timer) seek(mine.frames.length - 1);
  else seek(mine.at);
}

// ---------- moving around ----------

function seek(i) {
  if (!rp) return;
  if (!rp.frames.length) {
    rp.follow = rp.live; // opened before the first frame: follow once it comes
    $("#rp-table").innerHTML = `<div class="panel faint">Waiting for the game to start.</div>`;
    return;
  }
  const last = rp.frames.length - 1;
  rp.at = Math.max(0, Math.min(last, i));
  // Once following, stay so when the game ends, to move on to the next game.
  rp.follow = rp.at === last && (rp.live || rp.follow);
  const f = rp.frames[rp.at];
  const bar = $("#rp-seek");
  bar.max = last;
  bar.value = rp.at;
  $("#rp-pos").textContent = `${f.t ? `Turn ${f.t} · ${f.a === "me" ? "yours" : "theirs"} · ${phaseName(f.ph)}` : "Opening hands"} · ${rp.at + 1}/${last + 1}`;
  const live = $("#rp-live");
  live.hidden = !rp.live;
  live.classList.toggle("on", rp.follow);
  const table = $("#rp-table");
  table.querySelectorAll("details").forEach((d) => rp.open[d.open ? "add" : "delete"](d.dataset.pile));
  table.innerHTML = drawTable(f);
  const log = $("#rp-log");
  log.querySelectorAll(".now").forEach((el) => el.classList.remove("now"));
  let row = null;
  for (let k = rp.at; k >= 0 && !row; k--) row = log.querySelector(`[data-at="${k}"]`);
  if (row) {
    row.classList.add("now");
    log.scrollTop = row.offsetTop - log.offsetTop - log.clientHeight / 2;
  } else {
    log.scrollTop = 0;
  }
}

function seekTurn(dir) {
  if (!rp || !rp.frames.length) return;
  stopPlay();
  const { frames, at } = rp;
  const first = (i) => { while (i > 0 && frames[i - 1].t === frames[i].t) i--; return i; };
  if (dir > 0) {
    let i = at;
    while (i < frames.length - 1 && frames[i].t === frames[at].t) i++;
    seek(i);
  } else {
    const start = first(at);
    seek(start < at || start === 0 ? start : first(start - 1));
  }
}

function stopPlay() {
  if (!rp || !rp.timer) return;
  clearInterval(rp.timer);
  rp.timer = null;
  $("#rp-play").textContent = "▶ Play";
}

function togglePlay() {
  if (rp.timer) return stopPlay();
  if (rp.at >= rp.frames.length - 1 && !rp.live) seek(0);
  $("#rp-play").textContent = "⏸ Pause";
  rp.timer = setInterval(() => {
    if (rp.at >= rp.frames.length - 1) stopPlay();
    else seek(rp.at + 1);
  }, STEP_MS);
}

window.addEventListener("keydown", (ev) => {
  if (!rp || state.view !== "replay" || ev.ctrlKey || ev.metaKey || ev.altKey) return;
  const act = {
    ArrowLeft: () => { stopPlay(); seek(rp.at - 1); }, ArrowRight: () => { stopPlay(); seek(rp.at + 1); },
    ArrowUp: () => seekTurn(-1), ArrowDown: () => seekTurn(1), " ": togglePlay,
  }[ev.key];
  if (act) { ev.preventDefault(); act(); }
});

// ---------- drawing ----------

const phaseName = (ph) => ({ Main1: "main 1", Main2: "main 2", BeginCombat: "combat", DeclareAttack: "attacks", DeclareBlock: "blocks", CombatDamage: "damage", FirstStrikeDamage: "first strike", EndCombat: "end of combat" }[ph] || (ph || "").toLowerCase());
const cardOf = (grp) => rp.cards[grp] || { id: "", name: "Face-down card", colors: "", mana: [], types: [], land: false };

function tile(c, extra = "") {
  const card = cardOf(c.g);
  const marks = [
    ...(c.c || []).map(([kind, n]) => `${n}× ${rp.counters[kind] || "counter"}`),
    c.d ? `${c.d} damage` : "",
  ].filter(Boolean);
  const strength = c.p && card.types.includes("Creature") || c.p && !card.land ? c.p : c.l != null ? `◆${c.l}` : "";
  return `<div class="tile-card${c.x ? " tapped" : ""}${c.a ? " attacking" : ""}${c.b ? " blocking" : ""}" data-color="${esc(card.colors.length > 1 ? "M" : card.colors || "C")}" data-card="${esc(card.id)}">
    <div class="tn">${esc(card.name)}</div>
    <div class="tb">${c.ab ? `<span class="tag">ability</span>` : mana(card.mana)}<b class="num">${strength}</b></div>
    ${c.a || c.b || c.x || c.tok ? `<div class="tm">${[c.a ? "attacking" : "", c.b ? "blocking" : "", c.x && !c.a ? "tapped" : "", c.tok ? "token" : ""].filter(Boolean).join(" · ")}</div>` : ""}
    ${marks.length ? `<div class="tm">${esc(marks.join(" · "))}</div>` : ""}${extra}</div>`;
}

function permanents(cards) {
  const hosted = new Map();
  for (const c of cards) if (c.h) hosted.set(c.h, [...(hosted.get(c.h) || []), c]);
  const here = new Set(cards.map((c) => c.i));
  const free = cards.filter((c) => !(c.h && here.has(c.h)));
  const isLand = (c) => cardOf(c.g).land && !c.p;
  const others = free.filter((c) => !isLand(c)).map((c) =>
    tile(c, (hosted.get(c.i) || []).map((a) => `<div class="tm">⤷ ${cardName(cardOf(a.g))}</div>`).join(""))).join("");
  // Lands of the same name fold into one tile with a count.
  const lands = new Map();
  for (const c of free.filter(isLand)) {
    const name = cardOf(c.g).name;
    const l = lands.get(name) || { card: cardOf(c.g), n: 0, tapped: 0 };
    l.n++; if (c.x) l.tapped++;
    lands.set(name, l);
  }
  const landRow = [...lands.values()].map((l) => chip(l.card, ` <b class="num">×${l.n}</b>${l.tapped ? ` <span class="faint">${l.tapped} tapped</span>` : ""}`)).join("");
  return { others, landRow };
}

function pile(side, label, cards) {
  if (!cards.length) return "";
  return `<details data-pile="${side + label}"${rp.open.has(side + label) ? " open" : ""}><summary>${label} <b class="num">${cards.length}</b></summary><div class="chiprow">${cards.map((c) => chip(cardOf(c.g))).join("")}</div></details>`;
}

function drawTable(f) {
  const bar = (side, name) => {
    const s = f[side];
    return `<div class="rp-bar${f.a === side && f.t ? " active" : ""}"><span class="rp-life num">${s.life ?? "—"}</span><b>${esc(name)}</b>
      <span class="muted">Hand <b class="num">${s.n}</b></span><span class="muted">Library <b class="num">${s.lib ?? "?"}</b></span>
      ${pile(side, "Graveyard", s.gy)}${pile(side, "Exile", s.ex)}${pile(side, "Command", s.cmd)}</div>`;
  };
  const me = permanents(f.me.bf), opp = permanents(f.opp.bf);
  const known = f.opp.hand.length ? `<div class="chiprow"><span class="faint">Known in hand</span>${f.opp.hand.map((c) => chip(cardOf(c.g))).join("")}</div>` : "";
  return `<div class="panel rp-side">${bar("opp", rp.opponent)}${known}
      <div class="chiprow">${opp.landRow}</div><div class="tilerow">${opp.others}</div></div>
    <div class="rp-stack">${f.stack.length ? `<span class="faint">Stack</span>${f.stack.map((c) => tile(c, `<div class="tm">${c.w === "me" ? "yours" : "theirs"}</div>`)).join("")}` : ""}</div>
    <div class="panel rp-side"><div class="tilerow">${me.others}</div><div class="chiprow">${me.landRow}</div>
      ${bar("me", "You")}<div class="chiprow">${f.me.hand.map((c) => chip(cardOf(c.g))).join("") || `<span class="faint">No cards in hand</span>`}</div></div>`;
}

const ZONES = { Hand: "hand", Battlefield: "the battlefield", Graveyard: "the graveyard", Exile: "exile", Library: "the library", Stack: "the stack", Command: "the command zone" };

function eventText(e) {
  const me = e.w === "me";
  const who = me ? "You" : esc(rp.opponent);
  const does = (verb, verbs) => `${who} ${me ? verb : verbs}`;
  const name = (grp) => `<b>${cardName(cardOf(grp))}</b>`;
  const card = e.g ? name(e.g) + (e.n > 1 && e.k !== "damage" ? ` ×${e.n}` : "") : e.n > 1 ? `${e.n} cards` : "a card";
  const target = (t) => (t.w ? (t.w === "me" ? "you" : esc(rp.opponent)) : t.g ? name(t.g) : "a card");
  const zone = ZONES[e.z] || e.z;
  switch (e.k) {
    case "keep": return `You keep ${e.n} cards`;
    case "mulligan": return `You mulligan`;
    case "Draw": return `${does("draw", "draws")} ${card}`;
    case "PlayLand": return `${does("play", "plays")} ${card}`;
    case "CastSpell": return `${does("cast", "casts")} ${card}`;
    case "Discard": return `${does("discard", "discards")} ${card}`;
    case "Sacrifice": return `${does("sacrifice", "sacrifices")} ${card}`;
    case "Mill": return `${does("mill", "mills")} ${card}`;
    case "Surveil": return `${does("surveil", "surveils")} ${card} into the graveyard`;
    case "Conjure": return `${does("conjure", "conjures")} ${card}`;
    case "Exile": return `${card} is exiled`;
    case "Destroy": return `${card} is destroyed`;
    case "Countered": return `${card} is countered`;
    case "Return": return `${does("return", "returns")} ${card} to ${zone}`;
    case "Put": return `${does("put", "puts")} ${card} ${e.z === "Battlefield" ? "onto" : "into"} ${zone}`;
    case "SBA_LegendRule": return `${card} goes to ${zone} (legend rule)`;
    case "token": return `${does("create", "creates")} ${card}`;
    case "ability": return `${card}: ability`;
    case "target": return `${card} targets ${target(e.to)}`;
    case "life": return e.n < 0 ? `${does("lose", "loses")} ${-e.n} life` : `${does("gain", "gains")} ${e.n} life`;
    case "damage": return `${card} deals ${e.n} to ${target(e.to)}`;
    case "attack": return `${does("attack", "attacks")} with ${e.gs.map(name).join(", ")}`;
    case "block": return `${card} blocks ${target(e.to)}`;
    case "control": return `${does("gain", "gains")} control of ${card}`;
    case "gap": return `<span class="faint">Arena left a large update out of its log here</span>`;
    case "end": return `<b>${e.won === true ? "You win" : e.won === false ? "You lose" : "Game over"}</b> ${esc((e.reason || "").replace("ResultReason_", "").replace("Game", ""))}`;
    default: return e.k.startsWith("SBA_") ? `${card} goes to ${zone}` : `${card} goes to ${zone} (${esc(e.k)})`;
  }
}

// Add the log rows of frames from `from` on, dropping rows an Undo took back.
function drawLog(from) {
  const log = $("#rp-log");
  log.querySelectorAll("[data-at]").forEach((el) => { if (+el.dataset.at >= from) el.remove(); });
  let html = "";
  for (let i = from; i < rp.frames.length; i++) {
    const f = rp.frames[i];
    if (f.t && (i === 0 || rp.frames[i - 1].t !== f.t)) html += `<div class="turn" data-at="${i}">Turn ${f.t} · ${f.a === "me" ? "you" : esc(rp.opponent)}</div>`;
    if (f.log.length) html += `<div class="ev ${f.a}" data-at="${i}">${f.log.map(eventText).map((t) => `<div>${t}</div>`).join("")}</div>`;
  }
  log.insertAdjacentHTML("beforeend", html);
}
