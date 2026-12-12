"""Layout rules of the panel stylesheets (cloudpeak/web/panel.css, strip.css) that the DOM tests cannot
see: read from the CSS text (selector -> declarations, last rule wins as in the browser for equal
specificity). The top-level rules are the second screen's one-screen layout (and the strip's); the
@media / @container blocks make the full view fit smaller windows (tests/ui/fit_check.py measures that in
a browser)."""

import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "cloudpeak" / "web"
BLOCK = r"@(?:media|container)([^{]*)\{((?:[^{}]*\{[^{}]*\})*[^{}]*)\}"


def _css(name):
    return re.sub(r"/\*.*?\*/", "", (WEB / name).read_text(encoding="utf-8"), flags=re.S)


def _parse(css):
    out = []
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        decl = dict((k.strip(), v.strip()) for k, v in (d.split(":", 1) for d in body.split(";") if ":" in d))
        for s in sel.split(","):
            out.append((" ".join(s.split()), decl))
    return out


def rules(name="panel.css"):
    """[(selector, {property: value})] of the top-level rules (media and container blocks skipped)."""
    return _parse(re.sub(BLOCK, "", _css(name)))


def blocks(name="panel.css"):
    """[(prelude, [(selector, {property: value})])] of the @media / @container blocks, in order."""
    return [(" ".join(pre.split()), _parse(body)) for pre, body in re.findall(BLOCK, _css(name))]


def block_prop(prelude, selector, name, sheet="panel.css"):
    vals = [d[name] for pre, rs in blocks(sheet) if pre == prelude for s, d in rs if s == selector and name in d]
    return vals[-1] if vals else None


def min_px(value):
    """The smallest px a font-size can take: a px value, or a clamp()'s lower bound."""
    m = re.fullmatch(r"clamp\((\d+(?:\.\d+)?)px,.*\)", value) or re.fullmatch(r"(\d+(?:\.\d+)?)px", value)
    return float(m.group(1)) if m else None


def prop(selector, name, sheet="panel.css"):
    vals = [d[name] for s, d in rules(sheet) if s == selector and name in d]
    return vals[-1] if vals else None


def test_in_a_game_nothing_scrolls_and_only_the_comps_table_may():
    assert prop("body.full", "overflow") == "hidden" and prop("#app", "overflow") == "hidden"
    assert prop(".col", "overflow") == "hidden" and prop(".ccard", "overflow") == "hidden"
    assert prop(".ct-body", "overflow-y", "comptable.css") == "auto"
    scrolls = [s for s, d in rules() if re.search(r"auto|scroll", d.get("overflow", "") + d.get("overflow-y", ""))]
    assert scrolls == [], scrolls


def test_long_text_is_cut_on_one_line_and_the_opponents_columns_are_sized():
    assert prop(".ell", "white-space") == "nowrap" and prop(".ell", "text-overflow") == "ellipsis"
    assert prop("table.opp", "table-layout") == "fixed" and prop("table.opp col.oc-name", "width")
    assert prop(".hex-name-text", "-webkit-line-clamp") == "2"
    assert float(prop(".hex-name.long", "font-size").rstrip("px")) < float(prop(".hex-name", "font-size").rstrip("px"))


def test_the_hex_boards_item_icons_and_stars_paint_over_the_next_row():
    """Rows overlap by a quarter of a hex less the gap: a later row's cells painted over the item icons of the row above."""
    assert prop(".hex-board", "isolation") == "isolate"
    assert int(prop(".hex-items", "z-index")) > int(prop(".hex-stars", "z-index")) >= 1
    assert prop(".hex-cell.carry", "filter") is None and prop(".hex-cell.carry::before", "z-index") == "-1"


