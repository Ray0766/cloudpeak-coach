"""tools/publish_check.py: what a public push would carry that it should not.

The first test runs the checks that need no private data on this checkout's tracked files, so a machine path,
an image cut from the game, an imported list or an agent's file added later turns the suite red. The others
plant each kind in made-up files (built from pieces, so this file does not trip the check itself)."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("publish_check", REPO / "tools" / "publish_check.py")
PC = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = PC  # dataclasses look their module up while the file runs
spec.loader.exec_module(PC)

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def test_only_the_two_original_backgrounds_pass_by_name_and_content():
    paths = {f"cloudpeak/web/summit-{time}.webp" for time in ("dawn", "night")}
    assert set(PC.ALLOWED_BINARY) == paths
    for path in paths:
        data = (REPO / path).read_bytes()
        assert not PC.public_findings([(path, data)])
        for changed in [(path, data + b"!"), ("cloudpeak/web/other.webp", data)]:
            assert [issue.kind for issue in PC.public_findings([changed])] == ["binary"]


@needs_git
def test_the_tracked_files_carry_nothing_a_public_repository_should_not():
    if not (REPO / ".git").exists():
        pytest.skip("not a git checkout (a downloaded ZIP): nothing is tracked")
    files = PC.published_files(REPO, None)
    assert any(path == "tools/publish_check.py" for path, _ in files) and len(files) > 100
    found = PC.public_findings(files, os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME"))
    assert [str(f) for f in found] == []


@needs_git
def test_this_machines_data_is_ignored_whatever_its_name():
    """data/ is this machine's, all of it: a file that appears there later (the statistics database's journal while
    it is written, a new cache) never shows as a new file to commit, so the run above stays clean beside a live."""
    if not (REPO / ".git").exists():
        pytest.skip("not a git checkout (a downloaded ZIP): nothing is ignored")
    paths = ["data/stats.db-journal", "data/stats.db-wal", "data/anything-new.json", "data/sheets/19/augments.yaml",
             "data/ext/academy/19/comps.yaml", "config.yaml", "logs/games/x.json"]
    done = subprocess.run(["git", "-C", str(REPO), "check-ignore", "--no-index", *paths], capture_output=True, text=True)
    assert done.stdout.split() == paths
    # only the top folder: a data/ folder inside the package or the tests would be the project's
    done = subprocess.run(["git", "-C", str(REPO), "check-ignore", "--no-index", "tests/data/x.json"], capture_output=True)
    assert done.returncode == 1


def test_each_kind_is_found_with_its_file_and_line():
    drive, png64 = "F" + ":", "iVBOR" + "w0KGgo"
    files = [
        ("cloudpeak/a.py", f'x = 1\nP = r"{drive}\\project\\.venv\\Scripts\\python.exe"\nQ = "{drive}/x/logs/a.jpg"  # made-up root\n'.encode()),
        ("tools/b.py", ("# see " + "/Users/" + "someone/notes\n" + "HOME = '%USER" + "PROFILE%\\\\x'\nbox = 'TESTBOX-1'\n").encode()),
        ("docs/c.md", ("mail " + "someone" + "@" + "gmail.com" + ", not someone@example.invalid nor noreply@anthropic.com\n").encode()),
        ("cloudpeak/d.py", f'ICON = "{png64}AAAANSUhEUg"\nURL = "data:' 'image/png;base64,AAAA"\n'.encode()),
        ("data/sheets/19/comps.yaml", b"meta:\n  sources:\n  - https://tftacademy.com/api/tierlist/comps?set=19\n"),
        ("tests/fixtures/list.json", b'{"source": "https://data.metatft.com/lookups/x.json"}\n'),
        ("cloudpeak/assets/coin.png", b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"),
        (".claude/launch.json", b"{}\n"),
        ("CLAUDE.md", b"notes\n"),
        ("README.md", ("folder " + "C" + ":\\tft） and " + "C" + ":\\Program Files\\nodejs and " + "C" + ":\\Windows\n").encode()),
        # the drive as Git Bash, WSL and Cygwin write it, and a home folder without its drive; the last line holds
        # none: a made-up one, a system folder, a URL's path, a template's
        ("tools/e.sh", ("cd /" + "c/Users/someone/x\nW=/" + "mnt/f/proj/logs\nP=/" + "cygdrive/c/Users/a\n"
                        "R='\\" + "Users\\someone\\x'\nok /" + "f/x/logs /" + "c/Windows/System32 https://cdn.example.com/"
                        + "c/Users/a {base}/" + "c/Users/a\n").encode()),
        # a share on another machine (single and doubled backslashes), a device path and a made-up host (none),
        # a folder that only begins with an allowed name, a path climbing out of a system folder (an ellipsis is
        # none), an image as a bytes literal and as hex, a test's bare signature (none)
        ("cloudpeak/f.py", ('P = r"\\\\' + 'nas\\share\\x"\n' + 'Q = "\\\\\\\\' + 'nas\\\\share"\n'
                           + 'D = r"\\\\?\\' + 'C:\\x \\\\' + 'host\\share \\\\.\\pipe\\x"\n'
                           + 'R = "' + "F" + ':\\tft全自动\\x"\n'
                           + 'S = "' + "C" + ':\\..." + "' + "C" + ':\\Windows\\..\\Users\\x"\n'
                           + "IMG = b'" + "\\x89" + "PNG" + "\\x00" * 70 + "'\n"
                           + "HEX = '" + "89504e47" + "0d0a1a0a" + "00" * 70 + "'\n"
                           + "SIG = b'" + "\\x89" + "PNG" + "'\n").encode()),
        ("GEMINI.md", b"x\n"), ("tools/.mcp.json", b"{}\n"), ("docs/claude.md", b"x\n"), ("tools/.Claude/x.txt", b"x\n"),
    ]
    found = {(f.path, f.line, f.kind) for f in PC.public_findings(files, machine="TESTBOX-1")}
    assert found == {
        ("cloudpeak/a.py", 2, "machine-path"),  # the one-letter root on line 3 is a made-up one
        ("tools/b.py", 1, "machine-path"), ("tools/b.py", 2, "outside-path"), ("tools/b.py", 3, "machine-name"),
        ("docs/c.md", 1, "email"),
        ("cloudpeak/d.py", 1, "embedded-image"), ("cloudpeak/d.py", 2, "embedded-image"),
        ("data/sheets/19/comps.yaml", 0, "local-data"), ("data/sheets/19/comps.yaml", 3, "third-party-list"),
        ("tests/fixtures/list.json", 1, "third-party-list"),
        ("cloudpeak/assets/coin.png", 0, "binary"),
        (".claude/launch.json", 0, "agent-file"), ("CLAUDE.md", 0, "agent-file"),
        ("tools/e.sh", 1, "machine-path"), ("tools/e.sh", 2, "machine-path"), ("tools/e.sh", 3, "machine-path"),
        ("tools/e.sh", 4, "machine-path"),
        ("cloudpeak/f.py", 1, "machine-path"), ("cloudpeak/f.py", 2, "machine-path"), ("cloudpeak/f.py", 4, "machine-path"),
        ("cloudpeak/f.py", 5, "machine-path"), ("cloudpeak/f.py", 6, "embedded-image"), ("cloudpeak/f.py", 7, "embedded-image"),
        ("GEMINI.md", 0, "agent-file"), ("tools/.mcp.json", 0, "agent-file"), ("docs/claude.md", 0, "agent-file"),
        ("tools/.Claude/x.txt", 0, "agent-file"),
    }
    assert PC.public_findings([("cloudpeak/ok.py", b"print('hello')\n")]) == []


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false", *args],
                   cwd=cwd, check=True, capture_output=True)


@needs_git
def test_private_values_are_found_by_kind_and_line_and_never_printed(tmp_path, capsys, monkeypatch):
    """A made-up recorded game (ids, names, PUUIDs as the client writes them) and files that mention them."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))  # no repository above the test's folder counts
    gid, other_gid = "9123456789", "9123456780"
    puuid = "0f0f0f0f-1e1e-2d2d-3c3c-4b4b4b4b4b4b"
    name, tag, cjk, short = "Quillback" + "Seven", "QB7", "测试玩家甲", "Zed"
    grouped = f"{gid[0]}_{gid[1:4]}_{gid[4:7]}_{gid[7:]}"  # the id grouped by thousands
    home = tmp_path / "checkout"
    (home / "logs" / "games").mkdir(parents=True)
    (home / "data").mkdir()
    record = {"gameId": int(gid), "statsBlock": {"players": [
        {"PUUID": puuid, "riotIdGameName": name, "riotIdTagLine": tag, "summonerName": name},
        {"PUUID": "a" * 36, "riotIdGameName": cjk, "riotIdTagLine": "000", "summonerName": short}]}}
    (home / "logs" / "games" / f"{gid}.json").write_text(json.dumps(record), encoding="utf-8")
    (home / "logs" / "games" / f"{other_gid}.ledger.json").write_text("{}", encoding="utf-8")
    (home / "logs" / "games" / "index.jsonl").write_text(json.dumps({"game_id": int(gid), "riot_id": f"{name}#{tag}"}) + "\n", encoding="utf-8")
    (home / "data" / "local_identity.json").write_text(json.dumps({"puuid": puuid, "source": "log-credentials"}), encoding="utf-8")
    private = PC.load_private(home)
    assert private.game_ids == {gid, other_gid} and private.puuids == {puuid, "a" * 36}
    assert {name, f"{name}#{tag}", cjk, short} <= private.names and "log-credentials" not in private.names

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "notes.md").write_text(
        f"line one\ngame {gid} and {other_gid}0 (a longer number is not the id)\nby {name}#{tag}\n"
        f"{cjk}赢了\nNOTE_{short.upper()} {short}Like {short}_x\nkey {puuid}\n"
        f"grouped {grouped}\nupper {puuid.upper()}\nflat {puuid.replace('-', '')}\nlonger {gid}1 x{puuid}0\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "x")
    assert PC.main(["--repo", str(repo), "--private-from", str(home)]) == 1
    out = capsys.readouterr().out
    for line in ("notes.md:2: game-id:", "notes.md:3: player-name:", "notes.md:4: player-name:", "notes.md:6: puuid:",
                 "notes.md:7: game-id:", "notes.md:8: puuid:", "notes.md:9: puuid:"):  # other spellings of the same
        assert line in out
    # a three-letter name inside other words, a longer number, a PUUID inside a longer token: no hit
    assert "notes.md:5:" not in out and "notes.md:1:" not in out and "notes.md:10:" not in out
    for value in (gid, name, tag, cjk, short, puuid, grouped, puuid.upper(), puuid.replace("-", "")):
        assert value not in out
    # the commit is what is checked, not the disk; --worktree reads the disk
    (repo / "notes.md").write_text("clean now\n", encoding="utf-8")
    assert PC.main(["--repo", str(repo), "--private-from", str(home)]) == 1
    assert PC.main(["--repo", str(repo), "--worktree", "--private-from", str(home)]) == 0
    assert PC.main(["--repo", str(repo), "--no-private"]) == 0
    capsys.readouterr()
    assert PC.main(["--repo", str(tmp_path / "checkout")]) == 2  # not a git checkout

    # a value in a file's path (a fixture copied from logs/games keeps its name), the content clean: found,
    # and the path printed masked, also in the other findings of that file and in --list
    (repo / "fixtures").mkdir()
    (repo / "fixtures" / f"{gid}.json").write_bytes(b"{}\n")
    (repo / "fixtures" / f"by-{name}.txt").write_text(f"x\nmail {'some' + 'one'}@{'gmail' + '.com'}\n", encoding="utf-8")
    (repo / "fixtures" / f"{puuid}.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (repo / "notes.md").write_text("clean\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "y")
    assert PC.main(["--repo", str(repo), "--private-from", str(home), "--list"]) == 1
    out = capsys.readouterr().out
    for line in ("fixtures/<game-id>.json: game-id:", "fixtures/by-<player-name>.txt: player-name:",
                 "fixtures/by-<player-name>.txt:2: email:", "fixtures/<puuid>.png: puuid:", "fixtures/<puuid>.png: binary:",
                 "  fixtures/<game-id>.json  3 bytes"):
        assert line in out
    for value in (gid, name, puuid):
        assert value not in out


@needs_git
def test_the_commits_a_push_carries_are_checked_for_their_e_mails_and_messages(tmp_path, capsys, monkeypatch):
    """Every commit reachable from the ref goes out with a push to a new repository: its author's and committer's
    e-mails and its message. A new first commit made with a noreply address passes."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    personal, drive = "some" + "one" + "@" + "gmail" + ".com", "F" + ":"
    noreply = "12345+someone@users." + "noreply.github.com"
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("print('hello')\n", encoding="utf-8")

    def commit(email, message):
        subprocess.run(["git", "-c", "user.name=t", "-c", f"user.email={email}", "-c", "core.autocrlf=false",
                        "commit", "-qm", message], cwd=repo, check=True, capture_output=True)

    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    commit(personal, f"First\n\nmoved from {drive}\\project\\old")
    (repo / "a.py").write_text("print('hello again')\n", encoding="utf-8")
    _git(repo, "add", "-A")
    commit(noreply, "Second\n\nCo-Authored-By: Someone <noreply@example.com>")
    assert PC.main(["--repo", str(repo), "--no-private"]) == 1
    out = capsys.readouterr().out
    first = subprocess.run(["git", "rev-parse", "--short", "HEAD~1"], cwd=repo, capture_output=True, text=True).stdout.strip()
    assert "commits: 2 reachable from HEAD" in out
    assert f"commits: commit-email: 1 of 2 commits carry an author or committer e-mail that is not a noreply address (the newest: {first})" in out
    assert f"commit {first}:3: machine-path:" in out and personal not in out
    assert "findings: commit-email 1, machine-path 1" in out

    assert PC.main(["--repo", str(repo), "--no-private", "--no-commits"]) == 0  # the files alone are clean
    assert "commits: not checked (--no-commits)" in capsys.readouterr().out
    # a tree (what git merge-tree writes for a trial merge) has no commits; an annotated tag is its commit's
    tree = subprocess.run(["git", "rev-parse", "HEAD^{tree}"], cwd=repo, capture_output=True, text=True).stdout.strip()
    assert PC.main(["--repo", str(repo), "--no-private", "--ref", tree]) == 0
    assert f"commits: not checked ({tree} is a tree, not a commit)" in capsys.readouterr().out
    _git(repo, "tag", "-a", "v0", "-m", "v0")
    assert PC.main(["--repo", str(repo), "--no-private", "--ref", "v0"]) == 1
    assert "commits: 2 reachable from v0" in capsys.readouterr().out
    # the public repository's new first commit: the same files, one commit, a noreply address
    _git(repo, "checkout", "-q", "--orphan", "public")
    commit(noreply, "Initial public commit")
    assert PC.main(["--repo", str(repo), "--no-private"]) == 0
    assert "commits: 1 reachable from HEAD" in capsys.readouterr().out
    assert PC.email_ok("noreply@anthropic.com") and PC.email_ok(noreply) and PC.email_ok("t@example.invalid")
    assert not PC.email_ok(personal) and PC.email_ok("")


def test_the_findings_line_says_when_the_private_checks_did_not_run(tmp_path, capsys, monkeypatch):
    """A fresh clone or the public repository's new folder has no logs/games: the recorded games' ids, the players'
    names and PUUIDs are not looked for there. The last line, the one a reader acts on, says so (it said none alone)."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("print('hello')\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=1+t@users.noreply.github.com", "commit", "-qm", "First"],
                   cwd=repo, check=True, capture_output=True)
    assert PC.main(["--repo", str(repo)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "(--private-from <a checkout that has them>)" in "\n".join(out)
    assert out[-1] == "findings: none (without the private checks: no logs/games or data/local_identity.json there)"
    assert PC.main(["--repo", str(repo), "--no-private"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "findings: none (without the private checks: --no-private)"


@needs_git
def test_public_baseline_is_opt_in_and_accepts_a_worktree_or_a_public_parent(tmp_path, capsys):
    home, repo = tmp_path / "local", tmp_path / "release"
    games = home / "logs" / "games"
    games.mkdir(parents=True)
    player = "Amber" + "Heron"
    (games / "index.jsonl").write_text(json.dumps({"riot_id": player + "#ABC"}) + "\n", encoding="utf-8")
    repo.mkdir()
    path = repo / "notes.md"
    old = f"first\n{player}\nlast\n".encode()
    path.write_bytes(old)
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "Initial public files")
    parent = PC.git(repo, "rev-parse", "HEAD").decode().strip()
    args = ["--repo", str(repo), "--private-from", str(home), "--list"]
    checked = args + ["--public-baseline", parent]
    assert PC.main(args + ["--worktree"]) == 1
    assert "notes.md:2: player-name:" in capsys.readouterr().out
    # A new line shifts the number. The same UTF-8 text on a CRLF checkout still matches.
    path.write_bytes(b"preface\r\n" + old.replace(b"\n", b"\r\n"))
    assert PC.main(checked + ["--worktree"]) == 0
    out = capsys.readouterr().out
    assert "1 unchanged player-name lines" in out and "unchanged player-name: notes.md:3" in out
    assert "findings: none" in out and player not in out
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "Add a preface")
    assert PC.main(checked) == 0
    assert "commits: 2 reachable from HEAD" in capsys.readouterr().out
    assert PC.main(args) == 1
    assert "notes.md:3: player-name:" in capsys.readouterr().out
    # Both old and new commits' messages must still be scanned.
    _git(repo, "commit", "--allow-empty", "-qm", player)
    assert PC.main(checked) == 1
    out = capsys.readouterr().out
    assert "commit " in out and ":1: player-name:" in out and player not in out


@needs_git
def test_public_baseline_requires_the_full_id_of_an_existing_ancestor_commit(tmp_path, capsys):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "--allow-empty", "-qm", "first")
    prior = PC.git(tmp_path, "rev-parse", "HEAD").decode().strip()
    tree = PC.git(tmp_path, "rev-parse", "HEAD^{tree}").decode().strip()
    _git(tmp_path, "commit", "--allow-empty", "-qm", "later")
    later = PC.git(tmp_path, "rev-parse", "HEAD").decode().strip()
    for bad in ("HEAD", prior[:12], "f" * 40, tree, later):
        assert PC.main(["--repo", str(tmp_path), "--ref", prior, "--public-baseline", bad]) == 2
        assert "cannot run:" in capsys.readouterr().err


@pytest.mark.parametrize("path,current,lines", [
    ("other.py", b"a\nBirch\nb\nc\n", [2]),  # copied or renamed
    ("same.py", b"a\n Birch\nb\nc\n", [2]),  # whitespace is content
    ("same.py", b"a\nBirch Birch\nb\nc\n", [2]),  # an extra occurrence in a line
    ("same.py", b"a\nBirch\nb\nc\nBirch\n", [2, 5]),  # ambiguous duplicate: keep both findings
    ("same.py", b"a\nb\nc\nBirch\n", [4]),  # the old line was removed and added elsewhere
    ("same.py", b"a\nBirch\nb\nnew Birch\nc\n", [4]),  # another use is still reported
    ("same.py", b"a\nBirch\nb\n\xff\n", [2]),  # invalid UTF-8 cannot qualify
])
def test_no_exemption_for_a_new_changed_or_ambiguous_line(path, current, lines):
    private = PC.Private(set(), {"Birch"}, set(), "example")
    baseline = PC.PublicBaseline({"same.py": b"a\nBirch\nb\nc\n"})
    findings = PC.private_findings([(path, current)], private, baseline=baseline)
    assert [(f.kind, f.line) for f in findings] == [("player-name", n) for n in lines]


def test_baseline_never_filters_paths_game_ids_puuids_or_commit_text():
    player, gid, puuid = "Birch", "1234567890", "abcd1234" * 4
    line = f"{player} {gid} {puuid}\n".encode()
    private = PC.Private({gid}, {player}, {puuid}, "sample")
    files = [("Birch.txt", line)]
    baseline = PC.PublicBaseline(dict(files))
    issues = PC.private_findings(files, private, baseline=baseline)
    assert {(f.line, f.kind) for f in issues} == {(0, "player-name"), (1, "puuid"), (1, "game-id")}
    assert all(f.path == "<player-name>.txt" for f in issues + baseline.reviewed)
    # paths=False is the mode used for commit messages.
    issues = PC.private_findings(files, private, paths=False, baseline=baseline)
    assert {f.kind for f in issues} == {"player-name", "game-id", "puuid"}
