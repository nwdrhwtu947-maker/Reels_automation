import os
import requests


def publish_reel(video_path, caption):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip().removeprefix("bot")
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()

    print(f"Token check -> len={len(token)}, has_colon={':' in token}, valid_prefix={token.split(':')[0].isdigit()}")

    url = f"https://api.telegram.org/bot{token}/sendVideo"
    with open(video_path, "rb") as video_file:
        resp = requests.post(
            url,
            data={
                "chat_id": chat_id,
                "caption": caption[:1000],
                "supports_streaming": True,
            },
            files={"video": video_file},
            timeout=120,
        ).json()

    if not resp.get("ok"):
        raise RuntimeError(f"Telegram upload failed: {resp}")

    print("Agent 3: Edited Reel Telegram par bhej di gayi!")
