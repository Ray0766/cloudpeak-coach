"""The panel wiring of the hand (augments, emblems, Spatula / Frying Pan), the craft advice, the augment
standing and fit inputs, the fast-9 hint and the target's comp card. All fixtures are synthetic
(made-up units, traits, items, augments, comps)."""

import copy

from cloudpeak.panel import CARD_FIELDS, Panel, PanelInput, decorate_offer_cards, hand_of, lobby_ranks_of
from cloudpeak.perceive import HudState

from test_hand import BLITZ, META, SPAT, setdata

MID = "m_beta"  # a MetaTFT comp linked to the Blitz "beta" comp (for the fast-9 list and the guides)


def bundle():
    b = copy.deepcopy(META)
    b["comps"] = [{"id": MID, "units": ["C", "E", "F", "A"], "avg_place": 4.1, "games": 900, "name_parts": ["T_Beta", "F"],
                   "levelling": "Fast 9", "traits": ["T_Beta_1"], "builds": []}]
    return b


def blitz():
    b = copy.deepcopy(BLITZ)
    for c in b["comps"]:
        c["metatft"] = {"id": MID, "overlap": 1.0} if c["id"] == "beta" else None
    b["comps"][1]["strategy"] = {"type": "fast_9", "level_stage": {"4": "2-1", "8": "4-2", "9": "5-1"}, "level_rolling_gold": {"9": 30}}
    b["comps"][1]["units_positions"] = [{"id": "F", "position": 21}, {"id": "E", "position": 0}]
    return b


def match(board=None):
    me = board if board is not None else [{"id": "C", "star": 2, "items": ["T_Beta_Emblem"]}, {"id": "E", "star": 1, "items": []},
                                          {"id": "G", "star": 1, "items": ["C_Rod"]}]
    return {
        "game_id": 7, "last_write": {"write": 4, "length_s": 900, "stage": "3-2", "alive": 3},
        "me": {"slot": 0, "health": 70, "alive": True, "standing": 2, "board": me},
        "players": [
            {"slot": 0, "key": "k0", "name": "me", "me": True, "health": 70, "alive": True, "units": me},
            {"slot": 1, "key": "k1", "name": "p1", "me": False, "health": 60, "alive": True, "units": [{"id": "J", "star": 2, "items": []}]},
            {"slot": 2, "key": "k2", "name": "p2", "me": False, "health": 40, "alive": True, "units": [{"id": "A", "star": 1, "items": []}]},
        ],
    }


def bench(*ids):
    return {"value": [{"slot": i + 1, "empty": False, "id": x, "name": x, "score": 0.9, "alternatives": []} for i, x in enumerate(ids)],
            "confidence": 0.9, "source": "screen", "stage": "3-2"}


def inp(**kw):
    base = dict(setdata=setdata(), bundle=bundle(), blitz=blitz(), match=match(),
                hud=HudState(stage="3-2", gold=40, level=6, xp=[4, 36], hp=70, streak=2),
                vision={"bench": bench(SPAT, "C_Belt")}, picks=[{"stage": "2-1", "id": "AUG_Beta", "name": "贝塔之力"}])
    base.update(kw)
    return PanelInput(**base)


def test_the_hand_moves_the_scores_and_reaches_the_comps_target_and_items_blocks():
    out = Panel().build(inp())
    c = out["comps"]
    # what I hold: the picked augment, the emblem on my board, the Spatula and Belt on the bench
    assert [a["id"] for a in c["hand"]["augments"]] == ["AUG_Beta"]
    assert [e["item"] for e in c["hand"]["emblems"]] == ["T_Beta_Emblem"]
    assert [b["id"] for b in c["hand"]["bases"]] == [SPAT] and c["hand"]["bench_read"] is True
    beta = next(r for r in c["ranked"] if r["key"] == "blitz:beta")
    assert beta["breakdown"]["augments"]["points"] > 0 and beta["breakdown"]["emblems"]["points"] > 0
    assert "海克斯契合" in beta["why"]
    assert any(r["trait"] == "T_Beta" for r in c["emblem_comps"])  # "有转职玩什么"
    # the target block carries the hand's terms with their reasons, the alternatives their faces
    t = out["target"]
    assert t["key"] == "blitz:beta" and set(t["hand"]) == {"augments", "emblems", "carry"}
    assert t["hand"]["emblems"]["reasons"] and t["why"]
    assert all("faces" in a and "hand" in a for a in t["alternatives"])
    # the craft advice for the target: the Spatula in hand, what it makes, who holds it
    craft = out["items"]["craft"]
    assert craft["target"]["key"] == "blitz:beta" and [b["id"] for b in craft["bases"]] == [SPAT]
    assert craft["bases"][0]["advice"] and craft["bases"][0]["options"]
    assert [e["item"] for e in craft["emblems"]] == ["T_Beta_Emblem"]


