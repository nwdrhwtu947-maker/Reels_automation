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


def persist():
    """Actions installs a durable checkpoint before external side effects."""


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
    minute = now.hour*60+now.minute
    due = [s for s in SLOTS if 0 <= minute-int(s[:2])*60-int(s[3:]) <= 20]
    if not due:
        return
    slot = now.strftime("%Y-%m-%d ")+due[-1]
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
    persist()
    msg = preview(rid,json.loads(raw))
    with connect() as db:
        db.execute("UPDATE review SET state='pending',msg=? WHERE id=?", (msg["message_id"], rid))
    persist()


def preview(rid,item):
    buttons = [[{"text": "👍 Instagram पर अपलोड करें", "callback_data": "ig:"+rid}],
               [{"text":"🎨 Caption style", "callback_data":"menu0:"+rid}],
               [{"text": "❌ Reject", "callback_data": "skip:"+rid}]]
    args = dict(chat_id=os.environ["TELEGRAM_CHAT_ID"],
                reply_markup={"inline_keyboard": buttons})
    import re
    caption = item["meta"].get("preset","GL")+" · "+re.sub("<[^>]+>", "", item["tg_caption"])[:450]
    try:
        try:
            msg = tg("sendVideo", video=item["video_url"], caption=caption, **args)
        except RuntimeError:
            msg = tg("sendMessage", text=caption+"\n"+item["video_url"], **args)
    except Exception:
        notice(f"Check delivery of {rid} manually.")
        raise
    return msg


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
            str(cb.get("from", {}).get("id")) != chat):
        return
    if action.startswith(("menu","style")):
        from gl_motion import names
        styles = names()
        with connect() as db:
            row = db.execute("SELECT item FROM review WHERE id=? AND msg=? AND state='pending'",
                             (rid,msg.get("message_id"))).fetchone()
        if not row:
            return
        if action.startswith("menu") and action[4:].isdigit():
            page = int(action[4:]) % 7
            entries = [{"text":styles[i],"callback_data":f"style{i}:{rid}"}
                       for i in range(page*8,min(len(styles),page*8+8))]
            buttons = [entries[i:i+2] for i in range(0,len(entries),2)]
            buttons += [[{"text":label,"callback_data":f"menu{n%7}:{rid}"}
                         for n,label in ((page-1,"‹"),(page+1,"›"))],
                        [{"text":"👍 Instagram पर अपलोड करें","callback_data":"ig:"+rid},
                         {"text":"❌ Reject","callback_data":"skip:"+rid}]]
            tg("editMessageReplyMarkup",chat_id=chat,message_id=msg["message_id"],
               reply_markup={"inline_keyboard":buttons})
        elif action[5:].isdigit() and int(action[5:])<len(styles):
            item=json.loads(row[0])
            item["requested_style"]=styles[int(action[5:])]
            with connect() as db:
                db.execute("UPDATE review SET state='restyle',item=? WHERE id=? AND state='pending'",
                           (json.dumps(item),rid))
            persist()
            notice("New preview requested: "+item["requested_style"])
        return
    if action not in ("ig","skip"):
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
    try:
        tg("answerCallbackQuery", callback_query_id=cb["id"], text=text)
    except RuntimeError:
        pass  # Telegram may expire the callback during scheduled polling.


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
