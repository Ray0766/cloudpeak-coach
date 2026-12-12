"""数据包: the fetched public data of one set in one zip, for a player whose network does not reach the sources
(MetaTFT, Blitz and the rest answer slowly or not at all from some places), from a friend's app that did reach them.

``export_pack`` writes the zip from this app's data folder; ``import_pack`` checks one and puts it into this app's.
What is in it, and nothing else:

    sets/<set>/setdata.json                   the set's static data
    ext/academy/<set>/{augments,comps}.yaml    TFT Academy's lists, and ext/academy/state-<set>.json
    ext/metatft/<name>.json                    MetaTFT's documents for the channel's queue, and bundle-<set>.json
    ext/blitz/{bundle,raw}-<set>.json          Blitz's comps
    ext/datatft/rank-<set>.json                DataTFT public standings (live channel only)
    ext/opgg/collab-<set>.json                 op.gg's 合奏 groups and their numbers (cloudpeak.collab)
    ext/icons/index.json, ext/icons/<kind>/<id>.png
    ext_stats.json                             MetaTFT's rows of the statistics database (stats.db: ext_stats)
    cloudpeak-pack.json                        what the pack is: format, set, channel, when, each file's time

None of the player's own: their games and the salt their hashes use, the identity, the plan, the settings, the
boards they moved (layouts.json), the browser profiles, the logs. An import takes a pack only when every name in it
is one of the above, for the app's own set and channel, within the size limits; it writes each file whole (a temp
file, then a rename), gives it the time it had in the friend's folder (so a cache is as old as it really is, and the
app asks again for what is out of date), and replaces the set's MetaTFT rows in stats.db in one transaction, the
player's games left as they are. A pack is data: parsed, never run.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from . import __version__
from .config import DATA_DIR

FORMAT = 1
MANIFEST = "cloudpeak-pack.json"
ROWS = "ext_stats.json"
ROW_COLUMNS = ("source", "set_key", "kind", "key1", "key2", "games", "avg_place", "top4", "win", "fetched_at")
MAX_FILES = 5000
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 400 * 1024 * 1024
_NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]*"


class PackError(RuntimeError):
    """A pack that cannot be made or taken; the message is written for the player."""


def file_name(set_key: str, when: float | None = None) -> str:
    return f"云巅教练数据包-第{set_key}赛季-{time.strftime('%Y%m%d-%H%M', time.localtime(when or time.time()))}.zip"


def _queue(channel: str) -> str:
    from .extstats import queue_for

    return queue_for(channel)


def _source(channel: str) -> str:
    from .extstats import source_name

    return source_name(channel)


def allowed(name: str, set_key: str, channel: str) -> bool:
    """Whether ``name`` (a path in the pack, "/"-separated, relative to the data folder) is one a pack may hold."""
    k, q = re.escape(set_key), re.escape(_queue(channel))
    if name.startswith("ext/datatft/"):
        return channel == "latest" and set_key.isdecimal() and name == f"ext/datatft/rank-{set_key}.json"
    return any(re.fullmatch(p, name) for p in (
        rf"sets/{k}/setdata\.json",
        rf"ext/academy/{k}/(augments|comps)\.yaml",
        rf"ext/academy/state-{k}\.json",
        rf"ext/metatft/{_NAME}-{q}(-{_NAME})?\.json",
        rf"ext/metatft/bundle-{k}\.json",
        rf"ext/blitz/(bundle|raw)-{k}\.json",
        rf"ext/opgg/collab-{k}\.json",
        r"ext/icons/index\.json",
        rf"ext/icons/[a-z_]+/{_NAME}\.png",
    )) and ".." not in name


def pack_files(set_key: str, channel: str, data_dir: Path = DATA_DIR) -> list[str]:
    """The names of this data folder's files that go into a pack, sorted."""
    roots = [f"sets/{set_key}", f"ext/academy/{set_key}", "ext/academy", "ext/metatft", "ext/blitz", "ext/opgg", "ext/datatft", "ext/icons"]
    names: set[str] = set()
    for root in roots:
        base = data_dir / root
        if not base.is_dir():
            continue
        walk = base.rglob("*") if root == "ext/icons" else base.iterdir()
        for p in walk:
            if p.is_file():
                name = p.relative_to(data_dir).as_posix()
                if allowed(name, set_key, channel):
                    names.add(name)
    return sorted(names)