def test_the_strip_is_opaque_and_its_text_is_at_least_12px():
    for sel in (".strip", "html, body.strip-page"):
        bg = [d.get("background") for s, d in rules("strip.css") if s in sel.split(", ") and d.get("background")]
        # opaque in both themes: a hex colour, or light-dark(an opaque light one, an opaque dark one)
        assert bg and all(re.fullmatch(r"#[0-9a-f]{6}|light-dark\(rgb\(\d+, \d+, \d+\), #[0-9a-f]{6}\)", b) for b in bg), (sel, bg)
    sizes = [float(v.rstrip("px")) for s, d in rules("strip.css") for k, v in d.items() if k == "font-size" and v.endswith("px")]
    small = [(s, d["font-size"]) for s, d in rules("strip.css") if "font-size" in d and float(d["font-size"].rstrip("px")) < 12]
    assert sizes and not small, small  # the stars on the strip's hexes too


def test_no_text_in_the_full_view_is_below_12px():
    every = rules() + [r for _, rs in blocks() for r in rs]
    sizes = [(s, d["font-size"], min_px(d["font-size"])) for s, d in every if "font-size" in d and d["font-size"] not in ("inherit",)]
    assert all(px is not None for _, _, px in sizes), [x for x in sizes if x[2] is None]  # px or clamp(<px>, ...)
    small = [(s, v) for s, v, px in sizes if px < 12]
    assert not small, small


ONE = "(((min-width: 1800px) and (max-width: 2199.98px) and (min-height: 900px)) or ((min-width: 2200px) and (min-height: 1250px)))"
ONE_MID = "(min-width: 1800px) and (max-width: 2199.98px) and (min-height: 900px)"
# the text sized by the width: under 2200px, and wherever the page scrolls (outside ONE_SCREEN)
SCALED = "(max-width: 2199.98px), not all and " + ONE


def test_the_one_screen_size_is_the_same_in_the_page_and_the_stylesheet_and_smaller_the_page_scrolls():
    """1800 - 2199 x at least 900 (a 1080p screen, a 4K one at 175 %) and at least 2200 x 1250 (the second screen): one
    screen, the fold (core.js oneScreen, the top-level rules and, from 1800 to 2199px wide, the one-screen block).
    Elsewhere: the flow block - the page scrolls, no box cuts or folds, the one-line lists wrap, and no box scrolls on
    its own (the card's unit table, which did, is gone: its copies left are D 到哪停's)."""
    assert "const ONE_SCREEN = '" + ONE + "';" in (WEB / "core.js").read_text(encoding="utf-8")
    flow = "not all and " + ONE
    assert [pre for pre, _ in blocks()].count(flow) == 1
    assert block_prop(flow, "body.full", "overflow") == "visible" and block_prop(flow, "body.full", "height") == "auto"
    assert block_prop(flow, ".full #app", "overflow") == "visible" and block_prop(flow, ".full .col", "overflow") == "visible"
    assert block_prop(flow, ".full .ccard", "overflow") == "visible" and block_prop(flow, ".full .ccard", "height") == "auto"
    assert block_prop(flow, ".full .cap-row", "flex-wrap") == "wrap" and block_prop(flow, ".full .cap-row", "overflow") == "visible"
    flow_rules = next(rs for pre, rs in blocks() if pre == flow)
    cut = [s for s, d in flow_rules if d.get("overflow") in ("hidden", "clip")]
    scrolls = [s for s, d in flow_rules if re.search(r"auto|scroll", d.get("overflow", "") + d.get("overflow-x", "") + d.get("overflow-y", ""))]
    assert not cut and scrolls == [], (cut, scrolls)
    assert prop(".para", "white-space") == "normal"  # a sentence wraps (para() in core.js), a name is cut (line())


