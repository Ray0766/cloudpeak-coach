"""The target comp: a locked comp never changes until it is unlocked; while nothing is locked the
suggestion is held (cloudpeak.panel.hold_target) until a challenger clearly beats it for a sustained
period; the target block lists the next comps, each lockable. All data is synthetic."""

import copy
import re

from cloudpeak.config import DEFAULTS
from cloudpeak.panel import Panel, TargetHold, hold_target, round_clock

from test_items import match as items_match
from test_panel import bundle, monitor, panel_input

M, R = 0.05, 2  # the switch margin and rounds the pure tests use (the config defaults)


def entry(key, score, family=None, signature=(), name=None):
    return {"comp": {"key": key, "id": key, "name": name or key, "family": family or key, "signature": list(signature),
                     "source": "metatft", "levelling": "", "avg_place": 4.0, "games": 1000, "place_source": "metatft"},
            "score": score, "why": f"why {key}"}


def scored(**scores):
    return sorted((entry(k, v) for k, v in scores.items()), key=lambda x: -x["score"])


def step(hold, sc, clock, board_star=None, game=1, margin=M, rounds=R):
    return hold_target(hold, sc, board_star or {}, game, ("write", clock), margin, rounds)


# ------------------------------------------------------------------ the pure step


def test_the_held_comp_survives_a_narrow_lead_and_a_one_round_lead_and_yields_to_a_sustained_one():
    h, lead = step(TargetHold(), scored(p=0.40, q=0.30), 1)
    assert h.key == "p" and lead["state"] == "leading" and lead["gap"] == 0.1 and not lead["narrow"]
    h, lead = step(h, scored(q=0.43, p=0.40), 2)  # ahead by less than the margin: noise
    assert h.key == "p" and lead["state"] == "kept" and lead["challenger"]["key"] == "q" and lead["narrow"]
    h, lead = step(h, scored(q=0.50, p=0.40), 3)  # by the margin, one round
    assert h.key == "p" and lead["state"] == "challenged" and lead["challenger"]["rounds"] == 1
    h, lead = step(h, scored(q=0.50, p=0.40), 3)  # the same round again (an idle publish): still one
    assert h.key == "p" and lead["challenger"]["rounds"] == 1
    h, lead = step(h, scored(p=0.42, q=0.40), 4)  # the lead broke: the count starts over
    assert h.key == "p" and lead["state"] == "leading" and h.beaten == []
    h, _ = step(h, scored(q=0.50, p=0.40), 5)
    h, lead = step(h, scored(q=0.51, p=0.40), 6)  # two rounds in a row: the challenger takes over
    assert h.key == "q" and lead["state"] == "leading" and lead["previous"] == "p" and lead["since"] == ["write", 6]


def test_the_comp_that_takes_over_was_above_the_target_in_both_rounds_itself():
    """Four recorded games of 2026-11-26: 7 of 19 switches for trailing handed the target to the comp that led the
    second round, which had not been a margin above it in the first (it led for one round). Every comp above the
    target now counts its own rounds: q was above it in rounds 2 and 3, r only in round 3."""
    h, _ = step(TargetHold(), scored(p=0.40, q=0.30, r=0.20), 1)
    h, lead = step(h, scored(q=0.50, p=0.40, r=0.20), 2)  # q ahead: 1 of 2
    assert h.key == "p" and lead["state"] == "challenged" and lead["challenger"]["rounds"] == 1 and lead["trailed"] == 1
    h, lead = step(h, scored(r=0.60, q=0.50, p=0.40), 3)  # r leads now, q is still a margin above: q's second round
    assert h.key == "q" and lead["previous"] == "p" and lead["why"] == "beaten"
    assert h.ahead == {"r": 1} and lead["challenger"]["key"] == "r" and lead["challenger"]["rounds"] == 1  # r above the new target: its first round
    # q above in round 2 only, r in rounds 3 and 4: r takes over at 4, not at 3
    h, _ = step(TargetHold(), scored(p=0.40, q=0.30, r=0.20), 1)
    h, _ = step(h, scored(q=0.50, p=0.40, r=0.20), 2)
    h, lead = step(h, scored(r=0.60, q=0.42, p=0.40), 3)  # the target trailed two rounds, but no comp in both
    assert h.key == "p" and lead["trailed"] == 2 and lead["challenger"]["rounds"] == 1 and h.ahead == {"r": 1}
    h, lead = step(h, scored(r=0.60, q=0.42, p=0.40), 4)
    assert h.key == "r" and lead["previous"] == "p"
    # one round behind, then ahead again: the count starts over and the target stays
    h, _ = step(TargetHold(), scored(p=0.40, q=0.30, r=0.20), 1)
    h, _ = step(h, scored(q=0.50, p=0.40, r=0.20), 2)
    h, lead = step(h, scored(p=0.46, r=0.42, q=0.40), 3)
    assert h.key == "p" and h.beaten == [] and lead["state"] == "leading"


def test_a_comp_above_the_target_in_both_rounds_takes_over_while_the_rounds_leader_changes():
    """The leader changes every round (a, then b) but c is a margin above the target in both: c takes over at the
    second round; the target is not kept while the screen says it trails."""
    h, _ = step(TargetHold(), scored(p=0.40, a=0.30, b=0.29, c=0.28), 1)
    h, lead = step(h, scored(a=0.60, c=0.50, b=0.30, p=0.40), 2)
    assert h.key == "p" and h.ahead == {"a": 1, "c": 1}
    h, lead = step(h, scored(b=0.60, c=0.50, a=0.30, p=0.40), 3)
    assert h.key == "c" and lead["why"] == "beaten" and h.kind == "direction"


def test_what_the_hold_guarantees_on_random_rounds():
    """Over random score sequences: (1) the comp switched to for trailing was a margin above the old target in each of
    the last ``rounds`` judged rounds; (2) so no switch comes after one round behind; (3) a target some comp was a
    margin above in ``rounds`` judged rounds in a row does not survive the second."""
    import random

    rng = random.Random(7)
    for rounds in (2, 3):
        for _ in range(300):
            keys = "pqrstu"
            h, history = TargetHold(), []  # per judged round: the comp compared with (the target after it), the values
            for clock in range(1, 13):
                vals = {k: round(rng.uniform(0.2, 0.6), 3) for k in keys}
                before = h.key
                h, _ = step(h, scored(**vals), clock, rounds=rounds)
                earlier = history[-(rounds - 1):] if rounds > 1 else []
                history.append((h.key, vals))
                if before is None:
                    continue
                held = len(earlier) == rounds - 1 and all(t == before for t, _ in earlier)  # it was the target those rounds
                if h.key != before:
                    # (1) and (2): the new target was above the old one in this round and in the rounds - 1 before it
                    assert h.why == "beaten" and held
                    assert all(round(v[h.key] - v[before], 3) >= M for _, v in earlier + [(None, vals)])
                elif held:
                    # (3): no comp was above it in all of the last ``rounds`` rounds
                    assert not any(all(round(v[k] - v[before], 3) >= M for _, v in earlier + [(None, vals)]) for k in keys if k != before)


