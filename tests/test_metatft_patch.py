"""One MetaTFT patch per statistical window, independent of the static lookup's base patch."""

import json
import os

import pytest

from cloudpeak.extstats import ExtError, Fetcher, load_bundle, load_unit_items, resolved_patch, sync_metatft
from cloudpeak.models import Champion, SetData
from cloudpeak.pages import load_metatft_docs
from cloudpeak.stats import StatsDB


def patch(suffix="c"):
    return {"patch": "19.1", "b_patch_version": suffix}


def raw(suffix="c", **values):
    return {"tft_set": "TFTSet19", "queue_id": 1100, "updated": 12345, "resolved_patch": patch(suffix), **values}


def write(path, data, stamp):
    path.write_text(json.dumps(data), encoding="utf-8")
    os.utime(path, (stamp, stamp))


def sync(folder, *, item_suffix="c", unit_suffix="c", detail_suffix="c"):
    sd = SetData("19", patch="19.1", channel="latest", champions=[Champion(id="A")])
    comps = {"1": {"Cluster": "1", "units_string": "A", "overall": {"count": 100, "avg": 4.0}, "builds": []}}
    docs = {
        "/tft-comps-api/comps_data": {"tft_set": "TFTSet19", "results": {"data": {"cluster_details": comps}}},
        "/tft-stat-api/units": raw(unit_suffix, results=[{"unit": "A", "places": [10] * 8}]),
        "/tft-stat-api/items": raw(item_suffix, results=[{"itemName": "IE", "places": [5] * 8}]),
        "/tft-stat-api/unit_detail_items": raw(detail_suffix, items=[{"itemName": "IE-1", "places": [10] * 8}]),
    }
    fetcher = Fetcher(folder, get=lambda path: docs.get(path.split("?")[0], {}), pause_s=0)
    db = StatsDB(folder / "test.db")
    try:
        return sync_metatft(sd, db, fetcher, force=True, log=lambda msg: None)["bundle"]
    finally:
        db.close()


@pytest.mark.parametrize("suffix,label", [("c", "19.1c"), ("", "19.1")])
def test_unit_version_is_persisted_and_survives_a_different_raw_download(tmp_path, suffix, label):
    bundle = sync(tmp_path, item_suffix=suffix, unit_suffix=suffix, detail_suffix=suffix)
    on_disk = json.loads((tmp_path / "bundle-19.json").read_bytes())
    write(tmp_path / "units-1100.json", raw("d", updated=77777), 1800000000)
    for data in (bundle, on_disk, load_bundle("19", tmp_path)):
        assert data["resolved_patch"] == patch(suffix)
        assert data["unit_patch"] == label
        assert data["unit_items"]["resolved_patch"] == patch(suffix)


def test_old_bundle_can_only_use_its_own_queue_and_unit_snapshot_regardless_of_copy_order(tmp_path):
    bundle = {"source": "metatft", "set_key": "19", "comps": [], "unit_items": {"updated": 12345}}
    path = tmp_path / "bundle-19.json"
    write(path, bundle, 1700000000)
    original = path.read_bytes()
    units = tmp_path / "units-1100.json"
    write(tmp_path / "units-pbe.json", raw("d", queue_id="pbe"), 1600000000)
    assert "unit_patch" not in load_bundle("19", tmp_path)
    write(units, raw(), 1800000000)  # copied later, but the original snapshot
    assert load_bundle("19", tmp_path)["unit_patch"] == "19.1c"
    assert path.read_bytes() == original
    for bad in (raw("b", updated=12344), raw("d", updated=12346), raw(queue_id="pbe"), raw(tft_set="TFTSet18"), []):
        write(units, bad, 1600000000)
        assert "unit_patch" not in load_bundle("19", tmp_path)


def test_label_only_and_legacy_bundles_without_a_timestamp(tmp_path):
    path = tmp_path / "bundle-19.json"
    units = tmp_path / "units-1100.json"
    write(path, {"source": "metatft", "comps": [], "unit_patch": "19.1c"}, 1700000000)
    assert load_bundle("19", tmp_path)["resolved_patch"] == patch()
    write(path, {"source": "metatft", "comps": []}, 1700000000)
    write(units, raw(), 1800000000)
    assert "unit_patch" not in load_bundle("19", tmp_path)
    write(units, raw(), 1600000000)
    assert load_bundle("19", tmp_path)["unit_patch"] == "19.1c"
    assert resolved_patch({"resolved_patch": {"patch": "19.1c", "b_patch_version": "c"}}) == patch()
    assert resolved_patch({"resolved_patch": {"patch": "19.1", "b_patch_version": ["c"]}}) is None


def test_old_or_wrong_queue_details_do_not_return_to_the_cards(tmp_path):
    sync(tmp_path)
    items = [{"itemName": "IE-1", "places": [10] * 8}]
    write(tmp_path / "unit-items-1100-B.json", raw("b", items=items), 1700000000)
    write(tmp_path / "unit-items-1100-C.json", raw(queue_id="pbe", items=items), 1700000000)
    write(tmp_path / "items-1100.json", raw("b", results=[{"itemName": "IE", "places": [5] * 8}]), 1700000000)
    docs = load_metatft_docs(tmp_path, "1100", "19")
    assert set(docs["unit_items"]) == {"A"} and docs["items"] is None
    compact = load_unit_items("19", tmp_path, "1100")
    assert set(compact["unit_items"]) == {"A"} and not compact["items"]


def test_conflicting_unit_and_item_patches_do_not_replace_a_good_bundle(tmp_path):
    sync(tmp_path)
    path = tmp_path / "bundle-19.json"
    original = path.read_bytes()
    with pytest.raises(ExtError, match="版本不一致"):
        sync(tmp_path, item_suffix="d")
    assert path.read_bytes() == original
    assert not sync(tmp_path, detail_suffix="b")["unit_items"]["unit_items"]
