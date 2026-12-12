"""Configuration: built-in defaults deep-merged with ``config.yaml`` in the home folder.

The home folder holds everything the tool writes and everything that is this machine's own: ``data/``,
``logs/`` and ``config.yaml``. Which folder it is (``home_dir``): the one the environment variable
``CLOUDPEAK_HOME`` names, when it is set; else, in the packaged app (the installer's program, built by
tools/build_app.py), ``%LOCALAPPDATA%\\CloudpeakCoach``; else - run from source - the checkout (``ROOT``).
It is decided once, when this module is imported (the test suite sets the variable to a temp folder before
importing the package, so no test reads or writes the checkout's data)."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any, Mapping

HOME_ENV = "CLOUDPEAK_HOME"
APP_NAME = "CloudpeakCoach"  # the packaged app's folders: the program in %LOCALAPPDATA%\Programs\<it>, its home in %LOCALAPPDATA%\<it>
ROOT = Path(__file__).resolve().parent.parent  # the code: the checkout (in the packaged app, the folder the package is in)


def is_app() -> bool:
    """True in the packaged app: its build adds the module ``cloudpeak._build`` (APP = True), a checkout has none."""
    try:
        from . import _build  # type: ignore[attr-defined]
    except ImportError:
        return False
    return bool(getattr(_build, "APP", False))


# What the packaged app's player does where a page of the source run names a command: the app has no console and
# none of the commands (python -m cloudpeak ...); its tray menu fetches the data again and runs the self-test
# (cloudpeak.tray, cloudpeak.desktop: its self-test's own hints say the same, desktop.app_hints).
APP_REFETCH = "从托盘图标的菜单点「重新取数据」"
APP_SELFTEST = "从托盘图标的菜单点「自检」检查数据和环境"


def for_player(source: str, app: str) -> str:
    """What a page or a message tells the player to do: ``app`` in the packaged app (``is_app``: the tray's
    重新取数据 and 自检, APP_REFETCH / APP_SELFTEST), ``source`` run from source (the command, which a player of the
    installed app could not run)."""
    return app if is_app() else source


def home_dir(environ: Mapping[str, str], app: bool, root: Path = ROOT) -> Path:
    """The home folder: ``CLOUDPEAK_HOME`` when it is set (not empty); else, for the packaged app (``app``),
    ``CloudpeakCoach`` in the user's local application data (``LOCALAPPDATA``; the profile's AppData\\Local when
    that is not set); else the checkout ``root``. Naming a folder creates nothing."""
    named = environ.get(HOME_ENV)
    if named:
        return Path(named).expanduser().resolve()
    if app:
        local = environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local).expanduser().resolve() / APP_NAME
    return root


HOME = home_dir(os.environ, is_app())
DATA_DIR = HOME / "data"
LOGS_DIR = HOME / "logs"
CONFIG_PATH = HOME / "config.yaml"

DEFAULTS: dict[str, Any] = {
    "set": {
        "key": "19",  # which set's static data and sheets to load
        "channel": "latest",  # "latest" | "pbe" - which MetaTFT queue `sync` reads (ranked = latest; a new set is on pbe first)
        "locales": ["zh_cn", "en_us"],  # first one is the display language
    },
    "capture": {
        "window_titles": ["TFT"],
        "window_classes": ["UnrealWindow"],
        "interval_s": 1.0,  # seconds between looks while idle (a look that took longer rests this long)
        "interval_offer_s": 0.5,  # while an offer is on screen (to catch rerolls)
        "min_visible": 0.75,  # skip frames when less of the window than this is on top
        # A black grab is reported ("截到黑屏") only once frames stay black this long. Basis (one live session,
        # 2026-11-26, two games): five black grabs at round fades, the end of a game and the next game's load,
        # each gone by the next look about 1 s later; an exclusive-fullscreen game is black all along.
        "black_confirm_s": 5.0,
        # How the game is looked at (cloudpeak.capture): "screen" = the screen where the game window is (mss; a
        # window over the game is in the frame, our strip is painted black); "window" = the game window's own
        # content (Windows Graphics Capture: a window over it is not in the frame; nothing is sent to the game);
        # "auto" = the window capture once the in-game check found it to hold on this machine's game
        # (data/capture_check.json: this machine, this Windows build, a game window like the one checked), else the
        # screen; the live loop makes that check by itself during a game (cloudpeak.autocap: our strip as the cover,
        # no window of its own), `python -m cloudpeak selfcheck --capture` by hand. Whichever it is, a window capture
        # that fails or comes back black where the screen is not gives way to the screen grab (the timeline's
        # "capture" records say when and why).
        # Measured on test windows of ours (2026-11-27, Windows 11 build 26300): the same pixels as the screen grab
        # where nothing covers them, no yellow border; at one look a second, as the live loop looks, 13-16 / 17-22 /
        # 32-33 ms a frame at 1080p / 1440p / 4K against the screen grab's 25-30 / 33-50 / 67-91 (back to back 6 /
        # 13 / 28), the frame some 5-50 ms old when it is read (cloudpeak/wgc.py has the details).
        "method": "auto",
    },
    "ocr": {
        # region of the window that is read, as fractions: left, top, right, bottom
        "roi": [0.14, 0.22, 0.86, 0.78],
        "target_height": 1080,  # the frame is scaled as if the window were this tall
        # CPU threads for OCR and OpenCV, the whole process's compute (cloudpeak.ocr: no spin-waiting;
        # the library default oversubscribes next to a game)
        "threads": 4,
        # While an offer is open (reads every interval_offer_s), OCR on ONNX Runtime's spin-waiting
        # sessions: measured once on 29 real offer frames x 2 at that cadence, 284 ms per read with
        # them, 335 ms without, for about 3.6 more cores during those seconds; false = never spin
        "spin_during_offers": True,
        "det_limit": 1280,
        "min_conf": 0.5,
    },
    "detect": {
        "min_options": 2,  # matched augment names needed on one row
        "row_tolerance": 0.035,  # fraction of frame height
        "min_spacing": 0.08,  # fraction of frame width between neighbouring cards
        "confirm_frames": 2,  # frames a weak detection must persist
        "release_s": 2.5,  # seconds without the offer before it counts as closed
        # No offer read (OCR of the roi, ~160 ms of a 1080p idle tick) on a frame whose gold coin is
        # visible while no offer is open: the HUD is up. Basis: of 242 real frames (logs/frames,
        # 2026-11-21..26) 32 showed an offer and 181 the coin, never both. false = read every frame.
        "skip_when_hud": True,
    },
    "server": {"host": "127.0.0.1", "port": 8770, "open_browser": True},
    # The packaged app (cloudpeak.desktop: the installer's program; `live` from source does not read this):
    # port: its panel's port, kept apart from server.port (the source version's 8770) so that the app and a developer's
    #   panel on the same machine never ask for the same one; when it is taken the app uses the next free one of the
    #   nine after it (the tray's tooltip and logs/app.log name the one it got).
    # update_check: a minute after the start and then once a day, one GET of release_api (GitHub's answer for the
    #   project's newest release: its version, nothing of yours is sent) to say in the tray that a newer version than
    #   this one is out, with the installer's address; nothing is downloaded or installed. false = never ask.
    "app": {"port": 8780, "update_check": True,
            "release_api": "https://api.github.com/repos/Ray0766/cloudpeak-coach/releases/latest"},
    # Which end-of-game player is you. Normally read from the client log; set one of these
    # only if that fails (config.yaml is ignored by git, so the values stay on this machine).
    "player": {"puuid": None, "riot_id": None},  # riot_id as "Name#TAG"
    "advisor": {"show_live": True},  # allows manual opt-in; app and live always start in data mode
    # The strip (cloudpeak.stripwin): an always-on-top window over the game while a game is on (only with
    # advisor.show_live).
    # follow_game (default): the strip is placed and sized on the game window - the keep-out zone of its
    # client area (vision.STRIP_RECT: 1080p 56-546 x 0-219, the same share of the frame at any resolution),
    # which no screen reader reads; checked on real frames (2026-11): only arena background art under it,
    # clear of the emote button (its gold frame ends at x 111 of a 4K frame) and of the 6-1 combat board's
    # frame (from 1080p x ~557). The page scales its 560 x 250 design to that rect, so display scaling does not matter:
    # 490 x 219 physical px on a 1920x1080 game, 653 x 292 on 2560x1440, 980 x 438 on 3840x2160. There is
    # no lower limit: on a game under 1080 lines the strip only shrinks (its smallest text is 10.5 px on
    # 1920x1080, 8.7 on 1600x900, 7.4 on 1366x768: hard to read), which the full view, `strip open` and the
    # timeline's strip open record say (stripwin.small_text) - a bigger strip would cover the game's own UI there:
    # kept at its 1080p size it covers the offer and the picked-augment box on a 1600x900 game, the stage as well on
    # 1366x768 and 1280x720 (their reader regions, where the game draws them). With the screen grab it would also
    # hide them from the readers; the window capture (capture.method) reads under the strip, the player still
    # cannot see under it, so the strip keeps to the zone either way.
    # follow_game: false = the rect set by hand: x / y / w / h in logical px (Windows display scaling applied)
    # from the top-left of the game's monitor, the page unscaled. (64, 0, 560, 250) is the zone only on
    # 3840x2160 at 175 %; on a 1080p game it covers the picked-augment box, the offer and (from 125 %) the
    # stage. x / y never put it left of or above the zone's corner. With the screen grab the live loop blanks the
    # strip's own rect in every frame, so a bigger or moved strip is never read as the game (it hides what is under
    # it from the readers, which the timeline's outside_keep_out record says); a window capture has no strip in its
    # frames, so nothing is blanked or said then (what the strip hides, it hides from the player only).
    # controls (default): the strip's top right corner has 锁定 / 解锁 (the target, for this game), 换一套 (lock
    # the next of the target and its alternatives) and 收起 / 展开 (the window cut down to that button). A
    # click on the strip never takes the focus from the game and is never passed on to it: our own window
    # gets it and the panel does the control under it. controls: false = no controls, the strip only shows
    # (as until 2026-11-27; lock and alternatives are then on the full view only).
    # click_through: clicks go to the game under it (then there are no controls either); without it the
    # strip swallows a click and still never takes the focus from the game (MA_NOACTIVATE).
    # hotkeys (off by default): the same three by key while the strip shows - lock (锁定 / 解锁), next (换一套),
    # hide (收起 / 展开). They are Windows' own global hotkeys (RegisterHotKey on our window: no keyboard hook,
    # nothing is read from or sent to the game); a registered combination is taken by Windows, so the game
    # and other programs do not get it while the strip shows, and one another program already holds is left
    # out (the timeline's strip open record names it). Write a key as "ctrl+alt+l": ctrl / alt / shift
    # plus a letter, a digit, f1-f24, space, tab, insert, delete, home, end, pageup, pagedown or an arrow;
    # a letter or digit needs ctrl or alt; "" = no key for that action. Not taken (the record names the
    # action as failed): anything with win (Windows' own), alt+f4 / alt+tab / alt+space, ctrl+alt+tab /
    # delete, and ctrl + c v x z y a s - with or without shift - which every program uses. Any other key is
    # yours to choose: it is taken from the game too while the strip shows (a bare f1-f24 included). The
    # defaults are only the actions' initials (Lock, Next, Hide) on ctrl+alt: not checked against other
    # programs' hotkeys.
    "strip": {"enabled": True, "follow_game": True, "controls": True, "x": 64, "y": 0, "w": 560, "h": 250, "click_through": False,
              "hotkeys": {"enabled": False, "lock": "ctrl+alt+l", "next": "ctrl+alt+n", "hide": "ctrl+alt+h"}},
    # The suggested target comp while none is locked (cloudpeak.panel.hold_target). Another comp replaces
    # it only after being switch_margin score points above it (absolute points of comps.score_comp: the
    # unit coverage term alone gives 1.0 for owning the whole comp, the strength, items, emblem and
    # augment terms add to it, so a late score can pass 1.0; the margin is the same at every stage) in
    # each of switch_rounds consecutive judged rounds itself (every comp counts its own rounds; the best
    # one with enough takes over, whichever comp led the rounds), judged once per round at the first
    # build after the round's end-of-game write (a second write in the same round, when a player is
    # eliminated, and builds later in the round do not count); a comp whose signature champion (the one
    # in its name) is on the board at 2 stars or more counts switch_margin extra. Basis (measured once on 2026-11-26 over
    # 27 decision points of one real game and 393 rounds of 16 ledger-only games): the median gap
    # between the first two comps is 0.045, and one 1-cost core unit of an 8-unit comp is worth about
    # 0.06. switch_margin 0 with switch_rounds 1 = the first ranked comp at each round. Once any comp
    # shares a unit with me, a comp sharing none is never suggested and a held one gives way at once
    # (panel.in_play; not a tunable: a comp with none of my units is scored on its strength alone); a comp
    # my items are out of reach of (comps.item_reach) is not left out: its item term is 0. Locking a comp
    # in the panel overrides all of this (for the current game; pre-game pins for every game).
    "target": {"switch_margin": 0.05, "switch_rounds": 2},
    # Score weights the panel uses (applied by apply_weights when live / the demo starts). The values are
    # the modules' own defaults; the basis of each is written next to it in the module:
    # comps - what the player holds in the comp ranking (W_EMBLEM: an emblem in hand counts as one unit of
    #   an 8-unit comp; CRAFTABLE_WEIGHT: a craftable emblem counts half; W_AUG_*: a picked augment's
    #   hero / trait / listing in the comp; CARRY_DISCOUNT and CARRY_RAMP: a comp whose main carry is not
    #   held loses this share of its score, ramping in between these rounds; EMBLEM_WORSE / EMBLEM_WORSE_KEEP:
    #   an emblem whose Blitz row in the comp places worse than the comp's average and this many placements
    #   worse than an average item of the comp keeps this share of its points - a heuristic; W_ITEMS /
    #   W_ITEMS_EARLY, ITEM_RAMP, ITEM_COMMIT_MIN: the item match's weight, early until ITEM_RAMP[0] and falling to
    #   W_ITEMS by ITEM_RAMP[1] once this many completed items other than tank items are held; COMPONENT_FIT: a
    #   component's share of an item, COMPONENT_LONE: of that when its recipe partner is not in hand; ITEM_HOLDERS_MAX:
    #   item holders per comp; ITEM_ROLE_SECOND / ITEM_ROLE_PICK: an item's share on a holder other than the main carry
    #   (a tank item on a tank: ITEM_ROLE_SECOND); ITEMS_REACH_SHARED: from ITEM_RAMP[0] my items count only for comps
    #   sharing this many units with my board; ITEM_MOVE_MIN: an item on one of a comp's holders moves to
    #   another holder only for a fit this much higher (a remover or selling the unit) - heuristics);
    # augments - the offer scoring (COMP_TIER_WEIGHT: the target comp's MetaTFT guide letter, in full;
    #   FIT_CAP: all comp-fit terms together, at most this many score points; HERO_CARRY_IN_TARGET: a hero
    #   augment on the target's carry; STRENGTH_STEP: the standing's tempo / greed shift, half a letter);
    # econ - FAST9_DEFAULT_SHARE: the fights lost until level 9 when the lobby rank is unknown.
    "weights": {
        "comps": {"W_EMBLEM": 0.125, "CRAFTABLE_WEIGHT": 0.5, "W_AUG_HERO": 0.125, "W_AUG_TRAIT": 0.125, "W_AUG_LISTED": 0.0625,
                  "CARRY_DISCOUNT": 0.5, "CARRY_RAMP": ["3-1", "4-1"], "EMBLEM_WORSE": 0.25, "EMBLEM_WORSE_KEEP": 0.5,
                  "W_ITEMS": 0.3, "W_ITEMS_EARLY": 0.6, "ITEM_RAMP": ["4-1", "4-6"], "ITEM_COMMIT_MIN": 2, "COMPONENT_FIT": 0.5,
                  "COMPONENT_LONE": 0.5, "ITEM_HOLDERS_MAX": 4, "ITEM_ROLE_SECOND": 0.7, "ITEM_ROLE_PICK": 0.4,
                  "ITEMS_REACH_SHARED": 3, "ITEM_MOVE_MIN": 0.5},
        "augments": {"COMP_TIER_WEIGHT": 1.0, "FIT_CAP": 0.45, "HERO_CARRY_IN_TARGET": -0.30, "STRENGTH_STEP": 0.075},
        "econ": {"FAST9_DEFAULT_SHARE": 0.5},
    },
    # Public data: refresh_hours=0 disables automatic downloads; explicit refresh remains available.
    # MetaTFT checks one item table per champion. Keep the larger sync on a six-hour interval.
    "ext": {"refresh_hours": 6},
    # DataTFT's public live-set list. An unchanged list reuses recently checked guide statistics.
    "datatft": {"refresh_hours": 0.5},
    # TFT Academy tier lists: re-imported in the background (into data/ext/academy/<set>/, never into the
    # hand-kept data/sheets/<set>/ files) once the last check is older than this.
    "sheets": {"refresh_hours": 2},
    # Blitz comp guides (data/ext/blitz/): level-up stages, gold rolled per level, win conditions.
    # patch "auto" finds the patch carrying this set (live first, else the PBE patch after it).
    # region / rank are tried first and fall back to WORLD / ALL when Blitz has nothing for them
    # (on 2026-11-24 only WORLD / ALL had data, also for the live set); refresh_hours 0 = off
    "blitz": {"refresh_hours": 2, "patch": "auto", "region": "WORLD", "rank": "ALL", "mode": "NORMAL"},
    # op.gg's 合奏 groups and their numbers (data/ext/opgg/collab-<set>.json, cloudpeak.collab): refreshed in the background
    # once older than this, as Blitz. The bundled list stands in when no download has succeeded.
    "collab": {"refresh_hours": 2},
    # Screen readers beyond the HUD (cloudpeak.vision), run by the live loop when no offer is on screen.
    # Each keeps its last result; the costs are 1080p medians from the readers' measurements.
    "vision": {
        "enabled": True,
        "marks": True,  # next-opponent marks: every tick while the HUD is visible (~0.5 ms)
        "bench_every_s": 3.0,  # item bench (~20-50 ms on a 1080p frame, CPU)
        "augments_every_s": 30.0,  # picked-augment box, all icons (~44 ms); every augments_watch_every_s from 2-2 until a game's first read of it
        "augments_after_offer_s": 20.0,  # after an offer closes, look for the new icon (the pick) this long ...
        "augments_watch_every_s": 2.0,  # ... this often (~2 ms with the offered cards as candidates)
        # a pick that watch missed is recorded late when this many full reads in a row (augments_every_s
        # apart) show the same box holding a card offered earlier; 2 = the box stayed put for 30 s or more
        "augments_late_reads": 2,
        "armory_window_s": 30.0,  # read the armory options (OCR, ~300 ms) only this long after TFT.log shows the screen ...
        "armory_every_s": 2.0,  # ... this often, until four options were read
        "carousel_window_s": 45.0,  # the carousel counts as on screen this long after TFT.log shows it
        "carousel_every_s": 2.0,  # read the item icons on the carousel (~250 ms at 1080p) this often while it is on
    },
    # AI coach on the review page (cloudpeak.coach): your own key from the machine-level environment
    # variable Thesis_ANTHROPIC_API_KEY; about $0.02 per question at these settings
    "coach": {"enabled": True, "model": "claude-opus-5-5", "effort": "medium"},
    "timeline": {
        "enabled": True,
        "save_offer_frames": True,  # keep a screenshot when an offer appears (for calibration / review)
        "save_carousel_frames": True,  # keep the first two screenshots of each carousel whose item icons were read
        "snapshot_every_s": 0,  # periodic screenshots for post-game review; 0 = off
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Defaults merged with the YAML file (if present). Unknown keys are kept as-is."""
    path = path or CONFIG_PATH
    if not path.exists():
        return copy.deepcopy(DEFAULTS)
    import yaml

    with path.open("r", encoding="utf-8") as fh:
        user = yaml.safe_load(fh) or {}
    if not isinstance(user, dict):
        raise ValueError(f"{path} must contain a YAML mapping at the top level")
    return _deep_merge(DEFAULTS, user)