def test_rivals_around_one_main_carry_still_need_two_rounds():
    """The same built items lift every comp of one carry: they take the lead from each other round by round."""
    def comp(key, score, carry):
        x = entry(key, score)
        x["comp"]["carries"] = [carry]
        return x

    def sc(**kv):
        return sorted((comp(k, v[0], v[1]) for k, v in kv.items()), key=lambda x: -x["score"])

    h, _ = step(TargetHold(), sc(p=(0.40, "Ap"), d1=(0.30, "Draven"), d2=(0.29, "Draven")), 1)
    h, lead = step(h, sc(p=(0.40, "Ap"), d1=(0.50, "Draven"), d2=(0.49, "Draven")), 2)
    assert h.key == "p" and lead["challenger"]["key"] == "d1" and lead["challenger"]["rounds"] == 1  # one round: never a switch
    assert lead["challenger"]["carry"] == "Draven"
    h, lead = step(h, sc(p=(0.40, "Ap"), d1=(0.50, "Draven"), d2=(0.51, "Draven")), 3)  # d2 ahead now: the last leader
    assert h.key == "d2" and lead["previous"] == "p"
    # different carries ahead in turn: the target still trailed both rounds
    h, _ = step(TargetHold(), sc(p=(0.40, "Ap"), k=(0.30, "Kaisa"), d=(0.29, "Draven")), 1)
    h, _ = step(h, sc(p=(0.40, "Ap"), k=(0.50, "Kaisa"), d=(0.49, "Draven")), 2)
    h, lead = step(h, sc(p=(0.40, "Ap"), k=(0.50, "Kaisa"), d=(0.51, "Draven")), 3)
    assert h.key == "d" and lead["previous"] == "p"


def test_a_comp_sharing_no_unit_with_me_is_never_suggested_while_one_does():
    """Replay of 2026-11-26 game 1: at 1-3 the strongest comp shared no unit with a two-unit board, became the
    target on its strength alone and stayed into stage 3. Now only comps with my units are picked, challenge or show."""
    from cloudpeak.panel import target_view

    def cov(key, score, coverage):
        x = entry(key, score)
        x["breakdown"] = {"coverage": {"value": coverage}}
        return x

    h, lead = step(TargetHold(), [cov("strong", 0.30, 0.0), cov("mine", 0.20, 0.1)], 1)
    assert h.key == "mine" and lead["state"] == "leading" and lead["challenger"] is None  # strong is no rival either
    h0, _ = step(TargetHold(), [cov("strong", 0.30, 0.0), cov("mine", 0.20, 0.0)], 1)  # no unit yet: every comp counts
    assert h0.key == "strong"
    h1, lead = step(h0, [cov("strong", 0.30, 0.0), cov("mine", 0.20, 0.1)], 2)  # units now: it gives way at once
    assert h1.key == "mine" and lead["previous"] == "strong"
    h2, _ = step(h1, [cov("strong", 0.90, 0.0), cov("mine", 0.20, 0.1)], 3)
    h2, _ = step(h2, [cov("strong", 0.90, 0.0), cov("mine", 0.20, 0.1)], 4)
    assert h2.key == "mine"  # however strong, a comp with none of my units never takes over
    t = target_view({"key": "mine", "name": "mine"}, [cov("strong", 0.9, 0.0), cov("mine", 0.2, 0.1), cov("other", 0.1, 0.05)], {}, None, lead, M)
    assert [a["key"] for a in t["alternatives"]] == ["other"]


def status_of(gap, held=True, rounds_done=0, changed=None, pinned=False, same_carry=False, on_board=3, board=0, lock="game", heirs=None, **vs):
    """``view.status_view`` of a target block whose first alternative is 乙 (main carry 乙C), ``gap`` the target's
    value minus 乙's, ``board`` units on my board."""
    from cloudpeak.view import status_view

    versus = {"key": "y", "name": "乙", "same_carry": same_carry, "carry": "yc", "carry_name": "乙C", "both_have": [],
              "both_need": [], "only_target": [], "only_rival": [], **vs}
    lead = {"state": "locked" if pinned else "leading", "gap": gap, "margin": M, "rounds": R, "frozen": False, "versus": versus,
            "challenger": {"key": "y", "name": "乙", "rounds": rounds_done} if gap < 0 else None, "changed": changed, "heirs": heirs}
    t = {"found": True, "key": "x", "name": "甲", "pinned": pinned, "lock": lock if pinned else None, "lead": lead,
         "alternatives": [{"key": "y", "name": "乙"}], "commit": {"held": held, "on_board": on_board, "of": 8}}
    return status_view({"target": t, "match": {"me": {"health": 50, "board": [{"id": f"u{i}"} for i in range(board)]}}})


