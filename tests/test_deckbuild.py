import json
import unittest

from gnulligan import cards, deckbuild, ratings


class FakeDB(cards.CardDB):
    def __init__(self):
        self.cards = {}

    def add(self, name, mana="", types=("Creature",), produces="", land_types="", fetches=None, rock=False):
        symbols = cards.parse_mana(mana)
        grp = len(self.cards) + 1
        self.cards[grp] = {
            "id": grp, "name": name, "set": "", "rarity": "", "mana": symbols, "mv": cards.mana_value(symbols),
            "colors": "".join(c for c in "WUBRG" if any(c in s and "P" not in s for s in symbols)),
            "types": list(types), "land": "Land" in types, "token": False, "produces": produces,
            "land_types": land_types, "fetches": fetches, "rock": rock}
        return grp


def land(db, name, produces="", land_types="", fetches=None):
    return db.add(name, types=("Land",), produces=produces, land_types=land_types, fetches=fetches)


def rated(db, wins, played=None):
    """Ratings giving each card in `wins` that win rate; `played`: {name: share of its drafters who played it}."""
    names = list(wins)
    card = lambda n, wr: {"ata": 5, "alsa": 5, "picked": 1, "played": (played or {}).get(n), "strength": 0.5, "wheel": [],
                       "by_colors": {}, **{k: [1000, round(1000 * wr)] for k in ("gp", "oh", "gd", "gih", "gns")}}
    alone = [0.0] * len(names)
    pairs = [[0.0] * i for i in range(len(names))]
    level = {"drafts": 1000, "games": 1, "top1": 0.5, "top3": 0.8, "weights": {}, "shape": {},
             "decks": {}, "cards": [card(n, wins[n]) for n in names]}
    data = {"key": ["Powered Cube", "Premier"], "from": "", "to": "", "seats": 8, "per_pick": 1, "names": names,
            "alone": alone, "alsa": [5.0] * len(names), "together": pairs, "open": {}, "levels": {"0": level}}
    return ratings.Ratings(data, db)


def two_colors(db):
    """14 white and 10 blue creatures, then 8 red ones taken last."""
    pool = [db.add("White %d" % i, "o1oW" if i % 2 else "o2oW") for i in range(14)]
    pool += [db.add("Blue %d" % i, "o2oU") for i in range(10)]
    pool += [db.add("Red %d" % i, "o3oR") for i in range(8)]
    return pool


