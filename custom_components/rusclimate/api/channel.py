"""Transport-agnostic channel contract. No Home Assistant imports."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

UpdateCallback = Callable[["Channel", dict[str, Any]], None]
StateCallback = Callable[["Channel"], None]


class ChannelError(Exception):
    """A command could not be handed to the transport."""


class Channel(ABC):
    """One way of reaching one device (local UDP or cloud MQTT).

    A channel keeps its own ``snapshot`` of everything it has heard from the device, so the router
    can switch to it and immediately have a complete state instead of waiting for fresh pushes.
    ``stamps`` says when the device last reported each key (``time.monotonic()``; 0 when the age is
    unknown, as for a retained message), so a switch never presents an old value as the current one.
    """

    name: str

    def __init__(self) -> None:
        self.snapshot: dict[str, Any] = {}
        self.stamps: dict[str, float] = {}
        self._on_update: UpdateCallback | None = None
        self._on_state: StateCallback | None = None

    def bind(self, on_update: UpdateCallback, on_state: StateCallback) -> None:
        self._on_update = on_update
        self._on_state = on_state

    @property
    @abstractmethod
    def available(self) -> bool:
        """The device is reachable through this channel right now."""

    @abstractmethod
    async def start(self) -> None: ...

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    async def send(self, key: str, value: Any) -> None:
        """Hand a write to the transport. Raises ChannelError if that is impossible."""

    def diagnostics(self) -> dict[str, Any]:
        return {"available": self.available}

    def _emit(self, changes: dict[str, Any], *, stamp: float | None = None) -> None:
        now = time.monotonic() if stamp is None else stamp
        if stamp is not None:
            changes = {k: v for k, v in changes.items() if stamp >= self.stamps.get(k, 0.0)}
        # A repeated value is fresh evidence after failover. Only the router can
        # tell whether the value displayed by Home Assistant has changed.
        for key in changes:
            self.stamps[key] = now
        self.snapshot.update(changes)
        if changes and self._on_update:
            self._on_update(self, changes)

    def _forget(self) -> None:
        """The connection is gone: what it reported is no longer this channel's word on the device."""
        self.snapshot.clear()
        self.stamps.clear()

    def _emit_state(self) -> None:
        if self._on_state:
            self._on_state(self)
