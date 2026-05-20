# not-entitled-to-rdr2

Automates the [CPU load workaround](https://old.reddit.com/r/RDR2/comments/rot9kf/your_social_club_account_is_not_entitled_to_rdr2/) for Rockstar’s sporadic activation error:

> **Your Social Club account is not entitled to Red Dead Redemption 2**

Rockstar’s launcher can hit a race on fast CPUs. Applying moderate load during activation (while leaving 1–2 logical CPUs free) often lets activation complete. This repo runs that load for you—no 7-Zip folder, Prime95, or manual stress setup.

## Requirements

- **Python 3.9+** (stdlib only; no `pip install`)
- Linux, Windows, or macOS

## Quick start (Arch / Linux)

```bash
# From this repo
python3 rdr2_cpu_load.py
```

1. The script starts controlled CPU workers (default: all logical CPUs minus 2).
2. Launch RDR2 from Steam, Heroic, or the Rockstar launcher.
3. When you reach the **main menu**, press **Enter** to stop the load.

### Proton / Steam on Linux

Process names are usually still `RedDeadRedemption2.exe` under Wine. If `--watch` does not detect your setup, use interactive mode (default) and press Enter manually.

## Options

| Flag | Description |
|------|-------------|
| `--threads N` | Exact number of worker processes |
| `--reserve N` | Leave N logical CPUs idle (default: `2`) |
| `--percent P` | Use ~P% of logical CPUs instead of `--reserve` |
| `--duty F` | Per-worker duty cycle `0–1` (default: `1`) |
| `--watch` | Stop automatically after a game process is seen |
| `--hold SEC` | Keep load for SEC seconds after detection (default: `60`) |
| `--watch-timeout SEC` | Fail if no process is seen within SEC seconds |

### Examples

```bash
# 18 workers on a 20-thread CPU (matches the original Reddit post)
python3 rdr2_cpu_load.py --threads 18

# ~90% of logical CPUs
python3 rdr2_cpu_load.py --percent 90

# Auto-stop ~60s after RedDeadRedemption2.exe appears
python3 rdr2_cpu_load.py --watch --hold 75

# Slightly softer load per worker
python3 rdr2_cpu_load.py --duty 0.85
```

## How it works

- Spawns one multiprocessing worker per configured thread.
- Each worker runs a tight SHA-256 loop with an optional duty cycle so you can avoid pinning every worker at 100%.
- Default worker count is `logical_cpus - 2`, matching the original advice to leave 1–2 threads for the launcher.

## Disclaimer

This does not fix Rockstar’s bug; it only automates a community workaround. Prefer official fixes (verify files, DNS, support) when they apply. On Intel 12th gen and newer, disabling E-cores in BIOS is another approach some users report.

## License

MIT
