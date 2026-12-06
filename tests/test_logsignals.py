"""TFT.log signals beyond purchases: the lobby's encounter and items seen in the player's hands.

Every line here is synthetic, written in the shape of the real client lines (timestamps, actor and
item names are made up; no account ids)."""

from __future__ import annotations

from cloudpeak.clientlog import ITEMS_NOTE, ClientLog, encounter_announcers, parse_line, resolve_encounter
from cloudpeak.models import SetData

ME = "5d0c6a3e-7f21-4b9e-9c42-0a1b2c3d4e5f"  # made up


def stamp(sec):
    return f"[2026.11.23-14.{sec // 60:02d}.{sec % 60:02d}:000][  1]"


def credentials(sec, game_id):
    return (f"{stamp(sec)}RGIOPRms: Received RMS message ID 'x' for resource 'lol-gsm-server/v1/gsm/game-update/IN_PROGRESS' "
            f"service 'gsm' payload '{{\"id\":{game_id},\"gameState\":\"IN_PROGRESS\",\"playerCredentials\":{{\"gameId\":{game_id},"
            f"\"queueId\":1090,\"puuid\":\"{ME}\",\"queueType\":\"NORMAL_TFT\",\"gameCreateDate\":1795440000000}}}}'")


def lobby(sec, state):
    return f"{stamp(sec)}TFT: [Standalone] TFTLobbySubsystem_1: Entering LobbyState[ETFTLobbyState::{state}]"


def encounter_vo(sec, vo, unit, actor=2147400001):
    return (f"{stamp(sec)}TFT: [Client] TFTAudioEventSubsystem: Event[MS_VO_{vo}_Encounter] Plays on "
            f"Actor[TFTCharacter_{actor} {{{unit}}}] with Interrupt Channel [AC_VO_Critical]")


def item_drop(sec, item, actor, onto, onto_actor):
    return (f"{stamp(sec)}TFT: [Client] TFTItemSubsystem: HandleDragDropPayloadDroppedOnViewModel "
            f"DroppedItem[TFTItem_{actor} {{{item}}}] ReceiverItem[TFTItem_{onto_actor} {{{onto}}}]")


def write_log(path, lines):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("".join(line + "\r\n" for line in lines))


TEAR, BELT, ROD = "DA_Component_TearOfTheGoddess", "DA_Component_GiantsBelt", "DA_Component_NeedlesslyLargeRod"


def test_encounter_and_item_lines_parse():
    ev = parse_line(encounter_vo(5, "Mel19", "DA_Mel19", 7))
    assert ev.kind == "encounter" and ev.data == {"unit": "DA_Mel19", "actor": "TFTCharacter_7", "vo": "Mel19"}
    ev = parse_line(item_drop(9, TEAR, 11, BELT, 12))
    assert ev.kind == "item_drop"
    assert ev.data == {"item": TEAR, "actor": "TFTItem_11", "onto": BELT, "onto_actor": "TFTItem_12"}
    # other VO and other item-subsystem lines are not signals
    assert parse_line(f"{stamp(1)}TFT: [Client] TFTAudioEventSubsystem: Event[A_VO_Mel19_Unlock_Cue] Plays on Actor[None]") is None
    assert parse_line(f"{stamp(1)}TFT: [Client] TFTTooltipSubsystem_1: Provider[TFTItemSubsystem] registered for ViewModel[X]") is None
    # the round subsystem's warning carries the same participant id all game long: not parsed as an opponent
    assert parse_line(f"{stamp(1)}TFT: Warning: [Client] TFTRoundSubsystem: NextOpponentDetermined skipped, "
                      "unresolved opponent ParticipantId[7]") is None


