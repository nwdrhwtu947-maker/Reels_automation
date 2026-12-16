import os
import json
import requests
from agent1_finder import find_and_download_clip, load_posted, save_posted
from agent2_editor import edit_video


def send_telegram_video(video_path, caption, clip_key):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    url = f"https://api.telegram.org/bot{token}/sendVideo"
    markup = json.dumps({
        "inline_keyboard": [[
            {"text": "👍 Best Clip", "callback_data": f"good:{clip_key}"},
            {"text": "👎 Skip Topic", "callback_data": f"skip:{clip_key}"}
        ]]
    })
    with open(video_path, "rb") as f:
        r = requests.post(
            url,
            data={
                "chat_id": chat_id,
                "caption": caption[:1020],
                "parse_mode": "HTML",
                "reply_markup": markup
            },
            files={"video": f},
            timeout=120
        )
    r.raise_for_status()


def main():
    posted = load_posted()
    video_id, title, raw_path = find_and_download_clip()
    used_clips = [p.split(":")[1] for p in posted if p.startswith(f"{video_id}:")]

    ready_path, caption, clip_key = edit_video(video_id, raw_path, title, used_clips)
    send_telegram_video(ready_path, caption, clip_key)
    save_posted(clip_key)

    for f in (raw_path, ready_path):
        if f and os.path.exists(f):
            os.remove(f)
    print(f"Done! Sent & saved: {clip_key}")


if __name__ == "__main__":
    main()
