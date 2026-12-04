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
    position: fixed; top: 10px; left: 50%; transform: translateX(-50%);
    z-index: 20; display: flex; gap: 5px; align-items: center;
    background: rgba(18,18,18,0.78); border: 1px solid rgba(255,255,255,0.18);
    border-radius: 999px; padding: 3px 8px; font-size: 11px;
    touch-action: manipulation;
  }
  #bar button, #menuModal button {
    background: #1f2937; color: #e5e7eb; border: 1px solid #374151;
    border-radius: 999px; padding: 5px 11px; font-size: 11px;
    touch-action: manipulation; cursor: pointer;
  }
  #bar button.active, #menuModal button.active { background: #0284c7; border-color: #38bdf8; color: #fff; }
  #menuModal {
    position: fixed; inset: 0; z-index: 30; display: none;
    align-items: center; justify-content: center;
    background: rgba(0,0,0,0.62);
  }
  #menuCard {
    background: #111827; border: 1px solid #374151; border-radius: 14px;
    padding: 12px 14px; display: flex; flex-direction: column; gap: 9px;
    min-width: 260px; max-width: 92vw;
  }
  .menu-row { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .menu-lbl { color: #9ca3af; font-size: 10px; width: 48px; }
  .ok { color: #4ade80; }
  .bad { color: #f87171; }
  #status { cursor: pointer; user-select: none; font-size: 11px; }
</style>
</head>
<body>
<div id="bar">
  <span id="miniDot" class="bad">●</span>
  <span id="miniInfo" style="color:#d1d5db;font-size:10px">3S</span>
  <button id="fsBtn" type="button">⛶</button>
  <button id="modalBtn" type="button" style="display:none">Tutup Shop</button>
  <button id="doneEditBtn" type="button" class="active" style="display:none">Selesai</button>
  <button id="menuBtn" type="button">⚙ Menu</button>
</div>
<div id="menuModal">
  <div id="menuCard">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
      <span id="status" class="bad" title="Tap untuk upload/hapus gambar background">Connecting...</span>
      <button id="closeMenuBtn" type="button">✕</button>
    </div>
    <input id="bgInput" type="file" accept="image/*" style="display:none">
    <div class="menu-row">
      <span class="menu-lbl">Skill</span>
      <button id="sk2Btn" type="button">2S</button>
      <button id="sk3Btn" type="button" class="active">3S</button>
      <button id="sk4Btn" type="button">4S</button>
    </div>
    <div class="menu-row">
      <span class="menu-lbl">Layar</span>
      <button id="fitBtn" type="button" class="active">Full HP</button>
    </div>
    <div class="menu-row">
      <span class="menu-lbl">Tombol</span>
      <button id="editBtn" type="button">Geser</button>
      <button id="resetBtn" type="button">Reset</button>
    </div>
    <div class="menu-row">
      <span class="menu-lbl">USB</span>
      <button id="syncBtn" type="button">Sync</button>
      <button id="refreshBtn" type="button">Refresh</button>
      <button id="bgBtn" type="button">Upload BG</button>
    </div>
  </div>
</div>
<div id="wrap"><div id="pad"></div></div>
<script>
const CFG = __CONFIG_JSON__;
const HAS_PHONE_HUD = Boolean(CFG.phone_hud);
const VIEW_HUD = CFG.phone_hud ? CFG.phone_hud : CFG.hud;
const INITIAL_VIEW_HUD = JSON.parse(JSON.stringify(VIEW_HUD));
const SKILL_HUDS = CFG.skill_huds || {};
const INITIAL_SKILL_HUDS = JSON.parse(JSON.stringify(SKILL_HUDS));
const SHOP_BOUNDS = { xMin: 0.09, xMax: 0.90, yMin: 0.04, yMax: 0.95 };

function activeHudMap() {
  if (skillCount === 2 || skillCount === 4) {
    return Object.assign({}, VIEW_HUD, SKILL_HUDS[String(skillCount)] || {});
  }
  return VIEW_HUD;
}

function setActiveHudPos(key, pos) {
  if (skillCount === 2 || skillCount === 4) {
    const modeKey = String(skillCount);
    if (!SKILL_HUDS[modeKey]) SKILL_HUDS[modeKey] = {};
    SKILL_HUDS[modeKey][key] = pos;
  } else {
    VIEW_HUD[key] = pos;
  }
}

function getActiveHudPos(key) {
  if (skillCount === 2 || skillCount === 4) {
    const modeMap = SKILL_HUDS[String(skillCount)] || {};
    return modeMap[key] || VIEW_HUD[key];
  }
  return VIEW_HUD[key];
}

const pad = document.getElementById("pad");
const statusEl = document.getElementById("status");
const miniDot = document.getElementById("miniDot");
const miniInfo = document.getElementById("miniInfo");
const menuModal = document.getElementById("menuModal");
const menuBtn = document.getElementById("menuBtn");
const closeMenuBtn = document.getElementById("closeMenuBtn");
const doneEditBtn = document.getElementById("doneEditBtn");
const bgBtn = document.getElementById("bgBtn");
const fsBtn = document.getElementById("fsBtn");
const fitBtn = document.getElementById("fitBtn");
const sk2Btn = document.getElementById("sk2Btn");
const sk3Btn = document.getElementById("sk3Btn");
const sk4Btn = document.getElementById("sk4Btn");
const syncBtn = document.getElementById("syncBtn");
const refreshBtn = document.getElementById("refreshBtn");
let skillCount = Number(localStorage.getItem("mlbb_skill_count") || "3");
if (![2, 3, 4].includes(skillCount)) skillCount = 3;

function isSkillKeyEnabled(k) {
  if (k === "skill3" || k === "upgrade3") return skillCount >= 3;
  if (k === "skill4" || k === "upgrade4") return skillCount >= 4;
  return true;
}

let ws = null;
let lastPingSent = 0;
let lastLatencyMs = null;
let pingTimer = null;

function updateSkillButtons() {
  sk2Btn.classList.toggle("active", skillCount === 2);
  sk3Btn.classList.toggle("active", skillCount === 3);
  sk4Btn.classList.toggle("active", skillCount === 4);
  miniInfo.textContent = skillCount + "S" + (lastLatencyMs !== null ? (" · " + lastLatencyMs + "ms") : "");
}
updateSkillButtons();

document.getElementById("bar").addEventListener("touchstart", (e) => { e.stopPropagation(); }, { passive: true });
menuModal.addEventListener("touchstart", (e) => { e.stopPropagation(); }, { passive: true });
menuBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  menuModal.style.display = "flex";
});
closeMenuBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  menuModal.style.display = "none";
});
menuModal.addEventListener("click", (e) => {
  if (e.target === menuModal) menuModal.style.display = "none";
});
bgBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  if (customBgUrl) {
    clearCustomBg();
  } else {
    bgInput.click();
  }
});
doneEditBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  editMode = false;
  editBtn.classList.remove("active");
  editBtn.textContent = "Geser";
  doneEditBtn.style.display = "none";
  renderGuides();
});

