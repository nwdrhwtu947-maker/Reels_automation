"""Cheap scheduled check: avoid installing the editor for empty Telegram polls."""
import json
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


def read_json(name, default):
    path = Path(name)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def needs_queue_work(pending, now):
    for item in pending.values():
        if item.get("status") == "queued":
            try:
                if datetime.fromisoformat(item["scheduled_ist"]) <= now:
                    return True
            except (TypeError, ValueError, KeyError):
                return True
        if item.get("status") == "published" and not item.get("stats_synced") and item.get("ig_media_id"):
            try:
                if datetime.fromisoformat(item["published_at"]) <= now - timedelta(hours=48):
                    return True
            except (TypeError, ValueError, KeyError):
                return True
    return False


def pending_updates(token, offset):
    request = Request(f"https://api.telegram.org/bot{token}/getUpdates",
                      data=json.dumps({"offset": offset, "limit": 1, "timeout": 0,
                                       "allowed_updates": ["message", "callback_query"]}).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=15) as response:
            result = json.load(response)
    except HTTPError as exc:
        if exc.code == 409:
            raise RuntimeError("Telegram polling conflict (409): check for another bot consumer or active webhook.") from None
        raise RuntimeError(f"Telegram probe failed (HTTP {exc.code}). Check bot access.") from None
    except (URLError, TimeoutError, ValueError):
        raise RuntimeError("Telegram probe unavailable; check bot access.") from None
    if not result.get("ok"):
        raise RuntimeError("Telegram probe rejected. Check bot configuration.")
    # Do not move the offset here: the worker acknowledges events only after checkpointing.
    return bool(result.get("result"))


def main():
    pending = read_json("pending_reels.json", {})
    state = read_json("tg_state.json", {})
    has_updates = pending_updates(os.environ["TELEGRAM_BOT_TOKEN"].strip(), int(state.get("offset", 0)))
    due = needs_queue_work(pending, datetime.now(timezone.utc))
    print(f"Telegram preflight: updates={has_updates}, queue_due={due}", flush=True)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        print(f"needed={'true' if has_updates or due else 'false'}", file=out)


if __name__ == "__main__":
    main()
