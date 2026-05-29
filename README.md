# bandwatch

Real-time WiFi latency monitor that tracks which band (2.4 GHz / 5 GHz) you're on and correlates it with ping spikes.

Useful for diagnosing routers that aggressively roam between bands, causing brief disconnections even when speeds look fine.

## Download

Grab the latest `bandwatch.exe` from [Releases](../../releases/latest) — no Python required.

## What it shows

- **Latency line** — rolling 2-minute live window with consistent spacing
- **Colored background** — red = 2.4 GHz, blue = 5 GHz; band switches are immediately visible
- **Drop markers** — red × when a ping times out completely
- **Pause markers** — gold dashed lines showing exactly when collection was paused and resumed
- **Ping log** — right panel with a live text feed of every ping (band, channel, latency)
- **Status bar** — current state, band, latency, and active ping target

## Controls

| Button | What it does |
|---|---|
| ▶ Start | Begins a fresh run, clearing all previous data |
| ■ Stop | Halts collection |
| ⏸ Pause / ▶ Resume | Freezes collection without resetting; markers appear on the graph at pause/resume points |
| ● Live | Auto-scrolls to the latest ping; click to toggle. Panning the graph disables it automatically |

## Ping targets

| Target | What it tests |
|---|---|
| Gateway (auto) | Just the WiFi hop — isolates the radio link from ISP issues |
| 8.8.8.8 | Full internet path (Google DNS) |
| 1.1.1.1 | Full internet path (Cloudflare DNS) |
| Custom | Any IP or hostname — type it in the box and press Enter |

The gateway option is the most useful for diagnosing band-switching problems since it removes ISP variability from the picture. If auto-detection fails, enter your router IP manually using the Custom option (usually `192.168.1.1` or `192.168.0.1`).

## Run from source

**Requirements:** Windows, Python 3.8+

```
pip install matplotlib
python bandwatch.py
```