def export_pack(out: Path, set_key: str, channel: str, data_dir: Path = DATA_DIR, db_path: Path | None = None) -> dict[str, Any]:
    """Write the pack of ``set_key`` to ``out`` (through a temp file beside it). Returns what went in."""
    import sqlite3
    from .stats import open_readonly

    names = pack_files(set_key, channel, data_dir)
    if f"sets/{set_key}/setdata.json" not in names:
        raise PackError(f"这里还没有第 {set_key} 赛季的数据，没有可导出的")
    db = Path(db_path) if db_path is not None else data_dir / "stats.db"
    rows: list[list[Any]] = []
    if db.exists():
        con = open_readonly(db)
        try:
            rows = [list(r) for r in con.execute(f"select {', '.join(ROW_COLUMNS)} from ext_stats where source = ? and set_key = ?",
                                                 (_source(channel), set_key))]
        except sqlite3.OperationalError:  # no ext_stats table yet
            rows = []
        finally:
            con.close()
    now = time.time()
    manifest = {"format": FORMAT, "app": "cloudpeak-coach", "version": __version__, "set": set_key, "channel": channel,
                "made_at": round(now), "rows": len(rows), "files": {}}
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=out.name + ".", suffix=".tmp", dir=str(out.parent))
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for name in names:
                path = data_dir / name
                try:
                    data = path.read_bytes()
                    mtime = path.stat().st_mtime
                except FileNotFoundError:  # replaced in the meantime by a refresh: left out
                    continue
                z.writestr(name, data)
                manifest["files"][name] = round(mtime, 3)
            z.writestr(ROWS, json.dumps(rows, ensure_ascii=False))
            z.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=1))
        os.replace(tmp, out)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return {"path": str(out), "files": len(manifest["files"]), "rows": len(rows), "bytes": out.stat().st_size}


