"""Auto / Local / Cloud selection and fallback, on fake channels."""

import asyncio

import pytest

from rc.api import params as p
from rc.api import router as r
from rc.api.channel import Channel, ChannelError


class FakeChannel(Channel):
    def __init__(self, name: str, *, echo: bool = True) -> None:
        super().__init__()
        self.name = name
        self.up = False
        self.echo = echo
        self.fail_send = False
        self.sent: list[tuple[str, object]] = []

    @property
    def available(self) -> bool:
        return self.up

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def send(self, key, value):
        if self.fail_send or not self.up:
            raise ChannelError("down")
        self.sent.append((key, value))
        if self.echo:
            asyncio.get_running_loop().call_soon(self._emit, {key: value})

    def set_up(self, up: bool) -> None:
        self.up = up
        self._emit_state()

    def push(self, **changes) -> None:
        self._emit({k.replace("__", "/"): v for k, v in changes.items()})


@pytest.fixture
def chans():
    return FakeChannel("local"), FakeChannel("cloud")


@pytest.fixture(autouse=True)
def fast_echo(monkeypatch):
    monkeypatch.setattr(r, "ECHO_TIMEOUT", 0.05)


async def make(mode, local, cloud):
    b = r.Breezer(mode, local, cloud)
    await b.start()
    return b


async def test_auto_prefers_local_and_falls_back(chans):
    local, cloud = chans
    b = await make(r.ConnMode.AUTO, local, cloud)
    events = []
    b.add_listener(events.append)
    assert not b.available

    cloud.push(mode=1, speed=2)
    cloud.set_up(True)
    assert b.active is cloud and b.state[p.SPEED] == 2

    local.push(mode=1, speed=3)  # local is not active yet and cloud already knows speed: ignored
    assert b.state[p.SPEED] == 2
    local.set_up(True)
    assert b.active is local and b.state[p.SPEED] == 3
    assert r.CONNECTION_KEY in events[-1]

    local.set_up(False)
    # The cloud's speed 2 is older than local's 3: the switch must not present it as current.
    assert b.active is cloud and b.state[p.SPEED] == 3
    cloud.push(speed=2)  # new live report, even though the cloud snapshot already says 2
    assert b.state[p.SPEED] == 2


async def test_repeated_local_report_advances_freshness_without_notifying(chans):
    local, cloud = chans
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    cloud.set_up(True)
    local.push(speed=8)
    cloud.push(speed=2)
    seen = []
    b.add_listener(seen.append)
    local.push(speed=8)
    assert seen == []
    local.set_up(False)
    assert b.state[p.SPEED] == 8
    assert seen == [{r.CONNECTION_KEY}]


@pytest.mark.parametrize("online_first", [False, True])
async def test_cloud_reconnect_retained_snapshot_only_fills_gaps(chans, online_first):
    local, cloud = chans
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    local.push(speed=8)
    local.set_up(False)
    if online_first:
        cloud.set_up(True)
    cloud._emit({p.SPEED: 2, p.RSSI: -40}, stamp=0.0)
    if not online_first:
        cloud.set_up(True)
    assert b.state[p.SPEED] == 8
    assert b.state[p.RSSI] == -40
    cloud.push(speed=2)
    assert b.state[p.SPEED] == 2


async def test_fallback_keeps_the_newer_state_the_dying_channel_reported(chans):
    # Seen live: an automation put the breezer on manual/8 over local; at its restore the local session
    # dropped, the cloud's older "auto, speed 2" was shown as current, the restore saw nothing to change,
    # and the breezer ran on speed 8 for 40 minutes.
    local, cloud = chans
    b = await make(r.ConnMode.AUTO, local, cloud)
    cloud.push(mode=2, speed=2)
    cloud.set_up(True)
    local.set_up(True)
    local.push(mode=1, speed=8)
    assert b.active is local and (b.state[p.MODE], b.state[p.SPEED]) == (1, 8)
    local.set_up(False)
    assert b.active is cloud
    assert (b.state[p.MODE], b.state[p.SPEED]) == (1, 8)


async def test_switch_takes_what_the_new_channel_heard_later(chans):
    local, cloud = chans
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.push(mode=1, speed=3)
    local.set_up(True)
    cloud.set_up(True)
    cloud.push(speed=5, diag__rssi=-40)  # heard while local was active: only the cloud-only key is taken
    assert b.state[p.SPEED] == 3
    local.set_up(False)
    assert b.state[p.SPEED] == 5  # newer than local's 3, so it is the device's latest word


async def test_retained_value_fills_a_gap_but_never_beats_a_live_one(chans):
    local, cloud = chans
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.push(mode=1)
    local.set_up(True)
    cloud._emit({p.MODE: 2, p.SPEED: 2}, stamp=0.0)  # retained: age unknown
    cloud.set_up(True)
    local.set_up(False)
    assert b.state[p.MODE] == 1 and b.state[p.SPEED] == 2


