"""An augment's icon in its tier's colours (cloudpeak/augicon.py, /api/icon/augments/<id>?tier=). Synthetic textures
packed the way the game's are: red the glyph, green the lines inside it, blue the glow round it."""

import cv2
import numpy as np
from fastapi.testclient import TestClient

from cloudpeak import augicon
from cloudpeak.hub import Hub
from cloudpeak.plan import PlanStore
from cloudpeak.server import create_app


def packed(size=64):
    """A packed texture (BGR): a glyph bar near the top and one near the bottom (red), a line inside the top one (green),
    glow round both (blue)."""
    img = np.zeros((size, size, 3), np.uint8)
    img[4:size - 4, 4:size - 4, 0] = 255                      # glow (blue)
    img[8:16, 12:52, 2] = 255                                  # glyph near the top (red)
    img[48:56, 12:52, 2] = 255                                 # glyph near the bottom
    img[11:13, 12:52, 1] = 255                                 # a line inside the top glyph (green)
    img[8:16, 12:52, 0] = 255                                  # the glow runs under the glyph, as in the game's
    img[48:56, 12:52, 0] = 255
    return img


def rgba(png):
    return cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)


def test_a_packed_texture_is_recognised_and_an_ordinary_picture_is_not():
    assert augicon.is_packed(packed())
    picture = np.zeros((64, 64, 3), np.uint8)
    picture[:, :, 2] = 200                                     # red with no glow under it: a coloured picture
    picture[:, :, 1] = 90
    assert not augicon.is_packed(picture)


def test_each_tier_colours_the_glyph_its_own_way_on_a_transparent_ground():
    tex = packed()
    out = {t: augicon.tint_array(tex, t) for t in ("silver", "gold", "prismatic", None)}
    for t, a in out.items():
        assert a.shape == (64, 64, 4) and a[0, 0, 3] == 0, t       # nothing there: transparent
        assert a[10, 30, 3] == 255 and 0 < a[30, 30, 3] < 128, t  # the glyph solid, the glow faint
    top = {t: a[9, 30, 2::-1].astype(int) for t, a in out.items()}  # RGB of the top glyph
    low = {t: a[54, 30, 2::-1].astype(int) for t, a in out.items()}
    r, g, b = top["gold"]
    assert r > 200 and g > 150 and b < 90                       # gold: yellow
    assert low["gold"][1] < top["gold"][1]                      # turning amber toward the bottom
    r, g, b = top["silver"]
    assert b > r and abs(int(g) - int(r)) < 40 and r > 150     # silver: a light, cool grey
    assert sum(low["silver"]) < sum(top["silver"]) - 150        # darker toward the bottom
    assert top["prismatic"][2] > 200 and top["prismatic"][0] > 150  # prismatic: a pale lilac-white
    row = out["prismatic"][9, 12:52, :3].astype(int)
    assert np.ptp(row, axis=0).max() > 12                       # with a sheen across it, not one flat colour
    assert out["gold"][12, 30, 0] > out["gold"][9, 30, 0]       # gold's inner line paler (more blue) than its fill


def test_tint_png_leaves_a_picture_or_unreadable_bytes_as_they_were():
    pic = np.zeros((32, 32, 3), np.uint8)
    pic[:, :, 2] = 220
    data = cv2.imencode(".png", pic)[1].tobytes()
    assert augicon.tint_png(data, "gold") == data
    assert augicon.tint_png(b"not a png", "gold") == b"not a png"
    tinted = rgba(augicon.tint_png(cv2.imencode(".png", packed())[1].tobytes(), "gold"))
    assert tinted.shape == (64, 64, 4)
    assert augicon.tier_of("gold") == "gold" and augicon.tier_of("bronze") == augicon.PLAIN and augicon.tier_of(None) == augicon.PLAIN


def client(tmp_path):
    app = create_app(hub=Hub(), plan=PlanStore(tmp_path / "plan.json", "19"), get_sheets_payload=lambda: {},
                     valid_comp_ids=set, icon_dir=tmp_path / "icons")
    return TestClient(app)


def test_the_icon_route_serves_an_augment_in_its_tier_and_the_file_as_cached_without_one(tmp_path):
    folder = tmp_path / "icons" / "augments"
    folder.mkdir(parents=True)
    raw = cv2.imencode(".png", packed())[1].tobytes()
    (folder / "DA_Test.png").write_bytes(raw)
    c = client(tmp_path)
    plain = c.get("/api/icon/augments/DA_Test")
    assert plain.status_code == 200 and plain.content == raw     # no tier: the cached file
    gold = c.get("/api/icon/augments/DA_Test?tier=gold")
    assert gold.status_code == 200 and gold.headers["content-type"] == "image/png" and rgba(gold.content).shape == (64, 64, 4)
    silver = c.get("/api/icon/augments/DA_Test?tier=silver")
    assert gold.content != silver.content and gold.headers["etag"] != silver.headers["etag"] != plain.headers["etag"]
    assert f"-gold-{augicon.VERSION}" in gold.headers["etag"]
    again = c.get("/api/icon/augments/DA_Test?tier=gold", headers={"If-None-Match": gold.headers["etag"]})
    assert again.status_code == 304
    odd = c.get("/api/icon/augments/DA_Test?tier=bronze")       # a tier it does not know: the neutral grey
    assert odd.status_code == 200 and "-plain-" in odd.headers["etag"]
    assert (folder / "DA_Test.png").read_bytes() == raw          # the cache untouched (the screen readers use it)
    items = tmp_path / "icons" / "items"
    items.mkdir()
    (items / "I_X.png").write_bytes(raw)
    assert c.get("/api/icon/items/I_X?tier=gold").content == raw  # only augments are coloured
