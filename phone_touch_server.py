"""Ultra-low-latency USB/LAN phone multi-touch controller over HTTP + RFC6455 WebSocket."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import socket
import struct
import subprocess
from typing import Any

from scrcpy_client import TouchMux, find_adb

logger = logging.getLogger(__name__)

WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

PHONE_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="id">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>Waydroid MLBB Touch Pad</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; -webkit-tap-highlight-color: transparent; }
  html, body {
    width: 100%; height: 100%; overflow: hidden;
    background: #000; color: #aaa; font-family: system-ui, sans-serif;
    touch-action: none; user-select: none; -webkit-user-select: none;
  }
  #wrap {
    width: 100vw; height: 100vh; display: flex;
    align-items: center; justify-content: center; position: relative;
  }
  #pad {
    position: relative; background: #040404;
    border: 1px solid #222; touch-action: none;
  }
  .btn-guide {
    position: absolute; transform: translate(-50%, -50%);
    border: 1px solid rgba(255,255,255,0.18); border-radius: 50%;
    color: rgba(255,255,255,0.38); font-size: 10px;
    display: flex; align-items: center; justify-content: center;
    pointer-events: none; text-align: center;
  }
  .btn-cancel {
    border: 2px dashed rgba(248,113,113,0.55);
    background: rgba(239,68,68,0.08);
    color: rgba(252,165,165,0.75);
    font-weight: 600;
  }
  .btn-map {
    border-radius: 8px;
    border: 1px dashed rgba(96,165,250,0.4);
    background: rgba(59,130,246,0.05);
    color: rgba(147,197,253,0.55);
  }
  .btn-small { font-size: 9px; border-color: rgba(255,255,255,0.12); color: rgba(255,255,255,0.28); }
  #bar {
    position: fixed; top: 6px; left: 50%; transform: translateX(-50%);
    z-index: 20; display: flex; gap: 8px; align-items: center;
    background: rgba(20,20,20,0.85); border: 1px solid #333;
    border-radius: 999px; padding: 4px 10px; font-size: 11px;
  }
  #bar button {
    background: #1f2937; color: #e5e7eb; border: 1px solid #374151;
    border-radius: 999px; padding: 3px 9px; font-size: 11px;
  }
  .ok { color: #4ade80; }
  .bad { color: #f87171; }
</style>
</head>
<body>
<div id="bar">
  <span id="status" class="bad">Connecting...</span>
  <button id="fsBtn" type="button">Fullscreen</button>
  <button id="guideBtn" type="button">Guides</button>
</div>
<div id="wrap"><div id="pad"></div></div>
<script>
const CFG = __CONFIG_JSON__;
const pad = document.getElementById("pad");
const statusEl = document.getElementById("status");
const fsBtn = document.getElementById("fsBtn");
const guideBtn = document.getElementById("guideBtn");
let showGuides = true;

function layoutPad() {
  const vw = window.innerWidth, vh = window.innerHeight;
  const targetRatio = CFG.width / CFG.height;
  let pw = vw, ph = vw / targetRatio;
  if (ph > vh) { ph = vh; pw = vh * targetRatio; }
  pad.style.width = pw + "px";
  pad.style.height = ph + "px";
}

function renderGuides() {
  pad.innerHTML = "";
  if (!showGuides) return;
  const labels = {
    joystick_center: ["MOVE", 84, 84, ""],
    basic_attack: ["ATK", 64, 64, ""],
    minion_attack: ["MIN", 44, 44, ""],
    turret_attack: ["TUR", 44, 44, ""],
    skill1: ["S1", 52, 52, ""],
    skill2: ["S2", 52, 52, ""],
    skill3: ["S3", 52, 52, ""],
    spell: ["SPL", 44, 44, ""],
    cancel_cast: ["BATAL", 66, 66, "btn-cancel"],
    recall: ["RCL", 36, 36, ""],
    regen: ["REG", 36, 36, ""],
    upgrade1: ["+1", 28, 28, "btn-small"],
    upgrade2: ["+2", 28, 28, "btn-small"],
    upgrade3: ["+3", 28, 28, "btn-small"],
    shop: ["SHOP", 34, 34, ""],
    scoreboard: ["TAB", 34, 34, ""],
    settings: ["SET", 34, 34, ""],
  };
  for (const [k, pair] of Object.entries(CFG.hud)) {
    if (k === "minimap") {
      const el = document.createElement("div");
      el.className = "btn-guide btn-map";
      el.style.left = (pair[0] * 100) + "%";
      el.style.top = (pair[1] * 100) + "%";
      el.style.width = "17%";
      el.style.height = "28%";
      el.textContent = "MAP";
      pad.appendChild(el);
      continue;
    }
    if (!labels[k]) continue;
    const [txt, w, h, extra] = labels[k];
    const el = document.createElement("div");
    el.className = "btn-guide" + (extra ? " " + extra : "");
    el.style.left = (pair[0] * 100) + "%";
    el.style.top = (pair[1] * 100) + "%";
    el.style.width = w + "px";
    el.style.height = h + "px";
    el.textContent = txt;
    pad.appendChild(el);
  }
}

layoutPad();
renderGuides();
window.addEventListener("resize", layoutPad);

guideBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  showGuides = !showGuides;
  renderGuides();
});

fsBtn.addEventListener("click", async (e) => {
  e.stopPropagation();
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
      if (screen.orientation && screen.orientation.lock) {
        await screen.orientation.lock("landscape").catch(() => {});
      }
    } else {
      await document.exitFullscreen();
    }
    if (navigator.wakeLock) {
      navigator.wakeLock.request("screen").catch(() => {});
    }
  } catch (_) {}
});

let ws = null;
const slots = new Map();
const freeSlots = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9];

function allocSlot(id) {
  if (slots.has(id)) return slots.get(id);
  const s = freeSlots.length ? freeSlots.shift() : 9;
  slots.set(id, s);
  return s;
}
function freeSlot(id) {
  const s = slots.get(id);
  if (s === undefined) return null;
  slots.delete(id);
  if (!freeSlots.includes(s)) freeSlots.unshift(s);
  return s;
}

function toDeviceCoords(clientX, clientY) {
  const r = pad.getBoundingClientRect();
  const nx = Math.max(0, Math.min(1, (clientX - r.left) / Math.max(1, r.width)));
  const ny = Math.max(0, Math.min(1, (clientY - r.top) / Math.max(1, r.height)));
  return [Math.round(nx * (CFG.width - 1)), Math.round(ny * (CFG.height - 1))];
}

function sendEvent(kind, slot, x, y) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(kind + "," + slot + "," + x + "," + y);
  }
}

function connectWS() {
  const proto = location.protocol === "https:" ? "wss://" : "ws://";
  ws = new WebSocket(proto + location.host + "/ws");
  ws.onopen = () => {
    statusEl.textContent = "USB Ready (" + CFG.width + "x" + CFG.height + ")";
    statusEl.className = "ok";
  };
  ws.onclose = () => {
    statusEl.textContent = "Reconnecting...";
    statusEl.className = "bad";
    slots.clear();
    setTimeout(connectWS, 500);
  };
}
connectWS();

pad.addEventListener("touchstart", (e) => {
  e.preventDefault();
  for (const t of e.changedTouches) {
    const slot = allocSlot(t.identifier);
    const [x, y] = toDeviceCoords(t.clientX, t.clientY);
    sendEvent("d", slot, x, y);
  }
}, { passive: false });

pad.addEventListener("touchmove", (e) => {
  e.preventDefault();
  for (const t of e.changedTouches) {
    const slot = slots.get(t.identifier);
    if (slot === undefined) continue;
    const [x, y] = toDeviceCoords(t.clientX, t.clientY);
    sendEvent("m", slot, x, y);
  }
}, { passive: false });

function handleEnd(e) {
  e.preventDefault();
  for (const t of e.changedTouches) {
    const slot = freeSlot(t.identifier);
    if (slot === null) continue;
    const [x, y] = toDeviceCoords(t.clientX, t.clientY);
    sendEvent("u", slot, x, y);
  }
}
pad.addEventListener("touchend", handleEnd, { passive: false });
pad.addEventListener("touchcancel", handleEnd, { passive: false });
</script>
</body>
</html>
"""


