"""Run the Dash thermocouple dashboard.

The module builds the dashboard layout, manages furnace configuration
profiles, reads MCC E-TC thermocouple values, and records TUS-compatible
temperature logs.
"""

import os
import json
import time
from datetime import datetime
from pathlib import Path

import dash
from dash import dcc, html, Input, Output, State, ctx, clientside_callback
import dash_bootstrap_components as dbc
from dash.exceptions import PreventUpdate
from flask import send_from_directory
import plotly.graph_objects as go

try:
    from . import config
    from .hardware import MCCThermocouple
except ImportError:
    import config
    from hardware import MCCThermocouple


STORAGE_PATH = Path(os.getenv("STORAGE_PATH", "./storage"))
RECORDINGS_DIR = STORAGE_PATH / "recordings"
PROFILES_DIR = STORAGE_PATH / "profiles"
CONFIG_FILE = PROFILES_DIR / "current_config.json"

RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
PROFILES_DIR.mkdir(parents=True, exist_ok=True)

DEVICE_IP = config.DEVICE_IP
DISPLAY_CHANNELS = getattr(config, "DISPLAY_CHANNELS", [0, 1, 2])
CHANNEL_LABELS = getattr(config, "CHANNEL_LABELS", ["Inlet", "Center", "Outlet"])
GRAPH_WINDOW_SECONDS = getattr(config, "GRAPH_WINDOW_SECONDS", 300)
GRAPH_HEIGHT = getattr(config, "GRAPH_HEIGHT", 400)
BASE_PATH = os.getenv("DASH_BASE_PATHNAME", "/")

DEFAULT_CONFIG = {
    "furnace_id": getattr(config, "DEFAULT_FURNACE_ID", "1"),
    "furnace_number": getattr(config, "DEFAULT_FURNACE_NUMBER", 1),
    "thermocouple_type": getattr(config, "DEFAULT_THERMOCOUPLE_TYPE", "R"),
    "setpoint": getattr(config, "DEFAULT_SETPOINT", 75.0),
    "lower_bound": getattr(config, "DEFAULT_LOWER_BOUND", 70.0),
    "upper_bound": getattr(config, "DEFAULT_UPPER_BOUND", 80.0),
    "y_min": getattr(config, "DEFAULT_Y_MIN", 60.0),
    "y_max": getattr(config, "DEFAULT_Y_MAX", 90.0),
    "sampling_frequency": float(getattr(config, "DEFAULT_SAMPLING_FREQUENCY", 5.0)),
}
_OMITTED = object()
app = dash.Dash(
    __name__,
    external_stylesheets=[dbc.themes.BOOTSTRAP],
    suppress_callback_exceptions=True,
    url_base_pathname=BASE_PATH,
)
app.title = "Thermocouple Dashboard"
server = app.server

app.index_string = """<!DOCTYPE html>
<html><head>{%metas%}<title>{%title%}</title>
<link rel="manifest" href="/assets/manifest.json">
<meta name="theme-color" content="#111827">
{%favicon%}{%css%}</head>
<body>{%app_entry%}
<footer>{%config%}{%scripts%}{%renderer%}</footer>
<script>if('serviceWorker' in navigator){navigator.serviceWorker.register('/sw.js');}</script>
</body></html>"""


@server.route("/sw.js")
def sw():
    return send_from_directory(
        os.path.join(os.path.dirname(__file__), "assets"),
        "sw.js",
        mimetype="application/javascript",
    )


hardware = MCCThermocouple(device_ip=DEVICE_IP)

def load_config():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        merged = DEFAULT_CONFIG.copy()
        merged.update(loaded)
        fid = merged.get("furnace_id")
        if not fid:
            fid = str(merged.get("furnace_number", DEFAULT_CONFIG["furnace_number"]))
        merged["furnace_id"] = str(fid).strip()
        return merged
    except Exception:
        return DEFAULT_CONFIG.copy()


def save_config(cfg):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def save_recording_to_directory(filename, content, output_dir=None):
    """Persist a text recording to a chosen output directory, defaulting to the app storage folder."""

    safe_name = Path(filename or "thermocouple_recording.txt").name
    if not safe_name:
        safe_name = "thermocouple_recording.txt"

    target_dir = Path(output_dir) if output_dir else RECORDINGS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = target_dir / safe_name
    destination.write_text(content or "", encoding="utf-8")
    return destination


def recording_payload(filename=None):
    if filename:
        path = RECORDINGS_DIR / Path(filename).name
        files = [path] if path.exists() else []
    else:
        files = sorted(RECORDINGS_DIR.glob("TUS_*.txt"), key=lambda x: x.stat().st_mtime, reverse=True)

    if not files:
        return {"filename": None, "content": ""}

    latest = files[0]
    with open(latest, "r", encoding="utf-8") as f:
        content = f.read()

    return {"filename": latest.name, "content": content}


def fmt_temp(value):
    return f"{value:.3f}" if isinstance(value, (int, float)) else "--"


