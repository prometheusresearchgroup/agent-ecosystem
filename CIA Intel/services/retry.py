"""CIA Intel — Retry decorator with exponential backoff for network operations.

Retries on transient network errors only. Parse errors, content errors, and
other non-network exceptions are NOT retried — they represent real failures.
"""
import functools
import logging
import time
from requests.exceptions import (
    ConnectionError as RequestsConnectionError,
    Timeout as RequestsTimeout,
)
from urllib3.exceptions import (
    MaxRetryError,
    NewConnectionError,
    TimeoutError as Urllib3TimeoutError,
)

logger = logging.getLogger("cia.ingestion")

# Network-related exceptions worth retrying
RETRYABLE_EXCEPTIONS = (
    RequestsConnectionError,
    RequestsTimeout,
    MaxRetryError,
    NewConnectionError,
    Urllib3TimeoutError,
    ConnectionError,        # builtin
    ConnectionResetError,   # builtin
    ConnectionRefusedError, # builtin
    TimeoutError,           # builtin
    OSError,                # covers socket-level errors (errno 101, 110, etc.)
)

# Default retry settings
DEFAULT_MAX_RETRIES = 3
DEFAULT_BASE_DELAY = 2  # seconds — backoff: 2s, 4s, 8s


def retry_on_network_error(max_retries=DEFAULT_MAX_RETRIES,
                           base_delay=DEFAULT_BASE_DELAY):
    """Decorator: retry a function on transient network errors.

    Uses exponential backoff: base_delay * 2^attempt (2s, 4s, 8s by default).
    Only retries on network/connection errors — parse errors, key errors,
    value errors, etc. are raised immediately.

    Args:
        max_retries: Maximum number of retry attempts (default 3).
        base_delay: Base delay in seconds (default 2). Doubles each retry.

    Usage:
        @retry_on_network_error()
        def poll(source):
            ...
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_exception = None
            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except RETRYABLE_EXCEPTIONS as e:
                    last_exception = e
                    if attempt < max_retries:
                        delay = base_delay * (2 ** attempt)
                        logger.warning(
                            "[retry] %s attempt %d/%d failed (%s: %s), "
                            "retrying in %ds...",
                            func.__name__, attempt + 1, max_retries,
                            type(e).__name__, str(e)[:200], delay,
                        )
                        time.sleep(delay)
                    else:
                        logger.error(
                            "[retry] %s exhausted all %d retries (%s: %s)",
                            func.__name__, max_retries,
                            type(e).__name__, str(e)[:200],
                        )
            raise last_exception
        return wrapper
    return decorator
