import os
import json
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
        subprocess.run(["gh", "release", "create", RELEASE_TAG, "--title", "Pending Reels Queue", "--notes", "Auto-managed temp reels"], check=True)

    subprocess.run(["gh", "release", "upload", RELEASE_TAG, vid_asset, "--clobber"], check=True)
    vid_url = f"https://github.com/{repo}/releases/download/{RELEASE_TAG}/{vid_asset}"
    cov_url = None
    if has_cover:
        subprocess.run(["gh", "release", "upload", RELEASE_TAG, cov_asset, "--clobber"], check=True)
        cov_url = f"https://github.com/{repo}/releases/download/{RELEASE_TAG}/{cov_asset}"
    return vid_asset, cov_asset if has_cover else None, vid_url, cov_url


def send_telegram_approval(video_path, tg_caption, reel_id):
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
    with open(video_path, "rb") as f:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendVideo",
            data={"chat_id": chat_id, "caption": tg_caption[:1020], "parse_mode": "HTML", "reply_markup": markup},
            files={"video": f},
            timeout=120,
        )
    r.raise_for_status()


def main():
    candidates = find_podcast_candidates(max_candidates=3)
    res = select_and_edit_reel(candidates)

    reel_id = uuid.uuid4().hex[:8]
    vid_asset, cov_asset, vid_url, cov_url = upload_release_assets(res["video_path"], res["cover_path"], reel_id)
    send_telegram_approval(vid_asset, res["tg_caption"], reel_id)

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