function setSkillCount(n) {
  skillCount = n;
  localStorage.setItem("mlbb_skill_count", String(n));
  updateSkillButtons();
  renderGuides();
}
sk2Btn.addEventListener("click", (e) => { e.stopPropagation(); setSkillCount(2); });
sk3Btn.addEventListener("click", (e) => { e.stopPropagation(); setSkillCount(3); });
sk4Btn.addEventListener("click", (e) => { e.stopPropagation(); setSkillCount(4); });

syncBtn.addEventListener("click", async (e) => {
  e.stopPropagation();
  syncBtn.textContent = "Sync...";
  try { await fetch("/sync", { method: "POST" }); } catch (_) {}
  location.reload();
});
const modalBtn = document.getElementById("modalBtn");
const editBtn = document.getElementById("editBtn");
const resetBtn = document.getElementById("resetBtn");
const bgInput = document.getElementById("bgInput");
let customBgUrl = null;

function clearCustomBg() {
  if (customBgUrl) {
    URL.revokeObjectURL(customBgUrl);
    customBgUrl = null;
  }
  pad.style.backgroundImage = "";
  bgInput.value = "";
  if (ws && ws.readyState === WebSocket.OPEN) updateStatusText();
}

statusEl.addEventListener("click", (e) => {
  e.stopPropagation();
  if (customBgUrl) {
    clearCustomBg();
  } else {
    bgInput.click();
  }
});

