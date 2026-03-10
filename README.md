# POSE — Live Motion Analysis System

Real-time pose analysis pipeline supporting both LAN and remote/4G connections.

```
Phone (PWA) ──► [4G / WiFi / Tunnel] ──► Backend (MediaPipe) ──► Dashboard (Browser)
```

---

## Two Network Modes

### LAN Mode (same WiFi)
Phone and backend on the same network. Connect via `ws://192.168.x.x:8765`.

### Remote / 4G Mode (different networks)
Phone on 4G/mobile, backend on a separate network. Use a tunnel to expose the backend:

```bash
# Option 1: ngrok (free tier available)
ngrok http 8765
# → Gives you: wss://abc123.ngrok.io

# Option 2: Cloudflare Tunnel (free)
cloudflared tunnel --url http://localhost:8765
# → Gives you: wss://random-name.trycloudflare.com

# Option 3: Tailscale (free, peer-to-peer VPN)
# Install on both devices, connect via Tailscale IP
# → ws://100.x.x.x:8765
```

The PWA accepts `wss://` URLs directly — just paste the tunnel URL and hit Start.

---

## Quick Start

### 1. Start the backend
```bash
cd backend
pip install -r requirements.txt
python server.py --mode pwa
```

### 2. Serve the phone PWA
```bash
cd pwa

# For LAN — if phone and server share WiFi:
python -m http.server 8080

# For 4G / Remote — you need HTTPS for camera access:
# Option A: Use ngrok for the PWA too:
npx serve -p 8080 & ngrok http 8080
# Option B: Use mkcert for local certs:
mkcert -install && mkcert localhost YOUR_IP
npx serve --ssl-cert localhost+1.pem --ssl-key localhost+1-key.pem -p 8080
```

### 3. Serve the dashboard
```bash
cd frontend
python -m http.server 3000
```

### 4. Connect everything
1. Open the PWA URL on your phone
2. Enter the backend WebSocket URL:
   - LAN: `ws://192.168.x.x:8765`
   - Remote: `wss://your-tunnel-url.ngrok.io`
3. Tap **Start Streaming**
4. Open `http://localhost:3000` on your computer
5. Connect the dashboard to `ws://localhost:8765`

---

## 4G-Specific Features

The PWA is built for unreliable mobile networks:

**Adaptive Bitrate** — When enabled (on by default), the PWA monitors RTT, buffer depth, and frame drop rate every 3 seconds. It automatically degrades quality, FPS, and resolution when the network struggles, and recovers when conditions improve.

**Exponential Backoff Reconnection** — If the connection drops (tunnel hiccup, cell tower handoff, subway), the PWA reconnects automatically with increasing delays (1s → 1.5s → 2.3s → ... up to 30s), with jitter to avoid thundering herd. Resets on successful reconnect. Handles up to 50 retry attempts before giving up.

**Network Quality Indicator** — Real-time 4-bar signal display based on measured RTT (not signal strength). LAN (<50ms), Good (<100ms), Fair (<200ms), Poor (<500ms), Bad (>500ms).

**Smart Frame Dropping** — The buffer threshold is tighter on poor networks (150KB vs 500KB on LAN), so frames are proactively skipped rather than queuing up and causing latency spikes.

**Network Event Handling** — Listens to browser `online`/`offline` events to immediately reconnect when 4G comes back after a dead zone, and resets the backoff counter.

**Page Visibility Handling** — Re-acquires wake lock and checks connection when the app comes back to foreground (e.g., after switching apps).

---

## Architecture

