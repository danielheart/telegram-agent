#!/usr/bin/env python3
"""Telegram Bot API helper.

Muse environment: token comes from the registered custom.telegram
credential as an hsurr: surrogate, swapped by the egress proxy.
Other environments: set TELEGRAM_BOT_TOKEN via your secret manager and
get_token() will use it. Never hardcode a real token here.
"""

import argparse
import json
import mimetypes
import os
import subprocess
import sys
import urllib.error
import urllib.request
import uuid


_TOKEN = None


def get_token():
    global _TOKEN
    if _TOKEN:
        return _TOKEN
    env_token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if env_token:
        _TOKEN = env_token
        return _TOKEN
    sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
    from dynamic_credentials import dynamic_credential_entry

    _TOKEN = dynamic_credential_entry("custom.telegram")["surrogate"]
    return _TOKEN


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def call(method, payload=None, timeout=60):
    # Keep the token/surrogate UNQUOTED after the literal "bot" prefix.
    # Percent-encoding an hsurr: surrogate makes the proxy skip the swap
    # and Telegram returns 404 even though the token is correct.
    url = f"https://api.telegram.org/bot{get_token()}/{method}"
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(
            request, timeout=timeout
        ) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            return json.loads(error.read().decode("utf-8"))
        except Exception:
            return {"ok": False, "error_code": error.code, "description": error.reason}


def call_multipart_files(method, fields, files, timeout=120):
    """POST multipart/form-data; files maps form field name -> local path."""
    url = f"https://api.telegram.org/bot{get_token()}/{method}"
    boundary = "----agent" + uuid.uuid4().hex
    body = b""
    for key, value in fields.items():
        if value is None:
            continue
        body += f"--{boundary}\r\n".encode()
        body += f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode()
        body += str(value).encode("utf-8") + b"\r\n"
    for file_field, file_path in files.items():
        filename = os.path.basename(file_path)
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        with open(file_path, "rb") as fh:
            data = fh.read()
        body += f"--{boundary}\r\n".encode()
        body += (
            f'Content-Disposition: form-data; name="{file_field}"; '
            f'filename="{filename}"\r\n'
        ).encode()
        body += f"Content-Type: {mime}\r\n\r\n".encode() + data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.build_opener(NoRedirect()).open(
            request, timeout=timeout
        ) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            return json.loads(error.read().decode("utf-8"))
        except Exception:
            return {"ok": False, "error_code": error.code, "description": error.reason}


def call_multipart(method, fields, file_field, file_path, timeout=120):
    """POST multipart/form-data with one file (sendPhoto/sendVideo)."""
    return call_multipart_files(method, fields, {file_field: file_path}, timeout)


MEDIA_EXT_TYPES = {
    ".jpg": "photo", ".jpeg": "photo", ".png": "photo", ".webp": "photo",
    ".mp4": "video", ".mov": "video", ".m4v": "video",
}


def video_probe(path):
    """width/height/duration for a local video, {} if ffprobe fails.

    Telegram clients squash the preview if sendVideo omits dimensions.
    """
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height:format=duration",
             "-of", "json", os.path.expanduser(path)],
            capture_output=True, text=True, timeout=15, check=True)
        info = json.loads(probe.stdout)
        stream = info["streams"][0]
        return {"width": stream["width"], "height": stream["height"],
                "duration": round(float(info["format"]["duration"]))}
    except Exception:
        return {}


def build_media_group(items, caption=""):
    """Build (media list, attach files) for sendMediaGroup.

    items: [(type, source)] where source is a local path (uploaded via
    attach://) or an existing Telegram file_id (sent as-is). The caption
    goes on the first item only.
    """
    media, files = [], {}
    for i, (media_type, source) in enumerate(items):
        entry = {"type": media_type}
        path = os.path.expanduser(source)
        if os.path.isfile(path):
            field = f"file{i}"
            entry["media"] = f"attach://{field}"
            files[field] = path
            if media_type == "video":
                entry.update(video_probe(path))
                entry["supports_streaming"] = True
        else:
            entry["media"] = source
        if i == 0 and caption:
            entry["caption"] = caption
        media.append(entry)
    return media, files