def compute_ws_accept(sec_key: str) -> str:
    digest = hashlib.sha1((sec_key.strip() + WS_MAGIC).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def encode_ws_text_frame(text: str) -> bytes:
    payload = text.encode("utf-8")
    n = len(payload)
    if n < 126:
        header = struct.pack("!BB", 0x81, n)
    elif n < 65536:
        header = struct.pack("!BBH", 0x81, 126, n)
    else:
        header = struct.pack("!BBQ", 0x81, 127, n)
    return header + payload


async def read_ws_frame(reader: asyncio.StreamReader) -> tuple[int, bytes] | None:
    """Read one WebSocket frame; returns (opcode, payload) or None on EOF."""
    try:
        hdr = await reader.readexactly(2)
    except asyncio.IncompleteReadError:
        return None
    b1, b2 = hdr[0], hdr[1]
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]
    mask = await reader.readexactly(4) if masked else b""
    payload = bytearray(await reader.readexactly(length))
    if masked:
        for i in range(length):
            payload[i] ^= mask[i & 3]
    return opcode, bytes(payload)


def parse_touch_command(msg: str) -> tuple[str, int, int, int] | None:
    parts = msg.strip().split(",")
    if len(parts) != 4:
        return None
    kind = parts[0]
    if kind not in ("d", "m", "u"):
        return None
    try:
        slot = int(parts[1])
        x = int(parts[2])
        y = int(parts[3])
    except ValueError:
        return None
    return kind, slot, x, y


