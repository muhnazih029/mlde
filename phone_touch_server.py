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
from pathlib import Path
from typing import Any

from config import DEFAULT_CONFIG_PATH, save_profile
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
    position: relative; background: #030303;
    border: 1px solid #1f1f1f; touch-action: none;
  }
  .btn-guide {
    position: absolute; transform: translate(-50%, -50%);
    border: 1px solid rgba(255,255,255,0.20); border-radius: 50%;
    color: rgba(255,255,255,0.42); font-size: 10px;
    display: flex; align-items: center; justify-content: center;
    pointer-events: none; text-align: center; line-height: 1.1;
  }
  .btn-move {
    border: 1px dashed rgba(74,222,128,0.32);
    background: rgba(34,197,94,0.03);
    color: rgba(134,239,172,0.50);
  }
  .btn-cancel {
    border: 2px dashed rgba(248,113,113,0.65);
    background: rgba(239,68,68,0.10);
    color: rgba(254,202,202,0.85);
    font-weight: 700;
  }
  .btn-map {
    border-radius: 8px;
    border: 1px dashed rgba(96,165,250,0.45);
    background: rgba(59,130,246,0.06);
    color: rgba(147,197,253,0.60);
  }
  .btn-shop-box {
    border-radius: 10px;
    border: 1px dashed rgba(255,255,255,0.28);
    background: rgba(255,255,255,0.02);
  }
  .btn-shop-slot {
    border: 1px solid rgba(255,255,255,0.18);
    background: rgba(255,255,255,0.025);
    color: rgba(255,255,255,0.35);
    font-size: 9px;
  }
  .btn-modal-buy {
    border-radius: 8px;
    border: 2px solid rgba(250,204,21,0.65);
    background: rgba(234,179,8,0.10);
    color: rgba(254,240,138,0.9);
    font-weight: 700;
  }
  .btn-modal-close {
    border-radius: 8px;
    border: 2px solid rgba(248,113,113,0.75);
    background: rgba(239,68,68,0.14);
    color: rgba(254,202,202,0.95);
    font-weight: 700;
  }
  .btn-small { font-size: 9px; border-color: rgba(255,255,255,0.14); color: rgba(255,255,255,0.32); }
  .editable { pointer-events: auto !important; border-color: rgba(56,189,248,0.85) !important; }
  #bar {
    position: fixed; top: 5px; left: 50%; transform: translateX(-50%);
    z-index: 20; display: flex; gap: 6px; align-items: center;
    background: rgba(18,18,18,0.86); border: 1px solid #333;
    border-radius: 999px; padding: 3px 9px; font-size: 11px;
  }
  #bar button {
    background: #1f2937; color: #e5e7eb; border: 1px solid #374151;
    border-radius: 999px; padding: 2px 8px; font-size: 11px;
  }
  #bar button.active { background: #0284c7; border-color: #38bdf8; color: #fff; }
  .ok { color: #4ade80; }
  .bad { color: #f87171; }
</style>
</head>
<body>
<div id="bar">
  <span id="status" class="bad">Connecting...</span>
  <button id="fsBtn" type="button">Fullscreen</button>
  <button id="fitBtn" type="button" class="active">Nyaman</button>
  <button id="guideBtn" type="button">Guides</button>
  <button id="modalBtn" type="button" style="display:none">Tutup Shop</button>
  <button id="editBtn" type="button">Geser</button>
  <button id="resetBtn" type="button" style="display:none">Reset</button>
</div>
<div id="wrap"><div id="pad"></div></div>
<script>
const CFG = __CONFIG_JSON__;
const INITIAL_HUD = JSON.parse(JSON.stringify(CFG.hud));
const SHOP_BOUNDS = { xMin: 0.06, xMax: 0.95, yMin: 0.06, yMax: 0.94 };

const pad = document.getElementById("pad");
const statusEl = document.getElementById("status");
const fsBtn = document.getElementById("fsBtn");
const fitBtn = document.getElementById("fitBtn");
const guideBtn = document.getElementById("guideBtn");
const modalBtn = document.getElementById("modalBtn");
const editBtn = document.getElementById("editBtn");
const resetBtn = document.getElementById("resetBtn");

let showGuides = true;
let editMode = false;
let shopModalOpen = false;
let padLayoutMode = "comfy"; // "comfy" (84% width) | "full" (100%) | "fit" (aspect ratio)

function layoutPad() {
  const vw = window.innerWidth, vh = window.innerHeight;
  if (padLayoutMode === "comfy") {
    const targetRatio = CFG.width / CFG.height;
    const w = targetRatio < 1.5 ? Math.round(vw * 0.84) : vw;
    pad.style.width = w + "px";
    pad.style.height = vh + "px";
    return;
  }
  if (padLayoutMode === "full") {
    pad.style.width = vw + "px";
    pad.style.height = vh + "px";
    return;
  }
  const targetRatio = CFG.width / CFG.height;
  let pw = vw, ph = vw / targetRatio;
  if (ph > vh) { ph = vh; pw = vh * targetRatio; }
  pad.style.width = pw + "px";
  pad.style.height = ph + "px";
}

function addGuideEl(key, txt, nx, ny, w, h, extraCls, unitPx = true) {
  const el = document.createElement("div");
  el.className = "btn-guide" + (extraCls ? " " + extraCls : "") + (editMode && key ? " editable" : "");
  el.dataset.hudKey = key;
  el.style.left = (nx * 100) + "%";
  el.style.top = (ny * 100) + "%";
  el.style.width = unitPx ? (w + "px") : w;
  el.style.height = unitPx ? (h + "px") : h;
  el.innerHTML = txt;
  if (editMode && key) {
    el.addEventListener("touchstart", (e) => {
      e.preventDefault();
      e.stopPropagation();
    }, { passive: false });
    el.addEventListener("touchmove", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const t = e.changedTouches[0];
      const r = pad.getBoundingClientRect();
      const px = Math.max(0, Math.min(1, (t.clientX - r.left) / Math.max(1, r.width)));
      const py = Math.max(0, Math.min(1, (t.clientY - r.top) / Math.max(1, r.height)));
      CFG.hud[key] = [Number(px.toFixed(4)), Number(py.toFixed(4))];
      el.style.left = (px * 100) + "%";
      el.style.top = (py * 100) + "%";
    }, { passive: false });
    el.addEventListener("touchend", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (ws && ws.readyState === WebSocket.OPEN && CFG.hud[key]) {
        ws.send("save," + key + "," + CFG.hud[key][0] + "," + CFG.hud[key][1]);
      }
    }, { passive: false });
  }
  pad.appendChild(el);
}

