"""Builds Player.log text in Arena's format for tests (no real player data)."""

import json

USER = "TESTUSER0000"
HEAD = "[UnityCrossThreadLogger]12/21/2026 7:00:00 AM: "


class FakeLog:
    def __init__(self):
        self.lines = ["DETAILED LOGS: ENABLED\n"]
        self.gsid = 0
        self.ts = 1797840000000
        self.annotation = 0

    def text(self):
        return "".join(self.lines)

    def _gre(self, messages, queued=False):
        self.ts += 1000
        body = {"transactionId": "t", "timestamp": str(self.ts),
                "greToClientEvent": {"greToClientMessages": messages}}
        self.lines.append(HEAD + "Match to %s: GreToClientEvent\n" % USER)
        self.lines.append(json.dumps(body) + "\n")

    def courses(self, event, deck_id, deck_name, **record):
        course = {"InternalEventName": event, "CourseDeckSummary": {"DeckId": deck_id, "Name": deck_name},
                  "CourseDeck": {"MainDeck": []}, **record}
        self.lines.append("[UnityCrossThreadLogger]12/21/2026 1:00:00 PM\n")
        self.lines.append("<== EventGetCoursesV2(abc)\n")
        self.lines.append(json.dumps({"Courses": [course]}) + "\n")

    def active_matches(self, matches=(), hour="1:00:00 PM"):
        self.lines.append("[UnityCrossThreadLogger]12/21/2026 %s\n" % hour)
        self.lines.append("<== EventGetActiveMatches(abc)\n")
        self.lines.append(json.dumps({"MatchesV3": list(matches)}) + "\n")

    def disconnect(self, old="Playing"):
        self.lines.append('[UnityCrossThreadLogger]STATE CHANGED {"old":"%s","new":"Disconnected"}\n' % old)
        self.lines.append("GRE connection lost\n")
        self.lines.append("[ConnectionManager] Reconnecting to match. Attempt #1\n")

    def room(self, match_id, event, opponent, completed=None):
        info = {"gameRoomConfig": {"matchId": match_id, "reservedPlayers": [
            {"userId": USER, "playerName": "Me", "systemSeatId": 1, "eventId": event},
            {"userId": "OPP", "playerName": opponent, "systemSeatId": 2, "eventId": event}]},
            "stateType": "MatchGameRoomStateType_Playing"}
        if completed is not None:
            info["stateType"] = "MatchGameRoomStateType_MatchCompleted"
            info["finalMatchResult"] = {"resultList": completed}
        self.ts += 1000
        self.lines.append(HEAD + "Match to %s: MatchGameRoomStateChangedEvent\n" % USER)
        self.lines.append(json.dumps({"timestamp": str(self.ts), "matchGameRoomStateChangedEvent": {"gameRoomInfo": info}}) + "\n")

    def connect(self, deck, sideboard=()):
        self._gre([{"type": "GREMessageType_ConnectResp", "systemSeatIds": [1],
                    "connectResp": {"deckMessage": {"deckCards": deck, "sideboardCards": list(sideboard)}}}])

    def submit_deck(self, deck, sideboard):
        self.lines.append(HEAD + "%s to Match: ClientToGremessage\n" % USER)
        self.lines.append(json.dumps({"payload": {"type": "ClientMessageType_SubmitDeckResp", "submitDeckResp": {
            "deck": {"deckCards": deck, "sideboardCards": sideboard}}}}) + "\n")

    def state(self, game_info=None, turn=None, zones=None, objects=None, annotations=None,
              players=None, deleted=None, queued=False, gsid=None, undo_to=None):
        if gsid is None:
            self.gsid += 1
            gsid = self.gsid
        gs = {"type": "GameStateType_Diff", "gameStateId": gsid}
        if undo_to is not None:
            # Arena's Undo: a full state that rolls back to an earlier state id.
            gs.update(type="GameStateType_Full", update="GameStateUpdate_Undo", prevGameStateId=undo_to)
        if game_info:
            gs["gameInfo"] = game_info
        if turn:
            gs["turnInfo"] = turn
        if zones:
            gs["zones"] = zones
        if objects:
            gs["gameObjects"] = objects
        if annotations:
            gs["annotations"] = annotations
        if players:
            gs["players"] = players
        if deleted:
            gs["diffDeletedInstanceIds"] = deleted
        kind = "GREMessageType_QueuedGameStateMessage" if queued else "GREMessageType_GameStateMessage"
        self._gre([{"type": kind, "systemSeatIds": [1], "gameStateMessage": gs}])

    def mulligan_req(self):
        self._gre([{"type": "GREMessageType_MulliganReq", "systemSeatIds": [1], "mulliganReq": {}}])

    def mulligan_resp(self, keep):
        decision = "MulliganOption_AcceptHand" if keep else "MulliganOption_Mulligan"
        self.lines.append(HEAD + "%s to Match: ClientToGremessage\n" % USER)
        self.lines.append(json.dumps({"payload": {"type": "ClientMessageType_MulliganResp",
                                                  "mulliganResp": {"decision": decision}}}) + "\n")

    def summarized(self):
        self.lines.append(HEAD + "Match to %s: GreToClientEvent\n" % USER)
        self.lines.append("[Message summarized because one or more GameStateMessages exceeded the 50 GameObject or 50 Annotation limit.]\n")

    def zone_transfer(self, orig, new, src, dest, category):
        self.annotation += 2
        return [
            {"id": self.annotation - 1, "affectedIds": [orig], "type": ["AnnotationType_ObjectIdChanged"],
             "details": [{"key": "orig_id", "valueInt32": [orig]}, {"key": "new_id", "valueInt32": [new]}]},
            {"id": self.annotation, "affectedIds": [new], "type": ["AnnotationType_ZoneTransfer"],
             "details": [{"key": "zone_src", "valueInt32": [src]}, {"key": "zone_dest", "valueInt32": [dest]},
                         {"key": "category", "valueString": [category]}]},
        ]


def card(inst, grp, owner, zone):
    return {"instanceId": inst, "grpId": grp, "type": "GameObjectType_Card",
            "zoneId": zone, "ownerSeatId": owner, "controllerSeatId": owner}


# Zone ids used by the fixtures
HAND1, LIB1, HAND2, LIB2, BATTLEFIELD, STACK, GRAVE1 = 31, 32, 35, 36, 28, 27, 33
ZONES = [
    (HAND1, "ZoneType_Hand", 1), (LIB1, "ZoneType_Library", 1), (HAND2, "ZoneType_Hand", 2),
    (LIB2, "ZoneType_Library", 2), (BATTLEFIELD, "ZoneType_Battlefield", None),
    (STACK, "ZoneType_Stack", None), (GRAVE1, "ZoneType_Graveyard", 1),
]


def zones(members):
    out = []
    for zid, ztype, owner in ZONES:
        if zid in members:
            z = {"zoneId": zid, "type": ztype, "objectInstanceIds": members[zid]}
            if owner:
                z["ownerSeatId"] = owner
            out.append(z)
    return out
