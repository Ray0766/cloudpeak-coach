"""The HUD's gold against the client log (cloudpeak.handgold): purchases it confirms, sales it shows, and the 上场
advice that follows. The games are synthetic (made-up ids and units), played through the real ``LiveMonitor``
(test_replaygame.LiveGame); each is replayed from what live recorded, and the replay must hold the same units."""

from dataclasses import replace

from cloudpeak import handgold as hg
from cloudpeak.perceive import HudState

from test_replaygame import P, Q, R, LiveGame, data, replay_of, units

SHOP = [Q[1], Q[2], Q[3], P[3], R[3]]  # what the HUD shows in the shop while nothing is rerolled


# ------------------------------------------------------------------ the rules


def test_the_sell_rule_and_the_rounds_whose_planning_can_hold_dropped_gold():
    # 1-star or 1-cost: all it cost; any other one gold less (patch V10.12)
    assert [hg.sell_value(c, 1) for c in (1, 2, 3, 4, 5)] == [1, 2, 3, 4, 5]
    assert [hg.sell_value(1, s) for s in (2, 3)] == [3, 9]
    assert [hg.sell_value(3, 2), hg.sell_value(2, 3), hg.sell_value(5, 2)] == [8, 17, 14]
    # the planning right after a PvE fight: 1-3, 1-4, 2-1 (after 1-2..1-4), then every x-1 after an x-7 from 3-1
    assert [s for s in ("1-2", "1-3", "1-4", "2-1", "2-2", "2-7", "3-1", "3-2", "4-1", "5-1") if hg.loot_round(s)] == [
        "1-3", "1-4", "2-1", "3-1", "4-1", "5-1"]


def test_the_watch_keeps_a_record_per_change_after_a_pause_and_every_few_seconds_while_nothing_changes():
    w = hg.GoldWatch()
    assert w.look(1, 100.0, "2-1", None) is None and w.records == []  # no gold read: nothing
    assert w.look(1, 100.0, "2-1", 10, 4)["since"] is None
    assert w.look(1, 101.0, "2-1", 10, 4) is None  # the same
    assert w.look(1, 102.0, "2-1", 9, 4) == {"at": 102.0, "stage": "2-1", "gold": 9, "level": 4, "since": 101.0, "rolled": None,
                                             "xp_gain": None}
    assert w.look(1, 103.0, "2-1", 9, 4) is None
    assert w.look(1, 107.5, "2-1", 9, 4)["since"] == 103.0  # a pause: the read after it is a record
    assert [w.look(1, t, "2-1", 9, 4) for t in (108.5, 109.5, 110.5, 111.5)] == [None] * 4
    assert w.look(1, 112.5, "2-1", 9, 4)["since"] == 111.5  # the heartbeat, 5 s after the last record
    assert w.look(2, 200.0, "1-2", 2, 1)["since"] is None and len(w.records) == 1  # another game starts afresh
    # what the shop and the XP bar showed between the read before and this one: a reroll, experience bought
    shop = ["DA_A", "DA_B", "DA_C", "DA_D", "DA_E"]
    w.look(2, 201.0, "1-2", 2, 1, shop=shop, xp=[2, 6])
    rec = w.look(2, 202.0, "1-2", 0, 1, shop=shop[2:] + shop[:2], xp=[2, 6])
    assert (rec["rolled"], rec["xp_gain"]) == (True, 0)
    rec = w.look(2, 203.0, "1-2", 1, 1, shop=[None, None, "DA_E", "DA_A", "DA_B"], xp=[6, 6])
    assert (rec["rolled"], rec["xp_gain"]) == (False, 4)  # one slot emptied by a purchase is no reroll
    rec = w.look(2, 204.0, "1-2", 2, 1, shop=[None] * 5, xp=None)  # the shop closed: cannot tell
    assert (rec["rolled"], rec["xp_gain"]) == (None, None)


# ------------------------------------------------------------------ through the live monitor


