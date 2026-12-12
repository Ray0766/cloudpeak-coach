"""Before a public push: list what git would publish and say what in it should not go out.

Run it from the checkout (standard library only, nothing is written, nothing is sent):

    .venv\\Scripts\\python.exe tools\\publish_check.py                 HEAD, plus the private checks when logs/ is here
    .venv\\Scripts\\python.exe tools\\publish_check.py --ref <branch>  another branch or commit, read with git
    .venv\\Scripts\\python.exe tools\\publish_check.py --worktree      the files on disk a commit of everything would carry
    .venv\\Scripts\\python.exe tools\\publish_check.py --private-from <checkout>   names and ids from another checkout
    .venv\\Scripts\\python.exe tools\\publish_check.py --public-baseline <40-hex-commit>   review existing name collisions
    .venv\\Scripts\\python.exe tools\\publish_check.py --no-private    only the checks that need no private data
    .venv\\Scripts\\python.exe tools\\publish_check.py --no-commits    only the files, not the commits that carry them

Exit status: 0 nothing found, 1 findings, 2 could not run. Each finding is "path:line: kind: what"; a private
value (a player's name, a game id, a PUUID) and an e-mail address are never printed, only where they are and of
what kind.

Only use --public-baseline after verifying that the given ancestor's files are already public. The check
cannot verify publication offline. It discounts only player-name hits on unchanged lines at the same path,
without an increase in copies of the line. Paths, game ids, PUUIDs, public checks and commit checks stay strict.

A push carries the commits as well as the files: with a ref (not --worktree, not --no-commits) every commit
reachable from it is checked too (``commit_findings``), because a new public repository receives them all:

* commit-email   an author or committer e-mail that is not a noreply one (GitHub gives each account one, in
                 users.noreply.github.com): one finding for all such commits, the newest named
* commit messages  each message's lines get the same line checks as a file's (path "commit <id>")

What is checked in every published file (``public_findings``):

* machine-path   an absolute path on a drive letter (with either slash, and as Git Bash, Cygwin and WSL write
                 it: /c/x, /cygdrive/c/x, /mnt/c/x), a Windows home folder without its drive letter (a
                 backslash, Users, a name), a network path to another machine, or a user's home folder on
                 macOS / Linux; allowed: the system folders (Windows, Program Files, ProgramData), made-up roots
                 (a one-letter folder, "tft", "example", an ellipsis) and made-up hosts (UNC_OK), unless the
                 path climbs out of them with ".."
* outside-path   a path through the user's home folder (the USERPROFILE / HOMEPATH / HOME variables, a tilde)
* machine-name   this machine's name (COMPUTERNAME / HOSTNAME), when it is set
* email          an e-mail address, except example / test / invalid domains and noreply addresses
* binary         a file with a NUL byte or an image / archive / database extension, except hash-checked original art
* embedded-image an image written into a text file (base64 PNG / JPEG / GIF / WebP, a data:image URL, a bytes
                 literal or a hex string that starts with an image's signature and goes on for 60 bytes or more)
* local-data     anything under data/ or logs/, or config.yaml: this machine's data, never the project's
* third-party-list  a data file (yaml, json, csv, ...) naming a data source's host: an imported list
* agent-file     an agent's own folders at any depth and files, in any letter case (AGENT_DIRS, AGENT_NAMES:
                 .claude/, CLAUDE.md, AGENTS.md, GEMINI.md, .mcp.json, ...)

and, when the recorded games are there (``private_findings``; logs/games and data/local_identity.json of the
checkout, or of --private-from): game-id, player-name (a Riot ID game name or a summoner name of anyone in the
recorded games, with or without the tag), puuid (an id also when its digits are grouped with _ , ' . or a
space, a PUUID in any letter case and with or without its hyphens), each in a file's lines and in its path (a
fixture copied from logs/games keeps the game's id in its name); such a path is printed with the value replaced
by <kind>.

The checks go by shape, so they are a net, not a proof: what is written in another shape gets through (an image
compressed before it is encoded or written as a list of pixels, a path built from pieces, an imported list kept
as code or prose or without its source's host, an address written with "at" and "dot"). Before a public push,
read the list of files too (--list).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable

# Original observatory landscapes made for this project. Pin the bytes too, so an unrelated picture
# (in particular a game capture) replacing either asset is still reported.
ALLOWED_BINARY = {
    "cloudpeak/web/summit-dawn.webp": "bfb04c52787f9d5e76e8f92a1f0eae76ed5df95478cbc6c7b87785c3e0bda1c3",
    "cloudpeak/web/summit-night.webp": "07e4e91b966daf3167225737108ac406426ce9f89fb5743112e6800330827f91",
}
BINARY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico", ".tif", ".tiff", ".dds", ".tex", ".psd",
              ".zip", ".7z", ".rar", ".gz", ".db", ".sqlite", ".sqlite3", ".onnx", ".pt", ".npy", ".npz", ".pkl",
              ".exe", ".dll", ".pyd", ".mp4", ".webm", ".wav", ".mp3", ".ogg"}
DATA_EXT = {".yaml", ".yml", ".json", ".jsonl", ".csv", ".tsv", ".xml"}
# Data sources whose lists the tool imports at setup into data/ext (never into the repository).
THIRD_PARTY_HOSTS = ("tftacademy.com", "metatft.com", "iesdev.com", "communitydragon.org", "ddragon.leagueoflegends.com",
                     "blitz.gg", "tactics.tools", "mobalytics.gg", "op.gg", "lolchess.gg")
ALLOWED_ROOTS = {"windows", "program", "programdata", "tft", "example"}  # first folder of an allowed drive path
LOCAL_DATA = ("data/", "logs/")
LOCAL_FILES = {"config.yaml"}
# agents' own folders at any depth and their instruction / settings files, in any letter case
AGENT_DIRS = {".claude", ".cursor", ".codex", ".gemini", ".windsurf", ".aider"}
AGENT_NAMES = {"claude.md", "claude.local.md", "agents.md", "gemini.md", ".mcp.json", ".cursorrules", ".windsurfrules",
               "copilot-instructions.md"}
UNC_OK = {"host", "server", "example", "localhost"}  # made-up hosts of a network path, as the docs write them

DRIVE_PATH = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]):(?:\\\\|\\|/)([^\\/\s\"'`<>|*?:;,()\[\]{}]+)")
# the drive as a one-letter root: Git Bash / MSYS (/c/x), Cygwin (/cygdrive/c/x), WSL (/mnt/c/x); not after a
# character that makes it part of a longer path or URL, nor after the end of an expression ({base}/x/y)
DRIVE_ROOT = re.compile(r"(?<![A-Za-z0-9._~:/\\})\]-])/(?:mnt/|cygdrive/)?([A-Za-z])/([^/\\\s\"'`<>|*?:;,()\[\]{}]+)")
ROOTED_HOME = re.compile(r"(?<![A-Za-z0-9._:\\/-])\\{1,2}(?:Users|Documents and Settings)\\{1,2}[^\\\s\"'`]+", re.I)
# a network path, its backslashes single or doubled (as in a string literal), where a path begins (the line's
# start, after a space, a quote or a bracket); not a device path (\\?\, \\.\)
UNC = re.compile(r"(?<![^\s\"'`(\[<=,])(?:\\\\){1,2}(?![.?]\\)([A-Za-z0-9][A-Za-z0-9._$-]*)\\{1,2}[A-Za-z0-9$._-]+")
PATH_TAIL = re.compile(r"[^\s\"'`<>|*?;,()\[\]{}]*")  # the rest of a path after its first folder
HOME_PATH = re.compile(r"(?<![A-Za-z0-9.])/(?:Users|home)/[A-Za-z0-9._-]+")
OUTSIDE = re.compile("|".join(("%" + "USERPROFILE%", "%" + "HOMEPATH%", r"\$" + r"HOME\b", r"\$env:" + "USERPROFILE",
                                r"(?<![A-Za-z0-9_.])~" + r"[\\/]")), re.I)  # split so this file does not match itself
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")
EMAIL_OK = re.compile(r"(^|\.)(example\.(com|org|net)|invalid|test|example|localhost)$", re.I)
# split so this file does not match itself: base64 of PNG / JPEG / GIF / WebP, a data: URL, and an image written
# as a bytes literal or a hex string (its signature and then 60 bytes or more; a test's bare signature is no image)
_BYTE = r"(?:\\x[0-9a-fA-F]{2}|\\[\\'\"abfnrtv0]|[^'\"\\\r\n])"
EMBEDDED = re.compile("|".join(("iVBOR" + "w0KGgo", "/9j/" + "4[AQ]", "R0lGO" + "D[78]h", "UklGR" + "[A-Za-z0-9+/]{6}XRUJQ",
                                "data:" + r"image/(?:png|jpe?g|gif|webp|bmp)",
                                r"(?:\\x89" + "PNG" + r"|\\xff\\xd8" + r"\\xff|GIF8" + r"[79]a\\x)" + _BYTE + "{60,}",
                                "(?i:89504e47" + "0d0a1a0a|ffd8ff" + "[0-9a-f]{2}|47494638" + "3[79]61)[0-9a-fA-F]{120,}")))


@dataclass(frozen=True)
class Finding:
    path: str
    line: int  # 0: the file as a whole
    kind: str
    what: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.kind}: {self.what}" if self.line else f"{self.path}: {self.kind}: {self.what}"


# ------------------------------------------------------------------------------------------------ git


def git(repo: Path, *args: str, data: bytes | None = None) -> bytes:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")  # read only: not even the index's stat cache is refreshed
    done = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True, env=env)
    if done.returncode:
        raise RuntimeError(f"git {' '.join(args[:2])}: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def published_files(repo: Path, ref: str | None) -> list[tuple[str, bytes]]:
    """(path, content) of every file git would publish: the tree of ``ref``, or with ``ref`` None the files as
    they are on disk that a commit of everything would carry: the tracked ones and the new ones .gitignore does
    not exclude (a tracked file deleted on disk is left out)."""
    if ref is None:
        out = []
        listed = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard").decode("utf-8").split("\0")
        for path in dict.fromkeys(listed):
            if path and (repo / path).is_file():
                out.append((path, (repo / path).read_bytes()))
        return out
    entries = []
    for row in git(repo, "ls-tree", "-r", "-z", "--full-tree", ref).decode("utf-8").split("\0"):
        if not row:
            continue
        meta, path = row.split("\t", 1)
        _, kind, sha = meta.split()
        if kind == "blob":
            entries.append((path, sha))
    raw = git(repo, "cat-file", "--batch", data="".join(sha + "\n" for _, sha in entries).encode())
    out, pos = [], 0
    for path, _ in entries:
        end = raw.index(b"\n", pos)
        size = int(raw[pos:end].split()[2])
        out.append((path, raw[end + 1:end + 1 + size]))
        pos = end + 1 + size + 1
    return out


def commits(repo: Path, ref: str) -> list[tuple[str, str, str, bytes]]:
    """(short id, author e-mail, committer e-mail, message) of every commit reachable from ``ref``, newest first:
    what a push of it to a new repository carries besides the files."""
    out = []
    for chunk in git(repo, "log", "--format=%x01%h%x00%ae%x00%ce%x00%B", ref).split(b"\x01")[1:]:
        short, author, committer, message = chunk.split(b"\x00", 3)
        out.append((short.decode(), author.decode("utf-8", "replace"), committer.decode("utf-8", "replace"),
                    message.strip(b"\n") + b"\n"))
    return out


# ------------------------------------------------------------------------------------------------ checks


def _lines(data: bytes) -> list[str]:
    return data.decode("utf-8", errors="replace").splitlines()


def _allowed_root(folder: str, rest: str = "") -> bool:
    """The first folder of a drive path is a system one or a made-up one (see ALLOWED_ROOTS), or an ellipsis, and
    the rest of the path (``rest``) does not climb out of it with ``..``."""
    # the folder's name up to the first character no folder name has here (README's "C:\tft）"); letters of any
    # script belong to it, so a folder that only begins with an allowed name is not that name
    head = re.match(r"[\w.-]+", folder)
    first = head.group(0).lower() if head else folder
    if re.search(r"(?:^|[\\/])\.\.(?:[\\/]|$)", rest):
        return False
    return len(first) <= 1 or first in ALLOWED_ROOTS or set(first) == {"."}


def email_ok(address: str) -> bool:
    """An address that may be published: a noreply one (GitHub's users.noreply.github.com among them), one on an
    example / test domain, or no address at all."""
    local, at, domain = address.strip().lower().rpartition("@")
    if not at or not local or not domain:
        return True
    return local in ("noreply", "no-reply") or "noreply" in domain.split(".") or bool(EMAIL_OK.search(domain))


def is_binary(path: str, data: bytes) -> bool:
    return b"\0" in data[:8192] or Path(path).suffix.lower() in BINARY_EXT


def public_findings(files: Iterable[tuple[str, bytes]], machine: str | None = None) -> list[Finding]:
    """What needs no private data: see the module docstring. ``machine``: this machine's name (None: not checked)."""
    found: list[Finding] = []
    name_re = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(machine)}(?![A-Za-z0-9_-])", re.I) if machine and len(machine) >= 4 else None
    for path, data in files:
        name = path.rsplit("/", 1)[-1]
        if path.startswith(LOCAL_DATA) or path in LOCAL_FILES:
            found.append(Finding(path, 0, "local-data", "this machine's data (data/, logs/, config.yaml are not the project's)"))
        if name.lower() in AGENT_NAMES or any(part.lower() in AGENT_DIRS for part in path.split("/")[:-1]):
            found.append(Finding(path, 0, "agent-file", "an agent's or Claude Code's own file"))
        if is_binary(path, data):
            if path not in ALLOWED_BINARY or hashlib.sha256(data).hexdigest() != ALLOWED_BINARY[path]:
                found.append(Finding(path, 0, "binary", f"{len(data)} bytes, no matching entry in ALLOWED_BINARY (an image cut from the game must not go out)"))
            continue
        lines = _lines(data)
        data_file = Path(path).suffix.lower() in DATA_EXT
        for no, text in enumerate(lines, 1):
            for m in DRIVE_PATH.finditer(text):
                if not _allowed_root(m.group(2), PATH_TAIL.match(text, m.end()).group(0)):
                    found.append(Finding(path, no, "machine-path", f"an absolute path on drive {m.group(1).upper()}:"))
            for m in DRIVE_ROOT.finditer(text):
                if not _allowed_root(m.group(2), PATH_TAIL.match(text, m.end()).group(0)):
                    found.append(Finding(path, no, "machine-path", f"an absolute path on drive {m.group(1).upper()}: "
                                                                   "as Git Bash, Cygwin or WSL write it"))
            if ROOTED_HOME.search(text):
                found.append(Finding(path, no, "machine-path", "a path in a user's home folder (no drive letter)"))
            for m in UNC.finditer(text):
                host = m.group(1).lower()
                if len(host) > 1 and host not in UNC_OK:
                    found.append(Finding(path, no, "machine-path", "a network path (another machine's share)"))
            if HOME_PATH.search(text):
                found.append(Finding(path, no, "machine-path", "a path in a user's home folder"))
            if OUTSIDE.search(text):
                found.append(Finding(path, no, "outside-path", "a path through the user's home"))
            if name_re is not None and name_re.search(text):
                found.append(Finding(path, no, "machine-name", "this machine's name"))
            for m in EMAIL.finditer(text):
                if not email_ok(m.group(0)):
                    found.append(Finding(path, no, "email", "an e-mail address"))
            if EMBEDDED.search(text):
                found.append(Finding(path, no, "embedded-image", "an image written into the text (base64, a data: URL, bytes or hex)"))
            if data_file:
                host = next((h for h in THIRD_PARTY_HOSTS if h in text.lower()), None)
                if host:
                    found.append(Finding(path, no, "third-party-list", f"a data file naming {host}: a list imported from it"))
    return found


