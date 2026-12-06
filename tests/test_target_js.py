"""The lock buttons of the panel page (cloudpeak/web), run in Node (tests/js/panel_render.js): an in-game
lock goes next to the pre-game pins as "lock:<key>" and never removes them; unlocking drops only the lock;
a pinned target's button un-pins it; an alternative's 锁定 replaces the old lock. Skipped without Node.
Synthetic data."""

import pytest

from test_panel_js import NODE, run, state


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_an_in_game_lock_keeps_the_pins_and_unlocking_drops_only_the_lock(tmp_path):
    mid = state()
    locked = state(plan=["lock:blitz:alpha"])
    pinned = state(plan=["blitz:beta"])
    assert locked["target"]["lock"] == "game" and pinned["target"]["lock"] == "pin"
    alt = mid["target"]["alternatives"][0]["key"]
    clicks = [
        {"state": "mid", "plan": ["academy_a", "academy_b"], "within": ".alt", "text": "锁定", "label": "alt"},
        {"state": "mid", "plan": ["academy_a", "lock:metatft:9"], "within": ".cc-head", "text": "锁定这套", "label": "target"},
        {"state": "locked", "plan": ["academy_a", "lock:blitz:alpha"], "within": ".cc-head", "text": "解锁", "label": "unlock"},
        {"state": "pinned", "plan": ["blitz:beta", "academy_a"], "within": ".cc-head", "text": "取消置顶", "label": "unpin"},
        {"state": "mid", "plan": ["academy_a"], "within": ".alt", "text": "看卡", "then": {"within": ".cc-head", "text": "锁定这套"}, "label": "card"},
    ]
    res = {c["label"]: c for c in run(tmp_path, {"mid": mid, "locked": locked, "pinned": pinned}, clicks=clicks)["_clicks"]}
    assert all(c["found"] for c in res.values()), res
    assert res["alt"]["posts"][0]["body"]["comps"] == ["academy_a", "academy_b", "lock:" + alt]
    assert res["target"]["posts"][0]["body"]["comps"] == ["academy_a", "lock:" + mid["target"]["key"]]  # the old lock replaced
    assert res["unlock"]["posts"][0]["body"]["comps"] == ["academy_a"]
    assert res["unpin"]["posts"][0]["body"]["comps"] == ["academy_a"]
    # 看卡 then 锁定这套 on the shown card: that comp is locked, the pins stay
    assert res["card"]["then_found"] and res["card"]["after"]["card"]["alt"]
    assert res["card"]["then_posts"][0]["body"]["comps"] == ["academy_a", "lock:" + alt]
