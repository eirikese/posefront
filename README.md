# POSE — Live Motion Analysis System

Real-time pose analysis with two streaming options:

**Option A (Recommended):** Phone PWA → Backend → Dashboard  
**Option B:** Phone App → MediaMTX → Backend → Dashboard

---

## Architecture

### Option A — PWA Direct Mode (no streaming server needed)

```
┌──────────────┐   WebSocket (binary JPEG)   ┌──────────────┐   WebSocket (JSON)   ┌──────────────┐
│  Phone PWA   │ ────────────────────────►   │   Backend    │ ──────────────────►  │  Dashboard   │
│  (Browser)   │                             │  server.py   │                      │  (Browser)   │
│              │                             │  (MediaPipe) │                      │              │
└──────────────┘                             └──────────────┘                      └──────────────┘
    pwa/                                        backend/                              frontend/
```

### Option B — Stream Pull Mode

```
┌──────────┐  RTMP   ┌──────────┐  OpenCV  ┌──────────┐  WebSocket  ┌───────────┐
│  Phone   │ ──────► │ MediaMTX │ ───────► │ Backend  │ ──────────► │ Dashboard │
│  (Larix) │         │ (free)   │          │ server.py│             │ (Browser) │
└──────────┘         └──────────┘          └──────────┘             └───────────┘
```

---

## Quick Start — PWA Mode (Simplest)

```bash
# Terminal 1: Start backend in PWA mode
cd backend
pip install -r requirements.txt
python server.py --mode pwa

# Terminal 2: Serve the phone PWA (must use HTTPS for camera access — see below)
cd pwa
python -m http.server 8080

# Terminal 3: Serve the dashboard
cd frontend
python -m http.server 3000
```

1. On your phone browser, open `https://<BACKEND_IP>:8080`  
2. Enter the backend WebSocket URL: `ws://<BACKEND_IP>:8765`
3. Tap **Start Streaming**
4. On your computer, open `http://localhost:3000`
5. Connect to `ws://localhost:8765`

> **HTTPS Note:** Browsers require HTTPS to access the camera (except `localhost`).
> For local network use, the simplest options are:
> - Use `mkcert` to create a local trusted certificate
> - Use `npx serve --ssl-cert cert.pem --ssl-key key.pem -p 8080` 
> - Or install the PWA on your phone (some browsers allow camera in installed PWAs over HTTP on local network)

---

## 1. Phone PWA — Camera Capture App

The `pwa/` directory contains an installable Progressive Web App that:

- Captures the phone camera (front or rear)
- Sends JPEG frames directly to the backend via WebSocket binary messages
- Shows live preview with connection status, bandwidth, and frame rate
- Supports torch control, camera flip, and quality adjustment
- Keeps screen awake with Wake Lock API
- Skips frames automatically when the network buffer backs up
- Installable as a standalone app on Android/iOS

### PWA Settings

| Setting    | Options                | Notes                           |
|------------|------------------------|---------------------------------|
| FPS Target | 5, 10, 15, 20, 30     | 15 is a good balance            |
| Resolution | 320p, 480p, 640p, 960p| 480p recommended for WiFi       |
| Quality    | 10–95 (slider)         | 65 default, lower = less data   |
| Camera     | Front / Rear           | Switchable during stream        |

### Installing as PWA

**Android Chrome:** Menu → "Add to Home Screen" or "Install App"  
**iOS Safari:** Share → "Add to Home Screen"

---

## 2. Backend — Pose Analysis Server

### Install

```bash
cd backend
pip install -r requirements.txt
```

### Run — PWA Mode (default)

```bash
python server.py --mode pwa
```

The server waits for a WebSocket connection. The first client that sends binary data (the PWA) becomes the frame source. All other clients are viewers that receive analyzed results.

### Run — Stream Mode

```bash
# RTMP from MediaMTX
python server.py --mode stream --stream rtmp://localhost:1935/live/phone

# RTSP from MediaMTX
python server.py --mode stream --stream rtsp://localhost:8554/live/phone

# Local webcam (for testing)
python server.py --mode stream --stream 0
```

### CLI Options

