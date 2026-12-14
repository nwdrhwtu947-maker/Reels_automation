import json
import os
import random
import subprocess
import time
from googleapiclient.discovery import build

POSTED_FILE = "posted.json"

NICHE_QUERIES = [
    "Bollywood Hollywood movie trailer breakdown update Hindi",
    "Human psychology relationship podcast Hindi",
    "Corporate job career reality podcast Hindi",
    "Indian mystery mythology facts podcast Hindi",
    "Viral world record amazing news Hindi",
]


def load_posted():
    if os.path.exists(POSTED_FILE):
        with open(POSTED_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def setup_cookies():
    cookies_data = os.environ.get("YT_COOKIES", "").strip()
    if cookies_data:
        with open("cookies.txt", "w", encoding="utf-8") as f:
            f.write(cookies_data)
        return "cookies.txt"
    return None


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
                raise RuntimeError("3 attempts ke baad stop kiya (account safety ke liye).")

            attempts += 1
            url = f"https://www.youtube.com/watch?v={vid_id}"
            out_path = "raw_clip.mp4"
            if os.path.exists(out_path):
                os.remove(out_path)

            cmd = [
                "yt-dlp",
                "--no-playlist",
                "--remote-components", "ejs:github",
                "--extractor-args", "youtube:player_client=web_creator,default",
                "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
                "--merge-output-format", "mp4",
                "-o", out_path,
            ]
            if cookies_file:
                cmd.extend(["--cookies", cookies_file])
            cmd.append(url)

            print(f"Trying download ({attempts}/3): {vid_id} | {title}")
            proc = subprocess.run(cmd, capture_output=True, text=True)

            if proc.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 100_000:
                print(f"Downloaded successfully: {vid_id}")
                return vid_id, title, out_path
            else:
                print(f"Skipped {vid_id}: {proc.stderr[-300:]}")
                time.sleep(3)

    raise RuntimeError("Koi bhi naya downloadable Hindi video nahi mila.")
