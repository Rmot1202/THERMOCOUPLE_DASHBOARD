"""Regression tests for the MCC hardware wrapper."""

import builtins
import importlib
import sys
import types

import pytest


def _reload_hardware_with_fake_mcculw(monkeypatch, include_ul=True, t_in_impl=None):
    """Reload the hardware module with a controlled fake MCC package."""

    fake_mcculw = types.ModuleType("mcculw")
    fake_enums = types.SimpleNamespace(TempScale=types.SimpleNamespace(CELSIUS="CELSIUS"))
    fake_mcculw.enums = fake_enums
    fake_mcculw.__path__ = []

    if include_ul:
        class FakeUL:
            """Minimal stand-in for the MCC UL temperature API."""

            def __init__(self, t_in_impl):
                """Store the channel read implementation."""

                self._t_in_impl = t_in_impl

            def t_in(self, board_num, channel, scale):
                """Return or compute a fake thermocouple reading."""

                if callable(self._t_in_impl):
                    return self._t_in_impl(board_num, channel, scale)
                return self._t_in_impl

        fake_ul_module = types.ModuleType("mcculw.ul")
        fake_ul_module.t_in = FakeUL(t_in_impl).t_in
        fake_mcculw.ul = fake_ul_module
        monkeypatch.setitem(sys.modules, "mcculw.ul", fake_ul_module)
    else:
        original_import = builtins.__import__

        def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
            """Raise the same import error as a missing MCC UL module."""

            if name == "mcculw" and "ul" in fromlist:
                raise ImportError("No module named 'mcculw.ul'")
            return original_import(name, globals, locals, fromlist, level)

        monkeypatch.setattr(builtins, "__import__", fake_import)

    monkeypatch.setitem(sys.modules, "mcculw", fake_mcculw)
    monkeypatch.setitem(sys.modules, "mcculw.enums", fake_enums)

    if "appilcation.hardware" in sys.modules:
        del sys.modules["appilcation.hardware"]
    import appilcation.hardware as hardware

    return importlib.reload(hardware)


def _reload_hardware_with_fake_uldaq(monkeypatch, descriptor_impl=None):
    """Reload the hardware module with a controlled fake uldaq package."""

    fake_uldaq = types.ModuleType("uldaq")
    fake_uldaq.TempScale = types.SimpleNamespace(CELSIUS="CELSIUS")
    fake_uldaq.TcType = types.SimpleNamespace(R="R")
    fake_uldaq.AiChanType = types.SimpleNamespace(TC="TC")
    fake_uldaq.ULException = RuntimeError

    def get_net_daq_device_descriptor(*args, **kwargs):
        if descriptor_impl:
            return descriptor_impl(*args, **kwargs)
        raise AssertionError("uldaq descriptor lookup should not be called")

    fake_uldaq.get_net_daq_device_descriptor = get_net_daq_device_descriptor
    monkeypatch.setitem(sys.modules, "uldaq", fake_uldaq)

    if "appilcation.hardware" in sys.modules:
        del sys.modules["appilcation.hardware"]
    import appilcation.hardware as hardware

    return importlib.reload(hardware)


def test_connect_reports_failure_when_library_missing(monkeypatch):
    """A missing MCC library should report that hardware is unavailable."""

    hardware = _reload_hardware_with_fake_mcculw(monkeypatch, include_ul=False)

    device = hardware.MCCThermocouple(device_ip="192.168.1.100")

    assert device.ul is None
    assert device.connect() is False
    assert device.connected is False
    assert "not available" in device.last_error.lower()


def test_connect_succeeds_with_fake_mcculw(monkeypatch):
    """A fake MCC library should allow a successful connection."""

    hardware = _reload_hardware_with_fake_mcculw(monkeypatch, include_ul=True, t_in_impl=20.0)

    device = hardware.MCCThermocouple(device_ip="192.168.1.101")
    assert device.connect() is True
    assert device.connected is True
    assert device.last_error is None


def test_read_channels_returns_real_values_and_accepts_negative(monkeypatch):
    """Hardware reads should preserve real channel values, including negatives."""

    def fake_t_in(board, channel, scale):
        """Return deterministic fake temperatures per channel."""

        return -10.5 if channel == 0 else float(channel * 2)

    hardware = _reload_hardware_with_fake_mcculw(monkeypatch, include_ul=True, t_in_impl=fake_t_in)
    device = hardware.MCCThermocouple()
    device.connect()

    temperatures = device.read_channels([0, 1, 2])

    assert temperatures == [-10.5, 2.0, 4.0]
    assert device.last_error is None


def test_read_channels_returns_none_on_all_errors(monkeypatch):
    """All channel read failures should return blanks instead of fake data."""

    def failing_t_in(board, channel, scale):
        """Raise a hardware-like error for every channel read."""

        raise RuntimeError(f"hardware failure on channel {channel}")

    hardware = _reload_hardware_with_fake_mcculw(monkeypatch, include_ul=True, t_in_impl=failing_t_in)
    device = hardware.MCCThermocouple()
    device.connect()

    temps = device.read_channels([0, 1, 2])

    assert temps == [None, None, None]
    assert device.connected is False
    assert "all hardware channel reads failed" in device.last_error.lower()


def test_disconnect_clears_connection(monkeypatch):
    """Disconnecting should clear the connection."""

    hardware = _reload_hardware_with_fake_mcculw(monkeypatch, include_ul=True, t_in_impl=20.0)
    device = hardware.MCCThermocouple()
    device.connect()

    assert device.disconnect() is True
    assert device.connected is False


