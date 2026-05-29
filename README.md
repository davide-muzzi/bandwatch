# bandwatch

Real-time WiFi latency monitor that tracks which band (2.4 GHz / 5 GHz) you're on and correlates it with ping spikes.

Useful for diagnosing routers that aggressively roam between bands, causing brief disconnections even when speeds look fine.

## What it shows

- **Latency line** — rolling 5-minute ping history
- **Colored background** — red = 2.4 GHz, blue = 5 GHz; band switches are immediately visible
- **Drop markers** — red × at the top of the graph when a ping times out completely
- **Status bar** — current band, latency, and active ping target

## Requirements

- Windows (uses `netsh` and `ping`)
- Python 3.8+
- matplotlib

## Setup

```
pip install matplotlib
python bandwatch.py
```

## Usage

Pick a ping target from the left panel:

| Target | What it tests |
|---|---|
| Gateway (auto) | Just the WiFi hop — isolates the radio link from ISP issues |
| 8.8.8.8 | Full internet path (Google DNS) |
| 1.1.1.1 | Full internet path (Cloudflare DNS) |

The gateway option is the most useful for diagnosing band-switching problems since it removes ISP variability from the picture.
