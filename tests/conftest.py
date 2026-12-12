import atexit
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path

import pytest

# The suite's home folder (cloudpeak.config.HOME) is a temp folder, named before the package is imported:
# every path the package derives from it (data/, logs/, config.yaml) is then outside the checkout, so a test
# can neither read the owner's data nor write next to a live instance running from the same checkout. A test
# that wants the checkout's own recordings reads them by path (REPO / "logs" / ...), never through the package.
REPO = Path(__file__).resolve().parent.parent
assert "cloudpeak.config" not in sys.modules, "cloudpeak was imported before tests/conftest.py could name the suite's home"
SUITE_HOME = Path(tempfile.mkdtemp(prefix="cloudpeak-tests-"))
os.environ["CLOUDPEAK_HOME"] = str(SUITE_HOME)
atexit.register(shutil.rmtree, SUITE_HOME, ignore_errors=True)  # also when the run is interrupted

# The proof that it holds: an audit hook in this process refuses every open-for-writing, mkdir, rename, remove
# and SQLite connection under the checkout's data/ and logs/ (and its config.yaml) and names the test. It sees
# only this process, so a live instance writing in the same checkout while the suite runs changes nothing.
# Blind spots: a child process, and C code that opens a file itself (cv2.imwrite; numpy's tofile goes through
# Python's open and is seen).
_KEPT = tuple(os.path.normcase(str(REPO / name)) for name in ("data", "logs", "config.yaml"))
_WRITES: list[str] = []  # every refused write ("<event> <path>")
_WRITERS: list[str] = []  # tests other than the guard's own that tried ("<test id>: <writes>"); each of them fails
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_PATH_EVENTS = {"os.mkdir": (0,), "os.remove": (0,), "os.rmdir": (0,), "os.truncate": (0,), "os.rename": (0, 1), "shutil.rmtree": (0,),
                "shutil.copyfile": (1,), "shutil.copytree": (1,), "shutil.move": (0, 1)}
_guarding = True


def _kept(path) -> str | None:
    """``path`` as text when it is the checkout's data/, logs/ or config.yaml or lies inside them."""
    try:
        text = os.path.normcase(os.path.abspath(os.fsdecode(path)))
    except (TypeError, ValueError):  # a file descriptor, None
        return None
    return text if any(text == kept or text.startswith(kept + os.sep) for kept in _KEPT) else None


def _audit(event: str, args: tuple) -> None:
    if not _guarding or (event != "open" and event != "sqlite3.connect" and event not in _PATH_EVENTS):
        return
    if event == "open":
        hits = [_kept(args[0])] if isinstance(args[2], int) and args[2] & _WRITE_FLAGS else []
    elif event == "sqlite3.connect":  # creates the file; a read-only URI ("file:...?mode=ro") is a read
        hits = [] if "mode=ro" in str(args[0]) else [_kept(str(args[0]).removeprefix("file:").split("?")[0])]
    else:
        hits = [_kept(args[i]) for i in _PATH_EVENTS[event] if i < len(args)]
    for hit in filter(None, hits):
        _WRITES.append(f"{event} {hit}")
        raise RuntimeError(f"tests must not write the checkout's data: {event} {hit} (use tmp_path; the suite's home is {SUITE_HOME})")


sys.addaudithook(_audit)

import cloudpeak.games as games  # noqa: E402
import cloudpeak.stats as stats  # noqa: E402

_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0", "")
_REFUSED: list[str] = []  # every outside host a test tried to reach (shown at the end of the run)
_OFFENDERS: list[str] = []  # tests other than the guard's own that tried ("<test id>: <hosts>"); each of them fails


def _is_local(host) -> bool:
    name = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host if host is not None else "")
    return name in _LOCAL_HOSTS or name.startswith("127.")


@pytest.fixture(autouse=True, scope="session")
def _no_network():
    """The suite never leaves this machine: a name lookup or a connect to anything but loopback raises.

    The live monitor re-imports the expert sheets on a timer (live.check_sheets -> importers.refresh_academy);
    a test that steps the monitor used to fetch tftacademy.com and write data/ext/academy and data/sheets."""
    real_connect, real_connect_ex, real_getaddrinfo = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def refuse(host):
        _REFUSED.append(str(host))
        raise RuntimeError(f"tests must not reach the network: {host!r} (inject a fetch, or use loopback)")

    def host_of(address):
        return address[0] if isinstance(address, tuple) and address else address

    def connect(self, address, *args, **kwargs):
        if not _is_local(host_of(address)):
            refuse(host_of(address))
        return real_connect(self, address, *args, **kwargs)

    def connect_ex(self, address, *args, **kwargs):
        if not _is_local(host_of(address)):
            refuse(host_of(address))
        return real_connect_ex(self, address, *args, **kwargs)

    def getaddrinfo(host, *args, **kwargs):
        if not _is_local(host):
            refuse(host)
        return real_getaddrinfo(host, *args, **kwargs)

    socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = connect, connect_ex, getaddrinfo
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = real_connect, real_connect_ex, real_getaddrinfo


