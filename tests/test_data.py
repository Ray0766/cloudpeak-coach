"""Static set data fields, expert sheet stages and the Blitz comp import (all offline, synthetic data)."""

import pytest

from cloudpeak.models import SetData
from cloudpeak.setdata import parse_metatft
from cloudpeak.stats import unit_alias_map

LOOKUP = {
    "augments": [
        {
            "apiName": "DA_19_ArcanistCrown", "name": "秘术冠冕", "en_name": "Arcanist Crown", "rarity": "Prismatic",
            "desc": "获得一个秘术纹章", "rounds": ["2-1"], "associatedTraits": ["DA_Arcanist19"], "incompatibleTraits": [],
            "tags": ["Augment.Category.Trait"], "manual_tags": ["items", "trait"],
        },
        {"apiName": "DA_Old", "name": "旧海克斯", "rarity": "Silver"},  # no new fields at all
    ],
    "units": [
        {"apiName": "DA_Ahri19", "name": "阿狸", "en_name": "Ahri", "cost": 2, "poolCount": 25, "shopUnit": True,
         "traitApiNames": ["DA_Arcanist19"], "assetNames": ["DA_19_Ahri"], "characterName": "DA_Ahri19",
         "code": "3E9", "codeValue": 1001, "poolCost": 2},
        {"apiName": "TFT19_Chogath", "name": "吞噬万曲之兽", "cost": 5, "shopUnit": False, "assetNames": ["DA_Chogath19"],
         "code": "3f9", "poolCost": None},
        {"apiName": "DA_Seraphine19_Indie", "name": "萨勒芬妮", "cost": 2, "poolCount": 25, "shopUnit": True,
         "codeValue": 1063, "code": "not hex"},
        {"apiName": "DA_Rakan19", "name": "洛", "cost": 7, "poolCount": 9, "poolCost": 5, "shopUnit": True,
         "code": "448", "unlock": {"levelRequired": 7, "conditions": []}},
        {"apiName": "TFT19_Seraphine", "name": "萨勒芬妮", "cost": 2, "shopUnit": False,
         "assetNames": ["DA_SeraphineRisingStar19", "DA_SeraphineSuperstar19"]},
        {"apiName": "DA_Rakan19_UniqueTraitHistoryOverride", "name": None, "shopUnit": False},  # nameless: dropped
    ],
    "traits": [
        {"apiName": "DA_TrueDamage19", "name": "真实伤害",
         "effects": [{"minUnits": 3}, {"minUnits": 3}, {"minUnits": 5}, {"minUnits": 0}],
         "units": [{"unit": "DA_Ahri19", "unit_cost": 2}]},
    ],
    "items": [{"apiName": "DA_TrueDamage19_Emblem", "name": "真实伤害纹章", "desc": "携带者获得真实伤害羁绊",
               "tags": ["Item.Equippable.Item.Emblem"], "associatedTraits": ["DA_TrueDamage19"], "composition": []}],
    "encounters": [{"apiName": "DA_19_GoldSubscription", "name": "金币订阅", "en_name": "Gold Subscription",
                    "desc": "每回合获得<TFTCurveTable row=\"Gold\"/>金币", "curveValues": {"Gold": [[1, 2]]},
                    "tags": ["Encounter.Round.Early"]}],
    "armory_items": [{"apiName": "DA_Reforger", "name": "装备重铸器", "desc": "重铸装备", "tags": ["Item.Equippable.Consumable"]}],
    "_metadata": {"setName": "Set 19", "release": "rls-19.1.0"},
}