def test_connect_uses_vendor_descriptor_without_raw_socket_probe(monkeypatch):
    """Connection should follow the same direct uldaq path as t_in.py."""

    descriptor_calls = []

    def fail_descriptor_lookup(*args):
        descriptor_calls.append(args)
        raise TimeoutError("DAQ unavailable")

    hardware = _reload_hardware_with_fake_uldaq(
        monkeypatch,
        descriptor_impl=fail_descriptor_lookup,
    )
    device = hardware.MCCThermocouple(
        device_ip="169.254.69.179",
        interface_name="eth0",
        port=54211,
    )

    assert device.connect() is False
    assert descriptor_calls == [("169.254.69.179", 54211, "eth0", 1.0)]
    assert device.connected is False
    assert "could not connect" in device.last_error.lower()


def test_transport_read_failure_discards_connection_for_reconnect(monkeypatch):
    """A stale network handle should be released so the next poll can reconnect."""

    hardware = _reload_hardware_with_fake_uldaq(monkeypatch)
    hardware.ul.ULError = types.SimpleNamespace(
        OPEN_CONNECTION=85,
        NET_CONNECTION_FAILED=98,
        NET_TIMEOUT=103,
        DATA_SOCKET_CONNECTION_FAILED=104,
    )

    class FakeTransportError(RuntimeError):
        def __init__(self, message):
            super().__init__(message)
            self.error_code = hardware.ul.ULError.NET_TIMEOUT

    class FakeDevice:
        def __init__(self):
            self.disconnected = False
            self.released = False

        def is_connected(self):
            return True

        def disconnect(self):
            self.disconnected = True

        def release(self):
            self.released = True

    def fail_read(channel, scale):
        raise FakeTransportError("DAQ read timed out")

    daq_device = FakeDevice()
    device = hardware.MCCThermocouple()
    device.connected = True
    device.device = daq_device
    device.ai_device = types.SimpleNamespace(t_in=fail_read)

    assert device.read_channels([0]) == [None]
    assert device.connected is False
    assert device.device is None
    assert device.ai_device is None
    assert daq_device.disconnected is True
    assert daq_device.released is True


def test_repeated_open_connection_failures_discard_stale_handle(monkeypatch):
    """Repeated open-input failures should eventually allow DAQ reconnection."""

    hardware = _reload_hardware_with_fake_uldaq(monkeypatch)
    hardware.ul.ULError = types.SimpleNamespace(OPEN_CONNECTION=85)

    class FakeOpenConnectionError(RuntimeError):
        error_code = hardware.ul.ULError.OPEN_CONNECTION

    class FakeDevice:
        def __init__(self):
            self.disconnected = False
            self.released = False

        def is_connected(self):
            return True

        def disconnect(self):
            self.disconnected = True

        def release(self):
            self.released = True

    daq_device = FakeDevice()

    def fail_read(channel, scale):
        raise FakeOpenConnectionError("open thermocouple")

    device = hardware.MCCThermocouple()
    device.connected = True
    device.device = daq_device
    device.ai_device = types.SimpleNamespace(t_in=fail_read)

    assert device.read_channels([0, 1, 2]) == [None, None, None]
    assert device.connected is True
    assert daq_device.released is False
    assert device.read_channels([0, 1, 2]) == [None, None, None]
    assert device.connected is True
    assert device.read_channels([0, 1, 2]) == [None, None, None]
    assert device.connected is False
    assert daq_device.disconnected is True
    assert daq_device.released is True

    reconnect_calls = []

    def reconnect():
        reconnect_calls.append(True)
        device.connected = True
        device.device = object()
        device.ai_device = types.SimpleNamespace(t_in=lambda _channel, _scale: 25.0)
        return True

    monkeypatch.setattr(device, "connect", reconnect)
    assert device.read_channels([2]) == [25.0]
    assert reconnect_calls == [True]


def test_unclassified_all_channel_failure_discards_stale_connection(monkeypatch):
    """An unclassified driver failure must not leave a dead DAQ marked connected."""

    hardware = _reload_hardware_with_fake_uldaq(monkeypatch)

    class FakeDevice:
        def __init__(self):
            self.disconnected = False
            self.released = False

        def is_connected(self):
            return True

        def disconnect(self):
            self.disconnected = True

        def release(self):
            self.released = True

    daq_device = FakeDevice()

    def fail_read(channel, scale):
        raise RuntimeError("device transport dropped")

    device = hardware.MCCThermocouple()
    device.connected = True
    device.device = daq_device
    device.ai_device = types.SimpleNamespace(t_in=fail_read)

    assert device.read_channels([0, 1, 2]) == [None, None, None]
    assert device.connected is False
    assert device.device is None
    assert device.ai_device is None
    assert daq_device.disconnected is True
    assert daq_device.released is True

    reconnect_calls = []

    def reconnect():
        reconnect_calls.append(True)
        device.connected = True
        device.device = object()
        device.ai_device = types.SimpleNamespace(t_in=lambda _channel, _scale: 25.0)
        return True

    monkeypatch.setattr(device, "connect", reconnect)
    assert device.read_channels([0]) == [25.0]
    assert reconnect_calls == [True]


def test_failed_reconnect_preserves_connection_error(monkeypatch):
    """The dashboard should retain the driver's connect failure for diagnosis."""

    hardware = _reload_hardware_with_fake_uldaq(
        monkeypatch,
        descriptor_impl=lambda *_args: (_ for _ in ()).throw(TimeoutError("device unavailable")),
    )
    device = hardware.MCCThermocouple()

    assert device.read_channels([0, 1, 2]) == [None, None, None]
    assert "could not connect to mcc device" in device.last_error.lower()
    assert "device unavailable" in device.last_error.lower()