def display_channel_label(index):
    if index < len(CHANNEL_LABELS):
        return CHANNEL_LABELS[index]
    if index < len(DISPLAY_CHANNELS):
        return f"Channel {DISPLAY_CHANNELS[index]}"
    return "Unused"


def unique_fractional_second(now_dt, last_ts):
    ts = now_dt.hour * 3600 + now_dt.minute * 60 + now_dt.second + now_dt.microsecond / 1_000_000
    if last_ts is not None and ts <= last_ts:
        ts = last_ts + 0.001
    return ts


def read_live_temps():
    temps = hardware.read_all_channels()
    return (list(temps[:3]) + [None, None, None])[:3] if temps else [None, None, None]
    


def parse_furnace_id(value):
    if value in (None, ""):
        return str(DEFAULT_CONFIG.get("furnace_id", "1")).strip()
    return str(value).strip()


def furnace_id_to_number(fid):
    import re
    if fid in (None, ""):
        return int(DEFAULT_CONFIG.get("furnace_number", 1))
    text = str(fid)
    matches = re.findall(r"\d+", text)
    try:
        return int(matches[0]) if matches else int(DEFAULT_CONFIG.get("furnace_number", 1))
    except ValueError:
        return int(DEFAULT_CONFIG.get("furnace_number", 1))


def build_live_cfg(furnace, setpoint, lower, upper, y_min, y_max, sampling, thermocouple_type="R"):
    furnace_id = parse_furnace_id(furnace)
    furnace_num = furnace_id_to_number(furnace_id)
    cfg = {
        "furnace_id": furnace_id,
        "furnace_number": furnace_num,
        "thermocouple_type": str(thermocouple_type or DEFAULT_CONFIG["thermocouple_type"]).upper(),
        "setpoint": float(setpoint) if setpoint is not None else DEFAULT_CONFIG["setpoint"],
        "lower_bound": float(lower) if lower is not None else DEFAULT_CONFIG["lower_bound"],
        "upper_bound": float(upper) if upper is not None else DEFAULT_CONFIG["upper_bound"],
        "y_min": float(y_min) if y_min is not None else DEFAULT_CONFIG["y_min"],
        "y_max": float(y_max) if y_max is not None else DEFAULT_CONFIG["y_max"],
        "sampling_frequency": float(sampling) if sampling is not None else DEFAULT_CONFIG["sampling_frequency"],
    }
    if cfg["sampling_frequency"] <= 0:
        cfg["sampling_frequency"] = DEFAULT_CONFIG["sampling_frequency"]
    if cfg["y_min"] >= cfg["y_max"]:
        cfg["y_min"] = DEFAULT_CONFIG["y_min"]
        cfg["y_max"] = DEFAULT_CONFIG["y_max"]
    return cfg


def make_figure(store, cfg):
    times = store.get("times", [])
    ch0 = store.get("ch0", [])
    ch1 = store.get("ch1", [])
    ch2 = store.get("ch2", [])

    fig = go.Figure()
    fig.add_trace(go.Scatter(x=times, y=ch0, mode="lines", name=display_channel_label(0), line=dict(color="#3b82f6", width=2)))
    fig.add_trace(go.Scatter(x=times, y=ch1, mode="lines", name=display_channel_label(1), line=dict(color="#ef4444", width=2)))
    fig.add_trace(go.Scatter(x=times, y=ch2, mode="lines", name=display_channel_label(2), line=dict(color="#a855f7", width=2)))
    fig.add_hline(y=cfg["setpoint"], line_dash="dot", line_color="#ef4444", line_width=1)
    fig.add_hline(y=cfg["lower_bound"], line_dash="dot", line_color="#f59e0b", line_width=1)
    fig.add_hline(y=cfg["upper_bound"], line_dash="dot", line_color="#8b5cf6", line_width=1)
    fig.update_layout(
        autosize=True,
        margin=dict(l=8, r=8, t=24, b=8),
        template="plotly_white",
        paper_bgcolor="white",
        plot_bgcolor="white",
        font=dict(family="Inter, system-ui, sans-serif", color="#374151", size=12),
        xaxis=dict(title=None, showgrid=True, gridcolor="#eef2f7", zeroline=False),
        yaxis=dict(
            title="Temperature (°C)",
            showgrid=True,
            gridcolor="#eef2f7",
            zeroline=False,
            range=[cfg["y_min"], cfg["y_max"]],
        ),
        legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="left", x=0),
    )
    return fig


loaded_cfg = load_config()


def link_status(n):
    if getattr(hardware, "simulation_mode", False):
        return "Simulation", "status-pill status-warn"

    ts = hardware.last_real_data_ts
    period = 1.0 / max(0.1, float(loaded_cfg.get("sampling_frequency", 1.0)))
    if ts is None or time.time() - ts > 3 * period + 2:
        return "Disconnected", "status-pill status-bad"

    beat = " status-beat" if n % 2 else ""
    return "Connected", "status-pill status-ok" + beat