def test_metatft_fields_are_kept_and_non_shop_units_flagged():
    parsed = parse_metatft(LOOKUP, "zh_cn")
    crown = parsed["augments"]["DA_19_ArcanistCrown"]
    assert crown.rounds == ["2-1"] and crown.associated_traits == ["DA_Arcanist19"] and crown.incompatible_traits == []
    assert crown.tags == ["Augment.Category.Trait"] and crown.manual_tags == ["items", "trait"]
    assert parsed["augments"]["DA_Old"].rounds == []
    champs = parsed["champions"]
    assert champs["DA_Ahri19"].pool_count == 25 and champs["DA_Ahri19"].shop_unit
    assert champs["TFT19_Chogath"].shop_unit is False and champs["TFT19_Chogath"].pool_count is None
    assert "DA_Rakan19_UniqueTraitHistoryOverride" not in champs
    trait = parsed["traits"]["DA_TrueDamage19"]
    assert trait.breakpoints == [3, 5] and trait.units == ["DA_Ahri19"]
    gold = parsed["encounters"]["DA_19_GoldSubscription"]
    assert gold.desc["zh_cn"] == "每回合获得2金币" and gold.tags == ["Encounter.Round.Early"]
    assert parsed["armory_items"]["DA_Reforger"].name() == "装备重铸器"
    emblem = parsed["items"]["DA_TrueDamage19_Emblem"]
    assert emblem.tags == ["Item.Equippable.Item.Emblem"] and emblem.associated_traits == ["DA_TrueDamage19"]
    assert emblem.desc["zh_cn"] == "携带者获得真实伤害羁绊"


def test_old_setdata_files_still_load_and_unknown_keys_are_ignored():
    old = {
        "set_key": "19",
        "augments": [{"id": "DA_X", "names": {"zh_cn": "x"}, "tier": "gold", "desc": {}, "icon": None}],
        "champions": [{"id": "DA_Ahri19", "names": {}, "cost": 2, "traits": [], "icon": None, "aliases": []}],
        "traits": [{"id": "T", "names": {}, "icon": None}],
        "items": [],
    }
    data = SetData.from_dict(old)
    assert data.champions[0].shop_unit and data.champions[0].pool_count is None
    ahri = data.champions[0]
    assert ahri.planner_code is None and ahri.pool_tier is None and not ahri.unlockable and ahri.shop_tier == 2
    assert data.traits[0].breakpoints == [] and data.encounters == [] and data.armory_items == []
    newer = dict(old, champions=[dict(old["champions"][0], some_future_field=1)])
    assert SetData.from_dict(newer).champions[0].id == "DA_Ahri19"
    assert SetData.from_dict(data.to_dict()) == data


def test_alias_map_prefers_shop_units_and_the_hand_table():
    parsed = parse_metatft(LOOKUP, "zh_cn")
    data = SetData(set_key="19", champions=sorted(parsed["champions"].values(), key=lambda c: (not c.shop_unit, c.id)))
    alias = unit_alias_map(data)
    assert alias["DA_19_Ahri"] == "DA_Ahri19"
    assert alias["DA_Chogath19"] == "TFT19_Chogath"  # an unlockable gets its set data id
    assert alias["DA_SeraphineRisingStar19"] == "DA_Seraphine19_Indie"  # hand table beats the non-shop form
    assert [c.id for c in data.shop_champions()] == ["DA_Ahri19", "DA_Rakan19", "DA_Seraphine19_Indie"]


def test_planner_codes_pool_tiers_and_unlockables_are_parsed():
    champs = parse_metatft(LOOKUP, "zh_cn")["champions"]
    ahri, chogath, sera, rakan = (champs[k] for k in ("DA_Ahri19", "TFT19_Chogath", "DA_Seraphine19_Indie", "DA_Rakan19"))
    assert ahri.planner_code == "3e9" and ahri.pool_tier == 2 and ahri.shop_tier == 2 and not ahri.unlockable
    assert chogath.planner_code == "3f9" and chogath.pool_tier is None  # kept for the planner, not a shop unit
    assert sera.planner_code == "427"  # a malformed code falls back to codeValue (1063 = 0x427)
    assert rakan.unlockable and rakan.cost == 7 and rakan.pool_tier == 5 and rakan.shop_tier == 5
    assert SetData.from_dict(SetData(set_key="19", champions=[rakan]).to_dict()).champions[0] == rakan