def test_without_the_hand_the_blocks_score_as_before():
    p = inp()
    with_hand = Panel().build(p)
    out = Panel().build(inp(picks=None, vision={}, match=match([{"id": "C", "star": 2, "items": []}, {"id": "E", "star": 1, "items": []}])))
    assert out["comps"]["hand"]["augments"] == [] and out["comps"]["hand"]["bench_read"] is False
    assert out["items"]["craft"]["bases"] == []
    # outside a game there is no hand at all
    assert hand_of(PanelInput(setdata=setdata())) is None
    idle = Panel().build(PanelInput(setdata=setdata(), bundle=bundle(), blitz=blitz()))
    assert idle["comps"]["hand"] is None and idle["comps"]["emblem_comps"] is None
    assert with_hand["comps"]["hand"]["bases"]


def test_once_the_player_is_out_no_fast9_craft_hand_terms_or_emblem_comps_are_offered():
    m = match()
    m["me"].update(health=-3, alive=False)
    m["players"][0].update(health=-3, alive=False)
    out = Panel().build(inp(match=m))
    assert out["econ"]["fast9"] is None and out["items"]["craft"] is None
    assert out["comps"]["hand"] is None and out["comps"]["emblem_comps"] is None and out["target"]["hand"] is None
    for block in ("econ", "items", "comps"):
        assert out[block]["out_note"].startswith("你已出局")
    alive = Panel().build(inp())
    assert alive["econ"]["fast9"] is not None and alive["items"]["craft"] and alive["comps"]["emblem_comps"]
    assert all("out_note" not in alive[b] for b in ("econ", "items", "comps"))


def test_the_target_has_its_comp_card_and_the_econ_block_its_fast9_hint():
    out = Panel().build(inp())
    card = out["compcard"]
    assert card["key"] == out["target"]["key"] == "blitz:beta"
    assert card["board"]["cells"][3][0] == "F" and card["board"]["cells"][0][0] == "E"  # row 0 = front
    assert card["units"][0]["icon"].startswith("/api/icon/champions/")
    assert "fast9" in out["econ"] and out["econ"]["fast9"]["verdict"] in ("open", "not_now", "closed", "unknown")
    assert any(x["id"] == MID or x["id"] == "beta" for x in out["econ"]["fast9"]["comps"])
    # no target: no card
    assert Panel().build(PanelInput(setdata=setdata()))["compcard"] is None


def test_the_augment_scoring_gets_the_lobby_ranks_and_guides_and_the_cards_their_strength_class():
    seen = {}
    import cloudpeak.augments as aug_mod

    real = aug_mod.augments_state

    def spy(*a, **k):
        seen.update(k)
        return real(*a, **k)

    guides = {MID: {"title": "F > Beta", "tiers": {"AUG_Beta": "S"}, "distance": 0.1}}
    aug_mod.augments_state = spy
    try:
        from cloudpeak.detect import OfferTracker
        from cloudpeak.models import AugmentMatch, Offer

        t = OfferTracker(confirm_frames=1)
        t.update(Offer(options=[AugmentMatch(augment_id=i, score=100.0, ocr_text=i, box=(n * 900.0, 800.0, n * 900.0 + 400, 860.0))
                                for n, i in enumerate(("AUG_Beta", "AUG_Gold", "AUG_BetaCrown"))]), 10.0)
        out = Panel().build(inp(offer=t.snapshot(), comp_guides=guides))
    finally:
        aug_mod.augments_state = real
    assert seen["comp_guides"] is guides
    assert set(seen["lobby_ranks"]) == {0, 1, 2} and all("strength_rank" in v for v in seen["lobby_ranks"].values())
    assert lobby_ranks_of(out["scout"]) == seen["lobby_ranks"]
    assert "strength_class" in CARD_FIELDS and out["augments"]["strength"]["state"]
    content = {"offer": {"options": [{"slot": c["slot"], "id": c["id"]} for c in out["augments"]["cards"]]}, "last_offer": None}
    decorate_offer_cards(content, out["recommend"], out["augments"], bundle())
    assert all(o.get("strength_class", {}).get("name") for o in content["offer"]["options"])


