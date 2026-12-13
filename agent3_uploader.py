import os
import time
import cloudinary
import cloudinary.uploader
import requests


def upload_to_cloudinary(video_path):
    cloudinary.config(cloudinary_url=os.environ["CLOUDINARY_URL"])
    res = cloudinary.uploader.upload(video_path, resource_type="video")
    return res["secure_url"], res["public_id"]


def delete_from_cloudinary(public_id):
    try:
        cloudinary.uploader.destroy(public_id, resource_type="video")
    except Exception as e:
        print(f"Cloudinary cleanup warning: {e}")


def post_instagram_reel(video_url, caption, ig_user_id, token):
    base = "https://graph.facebook.com/v21.0"
    create_res = requests.post(
        f"{base}/{ig_user_id}/media",
        data={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "access_token": token,
        },
        timeout=60,
    ).json()

    if "id" not in create_res:
        raise RuntimeError(f"IG media create failed: {create_res}")

    creation_id = create_res["id"]

    # Video processing complete hone ka wait karein
    for _ in range(15):
        status_res = requests.get(
            f"{base}/{creation_id}",
            params={"fields": "status_code", "access_token": token},
            timeout=30,
        ).json()
        code = status_res.get("status_code")
        if code == "FINISHED":
            break
        if code == "ERROR":
            raise RuntimeError(f"IG processing error: {status_res}")
        time.sleep(10)

    pub_res = requests.post(
        f"{base}/{ig_user_id}/media_publish",
        data={"creation_id": creation_id, "access_token": token},
        timeout=60,
    ).json()

    if "id" not in pub_res:
        raise RuntimeError(f"IG publish failed: {pub_res}")
    print(f"Agent 3: Instagram Reel published! ID: {pub_res['id']}")


def post_facebook_reel(video_url, caption, fb_page_id, token):
    base = "https://graph.facebook.com/v21.0"
    res = requests.post(
        f"{base}/{fb_page_id}/videos",
        data={
            "file_url": video_url,
            "description": caption,
            "access_token": token,
        },
        timeout=60,
    ).json()

    if "id" not in res:
        raise RuntimeError(f"FB upload failed: {res}")
    print(f"Agent 3: Facebook Video/Reel published! ID: {res['id']}")


def publish_reel(video_path, caption):
    token = os.environ["META_ACCESS_TOKEN"]
    ig_user_id = os.environ["IG_USER_ID"]
    fb_page_id = os.environ["FB_PAGE_ID"]

    video_url, public_id = upload_to_cloudinary(video_path)
    try:
        post_instagram_reel(video_url, caption, ig_user_id, token)
        post_facebook_reel(video_url, caption, fb_page_id, token)
    finally:
        delete_from_cloudinary(public_id)