def test_the_line_about_the_target_says_how_it_stands_and_why_it_changed_without_a_score():
    """Four recorded games of 2026-11-26: of 48 builds with the target and its first rival within the margin, the page
    said nothing in 30 and never that the two were close; at none of the 25 switches did it say where the target came
    from. The line is written on the server (view.status) and carries no score."""
    s = status_of(0.2)  # leading clearly: no line
    assert (s["state"], s["text"], s["short"], s["provisional"]) == ("clear", None, None, False)
    s = status_of(-0.1, rounds_done=1)  # behind by the margin, one of two rounds
    assert s["standing"] == "behind" and s["text"] == "「乙」更合你现在的棋盘（已连续 1/2 回合），再 1 回合还这样就换过去；主C 要换成 乙C"
    assert s["short"] == "乙C 那套更合 · 再 1 回合换" and s["rival"] == {"key": "y", "name": "乙"}
    s = status_of(-0.1, rounds_done=0, same_carry=True)  # behind since this round's purchases: not counted yet
    assert s["text"] == "「乙」更合你现在的棋盘，结算后还这样才开始算；主C 相同，装备不用动"
    s = status_of(-0.02, both_need=[{"id": "a", "name": "阿"}, {"id": "b", "name": "波"}])  # a little behind: close
    assert s["standing"] == "close" and s["text"] == "和「乙」差不多：两套都要 阿、波，先拿这些" and s["short"] == "和 乙C 那套差不多"
    s = status_of(0.01, same_carry=True, only_target=[{"id": "c", "name": "丙"}], only_rival=[{"id": "d", "name": "丁"}])
    assert s["text"] == "和「乙」差不多：主C 都是 乙C，装备不用动；这套另要 丙，那套另要 丁"
    assert "先别为其中一套卖棋子" in status_of(0.0)["text"] and "看先来哪个主C" in status_of(0.0, both_have=[{"id": "a", "name": "阿"}])["text"]
    s = status_of(0.0, held=False, on_board=2, board=4)  # nothing of my board sunk in it: the closest comp, said so
    assert (s["state"], s["provisional"]) == ("open", True) and s["text"] == "方向未定：场上只有这套的 2/8 个棋子，这张卡是最接近的一套；「乙」一样接近"
    assert status_of(0.3, held=False, on_board=0)["text"] == "方向未定：还没有棋子，先按强度给一套"
    s = status_of(0.1, changed={"from": "丙阵", "why": "beaten", "kind": "variant"})  # the round it took over: said, and why
    assert s["state"] == "switched" and s["text"] == "从「丙阵」换来：它连续 2 回合不如这套合你的棋盘和装备（主C 没变，装备不用动）"
    assert s["short"] == "刚换目标" and s["standing"] == "clear"
    s = status_of(-0.02, changed={"from": "开局", "why": "no_units", "kind": "direction"}, both_need=[{"id": "a", "name": "阿"}])
    assert s["text"] == "从「开局」换来：你手里没有它的棋子；和「乙」差不多：两套都要 阿，先拿这些"
    # locked: a line only when another comp is a margin better
    assert status_of(-0.03, pinned=True)["text"] is None and status_of(-0.1, pinned=True)["text"] == "已锁定；按现在的棋盘「乙」更合"
    # pinned before the game (卡头「赛前置顶」, the strip offers 锁定): said as pinned, not as locked
    assert status_of(-0.1, pinned=True, lock="pin")["text"] == "已置顶；按现在的棋盘「乙」更合"
    for s in (status_of(g, **kw) for g, kw in ((-0.1, {"rounds_done": 1}), (0.0, {}), (0.0, {"held": False}))):
        assert re.search(r"\d\.\d", s["text"]) is None and "分" not in s["text"]  # no score in it


def test_the_strips_few_words_say_how_the_target_stands_and_point_at_the_first_alternative_by_a_name_that_tells_it_apart():
    """The strip's 目标 row said 从「P」换来 in the round the target changed (21 of 21 switches of four recorded games of
    2026-11-26: P was never the comp 换一套 locks first, and a 23-character P was cut at 980x438 and 490x219), and named
    the first alternative by its main carry when the target had that carry too (目标是霞那套, 「霞 那套更合」: 11 builds of G3)."""
    assert status_of(0.1, changed={"from": "丙阵" * 12, "why": "beaten", "kind": "direction"})["short"] == "刚换目标"
    s = status_of(-0.02, changed={"from": "丙阵" * 12, "why": "beaten", "kind": "direction"})
    assert s["state"] == "switched" and s["short"] == "和 乙C 那套差不多"  # how it stands now; where it came from is the card's
    assert status_of(-0.1, rounds_done=1, changed={"from": "丙阵", "why": "beaten", "kind": "direction"})["short"] == "乙C 那套更合 · 再 1 回合换"
    assert status_of(-0.1, rounds_done=1, same_carry=True)["short"] == "同主C 另一配法更合 · 再 1 回合换"
    assert status_of(0.01, same_carry=True)["short"] == "和同主C 另一配法差不多"
    assert status_of(-0.1, pinned=True, same_carry=True)["short"] == "同主C 另一配法更合"
    assert status_of(-0.1, pinned=True)["short"] == "乙C 那套更合" and status_of(0.01)["short"] == "和 乙C 那套差不多"
    for kw in ({"same_carry": True}, {}):
        for gap in (-0.2, -0.02, 0.02, 0.2):
            for changed in (None, {"from": "丙阵" * 12, "why": "beaten", "kind": "direction"}):
                short = status_of(gap, rounds_done=1, changed=changed, **kw)["short"] or ""
                assert "丙阵" not in short and ("乙C" not in short or not kw)


def test_the_line_names_the_comp_the_target_changes_to_only_when_no_other_takes_over_next_round():
    """A recorded game of 2026-11-26 (G1): at 3-5 two comps had been a margin above the target one round each; the line
    named the first as the one it changes to (主C 要换成 its carry) and at 3-6 the other took over. The lead lists the
    comps that take over next round if still a margin above (``heirs``, best value first); the line names the first
    alternative as the one only when it is the only one, and counts the comps it does not name."""
    from cloudpeak.view import status_view

    def said(lead):
        t = {"found": True, "key": "p", "name": "p", "pinned": False, "lead": lead, "commit": {"held": True, "on_board": 3, "of": 8},
             "alternatives": [{"key": "q", "name": "q"}, {"key": "r", "name": "r"}]}
        return status_view({"target": t, "match": {"me": {"health": 50}}})

    h, _ = step(TargetHold(), scored(p=0.40, q=0.30, r=0.20), 1)
    h, lead = step(h, scored(q=0.52, r=0.50, p=0.40), 2)  # q and r a margin above it: one round each
    assert h.key == "p" and lead["heirs"] == ["q", "r"]
    s = said(lead)
    assert s["text"] == "「q」等 2 套更合你现在的棋盘（已连续 1/2 回合），再 1 回合还这样就换给那时最合的一套"
    assert s["short"] == "2 套更合 · 再 1 回合换"
    h, lead = step(h, scored(r=0.55, q=0.52, p=0.40), 3)  # r is the best of the two now: r takes over, as said
    assert h.key == "r" and lead["previous"] == "p"
    h, _ = step(TargetHold(), scored(p=0.40, q=0.30, r=0.20), 1)
    h, lead = step(h, scored(q=0.52, p=0.40, r=0.38), 2)  # q alone: named as the comp it changes to
    assert lead["heirs"] == ["q"] and said(lead)["text"] == "「q」更合你现在的棋盘（已连续 1/2 回合），再 1 回合还这样就换过去"
    assert step(TargetHold(), scored(p=0.40, q=0.30), 1, rounds=1)[1]["heirs"] is None  # one round: any comp above would
    # a comp the line does not name (not the first alternative) takes over next round if still above: counted
    s = status_of(-0.1, held=False, on_board=1, board=4, rounds_done=1, heirs=["y", "z"])
    assert s["text"] == "方向未定：场上只有这套的 1/8 个棋子，暂按这套；「乙」等 2 套现在更合，再 1 回合还这样就换给那时最合的一套"
    s = status_of(-0.02, heirs=["z"], both_need=[{"id": "a", "name": "阿"}])
    assert s["text"] == "和「乙」差不多：两套都要 阿，先拿这些；另有 1 套已连续 1/2 回合更合，再 1 回合还这样就换给其中最合的一套"
    s = status_of(0.2, heirs=["z"])  # leading its first alternative clearly, mid-round: the one that led at the round's judgement
    assert s["standing"] == "clear" and s["short"] is None and s["text"] == "另有 1 套已连续 1/2 回合更合，再 1 回合还这样就换给其中最合的一套"
    assert status_of(-0.1, rounds_done=1, heirs=["y"])["text"] == "「乙」更合你现在的棋盘（已连续 1/2 回合），再 1 回合还这样就换过去；主C 要换成 乙C"


