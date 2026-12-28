"""Turns Player.log entries into game records, draft picks and live state.

Feed entries in log order to ``Tracker.process``. Finished games, draft picks and
rank updates are passed to the callbacks; ``Tracker.live()`` describes the game
or draft in progress.

What the log provides (Detailed Logs on):
- ``MatchGameRoomStateChangedEvent``: players, event, and the final match result.
- ``GreToClientEvent``: the game engine's messages. ``ConnectResp`` carries our
  seat and deck; ``GameStateMessage`` carries zones, objects, turn info and
  annotations (``ZoneTransfer`` with a category such as Draw, PlayLand, CastSpell;
  ``ObjectIdChanged`` when a card gets a new instance id as it changes zone).
- ``ClientToGremessage``: our own decisions (mulligan, deck submission).
- ``<== EventGetCoursesV2`` / ``EventSetDeckV3`` / ``EventJoin``: which deck is
  registered for which event.
- ``==> DeckUpsertDeckV3`` / ``EventSetDeckV3``: a deck's full list, logged when it is
  saved in the deck builder and when it is picked for a queue.
- ``STATE CHANGED``: the connection to the match. It ends up ``Disconnected`` after every
  finished match too; before the final result it means we were cut off.
- ``<== EventGetActiveMatches``: the matches we can go back to, asked at login and before
  each match. Arena logs no result for a match that ended without us, but the wins and
  losses in ``EventGetCoursesV2`` show how it counted.
"""

import json
import re
from collections import Counter
from datetime import datetime, timezone

from . import replay

# A header that is only a timestamp precedes "<== Response(id)" lines. These
# stamps are UTC; the "<time>: Match to <id>:" headers are local time, so only
# the first kind is used (GRE messages carry their own epoch timestamps).
UTC_HEADER = re.compile(r"^\[UnityCrossThreadLogger\](\d{1,2}/\d{1,2}/\d{4} \d{1,2}:\d{2}:\d{2} [AP]M)\s*$")
RESPONSE = re.compile(r"^<== (\w+)\(", re.M)
BEST_OF = {"MatchWinCondition_SingleElimination": 1, "MatchWinCondition_Best2of3": 3,
           "MatchWinCondition_Best3of5": 5}
CARD_OBJECTS = ("GameObjectType_Card", "GameObjectType_SplitCard")
DISCONNECTED = "Disconnected"  # our own reason for a game's end; Arena's start with ResultReason_


def _ts(obj):
    """Epoch seconds from a message's millisecond ``timestamp``, if any."""
    value = obj.get("timestamp")
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    if value > 10**15:  # .NET ticks
        return (value - 621355968000000000) / 10**7
    return value / 1000


