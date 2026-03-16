"""Token-bucket rate limiter for the Global Issue Scanner.

Supports multiple named limiters so that each external API can have
its own rate-limit profile.

Usage::

    from src.utils.rate_limiter import RateLimiterRegistry

    registry = RateLimiterRegistry.from_config({
        "newsapi": {"tokens_per_second": 1.0, "burst": 5},
        "claude":  {"tokens_per_second": 2.0, "burst": 10},
    })

    await registry.acquire("newsapi")   # blocks until a token is available
    await registry.acquire("claude")
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Optional


class TokenBucketRateLimiter:
    """Async-friendly token-bucket rate limiter.

    Parameters
    ----------
    tokens_per_second:
        Sustained rate at which tokens are replenished.
    burst:
        Maximum number of tokens that can accumulate (bucket size).
    """

    def __init__(self, tokens_per_second: float, burst: int) -> None:
        if tokens_per_second <= 0:
            raise ValueError("tokens_per_second must be positive")
        if burst < 1:
            raise ValueError("burst must be at least 1")

        self.tokens_per_second = tokens_per_second
        self.burst = burst
        self._tokens: float = float(burst)
        self._last_refill: float = time.monotonic()
        self._lock = asyncio.Lock()

    def _refill(self) -> None:
        """Add tokens based on elapsed time since last refill."""
        now = time.monotonic()
        elapsed = now - self._last_refill
        self._tokens = min(
            self.burst,
            self._tokens + elapsed * self.tokens_per_second,
        )
        self._last_refill = now

    async def acquire(self, tokens: int = 1) -> None:
        """Wait until *tokens* are available, then consume them.

        Parameters
        ----------
        tokens:
            Number of tokens to consume (default ``1``).
        """
        if tokens < 1:
            raise ValueError("Must acquire at least 1 token")

        while True:
            async with self._lock:
                self._refill()
                if self._tokens >= tokens:
                    self._tokens -= tokens
                    return
                # Calculate how long until enough tokens are available
                deficit = tokens - self._tokens
                wait_time = deficit / self.tokens_per_second

            await asyncio.sleep(wait_time)

    def acquire_sync(self, tokens: int = 1) -> None:
        """Blocking (synchronous) version of :meth:`acquire`.

        Suitable for non-async code paths.
        """
        if tokens < 1:
            raise ValueError("Must acquire at least 1 token")

        while True:
            self._refill_sync()
            if self._tokens >= tokens:
                self._tokens -= tokens
                return
            deficit = tokens - self._tokens
            wait_time = deficit / self.tokens_per_second
            time.sleep(wait_time)

    def _refill_sync(self) -> None:
        """Non-async version of refill."""
        now = time.monotonic()
        elapsed = now - self._last_refill
        self._tokens = min(
            self.burst,
            self._tokens + elapsed * self.tokens_per_second,
        )
        self._last_refill = now

    @property
    def available_tokens(self) -> float:
        """Current number of available tokens (approximate)."""
        self._refill_sync()
        return self._tokens

    def __repr__(self) -> str:
        return (
            f"<TokenBucketRateLimiter "
            f"rate={self.tokens_per_second}/s "
            f"burst={self.burst} "
            f"tokens={self._tokens:.1f}>"
        )


class RateLimiterRegistry:
    """Registry of named :class:`TokenBucketRateLimiter` instances.

    Provides a single entry-point for rate-limiting calls to different
    external services.
    """

    def __init__(self) -> None:
        self._limiters: dict[str, TokenBucketRateLimiter] = {}

    def register(
        self,
        name: str,
        tokens_per_second: float,
        burst: int,
    ) -> TokenBucketRateLimiter:
        """Create and register a new rate limiter.

        Parameters
        ----------
        name:
            Identifier for the limiter (e.g. ``"newsapi"``).
        tokens_per_second:
            Sustained request rate.
        burst:
            Maximum burst size.

        Returns
        -------
        TokenBucketRateLimiter
        """
        limiter = TokenBucketRateLimiter(tokens_per_second, burst)
        self._limiters[name] = limiter
        return limiter

    def get(self, name: str) -> TokenBucketRateLimiter:
        """Return the limiter registered under *name*.

        Raises ``KeyError`` if the name is not registered.
        """
        try:
            return self._limiters[name]
        except KeyError:
            raise KeyError(
                f"No rate limiter registered for '{name}'. "
                f"Available: {list(self._limiters.keys())}"
            ) from None

    async def acquire(self, name: str, tokens: int = 1) -> None:
        """Acquire token(s) from the named limiter (async)."""
        await self.get(name).acquire(tokens)

    def acquire_sync(self, name: str, tokens: int = 1) -> None:
        """Acquire token(s) from the named limiter (blocking)."""
        self.get(name).acquire_sync(tokens)

    @classmethod
    def from_config(
        cls,
        config: dict[str, dict[str, Any]],
    ) -> RateLimiterRegistry:
        """Build a registry from a configuration dictionary.

        Expected format::

            {
                "newsapi": {"tokens_per_second": 1.0, "burst": 5},
                "claude":  {"tokens_per_second": 2.0, "burst": 10},
            }
        """
        registry = cls()
        for name, params in config.items():
            registry.register(
                name=name,
                tokens_per_second=params["tokens_per_second"],
                burst=params["burst"],
            )
        return registry

    @property
    def names(self) -> list[str]:
        """List of registered limiter names."""
        return list(self._limiters.keys())

    def __repr__(self) -> str:
        return f"<RateLimiterRegistry limiters={self.names}>"
