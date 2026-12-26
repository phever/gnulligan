"""Deck suggestions from the cards drafted so far.

A card is worth its win rate above the average card's, pulled toward average while there are few
games, and more the more often its drafters play it. For each color combination the spells worth
most are chosen, less what their color costs make hard to cast; then the nonbasic lands that help,
then basics where they help casting most."""

from collections import Counter
from functools import lru_cache
from itertools import combinations
from math import comb, log

from .cards import WUBRG
from .ratings import BASICS, _norm, rate

# ---- tuned -------------------------------------------------------------------
# Measured against the decks of 1500 strong Powered Cube players built from their pools: nonbasic cards
# shared (85%), main colors matched (79%), land count off by 0.63. "Little effect": within 1%.

DECK = 40  # cards in a limited deck
MIN_PICKS = 12  # fewer cards than this say nothing about a deck
OPTIONS = 6  # color combinations listed

# A card's worth.
PRIOR_GAMES = 1000  # games' worth of pull toward an average card; little effect, more is safer early in a set
COLOR_GAMES = 2000  # pull of a card's record in these colors toward its overall one; little effect
PLAYED_WEIGHT = 0.15  # worth per unit of "share of its drafters who played it": colors 74% at 0, 79% here
PLAYED_USUAL = 0.65  # the share that counts as average
NO_DATA = -0.03  # worth of a card without numbers (the cube has none to measure it on)
PICK_SPREAD = 0.08  # without ratings: worth between the first and the last card of a pack (unmeasured)

COMBO = 0.04  # worth added to each piece of a combo we have all of: of those players play, 41% suggested at 0,
# 87% here; of those they split up, 18% and 64%; other measures don't move
COMBOS_SHOWN = 4

# The deck. Picking also by 17Lands' pair table (its top pairs are noise), or for creatures and curve, came
# no closer to players' decks.
EMPTY = -0.08  # worth of a spell slot nothing can fill
EXTRA_COLOR = 0.004  # score lost per main color past two: little effect, but fewer 3-color guesses early on

# Casting.
CAST_OK = 0.86  # chance of having a card's colors on time that costs it nothing
CAST_WEIGHT = 0.2  # worth lost per unit of chance below that: colors with splash 38% at 0, 44% here
SPLASH_CARDS = 3  # most cards a splash brings, so that it stays one; no effect on the measures

# Lands: BASE plus the spells' mean mana value, less some per mana rock. 17 for a usual set's mean of 3;
# the players average 16.0 and so does this (17 fixed is off by 1.03, 16 fixed by 0.66).
LAND_BASE, LAND_PER_ROCK = 14, 0.25
LANDS_MIN, LANDS_MAX = 14, 17
LAND_PLAYED = 0.3  # least share playing a land that is in for more than its colors; 0.5 loses 1% of lands
MIN_SPLASH = 3  # sources a color gets before the rest is shared out (players give one splashed card 3)
NOTE_SOURCES = 7  # a main color with fewer sources is worth a remark (players usually have 8.6 or more)
ENOUGH_SOURCES = 8  # where a splash's lands stop adding to one main color while the other has less
FIXERS = {4: 5, 5: 7}  # multi-color lands and rocks needed to try this many colors; never trying: top 3 -1%

HARD_TO_CAST = 0.5  # chance of a card's colors on time below which it is worth a remark
PARTNERS = {"Painter's Servant": "Grindstone"}  # next to nothing alone, though its drafters mostly have both

NAMES = {"W": "white", "U": "blue", "B": "black", "R": "red", "G": "green"}


def _colors(letters):
    return "".join(c for c in WUBRG if c in letters)


def _pips(card):
    """The colored mana a card needs: per way of casting it, a list of pips, each the colors that pay it.
    Phyrexian and "2 or a color" symbols can be paid without the color."""
    ways = []
    for cost in card.get("halves") or [card["mana"]]:
        pips = []
        for symbol in cost:
            parts = symbol.split("/")
            colors = "".join(c for c in parts if c in NAMES)
            if colors and "P" not in parts and not any(p.isdigit() for p in parts):
                pips.append(colors)
        ways.append(pips)
    if not card["mana"] and not card["land"]:
        ways = [list(card["colors"])]
    return ways


