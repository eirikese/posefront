"""
Live Pose Analysis Backend Server (Dual-Mode)
===============================================
Supports two input modes:

  MODE A — Stream Pull (RTMP/RTSP/webcam):
    Pulls video from a MediaMTX or other stream source via OpenCV.
    Viewers connect via WebSocket to receive analyzed frames.

  MODE B — PWA Direct (WebSocket push):
    The phone PWA sends JPEG frames directly over WebSocket as binary.
    No external streaming server needed.
    First connected client that sends binary data becomes the "source".

In both modes, all connected WebSocket clients receive:
  - Annotated video frames (JPEG)
  - Pose landmark data (33 points, 3D)
  - Joint angle calculations
  - FPS and latency metrics

Requirements:
    pip install mediapipe opencv-python websockets asyncio numpy

Usage:
    # Mode B: PWA direct (default, no stream server needed)
    python server.py --mode pwa

    # Mode A: Pull from RTMP/RTSP stream
    python server.py --mode stream --stream rtmp://localhost:1935/live/phone

    # Mode A: Local webcam
    python server.py --mode stream --stream 0
"""

import argparse
import asyncio
import base64
import json
import logging
import signal
import sys
import time
import threading
from collections import deque
from dataclasses import dataclass, field
from enum import Enum

import cv2
import mediapipe as mp
import numpy as np
import websockets

# ─── Configuration ───────────────────────────────────────────────────────────

class Mode(Enum):
    STREAM = "stream"
    PWA = "pwa"

@dataclass
class Config:
    mode: Mode = Mode.PWA
    stream_url: str = "rtmp://localhost:1935/live/phone"
    ws_host: str = "0.0.0.0"
    ws_port: int = 8765
    target_fps: int = 20
    jpeg_quality: int = 70
    frame_width: int = 640
    model_complexity: int = 1       # 0=lite, 1=full, 2=heavy
    min_detection_confidence: float = 0.5
    min_tracking_confidence: float = 0.5
    reconnect_delay: float = 3.0
    buffer_size: int = 2

# ─── Logging ─────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("pose-server")

# ─── Landmark Names & Connections ────────────────────────────────────────────

LANDMARK_NAMES = [
    "nose", "left_eye_inner", "left_eye", "left_eye_outer",
    "right_eye_inner", "right_eye", "right_eye_outer",
    "left_ear", "right_ear",
    "mouth_left", "mouth_right",
    "left_shoulder", "right_shoulder",
    "left_elbow", "right_elbow",
    "left_wrist", "right_wrist",
    "left_pinky", "right_pinky",
    "left_index", "right_index",
    "left_thumb", "right_thumb",
    "left_hip", "right_hip",
    "left_knee", "right_knee",
    "left_ankle", "right_ankle",
    "left_heel", "right_heel",
    "left_foot_index", "right_foot_index",
]

SKELETON_CONNECTIONS = [
    (11, 12), (11, 13), (13, 15), (15, 17), (15, 19), (15, 21),
    (12, 14), (14, 16), (16, 18), (16, 20), (16, 22),
    (11, 23), (12, 24), (23, 24),
    (23, 25), (25, 27), (27, 29), (27, 31),
    (24, 26), (26, 28), (28, 30), (28, 32),
]

# ─── Angle Helpers ───────────────────────────────────────────────────────────

def calc_angle(a, b, c):
    ba = np.array(a) - np.array(b)
    bc = np.array(c) - np.array(b)
    cosine = np.dot(ba, bc) / (np.linalg.norm(ba) * np.linalg.norm(bc) + 1e-8)
    return float(np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0))))

def compute_joint_angles(landmarks):
    pts = [(lm["x"], lm["y"], lm["z"]) for lm in landmarks]
    angles = {}
    try:
        angles["left_elbow"]     = calc_angle(pts[11], pts[13], pts[15])
        angles["right_elbow"]    = calc_angle(pts[12], pts[14], pts[16])
        angles["left_knee"]      = calc_angle(pts[23], pts[25], pts[27])
        angles["right_knee"]     = calc_angle(pts[24], pts[26], pts[28])
        angles["left_shoulder"]  = calc_angle(pts[13], pts[11], pts[23])
        angles["right_shoulder"] = calc_angle(pts[14], pts[12], pts[24])
        angles["left_hip"]       = calc_angle(pts[11], pts[23], pts[25])
        angles["right_hip"]      = calc_angle(pts[12], pts[24], pts[26])
    except (IndexError, ValueError):
        pass
    return angles

