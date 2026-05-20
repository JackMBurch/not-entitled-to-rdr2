#!/usr/bin/env python3
"""
Apply controlled CPU load during RDR2 / Rockstar launcher activation.

Workaround for "Your Social Club account is not entitled to Red Dead Redemption 2"
race condition: https://old.reddit.com/r/RDR2/comments/rot9kf/
"""

from __future__ import annotations

import argparse
import hashlib
import multiprocessing as mp
import os
import signal
import sys
import time
from dataclasses import dataclass
from typing import Sequence

# Process names seen on Windows, Linux+Wine/Proton, and Rockstar launcher.
GAME_PROCESS_NAMES: tuple[str, ...] = (
    "reddeadredemption2.exe",
    "rdr2.exe",
    "playrdr.exe",
    "launcher.exe",
    "rockstar games launcher.exe",
)

def _ignore_shutdown_signals() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)


def _interruptible_sleep(seconds: float, stop_event: mp.synchronize.Event) -> None:
    if seconds <= 0:
        return
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if stop_event.is_set():
            return
        time.sleep(min(0.05, deadline - time.monotonic()))


def _worker_main(
    stop_event: mp.synchronize.Event,
    duty_cycle: float,
    chunk_seconds: float,
) -> None:
    """Burn CPU with a duty cycle so total load stays below 100%."""
    _ignore_shutdown_signals()
    assert 0.0 < duty_cycle <= 1.0
    payload = b"rdr2-cpu-load"
    while not stop_event.is_set():
        work_until = time.perf_counter() + chunk_seconds * duty_cycle
        while time.perf_counter() < work_until:
            if stop_event.is_set():
                return
            payload = hashlib.sha256(payload).digest()
        if duty_cycle >= 1.0:
            continue
        _interruptible_sleep(chunk_seconds * (1.0 - duty_cycle), stop_event)


@dataclass(frozen=True)
class LoadConfig:
    workers: int
    duty_cycle: float
    chunk_seconds: float


def logical_cpu_count() -> int:
    count = os.cpu_count()
    if count is None or count < 1:
        return 1
    return count


def resolve_worker_count(
    threads: int | None,
    reserve: int,
    percent: float | None,
    logical_cpus: int,
) -> int:
    if threads is not None:
        if threads < 1:
            raise ValueError("--threads must be at least 1")
        return min(threads, logical_cpus)

    if percent is not None:
        if not 0.0 < percent <= 100.0:
            raise ValueError("--percent must be between 0 and 100 (exclusive of 0)")
        workers = int(logical_cpus * (percent / 100.0))
        return max(1, min(workers, logical_cpus))

    # Reddit OP: leave 1–2 threads free on a 20-thread CPU (used 18 workers).
    workers = logical_cpus - reserve
    return max(1, min(workers, logical_cpus))


class CpuLoadController:
    SHUTDOWN_TIMEOUT_SECONDS = 5.0

    def __init__(self, config: LoadConfig) -> None:
        self._config = config
        self._ctx = mp.get_context()
        self._stop = self._ctx.Event()
        self._processes: list[mp.Process] = []

    @property
    def worker_count(self) -> int:
        return self._config.workers

    def start(self) -> None:
        if self._processes:
            return
        self._stop.clear()
        for _ in range(self._config.workers):
            process = self._ctx.Process(
                target=_worker_main,
                args=(
                    self._stop,
                    self._config.duty_cycle,
                    self._config.chunk_seconds,
                ),
                daemon=True,
            )
            process.start()
            self._processes.append(process)

    def stop(self) -> None:
        self._stop.set()
        if not self._processes:
            return

        deadline = time.monotonic() + self.SHUTDOWN_TIMEOUT_SECONDS
        for process in self._processes:
            remaining = max(0.0, deadline - time.monotonic())
            process.join(timeout=remaining)

        for process in self._processes:
            if process.is_alive():
                process.terminate()

        for process in self._processes:
            if process.is_alive():
                process.join(timeout=1.0)

        for process in self._processes:
            if process.is_alive():
                process.kill()
                process.join(timeout=1.0)

        self._processes.clear()

    def __enter__(self) -> CpuLoadController:
        self.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self.stop()


def _read_proc_cmdline(pid: str) -> str:
    path = f"/proc/{pid}/cmdline"
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError:
        return ""
    return raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").lower()


def _linux_running_process_names() -> set[str]:
    names: set[str] = set()
    try:
        pids = os.listdir("/proc")
    except OSError:
        return names
    for pid in pids:
        if not pid.isdigit():
            continue
        cmdline = _read_proc_cmdline(pid)
        for token in cmdline.split():
            base = os.path.basename(token).lower()
            if base:
                names.add(base)
    return names


def _windows_running_process_names() -> set[str]:
    import subprocess

    try:
        completed = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW
            if hasattr(subprocess, "CREATE_NO_WINDOW")
            else 0,
        )
    except OSError:
        return set()
    if completed.returncode != 0:
        return set()

    names: set[str] = set()
    for line in completed.stdout.splitlines():
        if not line.strip():
            continue
        # Image Name is first CSV field.
        image = line.split(",", 1)[0].strip().strip('"')
        names.add(image.lower())
    return names