def test_a_provisional_target_is_not_said_to_be_the_closest_comp_when_an_alternative_ranks_above_it():
    """Four recorded games of 2026-11-26: a provisional target was said to be 还没有棋子 in 4 builds with 3 to 9 units on
    my board (none of them the target's: G4 5-3 had 6 of the first alternative's 9 at 5 health), and 这张卡是最接近的一套
    in 29 builds where the first alternative ranked above it, 16 of them in the line that then said that one 现在更合."""
    s = status_of(-0.4, held=False, on_board=0, board=9, rounds_done=1)
    assert s["text"] == "方向未定：场上没有这套的棋子，暂按这套；「乙」现在更合，再 1 回合还这样就换过去"
    s = status_of(-0.02, held=False, on_board=1, board=6)
    assert s["text"] == "方向未定：场上只有这套的 1/8 个棋子，暂按这套；「乙」一样接近"
    s = status_of(0.2, held=False, on_board=0, board=3)  # nothing ranks above it: the closest comp, though none is fielded
    assert s["text"] == "方向未定：场上没有这套的棋子，这张卡是最接近的一套"
    assert status_of(-0.4, held=False, on_board=0, board=0, rounds_done=1)["text"].startswith("方向未定：还没有棋子，先按强度给一套；")
    for gap in (-0.4, -0.02, 0.0, 0.2):
        for on, board in ((0, 0), (0, 5), (2, 5)):
            t = status_of(gap, held=False, on_board=on, board=board, rounds_done=1)["text"]
            assert ("还没有棋子" in t) == (board == 0) and not ("这张卡是最接近的一套" in t and gap < 0)


def test_a_target_out_of_my_items_reach_is_not_sent_away_in_that_round_it_needs_a_comp_above_it_two_rounds():
    """A recorded game of 2026-11-26 (G4): at 4-2 a target 0.404 ahead of the next comp was given up because my items
    were out of its reach, for a comp with 1 of its 8 units on my board. Out of reach, its item term is 0 already
    (``comps.item_match``): that is how my items count against it; it stays in play, the pool does not shrink."""
    from cloudpeak.panel import in_play

    def x(key, score, reach, late=True):
        e = entry(key, score)
        e["breakdown"] = {"coverage": {"value": 0.2}, "items": {"late": late, "reach": reach}}
        return e

    h, _ = step(TargetHold(), [x("far", 0.50, False, late=False), x("near", 0.48, True, late=False)], 1)
    assert h.key == "far"
    sc = [x("far", 0.50, False), x("near", 0.48, True)]
    assert [e["comp"]["key"] for e in in_play(sc)] == ["far", "near"]  # 4-1: nobody leaves the pool for reach
    h, lead = step(h, sc, 2)
    assert h.key == "far" and lead["why"] is None and lead["state"] == "leading"
    behind = [x("near", 0.60, True), x("far", 0.50, False)]  # then a comp a margin above it, two rounds: that one takes over
    h, lead = step(h, behind, 3)
    assert h.key == "far" and lead["challenger"]["rounds"] == 1
    h, lead = step(h, behind, 4)
    assert h.key == "near" and lead["why"] == "beaten" and lead["previous"] == "far"


def test_a_signature_champion_at_two_stars_counts_one_margin_between_variants():
    yuumi = entry("yuumi", 0.95, signature=["Yuumi"], name="大触打击乐 · 悠米")
    draven = entry("draven", 0.92, signature=["Draven"], name="大触打击乐 · 德莱文")
    # no held comp yet: Draven 2-star on the board makes the Draven variant the suggestion
    h, lead = step(TargetHold(), [yuumi, draven], 1, {"Draven": 2})
    assert h.key == "draven" and round(lead["gap"], 3) == 0.02
    h, _ = step(TargetHold(), [yuumi, draven], 1, {"Draven": 1})  # 1-star: no anchor
    assert h.key == "yuumi"
    # held Yuumi variant: the anchored Draven variant still needs the margin on top, two rounds
    h, _ = step(TargetHold(), [yuumi, draven], 1)
    h, lead = step(h, [yuumi, draven], 2, {"Draven": 2})
    assert h.key == "yuumi" and lead["state"] == "kept"
    lead_scores = [dict(yuumi, score=0.90), dict(draven, score=0.92)]
    h, _ = step(h, lead_scores, 3, {"Draven": 2})
    h, lead = step(h, lead_scores, 4, {"Draven": 2})
    assert h.key == "draven" and lead["previous"] == "大触打击乐 · 悠米"


def test_a_new_game_or_a_comp_gone_from_the_data_starts_fresh_and_zero_margin_one_round_is_the_plain_ranking():
    h, _ = step(TargetHold(), scored(p=0.40, q=0.30), 1)
    h, lead = step(h, scored(q=0.42, p=0.40), 1, game=2)
    assert h.key == "q" and h.game == 2 and lead["previous"] is None
    h, _ = step(h, scored(p=0.50, r=0.42), 2, game=2)  # q gone (a refreshed bundle): the best one
    assert h.key == "p"
    h = TargetHold()
    for i, sc in enumerate((scored(p=0.4, q=0.3), scored(q=0.41, p=0.4), scored(p=0.42, q=0.41)), 1):
        h, _ = step(h, sc, i, margin=0.0, rounds=1)
        assert h.key == sc[0]["comp"]["key"]