# ─── Stream Capture (Mode A) ────────────────────────────────────────────────

class StreamCapture:
    def __init__(self, config: Config):
        self.config = config
        self._buffer = deque(maxlen=config.buffer_size)
        self._lock = threading.Lock()
        self._running = False
        self._thread = None
        self._connected = False

    @property
    def connected(self):
        return self._connected

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=5)

    def get_frame(self):
        with self._lock:
            return self._buffer[-1] if self._buffer else None

    def _capture_loop(self):
        while self._running:
            url = self.config.stream_url
            try:
                url = int(url)
            except (ValueError, TypeError):
                pass

            log.info(f"Connecting to stream: {url}")
            cap = cv2.VideoCapture(url)
            if not cap.isOpened():
                log.warning(f"Cannot open stream, retrying in {self.config.reconnect_delay}s...")
                self._connected = False
                time.sleep(self.config.reconnect_delay)
                continue

            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            self._connected = True
            log.info("Stream connected!")

            while self._running and cap.isOpened():
                ret, frame = cap.read()
                if not ret:
                    log.warning("Frame read failed, reconnecting...")
                    break
                h, w = frame.shape[:2]
                if w > self.config.frame_width:
                    scale = self.config.frame_width / w
                    frame = cv2.resize(frame, (self.config.frame_width, int(h * scale)))
                with self._lock:
                    self._buffer.append(frame)

            cap.release()
            self._connected = False
            if self._running:
                time.sleep(self.config.reconnect_delay)

# ─── PWA Frame Buffer (Mode B) ──────────────────────────────────────────────

class PWAFrameBuffer:
    """
    Receives JPEG binary frames pushed from the phone PWA over WebSocket.
    Decodes them into OpenCV frames for the analyzer.
    """
    def __init__(self, config: Config):
        self.config = config
        self._frame = None
        self._lock = threading.Lock()
        self._connected = False
        self._source_ws = None
        self._frame_count = 0
        self._last_receive = 0

    @property
    def connected(self):
        return self._connected and (time.time() - self._last_receive < 5.0)

    def set_source(self, ws):
        self._source_ws = ws
        self._connected = True
        log.info("PWA source connected")

    def clear_source(self, ws):
        if self._source_ws == ws:
            self._source_ws = None
            self._connected = False
            self._frame = None
            log.info("PWA source disconnected")

    def is_source(self, ws):
        return self._source_ws == ws

    def has_source(self):
        return self._source_ws is not None

    def push_frame(self, jpeg_bytes):
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is not None:
            h, w = frame.shape[:2]
            if w > self.config.frame_width:
                scale = self.config.frame_width / w
                frame = cv2.resize(frame, (self.config.frame_width, int(h * scale)))
            with self._lock:
                self._frame = frame
                self._frame_count += 1
                self._last_receive = time.time()

    def get_frame(self):
        with self._lock:
            return self._frame

# ─── Pose Analyzer ───────────────────────────────────────────────────────────

class PoseAnalyzer:
    def __init__(self, config: Config):
        self.pose = mp.solutions.pose.Pose(
            static_image_mode=False,
            model_complexity=config.model_complexity,
            smooth_landmarks=True,
            min_detection_confidence=config.min_detection_confidence,
            min_tracking_confidence=config.min_tracking_confidence,
        )
        self.mp_drawing = mp.solutions.drawing_utils
        self.mp_pose = mp.solutions.pose

    def process(self, frame):
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        results = self.pose.process(rgb)

        landmarks_data = None
        angles = None

        if results.pose_landmarks:
            landmarks_data = []
            for i, lm in enumerate(results.pose_landmarks.landmark):
                landmarks_data.append({
                    "id": i,
                    "name": LANDMARK_NAMES[i] if i < len(LANDMARK_NAMES) else f"point_{i}",
                    "x": round(lm.x, 4),
                    "y": round(lm.y, 4),
                    "z": round(lm.z, 4),
                    "visibility": round(lm.visibility, 3),
                })
            angles = compute_joint_angles(landmarks_data)

            self.mp_drawing.draw_landmarks(
                frame,
                results.pose_landmarks,
                self.mp_pose.POSE_CONNECTIONS,
                landmark_drawing_spec=self.mp_drawing.DrawingSpec(
                    color=(0, 255, 170), thickness=2, circle_radius=3
                ),
                connection_drawing_spec=self.mp_drawing.DrawingSpec(
                    color=(0, 200, 255), thickness=2
                ),
            )

        return frame, landmarks_data, angles

