"""Unit tests for the uldaq-based MCC hardware wrapper."""

import importlib
import sys
import types


class FakeULException(Exception):
    def __init__(self, message, error_code=None):
        super().__init__(message)
        self.error_code = error_code


class FakeAIConfig:
    def set_chan_type(self, channel, channel_type):
        pass

    def set_chan_tc_type(self, channel, thermocouple_type):
        pass


class FakeAIInfo:
    def get_num_chans(self):
        return 8


class FakeAIDevice:
    def __init__(self, read_impl):
        self.read_impl = read_impl

    def get_config(self):
        return FakeAIConfig()

    def get_info(self):
        return FakeAIInfo()

    def t_in(self, channel, scale):
        return self.read_impl(channel, scale)


class FakeDaqDevice:
    def __init__(self, read_impl):
        self.ai_device = FakeAIDevice(read_impl)
        self.connected = False
        self.released = False

    def connect(self, connection_code):
        self.connected = True

    def get_ai_device(self):
        return self.ai_device

    def is_connected(self):
        return self.connected

    def disconnect(self):
        self.connected = False

    def release(self):
        self.released = True


def _reload_hardware(monkeypatch, devices):
    """Load the hardware module against fake uldaq devices."""

    fake_uldaq = types.ModuleType("uldaq")
    fake_uldaq.TempScale = types.SimpleNamespace(CELSIUS="CELSIUS")
    fake_uldaq.TcType = types.SimpleNamespace(R="R")
    fake_uldaq.AiChanType = types.SimpleNamespace(TC="TC")
    fake_uldaq.ULException = FakeULException
    fake_uldaq.ULError = types.SimpleNamespace(OPEN_CONNECTION=1)
    fake_uldaq.get_net_daq_device_descriptor = lambda *args: "fake descriptor"
    fake_uldaq.DaqDevice = lambda descriptor: devices.pop(0)
    monkeypatch.setitem(sys.modules, "uldaq", fake_uldaq)

    if "appilcation.hardware" in sys.modules:
        module = importlib.reload(sys.modules["appilcation.hardware"])
    else:
        module = importlib.import_module("appilcation.hardware")
    return module


def test_missing_uldaq_enters_initial_simulation_mode(monkeypatch):
    """Without the MCC library, initial readings use simulation mode."""

    monkeypatch.setitem(sys.modules, "uldaq", None)
    if "appilcation.hardware" in sys.modules:
        module = importlib.reload(sys.modules["appilcation.hardware"])
    else:
        module = importlib.import_module("appilcation.hardware")
    device = module.MCCThermocouple()

    assert device.connect() is False
    assert device.simulation_mode is True
    assert len(device.read_channels([0, 1, 2])) == 3


def test_read_channels_preserves_real_values_and_marks_first_real_data(monkeypatch):
    """Successful DAQ readings are returned and timestamped as real data."""

    device = FakeDaqDevice(
        lambda channel, scale: -10.5 if channel == 0 else float(channel * 2)
    )
    module = _reload_hardware(monkeypatch, [device])
    hardware = module.MCCThermocouple()

    assert hardware.connect() is True
    assert hardware.read_channels([0, 1, 2]) == [-10.5, 2.0, 4.0]
    assert hardware.ever_had_real_data is True
    assert hardware.last_real_data_ts is not None
    assert hardware.simulation_mode is False


def test_read_failure_returns_missing_values_then_reconnects(monkeypatch):
    """After real data, a failed link returns null readings and retries."""

    clock = [100.0]

    def failing_read(channel, scale):
        if clock[0] >= 101.0:
            raise FakeULException("DAQ connection failed", error_code=2)
        return 20.0 + channel

    devices = [
        FakeDaqDevice(failing_read),
        FakeDaqDevice(lambda channel, scale: 25.0 + channel),
    ]
    module = _reload_hardware(monkeypatch, devices)
    monkeypatch.setattr(module.time, "time", lambda: clock[0])
    hardware = module.MCCThermocouple()

    assert hardware.connect() is True
    assert hardware.read_channels([0]) == [20.0]
    clock[0] = 101.0
    assert hardware.read_channels([0]) == [None]
    assert hardware.connected is False

    clock[0] = 102.0
    assert hardware.read_channels([0]) == [None]
    assert hardware.connected is False

    clock[0] = 104.0
    assert hardware.read_channels([0]) == [25.0]
    assert hardware.connected is True
