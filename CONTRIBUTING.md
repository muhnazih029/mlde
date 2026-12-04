# Contributing to mlde

Thank you for helping improve **mlde** (Mobile Legends Deck & Waydroid Multi-Touch Mapper)!

## Development Setup

```bash
git clone https://github.com/<your-username>/mlde.git
cd mlde
python3 -m pip install -r requirements.txt
```

System tools used at runtime:
- `python3` (3.11+), `fzf`, `jq`, `adb`, `waydroid`, `scrcpy-server`

## Running Checks Before Committing

Every pull request should pass syntax, JS, and unit tests:

```bash
# 1. Bash syntax checks
bash -n mlde tui/mlde tui/lib/*.sh

# 2. Python syntax & unit tests
python3 -m py_compile *.py tests/*.py
python3 -m unittest discover -s tests -v
```

If you modify `phone_touch_server.py`, also verify the rendered JavaScript passes `node --check`.

## Safety & Conventions

- **Never target USB phones with `wm size` / `am` / `monkey`:** `tui/lib/status.sh` and `tui/lib/actions.sh` must only assign `ADB_DEV` to Waydroid's container IP (`192.168.240.*:5555`). USB phones are only for `adb reverse` in `setup_phone_adb_reverse()` / `ctl_phone_sync()`.
- **Keep `2S`, `3S`, `4S` layouts isolated:** `3S` lives in `hud`/`phone_hud`, while `2S` and `4S` live in `skill_huds["2"]` and `skill_huds["4"]`.
- **Commit messages:** Use clear conventional commits (`feat(...)`, `fix(...)`, `chore(...)`, `docs(...)`).
