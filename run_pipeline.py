import json
import os
from agent1_finder import find_and_download_clip, load_posted, POSTED_FILE
from agent2_editor import edit_video
from agent3_uploader import publish_reel


def save_posted(video_id):
    posted = list(load_posted())
    if video_id not in posted:
        posted.append(video_id)
    with open(POSTED_FILE, "w", encoding="utf-8") as f:
        json.dump(posted, f, indent=2)


def cleanup_temp_files(*paths):
    for p in paths:
        if p and os.path.exists(p):
            os.remove(p)


def main():
    raw_path = None
    ready_path = None
    try:
        video_id, title, raw_path = find_and_download_clip()
        ready_path, caption = edit_video(raw_path, title)
        publish_reel(ready_path, caption)
        save_posted(video_id)
        print("Pipeline Complete: 1 Reel successfully published & logged!")
    finally:
        cleanup_temp_files(
            raw_path,
            ready_path,
            "subs.srt",
            "viral_subs.ass",
            "audio_tmp.wav",
            "clip_seg.mp4",
            "cropped_9_16.mp4",
            "tracked_noaudio.mp4",
            "cookies.txt",
        )


if __name__ == "__main__":
    main()
