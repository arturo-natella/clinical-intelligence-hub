"""
Shared pytest configuration: the suite runs with the network blocked.

The clinical API clients (RxNorm, OpenFDA, PubMed, ...) swallow
connection errors and fall back, so a test that reached a real server
still passed, after waiting up to 15 s per call, and its result depended
on what the server answered. This guard refuses every connection to a
network address, loopback included (a local Ollama must not answer a test
either), and fails the test that tried, naming where the call came from.
Stub the call at the client's transport (``api_get`` or the client's
``_api_call``) instead.

A test that is meant to check the real service carries
``@pytest.mark.live_network``. It is skipped unless pytest runs with
``--live-network``, and then the guard lets it through.

Presidio needs the spaCy model ``en_core_web_lg`` installed
(``python -m spacy download en_core_web_lg``). Without it, Presidio tries to
download the model mid-run, which the guard refuses.
"""

import errno
import socket
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest_plugins = ["pytester"]  # test_network_guard.py runs sessions under this conftest

_REPO = Path(__file__).resolve().parent.parent
# Names that resolve without a DNS query (loopback, and the wildcard used to bind).
_LOCAL_NAMES = {"localhost", "127.0.0.1", "::1", "", "0.0.0.0", "::"}

_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_getaddrinfo = socket.getaddrinfo

# Refused attempts since the last per-test check, as "target from origin".
_attempts: list[str] = []
_allow_network = False
# Session-wide patches, undone when pytest exits.
_session_patches = pytest.MonkeyPatch()


def _origin() -> str:
    """The src/ and tests/ frames that led to the connection, outermost first."""
    frames = []
    for frame in traceback.extract_stack()[:-3]:
        try:
            rel = Path(frame.filename).resolve().relative_to(_REPO)
        except ValueError:
            continue
        if rel.parts[0] in ("src", "tests"):
            frames.append(f"{rel}:{frame.lineno} {frame.name}")
    return " -> ".join(frames[-6:]) or "outside src/ and tests/"


def _refuse(target: str) -> str:
    _attempts.append(f"{target} from {_origin()}")
    return f"network access is blocked in tests ({target})"


def _guarded_connect(self, address):
    # AF_UNIX addresses are paths; only (host, port, ...) tuples reach a network.
    if isinstance(address, tuple) and not _allow_network:
        raise ConnectionRefusedError(errno.ECONNREFUSED, _refuse(f"{address[0]}:{address[1]}"))
    return _real_connect(self, address)


def _guarded_connect_ex(self, address):
    if isinstance(address, tuple) and not _allow_network:
        _refuse(f"{address[0]}:{address[1]}")
        return errno.ECONNREFUSED
    return _real_connect_ex(self, address)


def _guarded_getaddrinfo(host, port, *args, **kwargs):
    # Resolving a remote name is already a DNS query; local names resolve
    # without one and are refused at connect().
    if host is not None and str(host) not in _LOCAL_NAMES and not _allow_network:
        raise socket.gaierror(socket.EAI_NONAME, _refuse(f"{host}:{port}"))
    return _real_getaddrinfo(host, port, *args, **kwargs)


def pytest_addoption(parser):
    parser.addoption(
        "--live-network",
        action="store_true",
        help="run tests marked live_network against the real services",
    )


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "live_network: checks a real remote service; runs only with --live-network",
    )
    _session_patches.setattr(socket.socket, "connect", _guarded_connect)
    _session_patches.setattr(socket.socket, "connect_ex", _guarded_connect_ex)
    _session_patches.setattr(socket, "getaddrinfo", _guarded_getaddrinfo)

    # Presidio's email recognizer calls tldextract, which downloads the Public
    # Suffix List on first use, and every CI run starts with an empty cache.
    # Use the copy bundled with tldextract.
    import tldextract.tldextract as tld

    _session_patches.setattr(
        tld, "TLD_EXTRACTOR", tld.TLDExtract(cache_dir=None, suffix_list_urls=())
    )


def pytest_unconfigure(config):
    _session_patches.undo()


def pytest_collection_modifyitems(config, items):
    if config.getoption("--live-network"):
        return
    skip = pytest.mark.skip(reason="checks a real remote service; run with --live-network")
    for item in items:
        if "live_network" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def on_december_30(monkeypatch):
    """December 30, 2026 for the line about critical results: only one of the last year can't wait for a visit."""
    from src.analysis import flag_questions

    class Then(flag_questions.date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 30)

    monkeypatch.setattr(flag_questions, "date", Then)


@pytest.fixture(autouse=True)
def _no_network(request):
    """Fail any test that tried to open a network connection."""
    global _allow_network
    # A live_network test only gets this far when --live-network was given.
    _allow_network = request.node.get_closest_marker("live_network") is not None
    yield
    _allow_network = False
    attempts = _attempts.copy()
    _attempts.clear()
    if attempts:
        pytest.fail(
            "test tried to open network connection(s); stub the client's "
            "transport instead:\n  " + "\n  ".join(attempts),
            pytrace=False,
        )


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    """The stand-ins for NCBI and the like don't mind being asked fast."""
    try:
        from src.validation import _http
    except ImportError:
        return  # test_network_guard.py copies this file to a folder without src/
    monkeypatch.setattr(
        _http, "time", SimpleNamespace(monotonic=time.monotonic, sleep=lambda seconds: None)
    )