@pytest.fixture(autouse=True)
def _reaches_for_no_site(request):
    """A test during which anything reached for an outside host fails, even when the code under test swallowed
    the guard's refusal (a refresh thread does). Only the guard's own tests (``@pytest.mark.network_guard``) may try."""
    before = len(_REFUSED)
    yield
    hosts = sorted(set(_REFUSED[before:]))
    if hosts and request.node.get_closest_marker("network_guard") is None:
        _OFFENDERS.append(f"{request.node.nodeid}: {', '.join(hosts)}")
        pytest.fail(f"this test reached for the network ({', '.join(hosts)}): inject the fetch, or build the monitor with refresh_hours 0")


@pytest.fixture(autouse=True)
def _writes_nothing_in_the_checkout(request):
    """A test during which anything tried to write under the checkout's data/ or logs/ fails, even when the code
    under test swallowed the refusal. Only the guard's own tests (``@pytest.mark.write_guard``) may try."""
    before = len(_WRITES)
    yield
    writes = _WRITES[before:]
    if writes and request.node.get_closest_marker("write_guard") is None:
        _WRITERS.append(f"{request.node.nodeid}: {'; '.join(writes[:5])}")
        pytest.fail(f"this test tried to write the checkout's data ({'; '.join(writes[:5])}): use tmp_path")


@pytest.fixture(autouse=True)
def _no_background_refresh(monkeypatch):
    """A monitor built from the defaults starts none of its refresh threads (MetaTFT, Blitz, TFT Academy, op.gg's 合奏:
    refresh_hours 0 = off), so stepping it reaches for no site. A test of a refresh turns its own on in the
    monitor's cfg and injects the fetch."""
    from cloudpeak.config import DEFAULTS

    for source in ("ext", "blitz", "sheets", "collab", "datatft"):
        monkeypatch.setitem(DEFAULTS[source], "refresh_hours", 0)


@pytest.fixture(autouse=True)
def _private_salt(tmp_path, monkeypatch):
    """Tests never create or read the real per-install salt in data/."""
    monkeypatch.setattr(stats, "SALT_PATH", tmp_path / ".stats_salt")
    monkeypatch.setattr(stats, "_salt_cache", None)


@pytest.fixture(autouse=True)
def _private_identity(tmp_path, monkeypatch):
    """Tests never read or write the real cached local PUUID in data/."""
    monkeypatch.setattr(games, "IDENTITY_PATH", tmp_path / "local_identity.json")


@pytest.fixture(autouse=True)
def _private_layouts(tmp_path, monkeypatch):
    """Tests never read or write the player's own boards in data/ (layouts.json): an app built in a test keeps them in
    tmp_path, and the store it put in use (layouts.use) is dropped after the test."""
    from cloudpeak import layouts

    monkeypatch.setattr(layouts, "default_path", lambda: tmp_path / layouts.FILE_NAME)
    yield
    layouts.use(None)


@pytest.fixture(autouse=True)
def _testclient_host(monkeypatch):
    """Starlette's TestClient sends Host: testserver; the panel answers only its own names and IP literals."""
    import cloudpeak.server as server

    monkeypatch.setattr(server, "LOCAL_NAMES", server.LOCAL_NAMES + ("testserver",))


def pytest_configure(config):
    config.addinivalue_line("markers", "network_guard: a test of the network guard itself (it may try to reach an outside host)")
    config.addinivalue_line("markers", "write_guard: a test of the write guard itself (it may try to write under the checkout's data/)")


def pytest_unconfigure(config):
    global _guarding
    _guarding = False  # an audit hook cannot be removed
    shutil.rmtree(SUITE_HOME, ignore_errors=True)  # the suite's home: nothing of a run stays in %TEMP%


def pytest_terminal_summary(terminalreporter):
    """Name the outside hosts the run tried to reach (each attempt was refused by ``_no_network``) and who tried."""
    if _REFUSED:
        hosts = sorted(set(_REFUSED))
        who = "all by the guard's own tests" if not _OFFENDERS else f"{len(_OFFENDERS)} test(s) that must not try"
        terminalreporter.write_line(f"network guard: refused {len(_REFUSED)} attempt(s) to reach {', '.join(hosts)} ({who})")
        for line in _OFFENDERS:
            terminalreporter.write_line("  " + line)
    if _WRITES:
        who = "all by the guard's own tests" if not _WRITERS else f"{len(_WRITERS)} test(s) that must not try"
        terminalreporter.write_line(f"write guard: refused {len(_WRITES)} write(s) under the checkout's data/, logs/ and config.yaml ({who})")
        for line in _WRITERS:
            terminalreporter.write_line("  " + line)
    else:
        terminalreporter.write_line("write guard: nothing tried to write under the checkout's data/, logs/ or config.yaml")
