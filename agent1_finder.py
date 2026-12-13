import json
import os
from googleapiclient.discovery import build
import yt_dlp

POSTED_FILE = "posted.json"
RAW_CLIP_PATH = "raw_clip.mp4"


def load_posted():
    if not os.path.exists(POSTED_FILE):
        return []
    with open(POSTED_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def find_and_download_clip():
    api_key = os.environ["YOUTUBE_API_KEY"]
    youtube = build("youtube", "v3", developerKey=api_key)
    posted_ids = set(load_posted())

    # India ke Top 10 Trending / Viral Hindi Shorts & Movie Clips
    search_response = youtube.search().list(
        part="snippet",
        q="hindi viral movie scene shorts OR trending hindi clips",
        type="video",
        videoDuration="short",
        order="viewCount",
        relevanceLanguage="hi",
        regionCode="IN",
        maxResults=10,
    ).execute()

    selected = None
    for item in search_response.get("items", []):
        vid = item["id"]["videoId"]
        if vid not in posted_ids:
            selected = {
                "id": vid,
                "title": item["snippet"]["title"],
                "url": f"https://www.youtube.com/watch?v={vid}",
            }
            break

    if not selected:
        raise RuntimeError("Top 10 me koi naya unposted Hindi clip nahi mila.")

    ydl_opts = {
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "outtmpl": RAW_CLIP_PATH,
        "merge_output_format": "mp4",
        "overwrites": True,
        "quiet": True,
    }

    cookies_text = os.getenv("YT_COOKIES", "").strip()
    if cookies_text:
        with open("/tmp/cookies.txt", "w", encoding="utf-8") as cf:
            cf.write(cookies_text)
        ydl_opts["cookiefile"] = "/tmp/cookies.txt"

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([selected["url"]])

    print(f"Agent 1: Downloaded '{selected['title']}' ({selected['id']})")
    return selected["id"], selected["title"], RAW_CLIP_PATH