def matches(query, w, h):
    """Whether a media query list (the subset panel.css uses: not all and, and, or, parentheses, min / max width and
    height in px, commas) matches a w x h window."""
    def feature(text):
        m = re.fullmatch(r"(min|max)-(width|height):\s*(\d+(?:\.\d+)?)px", text.strip())
        assert m, text
        v = w if m.group(2) == "width" else h
        return v >= float(m.group(3)) if m.group(1) == "min" else v <= float(m.group(3))

    def condition(s):
        """(<feature>) or (<condition>) terms joined by and, or by or (not both without parentheses)"""
        terms, ops, depth, start = [], [], 0, 0
        for i, c in enumerate(s):
            if c == "(":
                start = i if depth == 0 else start
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    terms.append(s[start + 1:i].strip())
            elif depth == 0 and s.startswith(("and ", "or "), i) and s[i - 1] == " ":
                ops.append(s[i:i + 3].strip())
        assert terms and len(set(ops)) <= 1 and len(ops) == len(terms) - 1, s
        vals = [condition(t) if t.startswith("(") else feature(t) for t in terms]
        return any(vals) if ops[:1] == ["or"] else all(vals)

    out = False
    for q in query.split(","):
        q = q.strip()
        out = out or (not condition(q[len("not all and "):]) if q.startswith("not all and ") else condition(q))
    return out


def test_one_screen_is_from_1800_x_900_under_2200px_wide_and_from_2200_x_1250_and_the_flow_block_is_everywhere_else():
    """From 2200px wide the one-screen layout is the second screen's (fixed columns, the full text sizes), which a window
    under 1250px high cannot hold: there the page scrolls (an ultrawide screen's maximised browser, 2560 x 945, had 17 of
    its 18 game pages cut or under the window when one screen began at 1800 x 900 at any width). The flow block is
    exactly the rest; the proportional block and the two-column block never meet the wrong one; the text is sized by
    the width wherever the page scrolls, as it was in the flow block (2560 x 945 the same page as before)."""
    flow = "not all and " + ONE
    one_at = ["1800x900", "1920x945", "1920x1040", "2194x1130", "2199x1249", "2200x1250", "2560x1360", "3440x1310", "3840x2050"]
    flow_at = ["1799x1000", "1600x900", "1366x768", "390x844", "2199x899", "2200x1249", "2560x945", "2560x1200", "3440x1000", "2752x1020"]
    for size in one_at + flow_at:
        w, h = map(int, size.split("x"))
        assert matches(ONE, w, h) == (size in one_at), size
    medium = "(min-width: 1300px) and (max-width: 1799.98px), (min-width: 1800px) and (max-width: 2199.98px) and (max-height: 899.98px)"
    for w in range(300, 4001, 50):
        for h in range(300, 2401, 25):
            one = matches(ONE, w, h)
            assert one != matches(flow, w, h), (w, h)
            assert not matches(ONE_MID, w, h) or one, (w, h)  # the proportional columns only in one screen
            assert not (matches(medium, w, h) and one), (w, h)  # two columns only where the page scrolls
            assert matches(SCALED, w, h) == (w < 2200 or not one), (w, h)  # the second screen's own sizes only on it


