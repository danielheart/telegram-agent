#!/usr/bin/env python3
"""Send a Telegram reply and mark the update processed in one step."""

import argparse
import importlib.util
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(
    os.environ.get("TELEGRAM_AGENT_STATE", os.path.join(ROOT, "state")),
    "telegram-state.json",
)
spec = importlib.util.spec_from_file_location(
    "telegram_helper", os.path.join(ROOT, "scripts", "telegram.py")
)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--update-id", type=int, required=True)
    parser.add_argument("--chat-id", required=True)
    parser.add_argument("--reply-to", type=int)
    parser.add_argument("--text", default="")
    parser.add_argument("--photo", action="append", default=[],
                        help="repeatable; 2+ media go out as one album")
    parser.add_argument("--video", action="append", default=[],
                        help="repeatable; 2+ media go out as one album")
    args = parser.parse_args()

    items = ([("photo", p) for p in args.photo]
             + [("video", v) for v in args.video])
    if len(items) > 1:
        result = helper.send_media_group(
            args.chat_id, items, args.text, args.reply_to)
    elif items:
        field, path = items[0]
        method = "sendPhoto" if field == "photo" else "sendVideo"
        fields = {"chat_id": args.chat_id, "caption": args.text or None}
        if field == "video":
            # Telegram clients squash the preview if sendVideo omits dimensions.
            for key, value in helper.video_probe(path).items():
                fields[key] = str(value)
            fields["supports_streaming"] = "true"
        if args.reply_to is not None:
            fields["reply_parameters"] = json.dumps(
                {"message_id": args.reply_to})
        result = helper.call_multipart(
            method, fields, field, os.path.expanduser(path), timeout=120)
    else:
        payload = {"chat_id": args.chat_id, "text": args.text}
        if args.reply_to is not None:
            payload["reply_parameters"] = {"message_id": args.reply_to}
        result = helper.call("sendMessage", payload, timeout=30)
    if not result.get("ok"):
        print(json.dumps(result, ensure_ascii=False))
        return 1
    print('{"ok":true}')  # tiny output: it stays in the responder context

    try:
        with open(STATE, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, json.JSONDecodeError):
        state = {}
    state.setdefault("next_offset", args.update_id + 1)
    state.setdefault("processed_update_ids", [])
    state["pending"] = [u for u in state.get("pending", []) if u.get("update_id") != args.update_id]
    if args.update_id not in state["processed_update_ids"]:
        state["processed_update_ids"].append(args.update_id)
    state["processed_update_ids"] = state["processed_update_ids"][-200:]
    tmp = f"{STATE}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False)
    os.replace(tmp, STATE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
