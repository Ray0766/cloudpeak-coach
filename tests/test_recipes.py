"""Manual recipe book: the same unordered pairs as the coach, with no game state."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from cloudpeak.models import Item, SetData, Trait
from cloudpeak.recipes import recipe_payload

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node") or next((p for p in (r"C:\Program Files\nodejs\node.exe",) if Path(p).exists()), None)


def sample():
    return SetData("19", traits=[Trait("Star")], items=[
        Item("a", {"zh_cn": "大剑"}, "component"),
        Item("b", {"zh_cn": "弓"}, "component"),
        Item("c", {"zh_cn": "金铲铲"}, "component"),
        Item("aa", {"zh_cn": "双剑"}, "completed", ["a", "a"], desc={"zh_cn": "双倍。{ItemTags.Extra}"}),
        Item("ab", {"zh_cn": "利刃"}, "completed", ["b", "a"]),
        Item("ac", {"zh_cn": "星纹章"}, "emblem", ["a", "c"], associated_traits=["Star"]),
        Item("duplicate", composition=["a", "b"]),
        Item("incomplete", composition=["a", "unknown"]),
        Item("upgrade", composition=["a", "ab"]),
        Item("unused", kind="component"),
    ])


def test_recipe_book_keeps_doubles_and_emblems_and_omits_non_bag_upgrades():
    sd = sample()
    data = recipe_payload(sd)
    assert [p["id"] for p in data["components"]] == ["a", "b", "c"]
    assert [(r["id"], r["parts"]) for r in data["recipes"]] == [
        ("aa", ["a", "a"]), ("ab", ["a", "b"]), ("ac", ["a", "c"]),
    ]
    assert data["recipes"][0]["desc"] == "双倍。"
    assert data["recipes"][2]["trait"] == "Star"
    assert sd.items[4].composition == ["b", "a"]  # no mutation of the shared lookup
    assert recipe_payload(SetData("0")) == {"components": [], "recipes": []}


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_bag_crafting_undo_lookup_and_links():
    result = subprocess.run(
        [NODE, str(ROOT / "tests/js/recipes.js"), str(ROOT / "cloudpeak/web")],
        input=json.dumps(recipe_payload(sample())), capture_output=True, encoding="utf-8", timeout=15,
    )
    assert result.returncode == 0, result.stderr