class Game(LiveGame):
    """``LiveGame`` with the HUD's gold read the way ``LiveMonitor._tick`` reads it, a look a second."""

    shop = list(SHOP)  # what the HUD's shop shows (a reroll: ``roll``)
    xp = [2, 10]  # the XP bar

    def look(self, gold, level=4, stage=None, wait=1.0):
        self.clock.tick(wait)
        stage = stage or (self.mon.last_hud.stage if self.mon.last_hud else None)
        self.mon.last_hud = replace(self.mon.last_hud or HudState(), stage=stage, gold=gold, level=level, shop=list(self.shop), xp=list(self.xp))
        self.mon._hud_at = self.clock()
        self.mon.gold_look(self.mon.last_hud, self.clock())

    def roll(self):
        """A reroll: every slot of the shop shows another unit."""
        self.shop = self.shop[1:] + self.shop[:1]

    def star_up(self, unit, star=2):
        """The log's star-up line: three pieces of ``unit`` merged."""
        self.actor += 1
        self.log(f"TFT: [Client] TFTAudioEventSubsystem: Trigger[Audio.Event.VO.Unit.StarUp.{star}Star] Actor[TFTCharacter_{self.actor} {{{unit}}}] "
                 f"Plays Event[A_VO_X_StarUp_Cue] with Interrupt Channel [AC_VO_Basic]")

    def buy_now(self, *ids, step=0.3):
        """Purchase lines ``step`` apart (the opening batch: five in 1.3 s)."""
        for unit in ids:
            self.actor += 1
            self.clock.tick(step)
            self.log(f"TFT: [Client] TFTAudioEventSubsystem: Trigger[Audio.Event.VO.Unit.Purchase] Actor[TFTCharacter_{self.actor} {{{unit}}}] "
                     "Plays Event[A_VO_X_Purchase_Cue] with Interrupt Channel [AC_VO_Action_Shop]")

    def settle(self):
        """The HUD read on, unchanged, while the log has time to name every purchase of those seconds
        (``handgold.CONFIRM_S``), then a publish."""
        hud = self.mon.last_hud
        for _ in range(int(hg.CONFIRM_S) + 2):
            self.look(hud.gold, hud.level, hud.stage)
        self.publish()

    def held(self):
        return self.mon.panel.last["held"]

    def fielding(self):
        return self.mon.hub.snapshot()[1]["comps"]["fielding"] or {}

    def timeline(self, kind):
        import json

        return [r for r in (json.loads(x) for x in self.mon.timeline.path.read_text(encoding="utf-8").splitlines()) if r["type"] == kind]


BOARD = units(P[0], P[1], P[2])  # costs 1, 2, 3
SOLO = units(P[1], P[2])  # costs 2, 3: no piece of it sells for 1 (nor do two)


def start(tmp_path, monkeypatch, stage="2-6", gold=10, level=4, board=BOARD):
    """A game at the planning of ``stage``: its write made (my board ``board``), the HUD read."""
    game = Game(tmp_path, monkeypatch, data())
    game.begin()
    game.write(None, [], blank=True)
    game.fight()  # the planning phase begins (the log's phase after a fight)
    game.write(stage, board)
    game.decide(stage, gold=gold, level=level, hp=80)
    game.look(gold, level)
    return game


def replay_ids(game):
    """The units the replay counted as maybe on the bench at each write, and the unsure ones."""
    builds = replay_of(game)[1]["builds"]
    return [(b["judged"]["off_board_ids"], b["judged"]["unsure"]) for b in builds if b.get("judged")]


def test_a_unit_bought_and_sold_in_the_same_round_is_not_offered_for_the_board_the_round_after(tmp_path, monkeypatch):
    """The game of 2026-11-30: Elise bought at 2-6 ten seconds after the write and sold again; at 2-7, before the next
    write, the HUD showed level 5 with four units on the board and the strip said 「换上 伊莉丝」."""
    game = start(tmp_path, monkeypatch, board=SOLO)
    game.look(10)
    game.buy(R[0])  # a 1-cost: 10 -> 9
    game.look(9)
    game.look(9)
    game.look(10)  # sold again: +1, its sell value, and nothing else in hand sells for 1 (no reroll, no XP bought)
    game.settle()
    held = game.held()
    assert not held.maybe(R[0]) and R[0] not in held.off_board()
    sale = game.timeline("sale")
    assert [(s["units"], s["sold"], s["sure"], s["gold_before"], s["gold_after"], s["value"], s["stage"]) for s in sale] == [
        ([R[0]], [[R[0], 1, False]], True, 9, 10, 1, "2-6")]
    # the next round's planning before its write: more slots than units on the board
    game.fight()
    game.decide("2-7", gold=15, level=5, hp=80)
    game.publish()
    f = game.fielding()
    assert R[0] not in {u["id"] for u in f["up"] + f["field"] + f["bench"]}
    live = [(sorted(game.held().off_board()), sorted(game.held().unsure))]
    game.write("2-7", SOLO)
    live.append((sorted(game.held().off_board()), sorted(game.held().unsure)))
    game.leave()
    assert replay_ids(game)[-1] == (live[-1][0], live[-1][1]) == ([], [])


