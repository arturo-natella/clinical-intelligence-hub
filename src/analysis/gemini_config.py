"""Shared configuration for every paid Gemini cloud call."""

import os
import threading
import time
from contextlib import contextmanager
from typing import Optional


# Keep one model ID for extraction, cross-disciplinary analysis, literature
# synthesis, and community mechanism explanations. Centralizing this prevents
# an expensive Pro/agent model from being reintroduced in only one pass.
GEMINI_MODEL_ID = "gemini-3-flash-preview"

# Google offers some preview models only on v1beta, and google-genai 3 asks for
# v1 unless told otherwise.
GEMINI_API_VERSION = "v1beta"

_REQUEST_LOCK = threading.Lock()
_LAST_REQUEST_AT = 0.0

# With less time left than this, an attempt is not worth starting.
SHORTEST_ATTEMPT_SECONDS = 10


def _float_env(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return default


def _is_retryable(error: Exception) -> bool:
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    if status in {408, 429, 500, 502, 503, 504}:
        return True
    error_type = type(error).__name__.lower()
    return any(token in error_type for token in (
        "timeout", "connection", "resourceexhausted", "serviceunavailable",
        "toomanyrequests",
    ))


def create_client(api_key: str):
    """Create the supported Google Gen AI SDK client."""
    from google import genai

    return genai.Client(api_key=api_key, http_options={"api_version": GEMINI_API_VERSION})


@contextmanager
def _turn(deadline: Optional[float]):
    """Calls take turns. Wait for this one's, while there is time left to use it."""
    wait = -1  # for as long as it takes
    if deadline is not None:
        wait = max(0, deadline - SHORTEST_ATTEMPT_SECONDS - time.monotonic())
    if not _REQUEST_LOCK.acquire(timeout=wait):
        raise TimeoutError("Another Gemini call is still running")
    try:
        yield
    finally:
        _REQUEST_LOCK.release()


def generate_content(
    client,
    prompt: str,
    *,
    temperature: float,
    max_output_tokens: int,
    response_mime_type: Optional[str] = None,
    timeout_seconds: Optional[float] = None,
):
    """Generate content with the centrally approved Gemini model.

    ``timeout_seconds`` is the most the whole call may take: its turn behind other
    calls, every attempt and the pauses between them. Without it, nothing stops
    the wait.
    """
    from google.genai import types

    config = types.GenerateContentConfig(
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        response_mime_type=response_mime_type,
    )
    min_interval = _float_env("MEDPREP_GEMINI_MIN_INTERVAL_SECONDS", 0.25)
    backoff = _float_env("MEDPREP_GEMINI_RETRY_BACKOFF_SECONDS", 1.0)
    max_attempts = 3
    deadline = time.monotonic() + timeout_seconds if timeout_seconds else None

    global _LAST_REQUEST_AT
    for attempt in range(max_attempts):
        try:
            with _turn(deadline):
                elapsed = time.monotonic() - _LAST_REQUEST_AT
                if elapsed < min_interval:
                    time.sleep(min_interval - elapsed)
                if deadline is not None:
                    left = int((deadline - time.monotonic()) * 1000)
                    config.http_options = types.HttpOptions(timeout=max(1, left))  # 0: no limit
                try:
                    return client.models.generate_content(
                        model=GEMINI_MODEL_ID,
                        contents=prompt,
                        config=config,
                    )
                finally:
                    _LAST_REQUEST_AT = time.monotonic()
        except Exception as error:
            pause = backoff * (2 ** attempt)
            out_of_time = (
                deadline is not None
                and time.monotonic() + pause > deadline - SHORTEST_ATTEMPT_SECONDS
            )
            if attempt == max_attempts - 1 or out_of_time or not _is_retryable(error):
                raise
            time.sleep(pause)

    raise RuntimeError("Gemini request retry loop exited unexpectedly")
