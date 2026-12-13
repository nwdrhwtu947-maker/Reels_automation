import json
import os
import requests

POSTED_FILE = "posted.json"
RAW_CLIP_PATH = "raw_clip.mp4"


def load_posted():
    if not os.path.exists(POSTED_FILE):
        return []
    with open(POSTED_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def find_and_download_clip():
    posted_ids = set(load_posted())

    search = requests.get(
        "https://archive.org/advancedsearch.php",
        params={
            "q": 'mediatype:movies AND (subject:"trailer" OR subject:"short" OR subject:"animation" OR subject:"action")',
            "fl[]": ["identifier", "title"],
            "sort[]": "downloads desc",
            "rows": 40,
            "output": "json",
        },
        timeout=30,
    ).json()

    selected = None
    for doc in search.get("response", {}).get("docs", []):
        item_id = doc["identifier"]
        if item_id in posted_ids:
            continue
        meta = requests.get(f"https://archive.org/metadata/{item_id}", timeout=30).json()
        for f in meta.get("files", []):
            name = f.get("name", "")
            size = int(f.get("size", 0) or 0)
            if name.lower().endswith(".mp4") and 1_000_000 <= size <= 25_000_000:
                selected = {
                    "id": item_id,
                    "title": doc.get("title", "Classic Movie Clip"),
                    "url": f"https://archive.org/download/{item_id}/{name}",
                }
                break
        if selected:
            break

    if not selected:
        raise RuntimeError("Koi naya unposted MP4 clip nahi mila.")

    with requests.get(selected["url"], stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(RAW_CLIP_PATH, "wb") as out:
            for chunk in r.iter_content(chunk_size=8192):
                out.write(chunk)

    print(f"Agent 1: Downloaded '{selected['title']}' ({selected['id']})")
    return selected["id"], selected["title"], RAW_CLIP_PATH