def test_a_write_without_a_stage_belongs_to_the_round_after_the_fights_the_log_saw_end_before_it():
    from cloudpeak.match import write_round

    ends = [100.0, 200.0, 300.0]  # three fights: 1-2, 1-3, 1-4 -> the next planning round is 2-1
    assert write_round({"write": 3, "stage": "2-1", "mtime": 50.0}, {"combat_ends": ends}) == ("2-1", "hud")  # the HUD's stage first
    assert write_round({"write": 3, "stage": None, "mtime": 310.0}, {"combat_ends": ends}) == ("2-1", "log")
    assert write_round({"write": 2, "stage": None, "mtime": 150.0}, {"combat_ends": ends}) == ("1-3", "log")
    assert write_round({"write": 1, "stage": None, "mtime": 50.0}, {"combat_ends": ends}) == (None, None)  # before the first fight ended
    assert write_round({"write": 1, "stage": None, "mtime": 50.0}, None) == (None, None)  # no log
    many = [float(i) for i in range(1, 16)]  # 15 fights: the round after skips the carousels (2-4, 3-4)
    assert write_round({"write": 9, "stage": None, "mtime": 99.0}, {"combat_ends": many}) == ("4-1", "log")
    assert write_round(None, {"combat_ends": ends}) == (None, None)


def test_the_round_clock_is_the_board_write_stage_else_the_write_else_the_hud_stage():
    assert round_clock({"last_write": {"write": 7, "stage": "3-1"}}, {"stage": "3-2"}) == ("stage", "3-1")
    assert round_clock({"last_write": {"write": 7, "stage": None}}, {"stage": "3-2"}) == ("write", 7)
    # no stage at the write, the client log's count of fights names its round: the same clock as a stage
    assert round_clock({"last_write": {"write": 7, "stage": None, "round": "3-2"}}, {"stage": "3-3"}) == ("stage", "3-2")
    assert round_clock({"last_write": {"write": 7, "stage": "3-1", "round": "3-1"}}, None) == ("stage", "3-1")
    assert round_clock({"last_write": None}, {"stage": "1-2"}) == ("stage", "1-2")
    assert round_clock(None, None) is None


# ------------------------------------------------------------------ the panel


def two_comps():
    b = bundle()
    b["comps"].append({"id": "m2", "units": ["X", "C", "B"], "name_parts": ["X"], "games": 3000, "avg_place": 4.0})
    return b


def board(write, *units):
    """My board at end-of-game write ``write``, one round each (stage 3-<write>)."""
    m = items_match([{"id": u, "star": s, "items": []} for u, s in units])
    m["last_write"] = dict(m["last_write"], write=write, stage=f"3-{write}")
    return m


ABC = (("A", 1), ("B", 1), ("C", 1))  # blitz:c_x clearly first (0.415 vs 0.248)
XC = (("X", 1), ("C", 1))  # metatft:m2 clearly first (0.29 vs 0.115)
TIE = (("A", 1), ("B", 1), ("C", 1), ("X", 1))  # both 0.415: c_x first by the ranking's tie-break


def no_core_items(monkeypatch):
    """The hold's own rule, without the core item term (comps.core_item): the fixture's Blitz item rows make 无尽之刃
    c_x's core item at a cost (0.155) that would decide these builds instead of the boards."""
    import cloudpeak.comps as comps_mod

    monkeypatch.setattr(comps_mod, "CORE_ITEM_SHARE", 2.0)  # no item is on more than all boards


def test_the_unlocked_target_is_held_across_builds_and_every_block_follows_it(monkeypatch):
    no_core_items(monkeypatch)
    b, p = two_comps(), Panel()
    # no item bench read: the bench components would count for c_x's item holders (m2 has none) and break the tie
    build = lambda w, units: p.build(panel_input(bundle=b, match=board(w, *units), plan=[], vision={}))  # noqa: E731
    assert build(1, ABC)["target"]["key"] == "blitz:c_x"
    out = build(2, XC)  # m2 ranks first by far, for one board update
    assert out["comps"]["ranked"][0]["key"] == "metatft:m2"
    t = out["target"]
    assert t["key"] == "blitz:c_x" and t["source"] == "ranked" and t["lead"]["state"] == "challenged"
    s = out["view"]["status"]  # one unit of c_x left on the board: the card is provisional, the rival named
    assert s["state"] == "open" and s["provisional"] and "「戊」现在更合，再 1 回合还这样就换过去" in s["text"]
    assert out["pool"]["target"]["key"] == out["econ"]["target"]["key"] == "blitz:c_x"
    assert out["comps"]["transitions"][0]["key"] == "blitz:c_x"  # stars / transitions / fielding aim at the held comp
    again = build(2, XC)  # an idle publish in the same round: the same block
    assert again["target"] == t
    out = build(3, XC)
    assert out["target"]["key"] == "metatft:m2" and out["target"]["lead"]["previous"] == out["comps"]["ranked"][1]["name"]
    out = build(4, TIE)  # c_x first again by a tie-break only: no flip back
    assert out["comps"]["ranked"][0]["key"] == "blitz:c_x"
    t = out["target"]
    assert t["key"] == "metatft:m2" and t["lead"]["state"] == "kept" and t["lead"]["narrow"]
    assert out["view"]["status"]["standing"] == "close" and out["view"]["status"]["text"].startswith("和「羁绊A · 甲」差不多")
    # the next comps, each with its reason and its gap to the target, one per family
    assert [a["key"] for a in t["alternatives"]] == ["blitz:c_x"] and t["alternatives"][0]["gap"] == 0.0
    assert t["alternatives"][0]["why"] and t["score"] == 0.415
    # a restart starts fresh: the first ranked comp
    assert Panel().build(panel_input(bundle=b, match=board(4, *TIE), plan=[], vision={}))["target"]["key"] == "blitz:c_x"


