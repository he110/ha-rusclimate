"""Channel selection: Auto / Local / Cloud. No Home Assistant imports.

Auto prefers local and falls back to cloud; the idea comes from XiaoMi/ha_xiaomi_home (per-channel
online registry, device available if any channel is) and AlexxIT/YandexStation (drop to cloud the
moment the local session dies, return when it is back).

State rule: the active channel is the source of truth. A key the active channel never reports
(cloud-only diagnostics such as RSSI latency) may still come from the other channel. On a switch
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
        self._mode_gen = 0  # bumped by every mode write: a newer one ends an older one's retries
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
        if self._mode_retry is not None:
            self._mode_retry.cancel()
            self._mode_retry = None
        for channel in self.channels:
            await channel.stop()
        for _, fut in self._echo.values():
            fut.cancel()
        self._echo.clear()

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    async def send(self, key: str, value: Any) -> None:
        """Write one parameter. In Auto, a write the device does not echo back within
        ECHO_TIMEOUT is retried once through the other channel. A mode the device has not taken
        by then is sent again in the background (MODE_RETRY_EVERY, up to MODE_RETRY_FOR)."""
        if key != p.MODE:
            await self._send_once(key, value)
            return
        self._mode_gen += 1
        gen = self._mode_gen
        if self._mode_retry is not None:
            self._mode_retry.cancel()
            self._mode_retry = None
        before = self.state.get(p.MODE)
        await self._send_once(key, value)
        if self.state.get(p.MODE) != value and gen == self._mode_gen:
            self._mode_retry = asyncio.get_running_loop().create_task(self._retry_mode(value, gen, before))

    async def _retry_mode(self, value: Any, gen: int, before: Any) -> None:
        """Send the mode again until the device takes it. Stops at once if another mode write comes, or if the
        device reports a mode other than the one it had (a person on the device or in the Hommyn app)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + MODE_RETRY_FOR
        while loop.time() < deadline:
            await asyncio.sleep(MODE_RETRY_EVERY)
            if gen != self._mode_gen:
                return
            now = self.state.get(p.MODE)
            if now == value:
                return
            if now != before:
                _LOGGER.info("Mode %r not retried: the device went to %r meanwhile", value, now)
                return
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

    async def _send_once(self, key: str, value: Any) -> None:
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
                if not (fallback := self._fallback_for(primary)):
                    raise
                self.fallback_sends += 1
                await self._send_via(fallback, key, value)
                return
            if self.mode is not ConnMode.AUTO:
                return
            try:
                await asyncio.wait_for(asyncio.shield(fut), ECHO_TIMEOUT)
            except TimeoutError:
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
            # Only fill in keys the active channel does not know about.
            known = active.snapshot if active is not None else {}
            changes = {k: v for k, v in changes.items() if k not in known}
        self._apply(changes, channel)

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
            newer = {
                k: v for k, v in new.snapshot.items() if new.stamps.get(k, 0.0) > self._stamps.get(k, -1.0)
            }
            changed |= self._merge(newer, new)
        self._notify(changed)

    def _apply(self, changes: dict[str, Any], channel: Channel) -> None:
        if changed := self._merge(changes, channel):
            self._notify(changed)

    def _merge(self, changes: dict[str, Any], channel: Channel) -> set[str]:
        for key in changes:
            self._stamps[key] = channel.stamps.get(key, 0.0)
        changed = {k for k, v in changes.items() if self.state.get(k, _MISSING) != v}
        for key in changed:
            value = changes[key]
            self.state[key] = value
            if key == p.MODE and value != p.Mode.OFF:
                self.last_on_mode = value
            if (pending := self._echo.get(key)) and pending[0] == value and not pending[1].done():
                pending[1].set_result(None)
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