# ─── Server ──────────────────────────────────────────────────────────────────

class PoseServer:
    def __init__(self, config: Config):
        self.config = config
        self.viewers = set()
        self.analyzer = PoseAnalyzer(config)
        self._running = False
        self._frame_count = 0
        self._fps_time = time.time()
        self._current_fps = 0.0

        if config.mode == Mode.STREAM:
            self.capture = StreamCapture(config)
            self.pwa_buffer = None
        else:
            self.capture = None
            self.pwa_buffer = PWAFrameBuffer(config)

    def get_frame(self):
        if self.capture:
            return self.capture.get_frame()
        elif self.pwa_buffer:
            return self.pwa_buffer.get_frame()
        return None

    def is_connected(self):
        if self.capture:
            return self.capture.connected
        elif self.pwa_buffer:
            return self.pwa_buffer.connected
        return False

    async def register_viewer(self, ws):
        self.viewers.add(ws)
        log.info(f"Viewer connected ({len(self.viewers)} total)")

    async def unregister_viewer(self, ws):
        self.viewers.discard(ws)
        log.info(f"Viewer disconnected ({len(self.viewers)} total)")

    async def handler(self, ws, path=None):
        is_source = False
        await self.register_viewer(ws)

        try:
            async for msg in ws:
                # Binary = JPEG frame from PWA source
                if isinstance(msg, (bytes, bytearray)):
                    if self.pwa_buffer is not None:
                        if not self.pwa_buffer.has_source():
                            self.pwa_buffer.set_source(ws)
                            is_source = True
                            await self.unregister_viewer(ws)
                            log.info("PWA client promoted to source")
                        if self.pwa_buffer.is_source(ws):
                            self.pwa_buffer.push_frame(msg)
                    continue

                # Text = JSON control message
                try:
                    data = json.loads(msg)
                    msg_type = data.get("type", "")

                    if msg_type == "stream_config":
                        log.info(f"Source config: fps={data.get('fps')}, res={data.get('resolution')}")
                        if self.pwa_buffer and not self.pwa_buffer.has_source():
                            self.pwa_buffer.set_source(ws)
                            is_source = True
                            await self.unregister_viewer(ws)
                            log.info("PWA client registered as source via config")

                    elif msg_type == "ping":
                        # RTT measurement — echo back immediately
                        try:
                            await ws.send(json.dumps({
                                "type": "pong",
                                "t": data.get("t"),
                            }))
                        except Exception:
                            pass

                    elif msg_type == "config":
                        if "target_fps" in data:
                            self.config.target_fps = int(data["target_fps"])
                        if "jpeg_quality" in data:
                            self.config.jpeg_quality = int(data["jpeg_quality"])

                except json.JSONDecodeError:
                    pass

        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            if is_source and self.pwa_buffer:
                self.pwa_buffer.clear_source(ws)
            else:
                await self.unregister_viewer(ws)

    async def broadcast(self, message):
        if not self.viewers:
            return
        dead = set()
        for ws in self.viewers:
            try:
                await ws.send(message)
            except websockets.exceptions.ConnectionClosed:
                dead.add(ws)
        self.viewers -= dead

    async def analysis_loop(self):
        log.info("Analysis loop started")
        last_frame_id = None

        while self._running:
            frame = self.get_frame()
            if frame is None:
                await asyncio.sleep(0.05)
                continue

            if not self.viewers:
                await asyncio.sleep(0.1)
                continue

            frame_id = id(frame)
            if frame_id == last_frame_id:
                await asyncio.sleep(0.01)
                continue
            last_frame_id = frame_id

            t0 = time.time()
            annotated, landmarks, angles = self.analyzer.process(frame)

            _, buf = cv2.imencode(
                ".jpg", annotated,
                [cv2.IMWRITE_JPEG_QUALITY, self.config.jpeg_quality]
            )
            frame_b64 = base64.b64encode(buf).decode("utf-8")

            self._frame_count += 1
            elapsed = time.time() - self._fps_time
            if elapsed >= 1.0:
                self._current_fps = self._frame_count / elapsed
                self._frame_count = 0
                self._fps_time = time.time()

            payload = json.dumps({
                "type": "pose_frame",
                "timestamp": time.time(),
                "frame": frame_b64,
                "pose_detected": landmarks is not None,
                "landmarks": landmarks,
                "angles": angles,
                "connections": SKELETON_CONNECTIONS,
                "fps": round(self._current_fps, 1),
                "stream_connected": self.is_connected(),
                "mode": self.config.mode.value,
            })

            await self.broadcast(payload)

            process_time = time.time() - t0
            target_interval = 1.0 / max(self.config.target_fps, 1)
            sleep_time = max(0, target_interval - process_time)
            await asyncio.sleep(sleep_time)

    async def run(self):
        self._running = True
        if self.capture:
            self.capture.start()

        server = await websockets.serve(
            self.handler,
            self.config.ws_host,
            self.config.ws_port,
            max_size=10 * 1024 * 1024,
            ping_interval=20,
            ping_timeout=60,
        )

        mode_label = "PWA Direct" if self.config.mode == Mode.PWA else f"Stream ({self.config.stream_url})"
        log.info(f"")
        log.info(f"  ┌──────────────────────────────────────────────┐")
        log.info(f"  │  POSE Analysis Server                        │")
        log.info(f"  │  Mode: {mode_label:<39s}│")
        log.info(f"  │  WebSocket: ws://{self.config.ws_host}:{self.config.ws_port:<24s}│")
        log.info(f"  │  Target FPS: {str(self.config.target_fps):<32s}│")
        log.info(f"  │  Model complexity: {str(self.config.model_complexity):<26s}│")
        log.info(f"  └──────────────────────────────────────────────┘")
        log.info(f"")

        if self.config.mode == Mode.PWA:
            log.info("Awaiting PWA source connection (first binary sender becomes source)...")
            log.info("Dashboard viewers connect to the same ws:// address.")
        else:
            log.info("Dashboard viewers connect to ws://%s:%d", self.config.ws_host, self.config.ws_port)

        analysis_task = asyncio.create_task(self.analysis_loop())
        stop = asyncio.get_event_loop().create_future()

        def shutdown(sig):
            log.info(f"Received {sig.name}, shutting down...")
            self._running = False
            stop.set_result(None)

        for sig in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_event_loop().add_signal_handler(sig, lambda s=sig: shutdown(s))

        try:
            await stop
        except asyncio.CancelledError:
            pass
        finally:
            if self.capture:
                self.capture.stop()
            analysis_task.cancel()
            server.close()
            await server.wait_closed()
            log.info("Server stopped.")