def test_ledger_keeps_the_encounter_and_the_items_seen(tmp_path):
    path = tmp_path / "TFT.log"
    write_log(path, [
        credentials(1, 900), lobby(2, "InGame"),
        encounter_vo(4, "Seraphine19", "DA_SeraphineIndie19"),
        encounter_vo(4, "Seraphine19", "DA_SeraphineIndie19"),  # the same line again: one encounter
        item_drop(60, TEAR, 11, TEAR, 11),  # dropped back onto itself: one Tear
        item_drop(70, TEAR, 11, TEAR, 13),  # a second Tear
        item_drop(70, TEAR, 11, TEAR, 13),  # the very same line read twice
        item_drop(80, ROD, 14, BELT, 15),
    ])
    log = ClientLog(path)
    log.poll()
    led = log.current.ledger({"DA_SeraphineIndie19": "DA_Seraphine19_Indie"})
    assert led["encounter"] == {"ts": led["encounter"]["ts"], "unit": "DA_Seraphine19_Indie", "raw": "DA_SeraphineIndie19"}
    assert led["items_seen"] == {BELT: 1, ROD: 1, TEAR: 2}
    assert led["items_note"] == ITEMS_NOTE
    kinds = [e["kind"] for e in led["events"]]
    assert kinds == ["encounter", "item_drop", "item_drop", "item_drop"]
    assert all("actors" not in e for e in led["events"])  # actor ids stay out of the saved ledger
    assert led["totals"] == {"bought": 0, "star2": 0, "star3": 0}  # purchases are untouched


def test_signals_outside_a_game_are_ignored(tmp_path):
    path = tmp_path / "TFT.log"
    write_log(path, [encounter_vo(1, "Mel19", "DA_Mel19"), item_drop(2, TEAR, 1, BELT, 2)])
    log = ClientLog(path)
    assert [e.kind for e in log.poll()] == ["encounter", "item_drop"]
    assert log.current is None


def _setdata():
    return SetData.from_dict({
        "set_key": "19",
        "champions": [
            {"id": "DA_Mel19", "names": {"zh_cn": "梅尔", "en_us": "Mel"}},
            {"id": "DA_Rakan19", "names": {"zh_cn": "洛", "en_us": "Rakan"}},
            {"id": "DA_Seraphine19_Indie", "names": {"zh_cn": "萨勒芬妮"}, "aliases": ["DA_SeraphineIndie19"]},
            {"id": "DA_Twin19", "names": {"zh_cn": "双子"}},
        ],
        "encounters": [
            {"id": "DA_19_GoldenGala", "names": {"zh_cn": "金金金之旅"}, "desc": {"zh_cn": "梅尔将本局游戏的所有强化符文都变为黄金阶。"}},
            {"id": "DA_19_PrismaticParty", "names": {"zh_cn": "彩彩彩之旅"}, "desc": {"zh_cn": "洛将本局游戏的所有强化符文都变为棱彩阶。"}},
            {"id": "DA_19_Superstar", "names": {"zh_cn": "超级巨星"}, "desc": {"zh_cn": "每2场战斗，获得你初始弈子的1个1星复制体。"}},
            {"id": "DA_19_A", "names": {"zh_cn": "甲"}, "desc": {"zh_cn": "双子给你一件装备。"}},
            {"id": "DA_19_B", "names": {"zh_cn": "乙"}, "desc": {"zh_cn": "双子给你两件装备。"}},
        ],
    })


def test_encounter_resolves_only_when_one_description_names_the_champion():
    sd = _setdata()
    assert encounter_announcers(sd) == {"DA_Mel19": ["DA_19_GoldenGala"], "DA_Rakan19": ["DA_19_PrismaticParty"],
                                        "DA_Twin19": ["DA_19_A", "DA_19_B"]}
    mel = resolve_encounter({"ts": 1.0, "unit": "DA_Mel19"}, sd)
    assert mel["id"] == "DA_19_GoldenGala" and mel["name"] == "金金金之旅" and mel["unit_name"] == "梅尔"
    assert mel["source"] == "log" and mel["confidence"] == "high"
    # a one-character name counts only where the description opens with it
    assert resolve_encounter({"unit": "DA_Rakan19"}, sd)["id"] == "DA_19_PrismaticParty"
    # named by no description (the client asset name resolves through the aliases)
    sera = resolve_encounter({"unit": "DA_SeraphineIndie19"}, sd)
    assert sera["id"] is None and sera["unit"] == "DA_Seraphine19_Indie" and sera["unit_name"] == "萨勒芬妮"
    assert sera["candidates"] == [] and sera["confidence"] == "none"
    # named by two: unresolved, both listed
    twin = resolve_encounter({"unit": "DA_Twin19"}, sd)
    assert twin["id"] is None and twin["candidates"] == ["DA_19_A", "DA_19_B"]
    assert resolve_encounter(None, sd) is None and resolve_encounter({"unit": None}, sd) is None
