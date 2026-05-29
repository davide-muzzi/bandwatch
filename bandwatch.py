#!/usr/bin/env python3
"""
bandwatch — WiFi latency + band monitor
pip install matplotlib
python bandwatch.py
"""

import subprocess
import re
import time
import threading
from collections import deque
import datetime

import matplotlib
import matplotlib.pyplot as plt
import matplotlib.animation as animation
import matplotlib.patches as mpatches
import matplotlib.dates as mdates
from matplotlib.transforms import blended_transform_factory
from matplotlib.widgets import RadioButtons, Button, TextBox
from matplotlib.lines import Line2D

# ── Config ────────────────────────────────────────────────────────────────────
SAMPLE_INTERVAL  = 1.0
MAX_POINTS       = 600      # 10 min at 1 sample/sec
PING_TIMEOUT_MS  = 3000
LIVE_WINDOW_SECS = 120      # seconds visible in live/auto-scroll mode

# ── Colors ────────────────────────────────────────────────────────────────────
BG_DARK   = "#1a1a2e"
BG_GRAPH  = "#0f0f1a"
BG_PANEL  = "#12122a"
COL_24    = "#ff6b6b"
COL_5     = "#4dabf7"
COL_UNK   = "#888888"
COL_LINE  = "#e8e8e8"
COL_DROP  = "#ff4444"
COL_GRID  = "#2a2a4a"
COL_PAUSE = "#ffd700"

BAND_COLOR = {"2.4 GHz": COL_24, "5 GHz": COL_5, "Unknown": COL_UNK}

# ── Shared state ──────────────────────────────────────────────────────────────
_lock       = threading.Lock()
_times      = deque(maxlen=MAX_POINTS)
_latencies  = deque(maxlen=MAX_POINTS)
_bands      = deque(maxlen=MAX_POINTS)
_text_log   = deque(maxlen=50)

_state          = {"v": "stopped"}   # stopped / running / paused
_follow_live    = {"v": True}
_pause_events   = []                  # alternating [pause_t, resume_t, ...]
_custom_ip      = {"v": ""}
_current_target = {"key": "Gateway (auto)"}
_targets = {
    "Gateway (auto)": None,
    "8.8.8.8":        "8.8.8.8",
    "1.1.1.1":        "1.1.1.1",
    "Custom":         None,
}

_band_spans  = []
_pause_lines = []
_pause_texts = []
_prog_xlim   = {"v": False}   # True while we set xlim programmatically


# ── System helpers ────────────────────────────────────────────────────────────

def detect_gateway():
    try:
        out = subprocess.check_output(["ipconfig"], text=True, timeout=5)
        for line in out.splitlines():
            if "Default Gateway" in line:
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)", line)
                if m:
                    return m.group(1)
    except Exception:
        pass
    return None


def get_wifi_info():
    """Return (band, channel) from netsh. band is '2.4 GHz', '5 GHz', or 'Unknown'."""
    try:
        out = subprocess.check_output(
            ["netsh", "wlan", "show", "interfaces"],
            text=True, timeout=5,
        )
        for line in out.splitlines():
            if re.match(r"\s+Channel\s*:", line):
                m = re.search(r":\s*(\d+)", line)
                if m:
                    ch = int(m.group(1))
                    return ("5 GHz" if ch > 14 else "2.4 GHz"), ch
    except Exception:
        pass
    return "Unknown", None


def ping_host(host, timeout_ms=PING_TIMEOUT_MS):
    """Return latency in ms, or None on drop/error."""
    try:
        out = subprocess.check_output(
            ["ping", "-n", "1", "-w", str(timeout_ms), host],
            text=True,
            timeout=(timeout_ms / 1000) + 2,
        )
        if "time<1ms" in out:
            return 1
        m = re.search(r"time[=<](\d+)\s*ms", out)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    return None


# ── Polling thread ────────────────────────────────────────────────────────────

def _poll_loop():
    while True:
        if _state["v"] != "running":
            time.sleep(0.2)
            continue

        t_start = time.time()

        key  = _current_target["key"]
        host = _custom_ip["v"].strip() if key == "Custom" else _targets.get(key)

        band, ch = get_wifi_info()
        latency  = ping_host(host) if host else None

        ts      = datetime.datetime.now()
        lat_str = f"{latency}ms" if latency is not None else "DROP"
        ch_str  = f"ch{ch}" if ch is not None else "?"
        log_ln  = f"{ts.strftime('%H:%M:%S')}  {band:<8}  {ch_str:<5}  {lat_str}"

        with _lock:
            _times.append(time.time())
            _latencies.append(latency)
            _bands.append(band)
            _text_log.append(log_ln)

        elapsed = time.time() - t_start
        time.sleep(max(0.0, SAMPLE_INTERVAL - elapsed))


