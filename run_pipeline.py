import os
import json
import time
import uuid
import subprocess
import requests
from agent1_finder import find_podcast_candidates, save_posted
from agent2_editor import select_and_edit_reel

PENDING_FILE = "pending_reels.json"
RELEASE_TAG = "pending-reels"


def load_pending():
    if os.path.exists(PENDING_FILE):
        try:
            with open(PENDING_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_pending(data):
    with open(PENDING_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def upload_release_assets(video_path, cover_path, reel_id):
    repo = os.environ["GITHUB_REPOSITORY"]
    vid_asset = f"reel_{reel_id}.mp4"
    cov_asset = f"cover_{reel_id}.jpg"
    os.replace(video_path, vid_asset)
    has_cover = bool(cover_path and os.path.exists(cover_path))
    if has_cover:
        os.replace(cover_path, cov_asset)

    chk = subprocess.run(["gh", "release", "view", RELEASE_TAG], capture_output=True)
    if chk.returncode != 0:
        subprocess.run(
            ["gh", "release", "create", RELEASE_TAG, "--title", "Pending Reels Queue", "--notes", "Auto-managed temp reels"],
            check=True,
        )

    subprocess.run(["gh", "release", "upload", RELEASE_TAG, vid_asset, "--clobber"], check=True)
    vid_url = f"https://github.com/{repo}/releases/download/{RELEASE_TAG}/{vid_asset}"
    cov_url = None
    if has_cover:
        subprocess.run(["gh", "release", "upload", RELEASE_TAG, cov_asset, "--clobber"], check=True)
        cov_url = f"https://github.com/{repo}/releases/download/{RELEASE_TAG}/{cov_asset}"
    return vid_asset, cov_asset if has_cover else None, vid_url, cov_url


def _make_telegram_preview(video_path, reel_id):
    """Creates a fast lightweight preview (<15 MB) for Telegram only. Full HD stays on GitHub Release."""
    size_mb = os.path.getsize(video_path) / (1024 * 1024)
    if size_mb <= 18:
        return video_path, False

    preview_path = f"_tg_preview_{reel_id}.mp4"
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", video_path,
                "-vf", "scale=540:960:flags=fast_bilinear,format=yuv420p",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
                "-maxrate", "900k", "-bufsize", "1800k",
                "-c:a", "aac", "-b:a", "96k",
                "-movflags", "+faststart", preview_path,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        if os.path.exists(preview_path) and os.path.getsize(preview_path) > 0:
            print(f"Telegram preview ready: {os.path.getsize(preview_path) / (1024 * 1024):.2f} MB (HD was {size_mb:.2f} MB)")
            return preview_path, True
    except Exception as e:
        print("Preview compress skipped, using original:", e)
    return video_path, False


def send_telegram_approval(video_path, tg_caption, reel_id, vid_url=None, cover_path=None):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()
    markup = json.dumps({
        "inline_keyboard": [
            [{"text": "✅ Upload IG + FB + YT", "callback_data": f"approve:{reel_id}"}],
            [
                {"text": "🔄 Re-Edit Style/Song", "callback_data": f"reedit:{reel_id}"},
                {"text": "❌ Reject", "callback_data": f"reject:{reel_id}"},
            ],
        ]
    })

    send_path, is_temp = _make_telegram_preview(video_path, reel_id)
    try:
        for attempt in range(1, 4):
            try:
                data = {
                    "chat_id": chat_id,
                    "caption": tg_caption[:1020],
                    "parse_mode": "HTML",
                    "reply_markup": markup,
                    "supports_streaming": "true",
                }
                with open(send_path, "rb") as f:
                    r = requests.post(
                        f"https://api.telegram.org/bot{token}/sendVideo",
                        data=data,
                        files={"video": f},
                        timeout=(30, 300),
                    )
                if r.status_code == 400:
                    data.pop("parse_mode", None)
                    with open(send_path, "rb") as f:
                        r = requests.post(
                            f"https://api.telegram.org/bot{token}/sendVideo",
                            data=data,
                            files={"video": f},
                            timeout=(30, 300),
                        )
                r.raise_for_status()
                return
            except Exception as e:
                print(f"Telegram sendVideo attempt {attempt}/3 failed: {e}")
                if attempt < 3:
                    time.sleep(5 * attempt)

        # Fallback: send cover photo or message with HD link + same approval buttons so job never fails
        fallback_text = f"{tg_caption[:850]}\n\n🎬 HD Video: {vid_url}" if vid_url else tg_caption[:1000]
        if cover_path and os.path.exists(cover_path):
            with open(cover_path, "rb") as f:
                r = requests.post(
                    f"https://api.telegram.org/bot{token}/sendPhoto",
                    data={"chat_id": chat_id, "caption": fallback_text[:1020], "reply_markup": markup},
                    files={"photo": f},
                    timeout=(30, 120),
                )
            r.raise_for_status()
            return

        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": fallback_text[:4000], "reply_markup": markup},
            timeout=(30, 120),
        )
        r.raise_for_status()
    finally:
        if is_temp and os.path.exists(send_path):
            os.remove(send_path)


def main():
    candidates = find_podcast_candidates(max_candidates=3)
    res = select_and_edit_reel(candidates)

    reel_id = uuid.uuid4().hex[:8]
    vid_asset, cov_asset, vid_url, cov_url = upload_release_assets(res["video_path"], res["cover_path"], reel_id)
    send_telegram_approval(vid_asset, res["tg_caption"], reel_id, vid_url=vid_url, cover_path=cov_asset)

    pending = load_pending()
    pending[reel_id] = {
        "clip_key": res["clip_key"],
        "asset_name": vid_asset,
        "cover_asset": cov_asset,
        "video_url": vid_url,
        "cover_url": cov_url,
        "caption": res["social_caption"],
        "tg_caption": res["tg_caption"],
        "first_comment": res["first_comment"],
        "meta": res["meta"],
        "status": "pending",
        "reedit_count": 0,
    }
    save_pending(pending)
    save_posted(res["clip_key"])

    for f in (vid_asset, cov_asset):
        if f and os.path.exists(f):
            os.remove(f)
    print(f"Sent for approval: {reel_id}")


if __name__ == "__main__":
    main()
