"use strict";

// The Settings page: which Arena install to follow when there are several.

async function renderSettings(root) {
  const s = await getJSON("/api/settings");
  if (state.view !== "settings") return;
  const row = (path, title, sub, usable = true) => `<label class="install${usable ? "" : " off"}">
    <input type="radio" name="install" value="${esc(path)}"${path === (s.saved || "") ? " checked" : ""}${usable && !s.log_dir_given ? "" : " disabled"}>
    <span><b>${esc(title)}</b><br><span class="muted">${sub}</span></span></label>`;
  const about = (i) => !i.installed ? "Only leftovers: Arena isn't installed here any more. Its old logs are still read."
    : !i.usable ? "Start Arena from here once, so that it writes a log."
    : i.last_played ? `Last played ${when(i.last_played)}` : "Not played yet";
  root.innerHTML = `<section class="panel" style="max-width:760px"><h2>Arena installation</h2>
    ${s.saved && s.saved !== s.install ? `<div class="notice" style="margin-bottom:12px">Arena can't be used from ${esc(s.saved)}, which you chose, so the choice is automatic for now.</div>` : ""}
    ${s.log_dir_given ? `<div class="notice" style="margin-bottom:12px">gnulligan was started with --log-dir, so there is nothing to choose here.</div>` : ""}
    <p class="muted" style="margin-top:0">gnulligan follows the log and reads the card data of one installation. Your saved games and drafts stay, whichever you choose.</p>
    ${row("", "Automatic", "The first log found in your Steam libraries, with the newest card data")}
    ${s.installs.map((i) => row(i.path, i.path, about(i), i.usable)).join("")}
    <p class="faint" id="install-status" style="overflow-wrap:anywhere">Following ${esc(s.log_dir)}</p></section>`;
  root.querySelectorAll("[name=install]").forEach((input) => { input.onchange = () => chooseInstall(input.value, s.started); });
}

async function chooseInstall(path, started) {
  const say = (text) => { const el = $("#install-status"); if (el) el.textContent = text; };
  document.querySelectorAll("[name=install]").forEach((input) => { input.disabled = true; });
  say("Restarting gnulligan…");
  try {
    const res = await fetch("/api/install" + (path ? "?path=" + encodeURIComponent(path) : ""), { method: "POST", headers: { "X-Gnulligan": "1" } });
    if (!res.ok) {
      const { error } = await res.json();
      if (state.view === "settings") await render();
      say(error);
      return;
    }
  } catch (err) {
    say("Couldn't reach gnulligan. Is it still running?");
    return;
  }
  for (let i = 0; i < 60; i++) {
    await new Promise((done) => setTimeout(done, 500));
    const now = await getJSON("/api/settings").catch(() => null);
    if (now && now.started !== started) { location.reload(); return; }
  }
  say("gnulligan didn't come back. Look at its output, and start it again.");
}