# ── Button callbacks ──────────────────────────────────────────────────────────

def _sync_live_btn(btns):
    if _follow_live["v"]:
        btns["live"].label.set_text("● Live")
        btns["live"].color = "#2a4a2a"
    else:
        btns["live"].label.set_text("○ Live")
        btns["live"].color = "#4a2a2a"


def _on_start(event, btns):
    with _lock:
        _times.clear()
        _latencies.clear()
        _bands.clear()
        _text_log.clear()
    _pause_events.clear()
    _state["v"] = "running"
    _follow_live["v"] = True
    btns["pause"].label.set_text("⏸  Pause")
    _sync_live_btn(btns)


def _on_stop(event, btns):
    _state["v"] = "stopped"


def _on_pause_resume(event, btns):
    if _state["v"] == "running":
        _state["v"] = "paused"
        _pause_events.append(time.time())
        btns["pause"].label.set_text("▶  Resume")
    elif _state["v"] == "paused":
        _state["v"] = "running"
        _pause_events.append(time.time())
        btns["pause"].label.set_text("⏸  Pause")


def _on_live_toggle(event, btns):
    _follow_live["v"] = not _follow_live["v"]
    _sync_live_btn(btns)


def _on_xlim_changed(ax, btns):
    # fires on every xlim change; only act on user-initiated ones
    if not _prog_xlim["v"]:
        _follow_live["v"] = False
        _sync_live_btn(btns)


# ── Figure ────────────────────────────────────────────────────────────────────