def _decode(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _deck_counts(grp_ids):
    return dict(Counter(int(g) for g in grp_ids))


def _json_counts(counts):
    return {str(k): v for k, v in (counts or {}).items()}


def _listed_counts(items):
    out = Counter()
    for item in items or []:
        out[int(item["cardId"])] += int(item["quantity"])
    return dict(out)


def _course_deck(course):
    deck = course.get("CourseDeck") or {}
    main = _listed_counts(deck.get("MainDeck"))
    summary = course.get("CourseDeckSummary") or {}
    return {
        "deck_id": summary.get("DeckId"),
        "deck_name": summary.get("Name"),
        "main": main,
        # Arena leaves these out while they are 0.
        "wins": course.get("CurrentWins") or 0,
        "losses": course.get("CurrentLosses") or 0,
    }


def _opponent(match, seat):
    """(name, whether it is a bot) of the other player."""
    for player in match.get("players") or []:
        if player.get("systemSeatId") != seat:
            return player.get("playerName"), bool(player.get("isBotPlayer"))
    return None, False


class Game:
    def __init__(self, match_id, game_number, seat, deck, sideboard, registered=None):
        self.match_id = match_id
        self.game_number = game_number
        self.seat = seat
        self.deck = dict(deck or {})
        self.sideboard = dict(sideboard or {})
        # The deck the match was entered with; ``deck`` is this game's, after sideboarding.
        self.registered = registered or {"main": self.deck, "side": self.sideboard}
        self.best_of = None
        self.partial = False  # joined mid-game, so the opening is unknown
        self.recorder = replay.Recorder()
        self.super_format = None
        self.zones = {}  # zone id -> (type, owner)
        self.zone_members = {}  # zone id -> [instance ids]
        self.objects = {}  # instance id -> {grp, owner, zone, token}
        self.root = {}  # instance id -> first instance id of that card
        self.deleted = set()
        self.seen_gsids = set()
        self.seen_annotations = set()
        self.history = []  # one step per state: what it added, for Arena's Undo
        self.turn = 0
        self.active = None
        self.my_turns = 0
        self.opp_turns = 0
        self.started = False
        self.on_play = None
        self.mulligans = 0
        self.opp_mulligans = 0
        self.opening_hand = []
        self.mull_hands = []
        self.pending_hand = None
        self.drawn = []
        self.acquired = {}  # root -> my turn the card came to hand
        self.played = []
        self.opp_played = []
        self.opp_seen = {}  # grp -> first turn seen
        self.life = {}
        self.won = None
        self.reason = None
        self.finished = False
        self.start = None
        self.end = None

    @property
    def opp_seat(self):
        return None if self.seat is None else 3 - self.seat

    def rootof(self, inst):
        return self.root.get(inst, inst)

    def zone_type(self, zone_id):
        return self.zones.get(zone_id, (None, None))[0]

    def hand(self, seat):
        for zone_id, (ztype, owner) in self.zones.items():
            if ztype == "ZoneType_Hand" and owner == seat:
                return [
                    self.objects[i]["grp"]
                    for i in self.zone_members.get(zone_id, [])
                    if i in self.objects and self.objects[i]["grp"]
                ]
        return []

    def library_size(self, seat):
        for zone_id, (ztype, owner) in self.zones.items():
            if ztype == "ZoneType_Library" and owner == seat:
                return len(self.zone_members.get(zone_id, []))
        return None

    def out_of_library(self):
        """How many copies of each of our deck's cards have left the library.

        A card gets a new instance id each time it changes zone, so each card is
        followed through ObjectIdChanged to its newest id, and that id's zone
        decides. Cards that left face down (never shown to us) can't be counted.
        """
        grps, owners, latest = {}, {}, {}
        for inst, obj in self.objects.items():
            if obj["token"]:
                continue
            root = self.rootof(inst)
            owners[root] = obj["owner"]
            if obj["grp"]:
                grps[root] = obj["grp"]
        for inst in list(self.objects) + list(self.root):
            root = self.rootof(inst)
            if inst > latest.get(root, -1):
                latest[root] = inst
        zone_of = {i: z for z, ids in self.zone_members.items() for i in ids}
        out = Counter()
        for root, inst in latest.items():
            if owners.get(root) != self.seat or root not in grps:
                continue
            zone = zone_of.get(inst)
            if zone is None:
                if inst in self.deleted:
                    continue  # e.g. a mulliganed hand, shuffled back without a new id
                zone = self.objects.get(inst, {}).get("zone")
            if self.zone_type(zone) not in ("ZoneType_Library", "ZoneType_Sideboard"):
                out[grps[root]] += 1
        return out

    def remaining(self):
        out = self.out_of_library()
        return {grp: max(0, qty - out.get(grp, 0)) for grp, qty in self.deck.items()}

    def record(self):
        return {
            "match_id": self.match_id,
            "game_number": self.game_number,
            "super_format": self.super_format,
            "best_of": self.best_of,
            "partial": self.partial,
            "deck": _json_counts(self.deck),
            "sideboard": _json_counts(self.sideboard),
            "registered": {k: _json_counts(v) for k, v in self.registered.items()},
            "seat": self.seat,
            "on_play": self.on_play,
            "mulligans": self.mulligans,
            "opp_mulligans": self.opp_mulligans,
            "opening_hand": self.opening_hand,
            "mull_hands": self.mull_hands,
            "drawn": self.drawn,
            "played": self.played,
            "opp_played": self.opp_played,
            "opp_seen": [{"grp": g, "turn": t} for g, t in self.opp_seen.items()],
            "won": self.won,
            "reason": self.reason,
            "turns": self.turn,
            "my_turns": self.my_turns,
            "start": self.start,
            "end": self.end,
        }


class Tracker:
    def __init__(self, on_game=None, on_pick=None, on_rank=None, on_deck=None, on_match=None,
                 on_replay=None):
        self.on_game = on_game or (lambda record: None)
        self.on_pick = on_pick or (lambda pick: None)
        self.on_rank = on_rank or (lambda rank: None)
        self.on_deck = on_deck or (lambda deck: None)
        self.on_match = on_match or (lambda match_id, won: None)
        self.on_replay = on_replay or (lambda record, replay: None)
        self.courses = {}  # event name -> deck info
        self.match = None
        self.connect = {"seat": None, "deck": None, "sideboard": None, "registered": None}
        self.game = None
        self.dropped = None  # the match we were cut off from last; see _drop
        self.last_game = None
        self.draft = None
        self.draft_event = None  # of the last draft joined
        self.draft_events = {}  # draft id -> event, for drafts known from before
        self.rank = None
        self.detailed_logs = None
        self.now = None
        self.version = 0  # bumps on every change the UI might show

    def new_session(self):
        """Arena restarted: a game or draft left open in the old log is over."""
        self._drop()
        self.match = None
        self.game = None
        self.connect = {"seat": None, "deck": None, "sideboard": None, "registered": None}
        self._changed()

    # ---- entry routing -------------------------------------------------

    def process(self, entry):
        header = entry.header
        if header.startswith("DETAILED LOGS:"):
            self.detailed_logs = "ENABLED" in header
            self._changed()
            return
        m = UTC_HEADER.match(header)
        if m:
            try:
                stamp = datetime.strptime(m.group(1), "%m/%d/%Y %I:%M:%S %p")
                self.now = stamp.replace(tzinfo=timezone.utc).timestamp()
            except ValueError:
                pass
        if "GreToClientEvent" in header:
            obj = entry.json()
            if obj:
                self._time(obj)
                for msg in obj.get("greToClientEvent", {}).get("greToClientMessages", []):
                    self._gre(msg)
            elif self.game is not None and "[Message summarized" in "".join(entry.lines[:1]):
                self.game.recorder.note("gap")
        elif "ClientToGremessage" in header:
            obj = entry.json()
            if obj:
                self._client_to_gre(obj.get("payload") or {})
        elif "MatchGameRoomStateChangedEvent" in header:
            obj = entry.json()
            if obj:
                self._time(obj)
                self._room(obj.get("matchGameRoomStateChangedEvent", {}).get("gameRoomInfo", {}))
        elif "STATE CHANGED" in header:
            if (entry.json() or {}).get("new") == "Disconnected":
                self._drop()
        elif "Draft.Notify" in header:
            obj = entry.json()
            if obj:
                self._draft_pack(obj)
        elif "==> EventPlayerDraftMakePick" in header:
            obj = entry.json()
            request = _decode((obj or {}).get("request"))
            if request:
                self._draft_pick(request)
        elif "==> BotDraftDraftPick" in header:
            obj = entry.json()
            request = _decode((obj or {}).get("request"))
            if request and "PickInfo" in request:
                self._bot_pick(request["PickInfo"])
        elif "==> DeckUpsertDeckV3" in header or "==> EventSetDeckV3" in header:
            obj = entry.json()
            request = _decode((obj or {}).get("request"))
            if request:
                self._saved_deck(request)
        elif "==> EventJoin" in header:
            obj = entry.json()
            request = _decode((obj or {}).get("request"))
            if request and request.get("EventName"):
                self.draft_event = request["EventName"]
        elif entry.lines:
            resp = RESPONSE.match(entry.lines[0])
            if resp:
                self._response(resp.group(1), entry)

    def _time(self, obj):
        t = _ts(obj)
        if t:
            self.now = t

    def _changed(self):
        self.version += 1

    # ---- lost connections ----------------------------------------------

    def _drop(self):
        """We are cut off from the match in progress, if there is one: the connection failed or
        Arena closed. It is "cut" while Arena may still get back to it, "over" once Arena has no
        such match any more, and "settled" when we know, or can't know, how it counted."""
        match, game = self.match, self.game
        if match is None or match["results"] is not None:
            return
        if self.dropped is None or self.dropped["match"]["match_id"] != match["match_id"]:
            if game is not None and game.match_id != match["match_id"]:
                game = None  # cut off before the match's first game began
            self.dropped = {"match": match, "game": game, "at": self.now, "state": "cut", "won": None}
            self._changed()

    def _settle(self):
        """The dropped match is over: read its result off the event's record."""
        dropped, match, game = self.dropped, self.dropped["match"], self.dropped["game"]
        before, after = match["course"], self.courses.get(match["event_id"])
        won = None
        if before and after:
            won = {(1, 0): True, (0, 1): False}.get(
                (after["wins"] - before["wins"], after["losses"] - before["losses"]))
        dropped.update(state="settled", won=won)
        if match is self.match:
            self.match = self.game = None
        if won is not None:
            self.on_match(match["match_id"], won)
        if game is not None and game.started and not game.finished:
            self._save(game, match, won, DISCONNECTED, dropped["at"])
        self._changed()

    # ---- lobby responses ----------------------------------------------

    def _response(self, name, entry):
        if name not in ("EventGetCoursesV2", "EventSetDeckV3", "EventJoin",
                        "RankGetCombinedRankInfo", "BotDraftDraftStatus",
                        "BotDraftDraftPick", "DraftCompleteDraft", "EventGetCourses",
                        "EventSetDeck", "EventGetActiveMatches"):
            return
        obj = entry.json()
        if not obj:
            return
        if (obj.get("MatchesV3") == [] and self.dropped and self.dropped["state"] == "cut"
                and self.now > self.dropped["at"]):  # not from an older log that is read later
            self.dropped["state"] = "over"
        if "Courses" in obj:
            for course in obj["Courses"]:
                self._course(course)
            if self.dropped and self.dropped["state"] == "over":
                self._settle()
        elif "Course" in obj:
            self._course(obj["Course"])
        elif "InternalEventName" in obj:
            self._course(obj)
        if "limitedSeasonOrdinal" in obj or "constructedSeasonOrdinal" in obj:
            self.rank = obj
            self.on_rank(obj)
            self._changed()
        if obj.get("DraftStatus") == "PickNext":
            self._bot_pack(obj)
        if name in ("DraftCompleteDraft", "EventSetDeckV3") and self.draft is not None:
            self.draft["pack"] = None  # the draft is over; stop showing it live
            self._changed()

    def _course(self, course):
        event = course.get("InternalEventName")
        if not event:
            return
        info = _course_deck(course)
        if info["deck_name"] or info["main"]:
            self.courses[event] = info

    def _saved_deck(self, request):
        summary, deck = request.get("Summary") or {}, request.get("Deck") or {}
        main = _listed_counts(deck.get("MainDeck"))
        if not summary.get("DeckId") or not main:
            return
        attributes = {a.get("name"): a.get("value") for a in summary.get("Attributes") or []}
        self.on_deck({
            "deck_id": summary["DeckId"],
            "deck_name": summary.get("Name"),
            "format": attributes.get("Format"),
            "main": _json_counts(main),
            "side": _json_counts(_listed_counts(deck.get("Sideboard"))),
            "companion": _json_counts(_listed_counts(deck.get("Companions"))),
            "time": self.now,
        })
        self._changed()

    # ---- drafts --------------------------------------------------------

    def _ensure_draft(self, draft_id, event):
        if self.draft is None or self.draft["draft_id"] != draft_id:
            self.draft = {"draft_id": draft_id, "event": self.draft_events.get(draft_id) or event, "pack": None,
                          "pack_number": None, "pick_number": None, "picks": []}
        return self.draft

    def _draft_pack(self, obj):
        cards = [int(x) for x in str(obj.get("PackCards", "")).split(",") if x.strip()]
        draft = self._ensure_draft(obj.get("draftId"), self.draft_event)
        draft["pack"] = cards
        draft["pack_number"] = obj.get("SelfPack")
        draft["pick_number"] = obj.get("SelfPick")
        self._changed()

    def _draft_pick(self, req):
        draft = self._ensure_draft(req.get("DraftId"), self.draft_event)
        self._record_pick(draft, req.get("Pack"), req.get("Pick"), req.get("GrpIds") or [])

    def _bot_draft(self, event, pack, pick, status):
        """The bot draft a message belongs to. Bot drafts carry no draft id, so
        each one is named by when it started. The first status of a fresh draft
        is pack 1 pick 1, which also shows whether Arena counts from 0 or 1."""
        draft = self.draft
        current = (draft is not None and draft.get("base") is not None
                   and draft["event"] == event)
        # Only a status can start the next draft: a repeated pick request can't.
        if current and not (status and draft["picks"] and pack == pick == draft["base"]):
            return draft
        # A draft resumed mid-way after a restart can't show its numbering;
        # assume Arena counts from 0 then.
        base = pack if pack == pick and pack in (0, 1) else 0
        self.draft = self._ensure_draft("bot:%s:%s" % (event, self.now), event)
        self.draft["base"] = base
        return self.draft

    def _bot_pack(self, obj):
        pack, pick = int(obj.get("PackNumber", 0)), int(obj.get("PickNumber", 0))
        draft = self._bot_draft(obj.get("EventName"), pack, pick, status=True)
        draft["pack"] = [int(x) for x in obj.get("DraftPack") or []]
        draft["pack_number"] = pack - draft["base"] + 1
        draft["pick_number"] = pick - draft["base"] + 1
        self._changed()

    def _bot_pick(self, info):
        pack, pick = int(info.get("PackNumber", 0)), int(info.get("PickNumber", 0))
        draft = self._bot_draft(info.get("EventName"), pack, pick, status=False)
        ids = info.get("CardIds") or ([info["CardId"]] if info.get("CardId") is not None else [])
        self._record_pick(draft, pack - draft["base"] + 1, pick - draft["base"] + 1, ids)

    def _record_pick(self, draft, pack_number, pick_number, grp_ids):
        key = (pack_number, pick_number)
        if any((p["pack_number"], p["pick_number"]) == key for p in draft["picks"]):
            return  # Arena sometimes logs the same pick twice
        pack = draft["pack"] if (draft["pack_number"], draft["pick_number"]) == key else None
        if pack and not {int(g) for g in grp_ids} <= set(pack):
            return  # a double click sends the last pick's card again; the real pick follows
        pick = {
            "draft_id": draft["draft_id"],
            "event": draft["event"],
            "pack_number": pack_number,
            "pick_number": pick_number,
            "picked": [int(g) for g in grp_ids],
            "pack": pack or [],
            "time": self.now,
        }
        draft["picks"].append(pick)
        self.on_pick(pick)
        self._changed()

    # ---- match room ----------------------------------------------------

    def _new_match(self, match_id):
        # ConnectResp can arrive just before or just after the room's "Playing"
        # state, so a new match starts from the latest ConnectResp's seat and deck.
        self.match = {"match_id": match_id, "players": [], "event_id": None,
                      "deck_name": None, "deck_id": None, "course": None, "results": None,
                      "game_numbers": set(), "score": [], "opp_seen": {}, **self.connect}

    def _room(self, info):
        config = info.get("gameRoomConfig") or {}
        match_id = config.get("matchId")
        state = info.get("stateType")
        if match_id and (self.match is None or self.match["match_id"] not in (None, match_id)):
            self._new_match(match_id)
        elif match_id:
            self.match["match_id"] = match_id
        if self.match is None:
            return
        players = config.get("reservedPlayers") or []
        if players:
            self.match["players"] = players
            event = players[0].get("eventId")
            if event:
                self.match["event_id"] = event
                course = self.courses.get(event)
                if course:
                    self.match["course"] = course
                    self.match["deck_name"] = course["deck_name"]
                    self.match["deck_id"] = course["deck_id"]
        if state == "MatchGameRoomStateType_MatchCompleted":
            final = info.get("finalMatchResult") or {}
            self.match["results"] = final.get("resultList") or []
            if self.dropped and self.dropped["match"]["match_id"] == self.match["match_id"]:
                # Reconnected just to hear the result, perhaps after a restart.
                self.game = self.game or self.dropped["game"]
                self.match["seat"] = self.match["seat"] or self.dropped["match"]["seat"]
                self.dropped = None
            # A game we were in when the match ended without a game-over state
            # (e.g. the opponent left) still gets its result from the match.
            if self.game and not self.game.finished and self.game.started:
                games = [r for r in self.match["results"] if r.get("scope") == "MatchScope_Game"]
                if len(games) >= self.game.game_number:
                    self._finish(games[self.game.game_number - 1])
            for result in self.match["results"]:
                if result.get("scope") == "MatchScope_Match" and self.match["seat"]:
                    drawn = result.get("result") == "ResultType_Draw"
                    self.on_match(self.match["match_id"], None if drawn else
                                  result.get("winningTeamId") == self.match["seat"])
            self._changed()

    # ---- GRE -----------------------------------------------------------

    def _gre(self, msg):
        kind = msg.get("type")
        if kind == "GREMessageType_ConnectResp":
            seats = msg.get("systemSeatIds") or []
            deck = (msg.get("connectResp") or {}).get("deckMessage") or {}
            if seats:
                self.connect["seat"] = seats[0]
            if deck.get("deckCards"):
                self.connect["deck"] = _deck_counts(deck["deckCards"])
                self.connect["sideboard"] = _deck_counts(deck.get("sideboardCards") or [])
                # The companion is one of the sideboard cards; Arena logs which under this name.
                companion = deck.get("deckMessageFieldFour")
                self.connect["registered"] = {"main": self.connect["deck"],
                                              "side": self.connect["sideboard"],
                                              "companion": {companion: 1} if companion else {}}
            if self.match is not None and self.match["results"] is None:
                registered = self.match["registered"]
                self.match.update(self.connect)
                if self.match["game_numbers"]:
                    # A reconnect mid-match: the deck may be sideboarded by now.
                    self.match["registered"] = registered
        elif kind in ("GREMessageType_GameStateMessage", "GREMessageType_QueuedGameStateMessage"):
            # Queued states are not re-sent later; they carry their own game state ids.
            seats = msg.get("systemSeatIds") or []
            if seats and self.match is not None and self.match["seat"] is None:
                self.match["seat"] = seats[0]
            self._game_state(msg.get("gameStateMessage") or {})
        elif kind == "GREMessageType_MulliganReq":
            if self.game is not None and not self.game.started:
                self.game.pending_hand = self.game.hand(self.game.seat)

    def _client_to_gre(self, payload):
        kind = payload.get("type")
        if kind == "ClientMessageType_MulliganResp" and self.game is not None:
            decision = (payload.get("mulliganResp") or {}).get("decision")
            kept = decision == "MulliganOption_AcceptHand"
            hand = self.game.pending_hand
            if hand is None:
                hand = self.game.hand(self.game.seat)
            self.game.mull_hands.append({"hand": hand, "kept": kept})
            self.game.pending_hand = None
            self.game.recorder.note("keep" if kept else "mulligan", w="me", n=len(hand))
            if not kept:
                self.game.mulligans += 1
            self._changed()
        elif kind == "ClientMessageType_SubmitDeckResp" and self.match is not None:
            deck = (payload.get("submitDeckResp") or {}).get("deck") or {}
            if deck.get("deckCards"):
                self.connect["deck"] = _deck_counts(deck["deckCards"])
                self.connect["sideboard"] = _deck_counts(deck.get("sideboardCards") or [])
                self.match.update(deck=self.connect["deck"], sideboard=self.connect["sideboard"])

    def _game_state(self, gs):
        info = gs.get("gameInfo") or {}
        if info.get("matchID"):
            number = info.get("gameNumber") or 1
            game = self.game
            if game is None or game.match_id != info["matchID"] or game.game_number != number:
                if self.match is None or self.match["match_id"] not in (None, info["matchID"]):
                    self._new_match(info["matchID"])
                self.match["match_id"] = info["matchID"]
                if number in self.match["game_numbers"]:
                    # A reconnect replays a game we already finished.
                    if game is not None and game.game_number == number and game.finished:
                        return
                old = self.dropped and self.dropped["game"]
                if (old is not None and old.started and not old.finished
                        and (old.match_id, old.game_number) == (info["matchID"], number)
                        and (gs.get("gameStateId") or 0) > max(old.seen_gsids)):
                    self.game = old  # Arena restarted and rejoined the game it was in
                else:
                    self.game = Game(info["matchID"], number, self.match["seat"], self.match["deck"],
                                     self.match["sideboard"], self.match["registered"])
                    self.game.start = self.now
                self.match["game_numbers"].add(number)
                self._changed()
        game = self.game
        if game is None:
            return
        if self.dropped:  # back in it, or on to another match
            if (self.dropped["match"]["match_id"] != game.match_id and self.dropped["state"] != "settled"
                    and self.now > self.dropped["at"]):
                self._settle()
            self.dropped = None
            self._changed()
        if game.seat is None and self.match is not None:
            game.seat = self.match["seat"]
        if info.get("superFormat"):
            game.super_format = info["superFormat"]
        if info.get("matchWinCondition"):
            game.best_of = BEST_OF.get(info["matchWinCondition"])
        # Results of the match's games so far, oldest first; includes this game once it ends.
        results = [r for r in info.get("results") or [] if r.get("scope") == "MatchScope_Game"]
        if results and self.match is not None:
            self.match["score"] = [None if r.get("result") == "ResultType_Draw"
                                   else r.get("winningTeamId") == game.seat for r in results]

        gsid = gs.get("gameStateId")
        if gsid is not None:
            if gsid in game.seen_gsids:
                return
            game.seen_gsids.add(gsid)
        if gs.get("update") == "GameStateUpdate_Undo":
            self._undo(game, gs.get("prevGameStateId"))
        step = {"gsid": gsid, "insts": [], "annotations": []}

        for zone in gs.get("zones") or []:
            zid = zone.get("zoneId")
            game.zones[zid] = (zone.get("type"), zone.get("ownerSeatId"))
            members = zone.get("objectInstanceIds") or []
            game.zone_members[zid] = members
            for inst in members:
                if inst in game.objects:
                    game.objects[inst]["zone"] = zid

        for obj in gs.get("gameObjects") or []:
            if obj.get("type") not in CARD_OBJECTS:
                continue
            inst = obj.get("instanceId")
            grp = obj.get("grpId") or 0
            if inst not in game.objects:
                step["insts"].append(inst)
            game.objects[inst] = {
                "grp": grp,
                "owner": obj.get("ownerSeatId"),
                "zone": obj.get("zoneId"),
                "token": False,
            }
            if obj.get("ownerSeatId") == game.opp_seat and grp and game.started:
                game.opp_seen.setdefault(grp, game.opp_turns)
        for obj in gs.get("gameObjects") or []:
            if obj.get("type") == "GameObjectType_Token":
                game.objects[obj.get("instanceId")] = {
                    "grp": obj.get("grpId") or 0, "owner": obj.get("ownerSeatId"),
                    "zone": obj.get("zoneId"), "token": True,
                }

        game.deleted.update(gs.get("diffDeletedInstanceIds") or [])

        for player in gs.get("players") or []:
            seat = player.get("systemSeatNumber")
            if "lifeTotal" in player:
                game.life[seat] = player["lifeTotal"]
            if seat == game.opp_seat:
                game.opp_mulligans = max(game.opp_mulligans, player.get("mulliganCount", 0))

        turn_info = gs.get("turnInfo") or {}
        number = turn_info.get("turnNumber")
        if number and number != game.turn:
            game.turn = number
            game.active = turn_info.get("activePlayer")
            if game.active == game.seat:
                game.my_turns += 1
            else:
                game.opp_turns += 1
            if not game.started:
                game.started = True
                if number == 1:
                    game.on_play = game.active == game.seat
                    game.opening_hand = game.hand(game.seat)
                else:
                    game.partial = True
                for inst in self._hand_instances(game, game.seat):
                    game.acquired[game.rootof(inst)] = 1
                for inst, obj in game.objects.items():
                    if obj["owner"] == game.opp_seat and obj["grp"] and not obj["token"]:
                        game.opp_seen.setdefault(obj["grp"], 0)
            self._changed()

        fresh = []
        for ann in gs.get("annotations") or []:
            aid = ann.get("id")
            if aid is not None:
                if aid in game.seen_annotations:
                    continue
                game.seen_annotations.add(aid)
                step["annotations"].append(aid)
            fresh.append(ann)
            types = ann.get("type") or []
            details = {d.get("key"): (d.get("valueInt32") or d.get("valueString") or [])
                       for d in ann.get("details") or []}
            if "AnnotationType_ObjectIdChanged" in types:
                orig = (details.get("orig_id") or [None])[0]
                new = (details.get("new_id") or [None])[0]
                if orig is not None and new is not None:
                    game.root[new] = game.rootof(orig)
                    step["insts"].append(new)
            if "AnnotationType_ZoneTransfer" in types:
                category = (details.get("category") or [None])[0]
                for inst in ann.get("affectedIds") or []:
                    self._zone_transfer(game, inst, category, details)
                self._changed()

        step["counts"] = (len(game.played), len(game.drawn), len(game.opp_played))
        game.history.append(step)
        if not game.finished:
            frames = len(game.recorder.frames)
            game.recorder.add(game, gs, fresh)
            if len(game.recorder.frames) != frames:
                self._changed()

        if (info.get("stage") == "GameStage_GameOver" and not game.finished
                and len(results) >= game.game_number):
            self._finish(results[game.game_number - 1])

    def _undo(self, game, prev):
        """Arena took back an action (e.g. a spell not yet paid for): forget what
        the states after ``prev`` added. The full state that follows restores
        the zones."""
        if prev not in {step["gsid"] for step in game.history}:
            return
        while game.history[-1]["gsid"] != prev:
            step = game.history.pop()
            game.seen_gsids.discard(step["gsid"])
            game.seen_annotations.difference_update(step["annotations"])
            for inst in step["insts"]:
                game.objects.pop(inst, None)
                game.root.pop(inst, None)
        played, drawn, opp_played = game.history[-1]["counts"]
        del game.played[played:], game.drawn[drawn:], game.opp_played[opp_played:]
        game.recorder.undo(prev)
        self._changed()

    def _hand_instances(self, game, seat):
        for zone_id, (ztype, owner) in game.zones.items():
            if ztype == "ZoneType_Hand" and owner == seat:
                return list(game.zone_members.get(zone_id, []))
        return []

    def _zone_transfer(self, game, inst, category, details):
        obj = game.objects.get(inst)
        if obj is None or obj["token"]:
            return
        grp, owner = obj["grp"], obj["owner"]
        root = game.rootof(inst)
        dest = (details.get("zone_dest") or [None])[0]
        if owner == game.seat:
            if category == "Draw" and game.started:
                # A card drawn on the opponent's turn is first usable on our next one.
                turn = game.my_turns if game.active == game.seat else game.my_turns + 1
                game.drawn.append({"grp": grp, "turn": turn})
                game.acquired[root] = turn
            elif game.zone_type(dest) == "ZoneType_Hand" and root not in game.acquired:
                turn = game.my_turns if game.active == game.seat else game.my_turns + 1
                game.acquired[root] = max(turn, 1)
            if category in ("PlayLand", "CastSpell") and grp:
                turn = max(game.my_turns, 1)
                held = turn - game.acquired[root] if root in game.acquired else None
                game.played.append({"grp": grp, "turn": turn, "held": held,
                                    "kind": "land" if category == "PlayLand" else "spell"})
        elif owner == game.opp_seat and category in ("PlayLand", "CastSpell") and grp:
            game.opp_played.append({"grp": grp, "turn": max(game.opp_turns, 1),
                                    "kind": "land" if category == "PlayLand" else "spell"})
            game.opp_seen.setdefault(grp, game.opp_turns)

    def _finish(self, result):
        won = None if result.get("result") == "ResultType_Draw" else result.get("winningTeamId") == self.game.seat
        self._save(self.game, self.match or {}, won, result.get("reason"), self.now)

    def _save(self, game, match, won, reason, end):
        game.finished = True
        game.won, game.reason, game.end = won, reason, end
        record = game.record()
        record["event_id"] = match.get("event_id")
        record["deck_name"] = match.get("deck_name")
        record["deck_id"] = match.get("deck_id")
        record["opponent"], record["opponent_bot"] = _opponent(match, game.seat)
        self.last_game = record
        if match:
            for grp in game.opp_seen:
                match["opp_seen"].setdefault(grp, game.game_number)
        game.recorder.finish(game.won, game.reason)
        self.on_game(record)
        if game.recorder.frames:
            self.on_replay(record, game.recorder.data())
        self._changed()

    # ---- live view -----------------------------------------------------

    def live(self):
        game = self.game
        state = {"version": self.version, "detailed_logs": self.detailed_logs,
                 "rank": self.rank, "game": None, "draft": None, "between": None,
                 "dropped": None, "last_game": self.last_game}
        if self.draft and self.draft["pack"] is not None:
            state["draft"] = {k: self.draft[k] for k in
                              ("draft_id", "event", "pack", "pack_number", "pick_number", "picks")}
        if self.dropped:
            cut, cut_game = self.dropped["match"], self.dropped["game"]
            state["dropped"] = {"opponent": _opponent(cut, cut["seat"])[0],
                                "turn": cut_game and cut_game.turn, "at": self.dropped["at"],
                                "settled": self.dropped["state"] == "settled", "won": self.dropped["won"]}
        match = self.match or {}
        if (game is not None and game.finished and match.get("results") is None
                and (game.best_of or 1) > 1):
            # Between games of a match: what we need for sideboarding.
            state["between"] = {"match_id": game.match_id, "game_number": game.game_number,
                                "score": match.get("score"), "opp_seen": list(match["opp_seen"]),
                                "opponent": self.last_game["opponent"],
                                "opponent_bot": self.last_game["opponent_bot"],
                                "format": (game.super_format or "").replace("SuperFormat_", "")}
        if game is not None and not game.finished:
            opponent, bot = _opponent(match, game.seat)
            state["game"] = {
                "match_id": game.match_id,
                "game_number": game.game_number,
                "event_id": match.get("event_id"),
                "deck_name": match.get("deck_name"),
                "deck_id": match.get("deck_id"),
                "best_of": game.best_of,
                "score": match.get("score") or [],
                "registered": {k: _json_counts(v) for k, v in game.registered.items()},
                "match_opp_seen": list(match.get("opp_seen") or []),
                "opponent": opponent,
                "opponent_bot": bot,
                "format": (game.super_format or "").replace("SuperFormat_", ""),
                "started": game.started,
                "on_play": game.on_play,
                "turn": game.turn,
                "my_turns": game.my_turns,
                "my_turn_now": game.active == game.seat,
                "mulligans": game.mulligans,
                "opp_mulligans": game.opp_mulligans,
                "life": {"me": game.life.get(game.seat), "opp": game.life.get(game.opp_seat)},
                "library": game.library_size(game.seat),
                "opp_library": game.library_size(game.opp_seat),
                "hand": game.hand(game.seat),
                "remaining": {str(k): v for k, v in game.remaining().items()},
                "deck": {str(k): v for k, v in game.deck.items()},
                "opening_hand": game.opening_hand,
                "drawn": game.drawn,
                "played": game.played,
                "opp_played": game.opp_played,
                "opp_seen": [{"grp": g, "turn": t} for g, t in game.opp_seen.items()],
                "start": game.start,
            }
        return state

