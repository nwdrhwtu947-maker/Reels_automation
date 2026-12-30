"""Single always-on worker. Use a private Telegram chat with one bot consumer.
Set REVIEW_DB to the same absolute persistent SQLite file for worker and renderer.
Run python run_pipeline.py five times in advance with REVIEW_DB set, then keep
python ist_review.py running. Stop legacy cron and bot polling before cutover.
Review ambiguous sending/publishing rows manually. Never replay them blindly.
"""
import json
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SLOTS = ("08:30", "12:30", "17:00", "19:30", "21:30")


def connect():
    db = sqlite3.connect(os.environ["REVIEW_DB"], timeout=10)
    db.execute("""CREATE TABLE IF NOT EXISTS review(
        id TEXT PRIMARY KEY, clip TEXT UNIQUE NOT NULL, item TEXT NOT NULL,
        state TEXT NOT NULL, slot TEXT UNIQUE, msg INTEGER, media TEXT)""")
    return db


def stage(rid, item):
    from media_policy import check_item
    check_item(item)
    with connect() as db:
        db.execute("INSERT INTO review(id,clip,item,state) VALUES(?,?,?,'ready')",
                   (rid, item["clip_key"], json.dumps(item)))


def tg(method, **payload):
    import requests
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    result = requests.post(f"https://api.telegram.org/bot{token}/{method}",
                           json=payload, timeout=40).json()
    if not result.get("ok"):
        raise RuntimeError(method)
    return result["result"]


def notice(text):
    try:
        tg("sendMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"], text=text)
    except Exception:
        print("Notification failed", flush=True)


def deliver(now):
    if now.strftime("%H:%M") not in SLOTS:
        return
    slot = now.strftime("%Y-%m-%d %H:%M")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM review WHERE slot=?", (slot,)).fetchone():
            return
        row = db.execute("SELECT id,item FROM review WHERE state='ready' ORDER BY rowid LIMIT 1").fetchone()
        if not row:
            return
        rid, raw = row
        from media_policy import check_item
        try:
            check_item(json.loads(raw))
        except PermissionError:
            db.execute("UPDATE review SET state='blocked' WHERE id=?", (rid,))
            return
        db.execute("UPDATE review SET state='sending',slot=? WHERE id=?", (slot, rid))
    item = json.loads(raw)
    buttons = [[{"text": "👍 Instagram पर अपलोड करें", "callback_data": "ig:"+rid}],
               [{"text": "❌ Reject", "callback_data": "skip:"+rid}]]
    args = dict(chat_id=os.environ["TELEGRAM_CHAT_ID"],
                reply_markup={"inline_keyboard": buttons})
    caption = item["tg_caption"][:480]
    try:
        try:
            msg = tg("sendVideo", video=item["video_url"], caption=caption, **args)
        except RuntimeError:
            msg = tg("sendMessage", text=caption+"\n"+item["video_url"], **args)
    except Exception:
        notice(f"Check delivery of {rid} manually.")
        raise
    with connect() as db:
        db.execute("UPDATE review SET state='pending',msg=? WHERE id=?", (msg["message_id"], rid))


def publish(rid, item):
    from agent3_uploader import upload_instagram_reel
    try:
        from media_policy import check_item
        check_item(item)
        media, _ = upload_instagram_reel(item["video_url"], item["caption"], item.get("cover_url"))
    except Exception:
        media = None
    with connect() as db:
        db.execute("UPDATE review SET state=?,media=? WHERE id=?",
                   ("published" if media else "check", media, rid))
    notice(f"✅ Instagram live {rid} · {media}" if media else
           f"⚠️ {rid} upload unconfirmed. Check Instagram before retrying.")


def handle(cb, pool):
    chat = os.environ["TELEGRAM_CHAT_ID"]
    msg = cb.get("message", {})
    action, _, rid = cb.get("data", "").partition(":")
    if (str(msg.get("chat", {}).get("id")) != chat or
            str(cb.get("from", {}).get("id")) != chat or action not in ("ig", "skip")):
        return
    with connect() as db:
        row = db.execute("""UPDATE review SET state=? WHERE id=? AND msg=?
                          AND state='pending' RETURNING item""",
                         ("publishing" if action == "ig" else "rejected",
                          rid, msg.get("message_id"))).fetchone()
    text = "Already handled or unavailable"
    if row and action == "ig":
        pool.submit(publish, rid, json.loads(row[0]))
        text = "Instagram upload started"
    elif row:
        text = "Rejected"
    tg("answerCallbackQuery", callback_query_id=cb["id"], text=text)


def clock():
    while True:
        try:
            deliver(datetime.now(IST))
        except Exception as error:
            print("Dispatch error", type(error).__name__, flush=True)
        time.sleep(0.5)


if __name__ == "__main__":
    for key in ("TELEGRAM_CHAT_ID", "TELEGRAM_BOT_TOKEN", "IG_USER_ID", "META_ACCESS_TOKEN", "REVIEW_DB"):
        if not os.environ.get(key, "").strip():
            raise SystemExit("Missing "+key)
    if not os.environ["TELEGRAM_CHAT_ID"].isdigit():
        raise SystemExit("Use a private chat")
    offset = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        pool.submit(clock)
        while True:
            try:
                for update in tg("getUpdates", offset=offset, timeout=20, allowed_updates=["callback_query"]):
                    offset = update["update_id"] + 1
                    if "callback_query" in update:
                        handle(update["callback_query"], pool)
            except Exception as error:
                print("Polling error", type(error).__name__, flush=True)
                time.sleep(2)
