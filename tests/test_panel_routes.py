"""The routes behind the panel's portraits and on-demand comp cards: /api/icons lists the cached icon ids
per kind (the panel draws the name for the rest), /api/compcard answers one comp's card. Synthetic data."""

from fastapi.testclient import TestClient

from cloudpeak.hub import Hub
from cloudpeak.plan import PlanStore
from cloudpeak.server import create_app


def app(tmp_path, card=None):
    return TestClient(create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=lambda: {},
                                 valid_comp_ids=lambda: set(), icon_dir=tmp_path / "icons", comp_card=card))


def test_the_icon_index_lists_the_cached_ids_per_kind(tmp_path):
    (tmp_path / "icons" / "champions").mkdir(parents=True)
    (tmp_path / "icons" / "champions" / "DA_Unit1.png").write_bytes(b"\x89PNG")
    (tmp_path / "icons" / "champions" / "notes.txt").write_text("x")
    (tmp_path / "icons" / "items").mkdir()
    (tmp_path / "icons" / "items" / "DA_Item+.png").write_bytes(b"\x89PNG")
    r = app(tmp_path).get("/api/icons")
    assert r.status_code == 200
    assert r.json() == {"champions": ["DA_Unit1"], "items": ["DA_Item+"], "augments": [], "armory_items": []}
    assert app(tmp_path).get("/api/icons", headers={"sec-fetch-site": "cross-site"}).status_code == 403


def test_the_comp_card_route_answers_a_card_a_404_or_a_400(tmp_path):
    asked = []

    def card(key):
        asked.append(key)
        return {"key": key, "name": "卡"} if key == "blitz:beta" else None

    c = app(tmp_path, card)
    assert c.get("/api/compcard", params={"key": "blitz:beta"}).json() == {"key": "blitz:beta", "name": "卡"}
    assert c.get("/api/compcard", params={"key": "academy:nope"}).status_code == 404
    assert c.get("/api/compcard", params={"key": "../x/y"}).status_code == 400
    assert c.get("/api/compcard").status_code == 400
    assert asked == ["blitz:beta", "academy:nope"]
    assert app(tmp_path).get("/api/compcard", params={"key": "blitz:beta"}).status_code == 404  # not enabled