| Flag           | Default    | Description                                   |
|----------------|------------|-----------------------------------------------|
| `--mode`       | `pwa`      | `pwa` = receive frames via WS, `stream` = pull|
| `--stream`     | (rtmp url) | Video source for stream mode                  |
| `--host`       | `0.0.0.0`  | WebSocket bind address                        |
| `--port`       | `8765`     | WebSocket port                                |
| `--fps`        | `20`       | Max analysis frames per second                |
| `--quality`    | `70`       | Output JPEG quality (1-100)                   |
| `--width`      | `640`      | Resize frame width for processing             |
| `--complexity` | `1`        | MediaPipe model: 0=lite, 1=full, 2=heavy      |

---

## 3. Dashboard — Web Frontend

### Serve

```bash
cd frontend
python -m http.server 3000
```

### Features

- Live annotated video with pose skeleton overlay
- 8 joint angle meters (shoulders, elbows, hips, knees)
- 3D landmark coordinate table with visibility indicators
- Real-time FPS and latency metrics
- Data recording → exports JSON for offline analysis
- Configurable overlay (skeleton / points / off)

---

## 4. Stream Mode Setup (Optional)

Only needed if using Option B instead of the PWA.

### Install MediaMTX

```bash
# Linux
wget https://github.com/bluenviron/mediamtx/releases/download/v1.9.3/mediamtx_v1.9.3_linux_amd64.tar.gz
tar xzf mediamtx_v1.9.3_linux_amd64.tar.gz
./mediamtx

# Docker
docker run --rm -p 1935:1935 -p 8554:8554 bluenviron/mediamtx:latest
```

### Phone Streaming Apps (free)

- **Larix Broadcaster** (Android/iOS) → stream to `rtmp://<IP>:1935/live/phone`
- **IP Webcam** (Android) → provides RTSP endpoint

---

## WebSocket Protocol

### PWA → Backend (binary)
Raw JPEG bytes sent as WebSocket binary frames.

### PWA → Backend (JSON control)
```json
{ "type": "stream_config", "fps": 15, "resolution": 480, "format": "jpeg" }
```

### Backend → Dashboard
```json
{
  "type": "pose_frame",
  "timestamp": 1710000000.123,
  "frame": "<base64 JPEG>",
  "pose_detected": true,
  "landmarks": [
    { "id": 0, "name": "nose", "x": 0.52, "y": 0.31, "z": -0.08, "visibility": 0.99 }
  ],
  "angles": {
    "left_elbow": 145.2,
    "right_elbow": 132.8,
    "left_knee": 170.5,
    "left_shoulder": 42.1,
    "right_shoulder": 38.7,
    "left_hip": 168.3,
    "right_hip": 165.9,
    "right_knee": 172.1
  },
  "connections": [[11, 12], [11, 13]],
  "fps": 19.8,
  "stream_connected": true,
  "mode": "pwa"
}
```

---

## Performance Tuning

| Scenario              | PWA Settings               | Backend Settings                    |
|-----------------------|----------------------------|-------------------------------------|
| Weak WiFi             | 10 fps, 320p, quality 40   | `--fps 10 --complexity 0`          |
| Balanced              | 15 fps, 480p, quality 65   | `--fps 20 --complexity 1`          |
| High accuracy         | 20 fps, 640p, quality 75   | `--fps 15 --complexity 2`          |
| Maximum speed         | 30 fps, 320p, quality 50   | `--fps 30 --complexity 0 --width 480` |

---

## Troubleshooting

| Issue                          | Fix                                                        |
|--------------------------------|------------------------------------------------------------|
| Camera not available in PWA    | Must use HTTPS (or localhost). See HTTPS note above.       |
| "Cannot connect" from PWA      | Check IP address, firewall, confirm backend is running     |
| High latency                   | Lower resolution/FPS in PWA, lower `--complexity`          |
| No pose detected               | Ensure full body is visible, try `--complexity 2`          |
| PWA won't install              | Serve over HTTPS with valid manifest.json                  |
| Frames dropping                | Reduce quality slider, check WiFi signal strength          |

---

## File Structure

```
project/
├── README.md
├── backend/
│   ├── server.py           # Dual-mode pose analysis server
│   └── requirements.txt
├── frontend/
│   └── index.html          # Dashboard viewer
└── pwa/
    ├── index.html          # Phone camera PWA
    ├── manifest.json       # PWA manifest
    ├── sw.js               # Service worker
    ├── icon-192.png
    └── icon-512.png
```
