"""DataTFT's rank and individual strategy replies, entirely synthetic and offline."""

import copy
import hashlib
import io
import json
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from cloudpeak import datatft as dt
from cloudpeak.models import Champion, Item, SetData

UPDATED = "2026-12-10T12:30:00Z"
LATER = "2026-12-11T12:30:00Z"
EARLIER = "2026-12-09T12:30:00Z"


@pytest.fixture
def sd():
    return SetData("19", patch="19.1", channel="latest",
                   champions=[Champion("Front", cost=5), Champion("Back", cost=1)],
                   items=[Item("Armor", kind="completed")])


class Source:
    """Two guides can share a title. The hero id belongs to the source, not the local champion table."""

    def __init__(self, count=2):
        self.board = {"version": "19.1c", "updateTime": UPDATED, "list": [
            {"id": 80 - i, "title": " 组合 ", "tier": "A" if i == 0 else "S", "heroId": "22" if i % 2 == 0 else 11,
             "equipId": "unknown-badge", "heros": [
                 {"id": "11", "key": "Front", "stars": 3, "tftEquips": ["Armor"]},
                 {"id": 22, "key": "Back", "stars": 1}]}
            for i in range(count)]}
        self.calls = []
        self.overrides = {}

    def __call__(self, page, params):
        if page == "rank":
            assert params == {"season": "19"}
            self.calls.append("rank")
            return copy.deepcopy(self.board)
        assert page == "strategy" and set(params) == {"id"}
        key = params["id"]
        self.calls.append(key)
        override = self.overrides.get(key, {})
        if isinstance(override, Exception):
            raise override
        entry = next(c for c in self.board["list"] if c["id"] == key)
        return {"id": key, "heroId": int(entry["heroId"]), "title": entry["title"].strip(), "place": 3.5,
                "top4": 70, "won": 15, "playRate": 2.1, "tags": ["运营", None, "速八"],
                "teamUrl": "board-" + str(key), "updateTime": UPDATED, **override}


