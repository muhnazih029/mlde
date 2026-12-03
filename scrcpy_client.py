"""ADB + scrcpy-server bridge and multi-touch pointer multiplexer."""

from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import threading
import time
from typing import Protocol

logger = logging.getLogger(__name__)

DEFAULT_SCRCPY_SERVER_PATH = (
    "/usr/share/waydroid-helper/waydroid_helper/controller/third_party/scrcpy-server"
)
SCRCPY_SERVER_REMOTE = "/data/local/tmp/scrcpy-server.jar"
SCRCPY_VERSION = "3.3.1"

CONTROL_MSG_INJECT_TOUCH = 2
ACTION_DOWN = 0
ACTION_UP = 1
ACTION_MOVE = 2
BUTTON_PRIMARY = 1


class TouchSink(Protocol):
    """Protocol for touch injection backends (real socket or test double)."""

    width: int
    height: int

    def send_touch(self, action: int, pointer_id: int, x: int, y: int) -> None: ...


def find_adb() -> str:
    """Locate the adb binary on PATH or standard Android SDK location."""
    candidates = [
        shutil.which("adb"),
        os.path.expanduser("~/android-sdk/platform-tools/adb"),
        "/usr/bin/adb",
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    raise FileNotFoundError("adb binary not found. Install android-tools or check PATH.")


def pack_touch_event(
    action: int,
    pointer_id: int,
    x: int,
    y: int,
    width: int,
    height: int,
) -> bytes:
    """Pack a scrcpy 3.3.1 INJECT_TOUCH_EVENT control message."""
    cx = max(0, min(width - 1, int(x)))
    cy = max(0, min(height - 1, int(y)))
    pressure = 0xFFFF if action in (ACTION_DOWN, ACTION_MOVE) else 0x0000
    action_button = BUTTON_PRIMARY
    buttons = BUTTON_PRIMARY if action in (ACTION_DOWN, ACTION_MOVE) else 0
    return struct.pack(
        ">BBQIIHHHII",
        CONTROL_MSG_INJECT_TOUCH,
        action,
        pointer_id,
        cx,
        cy,
        width,
        height,
        pressure,
        action_button,
        buttons,
    )


class ScrcpyTouchClient:
    """Connects to Waydroid via ADB and injects multi-touch via scrcpy-server."""

    def __init__(
        self,
        serial: str = "192.168.240.112:5555",
        forward_port: int = 27183,
        server_path: str = DEFAULT_SCRCPY_SERVER_PATH,
        adb_path: str | None = None,
    ) -> None:
        self.serial = serial
        self.forward_port = forward_port
        self.server_path = server_path
        self.adb = adb_path or find_adb()
        self.width = 1366
        self.height = 614
        self._sock: socket.socket | None = None
        self._server_proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._scid = f"{secrets.randbelow(0x7FFFFFFF):x}"

    def _run_adb(self, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
        cmd = [self.adb, "-s", self.serial, *args]
        return subprocess.run(cmd, capture_output=True, text=True, check=check)

    def connect(self) -> tuple[int, int]:
        """Connect ADB, detect screen resolution, push & launch scrcpy-server."""
        subprocess.run([self.adb, "connect", self.serial], capture_output=True, text=True, check=False)
        state = self._run_adb(["get-state"], check=False)
        if state.returncode != 0:
            raise RuntimeError(
                f"ADB device {self.serial} not ready ({state.stderr.strip()}). "
                "Pastikan Waydroid sudah jalan dan USB Debugging / ADB sudah di-Allow."
            )

        self.width, self.height = self._detect_resolution()
        logger.info("Waydroid resolution detected: %dx%d", self.width, self.height)

        if not os.path.isfile(self.server_path):
            raise FileNotFoundError(f"scrcpy-server not found at {self.server_path}")

        self._run_adb(["push", self.server_path, SCRCPY_SERVER_REMOTE])
        self._run_adb(["forward", "--remove", f"tcp:{self.forward_port}"], check=False)
        self._run_adb(
            ["forward", f"tcp:{self.forward_port}", f"localabstract:scrcpy_{self._scid}"]
        )

        server_cmd = [
            self.adb,
            "-s",
            self.serial,
            "shell",
            (
                f"CLASSPATH={SCRCPY_SERVER_REMOTE} app_process / com.genymobile.scrcpy.Server "
                f"{SCRCPY_VERSION} scid={self._scid} log_level=info "
                "video=false audio=false control=true tunnel_forward=true "
                "send_dummy_byte=true send_device_meta=false"
            ),
        ]
        self._server_proc = subprocess.Popen(
            server_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

        self._sock = self._connect_control_socket()
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        logger.info("Connected to scrcpy-server control socket on 127.0.0.1:%d", self.forward_port)
        return self.width, self.height

    def _detect_resolution(self) -> tuple[int, int]:
        res = self._run_adb(["shell", "dumpsys", "window", "displays"], check=False)
        match = re.search(r"cur=(\d+)x(\d+)", res.stdout)
        if match:
            return int(match.group(1)), int(match.group(2))
        wm = self._run_adb(["shell", "wm", "size"], check=False)
        match = re.search(r"(\d+)x(\d+)", wm.stdout)
        if match:
            return int(match.group(1)), int(match.group(2))
        logger.warning("Could not detect resolution; falling back to %dx%d", self.width, self.height)
        return self.width, self.height

    def _connect_control_socket(self, timeout_s: float = 15.0) -> socket.socket:
        deadline = time.monotonic() + timeout_s
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            if self._server_proc and self._server_proc.poll() is not None:
                out = self._server_proc.stdout.read() if self._server_proc.stdout else ""
                raise RuntimeError(f"scrcpy-server exited early:\n{out.strip()}")
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(1.0)
            try:
                sock.connect(("127.0.0.1", self.forward_port))
                # scrcpy sends 1 dummy byte when tunnel_forward=true once server socket accepts
                dummy = sock.recv(1)
                if dummy:
                    sock.settimeout(None)
                    return sock
                last_err = EOFError("scrcpy-server socket closed before dummy byte")
                sock.close()
            except OSError as exc:
                last_err = exc
                sock.close()
            time.sleep(0.15)
        raise RuntimeError(f"Timed out connecting to scrcpy-server socket: {last_err}")

    def send_touch(self, action: int, pointer_id: int, x: int, y: int) -> None:
        packet = pack_touch_event(action, pointer_id, x, y, self.width, self.height)
        with self._lock:
            if self._sock is None:
                return
            try:
                self._sock.sendall(packet)
            except OSError as exc:
                logger.error("Failed sending touch packet: %s", exc)

    def close(self) -> None:
        with self._lock:
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None
        if self._server_proc is not None:
            self._server_proc.terminate()
            try:
                self._server_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._server_proc.kill()
            self._server_proc = None
        try:
            self._run_adb(["forward", "--remove", f"tcp:{self.forward_port}"], check=False)
        except Exception:
            pass


class TouchMux:
    """Tracks active multi-touch pointers and guarantees safe DOWN/MOVE/UP sequencing."""

    def __init__(self, sink: TouchSink) -> None:
        self.sink = sink
        self._lock = threading.Lock()
        self._active: dict[int, tuple[int, int]] = {}

    @property
    def width(self) -> int:
        return self.sink.width

    @property
    def height(self) -> int:
        return self.sink.height

    def down(self, pointer_id: int, x: int, y: int) -> None:
        with self._lock:
            cx = max(0, min(self.sink.width - 1, int(round(x))))
            cy = max(0, min(self.sink.height - 1, int(round(y))))
            if pointer_id in self._active:
                self.sink.send_touch(ACTION_UP, pointer_id, *self._active[pointer_id])
            self._active[pointer_id] = (cx, cy)
            self.sink.send_touch(ACTION_DOWN, pointer_id, cx, cy)

    def move(self, pointer_id: int, x: int, y: int) -> None:
        with self._lock:
            if pointer_id not in self._active:
                return
            cx = max(0, min(self.sink.width - 1, int(round(x))))
            cy = max(0, min(self.sink.height - 1, int(round(y))))
            prev_x, prev_y = self._active[pointer_id]
            if cx == prev_x and cy == prev_y:
                return
            self._active[pointer_id] = (cx, cy)
            self.sink.send_touch(ACTION_MOVE, pointer_id, cx, cy)

    def up(self, pointer_id: int, x: int | None = None, y: int | None = None) -> None:
        with self._lock:
            if pointer_id not in self._active:
                return
            px, py = self._active.pop(pointer_id)
            cx = max(0, min(self.sink.width - 1, int(round(x)))) if x is not None else px
            cy = max(0, min(self.sink.height - 1, int(round(y)))) if y is not None else py
            self.sink.send_touch(ACTION_UP, pointer_id, cx, cy)

    def tap(self, pointer_id: int, x: int, y: int, duration_s: float = 0.03) -> None:
        self.down(pointer_id, x, y)
        time.sleep(duration_s)
        self.up(pointer_id, x, y)

    def release_all(self) -> None:
        with self._lock:
            items = list(self._active.items())
            self._active.clear()
        for pointer_id, (x, y) in items:
            self.sink.send_touch(ACTION_UP, pointer_id, x, y)