def test_the_same_round_without_the_sale_still_offers_the_unit(tmp_path, monkeypatch):
    game = start(tmp_path, monkeypatch)
    game.buy(R[0])
    game.look(9)
    game.settle()
    assert game.held().maybe(R[0]) and game.timeline("sale") == []
    game.fight()
    game.decide("2-7", gold=15, level=5, hp=80)
    game.publish()
    assert R[0] in {u["id"] for u in game.fielding()["up"]}  # 换上: on the bench by all the gold says


def test_two_of_a_kind_bought_and_one_sold_leaves_the_other_in_hand(tmp_path, monkeypatch):
    game = start(tmp_path, monkeypatch, board=SOLO)
    game.buy(R[0])
    game.look(9)
    game.buy(R[0])
    game.look(8)
    game.look(9)  # one sold
    game.settle()
    assert game.held().maybe(R[0])
    assert [(s["units"], s["sure"]) for s in game.timeline("sale")] == [([R[0]], True)]
    game.look(10)  # and the other: nothing of it left
    game.settle()
    assert not game.held().maybe(R[0])
    game.write("2-7", SOLO)
    live = (game.held().off_board(), sorted(game.held().unsure))
    game.leave()
    assert replay_ids(game)[-1] == live


def test_a_unit_on_the_board_at_the_write_sold_in_the_planning_after_it_leaves_the_holdings(tmp_path, monkeypatch):
    game = start(tmp_path, monkeypatch, board=SOLO)
    game.look(10)  # (the first two reads of a planning may show its income: ``test_a_rise_as_a_planning_begins...``)
    game.look(13)  # +3: only P2 (a 3-cost on my board) sells for it, P1 (2) with nothing else does not
    game.settle()
    held = game.held()
    assert held.sold == ((P[2], 1),) and not held.on_board(P[2]) and not held.maybe(P[2])
    f = game.fielding()
    assert P[2] not in {u["id"] for u in f["field"] + f["bench"] + f["up"]}
    assert [(s["units"], s["sure"], s["value"]) for s in game.timeline("sale")] == [([P[2]], True, 3)]


def test_a_rise_two_units_sell_for_marks_both_unsure_and_takes_neither_out(tmp_path, monkeypatch):
    game = start(tmp_path, monkeypatch)
    game.buy(Q[0])  # 1-cost
    game.clock.tick(0.4)
    game.buy(R[0])  # 1-cost, in the same batch
    game.look(8)
    game.look(9)  # +1: Q0 or R0 (P0 on the board sells for 1 too, held longer)
    game.settle()
    held = game.held()
    assert held.maybe(Q[0]) and held.maybe(R[0]) and held.unsure == {Q[0], R[0], P[0]}  # P0 on the board stays on it
    sale = game.timeline("sale")
    assert len(sale) == 1 and not sale[0]["sure"] and sale[0]["sold"] == [] and {Q[0], R[0]} <= set(sale[0]["units"])
    assert sale[0]["why"] == "ambiguous"
    game.fight()
    game.decide("2-7", gold=15, level=6, hp=80)
    game.publish()
    up = {u["id"]: u for u in game.fielding()["up"]}
    assert up and all(u["unsure"] and hg.NOTE_UNSURE in u["reason"] for u in up.values())


def test_a_rise_in_the_planning_after_a_pve_round_marks_the_unit_unsure_only(tmp_path, monkeypatch):
    """2-1 follows the 1-4 PvE round: its loot (gold) may be picked up now, the gold cannot tell it from a sale."""
    game = start(tmp_path, monkeypatch, stage="2-1", board=SOLO)
    game.buy(R[0])
    game.look(9)
    game.look(10)
    game.settle()
    held = game.held()
    assert held.maybe(R[0]) and R[0] in held.unsure
    assert [(s["units"], s["sold"], s["sure"], s["why"]) for s in game.timeline("sale")] == [([R[0]], [], False, "loot")]


