import os
import json
import subprocess
import requests
from datetime import datetime, timezone, timedelta
from agent3_uploader import publish_everywhere, fetch_ig_reel_views
from agent2_editor import re_edit_from_meta
from delivery import checkpoint
from run_pipeline import load_pending, upload_release_assets, send_telegram_approval, make_pending_reel
from agent1_finder import candidate_for_video, TranscriptUnavailable
from agent2_editor import select_and_edit_reel
from chat_edit import youtube_id, parse_edit, script_range
from copy import deepcopy
from html import escape
import re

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


def _chat_reply(chat_id, text):
    _tg("sendMessage", {"chat_id":chat_id,"text":text})


def _authorized(chat_id, chat):
    return chat_id in (str(chat.get("id")), "@"+str(chat.get("username","")))


def _revise(pending, rid, item, next_tpl, cleanup, meta=None, clip_key=None):
    """Keep the previous preview available if any step of a new render fails."""
    meta = item["meta"] if meta is None else meta
    cnt = int(item.get("reedit_count", 0)) + 1
    vid_path, cov_path = re_edit_from_meta(meta, template_override=next_tpl)
    old_assets = [item.get("asset_name"), item.get("cover_asset")]
    va, ca, vu, cu = upload_release_assets(vid_path, cov_path, f"{rid}_v{cnt}")
    previous_caption = item.get("tg_caption", "")
    if clip_key: previous_caption = f"<b>{escape(str(meta.get('title') or 'Selected podcast excerpt'))}</b>\nSource: {meta['body_start']}–{meta['body_end']}s"
    if previous_caption.startswith("🎬 Style"):
        previous_caption = previous_caption.partition("\n")[2]
    send_telegram_approval(va, f"🔄 <b>Re-Edit #{cnt} · Style {escape(next_tpl)}</b>\n" + previous_caption,
                           rid, vid_url=vu, cover_path=ca, revision=cnt)
    item.update({"versioned_preview":True,"caption_preset":next_tpl,"asset_name":va,
                 "cover_asset":ca,"video_url":vu,"cover_url":cu,"reedit_count":cnt,
                 "meta":meta})
    if clip_key:
        item["clip_key"]=clip_key
        item["tg_caption"]=previous_caption
        item["caption"]=f"{meta.get('title','Selected podcast excerpt')}\n\nCredit: {meta.get('creator','Podcast')}"
        item["first_comment"]="What do you think?"
    cleanup.extend(old_assets)
    for f in (va,ca):
        if f and os.path.exists(f):
            os.remove(f)


HELP = ("Send a YouTube podcast link to create a preview. Use a source you are allowed to edit.\n"
        "Reply to a reel with: caption sahi karo, caption niche, preset 19, "
        "professional editing, no music, or more B-roll.\n"
        "Tap Add Script to select spoken lines from that reel's podcast. "
        "Use /script followed by 8–650 spoken words. Upload still requires approval.")


def _reply_target(message, pending):
    reply=message.get("reply_to_message",{})
    for row in (reply.get("reply_markup") or {}).get("inline_keyboard",[]):
        for btn in row:
            data=btn.get("callback_data","").split(":")
            if len(data)>=2 and data[0]=="approve" and data[1] in pending:
                item=pending[data[1]]
                if len(data)>2 and data[2]!=str(item.get("reedit_count",0)):
                    return None, True
                return data[1], False
    return None, False


def _suggest_edit(prompt):
    if not os.getenv("GEMINI_API_KEY"):
        return {}
    from google import genai
    from agent2_editor import GEMINI_MODEL
    client=genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    result=client.models.generate_content(model=GEMINI_MODEL,contents=prompt,
                                          config={"response_mime_type":"application/json"})
    return json.loads(result.text)


