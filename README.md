# gnulligan

A Linux-native companion for MTG Arena on Wayland: live draft help built on
[17Lands](https://www.17lands.com/card_data) data, and a deck tracker with
personal stats for constructed. The name is GNU plus mulligan.

Draft ratings will come from [17Lands](https://www.17lands.com/card_data).
gnulligan is not affiliated with or endorsed by 17Lands.

## Status

Early. The tracker and personal stats work: gnulligan follows Arena's log,
tracks games and drafts, and serves a dashboard meant for a second monitor
(no in-game overlay). Draft ratings cover every set 17Lands publishes data for.
[docs/research.md](docs/research.md) has the background: 17Lands' data rules,
how Arena's log and card database look under Proton, and the design that
follows from them.

## Usage

```sh
python3 -m gnulligan          # then open http://127.0.0.1:8765 on the other monitor
python3 -m gnulligan --open   # same, and open the browser
```

Python 3 (developed on 3.14), standard library only. On first start it fills in
past games and drafts from Arena's saved session logs
(`MTGA_Data/Logs/Logs/UTC_Log - <date>.log` in each Steam library's install) and
from `Player-prev.log` and `Player.log`, then follows the live log. Games and picks are kept in `~/.local/share/gnulligan/gnulligan.db`
(`--db` to change); `--log-dir` points at the log folder if it is not found in
your Steam libraries. If Arena is installed in more than one library, choose which to follow
under the cog in the top right corner; gnulligan restarts itself to switch.

The first time you draft a set, or open an old draft of it, gnulligan downloads that set's
[17Lands public data](https://www.17lands.com/public_datasets) (CC BY 4.0, 30 to 400 MB)
in the background and keeps a summary of a few MB. `python3 -m gnulligan.ratings TRK` does it
ahead of time. New sets get data about two weeks after release.

When a cube has changed since that data came out, press Refresh card data from
17Lands on a draft's page to rate the newer cards. A line beside the button says how old the
numbers are, and turns yellow when a refresh would get newer ones. Each press makes one request to 17Lands, and
none is made otherwise. The time period menu shows their numbers for a period, such as the last
week, once you have refreshed it. Or export the CSV on their card data page yourself and use Import CSV. Run the tests with `python3 -m unittest`.

What it keeps, all without any setup:

- **Decks and versions.** A deck is saved when you save it in Arena's deck builder or queue
  with it. Each different 75 you play is a version (v1, v2, …) with its own record and a list
  of what changed; going back to an old list goes back to that version. Other printings of
  a card don't make a new version, and neither does sideboarding.
- **Deck builder.** From the twelfth pick on, the Live page shows a 40-card deck built from your
  picks so far: what makes it, what stays out and how many of each basic land, in several color
  combinations. Click a card to force it in or out and the rest is rebuilt around it. It stays up
  after the last pick until you submit your deck, and every past draft has its own page that
  compares the suggestion with what you played. Combos you have every piece of are kept together
  and named. They come from [Commander Spellbook](https://commanderspellbook.com), whose list
  gnulligan downloads once a month (36 MB, kept as 1 MB), and a short list of its own.
- **Earlier packs.** While drafting, the arrows beside the current pack step back through the packs
  you passed: what you took, what wheeled and what the others took. The button next to them
  returns to the current pack, and lights up when a new one arrives.
- **What finds what.** Cards that search your library for a kind of card, such as Urza's Saga, Tinker or Stoneforge
  Mystic, say so in a draft's packs and name your picks they find: for the Saga, artifacts that cost 0 or 1.
  For Survival of the Fittest and Fauna Shaman, which discard a creature, only creatures that work from the graveyard count.
  A card in the pack says which of your picks find it. This comes from the cards' text and doesn't change the ratings.
- **The current draft.** Between games of a draft, the Live page shows your whole deck and
  sideboard by card type and mana value, with 17Lands' numbers and your own record for each
  card, the mana curve and every game played with the deck.
- **Meta archetypes.** Standard decks are grouped by archetype, such as Azorius Control, with the
  group's record and how popular the archetype is. The rules that name a deck are
  [MTGOFormatData](https://github.com/Badaro/MTGOFormatData)'s; popularity is the archetype's share of the last
  four weeks' published Magic Online Standard events, leagues aside. If you have Standard decks, gnulligan
  downloads both from GitHub when its copy is over a week old.
- **Preboard and postboard stats.** Game 1 is preboard, later games are postboard. Every card
  of the 75 has both, plus how often it was sided in and out.
- **Replays.** Every game can be stepped through on the Replay page, including the one being
  played: it follows the game live, and you can go back and return to the live position.
  Keys: ←/→ step, ↑/↓ turn, space plays. A replay shows only what Arena showed you.
- **Lost connections.** When Arena loses its connection to a match, the Live page says so and
  when it last heard from it. If the match ends without you, it is kept with its replay and
  "Disconnected" as its end. Arena logs no result for it, so gnulligan reads that off your wins and
  losses in the event before and after; if they don't settle it, the result shows as "?".
- **Card pictures.** Hover over a card's name to see it. Your browser loads the picture from
  [Scryfall](https://scryfall.com) at that moment.

## Planned

| Area | What it does |
| --- | --- |
| Draft | Ratings for each card in the current pack (GIH WR, ALSA, ATA and the rest), your picks so far, which colors look open. New sets only after 17Lands' embargo period |
| Stats | From your own games: opening-hand win rate, kept %, win rate when drawn and when played, average turn played, on the play vs on the draw |
| Platform | Linux and Wayland only. Reads Arena's `Player.log`; finds it in any Steam library |

## Requirements

- Linux with a Wayland compositor
- MTG Arena, for example the Steam build under Proton
- In Arena: Options → Account → **Detailed Logs (Plugin Support)** turned on

## License

GNU General Public License v3.0. See [LICENSE](LICENSE).

gnulligan is unofficial Fan Content permitted under the Fan Content Policy. Not
approved/endorsed by Wizards. Portions of the materials used are property of
Wizards of the Coast. ©Wizards of the Coast LLC.
