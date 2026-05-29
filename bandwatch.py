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

import matplotlib
import matplotlib.pyplot as plt
import matplotlib.animation as animation
import matplotlib.patches as mpatches
from matplotlib.widgets import RadioButtons
from matplotlib.lines import Line2D
import datetime

# ── Config ──────────────────────────────────────────────────────────────────
SAMPLE_INTERVAL = 1.0    # seconds between samples
MAX_POINTS      = 300    # rolling window size (300 = 5 min)
PING_TIMEOUT_MS = 3000   # ms until a ping is considered dropped

# ── Colors ───────────────────────────────────────────────────────────────────
BG_DARK   = "#1a1a2e"
BG_GRAPH  = "#0f0f1a"
COL_24    = "#ff6b6b"   # 2.4 GHz band
COL_5     = "#4dabf7"   # 5 GHz band
COL_UNK   = "#888888"   # unknown band
COL_LINE  = "#e8e8e8"   # latency line
COL_DROP  = "#ff4444"   # dropped ping markers

BAND_COLOR = {"2.4 GHz": COL_24, "5 GHz": COL_5, "Unknown": COL_UNK}

# ── Shared state ─────────────────────────────────────────────────────────────
_lock       = threading.Lock()
_times      = deque(maxlen=MAX_POINTS)   # float (epoch seconds)
_latencies  = deque(maxlen=MAX_POINTS)   # int ms or None for drop
_bands      = deque(maxlen=MAX_POINTS)   # str

_current_target = {"key": "Gateway (auto)"}
_targets = {
    "Gateway (auto)": None,   # resolved at startup
    "8.8.8.8":        "8.8.8.8",
    "1.1.1.1":        "1.1.1.1",
}
_band_spans = []   # axvspan objects; cleared each frame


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
            text=True, timeout=5
        )
        for line in out.splitlines():
            if re.match(r"\s+Channel\s*:", line):
                m = re.search(r":\s*(\d+)", line)
                if m:
                    ch = int(m.group(1))
                    band = "5 GHz" if ch > 14 else "2.4 GHz"
                    return band, ch
    except Exception:
        pass
    return "Unknown", None


def ping(host, timeout_ms=PING_TIMEOUT_MS):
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
        t_start = time.time()

        key  = _current_target["key"]
        host = _targets.get(key)

        band, _ch = get_wifi_info()
        latency   = ping(host) if host else None

        with _lock:
            _times.append(time.time())
            _latencies.append(latency)
            _bands.append(band)

        elapsed = time.time() - t_start
        time.sleep(max(0.0, SAMPLE_INTERVAL - elapsed))


# ── Plot construction ─────────────────────────────────────────────────────────

def _make_figure():
    fig = plt.figure(figsize=(13, 6), facecolor=BG_DARK)
    fig.suptitle("bandwatch — WiFi latency & band monitor",
                 color="white", fontsize=13, fontweight="bold", y=0.97)

    # Layout: narrow left panel for controls, wide right panel for graph
    gs = fig.add_gridspec(
        1, 2, width_ratios=[1, 5],
        left=0.01, right=0.97, top=0.90, bottom=0.10, wspace=0.05
    )

    ax_ctrl = fig.add_subplot(gs[0])
    ax_main = fig.add_subplot(gs[1])

    # ── Control panel ──
    ax_ctrl.set_facecolor(BG_DARK)
    ax_ctrl.set_xticks([])
    ax_ctrl.set_yticks([])
    for spine in ax_ctrl.spines.values():
        spine.set_visible(False)
    ax_ctrl.set_title("Ping target", color="white", fontsize=9, pad=6)

    radio = RadioButtons(
        ax_ctrl,
        list(_targets.keys()),
        activecolor=COL_5,
    )
    for lbl in radio.labels:
        lbl.set_color("white")
        lbl.set_fontsize(9)

    # ── Main graph ──
    ax_main.set_facecolor(BG_GRAPH)
    ax_main.tick_params(colors="#cccccc", labelsize=8)
    ax_main.set_ylabel("Latency (ms)", color="#cccccc", fontsize=9)
    ax_main.set_xlabel("Time", color="#cccccc", fontsize=9)
    for spine in ax_main.spines.values():
        spine.set_edgecolor("#333355")

    # Legend
    legend_elements = [
        mpatches.Patch(facecolor=COL_24,  label="2.4 GHz", alpha=0.6),
        mpatches.Patch(facecolor=COL_5,   label="5 GHz",   alpha=0.6),
        Line2D([0], [0], color=COL_DROP, marker="x", linestyle="None",
               markersize=8, label="Drop"),
    ]
    ax_main.legend(handles=legend_elements, loc="upper left",
                   facecolor=BG_DARK, labelcolor="white",
                   framealpha=0.8, fontsize=8)

    latency_line, = ax_main.plot([], [], color=COL_LINE, linewidth=1.0,
                                  zorder=4, alpha=0.9)
    drop_scatter  = ax_main.scatter([], [], color=COL_DROP, marker="x",
                                    s=60, zorder=5, linewidths=1.5)

    status = ax_main.text(
        0.99, 0.96, "",
        transform=ax_main.transAxes, ha="right", va="top",
        color="white", fontsize=9,
        bbox=dict(facecolor=BG_DARK, alpha=0.75, edgecolor="none", pad=3),
        zorder=6,
    )

    return fig, ax_main, latency_line, drop_scatter, status, radio


