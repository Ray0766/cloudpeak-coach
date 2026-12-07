"""Ray's own board positions (cloudpeak.layouts; Ray 2026-12-07: 一图流上的弈子我要可以自己挪动位置): what a save may hold,
the file, a saved board on a card (moves and swaps; a unit the comp gained since put on its recommended hex or the
nearest free one and named; one it lost left out; the levels' lineups), the route that saves and drops one, and the
recommended board never written over. Synthetic cards."""

from __future__ import annotations

import copy
import json

from fastapi.testclient import TestClient

from cloudpeak import layouts
from cloudpeak.comps import Lookup
from cloudpeak.compcard import level_ups
from cloudpeak.hub import Hub
from cloudpeak.layouts import LayoutStore, apply, apply_saved, clean_spots
from cloudpeak.models import Champion, SetData
from cloudpeak.plan import PlanStore
from cloudpeak.server import create_app

KEY = "blitz:c_one"


def u(uid, row, col, **kw):
    return {"id": uid, "name": uid, "cost": 1, "icon": "/icon/" + uid, "row": row, "col": col, "pos": row * 7 + col if row is not None else None, **kw}


def cells_of(units):
    cells = [[None] * 7 for _ in range(4)]
    for x in units:
        if x["row"] is not None:
            cells[x["row"]][x["col"]] = x["id"]
    return cells


def card(units=None, lineups=None):
    units = units if units is not None else [u("A", 3, 0, carry=True), u("B", 3, 6), u("C", 0, 3), u("D", 0, 2), u("E", None, None)]
    return {"key": KEY, "source": "blitz", "board": {"rows": 4, "cols": 7, "front_row": 0, "shifted_rows": [1, 3], "source": "blitz",
                                                     "cells": cells_of(units)},
            "units": units, "lineups": lineups if lineups is not None else []}


def spot_of(c, uid):
    return next((r, k) for r, row in enumerate(c["board"]["cells"]) for k, x in enumerate(row) if x == uid)


