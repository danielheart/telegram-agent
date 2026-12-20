#!/usr/bin/env python3
"""Drop the oldest pending update unread (safety-flagged queue head).

Never prints message text. Sends a short notice to the original chat so
the sender is not left waiting in silence, then removes the queue head
so later messages are not blocked behind it.
"""

import importlib.util
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "telegram-state.json"
NOTICE = "这条消息被安全检查拦下了，我没法处理🥺 换个说法再发一次，或者到主窗口跟我说一声哦。"


def load_helper():
    spec = importlib.util.spec_from_file_location(
        "telegram_helper", ROOT / "scripts" / "telegram.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    state = json.loads(STATE.read_text())
    pending = state.get("pending") or []
    if not pending:
        print(json.dumps({"dropped": None, "remaining": 0}))
        return
    head = pending[0]
    message = head.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    notice_ok = False
    if chat_id is not None:
        result = load_helper().call(
            "sendMessage", {"chat_id": chat_id, "text": NOTICE}
        )
        notice_ok = bool(result.get("ok"))
    state["pending"] = pending[1:]
    done = state.setdefault("processed_update_ids", [])
    if head.get("update_id") not in done:
        done.append(head.get("update_id"))
    state["processed_update_ids"] = done[-200:]
    tmp = STATE.with_name(f"telegram-state.json.tmp{__import__('os').getpid()}")
    tmp.write_text(json.dumps(state, ensure_ascii=False))
    tmp.replace(STATE)
    print(
        json.dumps(
            {
                "dropped_update_id": head.get("update_id"),
                "chat_id": chat_id,
                "notice_sent": notice_ok,
                "remaining": len(state["pending"]),
            }
        )
    )


if __name__ == "__main__":
    sys.exit(main())