def test_from_1800_to_2199px_wide_one_screen_has_three_columns_in_proportion_and_the_card_keeps_its_builds_beside_the_board():
    """The second screen's layout with the columns in proportion to the window (the now column, the card, the
    opponents; the offer's augments over its three panels, its card beside them), nothing that scrolls or wraps
    the page; the text sized by the width as below the one-screen size. In one screen (body.one) the game page's card
    narrower than 1200px keeps the builds beside the board (under it they made the card as tall as both), its side
    columns narrower, the hexes still sized by what is left."""
    assert [pre for pre, _ in blocks()].count(ONE_MID) == 1
    cols = block_prop(ONE_MID, ".full .cols.game", "grid-template-columns").split(" minmax(0, 1fr) ")
    assert len(cols) == 2 and all(c.startswith("clamp(") and c.endswith(", 540px)" if i == 0 else ", 640px)") for i, c in enumerate(cols)), cols
    assert block_prop(ONE_MID, ".full .offer-bottom", "grid-template-columns") == "repeat(3, minmax(0, 1fr))"
    rules = next(rs for pre, rs in blocks() if pre == ONE_MID)
    assert not [s for s, d in rules if re.search(r"auto|scroll|visible", d.get("overflow", "") + d.get("overflow-y", ""))]
    assert block_prop(SCALED, ".full .call-action", "font-size").startswith("clamp(")
    inner = "ccard (max-width: 1199.98px)"
    one = ".one .ccard.size-l .cc-body"
    assert block_prop(inner, one, "grid-template-columns") == "var(--side-l) minmax(0, 1fr) var(--side-r)"
    side_l = px(block_prop(inner, ".ccard.size-l .cc-body", "--side-l"))
    gap = px(block_prop(inner, ".ccard.size-l .cc-body", "gap"))
    assert px(block_prop(inner, one, "--hex-pad")) >= side_l + px(block_prop(inner, one, "--side-r")) + 2 * gap + 16
    assert block_prop(inner, ".one .ccard.size-l .cc-builds", "grid-column") == "auto"


def test_when_the_data_stops_the_full_view_dims_all_its_advice_as_the_strip_does_under_one_red_line():
    """body.stale (app.js): the columns - the call, the alternatives, the shop, the card, the opponents, the offer's cards -
    are dimmed as much as the strip greys its advice, under a red line that stays on show however far the page is
    scrolled; the small label at the top bar's right end is gone."""
    strip = next(d for s, d in rules("strip.css") if s == ".strip.stale > :not(.s-stale)")
    assert prop("body.stale .cols", "opacity") == strip["opacity"] and prop("body.stale .cols", "filter") == strip["filter"]
    assert prop(".stale-banner", "background") == "var(--red)" and px(prop(".stale-banner", "font-size")) >= 20
    assert block_prop("not all and " + ONE, ".full .stale-banner", "position") == "sticky"
    assert not [s for s, _ in rules() + [r for _, rs in blocks() for r in rs] if "stale-bar" in s]


def test_the_columns_reflow_by_width_and_one_column_keeps_the_priority_order():
    pre = [p for p, _ in blocks()]
    # 2 columns from 1300px wide up to the one-screen size, and up to 2199px wide in a window under 900px
    medium = "(min-width: 1300px) and (max-width: 1799.98px), (min-width: 1800px) and (max-width: 2199.98px) and (max-height: 899.98px)"
    assert medium in pre and "(max-width: 1299.98px)" in pre and "(max-width: 599.98px)" in pre
    # the left column (the call, the alternatives, ...) runs down beside the card and the opponents under it: no row of
    # empty space under either
    assert block_prop(medium, ".full .cols.game", "grid-template-areas") == '"left mid" "left right"'
    narrow = "(max-width: 1299.98px)"
    assert block_prop(narrow, ".full .cols.game > .col", "display") == "contents"
    order = {s: int(d["order"]) for p, rs in blocks() if p == narrow for s, d in rs if "order" in d}
    pos = lambda name: order['.full .cols.game .sec[data-name="' + name + '"]']  # noqa: E731
    assert pos("call") < order[".full .cols.game .card-area"] < pos("shop") == pos("stop") < pos("alts") < pos("scout")
    # the left column's newer blocks: 装备 with the shop and D 到哪停, 纹章 and 羁绊天梯 after the alternatives
    assert pos("gear") == pos("shop") and pos("alts") < pos("field") < pos("emblems") == pos("ladder") < pos("scout")
    assert {'.full .cols.game .sec[data-name="items"]', '.full .cols.game .sec[data-name="fast9"]'}.isdisjoint(order)  # no 按你的装备 nor 九五 block
    assert block_prop("(max-width: 999.98px)", ".full .offer-grid", "grid-template-columns") == "minmax(0, 1fr)"  # the 3 cards stack


def px(v):
    return float(str(v).rstrip("px"))


