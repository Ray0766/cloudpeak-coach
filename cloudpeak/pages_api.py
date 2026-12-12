"""Routes of the content pages (``web/pages.js``): the data ``pages.PagesData`` builds, read-only.

``GET /api/pages/comps`` (热门阵容), ``/api/pages/comp?key=`` (one comp's tabs), ``/api/pages/units`` (弈子),
``/api/pages/unit?id=`` (one unit's item and build tables), ``/api/pages/items`` (装备评级),
``/api/pages/augments`` (强化评级). Like the panel's other GET routes: a cross-site request is refused (the
Host check of ``server.create_app`` covers the rest), a key or id is checked before it is looked up, and a
failure answers a message the page shows in place of the list. ``register_pages(app, data)`` adds them."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .pages import PagesData

COMP_KEY = re.compile(r"[A-Za-z0-9_:+.\-]{1,120}")  # as server.COMP_KEY
UNIT_ID = re.compile(r"[A-Za-z0-9_+\-]{1,120}")  # a set-data unit id


def _answer(request: Request, build: Callable[[], Any], what: str) -> JSONResponse:
    if request.headers.get("sec-fetch-site") == "cross-site":
        return JSONResponse({"error": "来源不匹配"}, status_code=403)
    try:
        data = build()
    except Exception as exc:  # the page shows this in the list's place
        return JSONResponse({"error": f"{what}生成失败：{type(exc).__name__}: {exc}"[:300]}, status_code=500)
    if data is None:
        return JSONResponse({"error": f"没有这个{what}"}, status_code=404)
    if isinstance(data, dict) and data.get("error"):
        return JSONResponse(data, status_code=400)
    return JSONResponse(data, headers={"Cache-Control": "no-cache"})


def register_pages(app: FastAPI, data: PagesData) -> None:
    @lru_cache(maxsize=1)
    def planner():
        from .plannerdata import planner_payload

        return planner_payload(data.setdata)

    @lru_cache(maxsize=1)
    def recipes():
        from .recipes import recipe_payload

        return recipe_payload(data.setdata)

    @app.get("/api/pages/planner")
    def pages_planner(request: Request) -> JSONResponse:
        return _answer(request, planner, "阵容模拟")

    @app.get("/api/pages/recipes")
    def pages_recipes(request: Request) -> JSONResponse:
        return _answer(request, recipes, "装备合成")

    @app.get("/api/pages/odds")
    def pages_odds(request: Request, unit: str, held: int, other: int, target: int, gold: int) -> JSONResponse:
        if not UNIT_ID.fullmatch(unit) or target not in (1, 3, 9) or not (
            0 <= held <= 9 and 0 <= other <= 100 and 0 <= gold <= 300
        ):
            return JSONResponse({"error": "请检查弈子、已有张数、同行持有和金币"}, status_code=400)
        return _answer(request, lambda: roll_table(data.setdata, unit, held, other, target, gold), "弈子的卡池资料")

    @app.get("/api/pages/comps")
    def pages_comps(request: Request) -> JSONResponse:
        return _answer(request, data.comps, "阵容列表")

    @app.get("/api/pages/comp")
    def pages_comp(request: Request, key: str = "") -> JSONResponse:
        if not COMP_KEY.fullmatch(key or ""):
            return JSONResponse({"error": "key 不合法"}, status_code=400)
        return _answer(request, lambda: data.comp(key), "阵容")

    @app.get("/api/pages/units")
    def pages_units(request: Request) -> JSONResponse:
        return _answer(request, data.units, "弈子列表")

    @app.get("/api/pages/unit")
    def pages_unit(request: Request, id: str = "") -> JSONResponse:  # noqa: A002 - the query parameter's name
        if not UNIT_ID.fullmatch(id or ""):
            return JSONResponse({"error": "id 不合法"}, status_code=400)
        return _answer(request, lambda: data.unit(id), "弈子")

    @app.get("/api/pages/items")
    def pages_items(request: Request) -> JSONResponse:
        return _answer(request, data.items, "装备评级")

    @app.get("/api/pages/augments")
    def pages_augments(request: Request) -> JSONResponse:
        return _answer(request, data.augments, "强化评级")


def roll_table(setdata, uid: str, held: int, other: int, target: int, gold: int) -> dict[str, Any] | None:
    """Standalone what-if table. Only the selected champion is removed from the set's original shop pool."""
    from . import pool

    champion = setdata.champion_by_id().get(uid)
    if not champion or not champion.shop_unit or not champion.pool_count or not champion.cost or champion.shop_tier not in range(1, 6):
        return None
    if held + other > champion.pool_count:
        return {"error": "持有数合计超过这张弈子的卡池总数"}
    pools = pool.pool_remaining(setdata, {uid: {"lo": held, "hi": held}}, {uid: other})
    total, _ = pool.tier_remaining(setdata, pools, champion.shop_tier, set(), include=[uid])
    left = pools[uid]["max"]
    need = max(0, target - held)
    rows = []
    for level in pool.SHOP_ODDS:
        odds = pool.level_odds(level)
        q = odds["odds"][champion.shop_tier - 1]
        finish = pool.hit_within_gold(need, gold, champion.cost, q, total, left)
        rows.append({"level": level, "verified": odds["verified"] and str(setdata.set_key) == "19", "rate": q,
                     "next": pool.p_in_next_shop(q, total, left) if left else 0,
                     "finish": min(1.0, max(0.0, finish))})
    return {"total": total, "left": left, "need": need, "cost": champion.cost, "refresh": pool.REROLL_COST, "rows": rows}
