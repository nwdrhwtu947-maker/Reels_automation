import os
import json
import subprocess

CHANNEL_URL = "https://www.youtube.com/@rajshamani/videos"
POSTED_FILE = "posted_history.json"
COOKIES_FILE = "cookies.txt"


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


def _setup_cookies():
    raw = os.environ.get("YT_COOKIES", "").strip()
    if raw:
        with open(COOKIES_FILE, "w", encoding="utf-8") as f:
            f.write(raw)
        return True
    return False


def _fetch_channel_videos(limit=15):
    cmd = [
        "yt-dlp", "--flat-playlist", "--dump-single-json",
        "--playlist-end", str(limit), CHANNEL_URL
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(res.stdout)
    entries = data.get("entries", [])
    return [
        (e["id"], e.get("title", "Raj Shamani Podcast"))
        for e in entries
        if e.get("id") and (e.get("duration") or 0) >= 600
    ]


def find_and_download_clip():
    has_cookies = _setup_cookies()
    posted = load_posted()
    videos = _fetch_channel_videos(20)

    candidates = []
    for vid, title in videos:
        vid_clips = [p for p in posted if p == vid or p.startswith(f"{vid}:")]
        if vid in posted or len(vid_clips) >= 4:
            continue
        candidates.append((vid, title, vid_clips))

    if not candidates:
        raise RuntimeError("Koi naya Raj Shamani podcast clip bacha nahi hai.")

    out_path = "raw_clip.mp4"
    for attempt, (vid, title, vid_clips) in enumerate(candidates[:3], 1):
        url = f"https://www.youtube.com/watch?v={vid}"
        print(f"Attempt {attempt}/3: {vid} | {title}")
        base = [
            "yt-dlp", "--remote-components", "ejs:github",
            "-f", "bv*[height<=2160]+ba/b[height<=2160]/bv*[height<=1080]+ba/b",
            "--merge-output-format", "mp4", "-o", out_path, "--force-overwrites"
        ]
        modes = [base + [url]]
        if has_cookies:
            modes.append(base + ["--cookies", COOKIES_FILE, url])
        modes.append(base + ["--proxy", "socks5://127.0.0.1:40000", url])

        for cmd in modes:
            if os.path.exists(out_path):
                os.remove(out_path)
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode == 0 and os.path.exists(out_path):
                return vid, title, out_path
            print("Mode failed:", (r.stderr or "")[-250:])

    raise RuntimeError("3 attempts ke baad download fail hua.")