def test_shop_reader_matches_shop_units_only():
    from cloudpeak.perceive import HudReader

    parsed = parse_metatft(LOOKUP, "zh_cn")
    reader = HudReader(None, parsed["champions"].values())
    assert reader.matcher.match("萨勒芬妮").ids == ["DA_Seraphine19_Indie"]  # not also the non-shop form
    assert reader.matcher.match("吞噬万曲之兽") is None


# ------------------------------------------------------------- TFT Academy


def _academy_setdata():
    from cloudpeak.models import Augment, Champion

    return SetData(
        set_key="19",
        augments=[Augment(id="DA_A1", names={"zh_cn": "一"}), Augment(id="DA_19_A2", names={"zh_cn": "二"})],
        champions=[Champion(id="DA_Ahri19", names={"zh_cn": "阿狸"}, cost=2)],
    )


def _academy_fetch(calls, fail=False):
    aug = {"augments_tierlists": [
        {"stage": "All", "tier": {"S": ["DA_A1"], "B": ["DA_A2"]}, "updated": "2026-11-21 18:53:07Z"},
        {"stage": "4-2", "tier": {"A": ["DA_A1"]}, "updated": "2026-11-21 18:53:07Z"},
        {"stage": "2-1", "tier": {"S": ["DA_A1"], "C": ["DA_19_A2"]}, "updated": "2026-11-21 18:53:07Z"},
    ]}
    comps = {"guides": [{"compSlug": "set-19-ahri", "title": "Ahri", "tier": "A",
                         "finalComp": [{"apiName": "DA_Ahri19", "items": []}]}]}

    def fetch(url):
        calls.append(url)
        if fail:
            from cloudpeak.setdata import SyncError

            raise SyncError("HTTP 503")
        return aug if "augments" in url else comps

    return fetch


def test_academy_stage_letters_are_structured():
    from cloudpeak.importers import Resolver, academy_augment_notes

    notes, updated = academy_augment_notes(_academy_fetch([])("augments"), Resolver(_academy_setdata()), lambda m: None)
    assert notes["DA_A1"].rating == "S" and notes["DA_A1"].stages == {"2-1": "S", "4-2": "A"}
    assert notes["DA_A1"].note == ""  # no longer spelled out in the note text
    assert notes["DA_19_A2"].rating == "B" and notes["DA_19_A2"].stages == {"2-1": "C"}  # set prefix resolved
    assert updated == "2026-11-21"


def test_stages_round_trip_through_yaml(tmp_path):
    from cloudpeak.models import AugmentNote, Sheets
    from cloudpeak.sheets import load_sheets, save_sheets

    s = Sheets(set_key="19", augment_notes={"DA_A1": AugmentNote(rating="S", stages={"2-1": "A", "3-2": "S"})})
    save_sheets(s, tmp_path)
    assert load_sheets("19", tmp_path).augment_notes["DA_A1"].stages == {"2-1": "A", "3-2": "S"}
    (tmp_path / "augments.yaml").write_text("augments:\n  DA_A1: {rating: a, stages: {2-1: b, 3-2: '?'}}\n", encoding="utf-8")
    assert load_sheets("19", tmp_path).augment_notes["DA_A1"].stages == {"2-1": "B"}