async def test_cloud_only_keys_fill_in_while_local_active(chans):
    local, cloud = chans
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.push(mode=1)
    local.set_up(True)
    cloud.set_up(True)
    cloud.push(mode=0, diag__rssi=-40)
    assert b.state[p.MODE] == 1  # active channel wins
    assert b.state[p.RSSI] == -40  # local never reports it


async def test_local_mode_never_uses_cloud(chans):
    local, cloud = chans
    b = await make(r.ConnMode.LOCAL, local, cloud)
    cloud.set_up(True)
    assert b.cloud is None and not b.available
    with pytest.raises(r.NotAvailable):
        await b.send(p.MODE, 1)


async def test_send_goes_through_active(chans):
    local, cloud = chans
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    cloud.set_up(True)
    await b.send(p.SPEED, 5)
    assert local.sent == [(p.SPEED, 5)] and cloud.sent == []
    await asyncio.sleep(0)
    assert b.state[p.SPEED] == 5


async def test_auto_retries_via_cloud_when_no_echo(chans):
    local, cloud = chans
    local.echo = False
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    cloud.set_up(True)
    await b.send(p.MODE, 4)
    assert local.sent == [(p.MODE, 4)]
    assert cloud.sent == [(p.MODE, 4)]
    assert b.fallback_sends == 1
    await b.stop()  # a mode never echoed is retried in the background


async def test_auto_uses_cloud_when_local_send_raises(chans):
    local, cloud = chans
    local.fail_send = True
    local.up = True
    b = await make(r.ConnMode.AUTO, local, cloud)
    cloud.set_up(True)
    await b.send(p.MODE, 3)
    assert cloud.sent == [(p.MODE, 3)]
    await b.stop()


async def test_command_the_active_channel_cannot_carry_goes_through_the_other(chans):
    # A filter reset is cloud-only: over UDP the local channel raises, and the command must still go out.
    local, cloud = chans
    local.fail_send = True
    local.up = True
    b = await make(r.ConnMode.AUTO, local, cloud)
    cloud.set_up(True)
    await b.command(p.EXPENDABLES, [0, 100])
    assert cloud.sent == [(p.EXPENDABLES, [0, 100])]
    assert b.fallback_sends == 1


async def test_command_in_strict_local_does_not_fall_back(chans):
    local, cloud = chans
    local.fail_send = True
    b = await make(r.ConnMode.LOCAL, local, cloud)
    local.set_up(True)
    with pytest.raises(ChannelError):
        await b.command(p.EXPENDABLES, [0, 100])


async def test_strict_mode_does_not_retry(chans):
    local, cloud = chans
    local.echo = False
    b = await make(r.ConnMode.LOCAL, local, cloud)
    local.set_up(True)
    await b.send(p.MODE, 4)
    assert local.sent == [(p.MODE, 4)] and cloud.sent == []  # never through the other channel
    await b.stop()


async def test_remembers_last_on_mode(chans):
    local, cloud = chans
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    local.push(mode=3)
    local.push(mode=0)
    assert b.last_on_mode == p.Mode.NIGHT


async def test_listener_gets_only_changed_keys(chans):
    local, cloud = chans
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    seen = []
    b.add_listener(seen.append)
    local.push(mode=1, speed=2)
    local.push(mode=1, speed=2, time=10)
    assert seen == [{p.MODE, p.SPEED}, {p.TURBO_TIME}]


# --- a mode the device ignores right after a power change ------------------------------------


class DeafFor(FakeChannel):
    """Ignores the first `deaf` mode writes, as the ASP-200S does for 15–25 s after an off."""

    def __init__(self, name: str, deaf: int) -> None:
        super().__init__(name)
        self.deaf = deaf

    async def send(self, key, value):
        if key == p.MODE and self.deaf > 0:
            if self.fail_send or not self.up:
                raise ChannelError("down")
            self.deaf -= 1
            self.sent.append((key, value))
            return
        await super().send(key, value)


@pytest.fixture
def fast_retry(monkeypatch):
    monkeypatch.setattr(r, "MODE_RETRY_EVERY", 0.02)
    monkeypatch.setattr(r, "MODE_RETRY_FOR", 0.5)


async def _settle(b, seconds=0.3):
    await asyncio.sleep(seconds)


async def test_a_mode_the_device_ignored_is_sent_again_until_taken(fast_retry):
    local, cloud = DeafFor("local", deaf=4), DeafFor("cloud", deaf=4)
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.push(mode=0)
    local.set_up(True)
    cloud.set_up(True)
    await b.send(p.MODE, 2)  # local and the cloud fallback both ignored
    assert b.state[p.MODE] == 0
    await _settle(b)
    assert b.state[p.MODE] == 2 and b.mode_retries >= 1
    sent = len(local.sent)
    await _settle(b)
    assert len(local.sent) == sent, "taken: no more sends"


