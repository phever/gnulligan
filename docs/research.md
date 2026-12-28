# gnulligan: background research

Goal: a Linux-only, Wayland-native companion for MTG Arena that uses 17Lands data to help with
drafting, and also helps with constructed play. This file collects what was learned before
writing any code (researched 2026-12-20/21). Claims are marked **unverified** where no primary
source was read.

## 1. Data rules that shape the design

### 17Lands usage guidelines

17lands.com pages are rendered by JavaScript, so the text below was read from the site's own
bundle (`/static/js/Routes.<hash>.js`) on 2026-12-21. Paraphrased:

- **Scope.** The guidelines cover "curated data": anything aggregated across their userbase
  (Card Data, Deck Color Data pages). They do *not* cover the Public Datasets (separately
  licensed, below) or data about a single user.
- **Attribution.** A site or tool built on their data must say clearly, at the introduction /
  top level, that the data comes from 17Lands, with a link to the source page. Not hidden in a
  footnote or mouse-over. The citation must not imply 17Lands endorses the product. Spelling is
  "17Lands" (capital L).
- **Embargo.** A third-party tool showing an alternative view of data that is directly available
  on their site must not show it for a new expansion until the 12th day after its MTG Arena
  release (typically the second Monday). For short-term specialty sets (cube, Double Feature,
  etc.) the period is 7 days.
- **Scraping.** "Unless you've gotten explicit permission otherwise, we discourage automated
  scraping of our API." It is rate limited, they may act against abuse, and they give no
  guarantee the API stays consistent. They point people to the public data dumps instead.
- **Final points.** They reserve the right to ask anyone to stop using their data. Questions go
  to their Discord.

### 17Lands public datasets

- License: "Unless otherwise noted, these data sets are licensed under a Creative Commons
  Attribution 4.0 International License" (same bundle).
- Stated schedule: draft data about 2 weeks into a set, game data about 3 weeks, replay data
  about 6 weeks.
- File list and formats: **unverified** (the page did not render for the researcher). Believed
  to be per-set, per-format gzipped CSVs.

### Wizards of the Coast

