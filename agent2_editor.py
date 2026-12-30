import os
import json
import random
from google import genai
from agent1_finder import download_section, save_daily_usage
from editor_4_7 import process_clip_pro

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
STATS_FILE = "performance_stats.json"

MOOD_BGM_FALLBACKS = {
    "sad_betrayal": [
        "indian sad emotional lofi slowed reverb instrumental bgm",
        "hindi heartbreak emotional flute piano background music",
        "bollywood sad slowed reverb instrumental no vocals",
    ],
    "hustle_attitude": [
        "punjabi sigma attitude phonk beat instrumental bgm",
        "dark motivational bass boost phonk indian bgm",
        "intense hustle cinematic epic beat instrumental",
    ],
    "deep_motivation": [
        "interstellar hans zimmer emotional motivational indian edit bgm",
        "deep inspiring cinematic piano violin background music",
        "emotional success story indian reels bgm instrumental",
    ],
    "money_business": [
        "dark billionaire mindset luxury background music instrumental",
        "peaky blinders sigma business edit bgm no copyright",
        "minimalist wealth motivation bass beat instrumental",
    ],
    "funny_roast": [
        "funny indian comedy meme background music upbeat",
        "quirky roast podcast funny beat instrumental",
        "playful bollywood comedy bgm instrumental",
    ],
}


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


def _analyze_candidate(client, cand, perf_hint):
    prompt = f"""You are a top 1% viral Indian Reels editor (1M+ views target).
Analyze this FULL podcast transcript from {cand['creator']}: "{cand['title']}".
Preferred target mood today: {cand['target_mood']} (use it if a strong moment exists, otherwise pick the best matching mood).
Avoid timestamps near already posted clips: {cand['used_ts']}
{perf_hint}

STRICT RULES:
1. Pick the #1 highest-retention viral story arc (clean start on a full sentence, strong punchline/realization at the end).
2. DURATION: body_end - body_start MUST be between 45 and 175 seconds (min 45s, max 3 min).
3. COLD HOOK: Pick a 2.5 to 4 sec explosive line for cold-open (or set hook_start = body_start if the start itself is explosive).
4. MOOD: Choose strictly one of: ["money_business", "deep_motivation", "sad_betrayal", "hustle_attitude", "funny_roast"].
5. INDIAN BGM QUERY: Write a specific YouTube search query for an Indian/Bollywood/Punjabi slowed-reverb or emotional/attitude INSTRUMENTAL background song matching the exact emotion of this clip.
6. B-ROLL / MOVIE / MEME CLIPS: Suggest 2 to 4 visual cutaways (offsets in seconds from body_start) — can be Bollywood/Hollywood iconic movie scenes, funny meme reactions, or luxury/aesthetic cinematic shots matching what is being said.
7. VIRALITY SCORE: Be brutally honest (0-100). Score >= 85 ONLY if it truly has million-view potential.

Return ONLY valid JSON:
{{
  "virality_score": 91,
  "mood": "sad_betrayal",
  "hook_start": 1245,
  "hook_end": 1248,
  "body_start": 1200,
  "body_end": 1270,
  "cover_hook": "2-3 WORD COVER",
  "hook_text": "3-5 WORD VIRAL HOOK",
  "bgm_query": "arijit singh style sad slowed reverb instrumental bgm",
  "broll_moments": [
    {{"offset": 12, "duration": 3, "query": "bollywood sad rain scene cinematic edit"}},
    {{"offset": 35, "duration": 3, "query": "lone man walking night aesthetic cinematic"}}
  ],
  "seo_title": "Catchy Hinglish Viral Title",
  "seo_caption": "2-line engaging Hinglish caption with emotional punch",
  "first_comment": "Short engaging pinned comment question in Hinglish with emoji",
  "hashtags": "#podcast #hindi #reels #mindset #viral"
}}

Transcript:
{_compact_transcript(cand['transcript'])}"""

    res = client.models.generate_content(model=GEMINI_MODEL, contents=prompt)
    raw = (res.text or "").strip().strip("`")
    if raw.startswith("json"):
        raw = raw[4:].strip()
    return json.loads(raw)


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

    bgm_query = meta.get("bgm_query", "")
    if alt_bgm or not bgm_query:
        mood = meta.get("mood", "deep_motivation")
        bgm_query = random.choice(MOOD_BGM_FALLBACKS.get(mood, MOOD_BGM_FALLBACKS["deep_motivation"]))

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
            bgm_query=bgm_query,
            hook_text=meta.get("hook_text", ""),
            cover_hook=meta.get("cover_hook", ""),
            broll_moments=meta.get("broll_moments", []),
            watermark="GL",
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
            bgm_query=bgm_query,
            hook_text=meta.get("hook_text", ""),
            cover_hook=meta.get("cover_hook", ""),
            broll_moments=meta.get("broll_moments", []),
            watermark="GL",
            template_override=template_override,
        )

    for f in ("_raw_hook.mp4", "_raw_body.mp4", "_raw_section.mp4"):
        if os.path.exists(f):
            os.remove(f)

    return video_path, cover_path


def select_and_edit_reel(candidates):
    """85+ Viral Gatekeeper: candidates scan karke best viral clip render karta hai."""
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    perf_hint = _load_top_performing_hint()

    best_pick = None
    best_score = -1

    for cand in candidates:
        try:
            data = _analyze_candidate(client, cand, perf_hint)
            score = int(data.get("virality_score", 0))
            print(f"Gatekeeper [{cand['creator']}] -> Score: {score}/100 | Mood: {data.get('mood')}")
            if score > best_score:
                best_score = score
                best_pick = (cand, data)
            if score >= 85:
                break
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
        "bgm_query": data.get("bgm_query", ""),
        "broll_moments": data.get("broll_moments", []),
        "seo_title": data.get("seo_title", cand["title"]),
        "seo_caption": data.get("seo_caption", ""),
        "first_comment": data.get("first_comment", "Agree ya Disagree? Comment mein batao 👇"),
        "hashtags": data.get("hashtags", "#podcast #hindi #reels #viral"),
    }

    from gl_motion import choose_preset
    meta["caption_preset"] = choose_preset()
    video_path, cover_path = _render_from_meta(meta, template_override=meta["caption_preset"])
    save_daily_usage(meta["creator"], meta["mood"])

    clip_key = f"{meta['video_id']}:{meta['body_start']}"
    social_caption = (
        f"{meta['seo_title']}\n\n"
        f"{meta['seo_caption']}\n\n"
        f"Credit: {meta['creator']}\n"
        f"{meta['hashtags']}"
    )
    tg_caption = (
        f"🔥 <b>{meta['seo_title']}</b>\n"
        f"🎙️ {meta['creator']} | 🎭 {meta['mood']} | ⭐ {best_score}/100\n\n"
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