async def test_a_newer_mode_write_ends_the_older_retry(fast_retry):
    local = DeafFor("local", deaf=100)
    b = await make(r.ConnMode.LOCAL, local, None)
    local.push(mode=0)
    local.set_up(True)
    await b.send(p.MODE, 2)
    await asyncio.sleep(0.05)
    local.deaf = 0
    await b.send(p.MODE, 0)  # off again: the retry of 2 must not switch it back on
    k = len(local.sent)
    await _settle(b)
    assert b.state[p.MODE] == 0
    assert (p.MODE, 2) not in local.sent[k - 1 :]


async def test_the_retry_stops_when_the_device_changes_mode_itself(fast_retry):
    local = DeafFor("local", deaf=100)
    b = await make(r.ConnMode.LOCAL, local, None)
    local.push(mode=0)
    local.set_up(True)
    await b.send(p.MODE, 2)
    local.push(mode=1)  # a person on the device or in the Hommyn app
    await asyncio.sleep(0.05)
    n = len(local.sent)
    await _settle(b)
    assert len(local.sent) == n and b.state[p.MODE] == 1


async def test_the_retry_gives_up_after_its_window(fast_retry):
    local = DeafFor("local", deaf=1000)
    b = await make(r.ConnMode.LOCAL, local, None)
    local.push(mode=0)
    local.set_up(True)
    await b.send(p.MODE, 2)
    await asyncio.sleep(0.8)
    n = len(local.sent)
    await asyncio.sleep(0.2)
    assert len(local.sent) == n and b.state[p.MODE] == 0


async def test_other_keys_are_not_retried(fast_retry):
    local = FakeChannel("local", echo=False)
    b = await make(r.ConnMode.LOCAL, local, None)
    local.push(mode=1, speed=1)
    local.set_up(True)
    await b.send(p.SPEED, 3)
    await _settle(b)
    assert local.sent == [(p.SPEED, 3)]


async def test_stop_cancels_a_running_retry(fast_retry):
    local = DeafFor("local", deaf=1000)
    b = await make(r.ConnMode.LOCAL, local, None)
    local.push(mode=0)
    local.set_up(True)
    await b.send(p.MODE, 2)
    await b.stop()
    n = len(local.sent)
    await _settle(b)
    assert len(local.sent) == n


@pytest.mark.parametrize("reported", [1, 2])
async def test_mode_change_then_off_between_ticks_cancels_retry(fast_retry, reported):
    local = FakeChannel("local", echo=False)
    b = await make(r.ConnMode.LOCAL, local, None)
    local.set_up(True)
    local.push(mode=0)
    await b.send(p.MODE, 2)
    local.push(mode=reported)  # user chose manual, or auto was accepted
    local.push(mode=0)  # off again before the first retry
    await asyncio.sleep(0.06)
    await b.stop()
    assert local.sent == [(p.MODE, 2)]


async def test_speed_command_supersedes_ignored_night_mode(fast_retry):
    local = DeafFor("local", deaf=1)
    b = await make(r.ConnMode.LOCAL, local, None)
    local.set_up(True)
    local.push(mode=1, speed=1)
    await b.send(p.MODE, 3)
    await b.send(p.SPEED, 4)
    await asyncio.sleep(0.06)
    await b.stop()
    assert local.sent == [(p.MODE, 3), (p.SPEED, 4)]
    assert b.state[p.MODE] == 1


async def test_fallback_echo_cancels_retries_even_while_local_is_active(chans, fast_retry):
    local, cloud = chans
    local.echo = False
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    cloud.set_up(True)
    local.push(mode=0)
    cloud.push(mode=2)  # the fallback echo will repeat the cloud's last value
    await b.send(p.MODE, 2)
    await asyncio.sleep(0.06)
    await b.stop()
    assert cloud.sent == [(p.MODE, 2)]
    assert local.sent == [(p.MODE, 2)]
    assert b.state[p.MODE] == 2


@pytest.mark.parametrize("fail", [False, True])
@pytest.mark.parametrize("older_key", [p.MODE, p.SPEED])
async def test_off_supersedes_mode_or_speed_during_send_or_echo_wait(chans, fail, older_key):
    local, cloud = chans
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    cloud.set_up(True)
    local.push(mode=0)
    release = asyncio.Event()
    started = asyncio.Event()

    async def send(key, value):
        if value == 2:
            started.set()
            await release.wait()
            if fail:
                raise ChannelError("down")

    local.send = send
    older = asyncio.create_task(b.send(older_key, 2))
    await started.wait()
    if not fail:
        release.set()
        await asyncio.sleep(0)  # the older send is waiting for its echo
    await b.send(p.MODE, 0)
    release.set()
    await older
    await b.stop()
    assert not cloud.sent