def test_a_locked_comp_never_changes_until_unlocked_and_unlocking_starts_fresh():
    b, p = two_comps(), Panel()
    for w in range(1, 6):  # c_x is clearly first on every board
        # pinned before the game (卡头「赛前置顶」) or locked in it (卡头「本局锁定」): the line says which
        plan, said = (["metatft:m2"], "已置顶") if w % 2 else (["lock:metatft:m2"], "已锁定")
        out = p.build(panel_input(bundle=b, match=board(w, *ABC), plan=plan))
        t = out["target"]
        assert t["key"] == "metatft:m2" and t["pinned"] and t["lead"]["state"] == "locked"
        assert t["lead"]["challenger"]["key"] == "blitz:c_x" and out["view"]["status"]["text"].startswith(said + "；")
        assert out["pool"]["target"]["key"] == "metatft:m2"
    out = p.build(panel_input(bundle=b, match=board(6, *ABC), plan=[]))
    assert out["target"]["key"] == "blitz:c_x" and not out["target"]["pinned"] and out["target"]["lead"]["previous"] is None


def test_the_live_monitor_keeps_one_panel_with_the_configured_thresholds(tmp_path, monkeypatch):
    mon, hub = monitor(tmp_path, monkeypatch)
    assert (mon.panel.switch_margin, mon.panel.switch_rounds) == (DEFAULTS["target"]["switch_margin"], DEFAULTS["target"]["switch_rounds"])
    mon.republish()
    t = hub.snapshot()[1]["target"]
    assert t["lead"]["state"] == "leading" and mon.panel.hold.key == t["key"]
    cfg = copy.deepcopy(DEFAULTS)
    cfg["target"] = {"switch_margin": 0.2, "switch_rounds": 3}
    p = Panel(target_cfg=cfg["target"])
    assert (p.switch_margin, p.switch_rounds) == (0.2, 3)


def test_the_decision_point_logs_the_target_shown_and_its_lead(tmp_path, monkeypatch):
    import json

    from cloudpeak.detect import OfferTracker
    from cloudpeak.perceive import HudReader

    from test_games_live import FakeGrabber
    from test_panel import hud

    mon, hub = monitor(tmp_path, monkeypatch)
    monkeypatch.setattr(HudReader, "read", lambda self, image: hud())
    with mon._lock:
        mon.tracker = OfferTracker()
    mon.republish()
    for _ in range(2):  # the second frame of a round opens its decision point
        mon._tick(FakeGrabber())
    rows = [json.loads(line) for line in mon.timeline.path.read_text(encoding="utf-8").splitlines()]
    d = next(r for r in rows if r["type"] == "decision")
    t = hub.snapshot()[1]["target"]
    assert d["target"] == {"key": t["key"], "name": t["name"], "pinned": False, "lock": None, "lead": "leading",
                           "gap": t["lead"]["gap"], "status": hub.snapshot()[1]["view"]["status"]["state"], "committed": t["commit"]["held"]}


# ------------------------------------------------------------------ one list of other comps (review fixes)


def view(h, lead, sc, board_star=None, margin=M, **t):
    from cloudpeak.panel import target_view

    held = next(x["comp"] for x in sc if x["comp"]["key"] == h.key)
    return target_view(dict({"key": h.key, "name": held["name"], "pinned": False}, **t), sc, board_star or {}, None, lead, margin)


def test_the_note_the_chips_and_the_hold_compare_with_one_list_without_the_target_family_variants():
    # Ray 2026-11-30 一样的阵容只保留一个: a variant of the target's comp is the target, not one of the next comps
    p = entry("p", 0.50, family="F", name="甲 · 一")
    p2 = entry("p2", 0.47, family="F", name="甲 · 二")
    q = entry("q", 0.45, family="G", name="乙")
    h, lead = step(TargetHold(), [p, p2, q], 1)
    t = view(h, lead, [p, p2, q])
    assert [a["key"] for a in t["alternatives"]] == ["q"]
    assert t["lead"]["gap"] == 0.05 and t["alternatives"][0]["gap"] == -0.05  # the line's gap is the first chip's
    assert t["lead"]["versus"]["key"] == "q"  # the line about the target names the first alternative


def test_a_variant_of_the_held_comp_that_fits_better_becomes_the_target_without_a_switch():
    p, p2, q = entry("p", 0.50, family="F"), entry("p2", 0.40, family="F"), entry("q", 0.30, family="G")
    h, _ = step(TargetHold(), [p, p2, q], 1)
    ahead = [dict(p2, score=0.60), p, q]  # a variant of the held comp's family, ahead by twice the margin
    h, lead = step(h, ahead, 2)
    assert h.key == "p2" and h.since == ("write", 1) and h.previous is None and lead["changed"] is None and lead["state"] == "leading"


def test_a_challenger_the_hold_reacts_to_is_listed_with_a_lock_button():
    p, p2, q = entry("p", 0.50, family="F"), entry("p2", 0.40, family="F"), entry("q", 0.30, family="G")
    h, _ = step(TargetHold(), [p, p2, q], 1)
    ahead = [dict(q, score=0.60), p, p2]  # another comp, ahead by twice the margin
    h, lead = step(h, ahead, 2)
    t = view(h, lead, ahead)
    assert h.key == "p" and t["lead"]["challenger"]["key"] == "q"
    assert t["lead"]["challenger"]["key"] in [a["key"] for a in t["alternatives"]]


def test_comps_with_the_target_name_from_another_source_count_as_the_target():
    a = entry("blitz:a", 0.45, family="metatft:1", name="天才 · 玛尔扎哈")
    b = entry("metatft:2", 0.40, family="metatft:2", name="天才 · 玛尔扎哈")
    c = entry("metatft:3", 0.30, family="metatft:3", name="乙")
    h, _ = step(TargetHold(), [a, b, c], 1)
    twin_ahead = [dict(b, score=0.60), a, c]
    for clock in (2, 3, 4):
        h, lead = step(h, twin_ahead, clock)
    t = view(h, lead, twin_ahead)
    assert h.key == "blitz:a" and t["lead"]["state"] == "leading"
    assert [x["key"] for x in t["alternatives"]] == ["metatft:3"]
    assert t["lead"]["gap"] == 0.15 and t["lead"]["versus"]["name"] == "乙"


def test_builds_within_a_round_do_not_count_a_lead_only_the_round_start_does():
    h, _ = step(TargetHold(), scored(p=0.40, q=0.30), 1)
    h, _ = step(h, scored(p=0.40, q=0.30), 2)  # round 2 judged at its start: p leads
    h, _ = step(h, scored(q=0.50, p=0.40), 2)  # purchases later in round 2: q ahead, not judged
    h, lead = step(h, scored(q=0.50, p=0.40), 3)  # round 3: the first judged round q leads
    assert h.key == "p" and lead["state"] == "challenged" and lead["challenger"]["rounds"] == 1
    h, lead = step(h, scored(q=0.50, p=0.40), 4)
    assert h.key == "q" and lead["previous"] == "p"


