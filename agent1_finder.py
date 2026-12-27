import os
import re
import json
import glob
import random
import subprocess
from datetime import datetime, timezone, timedelta

CHANNELS = [
    ("Raj Shamani", "https://www.youtube.com/@rajshamani/videos"),
    ("BeerBiceps", "https://www.youtube.com/@BeerBiceps/videos"),
    ("Ranveer Allahbadia", "https://www.youtube.com/@RanveerAllahbadia/videos"),
    ("Nikhil Kamath", "https://www.youtube.com/@nikhil.kamath/videos"),
    ("Dostcast", "https://www.youtube.com/@Dostcast/videos"),
    ("Prakhar Ke Pravachan", "https://www.youtube.com/@PrakharKePravachan/videos"),
    ("RealHit", "https://www.youtube.com/@RealHitVideos/videos"),
    ("Think School", "https://www.youtube.com/@ThinkSchool/videos"),
    ("Abhi and Niyu", "https://www.youtube.com/@AbhiandNiyu/videos"),
]

DAILY_MOODS = [
    "money_business",
    "deep_motivation",
    "sad_betrayal",
    "hustle_attitude",
    "funny_roast",
]

POSTED_FILE = "posted_history.json"
DAILY_STATE_FILE = "daily_state.json"
COOKIES_FILE = "cookies.txt"


def _today_ist():
    ist = timezone(timedelta(hours=5, minutes=30))
    return datetime.now(ist).strftime("%Y-%m-%d")


