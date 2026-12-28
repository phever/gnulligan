"use strict";

// Steps through a draft (#/drafts/<id>/<step>): each pack as we saw it, and what wheeled.

const draftHref = (id, step) => `#/drafts/${encodeURIComponent(id)}${step ? `/${step}` : ""}`;
let draftShown = null; // {id, at, last} of the draft on screen, for the keyboard

const FATES = [
  ["taken", () => "You took"],
  ["wheeled", (p) => `Wheeled: still there at pick ${p.back_at}`],
  ["gone", (p) => `Taken by others before pick ${p.back_at}`],
  [null, () => "Passed; this pack didn't come back"],
];

// `underway`: the pack may still come back, so nothing is said about whether it did.
function draftPack(p, underway = false) {
  if (!p.cards.length) return `<div class="faint">This pack isn't in Arena's log. You took ${p.picked.map(cardName).join(", ")}.</div>`;
  const hasChance = p.cards.some((c) => c.chance != null);
  const row = (c) => `<tr${c.fate === "gone" ? ` class="dim"` : ""}><td style="width:90px">${mana(c.card.mana)}</td>
    <td>${cardName(c.card)}${c.took_later ? ` <span class="tag">you took it at pick ${p.back_at}</span>` : ""}${affinityTags(c.card)}</td>
    <td class="muted">${esc(c.card.types.join(" "))}</td>
    ${hasChance ? `<td class="r num">${pct(c.chance, 0)}</td>` : ""}</tr>`;
  const groups = FATES.map(([fate, label]) => [!fate && underway ? "Passed" : label(p), p.cards.filter((c) => c.fate === fate)]).filter(([, cards]) => cards.length);
  return `<table><thead><tr><th></th><th>Card</th><th></th>${hasChance ? `<th class="r" title="How often the card comes back when passed at this pick">Usually wheels</th>` : ""}</tr></thead>
    <tbody>${groups.map(([label, cards]) => `<tr><td colspan="${hasChance ? 4 : 3}" class="fate">${label} · ${cards.length}</td></tr>${cards.map(row).join("")}`).join("")}</tbody></table>`;
}

async function renderDraftReplay(root, id, step) {
  const d = await getJSON("/api/draft?id=" + encodeURIComponent(id));
  if (state.view !== "drafts" || state.param !== id || state.param2 !== step) return; // moved on meanwhile
  const last = d.picks.length;
  const at = Math.max(1, Math.min(last, parseInt(step, 10) || 1));
  const p = d.picks[at - 1];
  draftShown = { id, at, last };
  const odd = p.cards.length && !p.cards.some((c) => c.fate === "taken");
  const go = (to, label, title) => (to >= 1 && to <= last ? `<a class="pill link" href="${draftHref(id, to)}" title="${title}">${label}</a>` : `<span class="pill faint">${label}</span>`);
  // How often we took one of the top picks, where there was a choice and our card has data.
  const judged = d.picks.filter((x) => x.cards.length > 3 && x.cards.some((c) => c.fate === "taken" && c.rated));
  const agreed = (n) => judged.filter((x) => x.top.slice(0, n).some((t) => x.picked.some((c) => c.id === t.id))).length;
  root.innerHTML = `
  <div class="live-head"><div><div class="title">Pack ${p.pack} Pick ${p.pick}</div><div class="meta">${esc(d.event || "Draft")} · ${when(d.time)}${d.info ? ` · you took the top pick ${agreed(1)} times and one of the top 3 ${agreed(3)} times in ${judged.length} rated picks` : ""}</div></div>
    <div class="chips">${go(at - 1, "◀ Back", "Previous pick (←)")}${go(at + 1, "Next ▶", "Next pick (→)")}<a class="pill link" href="${deckHref(id)}">Deck builder</a><a class="pill link" href="#/drafts">All drafts</a></div></div>
  ${d.info ? credit(d.info) : noRatings(d.fetching)}
  <div class="grid cols-draft">
    <section class="stack">
      ${odd ? `<div class="notice">Arena logged ${p.picked.map(cardName).join(", ")} as this pick, but it wasn't in the pack, so the real pick isn't known.</div>` : ""}
      ${p.first_seen ? `<div class="panel"><h2>Since you saw this pack at pick ${p.first_seen}</h2><div class="note">The other drafters took these ${p.gone_since.length} cards:</div>
        <div class="chips">${p.gone_since.map((c) => chip(c)).join("")}</div></div>` : ""}
      ${d.info && p.cards.length ? topPicks(p.top, p.cards.map((c) => c.card), new Set(p.cards.filter((c) => c.rated).map((c) => c.card.id)), d.info, p.picked.map((c) => c.id)) : ""}
      <div class="panel"><h2>The pack · ${p.cards.length} cards</h2>${draftPack(p)}</div>
    </section>
    <section class="panel"><h2>Picks</h2><div class="scroll"><table><tbody>${d.picks.map((x, i) => {
      const wheeled = x.cards.filter((c) => c.fate === "wheeled").length;
      return `<tr class="click${i + 1 === at ? " on" : ""}" data-step="${i + 1}"><td class="muted num">P${x.pack}p${x.pick}</td><td>${x.picked.map((c) => chip(c)).join("")}</td><td class="r muted">${x.back_at ? `${wheeled} wheeled` : ""}</td></tr>`;
    }).join("")}</tbody></table></div></section>
  </div>`;
  root.querySelectorAll("tr[data-step]").forEach((tr) => tr.addEventListener("click", () => { location.hash = draftHref(id, tr.dataset.step); }));
  const on = root.querySelector("tr.on"), box = on?.closest(".scroll");
  if (box) box.scrollTop = on.offsetTop - box.clientHeight / 2;
}

window.addEventListener("keydown", (ev) => {
  if (state.view !== "drafts" || !state.param || state.param2 === "deck" || !draftShown || draftShown.id !== state.param || ev.ctrlKey || ev.metaKey || ev.altKey) return;
  const to = draftShown.at + ({ ArrowLeft: -1, ArrowRight: 1 }[ev.key] || 0);
  if (to === draftShown.at || to < 1 || to > draftShown.last) return;
  ev.preventDefault();
  location.hash = draftHref(draftShown.id, to);
});
