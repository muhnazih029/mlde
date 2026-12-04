<p align="center">
  <img src="assets/logo.svg" alt="mlde logo" width="96" height="96" />
</p>

# mlde — Mobile Legends Deck

![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-22c55e)

TUI + multi-touch mapper untuk **Mobile Legends: Bang Bang** di **Waydroid** (aman untuk Wayland/Niri, mendukung **Phone Web Touch Controller** `:8765`, **Stick USB & Bluetooth**, serta **Keyboard & Mouse** sekaligus).

## Arsitektur

```mermaid
flowchart LR
  subgraph Input["Input Sources"]
    P["Phone Browser (:8765)\n2S / 3S / 4S + Shop"]
    G["USB / BT Gamepad\n(evdev)"]
    K["Keyboard & Mouse\n(evdev, F1 toggle)"]
  end

  subgraph Host["Linux Host (mlde + Python Engine)"]
    TUI["mlde TUI (bash + fzf)"]
    WS["PhoneTouchServer\n(HTTP + WebSocket)"]
    MAP["MobaMapper\n(Stick + Aim + Macros)"]
    MUX["TouchMux\n(Thread-safe slots 0..9)"]
  end

  subgraph Android["Waydroid Container (192.168.240.x:5555)"]
    SCR["scrcpy-server\n(adb forward :27183)"]
    MLBB["Mobile Legends\n(InputManager)"]
  end

  P -- "adb reverse :8765 / LAN WS" --> WS
  WS --> MUX
  G --> MAP
  K --> MAP
  MAP --> MUX
  TUI -- "Waydroid-only ADB + Niri float" --> Android
  TUI -- "launches (--with-phone)" --> MAP
  MUX -- "binary touch packets" --> SCR
  SCR --> MLBB
```

`mlde` adalah antarmuka utamanya: satu layar untuk memilih profil (phone/tablet), membuka game, menjalankan mapper, dan mengedit tombol. Mesin mapping tetap di Python repo ini dan dipanggil apa adanya.

Menggunakan protokol injeksi multi-touch `scrcpy-server` (via `adb forward`) langsung dari Linux host ke Android `InputManager`, sehingga:
- Tidak butuh root / Magisk / Shizuku / modifikasi container LXC `/dev/input`.
- Tidak tergantung overlay transparan Wayland/Niri (berbeda dengan keymapper berbasis overlay GTK/X11).
- Menggabungkan sumbu analog (`ABS_X`/`ABS_Y`, `ABS_RX`/`ABS_RY`) per `SYN_REPORT` agar pergerakan 360° mulus tanpa *flicker* setengah-frame.
- Aman jika kabel USB stick putus-nyambung di tengah match (otomatis melepas semua sentuhan agar hero tidak nyangkut, lalu auto-reconnect saat kabel/Bluetooth tersambung kembali).

## TUI mlde

```bash
./mlde                 # dari repo
mlde                   # kalau ~/.local/bin/mlde sudah diarahkan ke repo ini
mlde doctor            # cek dependency
mlde profiles          # langsung ke menu profil
mlde mapper            # langsung ke menu mapper
```

TUI berjalan di terminal yang sedang dipakai (butuh `fzf` + `jq`, tanpa Python/Node tambahan).

| Menu | Isi |
|---|---|
| **Play** | pilih profil → start Waydroid → `waydroid app launch` MLBB → set `wm size` → float Niri → jalankan mapper |
| **Controller** | Keyboard / Gamepad / Phone (`--phone`, `Sync USB Phone`) / **Restart controller** / **Calibrate** |
| **Profiles** | kelola profil phone/tablet: label, `wm size`, mode (`all`/`phone`/`mapper`/`tui`), config JSON |
| **System** | float window, **Reset Waydroid size**, **Stop all**, adb, restart Waydroid, logs |
| **Doctor** | cek dependency (`fzf`, `jq`, `waydroid`, `adb`, `mlbb-mapper`, `niri`) |
| **Stop all** | matikan mapper + force-stop MLBB + `waydroid session stop` |

### Profil

Profil bawaan siap pakai untuk **v1.0**:

| Profil | `wm size` | Config | Status |
|---|---|---|---|
| **Phone** | 1366×614 | `~/.config/waydroid-mlbb-mapper/profile.json` | Siap pakai (`2S`/`3S`/`4S` + Shop) |
| *Tablet* | *864×720* | *`tablet.json`* | *Roadmap v2 (belum masuk default v1.0)* |

Registry-nya ada di `~/.config/waydroid-mlbb-mapper/mlde-profiles.json` (di-seed dari `tui/data/profiles.json`). Bisa tambah profil dari config JSON lain, duplicate, edit ukuran/mode, dan hapus dari registry tanpa menghapus file config.