def test_post_protocol_rank_order_and_the_source_designated_carry(sd, tmp_path, monkeypatch):
    source = Source()

    def reply(request, timeout):
        assert request.get_method() == "POST" and request.full_url.startswith(dt.API)
        assert request.get_header("Content-type") == "application/json" and timeout > 0
        data = source(request.full_url.removeprefix(dt.API), json.loads(request.data))
        return io.BytesIO(json.dumps({"success": True, "data": data}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", reply)
    result = dt.sync_rank(sd, cache_dir=tmp_path)
    assert source.calls == ["rank", 80, 79]
    assert result["patch"] == "19.1c" and result["updated"] == UPDATED
    a, b = result["rows"]
    # Neither tier, cost, star level, equipment nor list position identifies the carry.
    assert [(r["id"], r["tier"], r["carry"]) for r in (a, b)] == [(80, "A", "Back"), (79, "S", "Front")]
    assert a["hero_id"] == "22" and a["name"] == b["name"] == "组合"
    assert a["units"] == [{"id": "Front", "items": ["Armor"], "star": 3}, {"id": "Back", "items": [], "star": 1}]
    assert a["badge"] == "unknown-badge"  # a missing decorative icon never removes a valid composition
    assert (a["avg_place"], a["top4"], a["win"], a["pick_raw"]) == (3.5, 0.7, 0.15, 2.1)
    assert a["layout_id"] == hashlib.sha256(b"board-80").hexdigest() != b["layout_id"]
    assert a["style"] == "运营 · 速八" and "games" not in a
    assert dt.load_rank(sd, tmp_path) == result


@pytest.mark.parametrize("doc", [[], {"success": False, "data": {}}, {"success": True, "data": []}, {"success": 1, "data": {}}])
def test_malformed_response_envelope_is_rejected(doc, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(doc).encode()))
    with pytest.raises(dt.RankError):
        dt._post("rank", {"season": "19"})


def test_other_sources_can_flag_a_newer_hotfix_but_do_not_relabel_this_board(sd):
    bundle = dt.parse_rank(Source().board, sd)
    assert dt.metadata(bundle, "19.1b", "19.1C", "20.1", "16.24", None)["newer_patch"] is None
    reported = dt.metadata(bundle, "19.1D", "19.1e", "20.1", "unknown")
    assert reported["patch"] == bundle["patch"] == "19.1c" and reported["newer_patch"] == "19.1e"
    assert reported["count"] == 2 and reported["updated"] == UPDATED


@pytest.mark.parametrize("version,updated", [
    ("19.1b", LATER), ("19.1c", EARLIER), ("19.1C", EARLIER), ("18.9", LATER),
    ("19.1c", "2026-12-10T13:30:00+02:00"),  # 11:30 UTC, earlier than 12:30 UTC
])
def test_version_or_ranking_time_cannot_roll_back(sd, tmp_path, version, updated):
    src = Source()
    good = dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    src.calls.clear()
    src.board.update(version=version, updateTime=updated)
    with pytest.raises(dt.RankError):
        dt.sync_rank(sd, post=src, cache_dir=tmp_path, force=True, publish=lambda _: pytest.fail("published stale rank"))
    assert src.calls == ["rank"] and dt.load_rank(sd, tmp_path) == good
    assert dt.patch_key("19.10") > dt.patch_key("19.9c") > dt.patch_key("19.9")


def test_metrics_are_reused_until_expiry_and_rechecked_when_forced(sd, tmp_path, monkeypatch):
    src = Source()
    now = dt.time.time()
    monkeypatch.setattr(dt, "time", SimpleNamespace(time=lambda: now))
    initial = dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    src.calls.clear()
    now += dt.DETAIL_TTL - 1
    reused = dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    assert src.calls == ["rank"] and reused["rows"] == initial["rows"]
    now += 1
    src.overrides[80] = {"place": 2.75, "updateTime": LATER}
    updated = dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    assert src.calls == ["rank", "rank", 80, 79] and updated["rows"][0]["avg_place"] == 2.75
    assert updated["rows"][0]["checked"] == now
    src.calls.clear()
    dt.sync_rank(sd, post=src, cache_dir=tmp_path, force=True)
    assert src.calls == ["rank", 80, 79]


def test_changed_guide_or_revision_invalidates_only_matching_detail_cache(sd, tmp_path):
    src = Source()
    dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    src.calls.clear()
    src.board["list"][0]["heroId"] = 11
    result = dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    assert src.calls == ["rank", 80] and result["rows"][0]["carry"] == "Front"
    src.calls.clear()
    src.board["updateTime"] = LATER
    dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    assert src.calls == ["rank", 80, 79]
    src.calls.clear()
    src.board["version"] = "19.2"
    dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    assert src.calls == ["rank", 80, 79]


def test_checked_time_without_metrics_is_not_a_detail_cache_hit(sd, tmp_path):
    src = Source(1)
    incomplete = dt.parse_rank(src.board, sd)
    incomplete["rows"][0]["checked"] = dt.time.time()
    (tmp_path / "rank-19.json").write_text(json.dumps(incomplete), encoding="utf-8")
    result = dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    assert src.calls == ["rank", 80] and result["rows"][0]["avg_place"] == 3.5


def test_early_publication_is_committed_and_never_mutated_during_enrichment(sd, tmp_path):
    src, published = Source(), []

    def publish(bundle):
        assert src.calls == ["rank"]
        assert dt.load_rank(sd, tmp_path) == bundle and len(bundle["rows"]) == 2
        published.append((bundle, copy.deepcopy(bundle)))

    result = dt.sync_rank(sd, post=src, cache_dir=tmp_path, publish=publish)
    (early, original), = published
    assert early == original and all("avg_place" not in c for c in early["rows"])
    assert all("avg_place" in c for c in result["rows"]) and dt.load_rank(sd, tmp_path) == result
    assert not any(a is b for a, b in zip(early["rows"], result["rows"]))


@pytest.mark.parametrize("bad", [
    {"id": 79}, {"title": "别的阵容"}, {"heroId": 11}, {"won": 85}, {"top4": 101},
    {"place": float("nan")}, {"updateTime": EARLIER}, TimeoutError("offline"),
])
def test_failed_or_mismatched_strategy_cannot_replace_known_good_metrics(sd, tmp_path, bad):
    src = Source()
    first = dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    src.overrides.update({80: bad, 79: {"place": 2.5, "updateTime": LATER}})
    result = dt.sync_rank(sd, post=src, cache_dir=tmp_path, force=True)
    assert result["detail_errors"] == 1 and result["rows"][0] == first["rows"][0]
    assert result["rows"][1]["avg_place"] == 2.5 and dt.load_rank(sd, tmp_path) == result


@pytest.mark.parametrize("limited", [True, False])
def test_failed_detail_requests_stop_early_without_losing_the_rank_or_reusing_older_patch_metrics(sd, tmp_path, limited):
    src = Source(5)
    dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    src.calls.clear()
    src.board.update(version="19.2", updateTime=LATER)
    error = urllib.error.HTTPError("https://example.invalid", 429, "rate limit", {}, None) if limited else TimeoutError()
    src.overrides = {c["id"]: error for c in src.board["list"]}
    result = dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    assert src.calls == (["rank", 80] if limited else ["rank", 80, 79, 78])
    assert result["detail_errors"] == len(result["rows"]) == 5
    assert all("avg_place" not in c for c in result["rows"]) and dt.load_rank(sd, tmp_path) == result


@pytest.mark.parametrize("defect", ["empty", "partial", "duplicate", "unknown unit", "unknown item", "missing carry",
                                    "ambiguous carry", "invalid star", "invalid date"])
def test_incomplete_rank_never_replaces_or_publishes_over_a_good_cache(sd, tmp_path, defect):
    src = Source(5)
    before = dt.sync_rank(sd, post=src, cache_dir=tmp_path)
    src.calls.clear()
    src.board["updateTime"] = LATER
    rows = src.board["list"]
    if defect == "empty":
        rows.clear()
    elif defect == "partial":
        del rows[2:]  # two valid rows of five is still a suspicious same-patch collapse
    elif defect == "duplicate":
        rows[1]["id"] = rows[0]["id"]
    elif defect == "unknown unit":
        rows[0]["heros"][0]["key"] = "OtherSet"
    elif defect == "unknown item":
        rows[0]["heros"][0]["tftEquips"] = ["NotAnItem"]
    elif defect == "missing carry":
        rows[0]["heroId"] = 999
    elif defect == "ambiguous carry":
        rows[0]["heros"][0]["id"] = 22
    elif defect == "invalid star":
        rows[0]["heros"][0]["stars"] = True
    elif defect == "invalid date":
        src.board["updateTime"] = "2026-12-35T99:30:00Z"
    with pytest.raises(dt.RankError):
        dt.sync_rank(sd, post=src, cache_dir=tmp_path, publish=lambda _: pytest.fail("published a broken list"))
    assert src.calls == ["rank"] and dt.load_rank(sd, tmp_path) == before


def test_missing_more_than_half_protection_is_specific_to_the_same_patch(sd, tmp_path):
    dt.sync_rank(sd, post=Source(4), cache_dir=tmp_path)
    src = Source(2)
    assert len(dt.sync_rank(sd, post=src, cache_dir=tmp_path)["rows"]) == 2
    dt.sync_rank(sd, post=Source(5), cache_dir=tmp_path)
    src.board["version"] = "19.2"
    assert len(dt.sync_rank(sd, post=src, cache_dir=tmp_path)["rows"]) == 2


def test_pbe_neither_reads_nor_overwrites_the_live_rank(sd, tmp_path):
    good = dt.sync_rank(sd, post=Source(), cache_dir=tmp_path)
    pbe = copy.deepcopy(sd)
    pbe.channel = "pbe"
    assert not dt.supported(pbe) and dt.load_rank(pbe, tmp_path) is None
    with pytest.raises(dt.RankError):
        dt.sync_rank(pbe, post=lambda *a: pytest.fail("PBE requested a live board"), cache_dir=tmp_path)
    assert dt.load_rank(sd, tmp_path) == good


def _share_source(sd):
    """Two artificial units, one ordinary recipe and one emblem. No network or real guides."""
    from cloudpeak.items import COMPONENTS

    src = Source(1)
    a = src.board["list"][0]
    a["heros"][0]["id"] = 919000  # UA
    a["heroId"] = a["heros"][1]["id"] = 919001  # UB
    sd.items.append(Item("Blade", composition=[COMPONENTS[0], COMPONENTS[0]]))
    sd.items.append(Item("TFT_Emblem_CHANGEME", {"zh_cn": "天才纹章"}))
    return src


def test_share_board_follows_reposition_and_build_change_without_a_new_app(sd, tmp_path):
    src = _share_source(sd)
    prefix = "https://www.datatft.com/team-builder/"
    src.overrides[80] = {"teamUrl": prefix + "AUA1AW*3-1CzCbUB2BVBV%5Eks%7Cxs19"}
    before = dt.sync_rank(sd, post=src, cache_dir=tmp_path)["rows"][0]
    assert before["guide"] == {"layout_id": before["layout_id"], "positions": {"Front": 0, "Back": 27},
                               "equipment": {"Front": ["TFT_Emblem_CHANGEME"], "Back": ["Blade", "Blade"]}}
    assert prefix not in (tmp_path / "rank-19.json").read_text("utf-8")
    src.overrides[80] = {"teamUrl": prefix + "BUAYUB1BV%7Cxs19"}
    after = dt.sync_rank(sd, post=src, cache_dir=tmp_path, force=True)["rows"][0]
    assert after["layout_id"] != before["layout_id"]
    assert after["guide"] == {"layout_id": after["layout_id"], "positions": {"Front": 1, "Back": 24},
                              "equipment": {"Back": ["Blade"]}}
    assert dt.load_rank(sd, tmp_path)["rows"][0] == after
    src.overrides[80] = {"teamUrl": prefix + "BUAYUB1ZZ%7Cxs19"}
    unknown = dt.sync_rank(sd, post=src, cache_dir=tmp_path, force=True)["rows"][0]
    assert unknown["guide"]["positions"] == after["guide"]["positions"]
    assert unknown["guide"]["equipment"] == {}


@pytest.mark.parametrize("code", ["AUAAUB", "AUABUA", "AUA", "AUABUC", "AUAbUB3BV", "AUAbUB*7",
                                 "AUABUB1", "AUAbUB2BVA", "AUAbUB1BVz", "AzC1BVCUABUB", "a" * 1030])
def test_partial_or_ambiguous_board_never_removes_stats_or_reuses_an_old_board(sd, tmp_path, code):
    src = _share_source(sd)
    prefix = "https://www.datatft.com/team-builder/"
    src.overrides[80] = {"teamUrl": prefix + "AUABUB1BV|xs19"}
    assert dt.sync_rank(sd, post=src, cache_dir=tmp_path)["rows"][0]["guide"]
    src.overrides[80] = {"teamUrl": prefix + code + "|xs19"}
    result = dt.sync_rank(sd, post=src, cache_dir=tmp_path, force=True)
    assert result["detail_errors"] == 0
    assert result["rows"][0]["guide"] is None and result["rows"][0]["avg_place"] == 3.5


@pytest.mark.parametrize("url", [123, None, "https://example.org/team-builder/AUABUB1BV|xs19",
                                "https://www.datatft.com/team-builder/AUABUB1BV|xs20"])
def test_only_recognised_team_builder_links_can_supply_a_board(sd, tmp_path, url):
    src = _share_source(sd)
    src.overrides[80] = {"teamUrl": url}
    assert dt.sync_rank(sd, post=src, cache_dir=tmp_path)["rows"][0]["guide"] is None