function renderShopModal() {
  const closePos = CFG.hud.shop_close || [0.915, 0.085];
  const buyPos = CFG.hud.shop_buy || [0.815, 0.875];
  addGuideEl("", "", 0.50, 0.50, ((SHOP_BOUNDS.xMax - SHOP_BOUNDS.xMin) * 100) + "%", ((SHOP_BOUNDS.yMax - SHOP_BOUNDS.yMin) * 100) + "%", "btn-shop-box", false);

  const cats = ["REC", "ATK", "MAG", "DEF", "MOV", "JGL", "ROAM"];
  cats.forEach((c, idx) => {
    addGuideEl("", c, 0.145, 0.15 + idx * 0.095, 34, 34, "btn-shop-slot");
  });

  for (let r = 0; r < 2; r++) {
    for (let col = 0; col < 4; col++) {
      addGuideEl("", "•", 0.27 + col * 0.115, 0.24 + r * 0.18, 42, 42, "btn-shop-slot");
    }
  }

  addGuideEl("shop_buy", "BUY / PRIO", buyPos[0], buyPos[1], 110, 44, "btn-modal-buy");
  addGuideEl("shop_close", "CLOSE [X]", closePos[0], closePos[1], 68, 42, "btn-modal-close");
}

function renderGuides() {
  pad.innerHTML = "";
  modalBtn.style.display = shopModalOpen ? "inline-block" : "none";
  resetBtn.style.display = editMode ? "inline-block" : "none";
  if (!showGuides) return;

  if (shopModalOpen) {
    renderShopModal();
    return;
  }

  const labels = {
    joystick_center: ["MOVE<br><span style='font-size:8px'>(bebas kiri)</span>", 144, 144, "btn-move"],
    basic_attack: ["ATK", 72, 72, ""],
    minion_attack: ["MIN", 48, 48, ""],
    turret_attack: ["TUR", 48, 48, ""],
    skill1: ["S1", 56, 56, ""],
    skill2: ["S2", 56, 56, ""],
    skill3: ["S3", 56, 56, ""],
    spell: ["SPL", 46, 46, ""],
    cancel_cast: ["BATAL", 70, 70, "btn-cancel"],
    recall: ["RCL", 40, 40, ""],
    regen: ["REG", 40, 40, ""],
    upgrade1: ["+1", 30, 30, "btn-small"],
    upgrade2: ["+2", 30, 30, "btn-small"],
    upgrade3: ["+3", 30, 30, "btn-small"],
    shop: ["SHOP", 42, 42, ""],
    scoreboard: ["TAB", 38, 38, ""],
    settings: ["SET", 38, 38, ""],
    ping_attack: ["ATK!", 34, 34, "btn-small"],
    ping_retreat: ["RET!", 34, 34, "btn-small"],
    ping_gather: ["GTH!", 34, 34, "btn-small"],
  };
  for (const [k, pair] of Object.entries(CFG.hud)) {
    if (k === "minimap") {
      addGuideEl(k, "MAP", pair[0], pair[1], "14.5%", "28.5%", "btn-map", false);
      continue;
    }
    if (!labels[k]) continue;
    const [txt, w, h, extra] = labels[k];
    addGuideEl(k, txt, pair[0], pair[1], w, h, extra, true);
  }
}

