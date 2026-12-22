"""Records a game as a list of frames that the dashboard can step through.

The tracker calls ``Recorder.add`` after it applies each game state, so a game can
be watched while it is still being played. A frame is a full picture of the table
(no deltas, so any frame can be shown on its own) plus what happened since the
frame before it:

  {"g": game state id, "t": turn, "a": "me"/"opp" (whose turn), "ph": phase,
   "me"/"opp": {"life", "lib", "n" (hand size), "hand", "bf", "gy", "ex", "cmd"},
   "stack": [...], "log": [...]}

A card is {"i": instance id, "g": GrpId} plus, when they apply: "x" tapped, "p"
power/toughness, "l" loyalty, "c" [[counter type, count]], "d" damage, "a" attacking,
"b" ids it blocks, "h" id it is attached to, "tok" token, "f" face down, "ab" an
ability on the stack (its "g" is the source card).

A log event is {"k": kind, "w": "me"/"opp", "g": GrpId, "n": amount, "to": target},
where a target is {"w": side} or {"g": GrpId}, and "z" is a destination zone.
"""

KEPT_OBJECTS = ("GameObjectType_Card", "GameObjectType_SplitCard", "GameObjectType_Token",
                "GameObjectType_Ability", "GameObjectType_Emblem")
SIDE_ZONES = {"ZoneType_Graveyard": "gy", "ZoneType_Exile": "ex", "ZoneType_Command": "cmd"}
FACE_DOWN = 3  # the GrpId Arena gives a card we may not look at
LOYALTY = 7
# Moves that say nothing the frame doesn't already show.
QUIET = ("Resolve", "nil")


def _detail(ann, key):
    for d in ann.get("details") or []:
        if d.get("key") == key:
            return (d.get("valueInt32") or d.get("valueString") or [None])[0]
    return None