def send_media_group(chat_id, items, caption="", reply_to_message_id=None,
                     timeout=120):
    """Send 2-10 photos/videos as one album (sendMediaGroup)."""
    if not 2 <= len(items) <= 10:
        return {"ok": False,
                "description": "sendMediaGroup needs 2-10 items"}
    media, files = build_media_group(items, caption)
    fields = {"chat_id": chat_id, "media": json.dumps(media, ensure_ascii=False)}
    if reply_to_message_id is not None:
        fields["reply_parameters"] = json.dumps(
            {"message_id": reply_to_message_id})
    if files:
        return call_multipart_files("sendMediaGroup", fields, files, timeout)
    payload = {"chat_id": chat_id, "media": media}
    if reply_to_message_id is not None:
        payload["reply_parameters"] = {"message_id": reply_to_message_id}
    return call("sendMediaGroup", payload, timeout=timeout)


def download_file(file_id, dest_path, timeout=120):
    """Resolve file_id via getFile and download it to dest_path."""
    info = call("getFile", {"file_id": file_id}, timeout=30)
    if not info.get("ok"):
        return info
    remote = (info.get("result") or {}).get("file_path")
    if not remote:
        return {"ok": False, "description": "getFile returned no file_path"}
    url = f"https://api.telegram.org/file/bot{get_token()}/{remote}"
    request = urllib.request.Request(url)
    with urllib.request.build_opener(NoRedirect()).open(
        request, timeout=timeout
    ) as response:
        data = response.read()
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    with open(dest_path, "wb") as fh:
        fh.write(data)
    return {"ok": True, "result": {"path": dest_path, "bytes": len(data)}}


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("get-me")
    updates = sub.add_parser("get-updates")
    updates.add_argument("--offset", type=int)
    updates.add_argument("--timeout", type=int, default=0)
    send = sub.add_parser("send-message")
    send.add_argument("--chat-id", required=True)
    send.add_argument("--text", required=True)
    send.add_argument("--reply-to-message-id", type=int)
    action = sub.add_parser("send-chat-action")
    action.add_argument("--chat-id", required=True)
    action.add_argument("--action", default="typing")
    for name in ("send-photo", "send-video"):
        media = sub.add_parser(name)
        media.add_argument("--chat-id", required=True)
        media.add_argument("--file", required=True)
        media.add_argument("--caption", default="")
        media.add_argument("--reply-to-message-id", type=int)
    group = sub.add_parser("send-media-group")
    group.add_argument("--chat-id", required=True)
    group.add_argument("--caption", default="")
    group.add_argument("--reply-to-message-id", type=int)
    group.add_argument(
        "--media", action="append", default=[],
        help="repeatable, in order: photo:<path|file_id> or video:<path|file_id>")
    group.add_argument(
        "--file", action="append", default=[],
        help="repeatable local path; type inferred from extension")
    download = sub.add_parser("download-file")
    download.add_argument("--file-id", required=True)
    download.add_argument("--out", required=True)
    args = parser.parse_args()

    if args.command == "get-me":
        result = call("getMe")
    elif args.command == "get-updates":
        payload = {"timeout": args.timeout}
        if args.offset is not None:
            payload["offset"] = args.offset
        result = call("getUpdates", payload)
    elif args.command in ("send-photo", "send-video"):
        field = "photo" if args.command == "send-photo" else "video"
        method = "sendPhoto" if field == "photo" else "sendVideo"
        fields = {"chat_id": args.chat_id, "caption": args.caption or None}
        if args.reply_to_message_id is not None:
            fields["reply_parameters"] = json.dumps(
                {"message_id": args.reply_to_message_id})
        result = call_multipart(
            method, fields, field, os.path.expanduser(args.file))
    elif args.command == "send-media-group":
        items = []
        for spec in args.media:
            media_type, _, source = spec.partition(":")
            if media_type not in ("photo", "video") or not source:
                parser.error(f"--media must be photo:<path|file_id> or "
                             f"video:<path|file_id>, got {spec!r}")
            items.append((media_type, source))
        for path in args.file:
            ext = os.path.splitext(path)[1].lower()
            if ext not in MEDIA_EXT_TYPES:
                parser.error(f"cannot infer media type from {path!r}; "
                             f"use --media photo:{path}")
            items.append((MEDIA_EXT_TYPES[ext], path))
        result = send_media_group(
            args.chat_id, items, args.caption, args.reply_to_message_id)
    elif args.command == "download-file":
        result = download_file(args.file_id, os.path.expanduser(args.out))
    elif args.command == "send-chat-action":
        result = call("sendChatAction", {"chat_id": args.chat_id, "action": args.action})
    else:
        payload = {"chat_id": args.chat_id, "text": args.text}
        if args.reply_to_message_id is not None:
            payload["reply_parameters"] = {"message_id": args.reply_to_message_id}
        result = call("sendMessage", payload)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
