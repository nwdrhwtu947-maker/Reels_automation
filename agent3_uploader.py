import os
import time
import requests

GRAPH = "https://graph.facebook.com/v21.0"


def upload_instagram_reel(video_url, caption, cover_url=None, first_comment=None):
    token = os.environ.get("META_ACCESS_TOKEN", "").strip()
    ig_id = os.environ.get("IG_USER_ID", "").strip()
    if not token or not ig_id:
        return None, "IG Skipped"

    payload = {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption[:2200],
        "share_to_feed": "true",
        "access_token": token,
    }
    if cover_url:
        payload["cover_url"] = cover_url

    r = requests.post(f"{GRAPH}/{ig_id}/media", data=payload, timeout=60).json()
    if "id" not in r:
        raise RuntimeError(f"IG container failed: {r}")
    cid = r["id"]

    for _ in range(35):
        st = requests.get(f"{GRAPH}/{cid}", params={"fields": "status_code", "access_token": token}, timeout=30).json()
        code = st.get("status_code")
        if code == "FINISHED":
            break
        if code == "ERROR":
            raise RuntimeError(f"IG processing error: {st}")
        time.sleep(8)

    else:
        raise TimeoutError("Instagram processing has not completed")

    pub = requests.post(f"{GRAPH}/{ig_id}/media_publish", data={"creation_id": cid, "access_token": token}, timeout=60).json()
    if "id" not in pub:
        raise RuntimeError(f"IG publish failed: {pub}")
    media_id = pub["id"]

    try:
        if first_comment:
            requests.post(
                f"{GRAPH}/{media_id}/comments",
                data={"message": first_comment[:1000], "access_token": token},
                timeout=30
            )
    except requests.RequestException:
        print("Optional first comment failed after upload")
    return media_id, f"IG Live ({media_id})"


def upload_facebook_reel(video_url, caption, first_comment=None):
    token = os.environ.get("META_ACCESS_TOKEN", "").strip()
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    if not token or not page_id:
        return None, "FB Skipped"

    start = requests.post(f"{GRAPH}/{page_id}/video_reels", data={"upload_phase": "start", "access_token": token}, timeout=60).json()
    if "video_id" not in start:
        raise RuntimeError(f"FB start failed: {start}")
    vid_id, upload_url = start["video_id"], start["upload_url"]

    up = requests.post(upload_url, headers={"Authorization": f"OAuth {token}", "file_url": video_url}, timeout=120).json()
    if not up.get("success"):
        raise RuntimeError(f"FB upload failed: {up}")

    fin = requests.post(
        f"{GRAPH}/{page_id}/video_reels",
        data={
            "upload_phase": "finish",
            "video_id": vid_id,
            "video_state": "PUBLISHED",
            "description": caption[:2200],
            "access_token": token,
        },
        timeout=60
    ).json()
    if not fin.get("success"):
        raise RuntimeError(f"FB publish failed: {fin}")

    try:
        if first_comment:
            requests.post(f"{GRAPH}/{vid_id}/comments", data={"message": first_comment[:1000], "access_token": token}, timeout=30)
    except requests.RequestException:
        print("Optional first comment failed after upload")
    return vid_id, f"FB Live ({vid_id})"


def upload_youtube_short(video_url, title, description, first_comment=None):
    cid = os.environ.get("YT_CLIENT_ID", "").strip()
    csec = os.environ.get("YT_CLIENT_SECRET", "").strip()
    rtok = os.environ.get("YT_REFRESH_TOKEN", "").strip()
    if not (cid and csec and rtok):
        return None, "YT Skipped"

    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    local_mp4 = "_yt_upload.mp4"
    with requests.get(video_url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(local_mp4, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 512):
                f.write(chunk)

    creds = Credentials(
        token=None, refresh_token=rtok, token_uri="https://oauth2.googleapis.com/token",
        client_id=cid, client_secret=csec, scopes=["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.force-ssl"]
    )
    yt = build("youtube", "v3", credentials=creds)

    short_title = (title[:88] + " #Shorts") if "#shorts" not in title.lower() else title[:98]
    req = yt.videos().insert(
        part="snippet,status",
        body={
            "snippet": {"title": short_title, "description": description[:4500], "categoryId": "22"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
        },
        media_body=MediaFileUpload(local_mp4, mimetype="video/mp4", resumable=True),
    )
    resp = req.execute()
    vid_id = resp.get("id")
    if os.path.exists(local_mp4):
        os.remove(local_mp4)

    if vid_id and first_comment:
        try:
            yt.commentThreads().insert(
                part="snippet",
                body={"snippet": {"videoId": vid_id, "topLevelComment": {"snippet": {"textOriginal": first_comment}}}}
            ).execute()
        except Exception:
            pass
    return vid_id, f"YT Live ({vid_id})"


def fetch_ig_reel_views(ig_media_id):
    token = os.environ.get("META_ACCESS_TOKEN", "").strip()
    if not token or not ig_media_id:
        return None
    for metric in ("views", "plays"):
        try:
            r = requests.get(
                f"{GRAPH}/{ig_media_id}/insights",
                params={"metric": metric, "access_token": token},
                timeout=20
            ).json()
            vals = r.get("data", [{}])[0].get("values", [{}])
            if vals and "value" in vals[0]:
                return int(vals[0]["value"])
        except Exception:
            pass
    return None


def publish_everywhere(item, persist):
    from delivery import deliver
    url, caption = item["video_url"], item["caption"]
    comment = item.get("first_comment", "")
    title = item.get("meta", {}).get("seo_title", "Podcast Reel")
    return deliver(item, {
        "ig": lambda: upload_instagram_reel(url, caption, item.get("cover_url"), comment),
        "fb": lambda: upload_facebook_reel(url, caption, comment),
        "yt": lambda: upload_youtube_short(url, title, caption, comment),
    }, persist)
