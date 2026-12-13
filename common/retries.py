"""
Tenacity retry policies with exponential backoff + full jitter.

Full jitter (random between 0 and the exponential cap) is the AWS-recommended
policy for thundering-herd avoidance — better than equal jitter for the
"everyone retried at once" problem the edge-case list calls out.
"""
from __future__ import annotations

import random

from tenacity import (
    AsyncRetrying,
    RetryError,
    retry_if_exception_type,
    stop_after_attempt,
    wait_random_exponential,
)
import httpx


# Failures we want to retry: transient network / 5xx. NOT 4xx — client errors
# don't get better by retrying.
RETRYABLE_HTTPX = (
    httpx.ConnectError,
    httpx.ReadTimeout,
    httpx.WriteTimeout,
    httpx.PoolTimeout,
    httpx.RemoteProtocolError,
)


def http_retrying(*, max_attempts: int = 3) -> AsyncRetrying:
    """Return a retrying context manager for outbound HTTP."""
    return AsyncRetrying(
        stop=stop_after_attempt(max_attempts),
        wait=wait_random_exponential(multiplier=0.5, max=8.0),
        retry=retry_if_exception_type(RETRYABLE_HTTPX),
        reraise=True,
    )