# ── Animation update ──────────────────────────────────────────────────────────

def _update(frame, ax, lat_line, drop_scatter, status):
    global _band_spans

    with _lock:
        if len(_times) < 2:
            return lat_line, drop_scatter, status
        t_snap    = list(_times)
        lat_snap  = list(_latencies)
        band_snap = list(_bands)

    # Convert to datetime for x-axis labels
    dt_snap = [datetime.datetime.fromtimestamp(t) for t in t_snap]

    # Separate good pings from drops
    good_xs, good_ys = [], []
    drop_xs = []

    for dt, lat in zip(dt_snap, lat_snap):
        if lat is None:
            drop_xs.append(dt)
        else:
            good_xs.append(dt)
            good_ys.append(lat)

    # ── Latency line ──
    lat_line.set_data(good_xs, good_ys)

    # ── Drop markers: placed at top of current visible y range ──
    cur_ymax = max(good_ys, default=100)
    drop_y   = cur_ymax * 1.08
    if drop_xs:
        drop_scatter.set_offsets(
            [[matplotlib.dates.date2num(d), drop_y] for d in drop_xs]
        )
    else:
        drop_scatter.set_offsets([[matplotlib.dates.date2num(dt_snap[0]), -9999]])

    # ── Axes limits ──
    x_min = matplotlib.dates.date2num(dt_snap[0])
    x_max = matplotlib.dates.date2num(dt_snap[-1])
    if x_max <= x_min:
        x_max = x_min + matplotlib.dates.seconds(10)
    ax.set_xlim(x_min, x_max + (x_max - x_min) * 0.02)

    all_ys = good_ys if good_ys else [100]
    y_top  = max(all_ys) * 1.20 + 20
    ax.set_ylim(0, y_top)

    # Format x-axis as HH:MM:SS
    ax.xaxis_date()
    ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%H:%M:%S"))
    plt.setp(ax.xaxis.get_majorticklabels(), rotation=30, ha="right", fontsize=7)

    # ── Band background spans ──
    for span in _band_spans:
        try:
            span.remove()
        except Exception:
            pass
    _band_spans.clear()

    if band_snap:
        dt_num    = [matplotlib.dates.date2num(d) for d in dt_snap]
        seg_start = dt_num[0]
        seg_band  = band_snap[0]
        for i in range(1, len(dt_num)):
            if band_snap[i] != seg_band:
                color = BAND_COLOR.get(seg_band, COL_UNK)
                sp = ax.axvspan(seg_start, dt_num[i], alpha=0.18,
                                color=color, zorder=1, linewidth=0)
                _band_spans.append(sp)
                seg_start = dt_num[i]
                seg_band  = band_snap[i]
        # close the last segment
        color = BAND_COLOR.get(seg_band, COL_UNK)
        sp = ax.axvspan(seg_start, dt_num[-1], alpha=0.18,
                        color=color, zorder=1, linewidth=0)
        _band_spans.append(sp)

    # ── Status text ──
    cur_band = band_snap[-1] if band_snap else "?"
    cur_lat  = lat_snap[-1]
    lat_str  = f"{cur_lat} ms" if cur_lat is not None else "DROP"
    target   = _current_target["key"]
    status.set_text(f"Band: {cur_band}   Latency: {lat_str}   Target: {target}")

    return lat_line, drop_scatter, status


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    print("bandwatch starting...")
    print("Detecting gateway...", end=" ", flush=True)
    gw = detect_gateway()
    _targets["Gateway (auto)"] = gw
    if gw:
        print(f"found {gw}")
    else:
        print("not found — choose a different target in the UI")

    thread = threading.Thread(target=_poll_loop, daemon=True)
    thread.start()

    fig, ax, lat_line, drop_scatter, status, radio = _make_figure()

    def on_target_change(label):
        _current_target["key"] = label

    radio.on_clicked(on_target_change)

    ani = animation.FuncAnimation(
        fig,
        _update,
        fargs=(ax, lat_line, drop_scatter, status),
        interval=800,
        blit=False,
        cache_frame_data=False,
    )

    plt.show()


if __name__ == "__main__":
    main()