def test_two_end_of_game_writes_of_one_round_are_one_round():
    # the client writes the file again in a round when a player is eliminated (writes 18 and 19 at 4-2)
    first, second = ({"last_write": {"write": w, "stage": "4-2"}} for w in (18, 19))
    assert round_clock(first, None) == round_clock(second, None)
    assert round_clock({"last_write": {"write": 20, "stage": "4-3"}}, None) != round_clock(second, None)


def staged(write, stage, *units, health=70):
    m = board(write, *units)
    m["last_write"] = dict(m["last_write"], stage=stage)
    m["me"] = dict(m["me"], health=health, alive=health > 0)
    return m


def test_an_elimination_write_does_not_add_a_round_on_the_panel(monkeypatch):
    no_core_items(monkeypatch)
    b, p = two_comps(), Panel()
    build = lambda w, s, units: p.build(panel_input(bundle=b, match=staged(w, s, *units), plan=[]))  # noqa: E731
    assert build(17, "4-1", ABC)["target"]["key"] == "blitz:c_x"
    build(18, "4-2", XC)  # A and B, on the board at 4-1, may be on the bench: m2 is not yet a margin above c_x
    assert build(19, "4-2", XC)["target"]["key"] == "blitz:c_x"  # the second write of 4-2: still one round
    # 4-3: m2's first round above it (a second round at the elimination write would have made this its second)
    assert build(20, "4-3", XC)["target"]["key"] == "blitz:c_x"
    assert build(21, "4-5", XC)["target"]["key"] == "metatft:m2"


def test_the_target_does_not_switch_once_the_player_is_out():
    b, p = two_comps(), Panel()
    build = lambda w, s, units, hp: p.build(panel_input(bundle=b, match=staged(w, s, *units, health=hp), plan=[]))  # noqa: E731
    assert build(1, "5-1", ABC, 10)["target"]["key"] == "blitz:c_x"
    for w, s in ((2, "5-2"), (3, "5-3"), (4, "5-5")):
        out = build(w, s, XC, 0)
    t = out["target"]
    assert t["key"] == "blitz:c_x" and t["lead"]["frozen"] and out["view"]["status"] is None


# ------------------------------------------------------------------ the in-game lock and the pre-game pins


def test_an_in_game_lock_leaves_the_pins_and_is_the_target_of_its_game_only(tmp_path):
    from cloudpeak.plan import PlanStore

    store = PlanStore(tmp_path / "plan.json", "19")
    assert store.set(["a", "b", "lock:k"], valid_ids={"a", "b", "k"}) == ["a", "b", "lock:k"]
    assert store.pins() == ["a", "b"] and store.lock_for(7) == "k"  # stamped with the game it was made in
    assert store.set(["a", "b", "lock:j"], valid_ids={"a", "b", "j"}) == ["a", "b", "lock:j"]  # a new lock replaces it
    assert store.lock_for(7) == "j" and store.lock_for(None) is None  # between games it does not apply ...
    assert store.get() == ["a", "b"]
    again = PlanStore(tmp_path / "plan.json", "19")  # ... is kept on disk across a restart ...
    assert again.lock_for(7) == "j"
    assert again.lock_for(8) is None and again.get() == ["a", "b"]  # ... and a new game clears it; the pins stay
    assert PlanStore(tmp_path / "plan.json", "19").lock_for(7) is None
    assert store.set(["lock:zzz", "a"], valid_ids={"a"}) == ["a"]  # an unknown comp is not locked


def test_a_plan_that_is_not_saved_starts_from_the_file_and_leaves_it_as_it_is(tmp_path):
    from cloudpeak.plan import PlanStore

    path = tmp_path / "plan.json"
    PlanStore(path, "19").set(["a", "lock:k"])  # saved before any game: the lock waits for the next one
    saved = path.read_bytes()
    store = PlanStore(path, "19", save=False)
    assert store.get() == ["a", "lock:k"] and store.lock_for(7) == "k"  # read, and stamped with a game - in memory
    assert store.set(["a", "b", "lock:j"]) == ["a", "b", "lock:j"] and store.aim() == ["lock:j", "a", "b"]
    assert store.lock_for(8) is None and store.get() == ["a", "b"]  # cleared by another game - in memory
    assert path.read_bytes() == saved and [p.name for p in tmp_path.iterdir()] == ["plan.json"]
    assert PlanStore(path, "19").get() == ["a", "lock:k"]  # the saved plan is what it was

    fresh = PlanStore(tmp_path / "none" / "plan.json", "19", save=False)  # no file: nothing is created either
    assert fresh.set(["a"]) == ["a"] and not (tmp_path / "none").exists()


def test_the_lock_route_takes_the_lock_with_the_pins(tmp_path):
    from fastapi.testclient import TestClient

    from cloudpeak.hub import Hub
    from cloudpeak.plan import PlanStore
    from cloudpeak.server import create_app

    plan = PlanStore(tmp_path / "plan.json", "19")
    app = create_app(hub=Hub(), plan=plan, get_sheets_payload=lambda: {}, valid_comp_ids=lambda: {"a", "blitz:c_x"})
    client = TestClient(app)
    assert client.post("/api/plan", json={"comps": ["a", "lock:blitz:c_x"]}).json() == {"comps": ["a", "lock:blitz:c_x"]}
    assert client.get("/api/plan").json() == {"comps": ["a", "lock:blitz:c_x"]}


def test_the_panel_targets_the_in_game_lock_before_the_pins():
    b = two_comps()
    out = Panel().build(panel_input(bundle=b, match=board(1, *ABC), plan=["lock:metatft:m2", "blitz:c_x"]))
    t = out["target"]
    assert t["key"] == "metatft:m2" and t["pinned"] and t["lock"] == "game" and out["view"]["status"]["state"] == "locked"
    out = Panel().build(panel_input(bundle=b, match=board(1, *XC), plan=["blitz:c_x"]))
    assert out["target"]["key"] == "blitz:c_x" and out["target"]["lock"] == "pin"