def _files(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_refresh_academy_only_when_stale_and_never_writes_the_hand_kept_sheets(tmp_path):
    from cloudpeak.importers import last_checked, refresh_academy
    from cloudpeak.models import AugmentNote, Sheets
    from cloudpeak.setdata import SyncError
    from cloudpeak.sheets import load_sheets, save_sheets

    hand, imported, state_dir = tmp_path / "sheets", tmp_path / "imported", tmp_path / "state"
    save_sheets(Sheets(set_key="19", augment_notes={"DA_A1": AugmentNote(rating="D", note="我的", source="user")}), hand)
    kept = _files(hand)
    data, calls = _academy_setdata(), []

    def run(now, fail=False, change=None):
        fetch = _academy_fetch(calls, fail)
        return refresh_academy(data, 3600, directory=hand, imported=imported, state_dir=state_dir,
                               fetch=(lambda url: change(url, fetch(url))) if change else fetch, log=lambda m: None, now=now)

    first = run(10_000.0)
    assert first["changed"] and first["path"] == imported and last_checked("19", state_dir) == 10_000.0
    assert _files(hand) == kept  # the hand-kept files: not a byte, no backup folder beside them
    stored = load_sheets("19", imported)  # the lists as fetched
    assert stored.augment_notes["DA_A1"].rating == "S" and [c.id for c in stored.comps] == ["ahri"]
    seen = load_sheets("19", hand, imported)  # what the panel uses: my entry wins, the rest is the lists
    assert seen == first["sheets"]
    assert seen.augment_notes["DA_A1"].rating == "D" and seen.augment_notes["DA_A1"].note == "我的"
    assert seen.augment_notes["DA_19_A2"].stages == {"2-1": "C"} and [c.id for c in seen.comps] == ["ahri"]
    assert load_sheets("19", hand).comps == []  # the hand-kept folder alone
    assert run(10_000.0 + 1800) is None and len(calls) == 2  # still fresh: no request
    again = run(10_000.0 + 7200)
    assert again["changed"] is False and not (imported / "backup").exists()  # the same lists: nothing rewritten
    # an empty comps list (a site hiccup) keeps the stored lists and is retried
    with pytest.raises(SyncError, match="保留上一次的 1 套"):
        run(10_000.0 + 20_000, change=lambda url, doc: doc if "augments" in url else {"guides": []})
    assert [c.id for c in load_sheets("19", imported).comps] == ["ahri"] and last_checked("19", state_dir) == 10_000.0 + 7200
    # the lists changed: the stored copy is backed up next to itself and replaced; the hand-kept files stay
    def retier(url, doc):
        return doc if "augments" in url else {"guides": [dict(doc["guides"][0], tier="S")]}

    changed = run(10_000.0 + 30_000, change=retier)
    assert changed["changed"] and len(list((imported / "backup").iterdir())) == 1 and changed["backup"].parent == imported / "backup"
    assert load_sheets("19", imported).comps[0].tier == "S" and _files(hand) == kept
    with pytest.raises(SyncError):
        run(10_000.0 + 60_000, fail=True)
    assert last_checked("19", state_dir) == 10_000.0 + 30_000  # the failure is retried at the next check


def test_the_panel_reads_the_hand_kept_sheets_with_the_imported_lists_over_them_and_reloads_when_either_changes():
    import os

    from cloudpeak import cli
    from cloudpeak.config import DATA_DIR, imported_sheets_dir, sheets_dir
    from cloudpeak.models import AugmentNote, Comp, Sheets
    from cloudpeak.sheets import load_sheets, save_sheets, sheet_files

    key = "771"  # a set of this test's own under the suite's home
    assert imported_sheets_dir(key) == DATA_DIR / "ext" / "academy" / key and sheets_dir(key) == DATA_DIR / "sheets" / key
    assert [p.parent for p in sheet_files(key)] == [sheets_dir(key)] * 2 + [imported_sheets_dir(key)] * 2
    assert load_sheets(key) == Sheets(set_key=key)  # neither folder exists
    cache = cli.SheetsCache(key, check_every=0.0)
    save_sheets(Sheets(set_key=key, augment_notes={"A": AugmentNote(rating="D", source="user"), "B": AugmentNote(rating="C")},
                       comps=[Comp(id="mine", name="mine", tier="B", source="user")]), sheets_dir(key))
    assert [c.id for c in cache.get().comps] == ["mine"]
    save_sheets(Sheets(set_key=key, augment_notes={"A": AugmentNote(rating="S"), "B": AugmentNote(rating="A")},
                       comps=[Comp(id="listed", name="listed", tier="S")]), imported_sheets_dir(key))
    seen = cache.get()
    assert [c.id for c in seen.comps] == ["listed", "mine"]  # the lists first, then what only the hand-kept file has
    assert seen.augment_notes["A"].rating == "D" and seen.augment_notes["B"].rating == "A"  # source: user wins, a draft entry does not
    save_sheets(Sheets(set_key=key, comps=[Comp(id="other", name="other", tier="A")]), imported_sheets_dir(key))
    stamp = max(p.stat().st_mtime for p in sheet_files(key)) + 5
    for p in sheet_files(key)[2:]:
        os.utime(p, (stamp, stamp))  # a later import (file times are coarse)
    assert [c.id for c in cache.get().comps] == ["other", "mine"]


def test_sheets_import_writes_the_lists_under_data_ext_and_leaves_the_hand_kept_folder_alone(monkeypatch, capsys):
    import cloudpeak.importers as importers
    from cloudpeak import cli
    from cloudpeak.config import DEFAULTS, imported_sheets_dir, sheets_dir
    from cloudpeak.models import AugmentNote, Comp, CompUnit, Sheets
    from cloudpeak.sheets import load_sheets, save_sheets

    key = "772"
    data = _academy_setdata()
    data.set_key = key
    draft = Sheets(set_key=key, meta={"academy_updated": "2026-11-26"}, augment_notes={"DA_A1": AugmentNote(rating="S")},
                   comps=[Comp(id="ahri", name="Ahri", tier="A", units=[CompUnit(id="DA_Ahri19")])])
    monkeypatch.setattr(cli, "load_config", lambda: DEFAULTS)
    monkeypatch.setattr(cli, "_require_setdata", lambda set_key: data)
    monkeypatch.setattr(importers, "academy_draft", lambda setdata, fetch=None, log=print: draft)
    save_sheets(Sheets(set_key=key, augment_notes={"DA_A1": AugmentNote(rating="D", source="user")}), sheets_dir(key))
    kept = _files(sheets_dir(key))
    cli.main(["sheets", "import", "--set", key])
    out = capsys.readouterr().out
    assert str(imported_sheets_dir(key)) in out and "已写入" in out and "阵容 1 套" in out
    assert _files(sheets_dir(key)) == kept and sorted(_files(imported_sheets_dir(key))) == ["augments.yaml", "comps.yaml"]
    assert importers.last_checked(key) > 0  # live's periodic refresh counts from this import
    assert load_sheets(key).augment_notes["DA_A1"].rating == "D" and [c.id for c in load_sheets(key).comps] == ["ahri"]
    cli.main(["sheets", "import", "--set", key])
    assert "没有变化" in capsys.readouterr().out and _files(sheets_dir(key)) == kept
    # init writes a skeleton into the hand-kept folder from that folder alone: the imported lists are not copied into it
    cli.main(["sheets", "init", "--set", key])
    hand = load_sheets(key, sheets_dir(key))
    assert hand.comps == [] and hand.augment_notes["DA_A1"].rating == "D" and set(hand.augment_notes) == {"DA_A1", "DA_19_A2"}


def test_the_example_notes_in_docs_parse_as_the_players_own_and_win_over_an_import(tmp_path):
    """docs/sheets.md is the only example of the format the repository carries (data/sheets is not in git):
    its two YAML blocks are read as written, every field arrives, and the entries outrank an imported list."""
    import re
    from pathlib import Path

    from cloudpeak.models import AugmentNote, Comp, Sheets
    from cloudpeak.sheets import load_sheets, read_sheets, save_sheets

    doc = (Path(__file__).resolve().parents[1] / "docs" / "sheets.md").read_text(encoding="utf-8")
    blocks = re.findall(r"`(augments|comps)\.yaml`：\s*```yaml\n(.*?)```", doc, re.S)
    assert [name for name, _ in blocks] == ["augments", "comps"]
    hand, imported = tmp_path / "hand", tmp_path / "imported"
    hand.mkdir()
    for name, text in blocks:
        (hand / f"{name}.yaml").write_text(text, encoding="utf-8")
    mine = read_sheets("19", hand)
    note, comp = mine.augment_notes["DA_ExampleAugment"], mine.comps[0]
    assert note.source == comp.source == "user" and note.rating == "A" and note.stages == {"2-1": "A", "3-2": "B"}
    assert note.summary and note.tags and note.comps == ["example_comp"] and note.note
    assert comp.tier == "B" and comp.difficulty == 2 and [u.id for u in comp.units] == ["TFT19_ExampleUnitA", "TFT19_ExampleUnitB"]
    assert comp.units[1].items == ["TFT_Item_ExampleItem"] and comp.units[1].star == 3 and comp.augments == ["DA_ExampleAugment"]
    assert comp.style and comp.traits and comp.early and comp.tempo and comp.when and comp.notes
    save_sheets(Sheets(set_key="19", augment_notes={"DA_ExampleAugment": AugmentNote(rating="D")},
                       comps=[Comp(id="example_comp", name="listed", tier="S")]), imported)
    seen = load_sheets("19", hand, imported)
    assert seen.augment_notes["DA_ExampleAugment"].rating == "A" and seen.comps[0].name == "示例阵容"


# ------------------------------------------------------------------- Blitz


def _blitz_setdata():
    from cloudpeak.models import Champion

    return SetData(set_key="19", champions=[
        Champion(id="DA_19_Ahri", aliases=["DA_Ahri19"]), Champion(id="DA_Ziggs19"), Champion(id="DA_Lulu19"),
    ])


def _blitz_comp(units, patch="16.24"):
    return {
        "comp_id": "c_1", "slug": "glitterbomb19-ziggs19", "name": "DA_GlitterBomb19 DA_Ziggs19", "display_patch": patch,
        "tags": ["roll_5"], "carry_units": ["DA_Ziggs19"], "augments": ["DA_PrismaticTicket"],
        "units": [{"name": u, "star_level": 3.0, "items": ["DA_JeweledGauntlet"], "core": True, "avg_nb_items": 2.9} for u in units],
        "traits": [{"trait_api_name": "DA_GlitterBomb19", "tier": 1, "style": "3", "pick_rate": 0.5}],
        "carousel_priority": ["DA_Component_NeedlesslyLargeRod"],
        "strategy": {"type": "roll_5", "level_stage": {"6": "4.2", "5": "3.2"}, "level_rolling_gold": {"5": 38, "6": 40},
                     "round_leveling_gold": {"4.2": 4, "3.2": 0}, "round_rolling_gold": {"3.2": 6}},
        "win_conditions": [{"type": "unit", "name": "DA_Ziggs19", "unit_star_level": 3, "subtype": "3", "condition_rank": 1,
                            "avg_placement": 4.01, "avg_placement_without": 5.84, "avg_placement_improvement": 1.82,
                            "pick_rate": 0.85, "tier": 1, "score": 20.3}],
        "play_conditions": [],
        "items_stats": [{"name": "DA_JeweledGauntlet", "item_type": "other", "avg_placement": 3.3, "pick_rate": 0.4, "nb_games": 300,
                         "holders": [{"name": "DA_Ahri19", "avg_placement": 2.4, "pick_rate": 0.2, "top_4_percent": 0.9, "top_1_percent": 0.3}]}],
        "units_positions": [{"unit_api_name": "DA_Ahri19", "board_position": 21}],
        "stats": {"avg_placement": 4.29, "nb_games": 2261, "nb_boards": 2359, "pick_rate": 0.095, "tier": 2,
                  "top_4_percent": 0.53, "top_1_percent": 0.16, "stats_tags": ["overrated"]},
    }


def test_blitz_comp_is_compacted_onto_set_data_ids():
    from cloudpeak.blitz import _Ids, parse_comp

    c = parse_comp(_blitz_comp(["DA_Ziggs19", "DA_Ahri19"]), _Ids(_blitz_setdata()))
    assert [u["id"] for u in c["units"]] == ["DA_Ziggs19", "DA_19_Ahri"] and c["units"][1]["raw"] == "DA_Ahri19"
    assert c["units"][0]["star_level"] == 3 and c["units"][0]["core"] and c["units"][0]["items"] == ["DA_JeweledGauntlet"]
    assert c["strategy"]["level_stage"] == {"5": "3-2", "6": "4-2"}  # "3.2" -> HUD-style "3-2", by level
    assert list(c["strategy"]["round_leveling_gold"]) == ["3-2", "4-2"] and c["strategy"]["level_rolling_gold"]["5"] == 38
    assert c["win_conditions"][0] == {
        "type": "unit", "id": "DA_Ziggs19", "star": 3, "subtype": "3", "rank": 1, "avg_placement": 4.01,
        "avg_placement_without": 5.84, "improvement": 1.82, "pick_rate": 0.85, "tier": 1, "score": 20.3,
    }
    assert c["items_stats"][0]["holders"][0]["id"] == "DA_19_Ahri" and c["units_positions"] == [{"id": "DA_19_Ahri", "position": 21}]
    assert c["stats"]["avg_placement"] == 4.29 and c["stats"]["nb_games"] == 2261 and c["stats"]["tier"] == 2
    assert c["name_ids"] == ["DA_GlitterBomb19", "DA_Ziggs19"] and c["tags"] == ["roll_5"] and c["augments"] == ["DA_PrismaticTicket"]


def test_blitz_finds_the_pbe_patch_falls_back_to_world_and_keeps_old_data(tmp_path):
    import pytest

    from cloudpeak.blitz import BlitzError, load_blitz, sync_blitz

    calls = []
    live_set18 = {"data": [_blitz_comp(["DA_18_Diana", "DA_18_Ornn"], patch="16.23")]}

    def get(params):
        calls.append((params["patch"], params["region"], params["rank"]))
        if params["patch"] == "latest":
            return live_set18
        if params["patch"] == "16.24" and params["region"] == "WORLD":
            return {"data": [_blitz_comp(["DA_Ziggs19", "DA_Ahri19", "DA_Lulu19"])]}
        return {"data": []}

    metatft = [{"id": "m1", "units": ["DA_Ziggs19", "DA_19_Ahri", "DA_Lulu19", "DA_X"], "games": 100},
               {"id": "m2", "units": ["DA_Y", "DA_Z"], "games": 900}]
    cfg = {"patch": "auto", "region": "OCE", "rank": "MASTER", "mode": "NORMAL"}
    bundle = sync_blitz(_blitz_setdata(), cfg, metatft_comps=metatft, get=get, cache_dir=tmp_path, log=lambda m: None)
    assert bundle["query"] == {"patch": "16.24", "region": "WORLD", "rank": "ALL", "mode": "NORMAL"}
    assert "OCE/MASTER" in bundle["note"]
    # live data is another set; the next patch has nothing for the wanted filters, WORLD/ALL has it
    assert calls == [("latest", "OCE", "MASTER"), ("16.24", "OCE", "MASTER"), ("16.24", "WORLD", "ALL")]
    assert bundle["comps"][0]["metatft"] == {"id": "m1", "shared": 3, "overlap": 0.75}
    assert load_blitz("19", tmp_path)["comps"][0]["id"] == "c_1"

    def down(params):
        raise BlitzError("HTTP 503")

    with pytest.raises(BlitzError):
        sync_blitz(_blitz_setdata(), cfg, get=down, cache_dir=tmp_path, log=lambda m: None)
    assert load_blitz("19", tmp_path)["fetched_at"] == bundle["fetched_at"]  # the old data stays
    with pytest.raises(BlitzError, match="19"):  # only the other set anywhere: nothing replaced either
        sync_blitz(_blitz_setdata(), {}, get=lambda p: live_set18, cache_dir=tmp_path, log=lambda m: None)
    assert load_blitz("19", tmp_path)["fetched_at"] == bundle["fetched_at"]