bgInput.addEventListener("change", () => {
  const file = bgInput.files && bgInput.files[0];
  if (!file) return;
  clearCustomBg();
  customBgUrl = URL.createObjectURL(file);
  pad.style.backgroundImage = "url('" + customBgUrl + "')";
  pad.style.backgroundSize = "100% 100%";
  pad.style.backgroundPosition = "center";
  pad.style.backgroundRepeat = "no-repeat";
  if (ws && ws.readyState === WebSocket.OPEN) updateStatusText();
});

let editMode = false;
let shopModalOpen = false;
let padLayoutMode = HAS_PHONE_HUD ? "full" : "comfy"; // "comfy" | "full" | "fit"
fitBtn.textContent = padLayoutMode === "full" ? "Full HP" : "Nyaman";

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
      setActiveHudPos(key, [Number(px.toFixed(4)), Number(py.toFixed(4))]);
      el.style.left = (px * 100) + "%";
      el.style.top = (py * 100) + "%";
    }, { passive: false });
    el.addEventListener("touchend", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const pos = getActiveHudPos(key);
      if (ws && ws.readyState === WebSocket.OPEN && pos) {
        if (skillCount === 2 || skillCount === 4) {
          ws.send("save_skill," + skillCount + "," + key + "," + pos[0] + "," + pos[1]);
        } else {
          const prefix = HAS_PHONE_HUD ? "save_phone," : "save,";
          ws.send(prefix + key + "," + pos[0] + "," + pos[1]);
        }
      }
    }, { passive: false });
  }
  pad.appendChild(el);
}

function renderShopModal() {
  const hud = activeHudMap();
  const closePos = hud.shop_close || [0.858, 0.108];
  const buyPos = hud.shop_buy || [0.822, 0.892];
  const prioPos = hud.shop_prio || [0.835, 0.205];
  const itemPos = hud.shop_item || [0.252, 0.215];
  const sellPos = hud.shop_sell || [0.595, 0.892];
  const sellSlotPos = hud.shop_sell_slot || [0.238, 0.880];
  addGuideEl("", "", 0.495, 0.495, ((SHOP_BOUNDS.xMax - SHOP_BOUNDS.xMin) * 100) + "%", ((SHOP_BOUNDS.yMax - SHOP_BOUNDS.yMin) * 100) + "%", "btn-shop-box", false);

  addGuideEl("", "ALL", 0.265, 0.098, 56, 22, "btn-shop-slot");
  addGuideEl("", "SIMPLE", 0.365, 0.098, 56, 22, "btn-shop-slot");
  addGuideEl("", "BUILDS", 0.555, 0.105, 52, 22, "btn-shop-slot");

  const cats = ["REC", "ATK", "MAG", "DEF", "MOV", "JGL", "ROAM"];
  cats.forEach((c, idx) => {
    addGuideEl("", c, 0.156, 0.175 + idx * 0.096, 44, 28, "btn-shop-slot");
  });
  addGuideEl("", "BUILDS", 0.156, 0.855, 56, 24, "btn-shop-slot");
  addGuideEl("", "REORD", 0.156, 0.915, 56, 24, "btn-shop-slot");

  const rowYs = [0.215, 0.382, 0.548, 0.755];
  rowYs.forEach((ry) => {
    addGuideEl("", "•", 0.252, ry, 44, 44, "btn-shop-slot");
    addGuideEl("", "•", 0.398, ry, 44, 44, "btn-shop-slot");
  });

  addGuideEl("", "TOP", 0.728, 0.220, 38, 38, "btn-shop-slot");
  addGuideEl("", "SUB1", 0.662, 0.375, 34, 34, "btn-shop-slot");
  addGuideEl("", "SUB2", 0.785, 0.375, 34, 34, "btn-shop-slot");

  for (let i = 0; i < 6; i++) {
    addGuideEl("", String(i + 1), 0.238 + i * 0.048, 0.880, 32, 32, "btn-shop-slot");
  }

  addGuideEl("shop_item", "ITEM", itemPos[0], itemPos[1], 48, 48, "btn-modal-buy");
  addGuideEl("shop_sell_slot", "SLOT", sellSlotPos[0], sellSlotPos[1], 36, 36, "btn-modal-buy");
  addGuideEl("shop_sell", "SELL", sellPos[0], sellPos[1], 88, 36, "btn-modal-buy");
  addGuideEl("shop_prio", "PRIO", prioPos[0], prioPos[1], 84, 32, "btn-modal-buy");
  addGuideEl("shop_buy", "BUY", buyPos[0], buyPos[1], 102, 42, "btn-modal-buy");
  addGuideEl("shop_close", "CLOSE [X]", closePos[0], closePos[1], 52, 38, "btn-modal-close");
}