def test_the_card_sizes_its_board_by_its_own_width_so_the_board_is_never_cut():
    """The card is its own size container (wherever it is drawn: the planning column, the offer's column, the home
    page's card, the gallery, the comps table). A hex is as wide as fits: the board is 8.54 hexes wide (7 hexes, 6
    gaps of 0.16 hex, half a hex and a gap for the shifted rows) next to the side columns (--hex-pad: at least the
    traits, the builds, the gaps and the board's 16px padding), at most 92px (l), 72px (xl: the reference's 56-64 in
    its 820px card; home.css caps that card at 960px) and 64px (m). The
    owner's "阵容站位图都只显示一半" was a fixed-size board in a narrower column that clipped it."""
    assert prop(".ccard:not(.size-s)", "container") == "ccard / inline-size"
    body = ".ccard:not(.size-s) .cc-body"
    hw = prop(body, "--hex-w")
    assert hw == "clamp(28px, calc((100cqw - var(--hex-pad)) / 8.54), var(--hex-max))", hw
    assert prop(body, "--hex-h") == "calc(var(--hex-w) * 1.1547)" and prop(body, "--hex-gap") == "calc(var(--hex-w) * 0.16)"
    assert prop(".hex-row", "gap") == "var(--hex-gap, 3px)" and prop(".hex-row.shifted", "padding-left") == "calc((var(--hex-w) + var(--hex-gap, 3px)) / 2)"
    assert px(prop(".ccard", "--hex-max")) == 92 and px(prop(".ccard.size-xl", "--hex-max")) == 72 and px(prop(".ccard.size-m", "--hex-max")) == 64
    # wide: traits | board | builds
    assert prop(body, "grid-template-columns") == "var(--side-l) minmax(0, 1fr) var(--side-r)"
    assert px(prop(body, "--hex-pad")) >= px(prop(body, "--side-l")) + px(prop(body, "--side-r")) + 2 * px(prop(".cc-body", "gap")) + 16
    # the builds go under the board: a game's cards under 1200px, the home page's card (as the reference) under 900px;
    # under 700px one column (the traits in a row)
    for pre, size in (("ccard (max-width: 1199.98px)", "l"), ("ccard (max-width: 1199.98px)", "m"), ("ccard (max-width: 899.98px)", "xl")):
        b = ".ccard.size-" + size + " .cc-body"
        assert block_prop(pre, b, "grid-template-columns") == "var(--side-l) minmax(0, 1fr)", size
        assert block_prop(pre, ".ccard.size-" + size + " .cc-builds", "grid-column") == "1 / -1", size
        assert px(block_prop(pre, b, "--hex-pad")) >= px(block_prop(pre, b, "--side-l")) + px(block_prop(pre, b, "gap")) + 16, size
    narrow = "ccard (max-width: 699.98px)"
    assert block_prop(narrow, body, "grid-template-columns") == "minmax(0, 1fr)" and px(block_prop(narrow, body, "--hex-pad")) >= 16
    assert block_prop(narrow, ".ccard .cc-traits", "flex-direction") == "row"
    # the strip's card keeps its own fixed hexes (strip.css), no gaps
    assert prop(".ccard.size-s", "--hex-gap") == "0px" and prop(".strip .ccard.size-s", "--hex-w", "strip.css") == "30px"


def test_the_strip_windows_own_size_matches_none_of_the_strips_normal_browser_rules():
    """/strip in a normal browser is drawn at its content's height (under 540px wide its rows wrap); the strip
    window (560 x 250 by default) keeps its fixed design."""
    pre = [p for p, _ in blocks("strip.css")]
    assert pre == ["(min-height: 400px), (max-width: 539.98px)", "(max-width: 539.98px)"], pre
    for p in pre:
        for q in p.split(", "):
            m = re.fullmatch(r"\((min-height|max-width): (\d+(?:\.\d+)?)px\)", q)
            assert m and (float(m.group(2)) > 250 if m.group(1) == "min-height" else float(m.group(2)) < 560), q


