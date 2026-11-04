"""
Regression tests for the network guard in tests/conftest.py.

Each case runs a small pytest session in a subprocess, under a copy of the
real conftest, so this session's own guard stays out of the way. No case
reaches a real server: names under .invalid never resolve, and the live case
talks to a listener it opens on loopback.
"""

from pathlib import Path

import pytest

CONFTEST = (Path(__file__).parent / "conftest.py").read_text(encoding="utf-8")

LIVE_TEST = """
    import socket

    import pytest

    @pytest.mark.live_network
    def test_reaches_service():
        with socket.create_server(("127.0.0.1", 0)) as server:
            port = server.getsockname()[1]
            with socket.create_connection(("127.0.0.1", port), timeout=5):
                pass
"""


@pytest.fixture
def guarded(pytester):
    """A pytester project whose tests/ directory carries the real conftest."""
    pytester.mkdir("tests")
    (pytester.path / "tests" / "conftest.py").write_text(CONFTEST, encoding="utf-8")
    return pytester


def _write_test(pytester, source):
    pytester.makepyfile(**{"tests/test_inner": source})


def test_swallowed_remote_call_still_fails_the_test(guarded):
    """api_get returns None on any error; the guard must still catch the call."""
    _write_test(guarded, """
        import urllib.request

        def test_calls_out():
            try:
                urllib.request.urlopen("https://service.invalid/api", timeout=5)
            except Exception:
                pass
    """)

    result = guarded.runpytest_subprocess("tests")

    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(
        ["*service.invalid:443 from tests/test_inner.py:* test_calls_out"]
    )


def test_loopback_connection_is_refused_too(guarded):
    """A local Ollama must not answer a test either."""
    _write_test(guarded, """
        import socket

        import pytest

        def test_asks_local_ollama():
            with socket.socket() as sock:
                with pytest.raises(ConnectionRefusedError):
                    sock.connect(("127.0.0.1", 11434))
    """)

    result = guarded.runpytest_subprocess("tests")

    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(
        ["*127.0.0.1:11434 from tests/test_inner.py:* test_asks_local_ollama"]
    )


def test_live_network_test_is_skipped_by_default(guarded):
    _write_test(guarded, LIVE_TEST)

    result = guarded.runpytest_subprocess("tests")

    result.assert_outcomes(skipped=1)


def test_live_network_flag_lets_marked_test_connect(guarded):
    _write_test(guarded, LIVE_TEST)

    result = guarded.runpytest_subprocess("tests", "--live-network")

    result.assert_outcomes(passed=1)
