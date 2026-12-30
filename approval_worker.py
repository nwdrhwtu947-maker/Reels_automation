import os
import json
import subprocess
import requests
from datetime import datetime, timezone, timedelta
from agent3_uploader import publish_everywhere, fetch_ig_reel_views
from agent2_editor import re_edit_from_meta
from run_pipeline import load_pending, save_pending, upload_release_assets, send_telegram_approval

STATE_FILE = "tg_state.json"
STATS_FILE = "performance_stats.json"
RELEASE_TAG = "pending-reels"
IST = timezone(timedelta(hours=5, minutes=30))
PRIME_SLOTS_IST = ["09:00", "12:00", "15:00", "18:30", "21:30"]


def _tg(method, payload=None):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    return requests.post(f"https://api.telegram.org/bot{token}/{method}", json=payload or {}, timeout=30).json()


def _delete_asset(name):
    if name:
        subprocess.run(["gh", "release", "delete-asset", RELEASE_TAG, name, "--yes"], capture_output=True)


def _next_prime_slot(pending):
    """5-Slot Auto Spacing: Agla khali IST prime-time slot deta hai."""
    now = datetime.now(IST)
    taken = {v.get("scheduled_ist") for v in pending.values() if v.get("status") in ("queued", "published") and v.get("scheduled_ist")}

    for day_off in range(4):
        d = (now + timedelta(days=day_off)).date()
        for hhmm in PRIME_SLOTS_IST:
            h, m = map(int, hhmm.split(":"))
            slot_dt = datetime(d.year, d.month, d.day, h, m, tzinfo=IST)
            slot_iso = slot_dt.isoformat()
            if slot_iso in taken:
                continue
            # Agar current time slot ke 25 min ke andar ya pehle hai, use le lo
            if slot_dt >= now - timedelta(minutes=25):
                return slot_iso
    return now.isoformat()


def _sync_48h_learning(pending):
    now = datetime.now(IST)
    stats = {"mood_views": {}, "mood_avg_views": {}}
    if os.path.exists(STATS_FILE):
        try:
            with open(STATS_FILE, "r", encoding="utf-8") as f:
                stats = json.load(f)
        except Exception:
            pass

    updated = False
    for rid, item in pending.items():
        if item.get("status") != "published" or item.get("stats_synced") or not item.get("ig_media_id"):
            continue
        pub_at = datetime.fromisoformat(item["published_at"])
        if (now - pub_at).total_seconds() < 48 * 3600:
            continue
        views = fetch_ig_reel_views(item["ig_media_id"])
        if views is not None:
            mood = item.get("meta", {}).get("mood", "deep_motivation")
            stats.setdefault("mood_views", {}).setdefault(mood, []).append(views)
            arr = stats["mood_views"][mood][-20:]
            stats["mood_views"][mood] = arr
            stats.setdefault("mood_avg_views", {})[mood] = round(sum(arr) / len(arr), 1)
            item["views_48h"] = views
            item["stats_synced"] = True
            updated = True

    if updated:
        with open(STATS_FILE, "w", encoding="utf-8") as f:
            json.dump(stats, f, indent=2)
    return updated


def main():
    pending = load_pending()
    if not pending:
        return

    offset = 0
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                offset = json.load(f).get("offset", 0)
        except Exception:
            pass

    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()
    changed = False

    # 1. Process Telegram button clicks
    updates = _tg("getUpdates", {"offset": offset, "timeout": 5, "allowed_updates": ["callback_query"]}).get("result", [])
    for upd in updates:
        offset = max(offset, upd["update_id"] + 1)
        cb = upd.get("callback_query")
        if not cb or ":" not in cb.get("data", ""):
            continue

        action, rid = cb["data"].split(":", 1)
        item = pending.get(rid)
        if not item or item.get("status") != "pending":
            _tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Already processed."})
            continue

        if action == "approve":
            slot_iso = _next_prime_slot(pending)
            slot_human = datetime.fromisoformat(slot_iso).strftime("%d %b, %I:%M %p IST")
            item["status"] = "queued"
            item["scheduled_ist"] = slot_iso
            _tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": f"Queued for {slot_human}"})
            _tg("sendMessage", {"chat_id": chat_id, "text": f"⏳ Reel `{rid}` approved!\nAuto-upload slot: *{slot_human}*", "parse_mode": "Markdown"})
            changed = True

        elif action == "reedit":
            _tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Re-editing with new style & song..."})
            try:
                cnt = int(item.get("reedit_count", 0)) + 1
                previous = str(item.get("caption_preset") or item["meta"].get("caption_preset") or "0")
                next_tpl = str(int(previous) % 52 + 1) if previous.isdigit() else "1"
                vid_path, cov_path = re_edit_from_meta(item["meta"], template_override=next_tpl)
                _delete_asset(item.get("asset_name"))
                _delete_asset(item.get("cover_asset"))
                va, ca, vu, cu = upload_release_assets(vid_path, cov_path, rid)
                send_telegram_approval(va, f"🔄 <b>Re-Edit #{cnt} ({next_tpl})</b>\n" + item.get("tg_caption", ""), rid)
                item.update({"caption_preset": next_tpl, "asset_name": va, "cover_asset": ca, "video_url": vu, "cover_url": cu, "reedit_count": cnt})
                for f in (va, ca):
                    if f and os.path.exists(f):
                        os.remove(f)
                changed = True
            except Exception as e:
                _tg("sendMessage", {"chat_id": chat_id, "text": f"⚠️ Re-edit failed (`{rid}`): {e}"})

        elif action == "reject":
            item["status"] = "rejected"
            _delete_asset(item.get("asset_name"))
            _delete_asset(item.get("cover_asset"))
            _tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Rejected & cleaned."})
            _tg("sendMessage", {"chat_id": chat_id, "text": f"🗑️ Reel `{rid}` rejected."})
            changed = True

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"offset": offset}, f)

    # 2. Publish due queued reels (5-Slot IST Prime-Time)
    now = datetime.now(IST)
    for rid, item in pending.items():
        if item.get("status") != "queued":
            continue
        sched = datetime.fromisoformat(item["scheduled_ist"])
        if now >= sched:
            try:
                ig_id, msg = publish_everywhere(item)
                item["status"] = "published"
                item["ig_media_id"] = ig_id
                item["published_at"] = now.isoformat()
                _delete_asset(item.get("asset_name"))
                _delete_asset(item.get("cover_asset"))
                _tg("sendMessage", {"chat_id": chat_id, "text": f"🚀 Reel `{rid}` Published!\n{msg}"})
                changed = True
            except Exception as e:
                _tg("sendMessage", {"chat_id": chat_id, "text": f"⚠️ Publish failed (`{rid}`): {e}"})

    # 3. 48h Self-Learning Views Sync
    if _sync_48h_learning(pending):
        changed = True

    if changed:
        save_pending(pending)


if __name__ == "__main__":
    main()