function renderGuides() {
  pad.innerHTML = "";
  modalBtn.style.display = shopModalOpen ? "inline-block" : "none";
  doneEditBtn.style.display = editMode ? "inline-block" : "none";

  if (shopModalOpen) {
    renderShopModal();
    return;
  }

  const skSz = (skillCount === 4) ? 50 : 62;
  const upSz = (skillCount === 4) ? 25 : 30;
  const labels = {
    joystick_center: ["MOVE", 144, 144, "btn-move"],
    basic_attack: ["ATK", 72, 72, ""],
    minion_attack: ["MIN", 48, 48, ""],
    turret_attack: ["TUR", 48, 48, ""],
    skill1: ["S1", skSz, skSz, ""],
    skill2: ["S2", skSz, skSz, ""],
    skill3: ["S3", skSz, skSz, ""],
    skill4: ["S4", skSz, skSz, ""],
    spell: ["SPL", 46, 46, ""],
    active_item: ["ACT", 40, 40, ""],
    cancel_cast: ["BATAL", 70, 70, "btn-cancel"],
    recall: ["RCL", 40, 40, ""],
    regen: ["REG", 40, 40, ""],
    upgrade1: ["+1", upSz, upSz, "btn-small"],
    upgrade2: ["+2", upSz, upSz, "btn-small"],
    upgrade3: ["+3", upSz, upSz, "btn-small"],
    upgrade4: ["+4", upSz, upSz, "btn-small"],
    shop: ["SHOP", 42, 42, ""],
    quick_buy1: ["QB1", 38, 38, "btn-small"],
    scoreboard: ["TAB", 38, 38, ""],
    settings: ["SET", 38, 38, ""],
    speaker: ["SPK", 32, 32, "btn-small"],
    mic: ["MIC", 32, 32, "btn-small"],
    ping_attack: ["ATK!", 34, 34, "btn-small"],
    ping_retreat: ["RET!", 34, 34, "btn-small"],
    ping_gather: ["GTH!", 34, 34, "btn-small"],
    chat: ["CHAT", 34, 34, "btn-small"],
    quick_chat: ["QCH", 34, 34, "btn-small"],
  };
  for (const [k, pair] of Object.entries(activeHudMap())) {
    if (!isSkillKeyEnabled(k)) continue;
    if (k === "minimap") {
      addGuideEl(k, "MAP", pair[0], pair[1], "15.5%", "36%", "btn-map", false);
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

refreshBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  location.reload();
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
  if (editMode) menuModal.style.display = "none";
  renderGuides();
});

resetBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  if (skillCount === 2 || skillCount === 4) {
    const modeKey = String(skillCount);
    const snap = JSON.parse(JSON.stringify(INITIAL_SKILL_HUDS[modeKey] || {}));
    SKILL_HUDS[modeKey] = snap;
    renderGuides();
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send("reset_skill," + modeKey + "," + JSON.stringify(snap));
    }
    return;
  }
  const snap = JSON.parse(JSON.stringify(INITIAL_VIEW_HUD));
  for (const k of Object.keys(snap)) VIEW_HUD[k] = snap[k];
  renderGuides();
  if (ws && ws.readyState === WebSocket.OPEN) {
    const prefix = HAS_PHONE_HUD ? "reset_phone_hud," : "reset_hud,";
    ws.send(prefix + JSON.stringify(snap));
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

const slots = new Map();
const anchors = new Map();
const lastMoveAt = new Map();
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
  anchors.delete(id);
  lastMoveAt.delete(id);
  if (!freeSlots.includes(s)) freeSlots.unshift(s);
  return s;
}