def test_a_metatft_target_with_a_blitz_comp_of_its_name_gets_the_blitz_card_and_craft_and_the_lead_reaches_the_craft(monkeypatch):
    """MetaTFT "贝塔 · 单位F" (not linked to the Blitz comp of that name): its card and craft advice come
    from the Blitz copy (board, emblem rows); the suggested target's lead holds the craft back."""
    b = bundle()
    b["comps"].append({"id": "m_twin", "units": ["C", "E", "F", "B"], "avg_place": 4.3, "games": 700, "name_parts": ["T_Beta", "F"],
                       "levelling": "lvl 7", "traits": ["T_Beta_1"], "builds": []})
    out = Panel().build(inp(bundle=b, plan=["metatft:m_twin"]))
    assert out["target"]["key"] == "metatft:m_twin"
    card = out["compcard"]
    assert card["key"] == "blitz:beta" and card["twin_of"] == "metatft:m_twin" and "Blitz 同名阵容" in card["notes"][0]
    assert out["items"]["craft"]["target"]["key"] == "blitz:beta"
    assert out["items"]["craft"]["bases"][0]["best"]["blitz"] is not None  # beta's Blitz emblem row
    # the target block's lead reaches the craft advice (a suggestion that leads narrowly holds the craft back)
    import cloudpeak.items as items_mod

    seen = {}
    real = items_mod.items_state

    def spy(*a, **k):
        seen["lead"] = k.get("lead")
        return real(*a, **k)

    monkeypatch.setattr(items_mod, "items_state", spy)
    out = Panel().build(inp())
    assert seen["lead"] == out["target"]["lead"] and seen["lead"]["state"] in ("leading", "kept", "challenged")
    assert out["items"]["craft"]["wait"] == ("目标领先不多" if seen["lead"]["narrow"] and seen["lead"]["state"] != "challenged" else
                                             out["items"]["craft"]["wait"])


def test_the_on_demand_card_of_a_metatft_comp_with_a_blitz_comp_of_its_name_is_the_blitz_copy_as_on_the_target(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import cloudpeak.augments as aug_mod
    import cloudpeak.cli as cli
    import cloudpeak.compcard as compcard
    from cloudpeak.config import DEFAULTS
    from cloudpeak.hub import Hub
    from cloudpeak.models import Sheets
    from cloudpeak.plan import PlanStore

    monkeypatch.setattr(compcard, "load_blitz_raw", lambda key: {})
    monkeypatch.setattr(aug_mod, "load_comp_guides", lambda **kw: None)
    b = bundle()
    b["comps"].append({"id": "m_twin", "units": ["C", "E", "F", "B"], "avg_place": 4.3, "games": 700, "name_parts": ["T_Beta", "F"],
                       "levelling": "lvl 7", "traits": ["T_Beta_1"], "builds": []})
    cache = type("C", (), {"get": staticmethod(lambda: Sheets(set_key="19"))})()
    hub = Hub()
    app = cli._build_app(DEFAULTS, "19", setdata(), hub, PlanStore(tmp_path / "p.json", "19"), cache, lambda: None,
                         get_bundles=lambda: (b, blitz()))
    c = TestClient(app)
    card = c.get("/api/compcard", params={"key": "metatft:m_twin"}).json()
    assert card["key"] == "blitz:beta" and card["twin_of"] == "metatft:m_twin" and "Blitz 同名阵容" in card["notes"][0]
    assert c.get("/api/compcard", params={"key": "blitz:gamma"}).json()["key"] == "blitz:gamma"  # other keys as before
    hub.publish({"live_enabled": False})
    exact = c.get("/api/compcard", params={"key": "metatft:m_twin"}).json()
    assert exact["key"] == "metatft:m_twin" and not exact.get("twin_of")
    hub.publish({"live_enabled": True})
    assert c.get("/api/compcard", params={"key": "metatft:m_twin"}).json()["key"] == "blitz:beta"
