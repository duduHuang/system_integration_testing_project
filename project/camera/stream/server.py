#!/usr/bin/env python3

"""@brief Serve two live GStreamer cameras as HTTP multipart JPEG.

@details Uses only Python's standard library. Each camera owns a subprocess
and a condition-protected latest frame; no historical frame queue is kept.

Derived from Jeff's vendor/technexion-ar0234/camera-stream_20261202/server.py
(kept unmodified there). Change: --encoder nvjpeg (default) moves color
conversion and JPEG encoding to the Jetson VIC/NVJPG engines, because the
original CPU pipeline saturated the CPU (2026-12-02, dog on 10.8.140.110).
"""

import argparse
import json
import logging
import signal
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Camera:
    """@brief Own one capture process and its synchronized latest JPEG.

    @details Frame, sequence, arrival time, and running state share a lock.
    The reader owns stdout; stop terminates the process and joins the reader.
    """

    def __init__(
        self,
        device: str,
        width: int,
        height: int,
        fps: int,
        pixel_format: str,
        quality: int,
        encoder: str = "nvjpeg",
    ) -> None:
        """@brief Start capture and a daemon frame reader.

        @param device V4L2 device path passed literally to GStreamer.
        @param width Requested capture width in pixels.
        @param height Requested capture height in pixels.
        @param fps Requested capture frames per second.
        @param pixel_format GStreamer raw format supported by the camera.
        @param quality JPEG quality from 0 through 100.
        @param encoder "nvjpeg" (Jetson VIC + NVJPG hardware) or "software"
        (videoconvert + jpegenc on the CPU, the original pipeline).
        @throws OSError If GStreamer cannot be started.
        @details Captures the requested native mode without scaling or
        rate conversion. A leaky queue drops frames if encoding falls behind.
        Child stderr is inherited by the server log.
        """
        self.condition = threading.Condition()
        self.frame = b""
        self.sequence = 0
        self.arrival = 0.0
        self.running = True
        self.device = device
        if encoder == "nvjpeg":
            # nvvidconv: UYVY -> I420 on the VIC engine, into NVMM memory;
            # nvjpegenc: JPEG on the NVJPG engine. Keeps both off the CPU.
            encode = [
                "nvvidconv",
                "!",
                "video/x-raw(memory:NVMM),format=I420",
                "!",
                "nvjpegenc",
                f"quality={quality}",
            ]
        else:
            encode = [
                "videoconvert",
                "!",
                "video/x-raw,format=I420",
                "!",
                "jpegenc",
                f"quality={quality}",
            ]
        command = [
            "gst-launch-1.0",
            "-q",
            "v4l2src",
            f"device={device}",
            "io-mode=mmap",
            "do-timestamp=true",
            "!",
            f"video/x-raw,format={pixel_format},width={width},"
            f"height={height},framerate={fps}/1",
            "!",
            "queue",
            "leaky=downstream",
            "max-size-buffers=1",
            "max-size-bytes=0",
            "max-size-time=0",
            "!",
            *encode,
            "!",
            "multipartmux",
            "boundary=frame",
            "!",
            "fdsink",
            "fd=1",
            "sync=false",
        ]
        self.process = subprocess.Popen(command, stdout=subprocess.PIPE)
        self.reader = threading.Thread(target=self.read_frames, daemon=True)
        self.reader.start()

    def read_frames(self) -> None:
        """@brief Publish length-delimited JPEG parts from child stdout.

        @details Bounds headers and frame size; EOF or malformed data marks
        capture stopped and wakes clients. Frames replace the previous frame.
        """
        try:
            stream = self.process.stdout
            if stream is None:
                raise RuntimeError("Capture stdout is unavailable")
            while True:
                line = stream.readline(4097)
                if not line:
                    break
                if len(line) > 4096:
                    raise ValueError("Oversized multipart line")
                if line.strip() != b"--frame":
                    continue
                length = 0
                for _ in range(16):
                    header = stream.readline(4097)
                    if not header or len(header) > 4096:
                        raise ValueError("Invalid multipart header")
                    if header in (b"\r\n", b"\n"):
                        break
                    if header.lower().startswith(b"content-length:"):
                        length = int(header.split(b":", 1)[1])
                else:
                    raise ValueError("Too many multipart headers")
                if not 0 < length <= 4 * 1024 * 1024:
                    raise ValueError("Invalid JPEG length")
                frame = stream.read(length)
                if len(frame) != length:
                    raise EOFError("Truncated JPEG")
                if not frame.startswith(b"\xff\xd8"):
                    raise ValueError("Invalid JPEG marker")
                with self.condition:
                    self.frame = frame
                    self.sequence += 1
                    self.arrival = time.monotonic()
                    self.condition.notify_all()
        except (OSError, ValueError, EOFError, RuntimeError):
            logging.exception("Capture reader failed: %s", self.device)
        finally:
            with self.condition:
                self.running = False
                self.condition.notify_all()

    def stop(self) -> None:
        """@brief Terminate capture, close stdout, and wake waiting clients.

        @details Escalates to kill after three seconds and joins the reader.
        """
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.reader.join(timeout=3)
        if self.process.stdout is not None:
            self.process.stdout.close()


