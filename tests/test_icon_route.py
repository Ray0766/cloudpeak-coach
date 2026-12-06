"""The panel's icon route: cached champion portraits and item / augment icons by id. Synthetic files."""

import cv2
import numpy as np
from fastapi.testclient import TestClient

from cloudpeak.hub import Hub
from cloudpeak.plan import PlanStore
from cloudpeak.server import create_app


def png(size):
    return cv2.imencode(".png", np.full((size, size, 3), 120, np.uint8))[1].tobytes()


def client(tmp_path):
    app = create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=lambda: {},
                     valid_comp_ids=set, icon_dir=tmp_path / "icons")
    return TestClient(app)


def test_icon_route_serves_a_cached_portrait_with_caching(tmp_path):
    folder = tmp_path / "icons" / "champions"
    folder.mkdir(parents=True)
    data = png(16)
    (folder / "DA_Alpha19.png").write_bytes(data)
    c = client(tmp_path)
    r = c.get("/api/icon/champions/DA_Alpha19")
    assert r.status_code == 200 and r.content == data and r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == f"public, max-age={86400}" and "x-icon-missing" not in r.headers
    again = c.get("/api/icon/champions/DA_Alpha19", headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304 and again.content == b""


def test_icon_route_answers_a_placeholder_when_not_cached(tmp_path):
    r = client(tmp_path).get("/api/icon/items/DA_Nothing")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert r.headers["x-icon-missing"] == "1" and r.headers["cache-control"] == "no-store"
    plus = client(tmp_path).get("/api/icon/augments/DA_AllThatShimmers%2B")  # a real id shape with "+"
    assert plus.status_code == 200 and plus.headers["x-icon-missing"] == "1"


def test_icon_route_refuses_other_kinds_traversal_and_cross_site(tmp_path):
    (tmp_path / "secret.png").write_bytes(png(4))
    (tmp_path / "icons" / "items").mkdir(parents=True)
    (tmp_path / "icons" / "items" / "DA_X.png").write_bytes(png(4))
    c = client(tmp_path)
    for url in ("/api/icon/frames/DA_X", "/api/icon/items/..%2F..%2Fsecret", "/api/icon/items/..", "/api/icon/items/DA_X.png",
                "/api/icon/items/%2E%2E", "/api/icon/items/a%5C..%5Csecret", "/api/icon/items/" + "a" * 121):
        r = c.get(url)
        assert r.status_code == 404 and r.headers["content-type"].startswith("application/json"), url
    assert c.get("/api/icon/items/DA_X", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.get("/api/icon/items/DA_X", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200