def _castable(ways, colors):
    return any(all(any(c in colors for c in pip) for pip in way) for way in ways)


@lru_cache(maxsize=None)
def _have(sources, need, seen):
    """Chance of at least `need` of `sources` cards among `seen` cards of the deck."""
    sources = min(sources, DECK)
    return 1 - sum(comb(sources, k) * comb(DECK - sources, seen - k) for k in range(need)) / comb(DECK, seen)


def _mean_rate(cards):
    rates = [c["gih"][1] / c["gih"][0] for c in cards if c["gih"][0] >= 200]
    return sum(rates) / len(rates) if rates else 0.5


class Builder:
    """One pool of picks. Cards are handled as indices into the pool, one per copy."""

    def __init__(self, pool, db, rated, locks_in=(), locks_out=(), combos=()):
        """pool: [(grp, cards already gone from the pack when we took it)]."""
        self.db, self.rated = db, rated
        self.grps = [grp for grp, _gone in pool]
        self.gone = [gone for _grp, gone in pool]
        self.cards = [db.get(grp) for grp in self.grps]
        wanted, unwanted = Counter(locks_in), Counter(locks_out)
        self.forced, self.out = set(), set()
        for i, grp in enumerate(self.grps):
            if wanted[grp] > 0:
                wanted[grp] -= 1
                self.forced.add(i)
            elif unwanted[grp] > 0:
                unwanted[grp] -= 1
                self.out.add(i)
        self.basic = {i for i, c in enumerate(self.cards) if c["name"] in BASICS}
        self.spells = [i for i, c in enumerate(self.cards) if not c["land"]]
        self.lands = [i for i, c in enumerate(self.cards) if c["land"] and i not in self.basic]
        self.pips = [_pips(c) for c in self.cards]
        self.creature = ["Creature" in c["types"] for c in self.cards]
        # Cheap creatures and mana creatures are only good early, which a splash's few sources can't give.
        self.early = [creature and bool(c["mv"] <= 1 or c.get("produces")) for creature, c in
                      zip(self.creature, self.cards)]
        self.names = {c["name"] for c in self.cards}
        have = {}
        for i, c in enumerate(self.cards):
            if i not in self.out:
                have.setdefault(_norm(c["name"]), i)
        # Combos we have every piece of: (pieces, the one it puts into play whatever its colors, combo).
        self.combos = [([have[n] for n in c["names"]], have.get(c["cheat"]), c) for c in combos
                       if all(n in have for n in c["names"])]
        self.at = [rated.find(grp) if rated else None for grp in self.grps]
        if rated:
            # What the average card's numbers are, in the public data and on a shown period's card page.
            self.public = _mean_rate(rated.at["cards"])
            self.page = _mean_rate((rated.chosen or {}).values())
            self.on_page = {rated.index[name] for name in rated.chosen or () if name in rated.index}
        self._worth = {}

    def worth(self, i, main):
        """Win rate points above an average card, in a deck of these main colors."""
        key = (i, main)
        if key not in self._worth:
            self._worth[key] = self._rate(i, main)
        return self._worth[key]

    def _rate(self, i, main):
        if not self.rated:
            return PICK_SPREAD * (0.5 - min(1, self.gone[i] / 14))
        at = self.at[i]
        partner = PARTNERS.get(self.cards[i]["name"])
        if at is None or partner and partner not in self.names:
            return NO_DATA
        card = self.rated.cards[at]
        new = at >= self.rated.first_new  # only on a card page
        on_page = at in self.on_page or bool(new and self.rated.chosen)
        # Card pages count all players; the public numbers only good ones, who win more.
        imported = self.rated.info["imported"] if new else None
        usual = self.page if on_page else self.public - (imported["gap"] if imported else 0)
        games, wins = card["gih"]
        worth = (wins + PRIOR_GAMES * usual) / (games + PRIOR_GAMES) - usual
        games, wins = card["by_colors"].get(main, (0, 0))
        if games:  # how much better it does in these colors than in its decks as a whole, from the same games
            every = sum(t[1] for t in card["by_colors"].values()) / sum(t[0] for t in card["by_colors"].values())
            worth += (wins - games * every) / (games + COLOR_GAMES)
        if card["played"] is not None:
            worth += PLAYED_WEIGHT * (card["played"] - PLAYED_USUAL)
        return worth

    # ---- casting -------------------------------------------------------

    def needs(self, i, main, colors):
        """Per way of casting card i with these colors, {color: pips of it}. A hybrid pip uses a main color."""
        out = []
        for way in self.pips[i]:
            if _castable([way], colors):
                out.append(Counter(next((c for c in pip if c in main), next(c for c in pip if c in colors))
                                   for pip in way))
        return out

    def chance(self, i, needs, sources):
        seen = 8 + max(2, self.cards[i]["mv"])  # about the cards seen on the turn after its mana value
        best = 0.0
        for need in needs:
            p = 1.0
            for color, count in need.items():
                p *= _have(sources[color], count, seen)
            best = max(best, p)
        return best if needs else 0.0

    def penalty(self, i, needs, sources):
        return CAST_WEIGHT * max(0.0, CAST_OK - self.chance(i, needs, sources))

    # ---- combos --------------------------------------------------------

    def cheated(self, colors, among=None):
        """Cards some combo puts into play for us, so that their own cost doesn't matter."""
        return {payoff for pieces, payoff, _combo in self.combos if payoff is not None and all(
            i == payoff or _castable(self.pips[i], colors) and (among is None or i in among) for i in pieces)}

    def complete(self, deck):
        return [c for c in self.combos if deck.issuperset(c[0])]

    # ---- lands ---------------------------------------------------------

    def land_count(self, chosen, cheated=()):
        cards = [self.cards[i] for i in chosen if i not in cheated]
        mean_mv = sum(c["mv"] for c in cards) / len(cards) if cards else 3
        rocks = sum(c.get("rock", False) for c in cards)
        return max(LANDS_MIN, min(LANDS_MAX, int(LAND_BASE + mean_mv - LAND_PER_ROCK * rocks + 0.5)))

    def land_colors(self, i, colors, lands):
        """The deck's colors a land gets you; a fetch land by what it can find among basics and `lands`."""
        card = self.cards[i]
        made = {c for c in card.get("produces", "") if c in colors}
        fetch = card.get("fetches")
        if fetch:
            made.update(c for c in colors if c in fetch["types"])  # a basic of that type
            if not fetch["basic"]:
                for j in lands:
                    other = self.cards[j]
                    if set(other.get("land_types", "")) & set(fetch["types"]):
                        made.update(c for c in other.get("produces", "") if c in colors)
        return made

    def sources(self, colors, chosen, lands):
        """How many of the nonbasic lands and mana rocks make each color."""
        out = dict.fromkeys(WUBRG, 0)
        for i in lands:
            for c in self.land_colors(i, colors, lands):
                out[c] += 1
        for i in chosen:
            if self.cards[i].get("rock"):
                for c in self.cards[i].get("produces", ""):
                    if c in colors:
                        out[c] += 1
        return out

    def mana(self, main, colors, chosen, count, wanted=()):
        """(nonbasic lands, basics, sources) for `count` lands under these spells; `wanted` lands always.

        Nonbasic lands go by the colors they give, then by how often their drafters play them, which
        says far more about a land than its win rate."""
        lands = [i for i in self.lands + sorted(self.basic) if i in self.forced or i in wanted]
        usable = [i for i in self.lands if i not in self.out]
        left = []
        for i in usable:
            # City of Traitors is given up at the next land drop: no good to three colors.
            if i in lands or len(main) > 2 and self.cards[i]["name"] == "City of Traitors":
                continue
            could = set(self.cards[i].get("produces", "")) & set(WUBRG)
            could |= set((self.cards[i].get("fetches") or {}).get("types", ""))
            played = (self.rated.cards[self.at[i]]["played"] or 0) if self.at[i] is not None else 0
            left.append((i, self.land_colors(i, colors, usable), could, played))
        colorless = sum(not self.land_colors(i, colors, usable) for i in lands)
        while len(lands) < count - len(colors):  # leave room for a basic of each color
            have = self.sources(colors, chosen, lands)
            fit = []
            for i, made, could, played in left:
                # A dual giving one color is no better than a basic (a fetch thins the deck), a land for
                # other colors worse.
                dual = len(could) > 1 and not self.cards[i].get("fetches")
                if len(made) < 2 and (dual or could and not made or played < LAND_PLAYED):
                    continue
                # Once a splash has its sources, its lands for one main color mustn't crowd out the other.
                mine, splashed = made & set(main), made - set(main)
                if len(mine) == 1 and splashed and all(have[c] >= MIN_SPLASH for c in splashed):
                    n = have[min(mine)]
                    if n >= ENOUGH_SOURCES and any(have[c] < n for c in main):
                        continue
                if made or colorless < 5 - len(colors):  # the more colors, the fewer lands that make none
                    fit.append((-len(made), -played, self.cards[i]["name"], i, made))
            if not fit:
                break
            *_order, i, made = min(fit)
            lands.append(i)
            colorless += not made
            left = [x for x in left if x[0] != i]
        sources = self.sources(colors, chosen, lands)
        return lands, self.basics(main, colors, chosen, lands, sources, max(0, count - len(lands))), sources

    def basics(self, main, colors, chosen, lands, sources, count):
        """Share out `count` basic lands, adding them to sources."""
        needs = {i: self.needs(i, main, colors) for i in chosen}
        pips = Counter()
        for ways in needs.values():
            if ways:
                pips.update(ways[0])
        fetched = {c for i in lands if self.cards[i].get("fetches") for c in self.cards[i]["fetches"]["types"]}
        basics = dict.fromkeys(colors, 0)

        def gain(color):
            """How much one more source of a color helps casting, over all spells."""
            more = {**sources, color: sources[color] + 1}
            total = 0.0
            for i, ways in needs.items():
                if any(color in way for way in ways):
                    total += log(self.chance(i, ways, more) + 0.01) - log(self.chance(i, ways, sources) + 0.01)
            return total

        for left in range(count, 0, -1):
            pool = colors
            under = [c for c in main if pips[c] and sources[c] < NOTE_SOURCES]
            if len(main) <= 2 and sum(NOTE_SOURCES - sources[c] for c in under) >= left:
                # A splash's basics mustn't leave a main color short, though it gets at least one source.
                pool = under + [c for c in colors if c not in main and pips[c] and not sources[c]]
            short = []
            for c in pool:
                if pips[c] and sources[c] < MIN_SPLASH:
                    short.append((MIN_SPLASH - sources[c], pips[c], -WUBRG.index(c), c))
                elif c in fetched and not basics[c]:  # something for the fetch lands to find
                    short.append((0, pips[c], -WUBRG.index(c), c))
            if short:
                color = max(short)[3]
            else:
                color = max(pool, key=lambda c: (gain(c), pips[c] / (basics[c] + 1), -WUBRG.index(c)))
            basics[color] += 1
            sources[color] += 1
        return basics

    # ---- spells --------------------------------------------------------

    def solve(self, main, splash=""):
        """The best deck of main colors `main`, splashing `splash`."""
        colors = set(main + splash)
        for i in self.spells:  # locked cards bring their colors along
            if i in self.forced and i not in self.cheated(colors) and not _castable(self.pips[i], colors):
                way = min(self.pips[i], key=lambda way: sum(not set(pip) & colors for pip in way))
                for pip in way:
                    if not set(pip) & colors:
                        colors.add(pip[0])
        colors = _colors(colors)
        forced = [i for i in self.spells if i in self.forced]
        cheated = self.cheated(colors)
        splashed = set()  # candidates that only the splash lets us cast
        free = []
        for i in self.spells:
            if i in self.forced or i in self.out:
                continue
            if i in cheated or _castable(self.pips[i], main):
                free.append(i)
            elif splash and not self.early[i] and self.worth(i, main) >= 0 and any(
                    sum(not set(pip) & set(main) for pip in way) <= 1 and _castable([way], main + splash)
                    for way in self.pips[i]):
                free.append(i)
                splashed.add(i)
        cast = {i: [Counter()] if i in cheated else self.needs(i, main, colors) for i in free + forced}
        able = {*cast, *self.lands}
        bonus = {i: COMBO for pieces, *_ in self.complete(able) for i in pieces}
        sources = {c: 17 // len(main) + 1 if c in main else MIN_SPLASH if c in colors else 0 for c in WUBRG}

        chosen = forced
        for _ in range(2):  # choose for guessed sources, then again for the ones the mana base gives
            value = {i: self.worth(i, main) + bonus.get(i, 0) - self.penalty(i, cast[i], sources) for i in cast}
            for _ in range(2):
                count = self.land_count(chosen or free, cheated)
                chosen = self.choose(forced, free, splashed, value, DECK - count)
                # What would put these into play didn't make the deck.
                stuck = [i for i in chosen if i in cheated and i not in self.cheated(colors, chosen)
                         and not _castable(self.pips[i], main)]
                free = [i for i in free if i not in stuck]
                chosen = [i for i in chosen if i not in stuck or i in self.forced]
            chosen = self.choose(forced, free, splashed, value, DECK - count)
            wanted = {i for pieces, *_ in self.complete({*chosen, *self.lands}) for i in pieces} & set(self.lands)
            lands, basics, sources = self.mana(main, colors, chosen, count, wanted)

        combos = self.complete({*chosen, *lands})
        bonus = {i: COMBO for pieces, *_ in combos for i in pieces}
        value = {i: self.worth(i, main) + bonus.get(i, 0) - self.penalty(i, cast[i], sources) for i in chosen}
        slots = max(DECK - count, 1)
        # Locked lands beyond the usual number fill spell slots too.
        missing = max(0, DECK - len(chosen) - max(count, len(lands) + sum(basics.values())))
        total = sum(value.values()) + EMPTY * missing
        score = total / slots - EXTRA_COLOR * max(0, len(main) - 2)
        score += (self.page if self.rated.chosen else self.public) if self.rated else 0.5
        return {"main": main, "splash": _colors(set(colors) - set(main)), "score": score, "spells": chosen,
                "lands": lands, "basics": basics, "sources": sources, "cast": cast, "missing": missing,
                "combos": combos, "cheated": cheated,
                "playables": sum(i not in self.out and (i in cheated or _castable(self.pips[i], colors))
                                 for i in self.spells)}

    def choose(self, forced, free, splashed, value, slots):
        """The locked cards, then the best of `free` up to `slots` spells."""
        chosen = list(forced)
        for i in sorted(free, key=lambda i: (-value[i], i)):
            if len(chosen) >= slots:
                break
            if i not in splashed or sum(j in splashed for j in chosen) < SPLASH_CARDS:
                chosen.append(i)
        return chosen

    # ---- color combinations --------------------------------------------

    def fixers(self):
        return sum(len(set(self.cards[i].get("produces", "")) - {"C"}) > 1 or bool(self.cards[i].get("fetches"))
                   for i in range(len(self.cards))
                   if i not in self.out and (self.cards[i]["land"] or self.cards[i].get("rock")))

    def with_splashes(self, result):
        """The best of a deck and the same main colors with each splash."""
        main = result["main"]
        base = result["score"]
        for color in WUBRG:
            if color not in main:
                splashed = self.solve(main, color)
                uses = any(not _castable(self.pips[i], main) for i in splashed["spells"]
                           if i not in self.forced and i not in splashed["cheated"])
                if uses and splashed["score"] > result["score"]:
                    result = splashed
        result["score"] = base  # a splash makes the deck better, not these colors the better choice
        return result

    def uses_its_colors(self, result):
        """Whether every main color has enough cards to be one."""
        need = max(1, min(4, len(result["spells"]) // 5))
        return all(sum(any(c in way for way in result["cast"][i]) for i in result["spells"]) >= need
                   for c in result["main"])

    def options(self, wanted=None):
        """(decks by main colors, best first, at most OPTIONS; the one for `wanted` or the best)."""
        fixers = self.fixers()
        sizes = [1, 2, 3] + [n for n in (4, 5) if fixers >= FIXERS[n]]
        found = {"".join(c): self.solve("".join(c)) for n in sizes for c in combinations(WUBRG, n)}
        ranked = sorted((r for r in found.values() if self.uses_its_colors(r)), key=lambda r: -r["score"])
        best, seen = [], set()
        for r in ranked or sorted(found.values(), key=lambda r: -r["score"]):
            r = self.with_splashes(r)
            colors = frozenset(r["main"] + r["splash"])
            if len(r["main"]) == 1 and colors in seen:  # white splashing blue is white-blue over again
                continue
            seen.add(colors)
            best.append(r)
            if len(best) == OPTIONS:
                break
        if not wanted:
            return best, best[0]
        shown = next((r for r in best if r["main"] == wanted), None)
        if shown:
            return best, shown
        shown = self.with_splashes(found.get(wanted) or self.solve(wanted))
        return sorted(best[:OPTIONS - 1] + [shown], key=lambda r: -r["score"]), shown

    # ---- what the page shows -------------------------------------------

    def rows(self, indices, main, locks, lock, why):
        """One row per card; copies of a card share it."""
        groups = {}
        for i in indices:
            groups.setdefault(self.grps[i], []).append(i)
        out = []
        for grp, group in groups.items():
            i = next((i for i in group if i in locks), group[0])
            at = self.at[i]
            out.append({"card": self.cards[i], "n": len(group), "locked": lock if i in locks else None,
                        "value": None if at is None else round(self.worth(i, main), 4),
                        "gih": None if at is None else rate(self.rated.cards[at]["gih"]), "why": why(i)})
        return out

    def deck(self, r):
        """(the deck, the picks left out)."""
        main, colors = r["main"], _colors(r["main"] + r["splash"])
        chosen = r["spells"]
        deck = chosen + r["lands"]
        basics = {c: n for c, n in r["basics"].items() if n}
        size = len(deck) + sum(basics.values())

        kind = lambda i: NAMES.get(self.cards[i]["colors"]) or ("gold" if self.cards[i]["colors"] else "colorless")
        kinds = {kind(i) for i in chosen}

        def why_in(i):
            if i in self.forced:
                return "locked in"
            for pieces, *_ in r["combos"]:
                if i in pieces:
                    return "combo with " + " and ".join(self.cards[j]["name"] for j in pieces if j != i)
            if self.cards[i]["land"]:
                return ""
            if not _castable(self.pips[i], main):
                return "splash"
            return ""

        def why_out(i):
            card = self.cards[i]
            if i in self.out:
                return "you took it out"
            if i in self.basic:
                return "basic lands are free"
            if card["land"]:
                return "not needed for your mana"
            if not _castable(self.pips[i], colors):
                return "off-color"
            if not _castable(self.pips[i], main):
                if self.early[i]:
                    return "only good early: not one to splash"
                if self.worth(i, main) < 0:
                    return "too weak for a splash"
                if all(sum(not set(pip) & set(main) for pip in way) > 1 for way in self.pips[i]):
                    return "too many splashed symbols"
                if sum(not _castable(self.pips[j], main) for j in chosen) >= SPLASH_CARDS:
                    return "enough cards are splashed already"
                return "weaker than the cards that made it"
            color = kind(i)
            if color not in kinds:
                return "weaker than the cards that made it"
            return "behind your other %s cards" % color

        rows = self.rows(deck, main, self.forced, "in", why_in)
        rows.sort(key=lambda row: (row["card"]["land"], row["card"]["mv"], row["card"]["name"], row["card"]["id"]))
        side = self.rows([i for i in range(len(self.cards)) if i not in deck], main, self.out, "out", why_out)
        side.sort(key=lambda row: (-self.worth(self.grps.index(row["card"]["id"]), main), row["card"]["name"],
                                   row["card"]["id"]))
        curve = [0] * 6
        for i in chosen:
            curve[max(0, min(5, self.cards[i]["mv"] - 1))] += 1
        pips = dict.fromkeys(colors, 0)
        users = dict.fromkeys(colors, 0)  # cards needing each color
        for i in chosen:
            if r["cast"][i]:
                for c, n in r["cast"][i][0].items():
                    pips[c] += n
                    users[c] += 1
        creatures = sum(self.creature[i] for i in chosen)
        notes = []
        if not self.rated:
            notes.append("No ratings for this set: cards taken earlier count as better")
        for c in colors:
            least = NOTE_SOURCES if c in main and users[c] >= 5 else MIN_SPLASH
            if users[c] and r["sources"][c] < least:
                notes.append("Only %d sources for %d %s card%s" % (
                    r["sources"][c], users[c], NAMES[c], "" if users[c] == 1 else "s"))
        hard = sorted({self.cards[i]["name"] for i in chosen
                       if self.chance(i, r["cast"][i], r["sources"]) < HARD_TO_CAST})
        if hard:
            notes.append("Hard to cast: " + ", ".join(hard))
        if size > DECK:
            notes.append("%d cards: your locks leave no room for a %d-card deck" % (size, DECK))
        if len(chosen) >= 20:
            if creatures < 9:
                notes.append("Only %d creatures" % creatures)
            if curve[0] + curve[1] < 4:
                notes.append("Only %d cards of mana value 2 or less" % (curve[0] + curve[1]))
            if curve[4] + curve[5] > 6:
                notes.append("%d cards of mana value 5 or more" % (curve[4] + curve[5]))
        unknown = sum(self.at[i] is None for i in deck)
        if self.rated and unknown:
            notes.append("%d card%s here without 17Lands numbers" % (unknown, "" if unknown == 1 else "s"))
        return {
            "colors": main, "splash": r["splash"], "score": self.score(r),
            "main": rows, "basics": basics, "size": size, "missing": r["missing"],
            "lands": len(r["lands"]) + sum(basics.values()), "creatures": creatures,
            "rocks": sum(self.cards[i].get("rock", False) for i in chosen), "curve": curve,
            "sources": {c: r["sources"][c] for c in colors}, "pips": pips, "notes": notes,
            "combos": [{"cards": [self.cards[i] for i in pieces], "what": combo["what"]}
                       for pieces, _payoff, combo in r["combos"][:COMBOS_SHOWN]],
        }, side

    def score(self, r):
        return round(r["score"], 4) if self.rated else None


def build(pool, db, rated=None, colors=None, locks_in=(), locks_out=(), combos=()):
    """{"options", "deck", "side", "in", "out"} for picks given as [(grp, cards gone from the pack before it)].
    colors: the main colors to show, or None for the best. Locks are grpIds, once per copy. combos: combos.load()."""
    b = Builder(pool, db, rated, locks_in, locks_out, combos)
    out = {"options": [], "deck": None, "side": [], "in": [b.grps[i] for i in sorted(b.forced)],
           "out": [b.grps[i] for i in sorted(b.out)]}
    if len(pool) < MIN_PICKS:
        return out
    options, shown = b.options(colors and _colors(colors))
    out["options"] = [{"colors": r["main"], "splash": r["splash"], "score": b.score(r), "playables": r["playables"]}
                      for r in options]
    out["deck"], out["side"] = b.deck(shown)
    return out


def compare(deck, played, db):
    """The deck submitted ({grp: copies}) against the suggested one, by name, basics aside."""
    mine = Counter()
    by_name = {}
    for grp, n in played.items():
        card = db.get(int(grp))
        if card["name"] not in BASICS:
            mine[card["name"]] += n
            by_name[card["name"]] = card
    theirs = Counter()
    for row in deck["main"]:
        if row["card"]["name"] not in BASICS:
            theirs[row["card"]["name"]] += row["n"]
            by_name.setdefault(row["card"]["name"], row["card"])
    listed = lambda counts: sorted((by_name[name] for name in counts.elements()),
                                   key=lambda c: (c["land"], c["mv"], c["name"]))
    return {"same": sum((mine & theirs).values()), "only_played": listed(mine - theirs),
            "only_suggested": listed(theirs - mine)}