def _make_figure(gw_ip):
    fig = plt.figure(figsize=(16, 8), facecolor=BG_DARK)
    fig.suptitle("bandwatch — WiFi latency & band monitor",
                 color="white", fontsize=13, fontweight="bold",
                 x=0.01, ha="left", y=0.986)

    # ── Button row ──
    def _add_btn(left, width, label, bg):
        ax  = fig.add_axes([left, 0.928, width, 0.052])
        btn = Button(ax, label, color=bg, hovercolor="#5a5a8a")
        btn.label.set_color("white")
        btn.label.set_fontsize(9)
        return btn

    btns = {
        "start": _add_btn(0.17, 0.08, "▶  Start",   "#2a4a2a"),
        "stop":  _add_btn(0.26, 0.08, "■  Stop",    "#4a2a2a"),
        "pause": _add_btn(0.35, 0.10, "⏸  Pause",   "#2a3a4a"),
        "live":  _add_btn(0.87, 0.11, "● Live",     "#2a4a2a"),
    }

    # ── Control panel (left strip) ──
    ax_ctrl = fig.add_axes([0.01, 0.08, 0.14, 0.835])
    ax_ctrl.set_facecolor(BG_PANEL)
    ax_ctrl.set_xticks([]); ax_ctrl.set_yticks([])
    for sp in ax_ctrl.spines.values():
        sp.set_edgecolor("#333355")
    ax_ctrl.text(0.5, 0.97, "Ping target", transform=ax_ctrl.transAxes,
                 ha="center", va="top", color="white", fontsize=9, fontweight="bold")

    # Radio buttons
    ax_radio = fig.add_axes([0.02, 0.50, 0.12, 0.34])
    ax_radio.set_facecolor(BG_PANEL)
    radio = RadioButtons(ax_radio, list(_targets.keys()), activecolor=COL_5)
    for lbl in radio.labels:
        lbl.set_color("white")
        lbl.set_fontsize(8)

    # Custom IP label + TextBox
    ax_ctrl.text(0.5, 0.44, "Custom IP / hostname", transform=ax_ctrl.transAxes,
                 ha="center", va="center", color="#aaaacc", fontsize=8)
    ax_tb = fig.add_axes([0.02, 0.295, 0.12, 0.055])
    textbox = TextBox(ax_tb, "", initial="")
    textbox.text_disp.set_color("white")
    textbox.text_disp.set_fontsize(8)

    # Gateway info
    gw_str = gw_ip if gw_ip else "not detected"
    ax_ctrl.text(0.5, 0.10, f"Gateway:\n{gw_str}", transform=ax_ctrl.transAxes,
                 ha="center", va="center", color="#888899", fontsize=7)
    ax_ctrl.text(0.5, 0.03, "press Enter to apply", transform=ax_ctrl.transAxes,
                 ha="center", va="bottom", color="#555566", fontsize=6)

    # ── Main graph ──
    ax_main = fig.add_axes([0.17, 0.09, 0.51, 0.825])
    ax_main.set_facecolor(BG_GRAPH)
    ax_main.tick_params(colors="#cccccc", labelsize=8)
    ax_main.set_ylabel("Latency (ms)", color="#cccccc", fontsize=9)
    ax_main.set_xlabel("Time", color="#cccccc", fontsize=9)
    for sp in ax_main.spines.values():
        sp.set_edgecolor("#333355")
    ax_main.grid(True, color=COL_GRID, linewidth=0.5, alpha=0.9, zorder=0)
    ax_main.set_axisbelow(True)
    ax_main.xaxis.set_major_locator(mdates.AutoDateLocator())
    ax_main.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S"))
    plt.setp(ax_main.xaxis.get_majorticklabels(), rotation=30, ha="right", fontsize=7)

    # Seed with empty time window so the grid is visible immediately
    now = mdates.date2num(datetime.datetime.now())
    window = LIVE_WINDOW_SECS / 86400
    ax_main.set_xlim(now - window, now + window * 0.02)
    ax_main.set_ylim(0, 200)

    legend_els = [
        mpatches.Patch(facecolor=COL_24,  label="2.4 GHz", alpha=0.6),
        mpatches.Patch(facecolor=COL_5,   label="5 GHz",   alpha=0.6),
        Line2D([0], [0], color=COL_DROP,  marker="x", linestyle="None",
               markersize=8, label="Drop"),
        Line2D([0], [0], color=COL_PAUSE, linestyle="--", linewidth=1.5,
               label="Pause / Resume"),
    ]
    ax_main.legend(handles=legend_els, loc="upper left",
                   facecolor=BG_DARK, labelcolor="white", framealpha=0.8, fontsize=8)

    lat_line,    = ax_main.plot([], [], color=COL_LINE, linewidth=1.2, zorder=4, alpha=0.9)
    drop_scatter = ax_main.scatter([], [], color=COL_DROP, marker="x",
                                   s=60, zorder=5, linewidths=1.5)

    status = ax_main.text(
        0.99, 0.96, "Press  ▶ Start  to begin",
        transform=ax_main.transAxes, ha="right", va="top",
        color="white", fontsize=9,
        bbox=dict(facecolor=BG_DARK, alpha=0.75, edgecolor="none", pad=3),
        zorder=6,
    )

    # ── Text log panel (right strip) ──
    ax_log = fig.add_axes([0.69, 0.08, 0.30, 0.835])
    ax_log.set_facecolor(BG_PANEL)
    ax_log.set_xticks([]); ax_log.set_yticks([])
    for sp in ax_log.spines.values():
        sp.set_edgecolor("#333355")
    ax_log.text(0.5, 0.975, "Ping log", transform=ax_log.transAxes,
                ha="center", va="top", color="white", fontsize=9, fontweight="bold")
    ax_log.text(0.04, 0.945, "HH:MM:SS  Band      Ch     ms",
                transform=ax_log.transAxes, ha="left", va="top",
                color="#444466", fontsize=6.5, fontfamily="monospace")
    ax_log.axhline(y=0.935, xmin=0.02, xmax=0.98, color="#333355", linewidth=0.8)
    log_text = ax_log.text(
        0.04, 0.925, "",
        transform=ax_log.transAxes, ha="left", va="top",
        color="#cccccc", fontsize=7, fontfamily="monospace",
    )

    return fig, ax_main, lat_line, drop_scatter, status, radio, textbox, btns, log_text


# ── Animation update ──────────────────────────────────────────────────────────

