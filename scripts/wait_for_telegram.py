#!/usr/bin/env python3
"""Block until pending Telegram messages exist, then print them compactly."""

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DIR = os.environ.get("TELEGRAM_AGENT_STATE", os.path.join(ROOT, "state"))
STATE = os.path.join(STATE_DIR, "telegram-state.json")
HEARTBEAT = os.path.join(STATE_DIR, "listener-heartbeat.json")
# Idle waits must not wake the model: a 900s timeout restarted by the duty
# agent costs a model turn every 15 minutes even when nothing arrived.
# Enforce a long minimum; pending messages still return immediately, and a
# stale listener heartbeat exits early so failures are still noticed.
MIN_TIMEOUT = int(os.environ.get("WAIT_MIN_SECONDS", "21600"))
TIMEOUT = max(int(sys.argv[1]) if len(sys.argv) > 1 else 21600, MIN_TIMEOUT)
deadline = time.time() + TIMEOUT
started = time.time()

while True:
    try:
        with open(STATE, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, json.JSONDecodeError):
        state = {}
    pending = state.get("pending") or []
    if pending:
        out = []
        for u in pending[:1]:
            msg = u.get("message") or {}
            chat = msg.get("chat") or {}
            sender = msg.get("from") or {}
            quoted = msg.get("reply_to_message") or {}
            qsender = quoted.get("from") or {}
            reply_to = None
            if quoted:
                reply_to = {
                    "message_id": quoted.get("message_id"),
                    "from": ((qsender.get("first_name") or "") + " " + (qsender.get("last_name") or "")).strip(),
                    "from_id": qsender.get("id"),
                    "from_username": qsender.get("username"),
                    "text": quoted.get("text") or quoted.get("caption") or "",
                    **(
                        {"media_type": u["_reply_media_type"],
                         "media_path": u.get("_reply_media_path")}
                        if u.get("_reply_media_type") else {}
                    ),
                    **({"media_error": u["_reply_media_error"]}
                       if u.get("_reply_media_error") else {}),
                }
            out.append({
                "update_id": u.get("update_id"),
                "chat_id": chat.get("id"),
                "chat_type": chat.get("type"),
                "message_id": msg.get("message_id"),
                "from": ((sender.get("first_name") or "") + " " + (sender.get("last_name") or "")).strip(),
                "from_id": sender.get("id"),
                "from_username": sender.get("username"),
                "text": msg.get("text") or msg.get("caption") or "",
                **(
                    {"media_type": u["_media_type"], "media_path": u.get("_media_path")}
                    if u.get("_media_type") else {}
                ),
                **(
                    {"media_group_id": u["_media_group_id"],
                     "media_paths": u.get("_media_paths") or [],
                     "media_items": u.get("_media_items") or []}
                    if u.get("_media_group_id") else {}
                ),
                **({"media_error": u["_media_error"]} if u.get("_media_error") else {}),
                **({"reply_to": reply_to} if reply_to else {}),
            })
        print(json.dumps({"pending": out}, ensure_ascii=False), flush=True)
        break
    if time.time() >= deadline:
        print(json.dumps({"pending": [], "timeout": True}), flush=True)
        break
    if time.time() - started > 180:
        try:
            with open(HEARTBEAT, encoding="utf-8") as fh:
                heartbeat_age = time.time() - float(json.load(fh)["ts"])
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            heartbeat_age = float("inf")
        if heartbeat_age > 180:
            print(json.dumps({"pending": [], "listener_stale": True}, ensure_ascii=False), flush=True)
            break
    time.sleep(0.5)