def test_the_strip_window_scales_a_frame_and_the_normal_browser_rules_never_apply_in_it():
    """The strip window is any size in CSS px (980 x 438 on a 4K game at 100 %, 280 x 125 on a 1080p game at
    175 %): there (html.fit) the frame is scaled from its top-left corner and no @media rule of the strip applies."""
    assert prop(".s-frame", "transform-origin", "strip.css") == "0 0" and prop(".s-frame", "display", "strip.css") == "flex"
    assert prop(".strip", "height", "strip.css") == "100%" and prop(".strip", "overflow", "strip.css") == "hidden"
    scoped = [s for _, rs in blocks("strip.css") for s, _ in rs]
    assert scoped and all(s.startswith("html:not(.fit)") for s in scoped), [s for s in scoped if not s.startswith("html:not(.fit)")]


def test_the_strips_rail_hangs_from_its_top_right_corner_and_the_first_line_ends_before_it():
    """The controls take no room from the card: they sit over the strip's top right corner, and only the first
    line - whichever it is: the call, the pick, the stale bar, a line added later - is shortened by the rail's
    width; the rail is no taller than that line and the strip's top padding, so the second line starts below it."""
    assert (prop(".s-rail", "position", "strip.css"), prop(".s-rail", "top", "strip.css"), prop(".s-rail", "right", "strip.css")) == ("absolute", "0", "0")
    assert prop(".s-frame", "position", "strip.css") == "relative" and prop(".s-frame.no-rail .s-rail", "display", "strip.css") == "none"
    assert "--rail-w" in prop(".s-frame:not(.no-rail) .strip > :first-child", "margin-right", "strip.css")
    rail, first = px(prop(".s-rail", "height", "strip.css")), px(prop(".s-call", "height", "strip.css"))
    top = px(prop(".strip", "padding", "strip.css").split()[0])
    assert 30 <= rail <= top + first and prop(".s-pick", "height", "strip.css") == prop(".s-call", "height", "strip.css")
    assert px(prop(".s-ctl", "font-size", "strip.css")) >= 13


def test_the_builds_keep_their_column_the_unplaced_row_wraps_in_the_board_and_a_hex_tag_is_not_the_shop_grid():
    """The carries' builds keep their column beside the board (a grid under it on a narrower card), the units without
    a position wrap inside the board's width; a hex tag's class (tag-shop) is not the shop mirror's grid
    (.shop-grid), which once stretched every 商店有 tag to a 5-column grid; an empty hex is not .empty (the page's
    padded empty message)."""
    assert px(prop(".ccard:not(.size-s) .cc-body", "--side-r")) >= 230
    assert "inline-size" in prop(".unplaced", "contain")
    sels = [s for s, _ in rules()]
    assert ".shop" not in sels and ".shop-grid" in sels and ".hex-tag.tag-shop" in sels and ".hex-tag.shop" not in sels
    assert prop(".empty", "padding") and "'hex-cell' + (u ? '' : ' hex-void')" in (WEB / "card.js").read_text(encoding="utf-8")


def test_the_comp_table_is_one_portrait_table_on_its_page_and_in_a_fixed_layer_whose_body_alone_scrolls():
    """阵容表: the comps by tier as portraits (home.js, home.css: a row per tier that wraps), out of a game the #comps page,
    in a game the same table in a layer fixed over the game page (comptable.js, comptable.css; the game page never
    scrolls): only the layer's body scrolls, up and down, never sideways; nothing under 12px."""
    every = rules("comptable.css") + [r for _, rs in blocks("comptable.css") for r in rs]
    small = [(s, d["font-size"]) for s, d in every if "font-size" in d and (min_px(d["font-size"]) or 0) < 12]
    assert not small, small
    scrolls = [s for s, d in every if re.search(r"auto|scroll", d.get("overflow", "") + d.get("overflow-y", "") + d.get("overflow-x", ""))]
    assert scrolls == [".ct-body"] and prop(".ct-body", "overflow-x", "comptable.css") == "hidden"
    assert prop(".ct-ov", "position", "comptable.css") == "fixed" and prop(".ct-box", "max-height", "comptable.css") == "100%"
    assert prop(".h-rank-row", "display", "home.css") == "flex" and prop(".h-rank-row", "flex-wrap", "home.css") == "wrap"
    table = (WEB / "comptable.js").read_text(encoding="utf-8")
    assert "renderHome.compsTable(" in table and "ct-row" not in table  # the page's table, not a second one