def test_a_save_holds_units_on_hexes_of_the_board_one_a_hex():
    assert clean_spots({"A": [3, 6], "B": (0, 0)}) == {"A": (3, 6), "B": (0, 0)}
    for bad in ({}, None, [], {"A": [4, 0]}, {"A": [0, 7]}, {"A": [-1, 0]}, {"A": [0, 0], "B": [0, 0]}, {"A": [True, 0]},
                {"A": [0]}, {"A": "0,0"}, {"../x": [0, 0]}, {"A": [0.0, 1]}, {f"U{i}": [i // 7, i % 7] for i in range(29)}):
        assert clean_spots(bad) is None, bad


def test_moved_and_swapped_units_stand_where_they_were_put_the_card_given_unchanged():
    c = card()
    before = copy.deepcopy(c)
    out = apply(c, {"A": (3, 6), "B": (3, 0), "C": (1, 1), "D": (0, 2)})  # A and B swapped, C moved to an empty hex
    assert c == before and out is not c  # the panel caches the card it was given
    assert out["board"]["mine"] is True and out["board"]["new"] == []
    assert [spot_of(out, x) for x in "ABCD"] == [(3, 6), (3, 0), (1, 1), (0, 2)]
    assert sum(x is not None for row in out["board"]["cells"] for x in row) == 4
    by = {x["id"]: x for x in out["units"]}
    assert (by["C"]["row"], by["C"]["col"], by["C"]["pos"]) == (1, 1, 8) and by["A"]["carry"] is True
    assert by["E"] == c["units"][4]  # 另带 (no hex) stays off the board
    assert apply(c, None) is c and apply(c, {"Z": (0, 0)}) is c  # nothing saved, or nothing of the save on the board: as it is


def test_after_the_comp_changed_the_kept_units_keep_their_hexes_a_new_one_gets_its_own_or_the_nearest_free_one():
    saved = {"A": (3, 6), "B": (3, 0), "C": (1, 1), "D": (0, 2)}
    # a patch: D left the comp, F joined it on the hex A was put on (its recommended hex 3,6), G on a free one
    now = card([u("A", 3, 0), u("B", 3, 5), u("C", 0, 3), u("F", 3, 6), u("G", 2, 3)])
    out = apply(now, saved)
    assert [spot_of(out, x) for x in "ABC"] == [(3, 6), (3, 0), (1, 1)]
    assert spot_of(out, "F") == (3, 5)  # its hex taken: the nearest free one, that row first (compcard._free)
    assert spot_of(out, "G") == (2, 3)
    assert out["board"]["new"] == ["F", "G"]  # the card says which ones the recommendation placed
    assert "D" not in {x for row in out["board"]["cells"] for x in row}


def test_the_levels_lineups_put_the_saved_units_on_their_hexes_and_the_others_where_their_lineup_has_them():
    lu4 = {"level": 4, "cells": cells_of([u("C", 0, 3), u("X", 1, 1)]), "units": [u("C", 0, 3), u("X", 1, 1)], "thin": False}
    lu9 = {"level": 9, "cells": cells_of([u("Y", 2, 2)]), "units": [u("Y", 2, 2)], "thin": False}
    out = apply(card(lineups=[lu4, lu9]), {"A": (3, 6), "B": (3, 0), "C": (1, 1), "D": (0, 2)})
    l4 = out["lineups"][0]
    assert l4["cells"][1][1] == "C" and l4["cells"][1][0] == "X" and l4["cells"][0][3] is None
    assert [(x["id"], x["row"], x["col"]) for x in l4["units"]] == [("C", 1, 1), ("X", 1, 0)]
    assert out["lineups"][1] is lu9  # none of the saved units in it: as it is


def test_the_levels_past_the_board_say_where_an_added_unit_stands_on_the_moved_lineup():
    sd = SetData(set_key="19", champions=[Champion(id=x, names={"zh_cn": x}, cost=1) for x in "ABCDXY"])
    lk = Lookup(sd)
    final = [u("A", 3, 0), u("B", 3, 6)]
    lu3 = {"level": 3, "stage": None, "cells": cells_of([u("A", 3, 0), u("B", 3, 6), u("X", 0, 5)]), "boards": 50, "avg_place": 4.0,
           "thin": False, "units": [u("A", 3, 0), u("B", 3, 6), u("X", 0, 5)]}
    c = card(final, [lu3])
    c["level_ups"] = level_ups(c, lk)
    add = c["level_ups"]["levels"][0]["adds"][0]
    assert (add["id"], add["row"], add["col"], add["where"]) == ("X", 0, 5, "前排")
    try:
        store = LayoutStore(None, "19")
        store.save(KEY, {"A": (0, 5), "B": (0, 6)})
        layouts.use(store)
        out = apply_saved(c, lk)
    finally:
        layouts.use(None)
    add = out["level_ups"]["levels"][0]["adds"][0]
    assert (add["id"], add["row"], add["col"], add["where"]) == ("X", 0, 4, "前排")  # A took its hex: the nearest free one
    assert out["lineups"][0]["cells"][0][4:] == ["X", "A", "B"]
    assert apply_saved(c, lk) is c  # no store in use: the recommended board


def test_the_file_keeps_each_sets_saves_and_a_reset_drops_one(tmp_path):
    p = tmp_path / "data" / layouts.FILE_NAME
    s = LayoutStore(p, "19")
    assert s.get(KEY) is None and s.version == 0 and not p.exists()
    s.save(KEY, {"A": (3, 6), "B": (3, 0)})
    s.save("metatft:42", {"C": (0, 0)})
    assert s.version == 2
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["format"] == layouts.FORMAT and data["sets"]["19"][KEY]["spots"] == {"A": [3, 6], "B": [3, 0]}
    assert set(data["sets"]["19"][KEY]) == {"spots", "saved"}
    # another set's saves stay; a broken entry in the file is left out
    data["sets"]["18"] = {"blitz:old": {"spots": {"Q": [1, 1]}}, "blitz:bad": {"spots": {"Q": [9, 9]}}}
    p.write_text(json.dumps(data), encoding="utf-8")
    t = LayoutStore(p, "19")
    assert t.get(KEY) == {"A": (3, 6), "B": (3, 0)} and t.get("blitz:old") is None
    assert t.reset(KEY) is True and t.reset(KEY) is False and t.get(KEY) is None and t.version == 1
    left = json.loads(p.read_text(encoding="utf-8"))["sets"]
    assert set(left["19"]) == {"metatft:42"} and set(left["18"]) == {"blitz:old"}
    assert LayoutStore(tmp_path / "none.json", "19").get(KEY) is None
    (tmp_path / "junk.json").write_text("not json", encoding="utf-8")
    assert LayoutStore(tmp_path / "junk.json", "19").get(KEY) is None


def test_the_route_saves_a_board_of_the_cards_own_units_and_drops_it(tmp_path):
    store = LayoutStore(tmp_path / layouts.FILE_NAME, "19")
    base = card()

    def comp_card(key):
        return apply(base, store.get(key)) if key == KEY else None

    c = TestClient(create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=lambda: {},
                              valid_comp_ids=lambda: set(), comp_card=comp_card, layout_store=store))
    own = {"origin": "http://testserver"}
    moved = {"A": [3, 6], "B": [3, 0], "C": [1, 1], "D": [0, 2]}
    r = c.post("/api/layout", json={"key": KEY, "spots": moved}, headers=own)
    assert r.status_code == 200 and r.json()["card"]["board"]["mine"] is True
    assert store.get(KEY) == {k: tuple(v) for k, v in moved.items()}
    # a unit not on the card's board, one missing, a bad hex, an unknown comp, another origin: refused, nothing saved
    for body, code in (({"key": KEY, "spots": {**moved, "E": [2, 2]}}, 400), ({"key": KEY, "spots": {"A": [3, 6]}}, 400),
                       ({"key": KEY, "spots": {**moved, "A": [3, 0]}}, 400), ({"key": "blitz:none", "spots": moved}, 404),
                       ({"key": "../x", "spots": moved}, 400)):
        assert c.post("/api/layout", json=body, headers=own).status_code == code, body
    assert c.post("/api/layout", json={"key": KEY, "spots": moved}, headers={"origin": "http://evil.example"}).status_code == 403
    assert store.version == 1
    r = c.post("/api/layout", json={"key": KEY, "reset": True}, headers=own)
    assert r.status_code == 200 and "mine" not in r.json()["card"]["board"] and store.get(KEY) is None
    assert r.json()["card"]["board"]["cells"] == base["board"]["cells"]  # the recommended board, as it always was
    plain = TestClient(create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan2.json", "19"), get_sheets_payload=lambda: {},
                                  valid_comp_ids=lambda: set(), comp_card=comp_card))
    assert plain.post("/api/layout", json={"key": KEY, "reset": True}, headers=own).status_code == 404  # not enabled


def test_the_panels_target_card_and_any_comps_card_show_the_saved_board_and_a_new_save_draws_it_again():
    """Every board of a comp comes from panel.card_for: the game page's and the strip's target card (built once per key and
    cached: the store's version is in that key) and the card any page asks for (/api/compcard). Synthetic data: beta
    has E front, F back."""
    from cloudpeak.panel import Panel, card_for
    from test_integrate import inp

    p = inp(plan=["lock:blitz:beta"])
    panel = Panel()
    first = panel.build(p)["compcard"]
    assert first["key"] == "blitz:beta" and "mine" not in first["board"] and first["board"]["cells"][0][0] == "E"
    store = LayoutStore(None, "19")
    layouts.use(store)  # (conftest drops it after the test)
    store.save("blitz:beta", {"E": (1, 3), "F": (3, 6)})
    again = panel.build(p)["compcard"]
    assert again["board"]["mine"] is True and again["board"]["cells"][1][3] == "E" and again["board"]["cells"][3][6] == "F"
    assert card_for(p, "blitz:beta")["board"]["cells"] == again["board"]["cells"]
    store.reset("blitz:beta")
    assert panel.build(p)["compcard"]["board"]["cells"] == first["board"]["cells"]
