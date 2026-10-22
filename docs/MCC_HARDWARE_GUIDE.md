# MCC E-TC Hardware Guide

## Requirements

- MCC E-TC device connected over Ethernet.
- MCC drivers/device manager installed on the host.
- Python package dependencies from `requirements.txt`, including `mcculw`.

## Configure Device IP

Set the device IP in `appilcation/config.py`:

```python
DEVICE_IP = "192.168.1.100"
```

Set this to the interface that can reach the DAQ. If hardware is unavailable,
the dashboard leaves readings blank instead of generating fake values.

## Test Hardware

Run:

```powershell
.\.venv\Scripts\python.exe tests/test_hardware.py
```

Optional arguments:

```powershell
.\.venv\Scripts\python.exe tests/test_hardware.py 192.168.1.100
.\.venv\Scripts\python.exe tests/test_hardware.py 192.168.1.100 1
```

The app reads channels `0`, `1`, and `2`.

## Dashboard Startup

Local:

```powershell
python appilcation/app.py
```

Docker:

```powershell
docker compose up --build
```

## Unavailable Hardware

If the MCC library or hardware connection is unavailable, the dashboard logs a
warning and leaves live readings blank. It does not generate fake
temperatures.

## Reconnection and stale readings

The dashboard polls the DAQ from the application host. After a network read
failure, the hardware wrapper releases a stale device handle and retries
connection on a later poll; failed connection attempts are throttled to once
every five seconds. DAQ discovery uses a one-second timeout rather than
waiting indefinitely, so an unplugged device should not leave the dashboard
request stuck during reconnection. A failed connection's driver error is shown
in the dashboard alert so the network or device can be diagnosed.

For the live deployment:

1. Keep the DAQ powered and connect it by Ethernet to the same network interface
   used by the dashboard host.
2. Confirm `DEVICE_IP` in `appilcation/config.py` is the DAQ's current address
   and that the host has a route to it on the correct interface.
3. Run `python tests/test_hardware.py` on the dashboard host. Resolve connection
   errors here before troubleshooting the browser or chart.
4. Run one dashboard process/worker per physical DAQ. Multiple web workers can
   open competing hardware connections.
5. If using Docker, verify that the container can reach the DAQ through the
   host's Ethernet interface; host-only hardware access does not imply
   container network access.

An unplugged DAQ cannot provide new measurements. The dashboard should show
blank live values and a disconnected/error status until the link is restored;
the graph may still contain earlier samples.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| No MCC devices found | Device power, Ethernet connection, MCC driver install |
| Wrong readings | Thermocouple wiring and channel assignment |
| Cannot connect by IP | `DEVICE_IP`, firewall, network route |
| Docker has no live data | Container may not have host MCC driver/device access |
| Dashboard stays connected after unplugging | Check the dashboard alert and host-side hardware test; verify the running app includes stale-handle recovery |
| NGINX shows a gateway error during DAQ recovery | Check whether the dashboard service is still running and inspect its logs; discovery retries are bounded, but a driver or service failure can still interrupt the upstream app |

## References

- MCC Python library: `mcculw`
- MCC software and quick-start documentation: [MCC DAQ Quick Start Guide](https://files.digilent.com/manuals/QS-MCCDAQ.pdf?_gl=1*1piwasw*_gcl_au*MTAwMjkyNzEzMC4xNzgwMDY5ODQ4LjQwNDEwNzUzMS4xNzgwMDcwMzU3LjE3ODAwNzAzNTc.*_ga*MTAwODQ2OTIyOC4xNzgwMDY5ODQ5*_ga_JSPEFFCPBT*czE3ODQyMjU5NzIkbzMkZzEkdDE3ODQyMjYwMTIkajIxJGwwJGgxMTQ5MzkyNTg2)