def test_one_bar_for_every_page_its_nav_straight_on_it_wrapping_instead_of_a_menu_or_a_scroll():
    """The app's one bar (nav.js appBar, app.css) on the game page, the home page and its lists, the content pages and the
    review page: nine items of one style, no groups (no separators), the page on show gold, centred on the bar (three
    columns, the outer two of one width: the brand and where the game stands on the left); a bar too narrow for that
    puts the nav under the brand, where the items wrap - no dropdown, no hidden item, no bar that scrolls sideways or
    has a fixed height. The pages' own sheets keep no nav rules of their own; the pages' palette is the app's tokens
    (the game page's layouts keep theirs)."""
    assert prop(".appbar", "display", "app.css") == "grid" and prop(".appbar", "height", "app.css") is None
    assert prop(".appbar", "grid-template-columns", "app.css") == "minmax(0, 1fr) auto minmax(0, 1fr)"
    assert prop(".appbar > .navbar", "grid-column", "app.css") == "2" and prop(".appbar > .navbar", "justify-content", "app.css") == "center"
    assert block_prop("(max-width: 1099.98px)", ".appbar", "grid-template-columns", "app.css") == "minmax(0, 1fr) auto"  # the switch beside the brand
    assert block_prop("(max-width: 1099.98px)", ".appbar > .navbar", "grid-column", "app.css") == "1 / -1"
    assert prop(".navbar", "flex-wrap", "app.css") == "wrap" and prop(".nav-item", "white-space", "app.css") == "nowrap"
    assert px(prop(".nav-item", "font-size", "app.css")) >= 12 and prop(".nav-item.on", "background", "app.css") == "var(--app-gold-grad)"
    every = rules("app.css") + [r for _, rs in blocks("app.css") for r in rs]
    small = [(s, d["font-size"]) for s, d in every if "font-size" in d and (min_px(d["font-size"]) or 0) < 12]
    assert not small, small
    for sheet in ("panel.css", "home.css", "pages.css", "style.css"):
        sels = [s for s, _ in rules(sheet) + [r for _, rs in blocks(sheet) for r in rs]]
        assert not [x for x in sels if re.search(r"\.nav-(item|sep)\b|\.navbar\b|\.top-nav\b", x)], sheet
        assert sheet == "panel.css" or "var(--app-" in _css(sheet), sheet  # the game page keeps its own palette under the bar
    pnav = [d for s, d in rules("pages.css") if s == "html.pg-on #pnav"]
    assert pnav and "overflow-x" not in pnav[-1] and "height" not in pnav[-1]
    nav = (WEB / "nav.js").read_text(encoding="utf-8")
    assert "nav-sep" not in nav
    for page in ("home.js", "app.js", "review.js"):
        src = (WEB / page).read_text(encoding="utf-8")
        assert "appBar(" in src and "查资料" not in src and "h-menu" not in src, page
    for html in ("index.html", "review.html"):
        assert "/static/app.css" in (WEB / html).read_text(encoding="utf-8") and "/static/nav.js" in (WEB / html).read_text(encoding="utf-8"), html