function toNormAndDeviceCoords(clientX, clientY) {
  const r = pad.getBoundingClientRect();
  const nx = Math.max(0, Math.min(1, (clientX - r.left) / Math.max(1, r.width)));
  const ny = Math.max(0, Math.min(1, (clientY - r.top) / Math.max(1, r.height)));
  return [nx, ny, Math.round(nx * (CFG.width - 1)), Math.round(ny * (CFG.height - 1))];
}

function normToPx(nx, ny) {
  const cnx = Math.max(0, Math.min(1, nx));
  const cny = Math.max(0, Math.min(1, ny));
  return [Math.round(cnx * (CFG.width - 1)), Math.round(cny * (CFG.height - 1))];
}

function findAnchor(clientX, clientY) {
  if (!HAS_PHONE_HUD) return null;
  const r = pad.getBoundingClientRect();
  const base = Math.max(1, r.height);
  const skRad = (skillCount === 4) ? 0.072 : 0.085;
  const upRad = (skillCount === 4) ? 0.036 : 0.040;
  const checks = shopModalOpen
    ? [
        ["shop_close", 0.08],
        ["shop_buy", 0.10],
        ["shop_prio", 0.09],
        ["shop_sell", 0.09],
        ["shop_item", 0.08],
        ["shop_sell_slot", 0.07],
      ]
    : [
        ["joystick_center", 0.19],
        ["basic_attack", 0.092],
        ["skill1", skRad],
        ["skill2", skRad],
        ["skill3", skRad],
        ["skill4", skRad],
        ["spell", 0.068],
        ["active_item", 0.062],
        ["minion_attack", 0.068],
        ["turret_attack", 0.068],
        ["recall", 0.062],
        ["regen", 0.062],
        ["upgrade1", upRad],
        ["upgrade2", upRad],
        ["upgrade3", upRad],
        ["upgrade4", upRad],
        ["shop", 0.068],
        ["quick_buy1", 0.068],
        ["scoreboard", 0.068],
        ["settings", 0.068],
        ["speaker", 0.052],
        ["mic", 0.052],
        ["ping_attack", 0.058],
        ["ping_retreat", 0.058],
        ["ping_gather", 0.058],
        ["chat", 0.055],
        ["quick_chat", 0.055],
      ];
  const hudMap = activeHudMap();
  let best = null;
  let bestDist = Infinity;
  for (const [k, radFrac] of checks) {
    if (!shopModalOpen && !isSkillKeyEnabled(k)) continue;
    const p = hudMap[k];
    const t = CFG.hud[k];
    if (!p || !t) continue;
    const px = r.left + p[0] * r.width;
    const py = r.top + p[1] * r.height;
    const dist = Math.hypot(clientX - px, clientY - py);
    if (dist <= radFrac * base && dist < bestDist) {
      bestDist = dist;
      best = { key: k, phonePos: p, targetPos: t };
    }
  }
  if (best) return best;
  const nx = Math.max(0, Math.min(1, (clientX - r.left) / Math.max(1, r.width)));
  const ny = Math.max(0, Math.min(1, (clientY - r.top) / Math.max(1, r.height)));
  if (shopModalOpen) {
    if (nx >= SHOP_BOUNDS.xMin && nx <= SHOP_BOUNDS.xMax && ny >= SHOP_BOUNDS.yMin && ny <= SHOP_BOUNDS.yMax) {
      const u = (nx - 0.100) / (0.895 - 0.100);
      const v = (ny - 0.045) / (0.945 - 0.045);
      const isWide = (CFG.width / Math.max(1, CFG.height)) >= 1.5;
      const tBox = isWide
        ? { xMin: 0.100, xMax: 0.895, yMin: 0.045, yMax: 0.945 }
        : { xMin: 0.035, xMax: 0.960, yMin: 0.195, yMax: 0.916 };
      const tx = Math.max(0, Math.min(1, tBox.xMin + u * (tBox.xMax - tBox.xMin)));
      const ty = Math.max(0, Math.min(1, tBox.yMin + v * (tBox.yMax - tBox.yMin)));
      return { key: "shop_area", phonePos: [nx, ny], targetPos: [tx, ty] };
    }
    return null;
  }
  if (nx > 0.48 && ny > 0.50) {
    return { key: "camera_pan", phonePos: [nx, ny], targetPos: [0.70, 0.40] };
  }
  return null;
}

