"""Browse distinct statistical rosters without rewriting the coach's picks or the bundles."""

from copy import deepcopy

from cloudpeak.comps import Lookup, candidates
from cloudpeak.home import stat_comps
from cloudpeak.panel import PanelInput, card_for
from cloudpeak.variants import variant_card, variant_rows

from test_hand import blitz_comp, bunit, setdata


def _sources():
    def guide(key, units, tier, avg, games):
        c = blitz_comp(key, [bunit(u) for u in units], avg=avg, games=games,
                       name_ids=["T_Alpha", "D"], carry_units=["D"])
        c["stats"].update(tier=tier, top4=0.62, win=0.15, pick_rate=0.4)
        return c

    head = guide("head", "ABCD", 1, 3.0, 5000)
    head["metatft"] = {"id": "linked", "overlap": 1.0}  # the cached overlap predates a roster change
    blitz = {"comps": [head, guide("alt", "ABDE", 2, 4.0, 350), guide("reorder", "DCBA", 2, 4.1, 250)]}
    meta = {"comps": [
        {"id": "linked", "units": list("ABDF"), "avg_place": 3.7, "games": 780, "name_parts": ["T_Alpha", "D"]},
        {"id": "twin", "units": list("ABDG"), "avg_place": 3.9, "games": 200, "name_parts": ["T_Alpha", "D"]},
        {"id": "items", "units": list("ABCD"), "avg_place": 4.1, "games": 240, "name_parts": ["T_Alpha", "D"],
         "builds": [{"unit": "J", "items": ["I_Blade"], "games": 10}]},
    ]}
    return setdata(), meta, blitz


def test_recover_distinct_folded_and_linked_boards_without_changing_the_recommendations():
    sd, meta, blitz = _sources()
    heads = stat_comps(blitz, meta, Lookup(sd))
    assert [r["key"] for r in heads] == ["blitz:head"]
    assert {v["key"] for v in heads[0]["variants"]} == {"blitz:alt", "blitz:reorder", "metatft:twin", "metatft:items"}
    original = deepcopy((meta, blitz, heads))
    rows = variant_rows(sd, meta, blitz, heads)
    assert (meta, blitz, heads) == original
    # Changing order, or showing a unit only in someone's alternative builds, adds no new roster.
    assert [r["key"] for r in rows] == ["metatft:linked", "metatft:twin", "blitz:alt"]
    assert all(r["variant_of"] == "blitz:head" and r["variants"] == [] and r["card"] == r["key"] for r in rows)
    linked, twin, alt = rows
    assert (linked["games"], linked["avg_place"], linked["tier"], linked["tier_from"]) == (780, 3.7, "A", "metatft_avg")
    assert (twin["games"], twin["top4"], twin.get("win"), twin.get("pick")) == (200, None, None, None)
    assert (alt["games"], alt["top4"], alt["win"], alt["pick"]) == (350, 0.62, 0.15, 0.05)
    assert alt["carry"]["id"] == "D" and alt["traits"][0]["id"] == "T_Alpha"


def test_explicit_metatft_keys_show_the_exact_roster_even_if_a_blitz_copy_has_its_name():
    sd, meta, blitz = _sources()
    cands = candidates(meta, blitz, sd)
    inp = PanelInput(sd, bundle=meta, blitz=blitz)
    assert card_for(inp, "metatft:twin", cands)["key"] == "blitz:head"
    assert not any(c["key"] == "metatft:linked" for c in cands)
    for row in variant_rows(sd, meta, blitz, stat_comps(blitz, meta, Lookup(sd))):
        card = variant_card(inp, row["card"], cands)
        assert card["key"] == row["key"] and "twin_of" not in card
        assert {u["id"] for u in card["units"]} == {u["id"] for u in row["units"]}
        assert card["stats"]["games"] == row["games"]
    assert variant_card(inp, "metatft:missing", cands) is None
    # The coach still prefers its Blitz card with a placement grid.
    assert card_for(inp, "metatft:twin", cands)["key"] == "blitz:head"


def test_a_stale_link_cannot_attach_a_different_comp_or_suppress_a_real_board():
    sd, meta, blitz = _sources()
    meta["comps"][0]["units"] = list("GHIJ")
    rows = variant_rows(sd, meta, blitz, stat_comps(blitz, meta, Lookup(sd)))
    assert next(r for r in rows if r["key"] == "metatft:linked")["variant_of"] is None


def test_missing_sources_and_boards_with_no_statistics():
    sd, _, blitz = _sources()
    assert variant_rows(sd, None, None, []) == []
    blitz["comps"][1]["stats"] = {}
    assert variant_rows(sd, None, blitz, stat_comps(blitz, None, Lookup(sd))) == []
