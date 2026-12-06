"""Routes of the content pages (``web/pages.js``): the data ``pages.PagesData`` builds, read-only.

``GET /api/pages/comps`` (热门阵容), ``/api/pages/comp?key=`` (one comp's tabs), ``/api/pages/units`` (弈子),
``/api/pages/unit?id=`` (one unit's item and build tables), ``/api/pages/items`` (装备评级),
``/api/pages/augments`` (强化评级). Like the panel's other GET routes: a cross-site request is refused (the
Host check of ``server.create_app`` covers the rest), a key or id is checked before it is looked up, and a
failure answers a message the page shows in place of the list. ``register_pages(app, data)`` adds them."""

from __future__ import annotations

import re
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
    return JSONResponse(data, headers={"Cache-Control": "no-cache"})


def register_pages(app: FastAPI, data: PagesData) -> None:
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