def _update(frame, ax, lat_line, drop_scatter, status, log_text):
    global _band_spans, _pause_lines, _pause_texts

    with _lock:
        t_snap    = list(_times)
        lat_snap  = list(_latencies)
        band_snap = list(_bands)
        log_snap  = list(_text_log)

    # Always update the log
    log_text.set_text(
        '\n'.join(reversed(log_snap)) if log_snap else "— no data yet —"
    )

    if len(t_snap) < 2:
        state_str = _state["v"].upper()
        status.set_text(f"{state_str}   (waiting for data...)")
        return lat_line, drop_scatter, status, log_text

    dt_snap = [datetime.datetime.fromtimestamp(t) for t in t_snap]

    # ── Latency line & drop markers ──
    good_xs, good_ys, drop_xs = [], [], []
    for dt, lat in zip(dt_snap, lat_snap):
        if lat is None:
            drop_xs.append(dt)
        else:
            good_xs.append(dt)
            good_ys.append(lat)

    lat_line.set_data(good_xs, good_ys)

    cur_ymax = max(good_ys) if good_ys else 100
    drop_y   = cur_ymax * 1.10

    if drop_xs:
        drop_scatter.set_offsets([[mdates.date2num(d), drop_y] for d in drop_xs])
    else:
        drop_scatter.set_offsets([[mdates.date2num(dt_snap[0]), -9999]])

    # ── Y limits ──
    y_top = cur_ymax * 1.25 + 20
    ax.set_ylim(0, y_top)

    # ── X limits (only scroll when following live) ──
    if _follow_live["v"]:
        now    = mdates.date2num(datetime.datetime.now())
        window = LIVE_WINDOW_SECS / 86400
        _prog_xlim["v"] = True
        ax.set_xlim(now - window, now + window * 0.02)
        _prog_xlim["v"] = False

    ax.xaxis_date()
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S"))
    plt.setp(ax.xaxis.get_majorticklabels(), rotation=30, ha="right", fontsize=7)

    # ── Band background spans ──
    for s in _band_spans:
        try: s.remove()
        except Exception: pass
    _band_spans.clear()

    dt_num    = [mdates.date2num(d) for d in dt_snap]
    seg_start = dt_num[0]
    seg_band  = band_snap[0]
    for i in range(1, len(dt_num)):
        if band_snap[i] != seg_band:
            sp = ax.axvspan(seg_start, dt_num[i], alpha=0.18,
                            color=BAND_COLOR.get(seg_band, COL_UNK), zorder=1, linewidth=0)
            _band_spans.append(sp)
            seg_start = dt_num[i]
            seg_band  = band_snap[i]
    sp = ax.axvspan(seg_start, dt_num[-1], alpha=0.18,
                    color=BAND_COLOR.get(seg_band, COL_UNK), zorder=1, linewidth=0)
    _band_spans.append(sp)

    # ── Pause / resume markers ──
    for obj in _pause_lines + _pause_texts:
        try: obj.remove()
        except Exception: pass
    _pause_lines.clear()
    _pause_texts.clear()

    blended = blended_transform_factory(ax.transData, ax.transAxes)
    for i, t in enumerate(_pause_events):
        x     = mdates.date2num(datetime.datetime.fromtimestamp(t))
        label = "Paused" if i % 2 == 0 else "Resumed"
        vl    = ax.axvline(x, color=COL_PAUSE, linestyle="--",
                           linewidth=1.5, alpha=0.85, zorder=3)
        txt   = ax.text(x, 0.97, label, transform=blended,
                        color=COL_PAUSE, fontsize=7, rotation=90,
                        ha="right", va="top", zorder=4)
        _pause_lines.append(vl)
        _pause_texts.append(txt)

    # ── Status bar ──
    cur_band = band_snap[-1] if band_snap else "?"
    cur_lat  = lat_snap[-1]
    lat_str  = f"{cur_lat} ms" if cur_lat is not None else "DROP"
    state_str = _state["v"].upper()
    tgt       = _current_target["key"]
    status.set_text(f"{state_str}   Band: {cur_band}   Latency: {lat_str}   Target: {tgt}")

    return lat_line, drop_scatter, status, log_text


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    print("bandwatch starting...")
    print("Detecting gateway...", end=" ", flush=True)
    gw = detect_gateway()
    _targets["Gateway (auto)"] = gw
    print(f"found {gw}" if gw else "not detected — enter IP manually in the UI")

    threading.Thread(target=_poll_loop, daemon=True).start()

    fig, ax, lat_line, drop_scatter, status, radio, textbox, btns, log_text = _make_figure(gw)

    # Detect user-initiated pan/zoom → disable live follow
    ax.callbacks.connect("xlim_changed", lambda a: _on_xlim_changed(a, btns))

    # Buttons
    btns["start"].on_clicked(lambda e: _on_start(e, btns))
    btns["stop"].on_clicked(lambda e: _on_stop(e, btns))
    btns["pause"].on_clicked(lambda e: _on_pause_resume(e, btns))
    btns["live"].on_clicked(lambda e: _on_live_toggle(e, btns))

    # Ping target
    radio.on_clicked(lambda label: _current_target.update({"key": label}))

    # Custom IP (applied on Enter)
    def _on_ip_submit(text):
        _custom_ip["v"] = text.strip()
        _targets["Custom"] = text.strip() or None
    textbox.on_submit(_on_ip_submit)

    ani = animation.FuncAnimation(
        fig, _update,
        fargs=(ax, lat_line, drop_scatter, status, log_text),
        interval=800,
        blit=False,
        cache_frame_data=False,
    )

    plt.show()


if __name__ == "__main__":
    main()