layoutPad();
renderGuides();
window.addEventListener("resize", layoutPad);

fitBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  const order = ["comfy", "full", "fit"];
  const labels = { comfy: "Nyaman", full: "Full HP", fit: "Fit Rasio" };
  padLayoutMode = order[(order.indexOf(padLayoutMode) + 1) % order.length];
  fitBtn.classList.toggle("active", padLayoutMode !== "fit");
  fitBtn.textContent = labels[padLayoutMode];
  layoutPad();
});

guideBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  showGuides = !showGuides;
  renderGuides();
});

modalBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  shopModalOpen = false;
  renderGuides();
});

editBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  editMode = !editMode;
  editBtn.classList.toggle("active", editMode);
  editBtn.textContent = editMode ? "Selesai" : "Geser";
  renderGuides();
});

resetBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  CFG.hud = JSON.parse(JSON.stringify(INITIAL_HUD));
  renderGuides();
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send("reset_hud," + JSON.stringify(INITIAL_HUD));
  }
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
let lastPingSent = 0;
let lastLatencyMs = null;
let pingTimer = null;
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

function toNormAndDeviceCoords(clientX, clientY) {
  const r = pad.getBoundingClientRect();
  const nx = Math.max(0, Math.min(1, (clientX - r.left) / Math.max(1, r.width)));
  const ny = Math.max(0, Math.min(1, (clientY - r.top) / Math.max(1, r.height)));
  return [nx, ny, Math.round(nx * (CFG.width - 1)), Math.round(ny * (CFG.height - 1))];
}

function hitNorm(nx, ny, key, radiusNorm) {
  const p = CFG.hud[key];
  if (!p) return false;
  return Math.hypot(nx - p[0], ny - p[1]) <= radiusNorm;
}

function maybeSwitchModal(nx, ny) {
  if (editMode) return;
  if (!shopModalOpen) {
    if (hitNorm(nx, ny, "shop", 0.048)) {
      shopModalOpen = true;
      renderGuides();
    }
    return;
  }
  const closePos = CFG.hud.shop_close || [0.915, 0.085];
  const insideShop = (
    nx >= SHOP_BOUNDS.xMin && nx <= SHOP_BOUNDS.xMax &&
    ny >= SHOP_BOUNDS.yMin && ny <= SHOP_BOUNDS.yMax
  );
  const hitClose = Math.hypot(nx - closePos[0], ny - closePos[1]) <= 0.065;
  if (!insideShop || hitClose) {
    shopModalOpen = false;
    renderGuides();
  }
}

function sendEvent(kind, slot, x, y) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(kind + "," + slot + "," + x + "," + y);
  }
}

function updateStatusText() {
  const msText = lastLatencyMs !== null ? (" · " + lastLatencyMs + "ms") : "";
  statusEl.textContent = "USB Ready (" + CFG.width + "x" + CFG.height + ")" + msText;
  statusEl.className = "ok";
}