def test_every_page_follows_the_systems_light_or_dark_setting_over_the_cloud_summit_background():
    """Light and dark as the system is set, or as the nav's switch forces it (html[data-theme]): app.css declares
    color-scheme light dark, data-theme light / dark force color-scheme; the colour tokens and the colours written in
    place are light-dark(LIGHT, DARK), so they follow it; the tokens that are images (the 云巅 picture, the sky, the
    gradients) take their light value under :root[data-theme="light"] and, on auto, under the light media query - never
    under the media query alone. Only the two local paintings can load. The game view veils the scene."""
    app = _css("app.css")
    assert "color-scheme: light dark" in app
    assert ':root[data-theme="dark"] { color-scheme: dark; }' in app and ':root[data-theme="light"] { color-scheme: light; }' in app
    forced = re.findall(r':root\[data-theme="light"\] \{([^}]*)\}', app)
    assert any(all(t in b for t in ("--app-art:", "--app-sky:", "--app-gold-grad:")) for b in forced) and any("--tier-prismatic-grad:" in b for b in forced)
    for sheet in ("app.css", "panel.css", "home.css", "pages.css", "style.css", "strip.css", "comptable.css"):
        for pre, body in re.findall(BLOCK, _css(sheet)):
            if "prefers-color-scheme" in pre:  # the system's choice counts only where the switch did not force one
                assert all(':root:not([data-theme="dark"])' in s for s, _ in _parse(body)), (sheet, body[:80])
    toks = re.search(r":root \{([^}]*)\}", app).group(1)
    assert all("light-dark(" in ln for ln in toks.split(";") if re.match(r"\s*--app-(text|muted|gold|panel|line|ring|field|good|bad|bar-bg|surface|scrim|veil):", ln))
    night, day = ('url("/static/summit-' + key + '.webp")' for key in ("night", "dawn"))
    assert re.findall(r"url\([^)]*\)", app) == [night, day, day]
    assert "--app-art: " + night in toks
    assert any("--app-art: " + day in b for b in forced)
    assert block_prop('(prefers-color-scheme: light)', ':root:not([data-theme="dark"])', '--app-art', 'app.css') == day
    assert "var(--app-landscape)" in toks and "var(--app-lobby-bg)" in _css("home.css")
    tokens = re.search(r":root \{([^}]*)\}", _css("panel.css")).group(1)
    assert all("light-dark(" in line for line in tokens.split(";") if re.match(r"\s*--(bg|panel|line|text|muted|soft|gold|blue|green|red|orange|warn)\b", line))
    for sheet in ("panel.css", "home.css", "pages.css", "style.css", "strip.css", "comptable.css"):
        assert "light-dark(" in _css(sheet), sheet
    assert prop("body.full", "background") == "var(--app-game-bg)" and "--app-veil" in app


def test_an_augment_icon_sits_on_a_tile_of_its_tier_and_the_card_under_the_comps_table_is_as_wide_as_the_table():
    """An augment's icon as the game's choice card shows it (core.js augTile, app.css .aug-tile): no frame in the tier's
    colour - the glyph itself comes coloured (server augicon.py) - on a dark tile the card's colour, drawn as it is (no
    blending), the tile no bigger than the icon; the card that opens under the comps table spans the table's width (no
    960px cap there)."""
    css = dict(rules("app.css"))
    assert prop(".aug-tile > img", "mix-blend-mode", "app.css") == "normal" and prop(".aug-tile", "overflow", "app.css") == "hidden"
    assert "padding" not in css[".aug-tile"] and "radial-gradient" in prop(".aug-tile", "background", "app.css")
    assert not any(sel.startswith((".aug-tile::before", ".aug-tile.tile-")) for sel in css)
    assert prop(".home .h-rank-detail .ccard.size-xl", "max-width", "home.css") == "none"
    web = WEB
    for name in ("card.js", "app.js", "home.js", "pages.js", "strip.js"):
        assert "ico('augments'" not in (web / name).read_text(encoding="utf-8"), name  # every augment icon is a tile