def read_manifest(z: zipfile.ZipFile) -> dict[str, Any]:
    try:
        manifest = json.loads(z.read(MANIFEST).decode("utf-8"))
    except KeyError:
        raise PackError("这不是云巅教练的数据包（里面没有 cloudpeak-pack.json）") from None
    except ValueError as exc:
        raise PackError(f"数据包的说明文件坏了：{exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("app") != "cloudpeak-coach":
        raise PackError("这不是云巅教练的数据包")
    if manifest.get("format") != FORMAT:
        raise PackError(f"数据包的格式是第 {manifest.get('format')} 版，这个程序只认第 {FORMAT} 版：两边装同一个版本的云巅教练再导一次")
    return manifest


def check_pack(path: Path, set_key: str, channel: str) -> tuple[dict[str, Any], list[zipfile.ZipInfo]]:
    """Open the pack and check everything an import relies on, writing nothing. Returns its manifest and members."""
    try:
        z = zipfile.ZipFile(path)
    except FileNotFoundError:
        raise PackError(f"找不到文件：{path}") from None
    except (zipfile.BadZipFile, OSError) as exc:
        raise PackError(f"打不开这个文件（不是 zip 或者没下完整）：{exc}") from exc
    with z:
        manifest = read_manifest(z)
        if str(manifest.get("set")) != set_key:
            raise PackError(f"数据包是第 {manifest.get('set')} 赛季的，这个程序现在是第 {set_key} 赛季：要对方装同一版本、同一赛季后再导出")
        if str(manifest.get("channel")) != channel:
            raise PackError(f"数据包是「{manifest.get('channel')}」通道的，这个程序是「{channel}」：两边要一样")
        members = [i for i in z.infolist() if not i.is_dir()]
        if len(members) > MAX_FILES:
            raise PackError(f"数据包里文件太多（{len(members)} 个）")
        total = 0
        for info in members:
            if info.filename in (MANIFEST, ROWS):
                continue
            if not allowed(info.filename, set_key, channel):
                raise PackError(f"数据包里有不该有的文件：{info.filename}（没有导入任何东西）")
            if info.file_size > MAX_FILE_BYTES:
                raise PackError(f"数据包里的文件太大：{info.filename}")
            total += info.file_size
        if total > MAX_TOTAL_BYTES:
            raise PackError("数据包太大")
        names = {i.filename for i in members}
        if f"sets/{set_key}/setdata.json" not in names:
            raise PackError(f"数据包里没有第 {set_key} 赛季的静态数据")
        try:
            setdata = json.loads(z.read(f"sets/{set_key}/setdata.json").decode("utf-8"))
        except ValueError as exc:
            raise PackError(f"数据包里的静态数据坏了：{exc}") from exc
        if not isinstance(setdata, dict) or str(setdata.get("set_key")) != set_key:
            raise PackError("数据包里的静态数据和它说的赛季对不上")
        _rows(z, set_key, channel)
    return manifest, members


def _rows(z: zipfile.ZipFile, set_key: str, channel: str) -> list[tuple[Any, ...]]:
    try:
        rows = json.loads(z.read(ROWS).decode("utf-8")) if ROWS in z.namelist() else []
    except ValueError as exc:
        raise PackError(f"数据包里的统计行坏了：{exc}") from exc
    source = _source(channel)
    out = []
    for row in rows if isinstance(rows, list) else [None]:
        if (not isinstance(row, list) or len(row) != len(ROW_COLUMNS) or row[0] != source or str(row[1]) != set_key
                or not all(isinstance(v, str) for v in row[2:5])
                or not all(v is None or isinstance(v, (int, float)) and not isinstance(v, bool) for v in row[5:])):
            raise PackError("数据包里的统计行格式不对（没有导入任何东西）")
        out.append(tuple(row))
    return out


def _write(target: Path, data: bytes, mtime: float | None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if mtime:
            os.utime(tmp, (mtime, mtime))
        for attempt in range(5):
            try:
                os.replace(tmp, target)
                return
            except PermissionError:  # Windows: a reader has the target open for a moment
                if attempt == 4:
                    raise
                time.sleep(0.2)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def import_pack(path: Path, set_key: str, channel: str, data_dir: Path = DATA_DIR, db_path: Path | None = None) -> dict[str, Any]:
    """Check the pack, then put its files into ``data_dir`` and its rows into stats.db. Returns what came in.
    Nothing is written when the check fails."""
    from .stats import StatsDB

    manifest, members = check_pack(Path(path), set_key, channel)
    times = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    with zipfile.ZipFile(path) as z:
        rows = _rows(z, set_key, channel)
        count = 0
        for info in members:
            if info.filename in (MANIFEST, ROWS):
                continue
            data = z.read(info)
            mtime = times.get(info.filename)
            _write(data_dir / info.filename, data, float(mtime) if isinstance(mtime, (int, float)) and mtime > 0 else None)
            count += 1
    db = StatsDB(Path(db_path) if db_path is not None else data_dir / "stats.db")
    try:
        with db.conn:
            db.conn.execute("delete from ext_stats where source = ? and set_key = ?", (_source(channel), set_key))
            db.conn.executemany(f"insert or replace into ext_stats ({', '.join(ROW_COLUMNS)}) values ({', '.join('?' * len(ROW_COLUMNS))})", rows)
    finally:
        db.close()
    return {"files": count, "rows": len(rows), "made_at": manifest.get("made_at"), "version": manifest.get("version")}


def downloads_dir() -> Path:
    """The player's Downloads folder (Windows' known folder, which they may have moved), else the Downloads folder in the profile folder."""
    if os.name == "nt":
        try:
            import ctypes
            import uuid

            guid = uuid.UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le  # FOLDERID_Downloads
            buf = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.c_char_p(guid), 0, None, ctypes.byref(buf)) == 0:
                try:
                    return Path(buf.value)
                finally:
                    ctypes.windll.ole32.CoTaskMemFree(buf)
        except (OSError, AttributeError, ValueError):
            pass
    return Path.home() / "Downloads"


def describe(made_at: Any) -> str:
    """When the pack was made, for the player."""
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(made_at)))
    except (TypeError, ValueError, OverflowError, OSError):
        return "未知时间"


__all__ = ["PackError", "export_pack", "import_pack", "check_pack", "pack_files", "allowed", "file_name", "downloads_dir", "describe"]