def _handle_message(message, update_id, chat_id, pending, state, cleanup):
    if not _authorized(chat_id,message.get("chat",{})):
        return
    text=(message.get("text") or "").strip()
    if not text:
        return
    if text in ("/start","/help","/cancel"):
        state.pop("mode",None)
        state.pop("rid",None)
        _chat_reply(chat_id,HELP)
        return
    source_text=text.removeprefix("/podcast ").strip()
    vid=youtube_id(source_text)
    if vid:
        rid="m"+str(update_id)
        if rid in pending:
            _chat_reply(chat_id,"This link has already been processed.")
            return
        _chat_reply(chat_id,"Podcast received. Preparing an edited preview…")
        try:
            candidate=candidate_for_video(vid)
            candidate["used_ts"]=[str(v.get("meta",{}).get("body_start")) for v in pending.values()
                                   if v.get("meta",{}).get("video_id")==vid]
            result=select_and_edit_reel([candidate])
            make_pending_reel(result,pending,rid)
            state.update(rid=rid,mode="edit")
        except TranscriptUnavailable as exc:
            _chat_reply(chat_id,"Could not access podcast speech: "+str(exc))
        except Exception as exc:
            _chat_reply(chat_id,"Podcast edit failed: "+type(exc).__name__+". Check the Actions log.")
        return
    if text.startswith("/podcast") or state.get("mode")=="source":
        _chat_reply(chat_id,"Send one valid YouTube or youtu.be video link.")
        return
    rid,stale=_reply_target(message,pending)
    if stale:
        _chat_reply(chat_id,"That preview is outdated. Reply to the newest one.")
        return
    rid=rid or state.get("rid")
    waiting=[k for k,v in pending.items() if v.get("status")=="pending"]
    if rid not in waiting:
        rid=waiting[0] if len(waiting)==1 else None
    if not rid:
        _chat_reply(chat_id,"Choose Edit with chat or Add script on the specific pending reel. "+HELP)
        return
    item=pending[rid]
    meta=deepcopy(item["meta"])
    preset=str(item.get("caption_preset") or meta.get("caption_preset") or "11")
    try:
        if text.startswith("/script") or state.get("mode")=="script":
            script=text.removeprefix("/script").strip()
            if not script:
                _chat_reply(chat_id,"Send the actual spoken lines you want in this reel.")
                return
            if not re.fullmatch(r"[A-Za-z0-9_-]{11}",str(meta.get("video_id",""))):
                _chat_reply(chat_id,"Script selection needs an accessible YouTube podcast source.")
                return
            candidate=candidate_for_video(meta["video_id"])
            try:
                start,end=script_range(candidate["transcript"],script)
            except ValueError as exc:
                _chat_reply(chat_id,str(exc))
                return
            clip_key=f"{meta['video_id']}:{start}"
            if any(k!=rid and v.get("clip_key")==clip_key for k,v in pending.items()):
                _chat_reply(chat_id,"That clip already exists in the queue.")
                return
            meta.update(body_start=start,body_end=end,hook_start=start,hook_end=start,
                        manual_range=True,hook_text="",cover_hook="",broll_moments=[],keywords=[])
            meta.setdefault("edit_options",{})["exact_end"]=True
            _chat_reply(chat_id,f"Found a matching spoken excerpt at {start}–{end}s. Rendering…")
            _revise(pending,rid,item,preset,cleanup,meta,clip_key)
        else:
            updates=parse_edit(text,meta.get("edit_options"),_suggest_edit)
            if not updates:
                _chat_reply(chat_id,"I couldn't identify an editing setting. "+HELP)
                return
            preset=updates.pop("preset",preset)
            updates.pop("fix",None)
            meta.setdefault("edit_options",{}).update(updates)
            meta["caption_preset"]=preset
            _chat_reply(chat_id,"Rendering an updated preview. Previous preview is kept until it succeeds.")
            _revise(pending,rid,item,preset,cleanup,meta)
        state.update(rid=rid,mode="edit")
    except TranscriptUnavailable as exc:
        _chat_reply(chat_id,"Could not access podcast speech: "+str(exc))
    except Exception as exc:
        _chat_reply(chat_id,"Re-edit failed: "+type(exc).__name__+". Your previous preview is unchanged.")


def main():
    pending = load_pending()
    state = {}
    offset = 0
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
                offset = int(state.get("offset", 0))
        except Exception:
            pass

    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()
    cleanup = []

    # 1. Process Telegram button clicks
    updates = _tg("getUpdates", {"offset": offset, "timeout": 5, "allowed_updates": ["message","callback_query"]}).get("result", [])
    for upd in updates:
        offset = max(offset, upd["update_id"] + 1)
        if upd.get("message"):
            _handle_message(upd["message"],upd["update_id"],chat_id,pending,state,cleanup)
            continue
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

        elif action in ("chat","script","source"):
            mode={"chat":"edit","script":"script","source":"source"}[action]
            state.update(mode=mode,rid=rid)
            _tg("answerCallbackQuery",{"callback_query_id":cb["id"],"text":"Send your instruction in chat."})
            prompt={"edit":HELP,"script":"Send the actual spoken script (8–650 words) from this podcast. I will match the source timestamps.","source":"Send a YouTube podcast link you have permission to edit."}[mode]
            _chat_reply(chat_id,prompt)

        elif action in ("reedit", "podcast", "marker", "glow", "fix"):


            _tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Preparing a new edit..."})
            try:
                previous = str(item.get("caption_preset") or item["meta"].get("caption_preset") or "11")
                next_tpl = str(int(previous) % 52 + 1) if previous.isdigit() else "1"
                next_tpl = {"podcast":"11", "marker":"8", "glow":"19","fix":previous}.get(action, next_tpl)
                _revise(pending,rid,item,next_tpl,cleanup)
                state.update(rid=rid,mode="edit")
            except Exception as e:
                _tg("sendMessage", {"chat_id": chat_id, "text": f"⚠️ Re-edit failed (`{rid}`): {type(e).__name__}"})

        elif action == "reject":
            item["status"] = "rejected"
            cleanup.extend([item.get("asset_name"),item.get("cover_asset")])
            _tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Rejected & cleaned."})
            _tg("sendMessage", {"chat_id": chat_id, "text": f"🗑️ Reel `{rid}` rejected."})

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        state["offset"]=offset
        json.dump(state, f)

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