def test_a_rise_with_a_level_up_or_across_an_offer_is_not_a_sale(tmp_path, monkeypatch):
    game = start(tmp_path, monkeypatch)
    game.buy(R[0])
    game.look(9)
    game.look(32, level=9)  # 后期专家: 27 gold on reaching level 9 (the experience bought: -4)
    game.look(33, level=9, wait=6.0)  # an augment offer: no HUD read for 6 s, and a pick's gold after it
    game.settle()
    assert game.held().maybe(R[0]) and game.timeline("sale") == []


def test_a_purchase_the_gold_does_not_confirm_is_not_offered_for_the_board(tmp_path, monkeypatch):
    game = start(tmp_path, monkeypatch)
    game.buy(R[0])  # the log names it, the gold read every second does not move
    for _ in range(7):
        game.look(10)
    game.settle()
    checks = game.mon.panel.last["gold"]["checks"]
    assert [(c["unit"], c["status"]) for c in checks] == [(R[0], "unconfirmed")]
    assert not game.held().maybe(R[0])
    assert game.mon.match.ledger["units"][R[0]]["bought"] == 1  # still in the ledger
    # not read at all around it (the game not on screen): the gold cannot tell, it counts as before
    game.buy(R[1])
    game.clock.tick(12)
    game.look(10)
    game.settle()
    assert [(c["unit"], c["status"]) for c in game.mon.panel.last["gold"]["checks"]][-1] == (R[1], "unread")
    assert game.held().maybe(R[1])
    game.write("2-7", BOARD)
    live = (game.held().off_board(), sorted(game.held().unsure))
    game.leave()
    assert replay_ids(game)[-1] == live == ([R[1]], [])


def test_the_opening_batch_is_a_purchase_the_gold_confirms(tmp_path, monkeypatch):
    """The game of 2026-11-30 at 1-3: five purchase lines in 1.3 s, gold 5 -> 0, the five on the bench at 1-4 (frames)."""
    game = start(tmp_path, monkeypatch, stage="1-3", gold=3, level=2)
    game.look(3, level=2)
    game.buy_now(P[0], Q[0], R[0])
    game.look(1, level=2)
    game.look(0, level=2)
    game.settle()
    checks = game.mon.panel.last["gold"]["checks"]
    assert [c["status"] for c in checks] == ["confirmed"] * 3
    assert {Q[0], R[0]} <= set(game.held().off_board())


def test_a_purchase_whose_drop_a_sale_in_the_same_second_took_up_still_counts(tmp_path, monkeypatch):
    """Sell P2 (+3) and buy R1 (-2) between two reads: 10 -> 11. The gold never fell by R1's cost, but it rose in
    those seconds: it cannot tell, the purchase counts as before (not "unconfirmed")."""
    game = start(tmp_path, monkeypatch)
    for _ in range(3):
        game.look(10)
    game.buy(R[1])
    game.look(11, wait=0.2)
    game.settle()
    assert [(c["unit"], c["status"]) for c in game.mon.panel.last["gold"]["checks"]] == [(R[1], "unread")]
    assert game.held().maybe(R[1])


def test_a_single_read_of_a_lower_number_and_back_is_a_misread_not_a_sale(tmp_path, monkeypatch):
    """18 read as 10 for one look, then 18 again; P2 a 2-star 3-cost on the board (sells for 8): neither 18 -> 10 nor
    10 -> 18 is judged, as 18 -> 26 -> 18 was not."""
    game = Game(tmp_path, monkeypatch, data())
    game.begin()
    game.write(None, [], blank=True)
    game.fight()
    game.write("2-6", units(P[0], P[1]) + units(P[2], star=2))
    game.decide("2-6", gold=18, level=4, hp=80)
    for g in (18, 18, 18, 10, 18, 18, 26, 18, 18):
        game.look(g)
    game.settle()
    assert game.mon.panel.last["gold"]["rises"] == [] and game.held().sold == () and game.held().on_board(P[2])


# ------------------------------------------------------------------ sold for sure only when every way to explain the rise sells it


def sold_of(game):
    return [r["sold"] for r in game.mon.panel.last["gold"]["rises"]]


