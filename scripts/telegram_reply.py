#!/usr/bin/env python3
"""Send a Telegram reply and mark the update processed in one step."""

import argparse
import importlib.util
import json
import os
import subprocess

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
    parser.add_argument("--photo")
    parser.add_argument("--video")
    args = parser.parse_args()

    if args.photo or args.video:
        field = "photo" if args.photo else "video"
        method = "sendPhoto" if args.photo else "sendVideo"
        fields = {"chat_id": args.chat_id, "caption": args.text or None}
        if args.video:
            # Telegram clients squash the preview if sendVideo omits dimensions.
            try:
                probe = subprocess.run(
                    ["ffprobe", "-v", "error", "-select_streams", "v:0",
                     "-show_entries", "stream=width,height:format=duration",
                     "-of", "json", os.path.expanduser(args.video)],
                    capture_output=True, text=True, timeout=15, check=True)
                info = json.loads(probe.stdout)
                stream = info["streams"][0]
                fields["width"] = str(stream["width"])
                fields["height"] = str(stream["height"])
                fields["duration"] = str(round(float(info["format"]["duration"])))
                fields["supports_streaming"] = "true"
            except Exception:
                pass
        result = helper.call_multipart(
            method,
            fields,
            field,
            os.path.expanduser(args.photo or args.video),
            timeout=120,
        )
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
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False)
    os.replace(tmp, STATE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
