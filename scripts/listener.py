#!/usr/bin/env python3
"""Long-poll Telegram, show typing immediately, queue mentions for the agent.

Run detached so it never occupies the main chat:
  setsid python3 scripts/listener.py >> state/listener.log 2>&1 < /dev/null &
"""

import datetime
import fcntl
import importlib.util
import json
import os
import re
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DIR = os.environ.get("TELEGRAM_AGENT_STATE", os.path.join(ROOT, "state"))
os.makedirs(STATE_DIR, exist_ok=True)
STATE = os.path.join(STATE_DIR, "telegram-state.json")
HEARTBEAT = os.path.join(STATE_DIR, "listener-heartbeat.json")
LOCK = os.path.join(STATE_DIR, "listener.lock")

with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as fh:
    CONFIG = json.load(fh)
BOT_ID = CONFIG["bot_id"]
BOT_USERNAME = CONFIG["bot_username"]
AGENT_NAME = CONFIG.get("agent_name", "Sunny")
OWNER_NAME = CONFIG.get("owner_name", "")

spec = importlib.util.spec_from_file_location(
    "telegram_helper", os.path.join(ROOT, "scripts", "telegram.py")
)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


def load_state():
    try:
        with open(STATE, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, json.JSONDecodeError):
        state = {}
    state.setdefault("next_offset", 0)
    state.setdefault("processed_update_ids", [])
    state.setdefault("pending", [])
    return state


def save_state(state):
    tmp = f"{STATE}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False)
    os.replace(tmp, STATE)


def heartbeat(status):
    tmp = f"{HEARTBEAT}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"ts": time.time(), "pid": os.getpid(), "status": status}, fh)
    os.replace(tmp, HEARTBEAT)


def relevant(update):
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    if (msg.get("from") or {}).get("id") == BOT_ID:
        return False
    if chat.get("type") == "private":
        return True
    if chat.get("type") not in ("group", "supergroup"):
        return False
    text = msg.get("text") or msg.get("caption") or ""
    if BOT_USERNAME.lower() in text.lower():
        return True
    if ((msg.get("reply_to_message") or {}).get("from") or {}).get("id") == BOT_ID:
        return True
    # Only an explicit @mention (above) or a reply to this bot counts in a
    # group. A bare/other-bot command (e.g. /start@OtherBot) must not reply.
    return False


FAST_PATH = [
    (r"^(你好|您好|hi|hello|hey|哈喽|在吗|在么|在不在)[\s!！。.~]*$",
     f"你好，我是 {AGENT_NAME}，在的。有什么想聊的或需要我帮忙的？"),
    (r"^(测试|test|ping)[\s!！。.~]*$", "收到，连接正常，我在。"),
    (r"^/start$",
     f"你好，我是 {AGENT_NAME}，{OWNER_NAME} 的个人智能体。直接发消息给我，或者在群里艾特我，就可以聊天了。"),
    (r"^(谢谢|感谢|thanks|thank you)[\s!！。.~]*$", "不客气。"),
]


def fast_reply(update):
    msg = update.get("message") or {}
    text = re.sub(re.escape(BOT_USERNAME), "", msg.get("text") or "", flags=re.I).strip()
    if re.match(r"^(现在)?(几点|几点了|时间|当前时间)[\s?？!！。.]*$", text):
        return f"现在是 {datetime.datetime.now().strftime('%H:%M')}。"
    for pattern, reply in FAST_PATH:
        if re.match(pattern, text, flags=re.I):
            return reply
    return None


MEDIA_INDEX = os.path.join(STATE_DIR, "media", ".download-index.json")


