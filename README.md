# gnulligan

A Linux-native companion for MTG Arena on Wayland: live draft help built on
[17Lands](https://www.17lands.com/card_data) data, and a deck tracker with
personal stats for constructed. The name is GNU plus mulligan.

Draft ratings will come from [17Lands](https://www.17lands.com/card_data).
gnulligan is not affiliated with or endorsed by 17Lands.

## Status

Early: research only, no code yet. [docs/research.md](docs/research.md) has what
was learned so far: 17Lands' data rules, how Arena's log and card database
look under Proton, and the design that follows from them.

## Planned

| Area | What it does |
| --- | --- |
| Draft | Ratings for each card in the current pack (GIH WR, ALSA, ATA and the rest), your picks so far, which colors look open. New sets only after 17Lands' embargo period |
| Constructed | Deck tracker: cards left in your library, draw odds, the opponent's cards seen |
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