def setup_phone_adb_reverse(port: int, waydroid_serial: str) -> list[str]:
    """Attach `adb reverse` on any non-Waydroid USB phone device if present."""
    adb = find_adb()
    res = subprocess.run([adb, "devices"], capture_output=True, text=True, check=False)
    phones: list[str] = []
    for line in res.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            serial = parts[0]
            if serial != waydroid_serial and not serial.startswith("192.168.240."):
                subprocess.run(
                    [adb, "-s", serial, "reverse", f"tcp:{port}", f"tcp:{port}"],
                    capture_output=True,
                    check=False,
                )
                phones.append(serial)
    return phones


def get_local_ipv4s() -> list[str]:
    ips: list[str] = []
    res = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, check=False)
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 4:
            iface = parts[1]
            ip = parts[3].split("/")[0]
            if iface not in ("lo", "waydroid0", "docker0") and not ip.startswith("127."):
                ips.append(f"{iface}: {ip}")
    return ips


class PhoneTouchServer:
    """Async HTTP + WebSocket server forwarding phone browser multi-touch to TouchMux."""

    def __init__(self, touch: TouchMux, profile: dict[str, Any], host: str = "0.0.0.0", port: int = 8765) -> None:
        self.touch = touch
        self.profile = profile
        self.host = host
        self.port = port
        self._server: asyncio.AbstractServer | None = None

    def render_html(self) -> bytes:
        cfg = json.dumps(
            {"width": self.touch.width, "height": self.touch.height, "hud": self.profile["hud"]}
        )
        return PHONE_HTML_TEMPLATE.replace("__CONFIG_JSON__", cfg).encode("utf-8")

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        try:
            raw_req = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
            writer.close()
            return

        lines = raw_req.decode("utf-8", errors="replace").split("\r\n")
        request_line = lines[0].split()
        if len(request_line) < 2:
            writer.close()
            return
        path = request_line[1]
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        if path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
            sec_key = headers.get("sec-websocket-key", "")
            accept = compute_ws_accept(sec_key)
            resp = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            ).encode("ascii")
            writer.write(resp)
            await writer.drain()
            await self._ws_loop(reader, writer)
        else:
            body = self.render_html()
            resp = (
                "HTTP/1.1 200 OK\r\n"
                "Content-Type: text/html; charset=utf-8\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Cache-Control: no-store\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii") + body
            writer.write(resp)
            await writer.drain()
            writer.close()

    async def _ws_loop(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        logger.info("[+] Phone touch client connected")
        try:
            while True:
                frame = await read_ws_frame(reader)
                if frame is None:
                    break
                opcode, payload = frame
                if opcode == 0x8:  # close
                    break
                if opcode == 0x9:  # ping -> pong
                    writer.write(struct.pack("!BB", 0x8A, len(payload)) + payload)
                    await writer.drain()
                    continue
                if opcode == 0x1:  # text
                    cmd = parse_touch_command(payload.decode("utf-8", errors="replace"))
                    if cmd is None:
                        continue
                    kind, slot, x, y = cmd
                    if kind == "d":
                        self.touch.down(slot, x, y)
                    elif kind == "m":
                        self.touch.move(slot, x, y)
                    elif kind == "u":
                        self.touch.up(slot, x, y)
        except Exception as exc:
            logger.debug("Phone WS closed: %s", exc)
        finally:
            self.touch.release_all()
            logger.info("[-] Phone touch client disconnected")
            writer.close()

    async def serve(self, stop_event: asyncio.Event | None = None) -> None:
        self._server = await asyncio.start_server(self.handle_client, self.host, self.port)
        async with self._server:
            if stop_event is None:
                await self._server.serve_forever()
            else:
                await stop_event.wait()