def apply_weights(cfg: dict[str, Any]) -> list[str]:
    """Set the score weights of ``cfg["weights"]`` on their modules (cloudpeak.comps / augments / econ).
    Only the names DEFAULTS lists are taken, as numbers (a ``*_RAMP``: two stages "a-b", the first
    earlier); returns what was skipped, as "<module>.<name>" (unknown, or not a number / not two
    rising stages)."""
    import importlib

    skipped: list[str] = []
    for mod_name, values in (cfg.get("weights") or {}).items():
        known = DEFAULTS["weights"].get(mod_name)
        if not isinstance(known, dict) or not isinstance(values, dict):
            skipped.append(str(mod_name))
            continue
        mod = importlib.import_module(f"cloudpeak.{mod_name}")
        for name, value in values.items():
            if name not in known:
                skipped.append(f"{mod_name}.{name}")
            elif name.endswith("_RAMP"):
                ords = [mod._stage_ord(v) if isinstance(v, str) else None for v in value] if isinstance(value, (list, tuple)) else []
                if len(ords) == 2 and None not in ords and ords[0] < ords[1]:  # type: ignore[operator]
                    setattr(mod, name, (value[0], value[1]))
                else:
                    skipped.append(f"{mod_name}.{name}")
            elif isinstance(value, bool) or not isinstance(value, (int, float)):
                skipped.append(f"{mod_name}.{name}")
            elif name == "STRENGTH_STEP":
                mod.set_strength_step(float(value))
            else:
                setattr(mod, name, float(value))
    return skipped


def set_dir(set_key: str) -> Path:
    return DATA_DIR / "sets" / str(set_key)


def sheets_dir(set_key: str) -> Path:
    """The hand-kept sheets (augments.yaml, comps.yaml): edited by hand, never written by an import."""
    return DATA_DIR / "sheets" / str(set_key)


def imported_sheets_dir(set_key: str) -> Path:
    """The imported expert lists (same two files; under data/ext, which git ignores): rewritten by
    `sheets import` and by live's periodic refresh, never edited by hand."""
    return DATA_DIR / "ext" / "academy" / str(set_key)


def setdata_path(set_key: str) -> Path:
    return set_dir(set_key) / "setdata.json"


def plan_path() -> Path:
    return DATA_DIR / "plan.json"
