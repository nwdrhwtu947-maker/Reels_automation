import glob
import os
import random
import subprocess
from faster_whisper import WhisperModel
from google import genai

EDITED_REEL_PATH = "ready_reel.mp4"
SRT_PATH = "subs.srt"


def format_timestamp(seconds):
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    ms = int((seconds - int(seconds)) * 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def generate_subtitles(video_path):
    try:
        model = WhisperModel("small", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(video_path, beam_size=2, language="hi")
        lines = []
        idx = 1
        for seg in segments:
            text = seg.text.strip()
            if not text:
                continue
            lines.append(
                f"{idx}\n{format_timestamp(seg.start)} --> {format_timestamp(seg.end)}\n{text}\n"
            )
            idx += 1
        if lines:
            with open(SRT_PATH, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            return True
    except Exception as e:
        print(f"Subtitle skip: {e}")
    return False


def generate_caption_and_hashtags(title):
    fallback = f"{title}\n\n#reels #hindireels #bollywood #trending #viral"
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return fallback
    try:
        client = genai.Client(api_key=api_key)
        prompt = (
            f"Is Hindi video title ke liye Instagram Reel ka ek chhota, catchy Hinglish hook "
            f"aur 8 trending hashtags likho (sirf final caption do): '{title}'"
        )
        resp = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt)
        return resp.text.strip() or fallback
    except Exception as e:
        print(f"Gemini caption fallback: {e}")
        return fallback


def edit_video(raw_path, title):
    has_subs = generate_subtitles(raw_path)
    bg_files = glob.glob("bg_music/*.mp3")
    bg_song = random.choice(bg_files) if bg_files else None

    # 9:16 HD Crop + Cinematic Color Grading (contrast, rich saturation, crisp sharpness)
    vf = (
        "scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
        "crop=1080:1920,"
        "eq=contrast=1.10:brightness=0.02:saturation=1.22,"
        "unsharp=5:5:1.1:5:5:0.0"
    )
    if has_subs and os.path.exists(SRT_PATH):
        vf += (
            f",subtitles={SRT_PATH}:force_style="
            "'Fontsize=20,Bold=1,PrimaryColour=&H0000FFFF,OutlineColour=&H00000000,"
            "Outline=3,Shadow=1,Alignment=2,MarginV=65'"
        )

    cmd = ["ffmpeg", "-y", "-i", raw_path]
    if bg_song:
        cmd.extend(["-stream_loop", "-1", "-i", bg_song])
        cmd.extend([
            "-filter_complex",
            f"[0:v]{vf}[vout];[0:a]volume=0.9[a0];[1:a]volume=0.18[a1];[a0][a1]amix=inputs=2:duration=first:dropout_transition=2,loudnorm[aout]",
            "-map", "[vout]",
            "-map", "[aout]",
        ])
    else:
        cmd.extend(["-vf", vf, "-af", "loudnorm"])

    cmd.extend([
        "-t", "45",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "19",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        EDITED_REEL_PATH,
    ])

    subprocess.run(cmd, check=True)
    caption = generate_caption_and_hashtags(title)
    print("Agent 2: Color-graded HD Reel + Captions ready!")
    return EDITED_REEL_PATH, caption
