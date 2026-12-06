"""Check the next-opponent block against the recorded games: who each fight was against, and who won.

    .venv\\Scripts\\python.exe tools\\nextfoe_eval.py [--games-dir DIR] [--log-dir DIR] [--marks FILE] [--json]

Reads ``logs/games/<id>.snapshots.jsonl`` (every end-of-game write: eight boards and health) and the client's own logs
(``TFT.log`` and its ``TFT-backup-*.log``, which hold the fights' spell cues); nothing is written, nothing is sent.
Games are numbered in order, never named. ``--marks``: a JSON list of ``{game, label, slots}`` (the screen's marks read
off saved round frames, ``game`` the game id), to score the marks next to the rule. ``cloudpeak.nextfoe`` says what is
counted as the truth and how the prediction is made.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cloudpeak import nextfoe  # noqa: E402
from cloudpeak.clientlog import TFT_LOG_DIR, log_files, read_games  # noqa: E402
from cloudpeak.config import LOGS_DIR  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--games-dir", type=Path, default=LOGS_DIR / "games")
    ap.add_argument("--log-dir", type=Path, default=TFT_LOG_DIR)
    ap.add_argument("--marks", type=Path, default=None)
    ap.add_argument("--set", default="19")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    from cloudpeak.setdata import load_setdata

    setdata = load_setdata(args.set)
    spans: dict[int, tuple[Path, float | None, float | None]] = {}
    for f in log_files(args.log_dir):
        for g in read_games(f)[0]:
            if g.game_id:
                spans[g.game_id] = (f, g.started_at, g.ended_at)
    flogs: dict[Path, nextfoe.FightLog] = {}
    games, ids = [], []
    for p in sorted(args.games_dir.glob("*.snapshots.jsonl")):
        gid = int(p.name.split(".")[0])
        if gid not in spans:
            continue
        f, t0, t1 = spans[gid]
        if f not in flogs:
            flogs[f] = nextfoe.read_fights(f)
        snaps = nextfoe.load_snapshots(p)
        if snaps:
            games.append((snaps, flogs[f], (t0 or 0) - 5, (t1 + 5) if t1 else None))
            ids.append(gid)
    marks = None
    if args.marks is not None:
        rows = json.loads(args.marks.read_text(encoding="utf-8"))
        marks = {(ids.index(r["game"]), r["label"]): r["slots"] for r in rows if r.get("game") in ids and r.get("slots")}
    res = nextfoe.evaluate(games, setdata, marks)
    res["games"] = len(games)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    f, w = res["foe"], res["win"]
    c = f["counts"]
    print(f"games {res['games']}; player-vs-player fights {c['pvp']}; cues name one board {c['cue_one']}; "
          f"that and the health agree (truth) {c['truth']}")
    if f["truth_fights"]:
        print(f"next opponent, rule only (history before the fight, the write before it): {f['truth_fights']} fights")
        print(f"  actual opponent among the candidates {f['in_set']:.1%}; mean candidates {f['candidates']:.2f}; "
              f"top-1 {f['top1']:.1%}; mean chance given to the actual one {f['p_true']:.3f} (all alive others alike: {f['uniform_p']:.3f})")
        print(f"  a single candidate (certain) {f['certain']} times, right {f['certain_right']}")
    if f.get("marks"):
        m = f["marks"]
        print(f"  with the screen marks of saved frames: {m['fights']} fights, actual among them {m['in_set']:.1%}, "
              f"chance given {m['p_true']:.3f}, top-1 {m['top1']:.1%} (rule alone on the same fights {m['rule_p_true_same']:.3f}, top-1 {m['rule_top1_same']:.1%})")
    print(f"win model: {w['fights']} fights, {w['wins']} won (always 'lose' is right {w.get('always_lose', 0):.1%})")
    for tag, what in (("pre", "boards of the write before the fight (planning)"), ("at", "boards of the fight's own write")):
        if tag in w:
            t = w[tag]
            tiers = ", ".join(f"{k} {v['wins']}/{v['fights']}" for k, v in t["tiers"].items())
            print(f"  {what}: leave-one-game-out accuracy {t['accuracy']:.1%}, Brier {t['brier']:.3f} (base {t['brier_base']:.3f}); "
                  f"tiers won/fights: {tiers}; weights on all {t['weights_all']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