Mode per profil:
- `all` *(default)* — `--with-phone`: **Gamepad + Keyboard/Mouse + Phone Web Controller** (`:8765`) menyala sekaligus
- `phone` — Phone touch controller saja (`--phone`)
- `mapper` — Keyboard + gamepad saja
- `tui` — dashboard legacy `mlbb-tui` (Python curses)

### Phone Web Controller (`:8765`)
- **Pill ringkas di atas:** indikator koneksi + mode skill (`2S`/`3S`/`4S`), tombol **`⛶`** (Fullscreen 1-tap), dan **`⚙ Menu`**.
- **Mode `2S | 3S | 4S`:** posisi & ukuran tombol tersimpan terpisah per jumlah skill (`skill_huds`), termasuk ukuran lebih kecil untuk `4S` dan tombol `Reset` per mode.
- **Shop Overlay:** tap `SHOP` membuka layout Shop dengan mapping proporsional (`shop_area`), tombol `SELL`/`PRIO`/`BUY`/`CLOSE [X]`, dan tap di luar kotak Shop otomatis memicu `shop_close`.
- **Upload Background Lokal & Sync:** tap `USB Ready` / `Upload BG` untuk pasang screenshot HP sebagai panduan saat mode **Geser**, dan `Sync` / `Sync USB Phone` untuk pasang ulang `adb reverse` saat ganti HP tanpa restart game.
- **ADB Aman:** `status_adb` dan `adb_run` hanya menargetkan IP Waydroid (`192.168.240.*:5555`) sehingga HP USB asli tidak pernah terkena `wm size` atau `am force-stop`.

### Play per sumber input

`Play` selalu membuka game dengan profil yang dipilih. Yang berbeda adalah input yang dikirim:

| Sumber | Cara kerja |
|---|---|
| Keyboard | aktif selama mapper berjalan; `F1` men-toggle saat runtime |
| Gamepad | mapper membaca evdev dan menulis touch lewat scrcpy-server |
| Phone | `--phone` membuka web controller; HP jadi layar sentuh hitam, game tetap di laptop |

### Mapper (edit tombol)

`Mapper → Open mapper TUI` menjalankan `mlbb-tui` dengan config profil aktif. Di sana tersedia Stick, Keyboard, Phone, dan Remapper — inilah tempat mengedit tombol. Kalibrasi lain:

```bash
mlbb-calibrate --config ~/.config/waydroid-mlbb-mapper/profile.json
mlbb-mapper --calibrate-stick --config ...
mlbb-mapper --calibrate-keyboard --config ...
mlbb-mapper --test-input --config ...
```

## Prasyarat
- Linux dengan Python 3, `python-evdev`, `PyGObject` (GTK4 untuk kalibrator visual), dan `adb`
- `scrcpy-server` (bawaan `waydroid-helper` atau `scrcpy`)
- User berada di grup `input` (untuk membaca `/dev/input/event*` keyboard/mouse/stick)

## Cara Pakai

1. Jalankan Waydroid dan buka **Mobile Legends** (masuk ke *Practice Mode* untuk kalibrasi awal).
2. **(Sekali saja) Kalibrasi tombol stick** secara selektif atau penuh:
   ```bash
   mlbb-mapper --calibrate-stick
   # atau khusus tombol tertentu:
   mlbb-mapper --calibrate-stick --only skill1 skill2 skill3 spell
   ```
3. **(Sekali saja) Kalibrasi posisi tombol HUD MLBB** lewat screenshot langsung:
   ```bash
   mlbb-calibrate
   # atau khusus titik tertentu:
   mlbb-calibrate --only joystick_center minion_attack turret_attack skill1 skill2 skill3
   ```
   Pilih titik lewat dropdown jika perlu, klik tepat di tengah tombol pada screenshot, lalu klik **Save & Quit**.
4. **Jalankan mapper untuk bermain:**
   ```bash
   python3 main.py
   # atau jalankan dashboard TUI:
   python3 main.py --tui
   ```
   *(Jika Anda memasang wrapper di `~/.local/bin/`, Anda juga bisa memanggil singkat `mlbb-mapper`, `mlbb-calibrate`, dan `mlbb-tui`.)*

### Mode Diagnosa, TUI & Kontroler HP USB
- **Dashboard TUI Interaktif (Stick + Keyboard + Mode HP + Remapper):**
  ```bash
  mlbb-tui
  # atau:
  mlbb-mapper --tui
  ```