def load_posted():
    items = set()
    for fname in (POSTED_FILE, "posted.json"):
        if os.path.exists(fname):
            try:
                with open(fname, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        items.update(str(x) for x in data)
            except Exception:
                pass
    return sorted(items)


def save_posted(clip_key):
    posted = set(load_posted())
    posted.add(clip_key)
    with open(POSTED_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(posted), f, indent=2)


def load_daily_state():
    today = _today_ist()
    if os.path.exists(DAILY_STATE_FILE):
        try:
            with open(DAILY_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data.get("date") == today:
                    return data
        except Exception:
            pass
    return {"date": today, "creators": [], "moods": []}


def save_daily_usage(creator, mood):
    state = load_daily_state()
    if creator not in state["creators"]:
        state["creators"].append(creator)
    if mood not in state["moods"]:
        state["moods"].append(mood)
    with open(DAILY_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def _setup_cookies():
    raw = os.environ.get("YT_COOKIES", "").strip()
    if raw:
        with open(COOKIES_FILE, "w", encoding="utf-8") as f:
            f.write(raw)
        return True
    return False


def _yt_cmd(has_cookies):
    cmd = ["yt-dlp", "--remote-components", "ejs:github", "--no-warnings"]
    if has_cookies and os.path.exists(COOKIES_FILE):
        cmd += ["--cookies", COOKIES_FILE]
    return cmd


def _fetch_channel_videos(channel_url, limit=10):
    cmd = [
        "yt-dlp", "--flat-playlist", "--dump-single-json",
        "--playlist-end", str(limit), channel_url
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    if res.returncode != 0:
        return []
    data = json.loads(res.stdout)
    return [
        (e["id"], e.get("title", "Podcast"))
        for e in data.get("entries", [])
        if e.get("id") and (e.get("duration") or 0) >= 600
    ]


def _ts_to_sec(ts):
    parts = ts.replace(",", ".").split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    return int(parts[0]) * 60 + float(parts[1])


def _parse_vtt(vtt_path):
    with open(vtt_path, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()

    lines, last_text = [], ""
    for blk in re.split(r"\n\s*\n", content):
        m = re.search(r"(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})", blk)
        if not m:
            continue
        s, e = int(_ts_to_sec(m.group(1))), int(_ts_to_sec(m.group(2)))
        raw_text = " ".join(
            l for l in blk.splitlines()
            if "-->" not in l and not l.strip().isdigit() and not l.startswith("WEBVTT")
        )
        clean = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", raw_text)).strip()
        if clean and clean != last_text:
            lines.append(f"[{s}-{e}] {clean}")
            last_text = clean
    return "\n".join(lines)


def _fetch_transcript_fast(video_id, has_cookies):
    url = f"https://www.youtube.com/watch?v={video_id}"
    prefix = f"_sub_{video_id}"
    for old in glob.glob(f"{prefix}*"):
        os.remove(old)

    cmd = _yt_cmd(has_cookies) + [
        "--skip-download", "--write-sub", "--write-auto-sub",
        "--sub-langs", "hi,en,hi-orig,en-orig",
        "--sub-format", "vtt", "-o", prefix, url
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    vtts = sorted(glob.glob(f"{prefix}*.vtt"))
    if not vtts:
        return ""

    chosen = next((v for v in vtts if ".hi" in v), vtts[0])
    transcript = _parse_vtt(chosen)
    for f in vtts:
        os.remove(f)
    return transcript


def find_podcast_candidates(max_candidates=3):
    """Roz alag creator + mood pick karke top podcast transcripts return karta hai."""
    has_cookies = _setup_cookies()
    posted = load_posted()
    daily = load_daily_state()

    unused_moods = [m for m in DAILY_MOODS if m not in daily["moods"]]
    target_mood = random.choice(unused_moods or DAILY_MOODS)

    fresh_channels = [c for c in CHANNELS if c[0] not in daily["creators"]]
    rest_channels = [c for c in CHANNELS if c[0] in daily["creators"]]
    random.shuffle(fresh_channels)
    random.shuffle(rest_channels)

    candidates = []
    for creator, ch_url in (fresh_channels + rest_channels):
        videos = _fetch_channel_videos(ch_url, limit=8)
        for vid, title in videos:
            vid_clips = [p for p in posted if p == vid or p.startswith(f"{vid}:")]
            if vid in posted or len(vid_clips) >= 5:
                continue
            print(f"Scanning [{creator}] {vid} | {title}")
            transcript = _fetch_transcript_fast(vid, has_cookies)
            if len(transcript) > 1000:
                used_ts = [p.split(":")[1] for p in vid_clips if ":" in p]
                candidates.append({
                    "creator": creator,
                    "video_id": vid,
                    "title": title,
                    "transcript": transcript,
                    "used_ts": used_ts,
                    "target_mood": target_mood,
                })
                break
        if len(candidates) >= max_candidates:
            break

    if not candidates:
        raise RuntimeError("Koi naya podcast transcript nahi mila.")
    return candidates


def download_section(video_id, start_sec, end_sec, out_path):
    has_cookies = _setup_cookies()
    buf_start = max(0, int(start_sec) - 3)
    buf_end = int(end_sec) + 3
    url = f"https://www.youtube.com/watch?v={video_id}"

    cmd = _yt_cmd(has_cookies) + [
        "--download-sections", f"*{buf_start}-{buf_end}",
        "--force-keyframes-at-cuts",
        "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b",
        "--merge-output-format", "mp4",
        "-o", out_path, "--force-overwrites", url
    ]
    if os.path.exists(out_path):
        os.remove(out_path)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if r.returncode != 0 or not os.path.exists(out_path):
        raise RuntimeError(f"Section download failed: {(r.stderr or '')[-250:]}")
    return buf_start


def fetch_online_bgm(search_query, out_path="_bgm_online.wav"):
    """Online YouTube se mood ke hisaab se Indian BGM/slow+reverb track download karta hai."""
    has_cookies = _setup_cookies()
    tmp_audio = "_bgm_raw"
    for f in glob.glob(f"{tmp_audio}*") + [out_path]:
        if os.path.exists(f):
            os.remove(f)

    cmd = _yt_cmd(has_cookies) + [
        f"ytsearch3:{search_query}",
        "--match-filter", "duration >= 45 & duration <= 360",
        "--max-downloads", "1",
        "-f", "ba/b",
        "-x", "--audio-format", "wav",
        "-o", f"{tmp_audio}.%(ext)s",
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    wavs = glob.glob(f"{tmp_audio}*.wav")
    if wavs:
        os.replace(wavs[0], out_path)
        return out_path
    return None


def fetch_online_broll(search_query, out_path="_broll_clip.mp4", clip_len=4):
    """Online YouTube (movie/meme/aesthetic) se short B-roll clip pull karta hai."""
    has_cookies = _setup_cookies()
    if os.path.exists(out_path):
        os.remove(out_path)

    cmd = _yt_cmd(has_cookies) + [
        f"ytsearch3:{search_query}",
        "--match-filter", "duration >= 6 & duration <= 240",
        "--max-downloads", "1",
        "--download-sections", f"*2-{2 + clip_len + 1}",
        "-f", "bv*[height<=720][ext=mp4]/b[height<=720]/b",
        "--merge-output-format", "mp4",
        "-o", out_path, "--force-overwrites",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=75)
    if r.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 50_000:
        return out_path
    return None
