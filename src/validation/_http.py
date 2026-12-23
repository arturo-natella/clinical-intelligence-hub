"""
Shared HTTP utilities for all validation API clients.

Handles SSL certificate verification using certifi (macOS Python
doesn't ship with CA certificates by default), consistent User-Agent,
and standard timeout/error handling.
"""

import json
import logging
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from typing import Optional

logger = logging.getLogger("CIH-HTTP")

# User-Agent that works with all medical APIs
USER_AGENT = "Mozilla/5.0 (compatible; ClinicalIntelligenceHub/1.0; +health)"

# Default timeout for all API calls (seconds)
DEFAULT_TIMEOUT = 15

# Services that refuse faster callers (HTTP 429), and how many requests they take in a
# second. At NCBI those for PubMed and ClinVar count together
A_SECOND = {"eutils.ncbi.nlm.nih.gov": 3, "api.clinpgx.org": 2}

_turns = threading.Lock()
_answered: dict[str, deque[float]] = {}  # when the last requests were answered


def urlopen_in_turn(request: urllib.request.Request, timeout: int = DEFAULT_TIMEOUT):
    """
    urlopen() for a service in A_SECOND. Waits for its turn.

    Something else on this network can use up the limit too, so a request
    that is refused all the same is made once more.
    """
    limit = A_SECOND[request.host]
    for last_try in (False, True):
        with _turns:
            answered = _answered.setdefault(request.host, deque(maxlen=limit))
            # A request can reach the service at any time until it is answered. A second
            # after the oldest of these answers, that request no longer counts
            if len(answered) == limit:
                time.sleep(max(0, answered[0] + 1 - time.monotonic()))
            try:
                return urllib.request.urlopen(request, timeout=timeout)
            except urllib.error.HTTPError as e:
                if e.code != 429 or last_try:
                    raise
            finally:
                answered.append(time.monotonic())
        time.sleep(2)  # NCBI asks for this when it refuses


def get_ssl_context() -> ssl.SSLContext:
    """
    Get an SSL context with proper CA certificates.

    macOS Python often doesn't have system CA certs configured,
    so we use certifi's CA bundle if available.
    """
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def api_get(
    url: str,
    headers: dict = None,
    timeout: int = DEFAULT_TIMEOUT,
    accept: str = "application/json",
) -> Optional[dict | list]:
    """
    Make a GET request and return parsed JSON.

    Handles SSL, User-Agent, timeouts, and HTTP errors consistently.
    Returns None on any failure (never raises).
    """
    all_headers = {
        "User-Agent": USER_AGENT,
        "Accept": accept,
    }
    if headers:
        all_headers.update(headers)

    try:
        req = urllib.request.Request(url, headers=all_headers)
        ctx = get_ssl_context()

        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as response:
            return json.loads(response.read().decode())

    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        logger.debug("Validation HTTP error (status=%s)", e.code)
        return None
    except Exception as e:
        logger.debug("Validation API call failed (error_type=%s)", type(e).__name__)
        return None


def api_post(
    url: str,
    data: dict = None,
    body: bytes = None,
    headers: dict = None,
    timeout: int = DEFAULT_TIMEOUT,
    content_type: str = "application/x-www-form-urlencoded",
) -> Optional[dict | list]:
    """
    Make a POST request and return parsed JSON.

    Used for OAuth token requests and similar.
    """
    all_headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": content_type,
    }
    if headers:
        all_headers.update(headers)

    if body is None and data:
        body = urllib.parse.urlencode(data).encode("utf-8")

    try:
        req = urllib.request.Request(url, data=body, headers=all_headers)
        ctx = get_ssl_context()

        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as response:
            return json.loads(response.read().decode())

    except urllib.error.HTTPError as e:
        logger.debug("Validation POST HTTP error (status=%s)", e.code)
        return None
    except Exception as e:
        logger.debug("Validation POST failed (error_type=%s)", type(e).__name__)
        return None
