import pytest
from pysyncleo.commands import UdpCommand
from pysyncleo.models import DiagnosticStatus

from rc.api import local
from rc.api import params as p
from rc.api.channel import ChannelError


def cmd(hex_payload: str) -> UdpCommand:
    return UdpCommand.from_bytes(bytes.fromhex(hex_payload))


def test_decode_frames_seen_live():
    assert local.decode_udp(cmd("0103")) == {p.MODE: 3}
    assert local.decode_udp(cmd("0f08")) == {p.SPEED: 8}
    assert local.decode_udp(cmd("0b0400")) == {p.MELODY: 4}
    assert local.decode_udp(cmd("0901")) == {p.BUTTON_SOUND: True}
    assert local.decode_udp(cmd("034c040000")) == {p.TURBO_TIME: 1100}
    assert local.decode_udp(cmd("22" + "4c00")) == {p.EXPENDABLES: [76]}
    # program data: first byte is the block number
    assert local.decode_udp(cmd("42000100")) == {p.PROGRAM_DATA_0: b"\x01\x00"}
    assert local.decode_udp(cmd("4201000000")) == {p.PROGRAM_DATA_1: b"\x00\x00\x00"}


def test_decode_rssi_is_signed():
    diag = UdpCommand.from_bytes(bytes([0x88]))  # any DIAGNOSTIC-typed command
    diag.value = DiagnosticStatus(rssi=220)
    from pysyncleo.enums import UdpCommandType

    diag.command_type = UdpCommandType.DIAGNOSTIC
    assert local.decode_udp(diag) == {p.RSSI: -36}


def test_encode_round_trips_through_decode():
    for key, value in [
        (p.MODE, 5),
        (p.SPEED, 7),
        (p.TARGET_TEMPERATURE, 15.0),
        (p.MELODY, 2),
        (p.BUTTON_SOUND, False),
        (p.BACKLIGHT_AUTO_OFF, True),
        (p.PROGRAM_DATA_1, b"\x00\x02\x00"),
    ]:
        command = local.encode_udp(key, value)
        wire = bytes([command.command_type.value]) + command.serialize()
        assert local.decode_udp(UdpCommand.from_bytes(wire)) == {key: value}


# ASP-200S (type 59), module firmware 1.21: frames of the state dump read live, cross-checked against the
# cloud state (damper open = 0, closed = 1, as cloud "true" is closed).
def test_decode_asp200_frames_seen_live():
    assert local.decode_udp(cmd("200400")) == {p.PM25: 4}
    assert local.decode_udp(cmd("1800")) == {p.IONIZER: False}
    assert local.decode_udp(cmd("2100")) == {p.UV_LAMP: False}
    assert local.decode_udp(cmd("2600")) == {p.DAMPER: False}
    assert local.decode_udp(cmd("2601")) == {p.DAMPER: True}
    assert local.decode_udp(cmd("22" + "5b00" + "5000")) == {p.EXPENDABLES: [91, 80]}


def test_asp200_switches_round_trip():
    for key in (p.IONIZER, p.UV_LAMP, p.DAMPER):
        for value in (True, False):
            command = local.encode_udp(key, value)
            wire = bytes([command.command_type.value]) + command.serialize()
            assert local.decode_udp(UdpCommand.from_bytes(wire)) == {key: value}


def test_expendables_reset_is_not_sent_over_udp():
    # The cloud command's slots run opposite to the state list; the UDP order is unproven, so a reset must
    # go through the cloud (Breezer.command falls back on this error).
    with pytest.raises(ChannelError):
        local.encode_udp(p.EXPENDABLES, [0, 100])


def test_firmware_comes_from_the_handshake_not_mdns():
    # An ASP-200S advertises firmware=0.9 over mDNS while its handshake says 1.21.
    ch = local.LocalChannel("aabbccddeeff", "00" * 16, local.UdpHub(), lambda: 180)
    ch.update_endpoint("192.0.2.1", 41122, {"firmware": "0.9", "protocol": "2"})
    assert p.FIRMWARE not in ch.snapshot
    handshake = UdpCommand.from_bytes(bytes([0x00, 2, 0, 1, 21, 1]) + b"\x00" * 16)
    ch._on_frame(b"", handshake)
    assert ch.snapshot[p.FIRMWARE] == "1.21"


def test_a_dropped_session_takes_its_snapshot_with_it():
    # The next session's dump must reach the router in full; a value equal to the old session's would
    # otherwise be swallowed as "no change" and the router would keep whatever it held meanwhile.
    from pysyncleo.enums import ConnectionState

    ch = local.LocalChannel("aabbccddeeff", "00" * 16, local.UdpHub(), lambda: 180)
    seen = []
    ch.bind(lambda _c, changes: seen.append(changes), lambda _c: None)
    ch._emit({p.MODE: 1, p.SPEED: 8})
    ch._on_conn_state(ConnectionState.DISCONNECTED)
    assert ch.snapshot == {} and ch.stamps == {}
    ch._emit({p.MODE: 1, p.SPEED: 8})
    assert seen[-1] == {p.MODE: 1, p.SPEED: 8}