```
┌──────────────────┐
│   Phone (PWA)    │
│                  │  Binary JPEG frames
│  Camera capture  │  ────────────────────►  ┌──────────────────┐
│  Adaptive quality│                         │    Backend        │
│  RTT monitoring  │  ◄─── JSON pong ─────── │    server.py      │
│  Auto-reconnect  │                         │                  │
└──────────────────┘                         │  MediaPipe Pose  │
                                             │  33 landmarks    │
       ┌───── 4G / WiFi / Tunnel ──────┐    │  8 joint angles  │
       │  ngrok / cloudflared / VPN    │    │                  │
       └───────────────────────────────┘    └────────┬─────────┘
                                                      │
                                               JSON + base64 JPEG
                                                      │
                                             ┌────────▼─────────┐
                                             │    Dashboard      │
                                             │    frontend/      │
                                             │                  │
                                             │  Live video      │
                                             │  Skeleton overlay │
                                             │  Joint angles    │
                                             │  Data recording  │
                                             └──────────────────┘
```

---

## Backend CLI Options

```bash
python server.py --mode pwa              # PWA direct (default)
python server.py --mode stream --stream 0 # Webcam test
python server.py --mode stream --stream rtmp://localhost:1935/live/phone
```

| Flag           | Default | Description                              |
|----------------|---------|------------------------------------------|
| `--mode`       | `pwa`   | `pwa` or `stream`                        |
| `--stream`     | —       | Video source URL for stream mode         |
| `--host`       | `0.0.0.0` | WebSocket bind address                |
| `--port`       | `8765`  | WebSocket port                           |
| `--fps`        | `20`    | Max analysis FPS                         |
| `--quality`    | `70`    | Output JPEG quality                      |
| `--width`      | `640`   | Processing frame width                   |
| `--complexity` | `1`     | MediaPipe: 0=lite, 1=full, 2=heavy       |

---

## Performance Guide

| Network          | PWA Settings              | Backend Settings                 |
|------------------|---------------------------|----------------------------------|
| Strong WiFi/LAN  | 15-20fps, 480p, q65       | `--fps 20 --complexity 1`       |
| Good 4G          | 10fps, 480p, q55, adaptive| `--fps 15 --complexity 1`       |
| Weak 4G / 3G     | 5fps, 240p, q30, adaptive | `--fps 10 --complexity 0`       |
| Unstable cellular | 5fps, 240p, q20, adaptive | `--fps 5 --complexity 0 --width 320` |

The adaptive mode handles most of this automatically — set your preferred max values and it will degrade gracefully.

---

## HTTPS for Camera Access

Browsers require a secure context (HTTPS) to access `getUserMedia`. Solutions:

| Method | Effort | Best For |
|--------|--------|----------|
| `localhost` | None | Testing on the same machine |
| ngrok | Low | Quick remote testing — gives HTTPS for free |
| Cloudflare Tunnel | Low | Same as ngrok, free |
| mkcert | Medium | Permanent local HTTPS certs |
| Let's Encrypt + VPS | Medium | Production deployment |
| Install as PWA | Low | Some browsers allow camera in installed PWAs |

---

## Troubleshooting

| Issue | Fix |
|-------|-----|
| Camera blocked on phone | Must serve PWA over HTTPS (see above) |
| Can't connect on 4G | Use a tunnel (ngrok/cloudflared) — phone can't reach LAN IPs |
| Very high latency on 4G | Enable adaptive mode, lower initial resolution to 240p |
| Frequent disconnects | Normal on 4G — auto-reconnect handles this. Check signal. |
| ngrok says "too many connections" | Free tier limits apply. Use cloudflared or tailscale instead. |
| Dashboard shows no frames | Ensure phone PWA connected first (it's the frame source) |
| Wake lock not working | Some browsers don't support it. Keep screen on manually. |

---

## File Structure

```
project/
├── README.md
├── backend/
│   ├── server.py            # Dual-mode pose analysis server
│   └── requirements.txt
├── frontend/
│   └── index.html           # Analysis dashboard
└── pwa/
    ├── index.html           # Phone camera PWA (4G-ready)
    ├── manifest.json        # PWA install manifest
    ├── sw.js                # Service worker
    ├── icon-192.png
    └── icon-512.png
```