class Recorder:
    def __init__(self):
        self.frames = []
        self.rev = 0  # changes when an Undo takes frames back
        self.objects = {}
        self.persistent = {}  # annotation id -> counter, attachment or target
        self.events = []  # since the last frame
        self.phase = ""

    def data(self):
        return {"rev": self.rev, "frames": self.frames}

    def note(self, kind, **fields):
        """Something that isn't in a game state, e.g. our mulligan decision."""
        self.events.append({"k": kind, **fields})

    def undo(self, prev):
        while self.frames and self.frames[-1]["g"] > prev:
            self.frames.pop()
        self.events = []
        self.rev += 1

    def finish(self, won, reason):
        if self.frames:
            self.frames.append({**self.frames[-1], "log": [{"k": "end", "won": won, "reason": reason}]})

    def add(self, game, gs, annotations):
        if game.seat is None:
            return
        if gs.get("type") == "GameStateType_Full":
            self.objects.clear()
            self.persistent.clear()
        turn_info = gs.get("turnInfo") or {}
        if turn_info.get("phase"):
            self.phase = (turn_info.get("step") or turn_info["phase"]).split("_")[-1]
        abilities = []
        for obj in gs.get("gameObjects") or []:
            if obj.get("type") in KEPT_OBJECTS:
                if obj["type"] == "GameObjectType_Ability" and obj["instanceId"] not in self.objects:
                    abilities.append(obj)
                self.objects[obj["instanceId"]] = obj
        for obj in abilities:
            if game.zone_type(obj.get("zoneId")) == "ZoneType_Stack":
                self.note("ability", w=self._side(game, obj.get("controllerSeatId")),
                          g=obj.get("objectSourceGrpId"))
        # A card gets a new id when it moves, and the new one may be hidden from us
        # (e.g. returned to the opponent's hand) though we saw what it was.
        was = {_detail(a, "new_id"): _detail(a, "orig_id") for a in annotations
               if "AnnotationType_ObjectIdChanged" in (a.get("type") or [])}
        for ann in annotations:
            self._event(game, ann, was)
        for aid in gs.get("diffDeletedPersistentAnnotationIds") or []:
            self.persistent.pop(aid, None)
        for ann in gs.get("persistentAnnotations") or []:
            types = ann.get("type") or []
            if "AnnotationType_TargetSpec" in types and ann["id"] not in self.persistent:
                source = self.objects.get(ann.get("affectorId"))
                for inst in ann.get("affectedIds") or []:
                    self.note("target", g=self._grp(source), to=self._target(game, inst))
            if {"AnnotationType_Counter", "AnnotationType_Attachment",
                    "AnnotationType_TargetSpec"} & set(types):
                self.persistent[ann["id"]] = ann

        table = self._table(game)
        if not self.frames and not (table["me"]["n"] or table["opp"]["n"]):
            return  # nothing to see until the hands are dealt
        self._combat(game, table)
        last = self.frames[-1] if self.frames else {}
        if not self.events and all(last.get(k) == v for k, v in table.items()):
            return
        self.frames.append({"g": gs.get("gameStateId") or 0, "ph": self.phase, **table, "log": self.events})
        self.events = []

    # ---- the table -------------------------------------------------------

    def _side(self, game, seat):
        return "me" if seat == game.seat else "opp"

    def _grp(self, obj):
        """The card an object looks like (a copy keeps its own GrpId but shows another's)."""
        if obj is None:
            return None
        if obj["type"] == "GameObjectType_Ability":
            return obj.get("objectSourceGrpId")
        return obj.get("overlayGrpId") or obj.get("grpId") or None

    def _target(self, game, inst):
        if inst in (1, 2):
            return {"w": self._side(game, inst)}
        return {"g": self._grp(self.objects.get(inst))}

    def _card(self, inst, on_table=False):
        obj = self.objects.get(inst)
        grp = self._grp(obj)
        if grp is None or grp == FACE_DOWN:
            card = {"i": inst, "g": None, "f": 1}
        else:
            card = {"i": inst, "g": grp}
        if obj is None:
            return card
        if obj["type"] == "GameObjectType_Token":
            card["tok"] = 1
        if obj["type"] == "GameObjectType_Ability":
            card["ab"] = 1
        if not on_table:
            return card
        if obj.get("isTapped"):
            card["x"] = 1
        if "power" in obj and "toughness" in obj:
            card["p"] = "%d/%d" % (obj["power"].get("value", 0), obj["toughness"].get("value", 0))
        if "loyalty" in obj:
            card["l"] = obj["loyalty"].get("value", 0)
        if obj.get("damage"):
            card["d"] = obj["damage"]
        if obj.get("attackState") == "AttackState_Attacking":
            card["a"] = 1
        if obj.get("blockState") == "BlockState_Blocking":
            card["b"] = (obj.get("blockInfo") or {}).get("attackerIds") or []
        return card

    def _table(self, game):
        table = {"t": game.turn, "a": self._side(game, game.active), "stack": []}
        for side, seat in (("me", game.seat), ("opp", game.opp_seat)):
            table[side] = {"life": game.life.get(seat), "lib": game.library_size(seat), "n": 0,
                           "hand": [], "bf": [], "gy": [], "ex": [], "cmd": []}
        for zone, (ztype, owner) in game.zones.items():
            members = game.zone_members.get(zone, [])
            if ztype == "ZoneType_Battlefield":
                for inst in members:
                    seat = self.objects.get(inst, {}).get("controllerSeatId")
                    if seat:
                        table[self._side(game, seat)]["bf"].append(self._card(inst, on_table=True))
            elif ztype == "ZoneType_Stack":
                for inst in members:
                    if inst in self.objects:
                        seat = self.objects[inst].get("controllerSeatId")
                        table["stack"].append({**self._card(inst), "w": self._side(game, seat)})
            elif ztype == "ZoneType_Hand":
                side = table[self._side(game, owner)]
                side["n"] = len(members)
                known = [self._card(i) for i in members]
                # Only the opponent's revealed cards are known; "n" covers the rest.
                side["hand"] = [c for c in known if c["g"]]
            elif ztype in SIDE_ZONES:
                for inst in members:
                    obj = self.objects.get(inst)
                    if obj is not None:
                        side = table[self._side(game, obj.get("ownerSeatId"))]
                        side[SIDE_ZONES[ztype]].append(self._card(inst))
        on_table = {c["i"]: c for side in ("me", "opp") for c in table[side]["bf"]}
        for ann in self.persistent.values():
            if "AnnotationType_Counter" in ann["type"]:
                kind = _detail(ann, "counter_type")
                for inst in ann.get("affectedIds") or []:
                    if inst in on_table and kind != LOYALTY:
                        on_table[inst].setdefault("c", []).append([kind, _detail(ann, "count") or 0])
            elif "AnnotationType_Attachment" in ann["type"]:
                host = (ann.get("affectedIds") or [None])[0]
                if ann.get("affectorId") in on_table and host in on_table:
                    on_table[ann["affectorId"]]["h"] = host
        return table

    # ---- what happened ---------------------------------------------------

    def _combat(self, game, table):
        """Attacks and blocks are object states, not annotations: report new ones."""
        last = self.frames[-1] if self.frames else None
        before = {c["i"]: c for side in ("me", "opp") for c in last[side]["bf"]} if last else {}
        for side in ("me", "opp"):
            attackers = [c["g"] for c in table[side]["bf"]
                         if "a" in c and "a" not in before.get(c["i"], {})]
            if attackers:
                self.note("attack", w=side, gs=attackers)
        for side in ("me", "opp"):
            for c in table[side]["bf"]:
                if "b" in c and "b" not in before.get(c["i"], {}):
                    for attacker in c["b"]:
                        self.note("block", w=side, g=c["g"], to=self._target(game, attacker))

    def _event(self, game, ann, was):
        types = ann.get("type") or []
        affected = ann.get("affectedIds") or []
        if "AnnotationType_ZoneTransfer" in types:
            category = _detail(ann, "category")
            if category in QUIET:
                return
            dest = _detail(ann, "zone_dest")
            for inst in affected:
                obj = self.objects.get(inst) or self.objects.get(was.get(inst))
                grp = self._grp(obj)
                if category == "Draw":
                    seat = game.zones.get(dest, (None, None))[1]
                elif category in ("CastSpell", "PlayLand"):
                    seat = (obj or {}).get("controllerSeatId")
                else:
                    seat = (obj or {}).get("ownerSeatId") or game.zones.get(dest, (None, None))[1]
                self._merge({"k": category, "w": self._side(game, seat),
                             "g": None if grp == FACE_DOWN else grp,
                             "z": (game.zone_type(dest) or "").replace("ZoneType_", "")})
        elif "AnnotationType_TokenCreated" in types:
            for inst in affected:
                obj = self.objects.get(inst)
                if obj is not None:
                    self._merge({"k": "token", "w": self._side(game, obj.get("controllerSeatId")),
                                 "g": self._grp(obj)})
        elif "AnnotationType_ModifiedLife" in types:
            for seat in affected:
                self.note("life", w=self._side(game, seat), n=_detail(ann, "life"))
        elif "AnnotationType_DamageDealt" in types:
            source = self._grp(self.objects.get(ann.get("affectorId")))
            for inst in affected:
                self.note("damage", g=source, n=_detail(ann, "damage"), to=self._target(game, inst))
        elif "AnnotationType_ControllerChanged" in types:
            for inst in affected:
                obj = self.objects.get(inst)
                if obj is not None:
                    self.note("control", w=self._side(game, obj.get("controllerSeatId")), g=self._grp(obj))

    def _merge(self, event):
        """'draws a card' three times in a row reads better as one event."""
        last = self.events[-1] if self.events else {}
        if {**last, "n": 0} == {**event, "n": 0}:
            last["n"] += 1
        else:
            self.events.append({**event, "n": 1})
