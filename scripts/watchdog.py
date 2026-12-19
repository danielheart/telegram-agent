#!/usr/bin/env python3
"""Watchdog: restart the Telegram listener when it drops.

Checks the listener heartbeat every 20 seconds. If the heartbeat is
stale (>90s) or missing and no listener process is alive, starts a new
detached listener. Never restarts on rate limit (429): if the state
file records rate_limited, it waits instead of hammering Telegram.
"""

import json
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / "state"
HEARTBEAT = STATE_DIR / "listener-heartbeat.json"
STATE = STATE_DIR / "telegram-state.json"
LOG = STATE_DIR / "listener.log"
CHECK_SECONDS = 20
STALE_SECONDS = 45


def listener_alive():
    for proc in pathlib.Path("/proc").glob("[0-9]*/cmdline"):
        try:
            cmd = proc.read_bytes().replace(b"\0", b" ").decode(errors="ignore")
        except OSError:
            continue
        if "scripts/listener.py" in cmd and "watchdog" not in cmd:
            return True
    return False


def rate_limited():
    try:
        state = json.loads(STATE.read_text())
    except (OSError, ValueError):
        return False
    return bool(state.get("rate_limited"))


def heartbeat_age():
    try:
        data = json.loads(HEARTBEAT.read_text())
        return time.time() - float(data["ts"]), data.get("status")
    except (OSError, ValueError, KeyError, TypeError):
        return None, None


def start_listener():
    with open(LOG, "ab") as log:
        subprocess.Popen(
            [sys.executable, str(ROOT / "scripts" / "listener.py")],
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            cwd=str(ROOT),
        )


def main():
    while True:
        age, status = heartbeat_age()
        stale = age is None or age > STALE_SECONDS
        if stale and not listener_alive() and not rate_limited():
            start_listener()
            time.sleep(30)  # give the new listener time to heartbeat
        time.sleep(CHECK_SECONDS)


if __name__ == "__main__":
    main()