function hitNorm(nx, ny, key, radiusNorm) {
  const p = getActiveHudPos(key);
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
  const closePos = getActiveHudPos("shop_close") || [0.860, 0.108];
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
  const bgTag = customBgUrl ? " [BG✕]" : "";
  statusEl.textContent = "USB Ready (" + CFG.width + "x" + CFG.height + ")" + msText + bgTag;
  statusEl.className = "ok";
  miniDot.className = "ok";
  miniInfo.textContent = skillCount + "S" + msText;
  bgBtn.textContent = customBgUrl ? "Hapus BG" : "Upload BG";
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
    const anc = findAnchor(t.clientX, t.clientY);
    if (anc) {
      anc.startX = t.clientX;
      anc.startY = t.clientY;
      anchors.set(t.identifier, anc);
      const [tx, ty] = normToPx(anc.targetPos[0], anc.targetPos[1]);
      sendEvent("d", slot, tx, ty);
    } else {
      sendEvent("d", slot, x, y);
    }
    maybeSwitchModal(nx, ny);
  }
}, { passive: false });

function anchorTargetFromTouch(anc, clientX, clientY) {
  const r = pad.getBoundingClientRect();
  const sens = (anc.key === "skill1" || anc.key === "skill2" || anc.key === "skill3" || anc.key === "skill4" || anc.key === "spell") ? 0.85 : 1.0;
  const scaleY = sens / Math.max(1, r.height);
  const scaleX = scaleY * (CFG.height / CFG.width);
  const dx = (clientX - anc.startX) * scaleX;
  const dy = (clientY - anc.startY) * scaleY;
  return normToPx(anc.targetPos[0] + dx, anc.targetPos[1] + dy);
}

pad.addEventListener("touchmove", (e) => {
  if (editMode) return;
  e.preventDefault();
  const now = performance.now();
  for (const t of e.changedTouches) {
    const slot = slots.get(t.identifier);
    if (slot === undefined) continue;
    const prev = lastMoveAt.get(t.identifier) || 0;
    if (now - prev < 8) continue;
    lastMoveAt.set(t.identifier, now);
    const [, , x, y] = toNormAndDeviceCoords(t.clientX, t.clientY);
    const anc = anchors.get(t.identifier);
    if (anc) {
      const [tx, ty] = anchorTargetFromTouch(anc, t.clientX, t.clientY);
      sendEvent("m", slot, tx, ty);
    } else {
      sendEvent("m", slot, x, y);
    }
  }
}, { passive: false });

function handleEnd(e) {
  if (editMode) return;
  e.preventDefault();
  for (const t of e.changedTouches) {
    const anc = anchors.get(t.identifier);
    const [, , x, y] = toNormAndDeviceCoords(t.clientX, t.clientY);
    const slot = freeSlot(t.identifier);
    if (slot === null) continue;
    if (anc) {
      const [tx, ty] = anchorTargetFromTouch(anc, t.clientX, t.clientY);
      sendEvent("u", slot, tx, ty);
    } else {
      sendEvent("u", slot, x, y);
    }
  }
}
pad.addEventListener("touchend", handleEnd, { passive: false });
pad.addEventListener("touchcancel", handleEnd, { passive: false });
window.addEventListener("blur", () => {
  for (const [id, slot] of Array.from(slots.entries())) {
    slots.delete(id);
    anchors.delete(id);
    lastMoveAt.delete(id);
    sendEvent("u", slot, 0, 0);
  }
});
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


