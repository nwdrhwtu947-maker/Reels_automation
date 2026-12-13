import json
import os
import re
import requests

POSTED_FILE = "posted.json"
RAW_CLIP_PATH = "raw_clip.mp4"


def load_posted():
    if not os.path.exists(POSTED_FILE):
        return []
    with open(POSTED_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def is_hindi_or_latin_title(title):
    # Korean/Chinese/Japanese/Arabic/Russian scripts ko filter karega
    return not re.search(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\u0600-\u06ff\u0400-\u04ff]", title)


def find_and_download_clip():
    posted_ids = set(load_posted())

    search = requests.get(
        "https://archive.org/advancedsearch.php",
        params={
            "q": 'mediatype:movies AND (language:"Hindi" OR language:"hin" OR subject:"Hindi" OR subject:"Bollywood")',
            "fl[]": ["identifier", "title"],
            "sort[]": "downloads desc",
            "rows": 50,
            "output": "json",
        },
        timeout=30,
    ).json()

    selected = None
    for doc in search.get("response", {}).get("docs", []):
        item_id = doc["identifier"]
        title = doc.get("title", "Hindi Movie Clip")
        if item_id in posted_ids or not is_hindi_or_latin_title(title):
            continue
        meta = requests.get(f"https://archive.org/metadata/{item_id}", timeout=30).json()
        for f in meta.get("files", []):
            name = f.get("name", "")
            size = int(f.get("size", 0) or 0)
            if name.lower().endswith(".mp4") and 1_000_000 <= size <= 25_000_000:
                selected = {
                    "id": item_id,
                    "title": title,
                    "url": f"https://archive.org/download/{item_id}/{name}",
                }
                break
        if selected:
            break

    if not selected:
        raise RuntimeError("Koi naya unposted Hindi MP4 clip nahi mila.")

    with requests.get(selected["url"], stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(RAW_CLIP_PATH, "wb") as out:
            for chunk in r.iter_content(chunk_size=8192):
                out.write(chunk)

    print(f"Agent 1: Downloaded '{selected['title']}' ({selected['id']})")
    return selected["id"], selected["title"], RAW_CLIP_PATH