app.layout = html.Div(
    id="app-root",
    className="app-shell",
    children=[
        dcc.Store(id="data-store", data={"times": [], "ch0": [], "ch1": [], "ch2": []}),
        dcc.Store(id="recording-store", data={"active": False, "filename": None}),
        dcc.Store(id="save-file-store", data={"filename": None, "content": "", "requested_at": None}),
        dcc.Store(id="save-picker-store", data={"request_id": None, "state": "idle"}),
        dcc.Store(
            id="timer-store",
            data={
                "duration_hours": None,
                "target_ts": None,
                "active": False,
                "done": False,
                "recording_started_ts": None,
            },
        ),
        dcc.Interval(
            id="interval",
            interval=int(1000 / max(0.1, loaded_cfg.get("sampling_frequency", 1.0))),
            n_intervals=0,
        ),
        dbc.Modal(
            [
                dbc.ModalHeader(dbc.ModalTitle("Save current configuration?")),
                dbc.ModalBody("Save As will save the latest recording and the current furnace configuration."),
                dbc.ModalFooter(
                    [
                        dbc.Button("Cancel", id="save-modal-cancel", color="secondary", className="me-2"),
                        dbc.Button("Save Recording + Config", id="save-modal-confirm", color="primary"),
                    ]
                ),
            ],
            id="save-modal",
            is_open=False,
            backdrop="static",
            keyboard=False,
        ),
        html.Div(
            className="topbar",
            children=[
                html.Div(
                    className="brand",
                    children=[
                        html.Img(
                            src="/assets/commonwealth_center_for_advanced_manufacturing_logo.jfif",
                            alt="Commonwealth Center for Advanced Manufacturing logo",
                            className="brand-logo",
                        ),
                        html.Div(
                            children=[
                                html.Div("Thermocouple Monitor", className="brand-title"),
                                html.Div(id="machine-label", className="brand-subtitle"),
                            ],
                            className="brand-copy",
                        ),
                    ],
                ),
                html.Div(
                    className="topbar-actions",
                    children=[
                        html.Div(id="status-indicator", className="status-pill status-warn", children="Idle"),
                        html.Div(
                            className="topbar-time",
                            children=[
                                html.Div(
                                    className="time-chip",
                                    children=[
                                        html.Div("Clock", className="time-label"),
                                        html.Div(id="clock", className="clock time-value"),
                                    ],
                                ),
                                html.Div(
                                    className="time-chip time-chip-primary",
                                    children=[
                                        html.Div("Timer", className="time-label"),
                                        html.Div(id="timer-readout", className="timer-readout time-value", children="00:00:00"),
                                    ],
                                ),
                                html.Div(
                                    className="time-chip",
                                    children=[
                                        html.Div("Elapsed", className="time-label"),
                                        html.Div(id="timer-subtext", className="timer-subtext time-value", children="00:00:00"),
                                    ],
                                ),
                                html.Div(
                                    className="time-chip",
                                    children=[
                                        html.Div("Window", className="time-label"),
                                        html.Div(f"{GRAPH_WINDOW_SECONDS}s", className="time-value"),
                                    ],
                                ),
                            ],
                        ),
                    ],
                ),
            ],
        ),
        html.Div(
            className="dashboard-grid",
            children=[
                html.Main(
                    className="main-pane",
                    children=[
                        html.Section(
                            className="panel chart-panel",
                            children=[
                                html.Div(
                                    className="panel-header",
                                    children=[
                                        html.Div(
                                            children=[
                                                html.H2("Real-time temperatures from MCC E-TC", className="panel-title"),
                                            ]
                                        ),
                                    ],
                                ),
                                html.Div(
                                    id="alert-summary",
                                    className="alert-strip alert-info",
                                    children="System status messages will appear here.",
                                ),
                                html.Div(
                                    [
                                        html.Div(
                                            [
                                                dbc.Label("Y-Axis Min (°C)", className="field-label"),
                                                dbc.Input(
                                                    id="cfg-ymin",
                                                    type="number",
                                                    value=loaded_cfg.get("y_min", DEFAULT_CONFIG["y_min"]),
                                                    step=1,
                                                    className="field-input",
                                                ),
                                            ]
                                        ),
                                        html.Div(
                                            [
                                                dbc.Label("Y-Axis Max (°C)", className="field-label"),
                                                dbc.Input(
                                                    id="cfg-ymax",
                                                    type="number",
                                                    value=loaded_cfg.get("y_max", DEFAULT_CONFIG["y_max"]),
                                                    step=1,
                                                    className="field-input",
                                                ),
                                            ]
                                        ),
                                    ],
                                    className="axis-row",
                                    style={
                                        "display": "grid",
                                        "gridTemplateColumns": "1fr 1fr",
                                        "gap": "12px",
                                        "marginBottom": "8px",
                                    },
                                ),
                                html.Div(
                                    className="bounds-row",
                                    children=[
                                        html.Div(
                                            [
                                                dbc.Label("Setpoint (°C)", className="field-label"),
                                                dbc.Input(
                                                    id="cfg-setpoint",
                                                    type="number",
                                                    value=loaded_cfg.get("setpoint", DEFAULT_CONFIG["setpoint"]),
                                                    step=0.1,
                                                    className="field-input",
                                                ),
                                            ]
                                        ),
                                        html.Div(
                                            [
                                                dbc.Label("Lower Bound (°C)", className="field-label"),
                                                dbc.Input(
                                                    id="cfg-lower",
                                                    type="number",
                                                    value=loaded_cfg.get("lower_bound", DEFAULT_CONFIG["lower_bound"]),
                                                    step=0.1,
                                                    className="field-input",
                                                ),
                                            ]
                                        ),
                                        html.Div(
                                            [
                                                dbc.Label("Upper Bound (°C)", className="field-label"),
                                                dbc.Input(
                                                    id="cfg-upper",
                                                    type="number",
                                                    value=loaded_cfg.get("upper_bound", DEFAULT_CONFIG["upper_bound"]),
                                                    step=0.1,
                                                    className="field-input",
                                                ),
                                            ]
                                        ),
                                    ],
                                ),
                                dcc.Graph(
                                    id="live-graph",
                                    figure=make_figure({"times": [], "ch0": [], "ch1": [], "ch2": []}, loaded_cfg),
                                    config={"displayModeBar": False, "responsive": True},
                                    style={"height": "100%"},
                                    className="live-graph",
                                ),
                                html.Div(
                                    className="temperature-cards",
                                    children=[
                                        html.Div(
                                            className="temp-card",
                                            children=[
                                                html.Div(display_channel_label(0), className="temp-label"),
                                                html.Div(id="temp-0", className="temp-value temp-blue", children="--"),
                                            ],
                                        ),
                                        html.Div(
                                            className="temp-card",
                                            children=[
                                                html.Div(display_channel_label(1), className="temp-label"),
                                                html.Div(id="temp-1", className="temp-value temp-red", children="--"),
                                            ],
                                        ),
                                        html.Div(
                                            className="temp-card",
                                            children=[
                                                html.Div(display_channel_label(2), className="temp-label"),
                                                html.Div(id="temp-2", className="temp-value temp-purple", children="--"),
                                            ],
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ],
                ),
                html.Aside(
                    className="sidebar",
                    children=[
                        html.Section(
                            className="panel sidebar-panel",
                            children=[
                                html.H3("Furnace Profile", className="side-title"),
                                dbc.Label("Furnace ID", className="field-label"),
                                dbc.Input(
                                    id="cfg-furnace",
                                    type="text",
                                    value=loaded_cfg.get(
                                        "furnace_id",
                                        str(loaded_cfg.get("furnace_number", DEFAULT_CONFIG["furnace_number"])),
                                    ),
                                    className="field-input",
                                ),
                                dbc.Label("Thermocouple Type", className="field-label mt-3"),
                                dcc.Dropdown(
                                    id="cfg-thermocouple-type",
                                    options=[{"label": f"Type {name}", "value": name} for name in "JKTERSBN"],
                                    value=loaded_cfg.get("thermocouple_type", DEFAULT_CONFIG["thermocouple_type"]),
                                    clearable=False,
                                    className="compact-dropdown",
                                ),
                                html.Div(
                                    className="recording-panel",
                                    children=[
                                        html.Div(
                                            className="panel-header",
                                            children=[
                                                html.H2("Recording", className="panel-title"),
                                            ],
                                        ),
                                        html.Div(
                                            className="action-row",
                                            children=[
                                                dbc.Button("Start Recording", id="btn-start", color="dark", className="action-btn", n_clicks=0),
                                                dbc.Button(
                                                    "Stop Recording",
                                                    id="btn-stop",
                                                    color="light",
                                                    className="action-btn action-btn-secondary",
                                                    n_clicks=0,
                                                    disabled=True,
                                                ),
                                                dbc.Button("Save As...", id="btn-save-as", color="primary", className="action-btn", n_clicks=0),
                                            ],
                                        ),
                                        html.Div(id="rec-status", className="status-line", children="Status: Idle"),
                                        html.Div(id="rec-file", className="muted-line"),
                                        html.Div(id="save-status", className="muted-line"),
                                    ],
                                ),
                            ],
                        ),
                        html.Section(
                            className="panel sidebar-panel",
                            children=[
                                html.H3("Timer", className="side-title"),
                                html.Div(
                                    className="timer-controls-inline",
                                    children=[
                                        html.Div(
                                            className="timer-field-group",
                                            children=[
                                                dbc.Label("Hours left", className="field-label"),
                                                dbc.Input(
                                                    id="timer-hours",
                                                    type="number",
                                                    min=0,
                                                    step=0.1,
                                                    placeholder="Hours",
                                                    className="field-input timer-small-input",
                                                ),
                                            ],
                                        ),
                                        html.Div(
                                            className="timer-field-group",
                                            children=[
                                                dbc.Label("Minutes", className="field-label"),
                                                dbc.Input(
                                                    id="timer-minutes",
                                                    type="number",
                                                    min=0,
                                                    step=1,
                                                    value=0,
                                                    className="field-input timer-small-input",
                                                ),
                                            ],
                                        ),
                                        html.Div(
                                            className="timer-field-group sampling-small-group",
                                            children=[
                                                dbc.Label("Sampling (Hz)", className="field-label"),
                                                dbc.Input(
                                                    id="cfg-sampling",
                                                    type="number",
                                                    value=loaded_cfg.get("sampling_frequency", DEFAULT_CONFIG["sampling_frequency"]),
                                                    min=0.1,
                                                    step=0.1,
                                                    className="field-input timer-small-input",
                                                ),
                                            ],
                                        ),
                                        html.Div(
                                            className="timer-button-group",
                                            children=[
                                                dbc.Button("Start Timer", id="btn-start-timer", color="success", className="action-btn", n_clicks=0),
                                                dbc.Button("Stop Timer", id="btn-stop-timer", color="warning", className="action-btn", n_clicks=0),
                                                dbc.Button("Reset Timer", id="btn-reset-timer", color="secondary", className="action-btn action-btn-secondary", n_clicks=0),
                                            ],
                                        ),
                                    ],
                                ),
                                dbc.Checklist(
                                    options=[
                                        {"label": "Flash screen at timer end", "value": "screen"},
                                        {"label": "Flash temperatures at setpoint", "value": "temp"},
                                    ],
                                    value=["screen", "temp"],
                                    id="alert-options",
                                    switch=True,
                                    className="timer-checklist",
                                ),
                            ],
                        ),
                    ],
                ),
            ],
        ),
        html.Div(id="device-info", className="device-info-hidden"),
    ],
)


@app.callback(
    Output("interval", "interval"),
    Input("cfg-sampling", "value"),
)
def update_interval_from_sampling(sampling):
    hz = float(sampling) if sampling not in (None, "") else DEFAULT_CONFIG["sampling_frequency"]
    hz = max(0.1, hz)
    return int(1000 / hz)


@app.callback(
    [
        Output("btn-start", "disabled"),
        Output("btn-stop", "disabled"),
        Output("rec-status", "children"),
        Output("rec-file", "children"),
        Output("recording-store", "data"),
        Output("timer-store", "data"),
    ],
    Input("btn-start", "n_clicks"),
    Input("btn-stop", "n_clicks"),
    State("cfg-furnace", "value"),
    State("recording-store", "data"),
    State("timer-store", "data"),
    prevent_initial_call=True,
)
def handle_recording(start_n, stop_n, furnace, rec_data, timer_data=_OMITTED):
    legacy_call = timer_data is _OMITTED
    if not ctx.triggered_id:
        raise PreventUpdate

    rec_data = rec_data or {"active": False, "filename": None}
    timer_data = None if legacy_call else timer_data
    timer_data = timer_data or {
        "duration_hours": None,
        "target_ts": None,
        "active": False,
        "done": False,
        "recording_started_ts": None,
    }
    button = ctx.triggered_id

    if button == "btn-start":
        furnace_id = parse_furnace_id(furnace)
        timestamp = datetime.now().strftime("%y%m%d_%H%M%S")
        safe_id = furnace_id.replace(" ", "").upper()
        filename = f"TUS_F{safe_id}_{timestamp}.txt"
        filepath = RECORDINGS_DIR / filename

        with open(filepath, "w", encoding="utf-8") as f:
            f.write(
                "# FurnaceID\tHour\tMinute\tSecond\t"
                f"{display_channel_label(0)}\t"
                f"{display_channel_label(1)}\t"
                f"{display_channel_label(2)}\tReserved\n"
            )

        rec_data["active"] = True
        rec_data["filename"] = filename
        rec_data["last_ts"] = None

        if not timer_data.get("recording_started_ts"):
            timer_data["recording_started_ts"] = datetime.now().timestamp()

        result = True, False, "Status: Recording", f"File: {filename}", rec_data, timer_data
        return result[:5] if legacy_call else result

    if button == "btn-stop":
        rec_data["active"] = False
        timer_data["active"] = False
        timer_data["target_ts"] = None
        filename = rec_data.get("filename", "unknown")
        result = False, True, "Status: Idle", f"Saved: {filename}", rec_data, timer_data
        return result[:5] if legacy_call else result

    raise PreventUpdate


@app.callback(
    Output("timer-store", "data", allow_duplicate=True),
    Input("btn-start-timer", "n_clicks"),
    Input("btn-stop-timer", "n_clicks"),
    Input("btn-reset-timer", "n_clicks"),
    State("timer-hours", "value"),
    State("timer-minutes", "value"),
    State("timer-store", "data"),
    prevent_initial_call=True,
)
def control_timer(start_clicks, stop_clicks, reset_clicks, timer_hours, timer_minutes, timer_data):
    if not ctx.triggered_id:
        raise PreventUpdate

    timer_data = timer_data or {
        "duration_hours": None,
        "target_ts": None,
        "active": False,
        "done": False,
        "recording_started_ts": None,
    }

    if ctx.triggered_id == "btn-start-timer":
        now_ts = datetime.now().timestamp()
        hours = float(timer_hours or 0)
        minutes = float(timer_minutes or 0)
        total_seconds = int(hours * 3600 + minutes * 60)

        if total_seconds <= 0:
            raise PreventUpdate

        if not timer_data.get("recording_started_ts"):
            timer_data["recording_started_ts"] = now_ts

        timer_data["duration_hours"] = round(total_seconds / 3600.0, 3)
        timer_data["target_ts"] = now_ts + total_seconds
        timer_data["active"] = True
        timer_data["done"] = False
        return timer_data

    if ctx.triggered_id == "btn-stop-timer":
        timer_data["active"] = False
        timer_data["target_ts"] = None
        timer_data["done"] = False
        return timer_data

    if ctx.triggered_id == "btn-reset-timer":
        return {
            "duration_hours": None,
            "target_ts": None,
            "active": False,
            "done": False,
            "recording_started_ts": None,
        }

    raise PreventUpdate


@app.callback(
    Output("save-modal", "is_open"),
    Input("btn-save-as", "n_clicks"),
    Input("save-modal-cancel", "n_clicks"),
    Input("save-modal-confirm", "n_clicks"),
    State("save-modal", "is_open"),
    prevent_initial_call=True,
)
def toggle_save_modal(btn_save, btn_cancel, btn_confirm, is_open):
    trigger = ctx.triggered_id
    if trigger == "btn-save-as":
        return True
    if trigger in ("save-modal-cancel", "save-modal-confirm"):
        return False
    return is_open


@app.callback(
    Output("save-file-store", "data"),
    Input("save-modal-confirm", "n_clicks"),
    State("cfg-furnace", "value"),
    State("cfg-setpoint", "value"),
    State("cfg-lower", "value"),
    State("cfg-upper", "value"),
    State("cfg-ymin", "value"),
    State("cfg-ymax", "value"),
    State("cfg-sampling", "value"),
    State("cfg-thermocouple-type", "value"),
    prevent_initial_call=True,
)
def prepare_save_as_with_config(n, furnace, setpoint, lower, upper, y_min, y_max, sampling, thermocouple_type):
    if not n:
        raise PreventUpdate

    cfg = build_live_cfg(furnace, setpoint, lower, upper, y_min, y_max, sampling, thermocouple_type)
    save_config(cfg)

    payload = recording_payload()
    if not payload["filename"] or not payload["content"]:
        return {
            "filename": None,
            "content": "",
            "error": "No recording file available.",
            "requested_at": datetime.now().isoformat(),
            "request_id": n,
        }

    payload["filename"] = Path(payload["filename"]).name
    payload["requested_at"] = datetime.now().isoformat()
    payload["request_id"] = n
    return payload


clientside_callback(
    """
    async function(nClicks, recordingData) {
        if (!nClicks) {
            return dash_clientside.no_update;
        }

        const requestId = nClicks;
        const suggestedName = String(
            (recordingData && recordingData.filename) || "thermocouple_recording.txt"
        ).replace(/[\\\\/:*?"<>|]/g, "_");

        window.__thermoSaveHandle = null;
        window.__thermoSaveHandleRequestId = null;

        if (!window.showSaveFilePicker) {
            return {
                request_id: requestId,
                state: "unsupported",
                requested_at: Date.now()
            };
        }

        try {
            const handle = await window.showSaveFilePicker({
                suggestedName: suggestedName,
                types: [{
                    description: "Text files",
                    accept: {"text/plain": [".txt"]}
                }]
            });
            window.__thermoSaveHandle = handle;
            window.__thermoSaveHandleRequestId = requestId;
            return {
                request_id: requestId,
                state: "ready",
                requested_at: Date.now()
            };
        } catch (error) {
            if (error && error.name === "AbortError") {
                return {
                    request_id: requestId,
                    state: "cancelled",
                    requested_at: Date.now()
                };
            }
            console.warn("Save picker failed; using browser download fallback.", error);
            return {
                request_id: requestId,
                state: "error",
                requested_at: Date.now()
            };
        }
    }
    """,
    Output("save-picker-store", "data"),
    Input("save-modal-confirm", "n_clicks"),
    State("recording-store", "data"),
    prevent_initial_call=True,
)


clientside_callback(
    """
    async function(fileData, pickerState) {
        if (!fileData) {
            return dash_clientside.no_update;
        }

        if (
            !pickerState ||
            pickerState.request_id === undefined ||
            fileData.request_id === undefined ||
            String(pickerState.request_id) !== String(fileData.request_id)
        ) {
            return dash_clientside.no_update;
        }

        if (fileData.error) {
            return fileData.error;
        }

        if (!fileData.filename || !fileData.content) {
            return "No recording file available.";
        }

        const filename = String(fileData.filename || "thermocouple_recording.txt")
            .replace(/[\\\\/:*?"<>|]/g, "_");
        const content = String(fileData.content || "");

        if (pickerState.state === "cancelled") {
            return "Save cancelled.";
        }

        try {
            if (
                pickerState.state === "ready" &&
                window.__thermoSaveHandle &&
                String(window.__thermoSaveHandleRequestId) === String(fileData.request_id)
            ) {
                const handle = window.__thermoSaveHandle;
                const writable = await handle.createWritable();
                await writable.write(content);
                await writable.close();
                window.__thermoSaveHandle = null;
                window.__thermoSaveHandleRequestId = null;
                return "Saved " + filename;
            }
        } catch (error) {
            console.warn("Selected file write failed; using browser download fallback.", error);
        }

        const blob = new Blob([content], {type: "text/plain;charset=utf-8"});
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(url);
        return "File picker unavailable; used browser download settings.";
    }
    """,
    Output("save-status", "children"),
    Input("save-file-store", "data"),
    Input("save-picker-store", "data"),
    prevent_initial_call=True,
)


@app.callback(
    [
        Output("temp-0", "children"),
        Output("temp-1", "children"),
        Output("temp-2", "children"),
        Output("live-graph", "figure"),
        Output("data-store", "data"),
        Output("status-indicator", "children"),
        Output("status-indicator", "className"),
        Output("machine-label", "children"),
        Output("clock", "children"),
        Output("device-info", "children"),
        Output("rec-status", "children"),
        Output("rec-file", "children"),
        Output("recording-store", "data"),
        Output("timer-readout", "children"),
        Output("timer-subtext", "children"),
        Output("alert-summary", "children"),
        Output("alert-summary", "className"),
        Output("app-root", "className"),
        Output("temp-0", "className"),
        Output("temp-1", "className"),
        Output("temp-2", "className"),
        Output("timer-store", "data"),
    ],
    Input("interval", "n_intervals"),
    State("cfg-furnace", "value"),
    State("cfg-setpoint", "value"),
    State("cfg-lower", "value"),
    State("cfg-upper", "value"),
    State("cfg-ymin", "value"),
    State("cfg-ymax", "value"),
    State("cfg-sampling", "value"),
    State("data-store", "data"),
    State("recording-store", "data"),
    State("timer-store", "data"),
    State("alert-options", "value"),
    State("cfg-thermocouple-type", "value"),
)
def update_temps(n, furnace, setpoint, lower, upper, y_min, y_max, sampling, store, rec_data, timer_data=_OMITTED, alert_options=_OMITTED, thermocouple_type=_OMITTED):
    legacy_call = timer_data is _OMITTED and alert_options is _OMITTED
    if timer_data is _OMITTED:
        timer_data = None
    if alert_options is _OMITTED:
        alert_options = None
    if thermocouple_type is _OMITTED:
        thermocouple_type = DEFAULT_CONFIG["thermocouple_type"]
    hardware.set_thermocouple_type(thermocouple_type)
    now_dt = datetime.now()
    now = now_dt.strftime("%H:%M:%S")
    safe_temps = read_live_temps()

    store = store or {"times": [], "ch0": [], "ch1": [], "ch2": []}
    times = store.get("times", [])
    ch0 = store.get("ch0", [])
    ch1 = store.get("ch1", [])
    ch2 = store.get("ch2", [])

    live_cfg = build_live_cfg(furnace, setpoint, lower, upper, y_min, y_max, sampling, thermocouple_type)

    if any(v is not None for v in safe_temps):
        times.append(now)
        ch0.append(safe_temps[0])
        ch1.append(safe_temps[1])
        ch2.append(safe_temps[2])

        hz = max(0.1, live_cfg["sampling_frequency"])
        max_points = max(20, int(GRAPH_WINDOW_SECONDS * hz))

        times = times[-max_points:]
        ch0 = ch0[-max_points:]
        ch1 = ch1[-max_points:]
        ch2 = ch2[-max_points:]

    new_store = {"times": times, "ch0": ch0, "ch1": ch1, "ch2": ch2}
    fig = make_figure(new_store, live_cfg)

    has_live_data = any(v is not None for v in safe_temps)
    status_text, status_class = link_status(n)

    footer_info = (
        f"Board {hardware.board_num} • IP {hardware.device_ip or 'local'}"
        f" • {status_text}"
    )

    if (
        rec_data
        and rec_data.get("active")
        and rec_data.get("filename")
        and any(v is not None for v in safe_temps)
    ):
        filepath = RECORDINGS_DIR / rec_data["filename"]
        last_ts = rec_data.get("last_ts")
        ts = unique_fractional_second(now_dt, last_ts)
        rec_data["last_ts"] = ts
        hour = int(ts // 3600)
        minute = int((ts % 3600) // 60)
        second = ts % 60
        with open(filepath, "a", encoding="utf-8") as f:
            f.write(
                f"{float(hour):.3f}\t"
                f"{float(minute):.3f}\t"
                f"{second:.3f}\t"
                f"{(safe_temps[0] if safe_temps[0] is not None else 0.0):.3f}\t"
                f"{(safe_temps[1] if safe_temps[1] is not None else 0.0):.3f}\t"
                f"{(safe_temps[2] if safe_temps[2] is not None else 0.0):.3f}\t"
                f"0.000\n"
            )

    rec_status = "Status: Recording" if rec_data and rec_data.get("active") else "Status: Idle"
    rec_file = f"File: {rec_data.get('filename')}" if rec_data and rec_data.get("filename") else ""
    machine_label = f"Furnace {live_cfg.get('furnace_id', live_cfg.get('furnace_number'))}"

    timer_data = timer_data or {
        "duration_hours": None,
        "target_ts": None,
        "active": False,
        "done": False,
        "recording_started_ts": None,
    }
    alert_options = alert_options or []

    timer_readout = "00:00:00"
    timer_subtext = "00:00:00"
    alert_text = "System status messages will appear here."
    alert_class = "alert-strip alert-info"
    app_class = "app-shell"

    temp0_class = "temp-value temp-blue"
    temp1_class = "temp-value temp-red"
    temp2_class = "temp-value temp-purple"

    if not has_live_data and hardware.last_error:
        alert_text = f"DAQ status: {hardware.last_error}"
        alert_class = "alert-strip alert-warning"

    started_ts = timer_data.get("recording_started_ts")
    if started_ts:
        elapsed = max(0, int(now_dt.timestamp() - float(started_ts)))
        e_h = elapsed // 3600
        e_m = (elapsed % 3600) // 60
        e_s = elapsed % 60
        timer_subtext = f"{e_h:02d}:{e_m:02d}:{e_s:02d}"

    if timer_data.get("active") and timer_data.get("target_ts"):
        remaining = max(0, float(timer_data["target_ts"]) - now_dt.timestamp())
        r_h = int(remaining // 3600)
        r_m = int((remaining % 3600) // 60)
        r_s = int(remaining % 60)
        timer_readout = f"{r_h:02d}:{r_m:02d}:{r_s:02d}"
        if remaining <= 0:
            timer_data["active"] = False
            timer_data["done"] = True
    elif started_ts:
        timer_readout = "REC"
    ch0_hit = safe_temps[0] is not None and safe_temps[0] >= live_cfg["setpoint"]
    ch1_hit = safe_temps[1] is not None and safe_temps[1] >= live_cfg["setpoint"]
    ch2_hit = safe_temps[2] is not None and safe_temps[2] >= live_cfg["setpoint"]

    ch0_hit = safe_temps[0] is not None and safe_temps[0] >= live_cfg["setpoint"]
    ch1_hit = safe_temps[1] is not None and safe_temps[1] >= live_cfg["setpoint"]
    ch2_hit = safe_temps[2] is not None and safe_temps[2] >= live_cfg["setpoint"]

    reached_channels = []
    if ch0_hit:
        reached_channels.append(display_channel_label(0))
    if ch1_hit:
        reached_channels.append(display_channel_label(1))
    if ch2_hit:
        reached_channels.append(display_channel_label(2))

    if timer_data.get("done"):
        alert_text = "Timer reached. Review next step or start a new timer."
        alert_class = "alert-strip alert-warning"
        if "screen" in alert_options:
            app_class = "app-shell flash-screen"

    if reached_channels:
        alert_text = f"Setpoint reached: {', '.join(reached_channels)}"
        alert_class = "alert-strip alert-warning"
        if "temp" in alert_options:
            if ch0_hit:
                temp0_class += " flash-temp"
            if ch1_hit:
                temp1_class += " flash-temp"
            if ch2_hit:
                temp2_class += " flash-temp"

    if timer_data.get("done") and reached_channels:
        alert_text = f"Timer reached. Setpoint reached: {', '.join(reached_channels)}"
        alert_class = "alert-strip alert-warning"

    result = (
        fmt_temp(safe_temps[0]),
        fmt_temp(safe_temps[1]),
        fmt_temp(safe_temps[2]),
        fig,
        new_store,
        status_text,
        status_class,
        machine_label,
        now,
        footer_info,
        rec_status,
        rec_file,
        rec_data or {"active": False, "filename": None},
        timer_readout,
        timer_subtext,
        alert_text,
        alert_class,
        app_class,
        temp0_class,
        temp1_class,
        temp2_class,
        timer_data,
    )
    return result[:13] if legacy_call else result


# layouts, callbacks, etc.

if __name__ == "__main__":
    print("Starting Thermocouple Dashboard at http://0.0.0.0:8050/")
    app.run(debug=False, use_reloader=False, host="0.0.0.0", port=8050)
