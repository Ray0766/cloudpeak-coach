"""The manual planner uses the same set and team codes as comp cards, without consulting a game."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from cloudpeak.models import Champion, SetData, Trait
from cloudpeak.plannerdata import planner_payload
from cloudpeak.pool import planner_code

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def roster():
    return SetData(
        set_key="19", patch="test",
        champions=[
            Champion(id="A", names={"zh_cn": "甲"}, cost=1, traits=["DA_KDA19", "G", "G"], role="MagicTank", planner_code="3fa"),
            Champion(id="B", names={"zh_cn": "乙"}, cost=2, traits=["G"], planner_code="41b"),
            Champion(id="C", names={"zh_cn": "乙"}, cost=4, traits=["X"], planner_code="41c", unlockable=True),
            Champion(id="D", cost=3, traits=["X"], planner_code="000"),
            Champion(id="E", cost=3, traits=["G"], planner_code="fee"),
            Champion(id="F", cost=3, traits=["G"], planner_code="fee"),
            Champion(id="Summon", cost=1, shop_unit=False),
        ],
        traits=[
            Trait(id="G", names={"zh_cn": "护卫"}, breakpoints=[4, 2, 2, 0]),
            Trait(id="DA_KDA19", names={"zh_cn": "K/DA"}, breakpoints=[3, 5, 7]),
            Trait(id="X", names={"zh_cn": "乐队"}, breakpoints=[], units=["C", "D", "A"]),
        ])


def test_planner_uses_native_traits_and_distinguishes_same_name_variants():
    data = planner_payload(roster())
    units = {u["id"]: u for u in data["units"]}
    assert set(units) == set("ABCDEF") and units["A"]["front"] and units["C"]["unlock"]
    assert units["A"]["traits"] == ["DA_KDA19", "G"]  # a conditional guest membership is not a native trait
    assert units["B"]["label"] == "乙 · 护卫" and units["C"]["label"] == "乙 · 乐队"
    assert units["D"]["code"] is None and units["E"]["code"] == units["F"]["code"]
    traits = {t["id"]: t for t in data["traits"]}
    assert traits["DA_KDA19"]["stars"] and not traits["G"]["stars"]
    assert traits["G"]["steps"] == [2, 4] and not traits["X"]["steps"]


@pytest.mark.skipif(not NODE, reason="Node.js is not installed")
def test_planner_interaction_drafts_traits_and_team_codes():
    sd = roster()
    payload = {"data": planner_payload(sd), "expected": planner_code(["A", "B"], sd)}
    result = subprocess.run([NODE, str(ROOT / "tests/js/planner.js"), str(ROOT / "cloudpeak/web")],
                            input=json.dumps(payload), text=True, encoding="utf-8", capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert "planner ok" in result.stdout