def _load_media_index():
    try:
        with open(MEDIA_INDEX, encoding="utf-8") as fh:
            index = json.load(fh)
        return index if isinstance(index, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_media_index(index):
    os.makedirs(os.path.dirname(MEDIA_INDEX), exist_ok=True)
    tmp = MEDIA_INDEX + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(index, fh, ensure_ascii=False)
    os.replace(tmp, MEDIA_INDEX)


def _download_media(msg, dest_stem):
    """Return (media_type, dest_or_None, error_or_None) for a message's media.

    Attachments are deduplicated by file_unique_id (falling back to
    file_id): if the same attachment was downloaded before and the local
    file still exists, reuse that path instead of downloading again.
    """
    media_type = file_id = unique_id = ext = None
    if msg.get("photo"):
        item = msg["photo"][-1]
        media_type, ext = "photo", ".jpg"
    elif msg.get("video"):
        item, media_type, ext = msg["video"], "video", ".mp4"
    elif msg.get("animation"):
        item, media_type, ext = msg["animation"], "video", ".mp4"
    elif msg.get("document"):
        item, media_type = msg["document"], "document"
        ext = os.path.splitext(item.get("file_name") or "")[1] or ".bin"
    else:
        return None, None, None
    file_id = item.get("file_id")
    unique_id = item.get("file_unique_id") or file_id
    if not file_id:
        return None, None, None
    index = _load_media_index()
    cached = index.get(unique_id)
    if cached and os.path.isfile(cached):
        print(f"media dedupe hit {unique_id} -> {cached}", flush=True)
        return media_type, cached, None
    dest = os.path.join(STATE_DIR, "media", f"{dest_stem}{ext}")
    try:
        result = helper.download_file(file_id, dest)
    except Exception as exc:
        result = {"ok": False, "description": str(exc)}
    if result.get("ok"):
        index[unique_id] = dest
        _save_media_index(index)
        return media_type, dest, None
    return media_type, None, str(result.get("description") or result)[:200]


def attach_media(update):
    """Download photo/video/animation/document so the responder can see it.

    Also downloads media from the quoted (reply_to_message) message, so a
    reply like "@bot look at this video" carries the quoted video itself.
    """
    msg = update.get("message") or {}
    media_type, dest, error = _download_media(msg, update.get("update_id"))
    if media_type:
        update["_media_type"] = media_type
        if dest:
            update["_media_path"] = dest
        if error:
            update["_media_error"] = error
        print(f"media {media_type} update={update.get('update_id')} ok={bool(dest)}", flush=True)
    quoted = msg.get("reply_to_message") or {}
    if quoted:
        rtype, rdest, rerror = _download_media(
            quoted, f"{update.get('update_id')}-reply")
        if rtype:
            update["_reply_media_type"] = rtype
            if rdest:
                update["_reply_media_path"] = rdest
            if rerror:
                update["_reply_media_error"] = rerror
            print(f"reply media {rtype} update={update.get('update_id')} ok={bool(rdest)}", flush=True)


MEDIA_GROUP_WAIT = 2.5  # seconds to let album items arrive before queueing


def media_group_key(update):
    msg = update.get("message") or {}
    group_id = msg.get("media_group_id")
    if not group_id:
        return None
    return [str((msg.get("chat") or {}).get("id")), str(group_id),
            str((msg.get("from") or {}).get("id"))]


def merge_media_group(updates):
    """Merge one album's updates into a single queue item, or None.

    Album items arrive as separate messages; only one usually carries the
    caption/@mention. Relevance and caption are taken from any item, and
    every attachment is downloaded (deduplicated by file_unique_id).
    """
    updates = sorted(updates, key=lambda u: (u.get("message") or {}).get(
        "message_id") or 0)
    if not any(relevant(u) for u in updates):
        return None
    caption = ""
    primary = updates[0]
    for update in updates:
        msg = update.get("message") or {}
        text = msg.get("text") or msg.get("caption") or ""
        if text:
            caption, primary = text, update
            break
    merged = json.loads(json.dumps(primary))
    msg = merged.get("message") or {}
    if caption and not (msg.get("text") or msg.get("caption")):
        msg["caption"] = caption
    merged["_media_group_id"] = msg.get("media_group_id")
    merged["_group_update_ids"] = [u.get("update_id") for u in updates]
    items, paths = [], []
    for update in updates:
        umsg = update.get("message") or {}
        media_type, dest, error = _download_media(umsg, update.get("update_id"))
        if not media_type:
            continue
        item = {"message_id": umsg.get("message_id"),
                "media_type": media_type, "media_path": dest}
        if error:
            item["media_error"] = error
        items.append(item)
        if dest:
            paths.append(dest)
        print(f"album media {media_type} update={update.get('update_id')} "
              f"ok={bool(dest)}", flush=True)
    if items:
        merged["_media_items"] = items
        merged["_media_paths"] = paths
        merged["_media_type"] = items[0]["media_type"]
        if paths:
            merged["_media_path"] = paths[0]
        errors = [i["media_error"] for i in items if i.get("media_error")]
        if errors and not paths:
            merged["_media_error"] = errors[0]
    quoted = msg.get("reply_to_message") or {}
    if quoted:
        rtype, rdest, rerror = _download_media(
            quoted, f"{merged.get('update_id')}-reply")
        if rtype:
            merged["_reply_media_type"] = rtype
            if rdest:
                merged["_reply_media_path"] = rdest
            if rerror:
                merged["_reply_media_error"] = rerror
    return merged


def typing_loop(update_id, chat_id):
    deadline = time.time() + 600
    last_sent = 0
    while time.time() < deadline:
        if update_id not in [u.get("update_id") for u in load_state()["pending"]]:
            return
        if time.time() - last_sent >= 4:
            try:
                helper.call("sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=15)
            except Exception as exc:
                print(f"typing failed: {exc}", flush=True)
            last_sent = time.time()
        time.sleep(4)


def main():
    lock_fh = open(LOCK, "w")
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another listener is already running", flush=True)
        return 0
    print("listener started", flush=True)
    status = {"value": "polling"}

    def heartbeat_loop():
        while True:
            heartbeat(status["value"])
            time.sleep(10)

    threading.Thread(target=heartbeat_loop, daemon=True).start()
    conflict_backoff = 5
    while True:
        status["value"] = "polling"
        state = load_state()
        # Poll briefly while an album is still arriving so its items can
        # be merged instead of the caption-less ones being dropped.
        poll_timeout = 2 if state.get("media_group_buffer") else 25
        payload = {"timeout": poll_timeout}
        if state["next_offset"]:
            payload["offset"] = state["next_offset"]
        try:
            result = helper.call("getUpdates", payload, timeout=poll_timeout + 15)
        except Exception as exc:
            print(f"getUpdates error: {exc}", flush=True)
            status["value"] = "error"
            time.sleep(5)
            continue
        if not result.get("ok"):
            print(f"getUpdates not ok: {result}", flush=True)
            status["value"] = "error"
            if result.get("error_code") == 429:
                time.sleep(60)
            elif result.get("error_code") == 409:
                time.sleep(conflict_backoff)
                conflict_backoff = min(conflict_backoff * 2, 120)
            else:
                time.sleep(5)
            continue
        conflict_backoff = 5
        updates = result.get("result") or []
        try:
            process_updates(updates)
        except Exception as exc:
            print(f"process error: {exc!r}", flush=True)
            status["value"] = "error"
            time.sleep(5)


def process_updates(updates):
        state = load_state()
        initial_ids = {u.get("update_id") for u in state["pending"]}
        buffer = state.setdefault("media_group_buffer", [])
        known = (set(state["processed_update_ids"])
                 | {u.get("update_id") for u in state["pending"]}
                 | {u.get("update_id") for entry in buffer
                    for u in entry["updates"]})
        new_pending = []
        for update in updates:
            uid = update.get("update_id")
            if uid is not None:
                state["next_offset"] = max(state["next_offset"], uid + 1)
            if uid in known:
                continue
            known.add(uid)
            key = media_group_key(update)
            if key:
                entry = next((e for e in buffer if e["key"] == key), None)
                if entry is None:
                    entry = {"key": key, "updates": []}
                    buffer.append(entry)
                entry["updates"].append(update)
                entry["last_at"] = time.time()
                print(f"album item buffered {uid} group={key[1]} "
                      f"size={len(entry['updates'])}", flush=True)
                continue
            chat = (update.get("message") or {}).get("chat") or {}
            is_relevant = relevant(update)
            print(f"update {uid} chat_type={chat.get('type')} relevant={is_relevant}", flush=True)
            if not is_relevant:
                continue
            reply = fast_reply(update)
            if reply:
                msg = update.get("message") or {}
                payload = {"chat_id": chat.get("id"), "text": reply}
                if chat.get("type") == "private":
                    payload["reply_parameters"] = {"message_id": msg.get("message_id")}
                try:
                    sent = helper.call("sendMessage", payload, timeout=15)
                except Exception as exc:
                    sent = {"ok": False, "description": str(exc)}
                if sent.get("ok"):
                    state["processed_update_ids"].append(uid)
                    print(f"fast reply sent: {uid}", flush=True)
                    continue
            attach_media(update)
            state["pending"].append(update)
            new_pending.append((uid, chat.get("id")))
        # Flush albums that have stopped growing (or hit the 10-item cap).
        now = time.time()
        still_buffered = []
        for entry in buffer:
            if (len(entry["updates"]) < 10
                    and now - entry.get("last_at", 0) < MEDIA_GROUP_WAIT):
                still_buffered.append(entry)
                continue
            merged = merge_media_group(entry["updates"])
            for uid in (merged or {}).get("_group_update_ids") or [
                    u.get("update_id") for u in entry["updates"]]:
                if uid != (merged or {}).get("update_id"):
                    state["processed_update_ids"].append(uid)
            if merged:
                chat = (merged.get("message") or {}).get("chat") or {}
                state["pending"].append(merged)
                new_pending.append((merged.get("update_id"), chat.get("id")))
                print(f"album queued group={entry['key'][1]} "
                      f"items={len(entry['updates'])}", flush=True)
            else:
                print(f"album dropped group={entry['key'][1]} "
                      f"items={len(entry['updates'])}", flush=True)
        state["media_group_buffer"] = still_buffered
        state["processed_update_ids"] = state["processed_update_ids"][-200:]
        # Merge changes made meanwhile by reply/drop scripts so a replied
        # or dropped update is not resurrected by this save.
        fresh = load_state()
        done = set(fresh["processed_update_ids"]) | set(state["processed_update_ids"])
        state["processed_update_ids"] = sorted(done)[-200:]
        fresh_pending = {u.get("update_id") for u in fresh["pending"]}
        state["pending"] = [u for u in state["pending"]
                            if u.get("update_id") not in done
                            and (u.get("update_id") in fresh_pending
                                 or u.get("update_id") not in initial_ids)]
        save_state(state)
        for uid, chat_id in new_pending:
            try:
                helper.call("sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=15)
            except Exception as exc:
                print(f"typing failed: {exc}", flush=True)
            threading.Thread(target=typing_loop, args=(uid, chat_id), daemon=True).start()


if __name__ == "__main__":
    raise SystemExit(main())