- **Kalibrasi tombol Keyboard selektif:** `mlbb-mapper --calibrate-keyboard` (atau `--only skill1 skill2`)
- Tes mapping tanpa menyentuh game: `mlbb-mapper --test-input`
- Cek kode tombol mentah & nilai analog `evdev`: `mlbb-mapper --raw-stick`
- **Mode HP Layar Hitam (Multi-Touch via Kabel USB, 0 video lag):**
  ```bash
  mlbb-mapper --phone
  ```
  Colok HP via kabel USB (USB Debugging aktif atau USB Tethering), lalu buka URL yang tampil (mis. `http://127.0.0.1:8765`) di browser HP -> klik **Fullscreen**. Layar HP tetap hitam dengan garis panduan tombol MLBB (termasuk zona **BATAL**, kotak **MAP**, tombol **SET**, skill, attack, dan joystick) sementara game dirender penuh di laptop!

## Kontrol Default

### Stick (USB Xbox / Bluetooth `hid_microsoft` / PS-style)
| Tombol Stick | Fungsi MLBB |
| :--- | :--- |
| **Analog Kiri** | Jalan (Virtual Joystick 360°) |
| **Tahan Skill + Analog Kanan** | Arahkan **Skill 1 / Skill 2 / Ultimate / Battle Spell**, lepas untuk cast (tap cepat = auto-aim) |
| **Cancel / Modifier** | Saat tahan skill = **Cancel Cast**; saat tidak tahan skill + tombol Skill = **Upgrade Skill 1/2/3** |
| **A / X / B / Y / LB / RB / LT / RT** | Dapat dikustomisasi bebas lewat `--calibrate-stick` (termasuk `BTN_C`, `BTN_Z`, `KEY_MENU`) |
| **D-Pad Bawah / Kiri / Atas / Kanan** | Recall / Regen / Ping Attack / Ping Retreat |

### Keyboard + Mouse (Cadangan / Bersamaan)
| Tombol | Fungsi |
| :--- | :--- |
| **F1** | Toggle Keyboard Mapping **ON/OFF** (matikan sementara saat ingin mengetik chat) |
| **W A S D** | Jalan |
| **Tahan Q / E / R / F** + **Gerak Mouse** (atau Panah) | Arahkan **Skill 1 / Skill 2 / Ultimate / Battle Spell**, lepas untuk cast |
| **C** (saat tahan skill) | **Cancel Cast** |
| **Space / J / K** | Basic Attack / Attack Minion / Attack Turret |
| **1 / 2 / 3** | Upgrade Skill 1 / 2 / 3 |
| **B / G / P / Tab** | Recall / Regen / Shop / Scoreboard |

---

## Catatan Perbaikan & Troubleshooting Waydroid + Gamepad

1. **Kursor mouse bisa gerak tapi tidak bisa klik menu MLBB (`ESC` bisa):**
   Unity/MLBB mengabaikan klik pointer mouse dan hanya menerima event touchscreen. Aktifkan `fake_touch` khusus untuk MLBB:
   ```bash
   waydroid prop set persist.waydroid.fake_touch "com.mobile.legends"
   waydroid session stop
   waydroid app launch com.mobile.legends
   ```
   *(Catatan: saat bermain dengan stick/multi-touch atau streaming sentuhan HP, jangan menekan klik mouse fisik bersamaan dengan stick.)*

2. **Bluetooth `Xbox Wireless Controller` (`045e:02e0` dengan driver `hid_microsoft`):**
   - Sumbu analog memakai rentang unsigned `0..65535` (bukan `-32768..32767`), yang dinormalisasi otomatis oleh `normalize_abs_value()`.
   - Beberapa controller mengirim `BTN_C (306)`, `BTN_Z (309)`, `KEY_MENU (139)`, serta urutan bahu/trigger berbeda antara mode USB dan Bluetooth. Gunakan `--calibrate-stick` untuk memetakan ulang sesuai fisik stick Anda.

3. **Waydroid stuck di *Game Loading* / *"Unable to connect to the server"* dengan UFW aktif:**
   - Pastikan UFW mengizinkan traffic masuk & keluar interface `waydroid0`:
     ```bash
     sudo ufw allow in on waydroid0
     sudo ufw route allow in on waydroid0
     sudo ufw route allow out on waydroid0
     ```
   - Pastikan rule NAT (`MASQUERADE` untuk `192.168.240.0/24`) dan `net.ipv4.ip_forward=1` diterapkan setelah `waydroid0` aktif.
   - Hindari drop-in `ExecStartPost` systemd di `waydroid-container.service` yang menunggu `waydroid0` >15 detik (karena `waydroid0` baru dibuat saat `waydroid session start`, sehingga `waydroid-container` akan gagal timeout).

4. **Test Suite:**
   ```bash
   python3 -m unittest discover -s tests -v
   ```

Konfigurasi pengguna tersimpan di `~/.config/waydroid-mlbb-mapper/profile.json`; registry profil TUI ada di `~/.config/waydroid-mlbb-mapper/mlde-profiles.json`.
