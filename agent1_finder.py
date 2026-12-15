import json
import os
import random
import subprocess
import time
from googleapiclient.discovery import build

POSTED_FILE = "posted.json"

NICHE_QUERIES = [
    "Bollywood new movie trailer breakdown Hindi",
    "Hollywood movie Hindi trailer update breakdown",
    "South Indian new movie trailer Hindi update",
    "Upcoming Bollywood movies trailer teaser Hindi",
    "Movie explained hidden details breakdown Hindi",
]


def load_posted():
    if os.path.exists(POSTED_FILE):
        with open(POSTED_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def setup_cookies():
    cookies_data = os.environ.get("YT_COOKIES", "").strip()
    if not cookies_data:
        return None
    if cookies_data.startswith("["):
        try:
            items = json.loads(cookies_data)
            lines = ["# Netscape HTTP Cookie File\n"]
            for c in items:
                domain = c.get("domain", "")
                flag = "TRUE" if domain.startswith(".") else "FALSE"
                path = c.get("path", "/")
                secure = "TRUE" if c.get("secure", False) else "FALSE"
                exp = str(int(c.get("expirationDate", 0)))
                name = c.get("name", "")
                val = c.get("value", "")
                lines.append(f"{domain}\t{flag}\t{path}\t{secure}\t{exp}\t{name}\t{val}\n")
            cookies_data = "".join(lines)
        except Exception:
            pass

    with open("cookies.txt", "w", encoding="utf-8") as f:
        f.write(cookies_data)
    return "cookies.txt"


def try_download(url, out_path, cookies_file=None, use_warp=False):
    if os.path.exists(out_path):
        os.remove(out_path)
    cmd = [
        "yt-dlp",
        "--no-playlist",
        "--remote-components", "ejs:github",
        "--extractor-args", "youtube:player_client=tv_downgraded,web,mweb",
        "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
        "--merge-output-format", "mp4",
        "-o", out_path,
    ]
    if use_warp:
        cmd.extend(["--proxy", "socks5://127.0.0.1:1080"])
    elif cookies_file:
        cmd.extend(["--cookies", cookies_file])
    cmd.append(url)
    return subprocess.run(cmd, capture_output=True, text=True)


def find_and_download_clip():
    api_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("YOUTUBE_API_KEY missing hai.")

    youtube = build("youtube", "v3", developerKey=api_key)
    posted_ids = load_posted()
    cookies_file = setup_cookies()

    queries = NICHE_QUERIES.copy()
    random.shuffle(queries)
    attempts = 0

    for query in queries:
        req = youtube.search().list(
            part="snippet",
            q=query,
            type="video",
            videoDuration="medium",
            relevanceLanguage="hi",
            regionCode="IN",
            order="viewCount",
            maxResults=5,
        )
        res = req.execute()

        for item in res.get("items", []):
            vid_id = item["id"]["videoId"]
            title = item["snippet"]["title"]

            if vid_id in posted_ids:
                continue

            if attempts >= 3:
                raise RuntimeError("3 attempts ke baad stop kiya.")

            attempts += 1
            url = f"https://www.youtube.com/watch?v={vid_id}"
            out_path = "raw_clip.mp4"

            print(f"Trying download ({attempts}/3) via WARP: {vid_id} | {title}")
            proc = try_download(url, out_path, use_warp=True)

            if (proc.returncode != 0 or not os.path.exists(out_path)) and cookies_file:
                print(f"WARP skipped, trying cookies for {vid_id}...")
                proc = try_download(url, out_path, cookies_file=cookies_file, use_warp=False)

            if proc.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 100_000:
                print(f"Downloaded successfully: {vid_id}")
                return vid_id, title, out_path
            else:
                print(f"Skipped {vid_id}: {proc.stderr[-500:]}")
                time.sleep(3)

    raise RuntimeError("Koi bhi naya downloadable Hindi movie video nahi mila.")