def running_process_names() -> set[str]:
    if sys.platform == "win32":
        return _windows_running_process_names()
    return _linux_running_process_names()


def find_matching_process(watch: Sequence[str]) -> str | None:
    running = running_process_names()
    watch_lower = {name.lower() for name in watch}
    for name in watch_lower:
        if name in running:
            return name
    return None


def wait_for_game_process(
    watch: Sequence[str],
    poll_seconds: float,
    timeout_seconds: float | None,
) -> str | None:
    deadline = None if timeout_seconds is None else time.monotonic() + timeout_seconds
    while True:
        match = find_matching_process(watch)
        if match is not None:
            return match
        if deadline is not None and time.monotonic() >= deadline:
            return None
        time.sleep(poll_seconds)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    logical = logical_cpu_count()
    parser = argparse.ArgumentParser(
        description=(
            "Apply controlled CPU load while Red Dead Redemption 2 activates. "
            "Keeps 1–2 logical CPUs free by default so Rockstar's launcher can finish."
        ),
        epilog=(
            "Typical flow: run this script, launch RDR2 from Steam/Rockstar, "
            "stop load once you reach the main menu."
        ),
    )
    parser.add_argument(
        "--threads",
        type=int,
        default=None,
        metavar="N",
        help=f"worker processes to spawn (default: logical CPUs − reserve, max {logical})",
    )
    parser.add_argument(
        "--reserve",
        type=int,
        default=2,
        metavar="N",
        help="logical CPUs to leave idle when --threads is not set (default: 2)",
    )
    parser.add_argument(
        "--percent",
        type=float,
        default=None,
        metavar="P",
        help="target share of logical CPUs to load (alternative to --reserve)",
    )
    parser.add_argument(
        "--duty",
        type=float,
        default=1.0,
        metavar="F",
        help="per-worker duty cycle 0–1; use <1 to avoid pegging each worker at 100%% (default: 1)",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="stop automatically after a game/launcher process is seen and --hold elapses",
    )
    parser.add_argument(
        "--watch-names",
        nargs="+",
        default=list(GAME_PROCESS_NAMES),
        metavar="EXE",
        help="process image names to watch (case-insensitive)",
    )
    parser.add_argument(
        "--hold",
        type=float,
        default=60.0,
        metavar="SEC",
        help="seconds to keep load after --watch sees a process (default: 60)",
    )
    parser.add_argument(
        "--watch-timeout",
        type=float,
        default=None,
        metavar="SEC",
        help="give up in --watch mode after SEC seconds (default: wait forever)",
    )
    parser.add_argument(
        "--poll",
        type=float,
        default=2.0,
        metavar="SEC",
        help="process poll interval for --watch (default: 2)",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    logical = logical_cpu_count()

    if not 0.0 < args.duty <= 1.0:
        print("error: --duty must be between 0 and 1 (exclusive of 0)", file=sys.stderr)
        return 2

    try:
        workers = resolve_worker_count(
            threads=args.threads,
            reserve=args.reserve,
            percent=args.percent,
            logical_cpus=logical,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    config = LoadConfig(workers=workers, duty_cycle=args.duty, chunk_seconds=0.05)
    reserved = logical - workers

    print(f"Logical CPUs: {logical}")
    print(f"Workers: {workers} (≈{reserved} logical CPU(s) left for the game/launcher)")
    print(f"Per-worker duty cycle: {args.duty:.0%}")
    print()
    print("Launch RDR2 now (Steam, Rockstar launcher, etc.).")
    if args.watch:
        print(
            f"Will stop {args.hold:.0f}s after seeing: "
            + ", ".join(args.watch_names)
        )
    else:
        print("Press Enter when you reach the main menu to stop CPU load.")
    print("Press Ctrl+C to stop at any time.")
    print()

    controller = CpuLoadController(config)
    exit_code = 0

    controller.start()
    try:
        if args.watch:
            print("Waiting for game/launcher process…", flush=True)
            match = wait_for_game_process(
                watch=args.watch_names,
                poll_seconds=args.poll,
                timeout_seconds=args.watch_timeout,
            )
            if match is None:
                print("Timed out waiting for a matching process.", file=sys.stderr)
                exit_code = 1
            else:
                print(f"Detected {match!r}; keeping load for {args.hold:.0f}s…", flush=True)
                time.sleep(args.hold)
        else:
            try:
                input()
            except EOFError:
                # Non-interactive: run until interrupted.
                print("(stdin closed — running until Ctrl+C)", flush=True)
                while True:
                    time.sleep(3600)
    except KeyboardInterrupt:
        print("\nStopping…", flush=True)
        exit_code = 130
    finally:
        controller.stop()

    if exit_code == 0:
        print("CPU load stopped.")
    return exit_code


if __name__ == "__main__":
    mp.freeze_support()
    raise SystemExit(main())
