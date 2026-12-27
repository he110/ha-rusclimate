"""Channel selection: Auto / Local / Cloud. No Home Assistant imports.

Auto prefers local and falls back to cloud; the idea comes from XiaoMi/ha_xiaomi_home (per-channel
online registry, device available if any channel is) and AlexxIT/YandexStation (drop to cloud the
moment the local session dies, return when it is back).

State rule: the active channel is the source of truth. The other channel can fill gaps and
confirm a pending mode change. On a switch
the new channel's snapshot is taken only where it is newer than what we hold: otherwise, when the
local session drops, the cloud's last report (possibly many minutes old) is shown as current, and
an automation that restores a mode or speed sees nothing to change.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from enum import StrEnum
from typing import Any

from . import params as p
from .channel import Channel, ChannelError

_LOGGER = logging.getLogger(__name__)

ECHO_TIMEOUT = 3.0
# After a power change the ASP-200S ignores every mode write for a while. Seen live: after an off,
# `turn_on` at +5, +15 and +25 s and a preset at +15 s got no echo on local nor after the cloud retry;
# `turn_on` at +40 s worked, and an off 3 s after a power-on was ignored too. So "on" pressed soon after
# "off" did nothing. A mode write that is not echoed is sent again every MODE_RETRY_EVERY seconds, in
# the background, for up to MODE_RETRY_FOR.
MODE_RETRY_EVERY = 5.0
MODE_RETRY_FOR = 60.0

Listener = Callable[[set[str]], None]

CONNECTION_KEY = "_connection"  # pseudo-key notified when the active channel changes
CLOUD_CONNECTION_KEY = "_cloud_connection"  # cloud-only controls also need updates while local is active


class ConnMode(StrEnum):
    AUTO = "auto"
    LOCAL = "local"
    CLOUD = "cloud"


class NotAvailable(Exception):
    """No channel can reach the device right now."""


class Breezer:
    def __init__(self, mode: ConnMode, local: Channel | None, cloud: Channel | None) -> None:
        self.mode = mode
        self.local = local if mode in (ConnMode.AUTO, ConnMode.LOCAL) else None
        self.cloud = cloud if mode in (ConnMode.AUTO, ConnMode.CLOUD) else None
        self.state: dict[str, Any] = {}
        self._stamps: dict[str, float] = {}  # when the value we hold was reported (Channel.stamps)
        self.last_on_mode: int = p.Mode.MANUAL
        self._listeners: list[Listener] = []
        self._active: Channel | None = None
        self._echo: dict[str, tuple[Any, asyncio.Future[None]]] = {}
        self.fallback_sends = 0
        self.mode_retries = 0
        self._mode_gen = 0  # invalidates a write still awaiting its first send or fallback
        self._mode_retry: asyncio.Task[None] | None = None
        for channel in self.channels:
            channel.bind(self._on_update, self._on_channel_state)

    @property
    def channels(self) -> list[Channel]:
        return [c for c in (self.local, self.cloud) if c is not None]

    @property
    def active(self) -> Channel | None:
        return self._active

    @property
    def available(self) -> bool:
        return self._active is not None

    async def start(self) -> None:
        for channel in self.channels:
            await channel.start()
        self._reselect()

    async def stop(self) -> None:
        retry = self._mode_retry
        self._end_mode_request()
        if retry is not None:
            await asyncio.gather(retry, return_exceptions=True)
        for channel in self.channels:
            await channel.stop()
        for _, fut in self._echo.values():
            fut.cancel()
        self._echo.clear()

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _finish_echo(self, key: str) -> None:
        if (pending := self._echo.pop(key, None)) and not pending[1].done():
            pending[1].set_result(None)

    def _end_mode_request(self) -> None:
        """Invalidate the initial send, the fallback and any scheduled retries together."""
        self._mode_gen += 1
        self._finish_echo(p.MODE)
        if self._mode_retry is not None:
            self._mode_retry.cancel()
            self._mode_retry = None

    async def send(self, key: str, value: Any) -> None:
        """Write one parameter. In Auto, a write the device does not echo back within
        ECHO_TIMEOUT is retried once through the other channel. A mode the device has not taken
        by then is sent again in the background (MODE_RETRY_EVERY, up to MODE_RETRY_FOR)."""
        # Choosing a speed also selects manual mode.
        if key in (p.MODE, p.SPEED):
            self._end_mode_request()
            self._finish_echo(p.SPEED)
        if key != p.MODE:
            await self._send_once(key, value)
            return
        gen = self._mode_gen
        loop = asyncio.get_running_loop()
        deadline = loop.time() + MODE_RETRY_FOR
        await self._send_once(key, value, deadline)
        if self.state.get(p.MODE) != value and gen == self._mode_gen and loop.time() < deadline:
            self._mode_retry = loop.create_task(self._retry_mode(value, gen, deadline))

    async def _retry_mode(self, value: Any, gen: int, deadline: float) -> None:
        """Retry only while this request is current and inside its original time window."""
        loop = asyncio.get_running_loop()
        while (remaining := deadline - loop.time()) > 0:
            await asyncio.sleep(min(MODE_RETRY_EVERY, remaining))
            if gen != self._mode_gen or loop.time() >= deadline:
                break
            channel = self._active
            if channel is None:
                continue
            self.mode_retries += 1
            _LOGGER.info("Mode %r not taken yet, sending again via %s", value, channel.name)
            try:
                await self._send_via(channel, p.MODE, value)
            except ChannelError:
                continue
        if gen == self._mode_gen and self.state.get(p.MODE) != value:
            _LOGGER.warning("Mode %r not taken within %.0f s", value, MODE_RETRY_FOR)

    async def _send_once(self, key: str, value: Any, deadline: float | None = None) -> None:
        primary = self._active
        if primary is None:
            raise NotAvailable
        if self.state.get(key) == value:
            await self._send_via(primary, key, value)
            return
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[None] = loop.create_future()
        self._echo[key] = (value, fut)
        try:
            try:
                await self._send_via(primary, key, value)
            except ChannelError:
                if fut.done():
                    return
                fallback = self._fallback_for(primary)
                if fallback is None or (deadline is not None and loop.time() >= deadline):
                    raise
                self.fallback_sends += 1
                await self._send_via(fallback, key, value)
                return
            if self.mode is not ConnMode.AUTO:
                return
            try:
                await asyncio.wait_for(asyncio.shield(fut), ECHO_TIMEOUT)
            except TimeoutError:
                if fut.done() or (deadline is not None and loop.time() >= deadline):
                    return
                if fallback := self._fallback_for(primary):
                    _LOGGER.info("No echo for %s via %s, retrying via %s", key, primary.name, fallback.name)
                    self.fallback_sends += 1
                    await self._send_via(fallback, key, value)
        finally:
            if self._echo.get(key, (None, None))[1] is fut:
                del self._echo[key]

    async def command(self, key: str, value: Any) -> None:
        """Fire a one-shot command that the device does not echo back as state (a reset leaves
        the percentages where they were), so there is no echo to wait for. A command the active channel
        cannot carry (``expendables`` over UDP) goes through the other one."""
        primary = self._active
        if primary is None:
            raise NotAvailable
        try:
            await self._send_via(primary, key, value)
        except ChannelError:
            if not (fallback := self._fallback_for(primary)):
                raise
            self.fallback_sends += 1
            await self._send_via(fallback, key, value)

    def _fallback_for(self, channel: Channel) -> Channel | None:
        if self.mode is not ConnMode.AUTO:
            return None
        other = self.cloud if channel is self.local else self.local
        return other if other is not None and other.available else None

    @staticmethod
    async def _send_via(channel: Channel, key: str, value: Any) -> None:
        _LOGGER.debug("Send %s=%r via %s", key, value, channel.name)
        await channel.send(key, value)

    def _on_update(self, channel: Channel, changes: dict[str, Any]) -> None:
        active = self._active
        if channel is not active:
            # A live mode report can confirm a fallback write even with local still active.
            known = active.snapshot if active is not None else {}
            waiting = p.MODE in self._echo or (self._mode_retry is not None and not self._mode_retry.done())
            changes = {
                k: v
                for k, v in changes.items()
                if k not in known or (k == p.MODE and waiting and channel.stamps[k] > 0)
            }
        if changed := self._merge(changes, channel):
            self._notify(changed)

    def _on_channel_state(self, channel: Channel) -> None:
        previous = self._active
        self._reselect()
        if channel is self.cloud and self._active is previous:
            self._notify({CLOUD_CONNECTION_KEY})

    def _reselect(self) -> None:
        new = next((c for c in self.channels if c.available), None)
        if new is self._active:
            return
        _LOGGER.debug("Active channel: %s -> %s", self._active and self._active.name, new and new.name)
        self._active = new
        changed = {CONNECTION_KEY}
        if new is not None:
            changed |= self._merge(new.snapshot, new)
        self._notify(changed)

    def _merge(self, changes: dict[str, Any], channel: Channel) -> set[str]:
        changed = set()
        for key, value in changes.items():
            # Retained MQTT messages can arrive before or after a channel switch.
            stamp = channel.stamps[key]
            if stamp < self._stamps.get(key, 0.0):
                continue
            self._stamps[key] = stamp
            if self.state.get(key, _MISSING) == value:
                continue
            changed.add(key)
            self.state[key] = value
            if key == p.MODE:
                # React to the transition itself: the mode can change back between retry ticks.
                if stamp > 0:
                    self._end_mode_request()
                if value != p.Mode.OFF:
                    self.last_on_mode = value
            elif (pending := self._echo.get(key)) and pending[0] == value:
                self._finish_echo(key)
        return changed

    def _notify(self, changed: set[str]) -> None:
        for listener in list(self._listeners):
            try:
                listener(changed)
            except Exception:
                _LOGGER.exception("Listener failed")

    def diagnostics(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "active": self._active.name if self._active else None,
            "fallback_sends": self.fallback_sends,
            "last_on_mode": self.last_on_mode,
            "mode_retries": self.mode_retries,
            "channels": {c.name: c.diagnostics() for c in self.channels},
        }


_MISSING = object()