function connectWS() {
  const proto = location.protocol === "https:" ? "wss://" : "ws://";
  ws = new WebSocket(proto + location.host + "/ws");
  ws.onopen = () => {
    lastLatencyMs = null;
    updateStatusText();
    if (pingTimer) clearInterval(pingTimer);
    pingTimer = setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        lastPingSent = performance.now();
        ws.send("p");
      }
    }, 2000);
  };
  ws.onmessage = (ev) => {
    if (ev.data === "p" && lastPingSent > 0) {
      lastLatencyMs = Math.max(0, Math.round(performance.now() - lastPingSent));
      updateStatusText();
    }
  };
  ws.onclose = () => {
    if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
    statusEl.textContent = "Reconnecting...";
    statusEl.className = "bad";
    slots.clear();
    setTimeout(connectWS, 500);
  };
}
connectWS();

pad.addEventListener("touchstart", (e) => {
  if (editMode) return;
  e.preventDefault();
  for (const t of e.changedTouches) {
    const slot = allocSlot(t.identifier);
    const [nx, ny, x, y] = toNormAndDeviceCoords(t.clientX, t.clientY);
    sendEvent("d", slot, x, y);
    maybeSwitchModal(nx, ny);
  }
}, { passive: false });

pad.addEventListener("touchmove", (e) => {
  if (editMode) return;
  e.preventDefault();
  for (const t of e.changedTouches) {
    const slot = slots.get(t.identifier);
    if (slot === undefined) continue;
    const [, , x, y] = toNormAndDeviceCoords(t.clientX, t.clientY);
    sendEvent("m", slot, x, y);
  }
}, { passive: false });

function handleEnd(e) {
  if (editMode) return;
  e.preventDefault();
  for (const t of e.changedTouches) {
    const slot = freeSlot(t.identifier);
    if (slot === null) continue;
    const [, , x, y] = toNormAndDeviceCoords(t.clientX, t.clientY);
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


def parse_save_hud_command(msg: str) -> tuple[str, float, float] | None:
    parts = msg.strip().split(",")
    if len(parts) != 4 or parts[0] != "save":
        return None
    key = parts[1].strip()
    if not key:
        return None
    try:
        nx = max(0.0, min(1.0, float(parts[2])))
        ny = max(0.0, min(1.0, float(parts[3])))
    except ValueError:
        return None
    return key, round(nx, 4), round(ny, 4)


def parse_reset_hud_command(msg: str) -> dict[str, list[float]] | None:
    if not msg.startswith("reset_hud,"):
        return None
    try:
        data = json.loads(msg[len("reset_hud,"):])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    cleaned: dict[str, list[float]] = {}
    for k, v in data.items():
        if isinstance(k, str) and isinstance(v, list) and len(v) == 2:
            cleaned[k] = [round(max(0.0, min(1.0, float(v[0]))), 4), round(max(0.0, min(1.0, float(v[1]))), 4)]
    return cleaned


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

    def __init__(
        self,
        touch: TouchMux,
        profile: dict[str, Any],
        host: str = "0.0.0.0",
        port: int = 8765,
        config_path: Path = DEFAULT_CONFIG_PATH,
    ) -> None:
        self.touch = touch
        self.profile = profile
        self.host = host
        self.port = port
        self.config_path = config_path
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
                    text = payload.decode("utf-8", errors="replace")
                    if text == "p":
                        writer.write(encode_ws_text_frame("p"))
                        await writer.drain()
                        continue
                    cmd = parse_touch_command(text)
                    if cmd is not None:
                        kind, slot, x, y = cmd
                        if kind == "d":
                            self.touch.down(slot, x, y)
                        elif kind == "m":
                            self.touch.move(slot, x, y)
                        elif kind == "u":
                            self.touch.up(slot, x, y)
                        continue
                    save_cmd = parse_save_hud_command(text)
                    if save_cmd is not None:
                        key, nx, ny = save_cmd
                        self.profile["hud"][key] = [nx, ny]
                        save_profile(self.profile, self.config_path)
                        continue
                    reset_hud = parse_reset_hud_command(text)
                    if reset_hud is not None:
                        self.profile["hud"] = reset_hud
                        save_profile(self.profile, self.config_path)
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