# ─── Entry Point ─────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Live Pose Analysis Server (Dual-Mode)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # PWA mode — phone sends frames via WebSocket (no streaming server needed):
  python server.py --mode pwa

  # Stream mode — pull from RTMP:
  python server.py --mode stream --stream rtmp://localhost:1935/live/phone

  # Stream mode — local webcam:
  python server.py --mode stream --stream 0
        """
    )
    parser.add_argument("--mode", default="pwa", choices=["pwa", "stream"],
                        help="'pwa' = phone sends frames via WebSocket, 'stream' = pull RTMP/RTSP")
    parser.add_argument("--stream", default="rtmp://localhost:1935/live/phone",
                        help="Stream URL for 'stream' mode")
    parser.add_argument("--host", default="0.0.0.0", help="WebSocket bind address")
    parser.add_argument("--port", type=int, default=8765, help="WebSocket port")
    parser.add_argument("--fps", type=int, default=20, help="Target analysis FPS")
    parser.add_argument("--quality", type=int, default=70, help="JPEG output quality (1-100)")
    parser.add_argument("--width", type=int, default=640, help="Frame resize width")
    parser.add_argument("--complexity", type=int, default=1, choices=[0, 1, 2],
                        help="MediaPipe model: 0=lite, 1=full, 2=heavy")

    args = parser.parse_args()

    config = Config(
        mode=Mode(args.mode),
        stream_url=args.stream,
        ws_host=args.host,
        ws_port=args.port,
        target_fps=args.fps,
        jpeg_quality=args.quality,
        frame_width=args.width,
        model_complexity=args.complexity,
    )

    server = PoseServer(config)
    asyncio.run(server.run())


if __name__ == "__main__":
    main()