async def test_stop_during_send_cannot_start_retries(chans, fast_retry):
    _, cloud = chans
    b = await make(r.ConnMode.CLOUD, None, cloud)
    cloud.set_up(True)
    cloud.push(mode=0)
    started = asyncio.Event()
    release = asyncio.Event()

    async def publish(key, value):
        started.set()
        await release.wait()

    cloud.send = publish
    pending = asyncio.create_task(b.send(p.MODE, 1))
    await started.wait()
    await b.stop()
    release.set()
    await pending
    await asyncio.sleep(0.06)
    assert b.mode_retries == 0


async def test_retry_cannot_send_after_deadline(fast_retry, monkeypatch):
    monkeypatch.setattr(r, "MODE_RETRY_FOR", 0.01)  # expires while waiting for the first retry
    local = FakeChannel("local", echo=False)
    b = await make(r.ConnMode.LOCAL, local, None)
    local.set_up(True)
    local.push(mode=0)
    await b.send(p.MODE, 1)
    await asyncio.sleep(0.06)
    await b.stop()
    assert local.sent == [(p.MODE, 1)]


async def test_echo_timeout_cannot_extend_mode_deadline(chans, fast_retry, monkeypatch):
    monkeypatch.setattr(r, "MODE_RETRY_FOR", 0.01)  # less than the 50 ms echo timeout
    local, cloud = chans
    local.echo = False
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    cloud.set_up(True)
    local.push(mode=0)
    await b.send(p.MODE, 1)
    await b.stop()
    assert not cloud.sent


@pytest.mark.parametrize("cached", [p.Mode.AUTO, p.Mode.OFF])
async def test_pre_command_snapshot_cannot_cancel_off_on_failover(chans, cached):
    local, cloud = chans
    local.echo = False
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    cloud.set_up(True)
    local.push(mode=p.Mode.MANUAL)
    cloud.push(mode=cached)
    pending = asyncio.create_task(b.send(p.MODE, p.Mode.OFF))
    await asyncio.sleep(0)
    assert local.sent == [(p.MODE, p.Mode.OFF)]
    local.set_up(False)
    await pending
    await b.stop()
    assert cloud.sent == [(p.MODE, p.Mode.OFF)]


@pytest.mark.parametrize("via_cloud", [False, True])
async def test_external_preset_cancels_pending_speed_fallback(chans, via_cloud):
    local, cloud = chans
    local.echo = False
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    cloud.set_up(True)
    local.push(mode=p.Mode.MANUAL, speed=1)
    pending = asyncio.create_task(b.send(p.SPEED, 4))
    await asyncio.sleep(0)
    (cloud if via_cloud else local).push(mode=p.Mode.AUTO, speed=3)
    await pending
    assert not cloud.sent
    assert b.state[p.MODE] == p.Mode.AUTO


async def test_switch_to_manual_does_not_confirm_the_requested_speed(chans):
    local, cloud = chans
    local.echo = False
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    cloud.set_up(True)
    local.push(mode=p.Mode.AUTO, speed=1)
    pending = asyncio.create_task(b.send(p.SPEED, 4))
    await asyncio.sleep(0)
    local.push(mode=p.Mode.MANUAL)
    await pending
    assert cloud.sent == [(p.SPEED, 4)]


async def test_live_cloud_speed_echo_updates_state_without_sending_twice(chans):
    local, cloud = chans
    local.echo = False
    b = await make(r.ConnMode.AUTO, local, cloud)
    local.set_up(True)
    cloud.set_up(True)
    local.push(mode=p.Mode.MANUAL, speed=1)
    pending = asyncio.create_task(b.send(p.SPEED, 4))
    await asyncio.sleep(0)
    cloud.push(speed=4)
    await pending
    assert not cloud.sent
    assert b.state[p.SPEED] == 4


@pytest.mark.parametrize("retained_first", [False, True])
async def test_only_live_mode_report_confirms_a_write(chans, fast_retry, retained_first):
    _, cloud = chans
    cloud.echo = False
    b = await make(r.ConnMode.CLOUD, None, cloud)
    cloud.set_up(True)
    if retained_first:
        cloud._emit({p.MODE: p.Mode.MANUAL}, stamp=0.0)
    await b.send(p.MODE, p.Mode.MANUAL)
    if not retained_first:
        cloud._emit({p.MODE: p.Mode.MANUAL}, stamp=0.0)
    await asyncio.sleep(0.06)
    retries = b.mode_retries
    cloud.push(mode=p.Mode.MANUAL)  # same value, but now received live
    await asyncio.sleep(0.06)
    await b.stop()
    assert retries > 0
    assert b.mode_retries == retries
