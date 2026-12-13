import json
import os
import re
from googleapiclient.discovery import build
import requests
import yt_dlp

POSTED_FILE = "posted.json"
RAW_CLIP_PATH = "raw_clip.mp4"


def load_posted():
    if not os.path.exists(POSTED_FILE):
        return []
    with open(POSTED_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def is_hindi_or_latin(title):
    return not re.search(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\u0600-\u06ff\u0400-\u04ff]", title)


def find_and_download_clip():
    api_key = os.environ["YOUTUBE_API_KEY"]
    youtube = build("youtube", "v3", developerKey=api_key)
    posted_ids = set(load_posted())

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

    ydl_opts = {
        "format": "bv*+ba/b",
        "outtmpl": RAW_CLIP_PATH,
        "merge_output_format": "mp4",
        "overwrites": True,
        "quiet": True,
        "remote_components": ["ejs:github"],
    }

    cookies_text = os.getenv("YT_COOKIES", "").strip()
    if cookies_text:
        with open("/tmp/cookies.txt", "w", encoding="utf-8") as cf:
            cf.write(cookies_text)
        ydl_opts["cookiefile"] = "/tmp/cookies.txt"

    for item in search_response.get("items", []):
        vid = item["id"]["videoId"]
        if vid in posted_ids:
            continue
        title = item["snippet"]["title"]
        url = f"https://www.youtube.com/watch?v={vid}"
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
            print(f"Agent 1: Downloaded YouTube '{title}' ({vid})")
            return vid, title, RAW_CLIP_PATH
        except Exception as e:
            print(f"Skipping YT {vid}: {e}")

    # Safe Hindi Fallback (agar YouTube cloud IP block kare)
    search = requests.get(
        "https://archive.org/advancedsearch.php",
        params={
            "q": 'mediatype:movies AND (language:"Hindi" OR language:"hin" OR subject:"Hindi" OR subject:"Bollywood")',
            "fl[]": ["identifier", "title"],
            "sort[]": "downloads desc",
            "rows": 40,
            "output": "json",
        },
        timeout=30,
    ).json()

    for doc in search.get("response", {}).get("docs", []):
        item_id = doc["identifier"]
        title = doc.get("title", "Hindi Movie Clip")
        if item_id in posted_ids or not is_hindi_or_latin(title):
            continue
        meta = requests.get(f"https://archive.org/metadata/{item_id}", timeout=30).json()
        for f in meta.get("files", []):
            name = f.get("name", "")
            size = int(f.get("size", 0) or 0)
            if name.lower().endswith(".mp4") and 1_000_000 <= size <= 25_000_000:
                url = f"https://archive.org/download/{item_id}/{name}"
                with requests.get(url, stream=True, timeout=120) as r:
                    r.raise_for_status()
                    with open(RAW_CLIP_PATH, "wb") as out:
                        for chunk in r.iter_content(chunk_size=8192):
                            out.write(chunk)
                print(f"Agent 1: Downloaded Archive Hindi '{title}' ({item_id})")
                return item_id, title, RAW_CLIP_PATH

    raise RuntimeError("Koi bhi naya Hindi clip nahi mila.")