def test_a_lock_whose_comp_is_gone_falls_back_to_the_first_pin_and_the_note_names_the_lock():
    b = two_comps()
    t = Panel().build(panel_input(bundle=b, match=board(1, *ABC), plan=["lock:blitz:gone", "metatft:m2"]))["target"]
    assert t["key"] == "metatft:m2" and t["pinned"] and t["lock"] == "pin"
    assert t["note"].startswith("本局锁定的阵容 gone") and "改用置顶的阵容" in t["note"] and "钉选" not in t["note"]
    t = Panel().build(panel_input(bundle=b, match=board(1, *ABC), plan=["lock:blitz:gone", "nope"]))["target"]
    assert not t["pinned"] and "本局锁定的阵容 gone" in t["note"] and "置顶的阵容 nope" in t["note"] and "按分数建议" in t["note"]


def test_the_live_monitor_clears_the_lock_when_the_next_game_starts(tmp_path, monkeypatch):
    mon, hub = monitor(tmp_path, monkeypatch)
    mon.bundle = two_comps()
    mon.plan.set(["blitz:c_x", "lock:metatft:m2"])
    mon.republish()
    assert hub.snapshot()[1]["target"]["key"] == "metatft:m2"
    assert hub.snapshot()[1]["plan"] == ["blitz:c_x", "lock:metatft:m2"]
    mon.match.game_id = 2  # the next game
    mon.match.snapshot = dict(mon.match.snapshot, game_id=2)
    mon.republish()
    state = hub.snapshot()[1]
    assert state["target"]["key"] == "blitz:c_x" and state["target"]["lock"] == "pin"
    assert state["plan"] == ["blitz:c_x"] and mon.plan.pins() == ["blitz:c_x"]


# ------------------------------------------------------------------ what my board has sunk into a comp


class Kinds:
    """The two item lookups ``committed`` asks: ids starting with I are completed items, IT tank items."""

    def item_kind(self, item):
        return "completed" if item.startswith("I") else "component"

    def tank_item(self, item):
        return item.startswith("IT")


def test_a_comp_is_committed_to_by_three_fielded_units_a_two_star_signature_or_its_carry_wearing_two_items():
    from cloudpeak.panel import commit_view, committed

    comp = {"key": "k", "units": [{"id": u} for u in "ABCDEFG"], "signature": ["A"], "carries": ["B"]}
    unit = lambda uid, star=1, items=(): {"id": uid, "star": star, "items": list(items)}  # noqa: E731
    assert committed(comp, [unit("A"), unit("B"), unit("Z")], {}, Kinds()) is None  # two of its units: not yet
    assert committed(comp, [unit("A"), unit("B"), unit("C")], {}, Kinds()) == {"by": "board", "on_board": 3, "of": 7}
    assert committed(comp, [unit("A", 2)], {"A": 2}, Kinds()) == {"by": "anchor", "on_board": 1, "of": 7}
    assert committed(comp, [unit("B", 1, ["I1", "I2"])], {}, Kinds()) == {"by": "items", "on_board": 1, "of": 7}
    assert committed(comp, [unit("B", 1, ["I1", "IT2", "c3"])], {}, Kinds()) is None  # a tank item and a component commit to no comp
    assert committed(comp, [unit("C", 1, ["I1", "I2"])], {}, Kinds()) is None  # not its main carry
    assert commit_view(comp, [unit("A"), unit("Z")], {}, Kinds()) == {"held": False, "by": None, "on_board": 1, "of": 7}
    assert commit_view(comp, [], {}, None) == {"held": False, "by": None, "on_board": 0, "of": 7}


def test_the_target_block_says_whether_the_board_has_anything_sunk_in_the_target():
    b, p = two_comps(), Panel()
    t = p.build(panel_input(bundle=b, match=board(1, *ABC), plan=[], vision={}))["target"]
    assert t["key"] == "blitz:c_x" and t["commit"]["held"] and t["commit"]["by"] == "board" and t["commit"]["on_board"] == 3
    assert p.last["scored"] and p.last["clock"] == ("stage", "3-1")  # what the build judged with stays on the panel, not in the blocks
    t = Panel().build(panel_input(bundle=b, match=board(1, *XC), plan=[], vision={}))["target"]
    assert t["key"] == "metatft:m2" and t["commit"] == {"held": False, "by": None, "on_board": 2, "of": 3}


# ------------------------------------------------------------------ the round before (what may be on the bench)


def test_the_round_memory_bounds_the_bench_to_the_round_before():
    from cloudpeak.panel import RoundMemory, next_rounds

    def m(writes, *ids, game=5):
        return {"game_id": game, "writes": writes, "me": {"board": [{"id": u, "star": 1, "items": []} for u in ids]}}

    # a game seen from its start: what was bought before the first round counts as just bought
    mem = next_rounds(RoundMemory(), m(0), None, {"A": (1, 0, 0)}, None)
    assert mem.near({"A": (1, 0, 0)}) == {"A"}
    mem = next_rounds(mem, m(1, "A"), ("stage", "1-3"), {"A": (1, 0, 0)}, None)  # a new round: nothing on the board before
    mem = next_rounds(mem, m(1, "A"), ("stage", "1-3"), {"A": (1, 0, 0), "B": (1, 0, 0)}, None)  # B bought during it
    assert mem.near({"A": (1, 0, 0), "B": (1, 0, 0)}) == {"B"}  # A was bought before the round before began (and is fielded)
    mem = next_rounds(mem, m(2, "C"), ("stage", "1-4"), {"A": (1, 0, 0), "B": (1, 0, 0)}, None)
    assert mem.near({"A": (1, 0, 0), "B": (1, 0, 0)}) == {"A", "B"}  # A on the board the round before, B bought since it began
    mem = next_rounds(mem, m(3, "C"), ("stage", "2-1"), {"A": (1, 0, 0), "B": (1, 1, 0)}, None)
    assert mem.near({"A": (1, 0, 0), "B": (1, 1, 0)}) == {"C", "B"}  # B starred up since: acquired again
    # a panel started mid-game: the write before's board (same game only), nothing counts as just bought
    prev = m(6, "X", "Y")
    mem = next_rounds(RoundMemory(), m(7, "Y"), ("stage", "3-2"), {"Z": (2, 0, 0)}, prev)
    assert mem.near({"Z": (2, 0, 0)}) == {"X", "Y"}
    mem = next_rounds(RoundMemory(), m(7, "Y"), ("stage", "3-2"), {"Z": (2, 0, 0)}, m(6, "X", game=4))
    assert mem.near({"Z": (2, 0, 0)}) == frozenset()
