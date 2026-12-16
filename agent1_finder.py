import json
import os
import subprocess

CHANNEL_URL = "https://www.youtube.com/@rajshamani/videos"
POSTED_FILE = "posted_history.json"
RAW_OUTPUT = "raw_clip.mp4"


def _save_cookies():
    cookies_data = os.environ.get("YT_COOKIES", "").strip()
    if not cookies_data:
        return None
    with open("cookies.txt", "w", encoding="utf-8") as f:
        f.write(cookies_data)
    lines = len(cookies_data.splitlines())
    print(f"Cookies saved ({lines} lines)")
    return "cookies.txt"


def load_posted():
    if os.path.exists(POSTED_FILE):
        try:
            with open(POSTED_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return set(data)
        except Exception:
            pass
    return set()


def _fetch_channel_videos():
    cmd = [
        "yt-dlp",
        "--flat-playlist",
        "--playlist-end",
        "15",
        "--dump-single-json",
        CHANNEL_URL,
    ]
    out = subprocess.check_output(cmd, text=True)
    data = json.loads(out)
    entries = data.get("entries") or []
    posted = load_posted()

    candidates = []
    for item in entries:
        vid = item.get("id")
        title = item.get("title") or "Raj Shamani Podcast"
        duration = item.get("duration") or 0
        if not vid or vid in posted:
            continue
        if duration and duration < 600:
            continue
        candidates.append((vid, title))
    return candidates


def _try_download(video_id, cookies_file=None, use_warp=False):
    if os.path.exists(RAW_OUTPUT):
        os.remove(RAW_OUTPUT)

    url = f"https://www.youtube.com/watch?v={video_id}"
    cmd = [
        "yt-dlp",
        "--remote-components",
        "ejs:github",
        "-f",
        "bv*[height<=2160]+ba/b[height<=2160]/b",
        "--merge-output-format",
        "mp4",
        "-o",
        RAW_OUTPUT,
    ]
    if use_warp:
        cmd += ["--proxy", "socks5://127.0.0.1:40000"]
    elif cookies_file:
        cmd += ["--cookies", cookies_file]

    cmd.append(url)
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or f"exit code {res.returncode}")
    return os.path.exists(RAW_OUTPUT)


def find_and_download_clip():
    cookies_file = _save_cookies()
    candidates = _fetch_channel_videos()

    if not candidates:
        raise RuntimeError("Raj Shamani channel par koi naya unposted podcast nahi mila.")

    for idx, (vid, title) in enumerate(candidates[:3], start=1):
        try:
            print(f"Trying download ({idx}/3) via WARP: {vid} | {title}")
            if _try_download(vid, cookies_file=cookies_file, use_warp=True):
                print(f"Downloaded successfully: {vid}")
                return vid, title, RAW_OUTPUT
        except Exception:
            print(f"WARP skipped, trying cookies for {vid}...")

        try:
            if _try_download(vid, cookies_file=cookies_file, use_warp=False):
                print(f"Downloaded successfully: {vid}")
                return vid, title, RAW_OUTPUT
        except Exception as e:
            print(f"Skipped {vid}: {e}")

    raise RuntimeError("3 attempts ke baad stop kiya.")
