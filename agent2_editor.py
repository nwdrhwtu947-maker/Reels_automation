import os
import json
import random
from agent1_finder import download_section, save_daily_usage
from editor_4_7 import process_clip_pro

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
STATS_FILE = "performance_stats.json"

def _compact_transcript(transcript, max_chars=48000):
    if len(transcript) <= max_chars:
        return transcript
    lines = transcript.splitlines()
    step = max(1, len(lines) // 950)
    return "\n".join(lines[::step])[:max_chars]


def _load_top_performing_hint():
    if not os.path.exists(STATS_FILE):
        return ""
    try:
        with open(STATS_FILE, "r", encoding="utf-8") as f:
            stats = json.load(f)
        best_moods = sorted(stats.get("mood_avg_views", {}).items(), key=lambda x: x[1], reverse=True)[:2]
        if best_moods:
            top_str = ", ".join(f"{m} ({int(v)} avg views)" for m, v in best_moods)
            return f"PAST DATA INSIGHT: Highest performing moods on this page are: {top_str}. Prioritize similar emotional hooks."
    except Exception:
        pass
    return ""


def _local_pick(cand):
    """Rank sentence-length windows locally, without a metered service."""
    import re
    rows = [(int(a),int(b),text.strip()) for a,b,text in
            re.findall(r"^\[(\d+)-(\d+)\] (.+)$", cand["transcript"], re.M)]
    used = [int(t) for t in cand.get("used_ts", []) if str(t).isdigit()]
    picks = []
    for i,(start,_,text) in enumerate(rows):
        if any(abs(start-old)<65 for old in used):
            continue
        for _,end,last in rows[i:i+80]:
            if end-start>60:
                break
            if end-start<45:
                continue
            score = (int(bool(re.search(r"[?0-9]|क्यों|कैसे|why|how",text,re.I)))*3
                     + int(last.endswith((".", "?", "!", "।")))*2
                     + int(i==0 or rows[i-1][2].endswith((".", "?", "!", "।"))))
            picks.append((score,-start,end,text))
    if not picks:
        raise ValueError("No unused 45–60 second window")
    score,neg,end,text = max(picks)
    title=cand["title"][:100]
    return dict(virality_score=score,body_start=-neg,body_end=end,hook_start=-neg,
                hook_end=-neg,seo_title=title,seo_caption=text[:150],hashtags="#Reels #Podcast")


def _render_from_meta(meta, template_override=None, alt_bgm=False):
    video_id = meta["video_id"]
    hs, he = int(meta["hook_start"]), int(meta["hook_end"])
    bs, be = int(meta["body_start"]), int(meta["body_end"])

    # Enforce 45s - 178s duration
    if be - bs < 45:
        be = bs + 50
    elif be - bs > 175:
        be = bs + 175

    use_hook = (2 <= (he - hs) <= 5) and abs(hs - bs) > 4
    dl_start = min(hs, bs) if use_hook else bs
    dl_end = max(he, be) if use_hook else be


    if use_hook and (dl_end - dl_start > 190):
        h_off = download_section(video_id, hs, he, "_raw_hook.mp4")
        b_off = download_section(video_id, bs, be, "_raw_body.mp4")
        video_path, cover_path = process_clip_pro(
            body_raw="_raw_body.mp4",
            body_s=bs - b_off,
            body_e=be - b_off,
            hook_raw="_raw_hook.mp4",
            hook_s=hs - h_off,
            hook_e=he - h_off,
            mood=meta.get("mood", "deep_motivation"),
            hook_text=meta.get("hook_text", ""),
            cover_hook=meta.get("cover_hook", ""),
            template_override=template_override,
        )
    else:
        off = download_section(video_id, dl_start, dl_end, "_raw_section.mp4")
        video_path, cover_path = process_clip_pro(
            body_raw="_raw_section.mp4",
            body_s=bs - off,
            body_e=be - off,
            hook_raw="_raw_section.mp4" if use_hook else None,
            hook_s=(hs - off) if use_hook else 0,
            hook_e=(he - off) if use_hook else 0,
            mood=meta.get("mood", "deep_motivation"),
            hook_text=meta.get("hook_text", ""),
            cover_hook=meta.get("cover_hook", ""),
            template_override=template_override,
        )

    for f in ("_raw_hook.mp4", "_raw_body.mp4", "_raw_section.mp4"):
        if os.path.exists(f):
            os.remove(f)

    return video_path, cover_path


def select_and_edit_reel(candidates):
    """Local ranking: candidates scan karke best viral clip render karta hai."""
    client = None
    perf_hint = _load_top_performing_hint()

    best_pick = None
    best_score = -1

    for cand in candidates:
        try:
            data = _local_pick(cand)
            score = int(data.get("virality_score", 0))
            print(f"Gatekeeper [{cand['creator']}] -> Score: {score}/100 | Mood: {data.get('mood')}")
            if score > best_score:
                best_score = score
                best_pick = (cand, data)

        except Exception as e:
            print(f"Analyze failed for {cand['video_id']}: {e}")

    if not best_pick:
        raise RuntimeError("Koi bhi valid viral clip select nahi ho paayi.")

    cand, data = best_pick
    meta = {
        "creator": cand["creator"],
        "video_id": cand["video_id"],
        "title": cand["title"],
        "mood": data.get("mood", cand["target_mood"]),
        "virality_score": best_score,
        "hook_start": int(data["hook_start"]),
        "hook_end": int(data["hook_end"]),
        "body_start": int(data["body_start"]),
        "body_end": int(data["body_end"]),
        "hook_text": data.get("hook_text", ""),
        "cover_hook": data.get("cover_hook", data.get("hook_text", "")),
        "seo_title": data.get("seo_title", cand["title"]),
        "seo_caption": data.get("seo_caption", ""),
        "first_comment": data.get("first_comment", "Agree ya Disagree? Comment mein batao 👇"),
        "hashtags": data.get("hashtags", "#podcast #hindi #reels #viral"),
    }

    from reel_captions import roman
    for field in ("hook_text","cover_hook","seo_title","seo_caption","first_comment","hashtags"):
        meta[field] = roman(meta[field])
    meta["preset"] = "Attention"
    video_path, cover_path = _render_from_meta(meta, meta["preset"])
    save_daily_usage(meta["creator"], meta["mood"])

    clip_key = f"{meta['video_id']}:{meta['body_start']}"
    social_caption = (
        f"{meta['seo_title']}\n\n"
        f"{meta['seo_caption']}\n\n"
        f"Credit: {roman(meta['creator'])}\n"
        f"{meta['hashtags']}"
    )
    tg_caption = (
        f"🔥 <b>{meta['seo_title']}</b>\n"
        f"🎙️ {roman(meta['creator'])} | 🎭 {meta['mood']}\n\n"
        f"{meta['seo_caption']}\n"
        f"💬 <i>First Comment:</i> {meta['first_comment']}"
    )

    return {
        "video_path": video_path,
        "cover_path": cover_path,
        "tg_caption": tg_caption,
        "social_caption": social_caption,
        "first_comment": meta["first_comment"],
        "clip_key": clip_key,
        "meta": meta,
    }


def re_edit_from_meta(meta, template_override=None):
    """Telegram '🔄 Re-Edit' button ke liye naye song + naye caption style se re-render."""
    return _render_from_meta(meta, template_override=template_override, alt_bgm=True)
