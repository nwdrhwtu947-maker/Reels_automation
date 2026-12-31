import os
import json
import subprocess
import requests
from datetime import datetime, timezone, timedelta
from agent3_uploader import publish_everywhere, fetch_ig_reel_views
from agent2_editor import re_edit_from_meta
from delivery import checkpoint
from run_pipeline import load_pending, upload_release_assets, send_telegram_approval

STATE_FILE = "tg_state.json"
STATS_FILE = "performance_stats.json"
RELEASE_TAG = "pending-reels"
IST = timezone(timedelta(hours=5, minutes=30))
PRIME_SLOTS_IST = ["09:00", "12:00", "15:00", "18:30", "21:30"]


def _tg(method, payload=None):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    try:
        answer = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=payload or {}, timeout=30).json()
    except (requests.RequestException, ValueError):
        if method=="getUpdates":
            raise RuntimeError("Telegram unavailable. Check bot access.") from None
        print("Telegram notification failed", method)
        return {}
    if not answer.get("ok") and method=="getUpdates":
        raise RuntimeError("Telegram polling failed. Check bot configuration.")
    return answer


def _delete_asset(name):
    if name:
        subprocess.run(["gh", "release", "delete-asset", RELEASE_TAG, name, "--yes"], capture_output=True)


def _next_prime_slot(pending):
    """5-Slot Auto Spacing: Agla khali IST prime-time slot deta hai."""
    now = datetime.now(IST)
    taken = {v.get("scheduled_ist") for v in pending.values() if v.get("status") in ("queued", "published") and v.get("scheduled_ist")}

    for day_off in range(2 + len(taken)//len(PRIME_SLOTS_IST)):
        d = (now + timedelta(days=day_off)).date()
        for hhmm in PRIME_SLOTS_IST:
            h, m = map(int, hhmm.split(":"))
            slot_dt = datetime(d.year, d.month, d.day, h, m, tzinfo=IST)
            slot_iso = slot_dt.isoformat()
            if slot_iso in taken:
                continue
            if slot_dt >= now:
                return slot_iso
    raise RuntimeError("No open publishing slot")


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
            for field, label in (("preset", item.get("caption_preset") or item.get("meta",{}).get("caption_preset")),
                                 ("creator", item.get("meta",{}).get("creator"))):
                if label:
                    buckets = stats.setdefault(field+"_views",{})
                    buckets[str(label)] = (buckets.get(str(label),[]) + [views])[-20:]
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
    cleanup = []

    # 1. Process Telegram button clicks
    updates = _tg("getUpdates", {"offset": offset, "timeout": 5, "allowed_updates": ["callback_query"]}).get("result", [])
    for upd in updates:
        offset = max(offset, upd["update_id"] + 1)
        cb = upd.get("callback_query")
        if not cb or ":" not in cb.get("data", ""):
            continue

        chat = cb.get("message",{}).get("chat",{})
        if chat_id not in (str(chat.get("id")), "@"+str(chat.get("username",""))):
            continue
        action, rid, *version = cb["data"].split(":")
        item = pending.get(rid)
        if (not item or item.get("status") != "pending"
                or (version and version != [str(item.get("reedit_count",0))])
                or (not version and item.get("versioned_preview"))):
            _tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Already processed."})
            continue

        if action == "approve":
            slot_iso = _next_prime_slot(pending)
            slot_human = datetime.fromisoformat(slot_iso).strftime("%d %b, %I:%M %p IST")
            item["status"] = "queued"
            item["scheduled_ist"] = slot_iso
            _tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": f"Queued for {slot_human}"})
            _tg("sendMessage", {"chat_id": chat_id, "text": f"⏳ Reel `{rid}` approved!\nAuto-upload slot: *{slot_human}*", "parse_mode": "Markdown"})

        elif action in ("reedit", "podcast", "marker", "glow"):

            _tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Preparing a new edit..."})
            try:
                cnt = int(item.get("reedit_count", 0)) + 1
                previous = str(item.get("caption_preset") or item["meta"].get("caption_preset") or "0")
                next_tpl = str(int(previous) % 52 + 1) if previous.isdigit() else "1"
                next_tpl = {"podcast":"11", "marker":"8", "glow":"19"}.get(action, next_tpl)
                vid_path, cov_path = re_edit_from_meta(item["meta"], template_override=next_tpl)
                old_assets = [item.get("asset_name"),item.get("cover_asset")]
                va, ca, vu, cu = upload_release_assets(vid_path, cov_path, f"{rid}_v{cnt}")
                previous_caption = item.get("tg_caption", "")
                if previous_caption.startswith("🎬 Style"):
                    previous_caption = previous_caption.partition("\n")[2]
                send_telegram_approval(va, f"🔄 <b>Re-Edit #{cnt} · Style {next_tpl}</b>\n" + previous_caption,
                                       rid, vid_url=vu, cover_path=ca, revision=cnt)
                item.update({"versioned_preview": True, "caption_preset": next_tpl, "asset_name": va, "cover_asset": ca, "video_url": vu, "cover_url": cu, "reedit_count": cnt})
                cleanup.extend(old_assets)
                for f in (va, ca):
                    if f and os.path.exists(f):
                        os.remove(f)
            except Exception as e:
                _tg("sendMessage", {"chat_id": chat_id, "text": f"⚠️ Re-edit failed (`{rid}`): {type(e).__name__}"})

        elif action == "reject":
            item["status"] = "rejected"
            cleanup.extend([item.get("asset_name"),item.get("cover_asset")])
            _tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Rejected & cleaned."})
            _tg("sendMessage", {"chat_id": chat_id, "text": f"🗑️ Reel `{rid}` rejected."})

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"offset": offset}, f)

    checkpoint(pending)
    for asset in cleanup:
        _delete_asset(asset)

    # 2. Publish due queued reels (5-Slot IST Prime-Time)
    now = datetime.now(IST)
    for rid, item in pending.items():
        if item.get("status") != "queued":
            continue
        sched = datetime.fromisoformat(item["scheduled_ist"])
        if now >= sched:
            duplicate = any(
                other_id != rid and other.get("clip_key") and
                other.get("clip_key") == item.get("clip_key") and
                (other.get("status") == "published" or other.get("delivery"))
                for other_id, other in pending.items()
            )
            if duplicate:
                item["status"] = "needs_review"
                msg = "Duplicate clip detected. No upload attempted."
            else:
                msg = publish_everywhere(item, lambda: checkpoint(pending))
            done = item["status"] == "published"
            if done:
                item["published_at"] = now.isoformat()
            checkpoint(pending)
            if done:
                _delete_asset(item.get("asset_name"))
                _delete_asset(item.get("cover_asset"))
            _tg("sendMessage", {"chat_id": chat_id, "text": f"Reel {rid} · {item['status']}\n{msg}"})

    # 3. 48h Self-Learning Views Sync
    if _sync_48h_learning(pending):
        checkpoint(pending)


if __name__ == "__main__":
    main()