# ------------------------------------------------------------------------------------------------ private data


@dataclass
class Private:
    game_ids: set[str]
    names: set[str]
    puuids: set[str]
    source: str

    def summary(self) -> str:
        return f"{len(self.game_ids)} game ids, {len(self.names)} player names, {len(self.puuids)} PUUIDs (from {self.source})"


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _jsonl(path: Path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def _name(value) -> str | None:
    text = value.strip() if isinstance(value, str) else ""
    return text if len(text) >= 3 else None


def load_private(root: Path) -> Private | None:
    """The recorded games' ids, every player's names and PUUIDs, and the local identity, read from ``root``'s
    gitignored logs/games and data/local_identity.json (only read). None when neither is there."""
    games, ident_path = root / "logs" / "games", root / "data" / "local_identity.json"
    if not games.is_dir() and not ident_path.is_file():
        return None
    ids, names, puuids = set(), set(), set()

    def add_name(value, tag=None):
        n = _name(value)
        if n:
            names.add(n)
            if isinstance(tag, str) and tag.strip():
                names.add(f"{n}#{tag.strip()}")

    if games.is_dir():
        for f in games.iterdir():
            head = f.name.split(".", 1)[0]
            if head.isdigit() and len(head) >= 6:
                ids.add(head)
            if f.name.endswith(".snapshots.jsonl") or f.name == "index.jsonl":
                for row in _jsonl(f):
                    if not isinstance(row, dict):
                        continue
                    if str(row.get("game_id", "")).isdigit():
                        ids.add(str(row["game_id"]))
                    players = row.get("players")
                    for p in players if isinstance(players, list) else []:
                        if isinstance(p, dict):
                            add_name(p.get("name"))
                    rid = row.get("riot_id")
                    if isinstance(rid, str) and rid.strip():
                        add_name(rid.split("#", 1)[0], rid.split("#", 1)[1] if "#" in rid else None)
            elif f.suffix == ".json":
                doc = _json(f)
                if not isinstance(doc, dict):
                    continue
                for key in ("gameId", "game_id"):
                    if str(doc.get(key, "")).isdigit():
                        ids.add(str(doc[key]))
                block = doc.get("statsBlock") if isinstance(doc.get("statsBlock"), dict) else {}
                for p in block.get("players") or []:
                    if not isinstance(p, dict):
                        continue
                    add_name(p.get("riotIdGameName"), p.get("riotIdTagLine"))
                    add_name(p.get("summonerName"))
                    if isinstance(p.get("PUUID"), str) and len(p["PUUID"]) >= 20:
                        puuids.add(p["PUUID"])
    ident = _json(ident_path) if ident_path.is_file() else None
    if isinstance(ident, dict):
        for key, value in ident.items():
            if key.lower() == "puuid" and isinstance(value, str) and len(value) >= 20:
                puuids.add(value)
            elif "name" in key.lower() or key.lower() in ("riot_id", "riotid"):
                add_name(value.split("#", 1)[0] if isinstance(value, str) else None,
                         value.split("#", 1)[1] if isinstance(value, str) and "#" in value else None)
    names -= {"", None}
    return Private(ids, names, puuids, str(root))


def _spelled_regex(values: Iterable[str], between: str, edge: str, flags: int = 0) -> re.Pattern[str] | None:
    """One pattern for every value, each character of it followed by an optional ``between`` (a value written
    with separators: 4_537_..., a PUUID without its hyphens), not inside a longer run of ``edge`` characters."""
    parts = sorted({between.join(re.escape(c) for c in v) for v in values if v}, key=len, reverse=True)
    if not parts:
        return None
    return re.compile(rf"(?<!{edge})(?:{'|'.join(parts)})(?!{edge})", flags)


def _patterns(private: Private) -> tuple[re.Pattern[str] | None, ...]:
    """The game ids (digits, maybe grouped with _ , ' . or a space), the PUUIDs (any letter case, with or without
    their hyphens and underscores) and the names, as patterns."""
    puuids = {re.sub(r"[-_]", "", p) for p in private.puuids}
    return (_spelled_regex(private.game_ids, r"[_,'. ]?", r"\d"),
            _spelled_regex(puuids, r"[-_]?", r"[0-9A-Za-z]", re.I),
            _names_regex(private.names))


def _names_regex(names: set[str]) -> re.Pattern[str] | None:
    """One pattern for every name, longest first; a name of letters, digits and spaces only counts as a whole
    word (a three-letter name inside an identifier is no hit), any other (CJK, symbols) wherever it appears."""
    if not names:
        return None
    parts = []
    for n in sorted(names, key=len, reverse=True):
        esc = re.escape(n)
        parts.append(rf"(?<![A-Za-z0-9_]){esc}(?![A-Za-z0-9_])" if re.fullmatch(r"[A-Za-z0-9_ #]+", n) else esc)
    return re.compile("|".join(parts))


PRIVATE_WHAT = {"game-id": "the id of a recorded game",  # in the order of _patterns
                "puuid": "a player's PUUID from the recorded games or the identity file",
                "player-name": "the name of a player in the recorded games"}


def _hits(text: str, patterns: tuple[re.Pattern[str] | None, ...]) -> list[tuple[int, int, str]]:
    """(start, end, kind) of every private value in ``text`` (``patterns`` from ``_patterns``)."""
    hits = []
    for kind, pattern in zip(PRIVATE_WHAT, patterns):
        if pattern is not None:
            hits += [(m.start(), m.end(), kind) for m in pattern.finditer(text)]
    return hits


def _masked(text: str, hits: list[tuple[int, int, str]]) -> str:
    """``text`` with every hit replaced by its kind in angle brackets: a path can be printed, its values not."""
    out, pos = [], 0
    for start, end, kind in sorted(hits):
        if start < pos:  # overlaps the one before: already covered
            continue
        out += [text[pos:start], f"<{kind}>"]
        pos = end
    return "".join(out) + text[pos:]


def path_masks(paths: Iterable[str], private: Private) -> dict[str, str]:
    """The paths that hold a private value (a fixture named after a recorded game, say), each with its printable
    form; a path not in the result holds none."""
    patterns = _patterns(private)
    return {p: _masked(p, hits) for p in paths if (hits := _hits(p, patterns))}


@dataclass
class PublicBaseline:
    files: dict[str, bytes]
    reviewed: list[Finding] = field(default_factory=list)

    def retained_lines(self, path: str, data: bytes) -> set[int]:
        """Current line numbers aligned with identical old lines. Compare literal UTF-8, allowing Windows Git EOLs."""
        previous = self.files.get(path)
        if previous is None or is_binary(path, previous):
            return set()

        def lines(blob: bytes) -> list[str]:
            return [s.replace("\r\n", "\n") for s in blob.decode("utf-8").splitlines(keepends=True)]

        try:
            old, new = lines(previous), lines(data)
        except UnicodeDecodeError:
            return set()  # replacement characters could hide a changed byte
        if old == new:
            return set(range(1, len(new) + 1))
        # If another copy was inserted, a diff cannot reliably tell which one is new. Flag all copies.
        increased = Counter(new) - Counter(old)
        return {j + 1 for block in SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks()
                for j in range(block.b, block.b + block.size) if new[j] not in increased}


def private_findings(files: Iterable[tuple[str, bytes]], private: Private, paths: bool = True,
                     baseline: PublicBaseline | None = None) -> list[Finding]:
    """The private values in each file's lines and, with ``paths``, in the file's path (line 0); a path that
    holds one is reported masked, here and in every other finding of that file."""
    found: list[Finding] = []
    patterns = _patterns(private)
    for path, data in files:
        shown = path
        if paths:
            hits = _hits(path, patterns)
            shown = _masked(path, hits) if hits else path
            for kind in sorted({kind for _, _, kind in hits}):
                found.append(Finding(shown, 0, kind, PRIVATE_WHAT[kind] + ", in the file's path"))
        if is_binary(path, data):
            continue
        retained = None
        for no, text in enumerate(_lines(data), 1):
            kinds = {kind for _, _, kind in _hits(text, patterns)}
            for kind in PRIVATE_WHAT:
                if kind in kinds:
                    issue = Finding(shown, no, kind, PRIVATE_WHAT[kind])
                    if kind == "player-name" and paths and baseline is not None:
                        if retained is None:
                            retained = baseline.retained_lines(path, data)
                        if no in retained:
                            baseline.reviewed.append(issue)
                            continue
                    found.append(issue)
    return found


def commit_findings(rows: list[tuple[str, str, str, bytes]], machine: str | None = None,
                    private: Private | None = None) -> list[Finding]:
    """What the commits themselves would publish (rows from ``commits``): e-mails that are not noreply ones, in
    one finding, and in each message what the line checks find in a file (path "commit <id>")."""
    found: list[Finding] = []
    bad = [short for short, author, committer, _ in rows if not (email_ok(author) and email_ok(committer))]
    if bad:
        found.append(Finding("commits", 0, "commit-email",
                             f"{len(bad)} of {len(rows)} commits carry an author or committer e-mail that is not a noreply "
                             f"address (the newest: {bad[0]}); a public repository shows it on every one"))
    messages = [(f"commit {short}", message) for short, _, _, message in rows]
    found += public_findings(messages, machine)
    if private is not None:
        found += private_findings(messages, private, paths=False)
    return found


# ------------------------------------------------------------------------------------------------ command


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="List what git would publish and what in it should not go out (see the module docstring).")
    ap.add_argument("--repo", default=".", help="the checkout (default: the current folder)")
    where = ap.add_mutually_exclusive_group()
    where.add_argument("--ref", default="HEAD", help="the commit or branch to check (default HEAD)")
    where.add_argument("--worktree", action="store_true", help="the files on disk a commit of everything would carry, instead of a commit")
    ap.add_argument("--private-from", metavar="CHECKOUT", action="append",
                    help="read logs/games and data/local_identity.json from here (default: --repo; may be given more than once)")
    ap.add_argument("--public-baseline", metavar="COMMIT",
                    help="full 40-digit SHA of an already public ancestor. Allow unchanged player-name lines only")
    ap.add_argument("--no-private", action="store_true", help="skip the checks that need the recorded games")
    ap.add_argument("--no-commits", action="store_true",
                    help="only the files, not the commits reachable from --ref (their e-mails and messages): for a "
                         "branch whose history will not be pushed")
    ap.add_argument("--list", action="store_true", help="also print every published path")
    args = ap.parse_args(argv)
    try:
        repo = Path(git(Path(args.repo), "rev-parse", "--show-toplevel").decode("utf-8").strip())
        ref = None if args.worktree else args.ref
        baseline = None
        if args.public_baseline is not None:
            sha = args.public_baseline.lower()
            if not re.fullmatch("[0-9a-f]{40}", sha) or git(repo, "cat-file", "-t", sha).strip() != b"commit":
                raise RuntimeError("--public-baseline requires a full 40-digit commit id")
            try:
                git(repo, "merge-base", "--is-ancestor", sha, ref or "HEAD")
            except RuntimeError as exc:
                raise RuntimeError("--public-baseline must be an ancestor of the checked commit (HEAD for --worktree)") from exc
            baseline = PublicBaseline(dict(published_files(repo, sha)))
        files = published_files(repo, ref)
        # a tree (a trial merge from git merge-tree) has files but no commits; a tag is peeled to its commit
        is_commit = ref is not None and git(repo, "cat-file", "-t", ref + "^{}").strip() == b"commit"
        rows = commits(repo, ref) if is_commit and not args.no_commits else None
    except (OSError, RuntimeError) as exc:
        print(f"cannot run: {exc}", file=sys.stderr)
        return 2
    what = "the files on disk (tracked, and new ones not ignored)" if ref is None else f"{ref} ({git(repo, 'rev-parse', '--short', ref).decode().strip()})"
    print(f"{repo}: {len(files)} files would be published from {what}")
    private = None
    not_run = None  # why the private checks did not run: said again with the findings (a new folder, a fresh clone)
    if args.no_private:
        not_run = "--no-private"
        print("private checks: skipped (--no-private)")
    else:
        loaded = [p for p in (load_private(Path(r)) for r in (args.private_from or [repo])) if p is not None]
        if not loaded:
            not_run = "no logs/games or data/local_identity.json there"
            print("private checks: no logs/games or data/local_identity.json there, skipped: the recorded games' ids, "
                  "the players' names and PUUIDs are not looked for (--private-from <a checkout that has them>)")
        else:
            private = Private(set().union(*(p.game_ids for p in loaded)), set().union(*(p.names for p in loaded)),
                              set().union(*(p.puuids for p in loaded)), ", ".join(p.source for p in loaded))
            print("private checks: " + private.summary())
    if rows is not None:
        print(f"commits: {len(rows)} reachable from {ref}, each one's e-mails and message checked")
    else:
        why = ("--worktree: nothing is committed yet" if ref is None else "--no-commits" if args.no_commits
               else f"{ref} is a tree, not a commit")
        print(f"commits: not checked ({why})")
    masks = path_masks((path for path, _ in files), private) if private is not None else {}  # printed masked
    if args.list:
        for path, data in files:
            print(f"  {masks.get(path, path)}  {len(data)} bytes")
    machine = os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME")
    found = [Finding(masks.get(f.path, f.path), f.line, f.kind, f.what) for f in public_findings(files, machine)]
    if private is not None:
        found += private_findings(files, private, baseline=baseline)
        if baseline is not None:
            print(f"public baseline {args.public_baseline}: {len(baseline.reviewed)} unchanged player-name lines")
            if args.list:
                for f in baseline.reviewed:
                    print(f"  unchanged player-name: {f.path}:{f.line}")
    if rows is not None:
        found += commit_findings(rows, machine, private)
    for f in sorted(found, key=lambda f: (f.path, f.line, f.kind)):
        print(f)
    kinds: dict[str, int] = {}
    for f in found:
        kinds[f.kind] = kinds.get(f.kind, 0) + 1
    print("findings: " + (", ".join(f"{k} {n}" for k, n in sorted(kinds.items())) if found else "none")
          + (f" (without the private checks: {not_run})" if not_run else ""))
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