def parse_save_hud_command(msg: str) -> tuple[str, str, float, float] | None:
    parts = msg.strip().split(",")
    if len(parts) != 4 or parts[0] not in ("save", "save_phone"):
        return None
    section = "phone_hud" if parts[0] == "save_phone" else "hud"
    key = parts[1].strip()
    if not key:
        return None
    try:
        nx = max(0.0, min(1.0, float(parts[2])))
        ny = max(0.0, min(1.0, float(parts[3])))
    except ValueError:
        return None
    return section, key, round(nx, 4), round(ny, 4)


def parse_reset_hud_command(msg: str) -> tuple[str, dict[str, list[float]]] | None:
    if msg.startswith("reset_phone_hud,"):
        section = "phone_hud"
        raw = msg[len("reset_phone_hud,"):]
    elif msg.startswith("reset_hud,"):
        section = "hud"
        raw = msg[len("reset_hud,"):]
    else:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    cleaned: dict[str, list[float]] = {}
    for k, v in data.items():
        if isinstance(k, str) and isinstance(v, list) and len(v) == 2:
            cleaned[k] = [round(max(0.0, min(1.0, float(v[0]))), 4), round(max(0.0, min(1.0, float(v[1]))), 4)]
    return section, cleaned


def parse_save_skill_hud_command(msg: str) -> tuple[str, str, float, float] | None:
    parts = msg.strip().split(",")
    if len(parts) != 5 or parts[0] != "save_skill":
        return None
    mode = parts[1].strip()
    key = parts[2].strip()
    if mode not in ("2", "4") or not key:
        return None
    try:
        nx = max(0.0, min(1.0, float(parts[3])))
        ny = max(0.0, min(1.0, float(parts[4])))
    except ValueError:
        return None
    return mode, key, round(nx, 4), round(ny, 4)


def parse_reset_skill_hud_command(msg: str) -> tuple[str, dict[str, list[float]]] | None:
    for mode in ("2", "4"):
        prefix = f"reset_skill,{mode},"
        if msg.startswith(prefix):
            raw = msg[len(prefix):]
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                return None
            if not isinstance(data, dict):
                return None
            cleaned: dict[str, list[float]] = {}
            for k, v in data.items():
                if isinstance(k, str) and isinstance(v, list) and len(v) == 2:
                    cleaned[k] = [
                        round(max(0.0, min(1.0, float(v[0]))), 4),
                        round(max(0.0, min(1.0, float(v[1]))), 4),
                    ]
            return mode, cleaned
    return None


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
        payload: dict[str, Any] = {
            "width": self.touch.width,
            "height": self.touch.height,
            "hud": self.profile["hud"],
        }
        if "phone_hud" in self.profile:
            payload["phone_hud"] = self.profile["phone_hud"]
        if "skill_huds" in self.profile:
            payload["skill_huds"] = self.profile["skill_huds"]
        cfg = json.dumps(payload)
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
        elif path == "/sync":
            serial = str(self.profile.get("adb_serial", "192.168.240.112:5555"))
            phones = await asyncio.to_thread(setup_phone_adb_reverse, self.port, serial)
            body = json.dumps({"phones": phones}).encode("utf-8")
            resp = (
                "HTTP/1.1 200 OK\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Cache-Control: no-store\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii") + body
            writer.write(resp)
            await writer.drain()
            writer.close()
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
                        section, key, nx, ny = save_cmd
                        self.profile.setdefault(section, {})[key] = [nx, ny]
                        save_profile(self.profile, self.config_path)
                        continue
                    reset_cmd = parse_reset_hud_command(text)
                    if reset_cmd is not None:
                        section, reset_hud = reset_cmd
                        self.profile[section] = reset_hud
                        save_profile(self.profile, self.config_path)
                        continue
                    save_skill_cmd = parse_save_skill_hud_command(text)
                    if save_skill_cmd is not None:
                        mode, key, nx, ny = save_skill_cmd
                        self.profile.setdefault("skill_huds", {}).setdefault(mode, {})[key] = [nx, ny]
                        save_profile(self.profile, self.config_path)
                        continue
                    reset_skill_cmd = parse_reset_skill_hud_command(text)
                    if reset_skill_cmd is not None:
                        mode, reset_hud = reset_skill_cmd
                        self.profile.setdefault("skill_huds", {})[mode] = reset_hud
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
