"""Record one Python stack dump when the Windows Tk loop stops responding."""
from __future__ import annotations

import faulthandler
import threading
import time
from pathlib import Path
from windows_ui_resources import low_system_memory, read_gui_resources


def watch_ui_loop(app, log_path: Path, *, stall_seconds: float = 15.0):
    stopped = threading.Event()
    heartbeat_interval = min(1.0, stall_seconds / 4)
    last_heartbeat = time.monotonic()

    def heartbeat():
        nonlocal last_heartbeat
        if not stopped.is_set():
            last_heartbeat = time.monotonic()
            app.after(max(1, round(heartbeat_interval * 1000)), heartbeat)

    def watch():
        last_check = last_heartbeat
        reported_heartbeat = None
        resumed = last_heartbeat
        while not stopped.wait(heartbeat_interval):
            now = time.monotonic()
            if now - last_check >= stall_seconds:
                resumed = now  # Give Tk a chance to run after the computer wakes.
            last_check = now
            observed = last_heartbeat
            if now - max(observed, resumed) < stall_seconds or observed == reported_heartbeat:
                continue
            reported_heartbeat = observed
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                mode = "w" if log_path.exists() and log_path.stat().st_size >= 1_000_000 else "a"
                with log_path.open(mode, encoding="utf-8") as log:
                    log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] Windows UI heartbeat stalled\n")
                    log.write(f"Resources: {read_gui_resources()} low_system_memory={low_system_memory()}\n")
                    log.flush()
                    faulthandler.dump_traceback(file=log, all_threads=True)
            except OSError:
                pass

    heartbeat()
    threading.Thread(target=watch, name="windows-ui-watchdog", daemon=True).start()
    return stopped.set