class Server(ThreadingHTTPServer):
    """@brief HTTP listener owning camera references shared by handlers.

    @details Owns cameras and configured width, height, and target fps.
    Daemon request threads do not delay capture cleanup on shutdown.
    """

    daemon_threads = True
    cameras: list[Camera]
    width: int
    height: int
    fps: int
    encoder: str


class Handler(BaseHTTPRequestHandler):
    """@brief Serve a two-camera viewer, status, and latest-frame streams."""

    server: Server

    def do_GET(self) -> None:
        """@brief Serve the viewer, favicon, status, or either camera stream.

        @details Streams wait for new frames and skip frames for slow clients.
        Sends 204 for the empty favicon, 503 for stale capture, and 404 for
        unknown routes. Socket writes
        time out after five seconds; disconnected clients release their thread.
        """
        self.connection.settimeout(5)
        if self.path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            return
        if self.path == "/":
            body = (
                '<!doctype html><html lang="en"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width">'
                '<link rel="icon" href="data:,">'
                "<title>Cameras</title><style>"
                "body{margin:0;background:#181818;color:white;"
                "font-family:sans-serif}"
                "h1,p{margin:16px}"
                "main{display:grid;"
                "grid-template-columns:repeat(2,minmax(0,1fr));"
                "width:100%;gap:0}"
                "section{min-width:0}h2{margin:12px 16px}"
                "img{display:block;width:100%;height:auto;"
                "aspect-ratio:16/9;object-fit:contain}</style>"
                f"<h1>Cameras</h1><p>{self.server.width} × "
                f"{self.server.height} · target {self.server.fps} FPS"
                f" · encoder {self.server.encoder}</p>"
                "<main><section><h2>Camera 0</h2>"
                '<img src="/cam0.mjpg" alt="Camera 0"></section>'
                "<section><h2>Camera 1</h2>"
                '<img src="/cam1.mjpg" alt="Camera 1"></section></main>'
                "</html>"
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/status":
            status = []
            for camera in self.server.cameras:
                with camera.condition:
                    status.append(
                        {
                            "device": camera.device,
                            "frames": camera.sequence,
                            "running": camera.running,
                            "age_seconds": (
                                round(time.monotonic() - camera.arrival, 3)
                                if camera.arrival
                                else None
                            ),
                        }
                    )
            body = json.dumps(status).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        routes = {"/cam0.mjpg": 0, "/cam1.mjpg": 1}
        if self.path not in routes:
            self.send_error(404)
            return
        camera = self.server.cameras[routes[self.path]]
        with camera.condition:
            if not camera.running or time.monotonic() - camera.arrival > 5:
                self.send_error(503, "Camera frames unavailable")
                return
        self.send_response(200)
        self.send_header(
            "Content-Type", "multipart/x-mixed-replace; boundary=frame"
        )
        self.send_header("Cache-Control", "no-store, no-cache")
        self.end_headers()
        sequence = -1
        try:
            while True:
                with camera.condition:
                    camera.condition.wait_for(
                        lambda: (
                            camera.sequence != sequence or not camera.running
                        ),
                        timeout=5,
                    )
                    if not camera.running or camera.sequence == sequence:
                        return
                    sequence, frame = camera.sequence, camera.frame
                header = (
                    "--frame\r\nContent-Type: image/jpeg\r\n"
                    f"Content-Length: {len(frame)}\r\n\r\n"
                ).encode()
                self.wfile.write(header + frame + b"\r\n")
        except (OSError, TimeoutError):
            return


def main() -> None:
    """@brief Bind the HTTP listener, start cameras, and clean up on exit.

    @throws OSError If the listener or a capture process cannot start.
    @details --local-ip selects a local listening address; --host is an alias.
    Capture options select two devices, native raw mode, and JPEG quality.
    Invalid numeric options exit before opening devices or binding a port.
    The default 0.0.0.0 listens on all IPv4 interfaces. SIGINT and SIGTERM
    unwind the server and stop both children.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--local-ip",
        "--host",
        dest="host",
        default="0.0.0.0",
        help="Local IPv4 address to bind (default: all interfaces)",
    )
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument(
        "--devices", nargs=2, default=["/dev/video0"]#, "/dev/video1"]
    )
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--pixel-format", default="UYVY")
    parser.add_argument("--quality", type=int, default=70)
    parser.add_argument(
        "--encoder",
        choices=["nvjpeg", "software"],
        default="nvjpeg",
        help="nvjpeg = Jetson hardware JPEG (default); "
        "software = original CPU videoconvert + jpegenc",
    )
    args = parser.parse_args()
    if min(args.width, args.height, args.fps) <= 0:
        parser.error("width, height, and fps must be positive")
    if not 0 <= args.quality <= 100:
        parser.error("quality must be between 0 and 100")
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    logging.basicConfig(level=logging.INFO)
    server = Server((args.host, args.port), Handler)
    server.cameras = []
    server.width, server.height, server.fps = args.width, args.height, args.fps
    server.encoder = args.encoder
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        for device in args.devices:
            server.cameras.append(
                Camera(
                    device,
                    args.width,
                    args.height,
                    args.fps,
                    args.pixel_format,
                    args.quality,
                    args.encoder,
                )
            )
        logging.info(
            "Viewer listening on %s:%s (encoder %s)",
            args.host,
            args.port,
            args.encoder,
        )
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        for camera in server.cameras:
            camera.stop()
        server.server_close()


if __name__ == "__main__":
    main()
