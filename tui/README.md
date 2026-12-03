# mlde TUI

Antarmuka bash + fzf untuk `waydroid-mlbb-mapper`. Tidak mengubah mesin mapper: semua aksi memanggil `mlbb-mapper`, `mlbb-tui`, dan `mlbb-calibrate` yang sudah ada.

## Jalankan

```bash
../mlde            # dari root repo
mlde               # kalau ~/.local/bin/mlde diarahkan ke repo ini
mlde --help
```

Butuh `fzf` dan `jq`, serta terminal interaktif.

## Struktur

```
mlde                  # launcher di root repo
tui/
├── mlde              # entry TUI
├── lib/ui.sh         # warna, border, wrapper fzf
├── lib/status.sh     # probe waydroid/sunshine/pad/adb/mapper
├── lib/profiles.sh   # registry profil + play/duplicate/edit
├── lib/mapper.sh     # jembatan ke mlbb-mapper / mlbb-tui / mlbb-calibrate
├── lib/keybinds.sh   # layout JSON + export antimicrox / sheet
├── lib/actions.sh    # play, performance, system
├── lib/controller.sh # keyboard / gamepad / phone
├── lib/stream.sh     # Sunshine host
└── data/
    ├── profiles.json # seed registry (phone + tablet)
    ├── layouts/      # layout JSON untuk ASCII map / export
    └── exports/      # hasil export (gitignored)
```

## Profil

Registry runtime: `~/.config/waydroid-mlbb-mapper/mlde-profiles.json`.

```json
{
  "active": "phone",
  "profiles": [
    { "id": "phone",  "label": "Phone",  "config": "profile.json", "width": 1366, "height": 614, "mode": "tui" },
    { "id": "tablet", "label": "Tablet", "config": "tablet.json",  "width": 864,  "height": 720, "mode": "tui" }
  ]
}
```

- `config` relatif terhadap `~/.config/waydroid-mlbb-mapper/`.
- `mode`: `tui` | `mapper` | `phone`.
- Play memakai `width`/`height` untuk `adb shell wm size` dan ukuran window niri.

## Perintah yang dipanggil

| Aksi | Perintah |
|---|---|
| Play (mode `tui`) | `mlbb-mapper --tui --config <cfg>` |
| Play (mode `mapper`) | `mlbb-mapper --config <cfg>` |
| Play (mode `phone`) | `mlbb-mapper --phone --config <cfg>` |
| Calibrate HUD | `mlbb-calibrate --config <cfg>` |
| Calibrate stick | `mlbb-mapper --calibrate-stick --config <cfg>` |
| Calibrate keyboard | `mlbb-mapper --calibrate-keyboard --config <cfg>` |
| Test input | `mlbb-mapper --test-input --config <cfg>` |
| Raw stick | `mlbb-mapper --raw-stick` |

Semua dijalankan di window terminal terpisah supaya TUI tetap hidup.

## Catatan

- TUI hanya mengelola data dan orkestrasi; injeksi sentuhan tetap milik mapper Python.
- `data/.status` dan `data/.active` adalah cache runtime (gitignored).
- Layout JSON di `data/layouts/` terpisah dari config mapper; dipakai untuk ASCII map, editor tabel, dan export antimicrox.