- Fan Content Policy (https://company.wizards.com/en/legal/fancontentpolicy): content must be
  free (donations, ads and sponsorships allowed, no selling, no paywall), must carry an
  "unofficial / not approved or endorsed by Wizards" disclaimer, and Wizards logos and
  trademarks need permission. It does not address software or app names specifically. Hence
  no "MTG", "Magic", "Arena" or "MTGA" in the name.
- "Detailed Logs (Plugin Support)" in Arena's Options → Account is the switch log-reading tools
  rely on. Wizards' support article on it returned 403; no formal policy on third-party
  trackers or memory reading was found (**unverified**).

### Constructed data

No public constructed aggregates from 17Lands were found (**unverified** that none exist). The
17Lands client README does not mention constructed. Realistic sources for constructed help:

- the player's own games, parsed locally (deck tracker, personal win rates);
- Scryfall for card data (its API docs ask for request delays and a User-Agent/Accept header;
  terms not read);
- untapped.gg, MTGGoldfish, Aetherhub, mtgazone: no known public API; ToS **unverified**.

## 2. How the 17Lands client tracks Arena data

Read from the installed `seventeenlands` package v0.1.44 (`api_client.py`, `mtga_follower.py`;
upstream https://github.com/rconroy293/mtga-log-client, GPL-3.0).

- Tails `Player.log` (Detailed Logs must be on); no memory reading.
- Parses on the client and POSTs structured events to `https://api.17lands.com/api/client/…`:
  `add_pack`, `add_pick`, `add_human_draft_pack`, `add_human_draft_pick`, `add_deck`,
  `add_game`, `add_event`, `record_event_join`, `mark_event_ended`, `update_event_course`,
  `add_rank`, `update_card_collection`, `update_inventory`, `update_player_progress`,
  `update_ongoing_events`, `add_mtga_account`, plus `client_version_validation`.
- The per-game record is built locally and is replay-like: cards seen per owner (including the
  opponent's), opening hand and mulligans, cards drawn, who started, turn count, a list of game
  history events, maindeck and sideboard, and the result.
- Auth is a per-user client token from the 17Lands account page, stored in
  `~/.mtga_follower.ini`.

Because parsing happens on the client, the server only ever sees what the client chose to
extract; games can't be re-parsed later if the parser improves.

## 3. Stats to track

### Limited (17Lands card ratings)

Field names as they appear in the card-ratings data the existing draft tools consume:

| Stat | Field | Meaning |
|---|---|---|
| GIH WR | `gihwr` | Win rate of games where the card was in the opening hand or drawn |
| OH WR | `ohwr` | Win rate when in the opening hand |
| GD WR | `gdwr` | Win rate when drawn later (not in the opening hand) |
| GNS WR | `gnswr` | Win rate of games where the card was in the deck but never seen |
| IWD | `iwd` | Improvement when drawn: GIH WR minus GNS WR |
| GP WR | `gpwr` | Win rate of decks with the card in the main deck |
| ALSA | `alsa` | Average pick at which the card was last seen in a pack |
| ATA | `ata` | Average pick at which the card was taken |

Each is available per deck color pair (`deck_colors`), with sample sizes (`samples`,
`game_count`, `seen_count`, `pick_count`) and `play_rate`.

### Constructed and personal stats

Computed locally from the player's own games, per card in a deck:

- **Opening-hand win rate**: games where the card was in the kept opening hand.
- **Kept %**: how often a hand containing the card was kept rather than mulliganed.
- **Win rate when drawn**: games where the card was drawn at any point, including the opening
  hand.
- **Win rate when played**: games where the card was actually cast or played.
- **Average turn played** and **average turns held** before being played.

Per deck: win rate on the play and on the draw, by number of mulligans, and by opponent colors.
In limited, the same personal stats can sit next to the 17Lands numbers.

## 4. Arena on Linux: observed facts

Observed on this machine (Steam build of Arena under Proton) on 2026-12-20. Not tested on
other setups.

- **Log location.** `<steam library>/steamapps/compatdata/2141910/pfx/drive_c/users/steamuser/AppData/LocalLow/Wizards Of The Coast/MTGA/Player.log`.
  The library may not be `~/.local/share/Steam`. Read `libraryfolders.vdf` to find all of
  them. The 17Lands client only checks the home Steam roots and needs `-l` otherwise.
- **Rotation.** Each Arena start moves `Player.log` to `Player-prev.log` and starts a new file.
- **Detailed logs.** The log states its own setting: `DETAILED LOGS: ENABLED` / `DISABLED`.
- **Install path.** The log reports it as a Windows path, e.g.
  `Mono path[0] = 'S:/steamapps/common/MTGA/MTGA_Data/Managed'`. The drive letter is Proton's
  mapping of the Steam library, so it can't be used as a Linux path. This bug made the
  unrealities draft tool silently drop cards until the data folder was set by hand.
- **Draft markers** (Premier/human drafts; the event name was `CubeDraft_Powered_20261215`):
  - `[UnityCrossThreadLogger]==> EventJoin {"id":…,"request":"{\"EventName\":…}"}`, then
    `<== EventJoin(<id>)` and a `Course` JSON line.
  - `[UnityCrossThreadLogger]Draft.Notify {"draftId":…,"SelfPick":n,"SelfPack":n,"PackCards":"id,id,…"}`
  - `[UnityCrossThreadLogger]==> EventPlayerDraftMakePick {"request":"{\"DraftId\":…,\"GrpIds\":[id],\"Pack\":n,\"Pick\":n}"}`
  - `==> DraftCompleteDraft`
  - Older tools search for `Event_Join` / `Event_PlayerDraftMakePick` with underscores. The
    current client writes them without.
  - In one draft every `Draft.Notify` from pack 2 on was logged twice, so de-duplicate.
- **Timestamps.** `[UnityCrossThreadLogger]12/20/2026 5:09:41 PM` header lines are UTC; some
  other lines (e.g. the Discord SDK's) are local time.
- **Card IDs.** Logs use Arena `GrpId`s. The card database is SQLite at
  `MTGA_Data/Downloads/Raw/Raw_CardDatabase_<hash>.mtga`, with tables `Cards` (GrpId, TitleId,
  ExpansionCode, DigitalReleaseSet, …), `Localizations_enUS` (LocId, Loc), `AltPrintings` and
  `AltToBasePrintings` (BaseGrpId, AltGrpId).
- **Alternate printings.** One card can have several GrpIds, and the cube used printings that
  17Lands keys under a different ID. Examples: Ancestral Recall dealt as 108381 (LEA,
  DigitalReleaseSet `CUBE-64.50`) but 59671 in 17Lands; Tolarian Academy 11931 → 60307; Lion's
  Eye Diamond 7103 → 60211; Dismember 101033 → 68802; Mind Twist 106573 → 101029. Matching by
  card name (via the local card database) fixed all five. 5 of 403 IDs seen across two drafts
  were affected.

## 5. Existing tools

| Tool | Linux | Notes |
|---|---|---|
| 17Lands client (`seventeenlands`) | Python, works | Uploader only, no live advice |
| bstaple1/MTGA_Draft_17Lands | Python + Tk | Archived 2025-08-23 |
| unrealities/MTGA_Draft_17Lands | Prebuilt Linux binary | Active (v4.36, Dec 2026); Tk/XWayland; mishandles Proton install paths (section 4); publishes daily aggregated JSON on GitHub Pages "to minimize API load" |
| Untapped.gg Companion | No native build | Overlay reported unreliable under Proton |
| mtgatool / MTG Arena Tool | Listed for Linux | Overlay reported broken on Wayland (**unverified**) |

The gap: no maintained, Linux-native, Wayland-native Arena companion with live draft advice and
a constructed deck tracker was found.

## 6. Design implications

1. **Get 17Lands' permission before fetching their ratings at runtime.** Otherwise build ratings
   from the CC BY 4.0 dumps, accepting that data lags the set by 2–3 weeks.
2. **Add an embargo gate.** Hide 17Lands-derived data until day 12 after a set's Arena release
   (day 7 for cubes and other specialty sets).
3. **Keep attribution and disclaimers in the main UI.** A visible "data from 17Lands" link and a
   "not approved or endorsed by Wizards of the Coast" disclaimer. The tool must be free.
4. **Keep the parser and the app separate:** a standalone Player.log parser library with an
   open, documented event or replay format, and the UI on top.
5. **Work out live state locally.** Draft state, deck tracking and draw odds come from the local
   log. The network is only used for aggregate stats, which are cached.
6. **Use the local card database for IDs.** Resolve GrpIds through the local SQLite database,
   and map alternate printings by name or `AltToBasePrintings` before looking up ratings.
7. **Derive paths from Steam's library list**, not from the install path in the log.
8. **Constructed:** start with a local deck tracker and the personal stats in section 3, plus
   Scryfall for card data. A shared constructed meta would need an upload backend of its own, a
   much larger project. If that ever happens, keep raw log segments so games can be re-parsed
   as the parser improves.
9. **Wayland overlay.** Probably a layer-shell surface (wlr-layer-shell, supported by wlroots
   compositors, Hyprland and KWin, but not GNOME/Mutter); this is an inference, not tested yet.
   XWayland Tk windows needed a Hyprland float + pin rule to stay on top.

## 7. Open questions

- Will 17Lands allow a client that fetches card and color ratings, and under what limits?
- Language and toolkit (Rust + GTK4/layer-shell, Python + GTK4, …), not decided.
- Overlay approach on compositors without layer-shell (GNOME).
- Where constructed meta data could come from legally, if wanted beyond personal stats. For Standard
  archetypes (2026-12-26): MTGOFormatData's rules (MIT) and the Magic Online event decklists in
  MTGODecklistCache, which states no license; gnulligan only keeps the number of decks per archetype.
