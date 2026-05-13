from __future__ import annotations

import time
from dataclasses import dataclass

from reliability_lab.cache import ResponseCache, SharedRedisCache
from reliability_lab.circuit_breaker import CircuitBreaker, CircuitOpenError
from reliability_lab.providers import FakeLLMProvider, ProviderError, ProviderResponse


@dataclass(slots=True)
class GatewayResponse:
    text: str
    route: str
    provider: str | None
    cache_hit: bool
    latency_ms: float
    estimated_cost: float
    error: str | None = None


class ReliabilityGateway:
    """Routes requests through cache, circuit breakers, and fallback providers."""

    def __init__(
        self,
        providers: list[FakeLLMProvider],
        breakers: dict[str, CircuitBreaker],
        cache: ResponseCache | SharedRedisCache | None = None,
    ):
        self.providers = providers
        self.breakers = breakers
        self.cache = cache

    def complete(self, prompt: str) -> GatewayResponse:
        """Return a reliable response or a static fallback.

        Improves route reasons, cache safety checks, and error handling.
        """
        start_time = time.monotonic()
        
        # Check cache first if enabled
        if self.cache is not None:
            cached, score = self.cache.get(prompt)
            if cached is not None:
                elapsed_ms = (time.monotonic() - start_time) * 1000
                return GatewayResponse(
                    cached,
                    f"cache_hit:{score:.2f}",
                    None,
                    True,
                    elapsed_ms,
                    0.0,
                )

        # Try each provider in fallback chain
        last_error: str | None = None
        for i, provider in enumerate(self.providers):
            breaker = self.breakers[provider.name]
            try:
                response: ProviderResponse = breaker.call(provider.complete, prompt)
                # Cache the successful response
                if self.cache is not None:
                    self.cache.set(prompt, response.text, {"provider": provider.name})
                
                # Determine route: primary for first provider, fallback for others
                route = "primary" if i == 0 else "fallback"
                
                elapsed_ms = (time.monotonic() - start_time) * 1000
                return GatewayResponse(
                    text=response.text,
                    route=route,
                    provider=provider.name,
                    cache_hit=False,
                    latency_ms=elapsed_ms,
                    estimated_cost=response.estimated_cost,
                )
            except (ProviderError, CircuitOpenError) as exc:
                last_error = str(exc)
                continue

        # All providers failed - return static fallback
        elapsed_ms = (time.monotonic() - start_time) * 1000
        return GatewayResponse(
            text="The service is temporarily degraded. Please try again soon.",
            route="static_fallback",
            provider=None,
            cache_hit=False,
            latency_ms=elapsed_ms,
            estimated_cost=0.0,
            error=last_error,
        )
