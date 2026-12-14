import glob
import json
import os
import random
import subprocess
import time
import cv2
from faster_whisper import WhisperModel
from google import genai


def run_cmd(cmd):
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{res.stderr}")
    return res


def format_ass_time(seconds):
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    cs = int((seconds - int(seconds)) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def transcribe_audio(video_path):
    run_cmd(["ffmpeg", "-y", "-i", video_path, "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", "audio_tmp.wav"])
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, _ = model.transcribe("audio_tmp.wav", language="hi", word_timestamps=True)
    words = []
    lines = []
    for seg in segments:
        lines.append({"start": round(seg.start, 2), "end": round(seg.end, 2), "text": seg.text.strip()})
        if seg.words:
            for w in seg.words:
                words.append({"start": w.start, "end": w.end, "word": w.word.strip()})
    return lines, words


def pick_viral_hook(title, lines):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    client = genai.Client(api_key=api_key)

    transcript_text = "\n".join([f"[{l['start']} - {l['end']}] {l['text']}" for l in lines[:120]])
    prompt = f"""
You are a viral Hindi Reels editor. Analyze this video title and transcript, and pick the SINGLE most gripping 30 to 40 second hook segment.
Title: {title}

Transcript:
{transcript_text}

Return STRICT JSON only (no markdown, no code fences):
{{
  "start": <float start time in seconds>,
  "end": <float end time in seconds (30 to 40 sec after start)>,
  "hook_title": "<short punchy 4-6 word Hindi/Hinglish top banner hook>",
  "caption": "<engaging 2-line Hinglish Instagram Reels caption with 5 relevant hashtags>"
}}
"""
    for model_name in ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemini-2.5-flash"]:
        try:
            resp = client.models.generate_content(model=model_name, contents=prompt)
            raw = resp.text.strip().replace("```json", "").replace("```", "").strip()
            data = json.loads(raw)
            start = max(0.0, float(data["start"]))
            end = max(start + 25.0, min(start + 45.0, float(data["end"])))
            return start, end, data["hook_title"], data["caption"]
        except Exception as e:
            print(f"Model {model_name} failed: {e}")
            time.sleep(3)

    start = float(lines[0]["start"]) if lines else 0.0
    end = start + 35.0
    hook_title = " ".join(title.split()[:5])
    caption = f"{title}\n\n#reels #viral #trending #hindi #explore"
    return start, end, hook_title, caption


def face_track_crop_9_16(input_path, output_path):
    cap = cv2.VideoCapture(input_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    crop_w = int(h * 9 / 16)
    if crop_w % 2 != 0:
        crop_w -= 1
    if crop_w > w:
        crop_w = w - (w % 2)

    face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    tmp_video = "tracked_noaudio.mp4"
    out = cv2.VideoWriter(tmp_video, fourcc, fps, (crop_w, h))

    center_x = w / 2.0
    alpha = 0.08
    frame_idx = 0

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if frame_idx % 3 == 0:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = face_cascade.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=5, minSize=(40, 40))
            if len(faces) > 0:
                fx, fy, fw, fh = max(faces, key=lambda b: b[2] * b[3])
                target_x = fx + fw / 2.0
                center_x = alpha * target_x + (1 - alpha) * center_x

        x1 = int(max(0, min(w - crop_w, center_x - crop_w / 2.0)))
        cropped = frame[:, x1:x1 + crop_w]
        out.write(cropped)
        frame_idx += 1

    cap.release()
    out.release()

    run_cmd([
        "ffmpeg", "-y", "-i", tmp_video, "-i", input_path,
        "-map", "0:v:0", "-map", "1:a:0?",
        "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-c:a", "aac", "-b:a", "128k", output_path
    ])


def build_viral_ass(words, start, end, hook_title, ass_path="viral_subs.ass"):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: HookBanner,Arial,54,&H00FFFFFF,&H000000FF,&H000000CC,&H000000CC,-1,0,0,0,100,100,0,0,3,18,0,8,60,60,160,1
Style: ViralCap,Arial,74,&H0000FFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,3,2,60,60,340,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    dur = end - start
    events = [f"Dialogue: 1,0:00:00.00,{format_ass_time(dur)},HookBanner,,0,0,0,,{hook_title.upper()}"]

    seg_words = [w for w in words if w["end"] > start and w["start"] < end]
    chunk = []
    for w in seg_words:
        chunk.append(w)
        if len(chunk) >= 3:
            s_t = max(0.0, chunk[0]["start"] - start)
            e_t = max(s_t + 0.2, min(dur, chunk[-1]["end"] - start))
            txt = " ".join(x["word"] for x in chunk).upper()
            events.append(f"Dialogue: 0,{format_ass_time(s_t)},{format_ass_time(e_t)},ViralCap,,0,0,0,,{txt}")
            chunk = []
    if chunk:
        s_t = max(0.0, chunk[0]["start"] - start)
        e_t = max(s_t + 0.2, min(dur, chunk[-1]["end"] - start))
        txt = " ".join(x["word"] for x in chunk).upper()
        events.append(f"Dialogue: 0,{format_ass_time(s_t)},{format_ass_time(e_t)},ViralCap,,0,0,0,,{txt}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events))


def edit_video_to_reel(raw_path, title="Trending Hindi Video"):
    lines, words = transcribe_audio(raw_path)
    start, end, hook_title, caption = pick_viral_hook(title, lines)

    run_cmd(["ffmpeg", "-y", "-ss", str(start), "-to", str(end), "-i", raw_path, "-c:v", "libx264", "-preset", "fast", "-c:a", "aac", "clip_seg.mp4"])
    face_track_crop_9_16("clip_seg.mp4", "cropped_9_16.mp4")
    build_viral_ass(words, start, end, hook_title, "viral_subs.ass")

    vf = "scale=1080:1920:flags=lanczos,eq=contrast=1.08:brightness=0.02:saturation=1.18,unsharp=5:5:0.8:5:5:0.0,ass=viral_subs.ass"
    bg_tracks = glob.glob("bg_music/*.mp3")
    final_path = "final_reel.mp4"

    if bg_tracks:
        bg = random.choice(bg_tracks)
        run_cmd([
            "ffmpeg", "-y", "-i", "cropped_9_16.mp4", "-stream_loop", "-1", "-i", bg,
            "-filter_complex", f"[0:v]{vf}[v];[0:a]volume=1.0[a0];[1:a]volume=0.12[a1];[a0][a1]amix=inputs=2:duration=first[a]",
            "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "22", "-c:a", "aac", "-shortest", final_path
        ])
    else:
        run_cmd([
            "ffmpeg", "-y", "-i", "cropped_9_16.mp4",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "medium", "-crf", "22", "-c:a", "aac", final_path
        ])

    return final_path, caption


def edit_video(raw_path, title="Trending Hindi Video"):
    return edit_video_to_reel(raw_path, title)