def test_a_unit_bought_and_another_of_its_cost_on_the_board_sold_takes_neither_out(tmp_path, monkeypatch):
    """The common upgrade: buy R1 (2-cost), then sell P1 (2-cost on the board): +2 is either of them."""
    game = start(tmp_path, monkeypatch)
    game.look(10)
    game.buy(R[1])
    for _ in range(5):
        game.look(8)
    game.look(10)
    game.settle()
    held = game.held()
    assert sold_of(game) == [[]] and held.maybe(R[1]) and held.on_board(P[1]) and {R[1], P[1]} <= held.unsure


def test_a_reroll_in_the_same_second_as_a_sale_is_another_way_to_explain_the_rise(tmp_path, monkeypatch):
    """Sell P2 (+3) and reroll (-2) between two reads: 10 -> 11; the shop shows the reroll. +1 is not P0's sale."""
    game = start(tmp_path, monkeypatch)
    for _ in range(3):
        game.look(10)
    game.roll()
    game.look(11)
    game.settle()
    held = game.held()
    assert sold_of(game) == [[]] and held.on_board(P[0]) and held.on_board(P[2]) and P[2] in held.unsure
    # the shop the same: no reroll, +1 is P0 (the only piece that sells for 1)
    game2 = start(tmp_path / "b", monkeypatch)
    for _ in range(3):
        game2.look(10)
    game2.look(11)
    game2.settle()
    assert sold_of(game2) == [[[P[0], 1, True]]] and game2.held().sold == ((P[0], 1),)


def test_two_units_sold_in_one_second_are_another_way_to_explain_the_rise(tmp_path, monkeypatch):
    """Sell P0 (1-cost on the board) and R0 (1-cost bought) at once: +2, as P1 (2-cost on the board) alone."""
    game = start(tmp_path, monkeypatch)
    game.look(10)
    game.buy(R[0])
    for _ in range(8):
        game.look(9)
    game.look(11)
    game.settle()
    held = game.held()
    assert sold_of(game) == [[]] and held.on_board(P[1]) and held.maybe(R[0]) and {P[0], P[1], R[0]} <= held.unsure


def test_three_bought_and_merged_sell_as_the_two_star_they_made(tmp_path, monkeypatch):
    """Three R0 bought, the log's star-up merges them; the 2-star sold: +3, its value - as P2 (3-cost on the board)."""
    game = start(tmp_path, monkeypatch, board=units(P[1], P[2]))
    game.look(10)
    for g in (9, 8, 7):
        game.buy(R[0])
        game.look(g)
    game.star_up(R[0])
    for _ in range(6):
        game.look(7)
    game.look(10)
    game.settle()
    held = game.held()
    assert sold_of(game) == [[]] and held.on_board(P[2]) and {R[0], P[2]} <= held.unsure
    # without the 3-cost on the board, the 2-star is the only way: sold
    game2 = start(tmp_path / "b", monkeypatch, board=units(P[1]))
    game2.look(10)
    for g in (9, 8, 7):
        game2.buy(R[0])
        game2.look(g)
    game2.star_up(R[0])
    for _ in range(6):
        game2.look(7)
    game2.look(10)
    game2.settle()
    assert sold_of(game2) == [[[R[0], 2, False]]] and not game2.held().maybe(R[0])


def test_a_sale_and_a_purchase_in_one_second_name_no_unit_for_sure(tmp_path, monkeypatch):
    """Sell P2 (+3) and buy R1 (-2) between two reads: 10 -> 11. The purchase may have shown there or not: +1 (P0)
    or +3 (P2, or P0 and P1) - nothing for sure, the purchase in hand."""
    game = start(tmp_path, monkeypatch)
    for _ in range(3):
        game.look(10)
    game.buy(R[1])
    game.look(11, wait=0.2)
    game.settle()
    held = game.held()
    assert sold_of(game) == [[]] and held.sold == () and held.maybe(R[1]) and {P[0], P[2]} <= held.unsure


def test_a_unit_bought_rounds_ago_and_maybe_still_on_the_bench_is_another_way_to_explain_the_rise(tmp_path, monkeypatch):
    """R0 bought rounds ago (not counted as in hand now, but maybe on the bench): the +1 after Q0 is bought may be
    the sale of either."""
    game = Game(tmp_path, monkeypatch, data())
    game.begin()
    game.write(None, [], blank=True)
    game.fight()
    game.buy(R[0])
    game.write("2-2", SOLO)
    game.fight()
    game.write("2-3", SOLO)
    game.fight()
    game.write("2-5", SOLO)
    game.decide("2-5", gold=10, level=4, hp=80)
    game.look(10)
    game.buy(Q[0])
    game.look(9)
    game.look(9)
    game.look(10)
    game.settle()
    held = game.held()
    assert sold_of(game) == [[]] and held.maybe(Q[0]) and {Q[0], R[0]} <= held.unsure