def build(db, grps, rate=None, **more):
    """Cards listed first were taken earliest in their packs."""
    return deckbuild.build([(g, min(14, i // 3)) for i, g in enumerate(grps)], db, rate, **more)


def names(result):
    return sorted(row["card"]["name"] for row in result["deck"]["main"] for _ in range(row["n"]))


class ManaTextTest(unittest.TestCase):
    def test_what_lands_and_rocks_make(self):
        for texts, made in {
            ("{oT}: Add {oR}.", "{oT}: Add {oW}."): "WR", ("{oT}: Add {oB} or {oG}.",): "BG",
            ("{oT}: Add {oCoC}. CARDNAME deals 2 damage to you.",): "C",
            ("{oT}, Pay 1 life: Add one mana of any color.",): "WUBRG",
            ("{oT}: Add {oC}.", "{oT}, Pay 1 life: Add one mana of any color."): "WUBRGC",
            ("{oT}: Add two mana in any combination of {oU}, {oB}, and/or {oR}.",): "UBR",
            ("When CARDNAME enters, draw a card.",): "",
        }.items():
            self.assertEqual(cards.made_mana(texts), made, texts)
        self.assertEqual(cards.made_mana(["As CARDNAME enters, choose a basic land type."], land=True), "WUBRG")
        self.assertEqual(cards.made_mana(["Each land is a Swamp in addition to its other land types."], land=True), "B")

    def test_what_fetch_lands_find(self):
        text = "{oT}, Sacrifice CARDNAME: Search your library for %s card, put it onto the battlefield, then shuffle."
        for what, found in {"an Island or Mountain": ("UR", False), "a basic land": ("WUBRG", True),
                            "a basic Swamp, Mountain, or Forest": ("BRG", True)}.items():
            self.assertEqual(cards.fetched([text % what]), {"types": found[0], "basic": found[1]}, what)
        self.assertIsNone(cards.fetched(["Search your library for a land card, reveal it, then shuffle."]))


class BuildTest(unittest.TestCase):
    def test_nothing_to_say_yet(self):
        db = FakeDB()
        out = build(db, two_colors(db)[:11])
        self.assertEqual((out["deck"], out["options"], out["side"]), (None, [], []))

    def test_forty_cards_of_the_two_deepest_colors(self):
        db = FakeDB()
        out = build(db, two_colors(db))
        deck = out["deck"]
        self.assertEqual((deck["colors"], deck["splash"], deck["size"], deck["missing"]), ("WU", "", 40, 0))
        self.assertEqual((deck["lands"], sum(deck["basics"].values())), (17, 17))
        self.assertEqual(sum(r["n"] for r in deck["main"]), 23)
        self.assertGreater(deck["basics"]["W"], deck["basics"]["U"])
        self.assertEqual(deck["sources"], deck["basics"])
        self.assertIsNone(deck["score"])
        self.assertIn("off-color", {r["why"] for r in out["side"] if r["card"]["name"].startswith("Red")})
        json.dumps(out)

    def test_short_of_playables(self):
        db = FakeDB()
        deck = build(db, two_colors(db)[:14])["deck"]
        self.assertEqual((deck["colors"], deck["size"] + deck["missing"], deck["missing"] > 0), ("W", 40, True))

    def test_asked_for_colors(self):
        db = FakeDB()
        out = build(db, two_colors(db), colors="RW")
        self.assertEqual(out["deck"]["colors"], "WR")
        self.assertIn("WR", [o["colors"] for o in out["options"]])
        self.assertLessEqual(len(out["options"]), deckbuild.OPTIONS)

    def test_options_stay_best_first_with_asked_for_colors(self):
        db = FakeDB()
        pool = two_colors(db)
        wins = {db.name(g): 0.55 for g in pool}
        # Nothing here is green, so these colors aren't listed by themselves, yet they make a good deck.
        out = build(db, pool, rated(db, wins), colors="WUG")
        scores = [o["score"] for o in out["options"]]
        self.assertIn("WUG", [o["colors"] for o in out["options"]])
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_locked_off_color_card_is_splashed(self):
        db = FakeDB()
        pool = two_colors(db)
        out = build(db, pool, colors="WU", locks_in=[pool[-1], pool[-1]], locks_out=[pool[0]])
        deck = out["deck"]
        self.assertEqual((out["in"], out["out"]), ([pool[-1]], [pool[0]]))  # only one copy to lock
        self.assertEqual((deck["colors"], deck["splash"], deck["size"]), ("WU", "R", 40))
        row = next(r for r in deck["main"] if r["card"]["id"] == pool[-1])
        self.assertEqual((row["locked"], row["why"]), ("in", "locked in"))
        self.assertGreaterEqual(deck["basics"]["R"], deckbuild.MIN_SPLASH)
        out_row = next(r for r in out["side"] if r["card"]["id"] == pool[0])
        self.assertEqual((out_row["locked"], out_row["why"]), ("out", "you took it out"))

    def test_nothing_missing_when_locked_lands_fill_the_deck(self):
        db = FakeDB()
        pool = two_colors(db)[:8] + [land(db, "Dual %d" % i, "WU") for i in range(22)]
        deck = build(db, pool, locks_in=pool)["deck"]
        self.assertEqual((deck["size"], deck["missing"]), (30, 10))

    def test_more_locks_than_a_deck_holds(self):
        db = FakeDB()
        pool = two_colors(db) + [land(db, "Dual %d" % i, "WU") for i in range(13)]
        out = build(db, pool, locks_in=pool)
        deck = out["deck"]
        self.assertEqual(sum(r["n"] for r in deck["main"]), len(pool))
        self.assertGreater(deck["size"], 40)
        self.assertEqual(deck["missing"], 0)
        self.assertTrue(any("locks" in note for note in deck["notes"]))

    def test_copies_lock_one_by_one(self):
        db = FakeDB()
        pool = two_colors(db)
        out = build(db, pool + [pool[0]] * 2, locks_in=[pool[0]], locks_out=[pool[0]])
        main = next(r for r in out["deck"]["main"] if r["card"]["id"] == pool[0])
        side = next(r for r in out["side"] if r["card"]["id"] == pool[0])
        self.assertEqual((main["locked"], side["locked"]), ("in", "out"))
        self.assertEqual(main["n"] + side["n"], 3)

    def test_better_cards_make_the_deck(self):
        db = FakeDB()
        pool = two_colors(db) + [db.add("Bomb", "o4oW"), db.add("Dud", "o1oW")]
        wins = {db.name(g): 0.55 for g in pool}
        wins.update({"Bomb": 0.70, "Dud": 0.35})
        out = build(db, pool, rated(db, wins))
        self.assertIn("Bomb", names(out))
        self.assertNotIn("Dud", names(out))
        self.assertTrue(0 < out["deck"]["score"] < 1)
        self.assertGreater(next(r for r in out["deck"]["main"] if r["card"]["name"] == "Bomb")["value"], 0.05)

    def test_duals_and_fetch_lands(self):
        db = FakeDB()
        pool = two_colors(db)
        dual = land(db, "Tundra", "WU", "WU")
        fetch = land(db, "Strand", fetches={"types": "WU", "basic": False})
        other = land(db, "Taiga", "RG", "RG")
        deck = build(db, pool + [dual, fetch, other], colors="WU")["deck"]
        lands = [r["card"]["name"] for r in deck["main"] if r["card"]["land"]]
        self.assertEqual(sorted(lands), ["Strand", "Tundra"])
        self.assertEqual(sum(deck["basics"].values()), deck["lands"] - 2)
        # Both lands count for both colors.
        self.assertEqual(deck["sources"], {c: deck["basics"].get(c, 0) + 2 for c in "WU"})

    def test_lands_go_by_colors_then_by_how_often_they_are_played(self):
        db = FakeDB()
        pool = two_colors(db)
        lands = [land(db, "Utility", "C"), land(db, "Dud Utility", "C"), land(db, "White Utility", "W"),
                 land(db, "Green Utility", "G"), land(db, "Half Dual", "WR", "RW"), land(db, "Dual", "WU", "WU")]
        wins = {db.name(g): 0.55 for g in pool + lands}
        usual = {"Utility": 0.8, "Dud Utility": 0.1, "White Utility": 0.8, "Green Utility": 0.8, "Half Dual": 0.8,
                 "Dual": 0.1}
        deck = build(db, pool + lands, rated(db, wins, played=usual), colors="WU")["deck"]
        self.assertEqual(sorted(r["card"]["name"] for r in deck["main"] if r["card"]["land"]),
                         ["Dual", "Utility", "White Utility"])

    def test_a_splash_does_not_choose_the_colors(self):
        db = FakeDB()
        pool = two_colors(db)
        bomb = db.add("Bomb", "o4oG")
        fixing = [land(db, "Triome %d" % i, "WUG") for i in range(3)]
        wins = {db.name(g): 0.55 for g in pool + [bomb] + fixing}
        wins["Bomb"] = 0.75
        out = build(db, pool + [bomb] + fixing, rated(db, wins))
        deck = out["deck"]
        self.assertEqual((deck["colors"], deck["splash"]), ("WU", "G"))
        self.assertIn("Bomb", names(out))
        plain = build(db, pool + fixing, rated(db, wins))  # without the card to splash
        self.assertEqual(out["options"][0]["score"], plain["options"][0]["score"])

    def test_hybrid_and_phyrexian_costs(self):
        db = FakeDB()
        pool = two_colors(db)
        hybrid = db.add("Hybrid", "o(W/R)o(W/R)")
        phyrexian = db.add("Probe", "o(B/P)")
        gold = db.add("Gold", "oWoB")
        out = build(db, pool + [hybrid, phyrexian, gold], colors="WU")
        side = {r["card"]["name"]: r["why"] for r in out["side"]}
        for name in ("Hybrid", "Probe"):
            self.assertNotEqual(side.get(name), "off-color", name)
        self.assertEqual(side["Gold"], "off-color")

    def test_normal_set_basics_picked_stay_out(self):
        db = FakeDB()
        pool = two_colors(db) + [land(db, "Plains", "W", "W")]
        out = build(db, pool)
        self.assertEqual([r["why"] for r in out["side"] if r["card"]["name"] == "Plains"], ["basic lands are free"])

    def test_compare_with_the_deck_played(self):
        db = FakeDB()
        pool = two_colors(db) + [land(db, "Plains", "W", "W")]
        deck = build(db, pool)["deck"]
        played = {str(row["card"]["id"]): row["n"] for row in deck["main"][1:]}
        played.update({str(pool[-2]): 1, str(pool[-1]): 9})
        out = deckbuild.compare(deck, played, db)
        self.assertEqual(out["same"], 22)
        self.assertEqual([c["id"] for c in out["only_suggested"]], [deck["main"][0]["card"]["id"]])
        self.assertEqual([c["id"] for c in out["only_played"]], [pool[-2]])

    def test_listed_colors_are_the_deck_you_get_by_asking(self):
        db = FakeDB()
        pool = [db.add("%s %d" % (c, i), "o2o" + c) for c in "WUG" for i in range(9)]
        bomb = db.add("Bomb", "o4oR")
        fixing = [land(db, "Tome %d" % i, "WUBRG") for i in range(4)]
        wins = {db.name(g): 0.55 for g in pool + [bomb] + fixing}
        wins["Bomb"] = 0.75
        ratings_ = rated(db, wins)
        out = build(db, pool + [bomb] + fixing, ratings_)
        self.assertIn("WUG", [o["colors"] for o in out["options"]])
        for option in out["options"]:
            asked = build(db, pool + [bomb] + fixing, ratings_, colors=option["colors"])
            self.assertEqual((asked["deck"]["colors"], asked["deck"]["splash"], asked["options"]),
                             (option["colors"], option["splash"], out["options"]))

    def test_one_color_splashing_another_is_not_listed_twice(self):
        db = FakeDB()
        pool = two_colors(db)
        out = build(db, pool, rated(db, {db.name(g): 0.55 for g in pool}))
        listed = [(o["colors"], o["splash"]) for o in out["options"]]
        self.assertEqual(listed[0], ("WU", ""))
        self.assertNotIn(("W", "U"), listed)
        self.assertNotIn(("U", "W"), listed)

    def test_splash_lands_leave_the_main_colors_their_mana(self):
        db = FakeDB()
        pool = [db.add("White %d" % i, "oWoW") for i in range(14)]
        pool += [db.add("Red %d" % i, "o2oR") for i in range(8)]
        edict = db.add("Edict", "o1oB")
        lounges = [land(db, "Lounge %d" % i, "BR") for i in range(10)]
        wins = {db.name(g): 0.55 for g in pool + [edict] + lounges}
        wins["Edict"] = 0.70
        deck = build(db, pool + [edict] + lounges, rated(db, wins), colors="WR", locks_in=[edict])["deck"]
        self.assertEqual(deck["splash"], "B")
        self.assertGreaterEqual(deck["sources"]["W"], deckbuild.NOTE_SOURCES)
        self.assertEqual(sum(r["n"] for r in deck["main"] if r["card"]["land"]), deckbuild.ENOUGH_SOURCES)

    def test_splash_basics_leave_the_main_colors_their_mana(self):
        db = FakeDB()
        pool = [db.add("White %d" % i, "oWoW") for i in range(17)]
        pool += [db.add("Red %d" % i, "o3oR") for i in range(5)]
        blue = [db.add("Blue %d" % i, "o3oU") for i in range(2)]
        lands = [land(db, "Fountain", "WU")]
        wins = {db.name(g): 0.55 for g in pool + blue + lands}
        wins.update({"Blue 0": 0.75, "Blue 1": 0.75})
        deck = build(db, pool + blue + lands, rated(db, wins), colors="WR", locks_in=blue)["deck"]
        self.assertGreaterEqual(deck["sources"]["R"], deckbuild.NOTE_SOURCES)
        self.assertGreaterEqual(deck["sources"]["W"], deckbuild.NOTE_SOURCES)
        self.assertGreater(deck["sources"]["U"], 0)

    def test_why_a_card_was_left_out(self):
        db = FakeDB()
        pool = two_colors(db)
        bomb, dud = db.add("Bomb", "o4oG"), db.add("Dud", "o4oG")
        gold = db.add("Gold", "o2oWoU")
        fixing = [land(db, "Triome %d" % i, "WUG") for i in range(3)]
        wins = {db.name(g): 0.55 for g in pool + [bomb, dud, gold] + fixing}
        wins.update({"Bomb": 0.75, "Dud": 0.40, "Gold": 0.35})
        out = build(db, pool + [bomb, dud, gold] + fixing, rated(db, wins), colors="WU")
        self.assertEqual(out["deck"]["splash"], "G")
        why = {r["card"]["name"]: r["why"] for r in out["side"]}
        self.assertEqual(why["Dud"], "too weak for a splash")
        self.assertEqual(why["Gold"], "weaker than the cards that made it")  # no gold card to be behind

    def test_cheap_creatures_are_not_splashed(self):
        db = FakeDB()
        pool = two_colors(db)
        cheap = [db.add("Cat", "oG"), db.add("Elf", "o1oG", produces="G")]
        bomb = db.add("Bomb", "o4oG")
        fixing = [land(db, "Triome %d" % i, "WUG") for i in range(3)]
        wins = {db.name(g): 0.55 for g in pool + cheap + [bomb] + fixing}
        wins.update({"Cat": 0.75, "Elf": 0.75, "Bomb": 0.75})
        out = build(db, pool + cheap + [bomb] + fixing, rated(db, wins), colors="WU")
        self.assertIn("Bomb", names(out))
        self.assertEqual({r["why"] for r in out["side"] if r["card"]["name"] in ("Cat", "Elf")},
                         {"only good early: not one to splash"})

    def test_a_card_that_can_hardly_be_cast_is_pointed_out(self):
        db = FakeDB()
        pool = two_colors(db)
        wurm = db.add("Wurm", "o4oGoGoG")
        deck = build(db, pool + [wurm], colors="WU", locks_in=[wurm])["deck"]
        self.assertIn("Hard to cast: Wurm", deck["notes"])

    def test_half_a_combo(self):
        db = FakeDB()
        pool = two_colors(db)
        servant = db.add("Painter's Servant", "o2")
        stone = db.add("Grindstone", "o1", types=("Artifact",))
        wins = {db.name(g): 0.55 for g in pool + [servant, stone]}
        ratings_ = rated(db, wins, played={"Painter's Servant": 1.0, "Grindstone": 1.0})
        self.assertNotIn("Painter's Servant", names(build(db, pool + [servant], ratings_)))
        self.assertIn("Painter's Servant", names(build(db, pool + [servant, stone], ratings_)))

    def test_combo_pieces_are_kept_together(self):
        db = FakeDB()
        pool = two_colors(db)
        key, vault = db.add("Key", "o1", ("Artifact",)), db.add("Vault", "o2", ("Artifact",))
        ratings_ = rated(db, {**{db.name(g): 0.55 for g in pool}, "Key": 0.53, "Vault": 0.53})
        combo = [{"names": ("key", "vault"), "what": "Infinite turns", "cheat": None}]
        self.assertFalse({"Key", "Vault"} & set(names(build(db, pool + [key, vault], ratings_))))
        deck = build(db, pool + [key, vault], ratings_, combos=combo)["deck"]
        self.assertEqual([[c["name"] for c in x["cards"]] for x in deck["combos"]], [["Key", "Vault"]])
        self.assertEqual({r["why"] for r in deck["main"] if r["card"]["name"] == "Key"}, {"combo with Vault"})
        for more in ({"locks_out": [vault]}, {"locks_out": [key]}):  # half of it is worth nothing extra
            deck = build(db, pool + [key, vault], ratings_, combos=combo, **more)["deck"]
            self.assertEqual(deck["combos"], [])
            self.assertFalse({"Key", "Vault"} & {r["card"]["name"] for r in deck["main"]})

    def test_a_card_put_into_play_needs_no_colors(self):
        db = FakeDB()
        pool = two_colors(db)
        flash, wurm = db.add("Flash", "o1oU", ("Instant",)), db.add("Worldspine Wurm", "o8oGoGoG")
        ratings_ = rated(db, {db.name(g): 0.55 for g in pool + [flash, wurm]})
        combo = [{"names": ("flash", "worldspine wurm"), "what": "", "cheat": "worldspine wurm"}]
        deck = build(db, pool + [flash, wurm], ratings_, colors="WU", combos=combo)["deck"]
        self.assertTrue({"Flash", "Worldspine Wurm"} <= {r["card"]["name"] for r in deck["main"]})
        self.assertEqual((deck["splash"], deck["notes"], deck["basics"].get("G")), ("", [], None))
        for more in ({"locks_out": [flash]}, {"colors": "WR"}):  # nothing left to put it into play
            deck = build(db, pool + [flash, wurm], ratings_, **{"colors": "WU", "combos": combo, **more})["deck"]
            self.assertNotIn("Worldspine Wurm", [r["card"]["name"] for r in deck["main"]])

    def test_combo_lands_are_in(self):
        db = FakeDB()
        pool = two_colors(db) + [land(db, "Depths"), land(db, "Stage", "C")]
        ratings_ = rated(db, {db.name(g): 0.55 for g in pool}, played={"Depths": 0.1, "Stage": 0.1})
        self.assertNotIn("Depths", names(build(db, pool, ratings_)))
        deck = build(db, pool, ratings_, combos=[{"names": ("depths", "stage"), "what": "", "cheat": None}])["deck"]
        self.assertTrue({"Depths", "Stage"} <= {r["card"]["name"] for r in deck["main"]})
        self.assertEqual(deck["size"], 40)

    def test_city_of_traitors_only_with_few_colors(self):
        db = FakeDB()
        pool = two_colors(db)
        city = land(db, "City of Traitors", "C")
        wins = {db.name(g): 0.55 for g in pool + [city]}
        ratings_ = rated(db, wins, played={"City of Traitors": 1.0})
        self.assertIn("City of Traitors", names(build(db, pool + [city], ratings_, colors="WU")))
        self.assertNotIn("City of Traitors", names(build(db, pool + [city], ratings_, colors="WUR")))


if __name__ == "__main__":
    unittest.main()
