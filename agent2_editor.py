import os
import json
import subprocess
from faster_whisper import WhisperModel
from google import genai
from editor_4_7 import process_clip_pro


def _extract_transcript(video_path):
    subprocess.run(["ffmpeg", "-y", "-i", video_path, "-ar", "16000", "-ac", "1", "_full.wav"], check=True)
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segs, _ = model.transcribe("_full.wav")
    lines = [f"[{int(s.start)}-{int(s.end)}] {s.text.strip()}" for s in segs]
    if os.path.exists("_full.wav"):
        os.remove("_full.wav")
    return "\n".join(lines[:450])


def edit_video(video_id, raw_path, title, used_clips=None):
    used_clips = used_clips or []
    transcript = _extract_transcript(raw_path)
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

    prompt = f"""You are an elite viral Reels editor. Analyze this podcast transcript from '{title}'.
Avoid already posted start timestamps: {used_clips}
Pick the #1 most TRENDING & VIRAL topic moment (AI, Money, Business, Geopolitics, Psychology, Relationships, or bold opinions).
STRICT DURATION RULE: body_end - body_start MUST be between 45 seconds and 165 seconds (min 40s, max 180s).
Return ONLY valid JSON:
{{
  "hook_start": 0,
  "hook_end": 4,
  "body_start": 120,
  "body_end": 185,
  "hook_banner": "3-5 WORD VIRAL HOOK",
  "broll_keyword": "1-2 word visual keyword",
  "virality_score": 90,
  "seo_title": "Catchy Hinglish Trending Title",
  "seo_caption": "2-line engaging Hinglish caption with CTA",
  "hashtags": "#rajshamani #podcast #trending #hindi #reels"
}}
Transcript:
{transcript}"""

    res = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt)
    raw = (res.text or "").strip().strip("`")
    if raw.startswith("json"):
        raw = raw[4:].strip()
    try:
        data = json.loads(raw)
    except Exception:
        data = {
            "hook_start": 60, "hook_end": 64, "body_start": 64, "body_end": 124,
            "hook_banner": "MUST WATCH TRENDING", "broll_keyword": "",
            "virality_score": 85, "seo_title": title,
            "seo_caption": "Ye trending baat sunni zaroori hai!", "hashtags": "#rajshamani #podcast #trending"
        }

    hs, he = int(data["hook_start"]), int(data["hook_end"])
    bs, be = int(data["body_start"]), int(data["body_end"])
    if be - bs < 42:
        be = bs + 50
    elif be - bs > 170:
        be = bs + 170

    ready_path = process_clip_pro(
        raw_path, hs, he, bs, be,
        data.get("hook_banner", ""), data.get("broll_keyword", "")
    )
    clip_key = f"{video_id}:{bs}"
    tg_caption = (
        f"🔥 <b>{data.get('seo_title', title)}</b> (Score: {data.get('virality_score', 85)}/100)\n\n"
        f"{data.get('seo_caption', '')}\n\n"
        f"{data.get('hashtags', '')}"
    )
    return ready_path, tg_caption, clip_key