# ------------------------------------------------------------------ the fight, and the start of a planning


PHASE = "TFT: [Client] TFTPerformanceSubsystem_1: Scheduled phase garbage collection - time since last GC start: [20.0] / Phase[ETFTPhaseType::{}]"


def depart(game, board):
    """The planning ends: the log's PlanningDeparture and, in the same instant, the write of the end-of-game file
    (every write of the game of 2026-11-30 but the last few came within 0.01 s of one); the monitor sees it at once."""
    game.clock.tick(0.5)
    game.log(PHASE.format("PlanningDeparture"))
    game.put(board)
    game.clock.tick(0.5)
    game.publish()


def test_a_unit_bought_and_sold_in_the_fight_after_the_write_is_judged_on_the_bench_alone(tmp_path, monkeypatch):
    """The game of 2026-11-30 in its real order: the write of 2-6 as its fight began, Elise bought 9 s into the fight,
    sold before the next planning. In the fight the board cannot be sold, so P0 (1-cost on the board) is no way to
    explain the +1 - but the PvP win's gold (+1, when it lands is not known) is: Elise is maybe sold, not for sure."""
    game = start(tmp_path, monkeypatch)
    game.look(10)
    depart(game, BOARD)
    for _ in range(8):
        game.look(10)
    game.buy(R[0])
    game.look(9)
    game.look(9)
    game.look(10)
    for _ in range(8):
        game.look(10)
    rise = game.mon.panel.last["gold"]["rises"]
    game.settle()
    rise = game.mon.panel.last["gold"]["rises"]
    assert [(r["phase"], r["units"], r["sold"], r["why"]) for r in rise] == [("combat", [R[0]], [], "ambiguous")]
    game.log(PHASE.format("CombatDeparture"))
    game.decide("2-7", gold=15, level=5, hp=80)
    game.look(15, level=5, stage="2-7")
    game.settle()
    up = {u["id"]: u for u in game.fielding()["up"]}
    assert up[R[0]]["unsure"] and hg.NOTE_UNSURE in up[R[0]]["reason"]


def test_a_two_cost_bought_and_sold_in_a_fight_is_sold_for_sure_the_board_is_no_way(tmp_path, monkeypatch):
    """R1 (2-cost) bought and sold in the fight of 2-6: +2 - P1 (2-cost) is on the board, which cannot be sold in a
    fight, and the win's +1 leaves 1, which nothing in hand sells for: R1 sold, not offered at 2-7."""
    game = start(tmp_path, monkeypatch, board=SOLO)
    game.look(10)
    depart(game, SOLO)
    for _ in range(3):
        game.look(10)
    game.buy(R[1])
    game.look(8)
    game.look(8)
    game.look(10)
    game.settle()
    rise = game.mon.panel.last["gold"]["rises"]
    assert [(r["phase"], r["sold"], r["sure"]) for r in rise] == [("combat", [[R[1], 1, False]], True)]
    game.log(PHASE.format("CombatDeparture"))
    game.decide("2-7", gold=15, level=5, hp=80)
    game.look(15, level=5, stage="2-7")
    game.settle()
    assert R[1] not in {u["id"] for u in game.fielding()["up"]} and not game.held().maybe(R[1])
    depart(game, SOLO)
    live = (game.held().off_board(), sorted(game.held().unsure))
    game.leave()
    assert replay_ids(game)[-1] == live


def test_a_rise_as_a_planning_begins_is_the_income_maybe(tmp_path, monkeypatch):
    """The log's planning has begun and the HUD still shows the stage before, or has just shown the new one: the
    income may land in any of those reads (not measured), so +5 there takes nothing out - even when P1 and P2
    (2 + 3) are the only way to sell for it. Later in the planning the same rise is a sale."""
    game = start(tmp_path, monkeypatch, board=SOLO)
    game.look(10)
    depart(game, SOLO)
    game.look(10)
    game.clock.tick(30)
    game.log(PHASE.format("CombatDeparture"))
    game.look(10)  # still "2-6"
    game.look(15)  # the income, before the new stage shows
    game.look(15, stage="2-7")
    game.look(20, stage="2-7")  # one read after the new stage: still maybe the income
    game.look(20, stage="2-7")
    game.settle()
    rises = game.mon.panel.last["gold"]["rises"]
    assert [(r["before"], r["after"], r["sold"], r["why"]) for r in rises] == [(10, 15, [], "round_start"), (15, 20, [], "round_start")]
    assert game.held().on_board(P[1]) and game.held().on_board(P[2])
    game.look(25, stage="2-7")  # later on: P1 and P2 sold
    game.settle()
    assert [r["sold"] for r in game.mon.panel.last["gold"]["rises"]][-1] == [[P[1], 1, True], [P[2], 1, True]]


