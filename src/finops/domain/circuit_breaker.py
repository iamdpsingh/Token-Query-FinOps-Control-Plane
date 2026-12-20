"""Pure in-memory circuit breaker state machine for upstream LLM failover."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from enum import IntEnum


class CircuitState(IntEnum):
    """Numeric states matching finops_circuit_breaker_state Prometheus gauge."""

    CLOSED = 0
    HALF_OPEN = 1
    OPEN = 2


class CircuitBreaker:
    """Trips OPEN on consecutive failures or elevated error rate in a sliding window."""

    def __init__(
        self,
        *,
        name: str,
        failure_threshold: int = 5,
        window_seconds: float = 30.0,
        min_window_requests: int = 20,
        error_rate_threshold: float = 0.50,
        cooldown_s: float = 30.0,
        half_open_probes: int = 3,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if failure_threshold <= 0:
            raise ValueError("failure_threshold must be positive")
        if cooldown_s <= 0.0:
            raise ValueError("cooldown_s must be positive")
        if half_open_probes <= 0:
            raise ValueError("half_open_probes must be positive")

        self.name = name
        self._failure_threshold = failure_threshold
        self._window_seconds = window_seconds
        self._min_window_requests = min_window_requests
        self._error_rate_threshold = error_rate_threshold
        self._cooldown_s = cooldown_s
        self._half_open_probes = half_open_probes
        self._clock = clock if clock is not None else time.monotonic

        self._state: CircuitState = CircuitState.CLOSED
        self._opened_at: float = 0.0
        self._consecutive_failures: int = 0
        self._half_open_successes: int = 0
        self._window: deque[tuple[float, bool]] = deque()

    def _prune_window(self, now: float) -> None:
        cutoff = now - self._window_seconds
        while self._window and self._window[0][0] < cutoff:
            self._window.popleft()

    @property
    def state(self) -> CircuitState:
        """Return current state, auto-transitioning OPEN -> HALF_OPEN after cooldown."""
        if (
            self._state is CircuitState.OPEN
            and (self._clock() - self._opened_at) >= self._cooldown_s
        ):
            self._state = CircuitState.HALF_OPEN
            self._half_open_successes = 0
        return self._state

    def allow_request(self) -> bool:
        """Return True if a call may proceed against this dependency."""
        return self.state is not CircuitState.OPEN

    def record_success(self) -> CircuitState:
        """Record a successful call and transition HALF_OPEN -> CLOSED after probes."""
        now = self._clock()
        current = self.state
        self._consecutive_failures = 0
        self._window.append((now, True))
        self._prune_window(now)

        if current is CircuitState.HALF_OPEN:
            self._half_open_successes += 1
            if self._half_open_successes >= self._half_open_probes:
                self._state = CircuitState.CLOSED
                self._half_open_successes = 0
                self._window.clear()
        return self._state

    def record_failure(self) -> CircuitState:
        """Record a failed call and trip OPEN when threshold or error rate is breached."""
        now = self._clock()
        current = self.state
        self._window.append((now, False))
        self._prune_window(now)

        if current is CircuitState.HALF_OPEN:
            self._trip_open(now)
            return self._state

        self._consecutive_failures += 1
        if self._consecutive_failures >= self._failure_threshold:
            self._trip_open(now)
            return self._state

        if len(self._window) >= self._min_window_requests:
            failures = sum(1 for _, ok in self._window if not ok)
            if (failures / len(self._window)) > self._error_rate_threshold:
                self._trip_open(now)
        return self._state

    def _trip_open(self, now: float) -> None:
        self._state = CircuitState.OPEN
        self._opened_at = now
        self._consecutive_failures = 0
        self._half_open_successes = 0