def test_with_an_augment_that_brings_gold_in_the_round_picked_a_rise_is_only_a_maybe(tmp_path, monkeypatch):
    """弑君突刺 (DA_Kingslayer: gold after a PvP win) picked: the +1 after R0 is bought may be its gold - R0 stays,
    marked; the same game without it sells R0 for sure (the first test)."""
    game = start(tmp_path, monkeypatch, board=SOLO)
    game.mon.augment_picks.pick(game.game_id, "2-1", "DA_Kingslayer", "screen", ts=game.clock())
    game.look(10)
    game.buy(R[0])
    game.look(9)
    game.look(9)
    game.look(10)
    game.settle()
    rises = game.mon.panel.last["gold"]["rises"]
    assert [(r["flags"], r["sold"], r["why"]) for r in rises] == [(["augment"], [], "augment")]
    assert game.held().maybe(R[0]) and R[0] in game.held().unsure
    game.write("2-7", SOLO)
    live = (game.held().off_board(), sorted(game.held().unsure))
    game.leave()
    assert replay_ids(game)[-1] == live


def test_free_rerolls_and_free_experience_widen_the_ways():
    """A rise with a reroll the shop shows: with 四分之三拍 (free rerolls) picked it may have cost nothing; the XP bar
    gaining 4 with 遥遥领先 (XP after PvP fights) picked may not be bought."""
    rec = [{"at": 100.0, "stage": "2-6", "gold": 10, "level": 4, "since": None, "rolled": None, "xp_gain": None},
           {"at": 101.0, "stage": "2-6", "gold": 11, "level": 4, "since": 100.5, "rolled": True, "xp_gain": 4}]
    events = [{"ts": 90.0, "kind": "phase", "phase": "CombatDeparture"}]
    plain = hg.gold_rises(rec, events, [], 200.0)
    assert [(r["rolls"], r["xp"], r["flags"]) for r in plain] == [([1, 2, 3], [1], [])]
    picks = [{"id": "DA_ThreeFourTime", "stage": "2-1"}, {"id": "DA_GoingLong", "stage": "2-5"}]
    free = hg.gold_rises(rec, events, [], 200.0, picks)
    assert [(r["rolls"], r["xp"], r["flags"]) for r in free] == [([0, 1, 2, 3], [0, 1], [])]
    assert [r["flags"] for r in hg.gold_rises(rec, events, [], 200.0, [{"id": "DA_Kingslayer", "stage": "2-6"}])] == [["augment"]]
    assert [r["flags"] for r in hg.gold_rises(rec, events, [], 200.0, [{"id": "DA_Kingslayer", "stage": "3-2"}])] == [[]]  # not yet


def test_a_rise_judged_otherwise_by_a_later_build_is_written_again(tmp_path, monkeypatch):
    """The timeline keeps each judgement of a rise once; a later build that judges it otherwise (here: the panel's
    last word changed) writes it again, so the review sees what the page showed."""
    game = start(tmp_path, monkeypatch, board=SOLO)
    row = {"at": 1.0, "since": 0.5, "stage": "2-6", "before": 9, "after": 10, "surplus": 1, "surpluses": [1],
           "units": [R[0]], "sold": [[R[0], 1, False]], "sure": True, "why": "sold"}
    game.mon.panel.last["gold"] = {"rises": [row]}
    game.mon._write_gold_said()
    game.mon._write_gold_said()
    game.mon.panel.last["gold"] = {"rises": [dict(row, units=[R[0], Q[0]], sold=[], sure=False, why="ambiguous")]}
    game.mon._write_gold_said()
    assert [(s["units"], s["sure"]) for s in game.timeline("sale")] == [([R[0]], True), ([R[0], Q[0]], False)]
